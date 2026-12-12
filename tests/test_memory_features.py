"""Episodic time scopes, multi-hop graph retrieval, abstention and answer checking."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import api.main  # noqa: F401
import api.query  # noqa: F401
from services import faithfulness, timescope
from services.graph import KnowledgeGraph
from services.query import ABSTAIN_THRESHOLD, BRIDGE_BOOST, DIRECT_BOOST, QueryService, Result, Retrieval

NOW = datetime(2026, 9, 30, 18, 0, tzinfo=timezone.utc)  # a Wednesday
UTC = timezone.utc


# ---------------------------------------------------------------- time scopes

@pytest.mark.parametrize("query, start, end, rest", [
    ("How much did the mechanic quote last week?", datetime(2026, 9, 21, tzinfo=UTC), datetime(2026, 9, 28, tzinfo=UTC),
     "How much did the mechanic quote?"),
    ("book club pick this week", datetime(2026, 9, 28, tzinfo=UTC), NOW, "book club pick"),
    ("kombucha article I read yesterday", datetime(2026, 9, 29, tzinfo=UTC), datetime(2026, 9, 30, tzinfo=UTC),
     "kombucha article I read"),
    ("electricity bill from last month", datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC),
     "electricity bill"),
    ("running club route in July", datetime(2026, 7, 1, tzinfo=UTC), datetime(2026, 8, 1, tzinfo=UTC),
     "running club route"),
    ("cabin wifi password in December", datetime(2025, 12, 1, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC),
     "cabin wifi password"),
    ("flights I searched in the past 3 days", NOW - timedelta(days=3), NOW, "flights I searched"),
    ("grocery list from 2 weeks ago", datetime(2026, 9, 14, tzinfo=UTC), datetime(2026, 9, 21, tzinfo=UTC),
     "grocery list"),
    ("taxes in 2025", datetime(2025, 1, 1, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC), "taxes"),
])
def test_calendar_phrases_become_windows(query, start, end, rest):
    scope = timescope.parse(query, NOW)
    assert (scope.start, scope.end) == (start, end)
    assert scope.rest == rest


@pytest.mark.parametrize("query, relation, anchor, rest", [
    ("What was I looking at right before I booked the flight to Denver?", "before",
     "booked the flight to Denver", "What was I looking at"),
    ("What was I reading after the call with the recruiter?", "after",
     "call with the recruiter", "What was I reading"),
    ("What was I reading after I had the call with the recruiter?", "after",
     "the call with the recruiter", "What was I reading"),
    ("What else was I doing around the time I paid the parking ticket?", "around",
     "paid the parking ticket", "What else was I doing"),
    ("What did I look up while I was planning the Yosemite trip?", "around",
     "planning the Yosemite trip", "What did I look up"),
])
def test_anchored_phrases(query, relation, anchor, rest):
    scope = timescope.parse(query, NOW)
    if relation is None:
        assert scope is None
        return
    assert (scope.relation, scope.anchor, scope.rest) == (relation, anchor, rest)


def test_anchored_labels_read_naturally():
    label = lambda q: timescope.parse(q, NOW).label
    assert label("What was I reading after I had the call with the recruiter?") == "after you had the call with the recruiter"
    assert label("What was I doing before I booked the flight?") == "before you booked the flight"
    assert label("What else was I doing around the time I paid the ticket?") == "around the time you paid the ticket"
    assert label("What did I look up while I was planning the trip?") == "around the time you were planning the trip"


@pytest.mark.parametrize("query", ["When is my teeth cleaning?", "passport appointment",
                                   "Which restaurant did Tara recommend?", "may I see the lease"])
def test_queries_without_time_phrases_are_untouched(query):
    assert timescope.parse(query, NOW) is None


def test_anchor_windows():
    scope = timescope.TimeScope(rest="x", label="x", anchor="a", relation="before")
    assert timescope.anchor_window(scope, NOW) == (NOW - timescope.EPISODE, NOW)
    scope.relation = "around"
    assert timescope.anchor_window(scope, NOW) == (NOW - timescope.EPISODE / 2, NOW + timescope.EPISODE / 2)


# ---------------------------------------------------------------- graph: aliases and paths

def _kg(tmp_path, docs):
    """docs: {doc_path: [(name, type), ...]}, each doc's entities linked together."""
    kg = KnowledgeGraph(graph_path=str(tmp_path / "kg.json"))
    for doc, entities in docs.items():
        ids = [kg.upsert_entity(n, t, doc) for n, t in entities]
        kg.link_cooccurring(ids, doc)
    kg.save()
    kg.load()
    return kg


