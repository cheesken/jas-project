import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set, Tuple

from services import timescope
from services.embedding import EmbeddingService
from services.graph import KnowledgeGraph, get_graph, normalize_name
from services.timescope import TimeScope
from services.vector_store import VectorStore

logger = logging.getLogger(__name__)

SOURCE_TYPES = {
    "pdf": "Document",
    "txt": "Document",
    "image": "Image",
    "browser_history": "Browser History",
}

DIRECT_BOOST = 0.15
NEIGHBOR_BOOST = 0.05
MAX_NEIGHBORS = 10

# Multi-hop: entities named in the top results are bridges to documents that
# don't mention the query's words ("Rohan's sister" -> Kavya Menon -> her note).
BRIDGE_BOOST = 0.10
BRIDGE_FROM_TOP = 1        # follow entities in the top result only; top 3 pulled loosely related docs into ordinary queries (NDCG 0.852 -> 0.847)
MAX_BRIDGES = 5
MAX_BRIDGE_DOCS = 5        # an entity in more docs than this is too common to bridge on
BRIDGE_TYPES = {"PERSON", "ORG", "GPE"}  # DATE entities ("Tuesday") link unrelated docs

# Below this vector similarity, with no entity or time match, the answer is
# "not in your documents" rather than an LLM guess. Calibrated by benchmark.memory.
ABSTAIN_THRESHOLD = float(os.environ.get("ABSTAIN_THRESHOLD", "0.45"))
TERM_CHECK_TOP = 3         # results checked for the question's own words
EPISODE_FETCH = 5          # x k chunks fetched from an episode window before ranking by time


@dataclass
class Result:
    chunk_id: str
    content: str
    source_path: str
    file_name: str
    source_type: str
    score: float
    last_modified: str
    entities: List[str] = field(default_factory=list)


# Sources that pack many independent entries into one file. The graph records
# them per file, so a boost must be earned by the chunk itself mentioning the
# entity; otherwise one visit naming "Sara" would boost every page in History.
PER_ENTRY_SOURCES = {"browser_history"}


@dataclass
class KGContext:
    boosts: Dict[str, float] = field(default_factory=dict)
    entities: Dict[str, List[str]] = field(default_factory=dict)
    name_boosts: Dict[str, Dict[str, float]] = field(default_factory=dict)
    matched: List[str] = field(default_factory=list)
    # (sentence for the LLM, docs it explains); kept only if a doc makes the results
    connections: List[Tuple[str, List[str]]] = field(default_factory=list)


@dataclass
class Retrieval:
    results: List[Result]
    scope: Optional[TimeScope] = None
    window: Optional[Tuple[datetime, datetime]] = None
    anchor: Optional[Result] = None
    connections: List[str] = field(default_factory=list)
    top_similarity: float = 0.0
    entity_match: bool = False
    term_match: bool = False

    @property
    def nothing_relevant(self) -> bool:
        """True when nothing retrieved is close enough to answer from."""
        if not self.results:
            return True
        if self.scope is not None or self.entity_match or self.term_match:
            return False
        return self.top_similarity < ABSTAIN_THRESHOLD


# Words that carry no topic, ignored when checking whether the question's own
# words appear in a result.
_STOPWORDS = set("""a an and are as at be by can could did do does for from had has have how i i'm in is it
its me my of on or our should so that the their them then there these they this to was we were what when
where which who whom why will with would you your about any anything get got many much tell""".split())


def content_terms(text: str) -> Set[str]:
    words = re.findall(r"[a-z0-9]+(?:'[a-z]+)?", text.lower())
    return {w for w in words if w not in _STOPWORDS and (len(w) >= 3 or w.isdigit())}


def _terms_found(query: str, raw: List[dict]) -> bool:
    """True if one top result contains at least half of the question's topic words.

    Similarity alone can't separate "nothing relevant" from "relevant but long":
    a syllabus scores 0.35 against "how much is the final project worth in 272?",
    the same as truly unanswerable questions. Shared words settle it.
    """
    terms = content_terms(query)
    if not terms:
        return False
    return any(len(terms & content_terms(r["document"])) * 2 >= len(terms) for r in raw)


def _timestamp(meta: dict) -> datetime:
    if "ts" in meta:
        return datetime.fromtimestamp(meta["ts"], tz=timezone.utc)
    dt = datetime.fromisoformat(meta["last_modified"])
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _time_where(start: datetime, end: datetime) -> dict:
    return {"$and": [{"ts": {"$gte": int(start.timestamp())}}, {"ts": {"$lt": int(end.timestamp())}}]}


def _and(*clauses: Optional[dict]) -> Optional[dict]:
    kept = [c for c in clauses if c]
    if not kept:
        return None
    return kept[0] if len(kept) == 1 else {"$and": kept}


