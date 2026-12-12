"""
Memory benchmark: time, episodes, multi-hop links and knowing when to stop.

    python -m benchmark.memory [--size 500] [--out benchmark/results]

Builds the 500-document retrieval corpus (benchmark/corpus.py), spreads its file
times over the four months before the query date, adds the timestamped
documents of benchmark/memory_scenarios.py, and indexes everything with the
production pipeline. Then it measures:

1. Retrieval (NDCG@10, P@5, MRR, answer MRR) on the original 50 queries and the
   temporal, episodic and multi-hop queries, for an ablation ladder:
     bm25 | semantic | semantic+kg | +temporal | +multihop | full
   The original 50 show whether the new stages cost anything on ordinary queries.
2. Abstention: how often the system says "not in your documents" for the 10
   unanswerable queries, and wrongly for answerable ones, across thresholds.
3. Answer checking: whether services.faithfulness accepts sentences taken from
   the retrieved excerpts and rejects sentences taken from other documents.

Writes memory_<size>.json and .md to --out. Run inside the backend image (see
benchmark/README.md) or any environment with backend/requirements.txt.
"""
import argparse
import json
import os
import random
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List

from benchmark.indexer import index_corpus, use_work_dir
from benchmark.memory_scenarios import MEMORY_SCENARIOS
from benchmark.metrics import mean_scores, score_query
from benchmark.scenarios import SCENARIOS

# name: (knowledge graph, time scopes, multi-hop); None is BM25
SYSTEMS = {
    "bm25": None,
    "semantic": (False, False, False),
    "semantic+kg": (True, False, False),
    "+temporal": (True, True, False),
    "+multihop": (True, False, True),
    "full": (True, True, True),
}
BASE_KINDS = ("keyword", "phrase", "question")
NEW_KINDS = ("temporal", "episodic", "multihop")
SPREAD_DAYS = 120
# Base documents whose content fixes their date. q33 asks "Did I pay the rent
# this month?" and its answer is the rent receipt; a random date would put it
# outside "this month" and make the label wrong. (Its text says October rent,
# written before the query date was fixed; the receipt is dated to the month asked about.)
PINNED_TIMES = {"emails/rent_received.txt": "2026-09-01T09:00"}
CHUNK_DEPTH = 50
THRESHOLDS = [round(0.20 + 0.05 * i, 2) for i in range(11)]


# ---------------------------------------------------------------- corpus

def _at(doc: dict) -> float:
    return datetime.fromisoformat(doc["at"]).replace(tzinfo=timezone.utc).timestamp()


def _text(doc: dict) -> str:
    return " ".join(str(doc.get(k, "")) for k in ("text", "subject", "sender", "title", "url"))


def check_guards(base_docs: List[dict]) -> None:
    """Fail if a scenario's guard word appears in any document it doesn't own."""
    owned = [(s, [d for d, _ in s["docs"]]) for s in MEMORY_SCENARIOS]
    every = [(None, d) for d in base_docs] + [(s["id"], d) for s, docs in owned for d in docs]
    problems = []
    for s, _ in owned:
        pattern = re.compile(r"(?<![\w&'-])(" + "|".join(re.escape(g) for g in s["guards"]) + r")(?![\w&'-])", re.I)
        for owner, d in every:
            if owner != s["id"] and pattern.search(_text(d)):
                problems.append(f"{s['id']} guard {pattern.search(_text(d)).group(0)!r} in {owner or 'base'}: {_text(d)[:70]}")
    # And the reverse: a new document must not be relevant to one of the original 50 queries.
    for s in SCENARIOS:
        pattern = re.compile(r"(?<![\w&'-])(" + "|".join(re.escape(g) for g in s["guards"]) + r")(?![\w&'-])", re.I)
        for owner, d in every:
            if owner is not None and pattern.search(_text(d)):
                problems.append(f"original {s['id']} guard {pattern.search(_text(d)).group(0)!r} in {owner}: {_text(d)[:70]}")
    if problems:
        raise ValueError("Guard words leak into other documents:\n  " + "\n  ".join(problems))


