# Retrieval and latency benchmarks (sprints 10A and 10B)

Both benchmarks run the production pipeline (the real `ingest_task` and
`QueryService`) inside the backend image, against a throwaway index in a temp
directory. They never touch `data/` or the running stack.

Run from the repo root after `docker compose build`:

```bash
# 10A: NDCG@10, P@5 and MRR for BM25, semantic, and semantic + knowledge graph
docker run --rm -v "$PWD":/repo -w /repo/backend -e PYTHONPATH=/repo/backend \
  jas-project-api python -m benchmark.retrieval --size 500

# 10B: US-NF-02 query latency on 1,000 documents (needs Ollama running on the host)
docker run --rm -v "$PWD":/repo -w /repo/backend -e PYTHONPATH=/repo/backend \
  -e OLLAMA_URL=http://host.docker.internal:11434 \
  jas-project-api python -m benchmark.latency --size 1000 --per-kind 5
```

Each writes a JSON and a Markdown report to `results/`.

```bash
# Memory benchmark: time-scoped, episodic, multi-hop and unanswerable queries
docker run --rm -v "$PWD":/repo -w /repo/backend -e PYTHONPATH=/repo/backend \
  jas-project-api python -m benchmark.memory --size 500
# add --llm (and -e OLLAMA_URL=http://host.docker.internal:11434) to also
# generate real answers with the local LLM and check them sentence by sentence
```

## Test set

`scenarios.py` holds the 50 queries (14 single keyword, 14 multi-word phrase,
22 natural-language questions) over a persona's personal data. `corpus.py`
turns them into real files (notes, plain-text email exports, PDFs and a Chrome
`History` database) that go through the normal parsers.

Every query has four relevant documents, graded as in workbook 7.2:

| Grade | Document | Example for "Which restaurant did Tara recommend?" |
| --- | --- | --- |
| 2 | The answer, written by hand | Note: "Tara recommended Noosh Noshery on Castro St…" |
| 1 | A related document, written by hand | Browser visit: "Noosh Noshery - Menu - Yelp" |
| 1 | Two generated mentions of the topic | A to-do note and a reminder email about the Noosh Noshery dinner |

The other documents are distractors on similar everyday themes (other
restaurants, appointments, bills, web pages), generated from a fixed seed.
Each scenario lists guard words (Tara, Noosh); a distractor containing any
guard word is regenerated, so distractors are never relevant to a query.

Because each query has four relevant documents, the best possible P@5 is 0.80.

## Limits

- Relevance is assigned by construction, not by two independent annotators as
  workbook 7.2 describes. `qrels.json` (written next to the corpus) can be
  exported for a human pass on a sample to measure agreement.
- The corpus is synthetic. It is designed to be hard in realistic ways
  (paraphrased questions, same-genre distractors), but real personal data is
  messier and longer.
- Email is ingested as plain text; `.eml` parsing (US-F-05) isn't built.
- Latency depends heavily on the machine: the local LLM shares memory with
  Docker and everything else running.

## Memory benchmark (`memory.py`)

Plain semantic search answers "which documents match these words". A memory
system also gets asked *when* ("the mechanic's quote last week"), *what else
was happening* ("what was I reading before I booked the flight?"), questions
whose answer never mentions the subject ("which trail did Vikram's sister
recommend?" — answered by a note about Kavya Menon), and questions it simply
has no answer to. `memory_scenarios.py` adds 34 such queries and 62
timestamped documents on top of the 500-document corpus above. The base files'
times are spread over the 120 days before the query date (Sep 30, 2026).

| Kind | Queries | What makes it hard |
| --- | --- | --- |
| temporal | 10 | Two near-identical documents from different times; only the time phrase picks the right one |
| episodic | 6 | Answer pages share no words with the question; they are only near the anchor event in time |
| multihop | 8 | The answer document never names the query's subject; a second document links them, plus a near-miss distractor |
| unanswerable | 10 | Nothing in the corpus answers it |

Ablation ladder: `semantic+kg` is the system before this work; `+temporal`
adds time scopes and episodic search (`services/timescope.py`), `+multihop`
adds graph paths, bridges and person-name resolution (`services/query.py`,
`services/graph.py`), `full` is both.

Results ([memory_500.md](results/memory_500.md)):

| NDCG@10 | original 50 | temporal | episodic | multihop |
| --- | --- | --- | --- | --- |
| bm25 | 0.757 | 0.617 | 0.362 | 0.690 |
| semantic+kg (before) | 0.841 | 0.684 | 0.330 | 0.723 |
| full | 0.844 | 0.900 | 0.818 | 0.787 |

- The new stages cost nothing on the original 50 queries (0.841 before, 0.844 after). On the
  original 500-document benchmark (`retrieval.py`) the full system scores 0.856, as before.
  Multi-hop bridges follow entities in the top result only: following the top 3 scored 0.802
  on multi-hop but cost ordinary queries (0.852 -> 0.847 on the original benchmark).
- Abstention refuses only when similarity is below 0.45 *and* no top-3 result contains half of
  the question's topic words (similarity alone refused long, relevant documents such as a syllabus).
  At the default threshold 0.45: 9/10 unanswerable queries get
  "not in your documents"; 3/74 answerable ones are wrongly refused (their
  results are still shown).
- Answer checking (`services/faithfulness.py`, evaluated here but **not used in the app**: in practice
  its warnings were mostly about harmless wording, and unanswerable questions are already refused) flags a sentence when it contains a number or name
  absent from the sources, or when its meaning is far from them (similarity below 0.4). It accepts
  136/136 sentences from the retrieved answer, and wrongly accepts 6/141 from unrelated documents
  and 5/25 from same-topic documents that weren't retrieved. A stricter 0.6 threshold rejected all
  of those, but in the app it also flagged harmless background the model adds ("an article about
  the transformer model in deep learning"), so the app uses 0.4 and relies on the fact check for
  wrong numbers, names and dates.

Known failures and limits:

- t06 ("committee meeting notes this month"): the time filter works, but the
  embedding model scores the note at 0.22 against the query, below unrelated
  documents in the window.
- e05 ("pages I visited before I submitted the scholarship application"): the
  anchor search matches the scholarship FAQ page (0.63) over the submission
  email (0.60), so the window ends before the pages it should contain.
- The abstention and support thresholds were chosen on this same query set; a
  held-out set would give an unbiased estimate.
- Supported sentences in the answer-checking test are copied from the source,
  which is easier than checking an LLM's paraphrase; `--llm` measures that,
  but needs Ollama.
- Vector search asks Chroma for at least 100 candidates (`MIN_CANDIDATES`). Its HNSW index
  is approximate and, asked for a single result, returned a 0.36 match over the true best
  0.50, which made episodic anchors (and run-to-run numbers) unstable.
- The base corpus's q33 rent receipt is dated Sep 1 (`PINNED_TIMES`): its text
  says October, but the queries are asked on Sep 30, and "this month" must
  contain it.