def test_short_person_names_resolve_to_the_one_full_name(tmp_path):
    kg = _kg(tmp_path, {
        "/a.txt": [("Kavya Menon", "PERSON")],
        "/b.txt": [("Kavya", "PERSON"), ("K. Menon", "PERSON")],
        "/c.txt": [("Priya Shah", "PERSON"), ("Priya Rao", "PERSON"), ("Priya", "PERSON")],
    })
    assert kg.aliases("PERSON:kavya") == ["PERSON:kavya_menon"]
    assert set(kg.aliases("PERSON:kavya_menon")) == {"PERSON:kavya", "PERSON:k_menon"}
    assert kg.aliases("PERSON:priya") == []  # two Priyas: ambiguous
    assert set(kg.find_entities("what did Kavya say")) == {"PERSON:kavya", "PERSON:kavya_menon"}


def test_path_follows_co_occurrences(tmp_path):
    kg = _kg(tmp_path, {
        "/a.txt": [("Rohan", "PERSON"), ("Kavya Menon", "PERSON")],
        "/b.txt": [("Kavya Menon", "PERSON"), ("Rancho San Antonio", "GPE")],
        "/c.txt": [("Lena", "PERSON")],
    })
    hops = kg.path("PERSON:rohan", "GPE:rancho_san_antonio")
    assert [(a["name"], b["name"], docs) for a, b, docs in hops] == [
        ("Rohan", "Kavya Menon", ["/a.txt"]), ("Kavya Menon", "Rancho San Antonio", ["/b.txt"])]
    assert kg.path("PERSON:rohan", "PERSON:lena") == []
    assert kg.path("PERSON:rohan", "PERSON:rohan") == []
    assert {e["name"] for e in kg.entities_in_doc("/b.txt")} == {"Kavya Menon", "Rancho San Antonio"}


# ---------------------------------------------------------------- query service

def _raw(cid, path, distance, ts=None, content="text", file_type="txt"):
    meta = {"source_path": path, "file_type": file_type, "chunk_index": 0,
            "last_modified": (ts or NOW).isoformat()}
    if ts is not None:
        meta["ts"] = int(ts.timestamp())
    return {"id": cid, "document": content, "metadata": meta, "distance": distance}


def _in(where, meta):
    """Evaluate the subset of Chroma's where syntax the service uses."""
    if where is None:
        return True
    if "$and" in where:
        return all(_in(w, meta) for w in where["$and"])
    (key, cond), = where.items()
    (op, val), = cond.items()
    if key not in meta:
        return False
    return {"$in": lambda: meta[key] in val, "$gte": lambda: meta[key] >= val,
            "$lt": lambda: meta[key] < val}[op]()


def _service(chunks, kg=None, sims=None):
    """A QueryService over an in-memory list of chunks.

    sims maps text -> {chunk_id: distance}; chunks default to their own distance.
    """
    service = QueryService.__new__(QueryService)
    service.k = 10
    service._embedder = MagicMock()
    service._embedder.embed.side_effect = lambda text: text
    service._store = MagicMock()

    def query(text, k, where=None):
        dist = (sims or {}).get(text, {})
        hits = [dict(c, distance=dist.get(c["id"], c["distance"])) for c in chunks if _in(where, c["metadata"])]
        return sorted(hits, key=lambda c: c["distance"])[:k]

    service._store.query.side_effect = query
    graph = kg or KnowledgeGraph(graph_path="/nonexistent/kg.json")
    service._graph = lambda: graph
    return service


def test_time_scoped_query_filters_by_timestamp_and_searches_the_rest():
    recent = _raw("recent", "/quote_sep.txt", 0.4, ts=datetime(2026, 9, 23, tzinfo=UTC))
    old = _raw("old", "/quote_jul.txt", 0.3, ts=datetime(2026, 7, 10, tzinfo=UTC))
    service = _service([recent, old])
    r = service.retrieve("How much did the mechanic quote last week?", now=NOW)
    assert [x.chunk_id for x in r.results] == ["recent"]
    assert service._embedder.embed.call_args_list[0].args[0] == "How much did the mechanic quote?"
    assert r.scope.label == "last week"
    assert not r.nothing_relevant  # a time match is relevant even at low similarity


def test_time_filter_falls_back_to_last_modified_for_chunks_without_ts():
    legacy = _raw("legacy", "/old_index.txt", 0.4)
    legacy["metadata"]["last_modified"] = datetime(2026, 9, 23, tzinfo=UTC).isoformat()
    service = _service([legacy])
    assert [x.chunk_id for x in service.search("notes from last week", now=NOW)] == ["legacy"]