class QueryService:
    # Class-level so the benchmark can switch each stage off for ablations.
    temporal = True
    multihop = True

    def __init__(self) -> None:
        self.k = 10
        self._embedder = EmbeddingService()
        self._store = VectorStore()

    def search(self, query: str, k: Optional[int] = None, now: Optional[datetime] = None) -> List[Result]:
        return self.retrieve(query, k, now).results

    def retrieve(self, query: str, k: Optional[int] = None, now: Optional[datetime] = None) -> Retrieval:
        if query.strip() == "":
            raise ValueError("Query must not be empty")
        effective_k = k if k is not None else self.k
        now = now or datetime.now().astimezone()

        scope = timescope.parse(query, now) if self.temporal else None
        if scope is not None and scope.anchor:
            return self._episodic(scope, effective_k)
        window = (scope.start, scope.end) if scope else None

        query_vector = self._embedder.embed(scope.rest if scope else query)
        raw = self._query(query_vector, effective_k, window)
        top_similarity = max((1.0 - r["distance"] for r in raw), default=0.0)

        kg_context = self._kg_context(query)
        if self.multihop:
            self._multihop(kg_context, raw)
        raw = self.merge_kg_results(
            raw, self._fetch_kg_chunks(query_vector, raw, kg_context, effective_k, window))

        results = self.rank_results([self._to_result(r, kg_context) for r in raw])[:effective_k]
        # Only links that explain the top answer: one end is the #1 result and the
        # other is also shown. A link between two filler results is just noise.
        top = results[0].source_path if results else None
        shown = {r.source_path for r in results[:5]}
        connections = [text for text, docs in kg_context.connections
                       if top in docs and len(shown & set(docs)) >= 2]
        return Retrieval(results, scope=scope, window=window, connections=connections,
                         top_similarity=top_similarity, entity_match=bool(kg_context.matched),
                         term_match=_terms_found(query, raw[:TERM_CHECK_TOP]))

    def _query(self, vector: List[float], k: int,
               window: Optional[Tuple[datetime, datetime]] = None, where: Optional[dict] = None) -> List[dict]:
        if window is None:
            return self._store.query(vector, k=k, where=where)
        raw = self._store.query(vector, k=k, where=_and(where, _time_where(*window)))
        if raw:
            return raw
        # Chunks indexed before timestamps were stored have no "ts"; filter those
        # by last_modified instead, until the user re-indexes.
        start, end = window
        return [r for r in self._store.query(vector, k=k * 10, where=where)
                if "ts" not in r["metadata"] and start <= _timestamp(r["metadata"]) < end][:k]

    def _episodic(self, scope: TimeScope, k: int) -> Retrieval:
        """What happened around an event: find the event, then rank what's near it in time."""
        anchors = self._store.query(self._embedder.embed(scope.anchor), k=1)
        if not anchors:
            return Retrieval([], scope=scope)
        anchor = anchors[0]
        at = _timestamp(anchor["metadata"])
        window = timescope.anchor_window(scope, at)

        empty = KGContext()
        anchor_result = self._to_result(anchor, empty)
        same_doc = anchor["metadata"].get("file_type") not in PER_ENTRY_SOURCES
        results = []
        for r in self._query(self._embedder.embed(scope.rest), k * EPISODE_FETCH, window):
            if r["id"] == anchor["id"] or (same_doc and r["metadata"]["source_path"] == anchor["metadata"]["source_path"]):
                continue
            result = self._to_result(r, empty)
            closeness = 1.0 - abs((_timestamp(r["metadata"]) - at).total_seconds()) / timescope.EPISODE.total_seconds()
            # ponytail: fixed 50/50 blend of topic match and closeness in time; learn the weight from feedback.
            result.score = max(0.0, min(1.0, 0.5 * result.score + 0.5 * closeness))
            results.append(result)
        return Retrieval(self.rank_results(results)[:k], scope=scope, window=window, anchor=anchor_result)

    def count(self) -> int:
        return self._store.count()

    def _graph(self) -> KnowledgeGraph:
        return get_graph()

    def _kg_context(self, query: str) -> KGContext:
        context = KGContext()
        try:
            kg = self._graph()
            matched = kg.find_entities(query)
        except Exception:
            logger.exception("Knowledge graph lookup failed; using vector results only")
            return context

        context.matched = list(matched)
        for entity_id in matched:
            entity = kg.get_entity(entity_id)
            if entity is None:
                continue
            self._apply(context, entity["source_docs"], DIRECT_BOOST, entity["name"])

            neighbors = kg.get_neighbors(entity_id, limit=MAX_NEIGHBORS)
            top_count = max((e.get("co_occurrence_count", 0) for _, e in neighbors), default=0)
            for node, edge in neighbors:
                weight = edge.get("co_occurrence_count", 0) / top_count if top_count else 0.0
                self._apply(context, node["source_docs"], NEIGHBOR_BOOST * weight, node["name"])
        return context

    @staticmethod
    def _apply(context: KGContext, docs: List[str], boost: float, name: str) -> None:
        for doc in docs:
            context.boosts[doc] = max(context.boosts.get(doc, 0.0), boost)
            names = context.entities.setdefault(doc, [])
            if name not in names:
                names.append(name)
            per_name = context.name_boosts.setdefault(doc, {})
            per_name[name] = max(per_name.get(name, 0.0), boost)

    def _fetch_kg_chunks(
        self,
        query_vector: List[float],
        raw: List[dict],
        context: KGContext,
        k: int,
        window: Optional[Tuple[datetime, datetime]] = None,
    ) -> List[dict]:
        seen: Set[str] = {r["metadata"]["source_path"] for r in raw}
        missing = sorted(
            (doc for doc in context.boosts if doc not in seen),
            key=lambda d: -context.boosts[d],
        )[:k]
        if not missing:
            return []
        try:
            extra = self._query(query_vector, k, window, where={"source_path": {"$in": missing}})
        except Exception:
            logger.exception("Knowledge graph chunk lookup failed")
            return []

        best: Dict[str, dict] = {}
        for r in extra:
            path = r["metadata"]["source_path"]
            if path not in best or r["distance"] < best[path]["distance"]:
                best[path] = r
        return list(best.values())

    def _multihop(self, context: KGContext, raw: List[dict]) -> None:
        """Add boosts for documents reachable through the graph, not just by wording.

        1. Paths: two entities named in the query but never mentioned together
           are joined by their shortest co-occurrence chain; documents along it
           are boosted ("how do I know Lena?" via a shared colleague).
        2. Bridges: entities in the top results lead to their other documents
           ("Rohan's sister" -> note naming Kavya Menon -> Kavya's trail tip).
        """
        try:
            kg = self._graph()
            named = context.matched[:4]
            for i, a in enumerate(named):
                for b in named[i + 1:]:
                    if b in kg.aliases(a):
                        continue
                    hops = kg.path(a, b)
                    if len(hops) < 2:  # direct links already get DIRECT_BOOST
                        continue
                    for src, dst, docs in hops:
                        self._apply(context, docs, DIRECT_BOOST, dst["name"])
                    chain = " -> ".join([hops[0][0]["name"]] + [dst["name"] for _, dst, _ in hops])
                    context.connections.append((f"{chain} (linked through {len(hops)} documents)",
                                                [d for _, _, docs in hops for d in docs]))

            query_ids = set(context.matched)
            bridges: List[Tuple[dict, str]] = []
            for r in sorted(raw, key=lambda r: r["distance"])[:BRIDGE_FROM_TOP]:
                if r["metadata"].get("file_type") in PER_ENTRY_SOURCES:
                    continue
                via = r["metadata"]["source_path"]
                for e in kg.entities_in_doc(via):
                    if (e["entity_type"] in BRIDGE_TYPES and e["entity_id"] not in query_ids
                            and 1 < len(e["source_docs"]) <= MAX_BRIDGE_DOCS
                            and all(e["entity_id"] != b["entity_id"] for b, _ in bridges)):
                        bridges.append((e, via))
            for e, via in bridges[:MAX_BRIDGES]:
                others = [d for d in e["source_docs"] if d != via]
                self._apply(context, others, BRIDGE_BOOST, e["name"])
                context.connections.append((
                    f"{e['name']} appears in {os.path.basename(via)} and in "
                    + ", ".join(os.path.basename(d) for d in others[:3]), others + [via]))
        except Exception:
            logger.exception("Multi-hop graph expansion failed; continuing without it")

    @staticmethod
    def merge_kg_results(vector_results: List[dict], kg_results: List[dict]) -> List[dict]:
        merged = list(vector_results)
        ids = {r["id"] for r in vector_results}
        merged.extend(r for r in kg_results if r["id"] not in ids)
        return merged

    @staticmethod
    def rank_results(results: List[Result]) -> List[Result]:
        return sorted(results, key=lambda r: r.score, reverse=True)

    @staticmethod
    def _to_result(r: dict, context: KGContext) -> Result:
        path = r["metadata"]["source_path"]
        similarity = 1.0 - r["distance"]
        boost = context.boosts.get(path, 0.0)
        entities = list(context.entities.get(path, []))
        if r["metadata"].get("file_type") in PER_ENTRY_SOURCES:
            text = f" {normalize_name(r['document'])} "
            entities = [n for n in entities if f" {normalize_name(n)} " in text]
            boost = max((context.name_boosts.get(path, {})[n] for n in entities), default=0.0)
        return Result(
            chunk_id=r["id"],
            content=r["document"],
            source_path=path,
            # Browser history chunks all share one source file ("History"), so the
            # page title is the meaningful name to show on the result card.
            file_name=r["metadata"].get("title") or os.path.basename(path),
            source_type=SOURCE_TYPES.get(r["metadata"].get("file_type"), "Document"),
            score=max(0.0, min(1.0, similarity + boost)),
            last_modified=r["metadata"]["last_modified"],
            entities=entities,
        )


_service: Optional[QueryService] = None


def _get_service() -> QueryService:
    global _service
    if _service is None:
        _service = QueryService()
    return _service


def search(query: str, k: int = 10) -> List[Result]:
    return _get_service().search(query, k=k)


def retrieve(query: str, k: int = 10, now: Optional[datetime] = None) -> Retrieval:
    return _get_service().retrieve(query, k=k, now=now)


def count() -> int:
    return _get_service().count()
