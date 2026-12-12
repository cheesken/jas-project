# Personal Memory System (POC)

A privacy-preserving personal memory system with semantic retrieval over PDFs. Runs entirely on macOS — no data leaves the device.

Group: Ananya Makwana, Jahnavi Kedia, FNU Shamathmika · Mentor: Gopinath Vinodh.

## Installing the app (macOS)

Build the installer (Apple silicon; add `--x64` to the `dist` script for Intel Macs):

```bash
cd frontend && npm install && npm run dist   # -> "Personal Memory.dmg" in the repo root
```

Each build replaces `Personal Memory.dmg` at the repo root, so pulling the repo gets the latest installer.

To install: open the `.dmg` and drag **Personal Memory** to Applications. The
first launch walks through what's missing:

1. **Docker Desktop** and **Ollama** must be installed (the app links to both).
   They can't be bundled: Docker Desktop needs its own installer and license.
2. On first start the app builds the search service image (10–20 minutes, needs internet once).
3. It offers to download the language model (4.7 GB) with a progress bar.

After that everything runs offline. The installed app keeps its index in
`~/Library/Application Support/Personal Memory/data`, separate from the repo's `data/`.
The app isn't code-signed, so on another Mac the first open needs right-click > Open
(or System Settings > Privacy & Security > Open Anyway).

## Running the project

**Prerequisites:** Docker Desktop, Ollama running natively with a model pulled.

```bash
# Faster responses (~2x), smaller download (2 GB)
ollama pull llama3.2:3b

# OR Higher quality, slower (4.7 GB)
ollama pull llama3:8b

docker compose up -d --build
```

To switch models, set `OLLAMA_MODEL` in `docker-compose.yml` (default: `llama3:8b`).

The API will be available at `http://localhost:8000`.

## Running tests

```bash
# Install dependencies
pip install -r backend/requirements.txt

# Unit tests — no Docker or Ollama required
pytest tests/ -m "not slow"

# Full integration test — requires Docker and Ollama
pytest tests/test_integration.py -v -s

# Acceptance tests for US-F-08 / US-F-09 against the running stack (docker compose up -d)
docker run --rm --network jas-project_default -v "$HOME:$HOME" -v "$PWD":/repo -w /repo \
  -e PYTHONPATH=/repo/backend -e ACCEPTANCE_API_URL=http://api:8000 \
  -e ACCEPTANCE_DIR="$HOME/.jas-acceptance" jas-project-api \
  python -m pytest tests/acceptance -m acceptance -v -p no:cacheprovider

# Acceptance tests for US-F-01 – US-F-04 (50-file + 20-image ingestion corpus)
docker run --rm --network jas-project_default -v "$HOME:$HOME" -v "$PWD":/repo -w /repo \
  -e PYTHONPATH=/repo/backend -e ACCEPTANCE_API_URL=http://api:8000 \
  -e ACCEPTANCE_DIR="$HOME/.jas-acceptance" jas-project-api \
  python -m pytest tests/acceptance/test_ingestion_acceptance.py -m acceptance -v -p no:cacheprovider

# UI acceptance test (US-F-09 result cards) in the real Electron app
cd frontend && npm run test:e2e
```

Retrieval (10A), latency (10B) and memory benchmarks: see [backend/benchmark/README.md](backend/benchmark/README.md).

Time-scoped search uses a numeric `ts` stored on each chunk at ingest. Chunks indexed before it existed fall back to `last_modified`; `POST /reindex` adds it everywhere.

`pyproject.toml` adds `backend/` to `sys.path`, so imports like `from services.db import SQLiteDB` resolve without any `PYTHONPATH` export.

## Modules