def write_memory_corpus(corpus_dir: str, size: int) -> Dict[str, Dict[str, int]]:
    from benchmark import corpus

    corpus.write_corpus(corpus_dir, size)
    base_docs, _ = corpus.build_documents(size)
    check_guards(base_docs)

    # Spread the base files over the months before the query date, so a time
    # window holds a realistic mix of unrelated documents. Emails keep the date
    # in their header; the index uses file times for every file.
    rng = random.Random(295)
    end = corpus.BASE_TIME.timestamp()
    for folder in ("notes", "emails", "docs"):
        for name in sorted(os.listdir(os.path.join(corpus_dir, folder))):
            t = end - rng.uniform(3600, SPREAD_DAYS * 86400)
            pinned = PINNED_TIMES.get(f"{folder}/{name}")
            if pinned:
                t = datetime.fromisoformat(pinned).replace(tzinfo=timezone.utc).timestamp()
            os.utime(os.path.join(corpus_dir, folder, name), (t, t))

    with open(os.path.join(corpus_dir, "qrels.json")) as f:
        qrels = json.load(f)
    visits = []
    for s in MEMORY_SCENARIOS:
        qrels[s["id"]] = {corpus.doc_id(d): g for d, g in s["docs"] if g > 0}
        for d, _ in s["docs"]:
            if d["type"] == "history":
                visits.append(d)
                continue
            path = os.path.join(corpus_dir, corpus.doc_id(d))
            if d["type"] == "note":
                with open(path, "w", encoding="utf-8") as f:
                    f.write(d["text"] + "\n")
            elif d["type"] == "email":
                date = datetime.fromisoformat(d["at"]).strftime("%a, %d %b %Y %H:%M")
                with open(path, "w", encoding="utf-8") as f:
                    f.write(f"From: {d['sender']}\nTo: {corpus.ME}\nDate: {date}\nSubject: {d['subject']}\n\n{d['text']}\n")
            else:
                corpus._write_pdf(path, d["text"])
            os.utime(path, (_at(d), _at(d)))
    os.makedirs(os.path.join(corpus_dir, "browser_memory"), exist_ok=True)
    corpus._write_history(os.path.join(corpus_dir, "browser_memory", "History"), visits)
    with open(os.path.join(corpus_dir, "qrels.json"), "w") as f:
        json.dump(qrels, f, indent=1)
    return qrels


# ---------------------------------------------------------------- running systems

def _unique(ids: List[str], limit: int = 10) -> List[str]:
    out: List[str] = []
    for i in ids:
        if i not in out:
            out.append(i)
            if len(out) == limit:
                break
    return out


def retrieve(systems, name: str, query: str):
    """Ranked document ids (and the Retrieval, None for BM25) for one system."""
    from benchmark.corpus import BASE_TIME

    if SYSTEMS[name] is None:
        return systems.rank("bm25", query), None
    graph, temporal, multihop = SYSTEMS[name]
    svc = systems.service
    svc.temporal, svc.multihop = temporal, multihop
    if not graph:
        svc._graph = lambda: systems._empty_graph
    try:
        r = svc.retrieve(query, k=CHUNK_DEPTH, now=BASE_TIME)
    finally:
        for attr in ("_graph", "temporal", "multihop"):
            svc.__dict__.pop(attr, None)
    return _unique([systems.chunk_doc[x.chunk_id] for x in r.results]), r


def abstains(r, threshold: float) -> bool:
    if not r.results:
        return True
    return r.scope is None and not r.entity_match and not r.term_match and r.top_similarity < threshold