def test_temporal_off_ignores_time_phrases():
    old = _raw("old", "/quote_jul.txt", 0.3, ts=datetime(2026, 7, 10, tzinfo=UTC))
    service = _service([old])
    service.temporal = False
    assert [x.chunk_id for x in service.search("mechanic quote last week", now=NOW)] == ["old"]


def test_episodic_query_ranks_what_happened_near_the_anchor():
    t = datetime(2026, 9, 10, 14, 0, tzinfo=UTC)
    chunks = [
        _raw("booking", "/booking.txt", 0.9, ts=t),
        _raw("weather", "/h", 0.8, ts=t - timedelta(minutes=50), file_type="browser_history"),
        _raw("concert", "/h", 0.8, ts=t - timedelta(minutes=20), file_type="browser_history"),
        _raw("after", "/h", 0.1, ts=t + timedelta(minutes=10), file_type="browser_history"),
        _raw("days_before", "/h", 0.1, ts=t - timedelta(days=2), file_type="browser_history"),
    ]
    service = _service(chunks, sims={"booked the flight to Denver": {"booking": 0.05}})
    r = service.retrieve("What was I looking at right before I booked the flight to Denver?", now=NOW)
    assert r.anchor.chunk_id == "booking"
    assert [x.chunk_id for x in r.results] == ["concert", "weather"]
    assert r.window == (t - timescope.EPISODE, t)


def test_episodic_query_with_no_anchor_returns_nothing():
    service = _service([])
    r = service.retrieve("What was I doing before I booked the flight?", now=NOW)
    assert r.results == [] and r.anchor is None and r.nothing_relevant


def test_bridge_entity_pulls_in_a_document_that_never_mentions_the_query(tmp_path):
    kg = _kg(tmp_path, {
        "/family.txt": [("Rohan", "PERSON"), ("Kavya Menon", "PERSON"), ("Seattle", "GPE")],
        "/trail.txt": [("Kavya Menon", "PERSON"), ("Rancho San Antonio", "GPE")],
        "/other_trail.txt": [("Owen", "PERSON"), ("Windy Hill", "GPE")],
    })
    chunks = [_raw("family", "/family.txt", 0.40), _raw("other", "/other_trail.txt", 0.45),
              _raw("trail", "/trail.txt", 0.50)]
    service = _service(chunks, kg=kg)
    service.multihop = False
    order_without = [x.chunk_id for x in service.search("Which trail did my friend's sister recommend?")]
    service.multihop = True
    r = service.retrieve("Which trail did my friend's sister recommend?")
    by_id = {x.chunk_id: x for x in r.results}
    assert order_without.index("other") < order_without.index("trail")
    assert by_id["trail"].score == pytest.approx(0.5 + BRIDGE_BOOST)
    assert [x.chunk_id for x in r.results].index("trail") < [x.chunk_id for x in r.results].index("other")
    assert any("Kavya Menon" in c and "trail.txt" in c for c in r.connections)


def test_entities_in_too_many_documents_are_not_bridges(tmp_path):
    docs = {f"/d{i}.txt": [("San Jose", "GPE")] for i in range(7)}
    kg = _kg(tmp_path, docs)
    chunks = [_raw(f"d{i}", f"/d{i}.txt", 0.3 + i / 100) for i in range(7)]
    service = _service(chunks, kg=kg)
    r = service.retrieve("errands")
    assert all(x.score == pytest.approx(0.7 - i / 100) for i, x in enumerate(r.results))
    assert r.connections == []


def test_path_between_two_named_entities_boosts_the_documents_along_it(tmp_path):
    kg = _kg(tmp_path, {
        "/a.txt": [("Rohan", "PERSON"), ("Kavya Menon", "PERSON")],
        "/b.txt": [("Kavya Menon", "PERSON"), ("Lumen Labs", "ORG")],
        "/c.txt": [("Grace", "PERSON")],
    })
    chunks = [_raw("a", "/a.txt", 0.7), _raw("b", "/b.txt", 0.7), _raw("c", "/c.txt", 0.6)]
    r = _service(chunks, kg=kg).retrieve("How is Rohan connected to Lumen Labs?")
    by_id = {x.chunk_id: x for x in r.results}
    assert by_id["b"].score == pytest.approx(0.3 + DIRECT_BOOST)
    assert by_id["b"].score > by_id["c"].score  # the path lifts its documents above c
    assert any(c.startswith("Rohan -> Kavya Menon -> Lumen Labs") for c in r.connections)


