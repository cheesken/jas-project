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

## Developer setup (macOS)

Use this to run the app from the repo while working on it. To just use the app, see
[Installing the app](#installing-the-app-macos) instead.

### Prerequisites

1. **Homebrew** ([brew.sh](https://brew.sh)).
2. **Node 24 LTS.** Electron 28 is old, so avoid the newest Node release:
   ```bash
   brew install node@24 && brew link node@24
   ```
3. **Docker Desktop:** `brew install --cask docker-desktop`, or the
   [installer](https://www.docker.com/products/docker-desktop/).
4. **Ollama:** `brew install --cask ollama-app`, or the [installer](https://ollama.com/download).

### First run

1. Open **Docker Desktop** and accept its terms. Wait until it says the engine is running:
   `docker compose` won't work before that.
2. Open **Ollama** and pull the model the app uses (4.7 GB):
   ```bash
   ollama pull llama3:8b
   ```
   The smaller `llama3.2:3b` (2 GB) answers about twice as fast. To use it instead, pull it and
   change `OLLAMA_MODEL` in `docker-compose.yml`, which is the only place that sets it.
3. Build and start the backend. The first build takes 10–20 minutes:
   ```bash
   docker compose up -d --build
   ```
   It's ready when `curl localhost:8000/health` returns `{"status":"ok"}`.
4. Install the frontend packages and start the app:
   ```bash
   cd frontend
   npm install
   npm run dev
   ```
   This starts the Vite dev server on `localhost:5173` and opens the app in an Electron window.

### Every day

1. Open Docker Desktop and Ollama.
2. Run `npm run dev` in `frontend/`. The app starts the backend containers itself if they're stopped.

### After `git pull`

The backend code is copied into the Docker images when they're built, so rebuild after every pull.
Otherwise the backend keeps running the old code:

```bash
docker compose up -d --build
```

This takes a minute or two unless `backend/requirements.txt` or `backend/Dockerfile` changed.
If `frontend/package.json` changed, run `npm install` in `frontend/` too.

### Stopping

```bash
docker compose down
```

Your index is kept in `data/`.

### Security note

The backend has no login, and `docker-compose.yml` mounts your home folder read-only so it can read
the files you add. Its ports (8000, 8001 and 6379) also accept connections from other devices on
your network. On shared Wi-Fi, stop the backend when you aren't using it.

## Running tests

The unit tests need Python 3.10 or newer. macOS ships 3.9, so use a virtual environment
(the backend image uses 3.11):

```bash
brew install python@3.11 tesseract   # tesseract is only needed for the image parser tests
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
```

```bash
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

Most of these are set directly in `docker-compose.yml`, so change them there: a `.env` file does
**not** override them. A `.env` file at the repo root only sets the variables marked "`.env`"
below, which `docker-compose.yml` reads.

| Variable | Value in Docker | Description |
|----------|-----------------|-------------|
| `OLLAMA_MODEL` | `llama3:8b` | Ollama model name (e.g. `llama3.2:3b` for faster responses). Set on the `api` service |
| `OLLAMA_URL` | `http://host.docker.internal:11434` | Ollama endpoint |
| `REDIS_URL` | `redis://redis:6379/0` | Celery broker |
| `CHROMA_HOST`, `CHROMA_PORT` | `chroma`, `8000` | ChromaDB server |
| `CHROMA_PATH` | not set | Local ChromaDB folder, used only when `CHROMA_HOST` is not set (e.g. tests) |
| `SQLITE_PATH` | `/data/personal_memory.db` | SQLite file path |
| `KG_PATH` | `/data/kg.json` | Knowledge graph file |
| `EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | Sentence transformer model |
| `NER_MODEL` | `en_core_web_sm` (default) | spaCy model for entity extraction (see `.env.example`) |
| `WATCH_DIRS` | `.env`, empty | Comma-separated folders for the file watcher |
| `JAS_DATA_DIR` | `.env`, `./data` | Where the index is stored |
| `ABSTAIN_THRESHOLD` | `0.45` (default) | Minimum relevance before the app answers instead of saying it found nothing |
| `BROWSER_HISTORY_MAX_ENTRIES` | `5000` (default) | Most browser history entries read per import |

@https://github.com/cheesken/jas-project