def run(size: int, out_dir: str, work_dir: str, llm: bool = False) -> dict:
    corpus_dir = os.path.join(work_dir, "corpus")
    use_work_dir(os.path.join(work_dir, "index"))
    from benchmark.retrieval import Systems  # after use_work_dir: services read settings on import
    from services import faithfulness
    from services.query import ABSTAIN_THRESHOLD

    qrels = write_memory_corpus(corpus_dir, size)
    index_stats = index_corpus(corpus_dir)
    systems = Systems(corpus_dir)

    queries = [dict(s, source="base") for s in SCENARIOS] + [dict(s, source="memory") for s in MEMORY_SCENARIOS]
    per_query, full_runs = [], {}
    started = time.perf_counter()
    for s in queries:
        row = {"id": s["id"], "kind": s["kind"], "query": s["query"], "systems": {}}
        for name in SYSTEMS:
            ranked, r = retrieve(systems, name, s["query"])
            if name == "full":
                full_runs[s["id"]] = r
            if s["kind"] != "unanswerable":
                row["systems"][name] = {**score_query(ranked, qrels[s["id"]]), "top10": ranked}
        per_query.append(row)
    query_seconds = time.perf_counter() - started

    scored = [q for q in per_query if q["kind"] != "unanswerable"]
    summary = {}
    for name in SYSTEMS:
        rows = lambda pred: [q["systems"][name] for q in scored if pred(q)]  # noqa: E731
        summary[name] = {"original 50": mean_scores(rows(lambda q: q["kind"] in BASE_KINDS)),
                         **{k: mean_scores(rows(lambda q, k=k: q["kind"] == k)) for k in NEW_KINDS}}
    for row in scored:
        for sysrow in row["systems"].values():
            for m in ("ndcg@10", "p@5", "mrr", "answer_mrr"):
                sysrow[m] = round(sysrow[m], 4)

    # Abstention, on the full system. Answerable = every query with a labelled answer.
    answerable = [s for s in queries if s["kind"] != "unanswerable"]
    unanswerable = [s for s in queries if s["kind"] == "unanswerable"]

    def abstention_at(t: float) -> dict:
        correct = sum(abstains(full_runs[s["id"]], t) for s in unanswerable)
        wrong = sum(abstains(full_runs[s["id"]], t) for s in answerable)
        return {"threshold": t, "abstained_unanswerable": correct, "of_unanswerable": len(unanswerable),
                "abstained_answerable": wrong, "of_answerable": len(answerable),
                "balanced_accuracy": round(0.5 * (correct / len(unanswerable) + 1 - wrong / len(answerable)), 3)}

    sweep = [abstention_at(t) for t in THRESHOLDS]
    abstention = {
        "configured": abstention_at(ABSTAIN_THRESHOLD),
        "best": max(sweep, key=lambda a: (a["balanced_accuracy"], -a["abstained_answerable"])),
        "sweep": sweep,
        "top_similarity": {s["id"]: round(full_runs[s["id"]].top_similarity, 3) for s in queries},
    }

    # Answer checking, against the top-5 excerpts the LLM would get:
    # - supported: sentences of the answer document, when it was retrieved;
    # - unrelated: sentences of another scenario's answer (easy to reject);
    # - same topic: sentences of the scenario's related document when it was NOT
    #   retrieved (on topic, but nothing in the excerpts backs them: the hard case).
    from benchmark.corpus import doc_id

    embedder = systems.service._embedder
    counts = {k: [0, 0] for k in ("supported", "unrelated", "same_topic")}  # [judged supported, total]
    for i, s in enumerate(SCENARIOS):
        top = full_runs[s["id"]].results[:5]
        shown = {systems.chunk_doc[x.chunk_id] for x in top}
        excerpts = [x.content for x in top]
        cases = {"unrelated": SCENARIOS[(i + len(SCENARIOS) // 2) % len(SCENARIOS)]["answer"]}
        if doc_id(s["answer"]) in shown:
            cases["supported"] = s["answer"]
        if doc_id(s["related"]) not in shown:
            cases["same_topic"] = s["related"]
        for case, doc in cases.items():
            v = faithfulness.verify(_text_body(doc), excerpts, embedder)
            counts[case][0] += v["supported"]
            counts[case][1] += v["total"]
    verification = {"threshold": faithfulness.SUPPORT_THRESHOLD,
                    **{k: {"judged_supported": a, "total": n} for k, (a, n) in counts.items()}}
    if llm:
        verification["llm_answers"] = llm_check(queries, full_runs, embedder)

    report = {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "corpus": {"base_size": size, "memory_docs": sum(len(s["docs"]) for s in MEMORY_SCENARIOS),
                   "chunks": len(systems.chunk_ids), "spread_days": SPREAD_DAYS,
                   "queries": {k: sum(s["kind"] == k for s in queries)
                               for k in BASE_KINDS + NEW_KINDS + ("unanswerable",)}},
        "timing": {"index_seconds": round(index_stats["seconds"], 1), "query_seconds": round(query_seconds, 1)},
        "summary": summary,
        "abstention": abstention,
        "verification": verification,
        "per_query": per_query,
    }
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, f"memory_{size}.json"), "w") as f:
        json.dump(report, f, indent=1)
    with open(os.path.join(out_dir, f"memory_{size}.md"), "w") as f:
        f.write(to_markdown(report))
    return report


def llm_check(queries, full_runs, embedder) -> dict:
    """Generate real answers with the local LLM and check them (needs Ollama)."""
    from api.query import _llm_inputs
    from services import faithfulness
    from services.ollama import OllamaService

    llm = OllamaService()
    rows = []
    for s in queries:
        r = full_runs[s["id"]]
        if s["kind"] == "unanswerable" or r.nothing_relevant:
            continue
        excerpts, notes = _llm_inputs(r)
        answer = llm.generate(query=s["query"], context_chunks=excerpts, notes=notes)
        v = faithfulness.verify(answer, excerpts, embedder)
        rows.append({"id": s["id"], "answer": answer, "supported": v["supported"], "total": v["total"]})
    claims = sum(r["total"] for r in rows)
    return {"answers": len(rows), "claims": claims, "supported": sum(r["supported"] for r in rows),
            "fully_supported_answers": sum(r["supported"] == r["total"] for r in rows), "rows": rows}


def _text_body(doc: dict) -> str:
    return doc.get("text") or doc.get("title", "")


# ---------------------------------------------------------------- report

def _f(v: float) -> str:
    return f"{v:.3f}"


def to_markdown(r: dict) -> str:
    s, c = r["summary"], r["corpus"]
    groups = ("original 50",) + NEW_KINDS
    lines = [
        f"# Memory benchmark ({c['base_size']} + {c['memory_docs']} documents)",
        "",
        f"Run {r['run_at']}. Queries: " + ", ".join(f"{n} {k}" for k, n in c["queries"].items()) +
        f". {c['chunks']} chunks; base file times spread over {c['spread_days']} days. "
        f"Indexing took {r['timing']['index_seconds']} s.",
        "",
        "## NDCG@10",
        "",
        "| System | " + " | ".join(groups) + " |",
        "| --- |" + " --- |" * len(groups),
    ]
    for name in SYSTEMS:
        lines.append(f"| {name} | " + " | ".join(_f(s[name][g]["ndcg@10"]) for g in groups) + " |")
    lines += ["", "## Answer MRR (rank of the document that answers the query)", "",
              "| System | " + " | ".join(groups) + " |", "| --- |" + " --- |" * len(groups)]
    for name in SYSTEMS:
        lines.append(f"| {name} | " + " | ".join(_f(s[name][g]["answer_mrr"]) for g in groups) + " |")

    a = r["abstention"]
    cfg = a["configured"]
    lines += ["", "## Abstention (full system)", "",
              f"At the configured threshold {cfg['threshold']}: said \"not in your documents\" for "
              f"{cfg['abstained_unanswerable']}/{cfg['of_unanswerable']} unanswerable queries and wrongly for "
              f"{cfg['abstained_answerable']}/{cfg['of_answerable']} answerable ones "
              f"(balanced accuracy {cfg['balanced_accuracy']}). Time-scoped and entity-matched queries never abstain "
              "on similarity alone.", "",
              "| Threshold | Unanswerable caught | Answerable wrongly refused | Balanced accuracy |",
              "| --- | --- | --- | --- |"]
    for row in a["sweep"]:
        lines.append(f"| {row['threshold']} | {row['abstained_unanswerable']}/{row['of_unanswerable']} | "
                     f"{row['abstained_answerable']}/{row['of_answerable']} | {row['balanced_accuracy']} |")

    v = r["verification"]
    sup, unrel, topic = v["supported"], v["unrelated"], v["same_topic"]
    lines += ["", "## Answer checking", "",
              f"Support threshold {v['threshold']}, sentences checked against the top 5 excerpts.", "",
              "| Sentences taken from | Should be | Judged supported |", "| --- | --- | --- |",
              f"| the retrieved answer document | supported | {sup['judged_supported']}/{sup['total']} |",
              f"| another query's answer | unsupported | {unrel['judged_supported']}/{unrel['total']} |",
              f"| the same topic's related document, not retrieved | unsupported | {topic['judged_supported']}/{topic['total']} |",
              ""]
    if "llm_answers" in v:
        a = v["llm_answers"]
        lines += [f"Local LLM answers: {a['supported']}/{a['claims']} sentences supported; "
                  f"{a['fully_supported_answers']}/{a['answers']} answers fully supported.", ""]

    lines += ["## Per query (NDCG@10)", "", "| Query | Kind | " + " | ".join(SYSTEMS) + " |",
              "| --- | --- |" + " --- |" * len(SYSTEMS)]
    for q in r["per_query"]:
        if q["kind"] in NEW_KINDS:
            lines.append(f"| {q['id']}: {q['query']} | {q['kind']} | "
                         + " | ".join(_f(q["systems"][n]["ndcg@10"]) for n in SYSTEMS) + " |")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--size", type=int, default=500)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "results"))
    ap.add_argument("--work-dir", default=None, help="defaults to a fresh temp dir")
    ap.add_argument("--llm", action="store_true", help="also generate and check real answers (needs Ollama)")
    args = ap.parse_args()
    report = run(args.size, args.out, args.work_dir or tempfile.mkdtemp(prefix="bench-memory-"), llm=args.llm)
    print(to_markdown(report).split("## Per query")[0])


if __name__ == "__main__":
    main()