def test_connections_shown_only_when_they_explain_the_top_result(tmp_path):
    kg = _kg(tmp_path, {
        "/a.txt": [("Rohan", "PERSON"), ("Kavya Menon", "PERSON")],
        "/b.txt": [("Kavya Menon", "PERSON"), ("Lumen Labs", "ORG")],
    })
    # /top.txt outranks everything and has no part in the a-b link.
    chunks = [_raw("top", "/top.txt", 0.0), _raw("a", "/a.txt", 0.5), _raw("b", "/b.txt", 0.55)]
    assert _service(chunks, kg=kg).retrieve("mechanic quote").connections == []


def test_nothing_relevant_rules():
    hit = Result("c", "t", "/p", "p", "Document", 0.2, NOW.isoformat())
    assert Retrieval([hit], top_similarity=ABSTAIN_THRESHOLD - 0.01).nothing_relevant
    assert not Retrieval([hit], top_similarity=ABSTAIN_THRESHOLD + 0.01).nothing_relevant
    assert not Retrieval([hit], top_similarity=0.1, entity_match=True).nothing_relevant
    assert Retrieval([]).nothing_relevant


# ---------------------------------------------------------------- answer checking

class BagOfWords:
    """Deterministic stand-in for the embedding model: hashed word counts."""

    def embed_batch(self, texts):
        import zlib
        rows = []
        for t in texts:
            row = [0] * 256
            for w in t.split():
                row[zlib.crc32(w.strip(".,!?[]").lower().encode()) % 256] += 1
            rows.append(row)
        return rows


def test_verify_flags_sentences_not_backed_by_any_excerpt():
    excerpts = ["Tara recommended Noosh Noshery on Castro St. She said the lamb kofta is amazing.",
                "Water heater repair is on Thursday."]
    answer = ("Tara recommended Noosh Noshery on Castro St [1]. "
              "The restaurant also has a rooftop jazz bar open late. Sure!")
    out = faithfulness.verify(answer, excerpts, BagOfWords())
    assert out["total"] == 2  # "Sure!" is too short to be a claim
    first, second = out["sentences"]
    assert first["supported"] and first["excerpt"] == 1
    assert not second["supported"] and second["excerpt"] is None
    assert out["supported"] == 1


def test_refusals_and_empty_answers_have_no_claims():
    assert faithfulness.claims("I could not find that in your documents.") == []
    assert faithfulness.verify("", ["x y z"], BagOfWords())["total"] == 0


# ---------------------------------------------------------------- API

def _result(n=0):
    return Result(f"c{n}", f"content {n}", f"/p{n}.txt", f"p{n}.txt", "Document", 0.8, NOW.isoformat())


def _client():
    from api.main import app
    return TestClient(app, raise_server_exceptions=False)


def test_api_abstains_without_calling_the_llm():
    with patch("api.query.count", return_value=5), \
         patch("api.query.retrieve", return_value=Retrieval([_result()], top_similarity=0.1)), \
         patch("api.query.OllamaService") as llm:
        body = _client().get("/query", params={"q": "car insurance policy number"}).json()
    assert body["response"] == api.query.NOTHING_RELEVANT
    assert len(body["results"]) == 1
    llm.assert_not_called()


def test_api_reports_time_window_and_passes_connections_to_the_llm():
    scope = timescope.parse("book club pick last week", NOW)
    r = Retrieval([_result()], scope=scope, window=(scope.start, scope.end), connections=["A -> B -> C"])
    with patch("api.query.count", return_value=5), \
         patch("api.query.retrieve", return_value=r), \
         patch("api.query.OllamaService") as llm:
        llm.return_value.generate.return_value = "The pick was Klara and the Sun [1]."
        body = _client().get("/query", params={"q": "book club pick last week"}).json()
    assert body["interpretation"] == "Limited to last week (Sep 21 – Sep 27, 2026)."
    assert body["connections"] == ["A -> B -> C"]
    notes = llm.return_value.generate.call_args.kwargs["notes"]
    assert notes == ["Limited to last week (Sep 21 – Sep 27, 2026).", "A -> B -> C"]


def test_stream_sends_results_then_tokens():
    with patch("api.query.count", return_value=5), \
         patch("api.query.retrieve", return_value=Retrieval([_result()], top_similarity=0.9)), \
         patch("api.query.OllamaService") as llm:
        llm.return_value.generate_stream.return_value = iter(["The answer is ", "in excerpt one [1]."])
        text = _client().get("/query/stream", params={"q": "x"}).text
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
    assert [e["type"] for e in events] == ["results", "token", "token", "done"]