| Path | Owner | Notes |
|------|-------|-------|
| `backend/api/main.py` | Shamathmika | FastAPI app, router wiring, lifespan |
| `backend/api/ingest.py` | Ananya | `POST /ingest` (`force` re-runs an indexed file), `GET /ingest/{job_id}`, `POST /reindex` (re-runs every indexed file) |
| `backend/api/query.py` | Shamathmika | `GET /query`, `GET /query/stream`: abstains when nothing relevant is found, reports the time window or anchor event, and graph connections passed to the LLM |
| `backend/api/status.py` | Jahnavi | `GET /status` |
| `backend/parsers/base.py` | Ananya | `Chunk`, `ParseError` |
| `backend/parsers/pdf.py` | Ananya | `parse_pdf()` |
| `backend/parsers/text.py` | Jahnavi | `parse_txt()` |
| `backend/parsers/browser_history.py` | Jahnavi | `parse_browser_history()` (Chrome and Safari, detected from the database; read from a temp copy) |
| `backend/services/embedding.py` | Ananya | `EmbeddingService` |
| `backend/services/vector_store.py` | Jahnavi | ChromaDB adapter |
| `backend/services/db.py` | Jahnavi | SQLite adapter |
| `backend/services/query.py` | Jahnavi | `QueryService`, `Result`, `search()`, `retrieve()`, `count()`; time-scoped and episodic search, multi-hop graph paths and bridges |
| `backend/services/timescope.py` | Shamathmika | Time phrases ("last week", "in July", "before I booked…") to search windows |
| `backend/services/faithfulness.py` | Shamathmika | Per-sentence answer checker, evaluated in the memory benchmark; not used by the app |
| `backend/services/ollama.py` | Shamathmika | `OllamaService`, error classes |
| `backend/worker/celery_app.py` | Jahnavi | Celery configuration |
| `backend/worker/tasks.py` | Jahnavi | `ingest_task` |
| `backend/scripts/init_db.py` | Shamathmika | Standalone DB initializer |
| `backend/benchmark/` | Jahnavi | Retrieval benchmark (NDCG@10, P@5, MRR vs BM25) and query latency benchmark |
| `backend/benchmark/memory.py` | Shamathmika | Memory benchmark: temporal, episodic, multi-hop and unanswerable queries, abstention and answer checking |
| `backend/scripts/eval_ner.py` | Jahnavi | NER precision/recall/F1 on `tests/fixtures/ner_eval.jsonl` |
| `backend/Dockerfile` | Shamathmika | |
| `backend/requirements.txt` | Shamathmika | Pinned dependencies |
| `docker-compose.yml` | Shamathmika | redis, api, worker services |
| `.env.example` | Shamathmika | Environment variable reference |
| `pyproject.toml` | Jahnavi | pytest config, adds `backend/` to `sys.path` |
| `frontend/package.json` | Ananya | Electron + React + Vite |
| `frontend/electron/main.js`, `preload.js` | Ananya | Electron main process, IPC |
| `frontend/src/App.jsx`, `index.jsx` | Ananya | Screen state machine |
| `frontend/src/screens/HomeScreen.jsx` | Ananya | |
| `frontend/src/screens/SearchResultsScreen.jsx` | Ananya | |
| `frontend/src/ingest.js` | Jahnavi | Shared upload + Chrome history import |
| `frontend/src/components/ResultCard.jsx` | Jahnavi | Search result card |
| `frontend/src/components/SearchBar.jsx` | Ananya | |
| `frontend/src/components/Toast.jsx` | Ananya | |
| `tests/test_parser.py` | Ananya | |
| `tests/test_embedding.py` | Ananya | |
| `tests/test_ingest_api.py` | Ananya | |
| `tests/test_vector_store.py` | Jahnavi | |
| `tests/test_db.py` | Jahnavi | |
| `tests/test_query.py` | Jahnavi | |
| `tests/test_worker.py` | Jahnavi | |
| `tests/test_status_api.py` | Jahnavi | |
| `tests/test_text_parser.py` | Jahnavi | |
| `tests/test_benchmark.py` | Jahnavi | |
| `tests/acceptance/` | Jahnavi | US-F-08 / US-F-09 against the live stack |
| `frontend/e2e/` | Jahnavi | Playwright UI test for result cards |
| `tests/test_browser_history_parser.py` | Jahnavi | |
| `tests/test_ollama.py` | Shamathmika | |
| `tests/test_query_api.py` | Shamathmika | |
| `tests/test_integration.py` | Shamathmika | |

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `REDIS_URL` | `redis://redis:6379/0` | Celery broker |
| `CHROMA_PATH` | `/data/chroma` | ChromaDB persist directory |
| `SQLITE_PATH` | `/data/personal_memory.db` | SQLite file path |
| `OLLAMA_URL` | `http://host.docker.internal:11434` | Ollama endpoint |
| `OLLAMA_MODEL` | `llama3:8b` | Ollama model name (e.g. `llama3.2:3b` for faster responses) |
| `EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | Sentence transformer model |

Copy `.env.example` to `.env` to override any of these locally.