def test_anchored_interpretation_names_the_day_not_the_file():
    scope = timescope.parse("What was I reading after I had the call with the recruiter?", NOW)
    anchor = Result("c", "t", "/recruiter_call.txt", "recruiter_call.txt", "Document", 0.5,
                    datetime(2026, 11, 21, 17, 39, tzinfo=UTC).isoformat())
    text = api.query.interpretation(Retrieval([], scope=scope, window=(NOW, NOW), anchor=anchor))
    assert text.startswith("Showing what you were doing after you had the call with the recruiter on Nov 2")
    assert "recruiter_call.txt" not in text


def test_prompt_numbers_excerpts_and_includes_notes():
    from services.ollama import OllamaService
    prompt = OllamaService()._build_prompt("Q?", ["alpha", "beta"], notes=["Rohan -> Kavya"])
    assert "[1]\nalpha" in prompt and "[2]\nbeta" in prompt
    assert "How these excerpts relate:\n- Rohan -> Kavya" in prompt
    assert "cite the excerpt" in prompt


def test_question_words_found_in_a_result_prevent_refusal():
    from services.query import _terms_found, content_terms
    syllabus = {"document": "CMPE 272 syllabus. Grading: homework 30 percent, final project 45 percent."}
    assert content_terms("How much is the final project worth in 272?") == {"final", "project", "worth", "272"}
    assert _terms_found("How much is the final project worth in 272?", [syllabus])  # 3 of 4 words
    assert not _terms_found("What is my student ID number?", [syllabus])
    hit = Result("c", "t", "/p", "p", "Document", 0.3, NOW.isoformat())
    assert not Retrieval([hit], top_similarity=0.3, term_match=True).nothing_relevant


def test_sentence_citing_two_excerpts_is_checked_against_them_together():
    excerpts = ["Designing a rate limiter - System Design Interview",
                "Consistent hashing explained - ByteByteGo"]
    question = "What was I reading after the call with the recruiter?"
    answer = "After the call with the recruiter you read designing a rate limiter [1] and consistent hashing explained [2]."
    out = faithfulness.verify(answer, excerpts, BagOfWords(), threshold=0.6, question=question)
    assert out["supported"] == 1 and out["sentences"][0]["excerpt"] == 1
    made_up = "After the call you studied Kubernetes autoscaling and the CAP theorem [1]."
    assert faithfulness.verify(made_up, excerpts, BagOfWords(), threshold=0.6, question=question)["supported"] == 0


def test_restating_and_meta_sentences_are_not_claims():
    q = "what did i read about transformers yesterday"
    answer = ("You read about transformers yesterday! Specifically, you read about \"The Illustrated Transformer\" [1]. "
              "This excerpt provides information on transformers, so I can tell you that you learned about transformers yesterday.")
    found = faithfulness.claims(answer, q)
    assert found == ['Specifically, you read about "The Illustrated Transformer" [1].']


def test_numbers_and_names_must_appear_in_the_sources():
    excerpts = ["Grading: homework 30 percent, midterm 25 percent, final project 45 percent."]
    q = "How much is the final project worth in 272?"
    right = faithfulness.verify("The final project is worth 45 percent [1].", excerpts, BagOfWords(), threshold=0.3, question=q)
    wrong = faithfulness.verify("The final project is worth 60 percent [1].", excerpts, BagOfWords(), threshold=0.3, question=q)
    assert right["supported"] == 1
    assert wrong["supported"] == 0 and wrong["sentences"][0]["missing"] == ["60"]


def test_now_uses_the_time_zone_the_app_sends():
    from api.query import _now
    assert str(_now("America/Los_Angeles").tzinfo) == "America/Los_Angeles"
    assert _now("Not/AZone").tzinfo is not None  # falls back instead of failing


@pytest.mark.parametrize("query, relation, anchor, label", [
    ("what i was reading about after my call with the recruiter?", "after", "call with the recruiter",
     "after your call with the recruiter"),
    ("What did I look up before the midterm?", "before", "midterm", "before the midterm"),
    ("What was I doing during our trip to Denver?", "around", "trip to Denver", "around the time of your trip to Denver"),
])
def test_events_named_as_nouns_are_anchors(query, relation, anchor, label):
    scope = timescope.parse(query, NOW)
    assert (scope.relation, scope.anchor, scope.label) == (relation, anchor, label)


def test_llm_answers_are_deterministic():
    from services.ollama import OllamaService
    assert OllamaService.OPTIONS == {"temperature": 0, "seed": 0}
