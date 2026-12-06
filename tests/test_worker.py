from unittest.mock import MagicMock, patch

import chromadb.errors
import pytest
import redis.exceptions
from celery.exceptions import Retry

import worker.tasks as tasks_module
from parsers.base import Chunk, ParseError


@pytest.fixture(autouse=True)
def eager_celery():
    from worker.celery_app import celery_app
    celery_app.conf.task_always_eager = True
    celery_app.conf.task_eager_propagates = True
    yield
    celery_app.conf.task_always_eager = False
    celery_app.conf.task_eager_propagates = False


@pytest.fixture(autouse=True)
def reset_singletons():
    tasks_module._embedder = None
    tasks_module._store = None
    tasks_module._db = None
    tasks_module._ner = None
    yield
    tasks_module._embedder = None
    tasks_module._store = None
    tasks_module._db = None
    tasks_module._ner = None


@pytest.fixture(autouse=True)
def mock_kg():
    mock = MagicMock()
    mock.upsert_entity.side_effect = lambda n, t, s: f"{t}:{n.lower()}"
    mock.locked.return_value.__enter__ = MagicMock(return_value=mock)
    mock.locked.return_value.__exit__ = MagicMock(return_value=False)
    with patch("worker.tasks.KnowledgeGraph", return_value=mock):
        yield mock


def _chunk(idx: int) -> Chunk:
    return Chunk(
        id=f"c{idx}",
        content=f"chunk {idx} text",
        token_count=10,
        chunk_index=idx,
        start_char=0,
        end_char=10,
        page_number=1,
    )


def _seed_job(db, job_id="job-1", retry_count=0, file_type="pdf", file_path="/tmp/sample.pdf"):
    db.get_job.return_value = {
        "job_id": job_id,
        "file_path": file_path,
        "file_name": file_path.rsplit("/", 1)[-1],
        "file_type": file_type,
        "file_size": 1024,
        "file_hash": "h",
        "status": "PENDING",
        "error_message": None,
        "chunk_count": 0,
        "retry_count": retry_count,
        "created_at": "2026-05-01T00:00:00+00:00",
        "updated_at": "2026-05-01T00:00:00+00:00",
        "completed_at": None,
    }


def _make_ner_mock(entities=None):
    ner = MagicMock()
    ner.extract.return_value = entities or []
    return ner


def _patch_services(db, embedder, store, ner=None):
    if ner is None:
        ner = _make_ner_mock()
    return patch.multiple(
        tasks_module,
        _db=db,
        _store=store,
        _embedder=embedder,
        _ner=ner,
    )


def _statuses(db):
    return [call.args[1] for call in db.update_status.call_args_list]


def test_happy_path_runs_full_state_machine():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db)
    chunks = [_chunk(0), _chunk(1), _chunk(2)]
    vectors = [[0.0] * 384 for _ in chunks]
    embedder.embed_batch.return_value = vectors

    with patch("worker.tasks.parse_pdf", return_value=chunks), \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    assert _statuses(db) == ["PROCESSING", "CHUNKING", "EMBEDDING", "COMPLETED"]
    final_call = db.update_status.call_args_list[-1]
    assert final_call.args == ("job-1", "COMPLETED")
    assert final_call.kwargs["chunk_count"] == 3
    assert "completed_at" in final_call.kwargs
    store.add.assert_called_once()


def test_file_not_found_marks_failed_no_retry():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db)

    with patch("worker.tasks.parse_pdf", side_effect=FileNotFoundError("missing.pdf")), \
         _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    statuses = _statuses(db)
    assert statuses[-1] == "FAILED"
    assert "FileNotFoundError" in db.update_status.call_args_list[-1].kwargs["error_message"]
    assert "PENDING" not in statuses[1:]  # no retry-induced PENDING transition


def test_parse_error_marks_failed():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db)

    with patch("worker.tasks.parse_pdf", side_effect=ParseError("bad pdf")), \
         _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    last = db.update_status.call_args_list[-1]
    assert last.args[1] == "FAILED"
    assert "ParseError" in last.kwargs["error_message"]


def test_empty_chunks_marks_failed_with_value_error():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db)

    with patch("worker.tasks.parse_pdf", return_value=[]), \
         _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    last = db.update_status.call_args_list[-1]
    assert last.args[1] == "FAILED"
    assert "ValueError" in last.kwargs["error_message"]


def test_transient_redis_error_triggers_retry():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db, retry_count=0)

    embedder.embed_batch.side_effect = redis.exceptions.RedisError("simulated")

    with patch("worker.tasks.parse_pdf", return_value=[_chunk(0)]), \
         _patch_services(db, embedder, store), \
         pytest.raises(Retry):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    pending_calls = [
        call for call in db.update_status.call_args_list
        if call.args[1] == "PENDING"
    ]
    assert len(pending_calls) == 1
    assert pending_calls[0].kwargs["retry_count"] == 1
    assert "simulated" in pending_calls[0].kwargs["error_message"]


def test_missing_job_logs_and_returns():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    db.get_job.return_value = None

    with _patch_services(db, embedder, store):
        result = tasks_module.ingest_task.apply(args=["nope"]).get()

    assert result is None
    db.update_status.assert_not_called()


def test_chunk_count_persisted_correctly():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db)
    chunks = [_chunk(i) for i in range(7)]
    embedder.embed_batch.return_value = [[0.0] * 384 for _ in chunks]

    with patch("worker.tasks.parse_pdf", return_value=chunks), \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    assert db.update_status.call_args_list[-1].kwargs["chunk_count"] == 7


def test_transient_chroma_error_triggers_retry():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db, retry_count=0)

    chunks = [_chunk(0)]
    embedder.embed_batch.return_value = [[0.0] * 384]
    store.add.side_effect = chromadb.errors.ChromaError("simulated chroma failure")

    with patch("worker.tasks.parse_pdf", return_value=chunks), \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store), \
         pytest.raises(Retry):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    pending_calls = [
        call for call in db.update_status.call_args_list
        if call.args[1] == "PENDING"
    ]
    assert len(pending_calls) == 1
    assert pending_calls[0].kwargs["retry_count"] == 1
    assert "simulated chroma failure" in pending_calls[0].kwargs["error_message"]


def test_embedding_state_skipped_on_permanent_error_before_embed():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db)
    embedder.embed_batch.side_effect = ValueError("bad embedding input")

    with patch("worker.tasks.parse_pdf", return_value=[_chunk(0)]), \
         _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    statuses = _statuses(db)
    assert "EMBEDDING" not in statuses
    assert statuses[:2] == ["PROCESSING", "CHUNKING"]
    assert statuses[-1] == "FAILED"


def test_image_job_routes_to_image_parser():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db, file_type="image", file_path="/tmp/shot.png")
    chunks = [_chunk(0)]
    embedder.embed_batch.return_value = [[0.0] * 384]

    with patch("worker.tasks.parse_image", return_value=chunks) as mock_image, \
         patch("worker.tasks.parse_pdf") as mock_pdf, \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    mock_image.assert_called_once_with("/tmp/shot.png")
    mock_pdf.assert_not_called()
    assert _statuses(db)[-1] == "COMPLETED"
    metadatas = store.add.call_args.args[2]
    assert metadatas[0]["file_type"] == "image"


def test_image_placeholder_chunk_is_stored_and_completes():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db, file_type="image", file_path="/tmp/blank.png")
    placeholder = Chunk(
        id="p0",
        content="[Image: no readable text detected]",
        token_count=0,
        chunk_index=0,
        start_char=0,
        end_char=34,
        page_number=None,
    )
    embedder.embed_batch.return_value = [[0.0] * 384]

    with patch("worker.tasks.parse_image", return_value=[placeholder]), \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    store.add.assert_called_once()
    assert store.add.call_args.args[0] == [placeholder]
    last = db.update_status.call_args_list[-1]
    assert last.args[1] == "COMPLETED"
    assert last.kwargs["chunk_count"] == 1


def test_unsupported_file_type_marks_failed():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db, file_type="docx")

    with _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    last = db.update_status.call_args_list[-1]
    assert last.args[1] == "FAILED"
    assert "Unsupported file type" in last.kwargs["error_message"]
    store.add.assert_not_called()


def test_txt_job_routes_to_txt_parser():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db, file_type="txt", file_path="/tmp/notes.txt")
    embedder.embed_batch.return_value = [[0.0] * 384]

    with patch("worker.tasks.parse_txt", return_value=[_chunk(0)]) as mock_txt, \
         patch("worker.tasks.parse_pdf") as mock_pdf, \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    mock_txt.assert_called_once_with("/tmp/notes.txt")
    mock_pdf.assert_not_called()
    assert _statuses(db)[-1] == "COMPLETED"
    assert store.add.call_args.args[2][0]["file_type"] == "txt"


def test_browser_history_chunk_metadata_overrides_file_defaults():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    history = "/Users/jane/Library/Application Support/Google/Chrome/Default/History"
    _seed_job(db, file_type="browser_history", file_path=history)
    visit = _chunk(0)
    visit.metadata = {
        "last_modified": "2026-03-15T19:00:00+00:00",
        "url": "https://yelp.com/biz/noosh",
        "title": "Noosh Noshery",
        "visit_count": 3,
        "browser_type": "chrome",
        # A parser must not be able to redirect a chunk to another source.
        "source_path": "/elsewhere",
        "file_type": "pdf",
    }
    plain = _chunk(1)
    embedder.embed_batch.return_value = [[0.0] * 384, [0.0] * 384]

    with patch("worker.tasks.parse_browser_history", return_value=[visit, plain]), \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    first, second = store.add.call_args.args[2]
    assert first == {
        "chunk_index": 0,
        "last_modified": "2026-03-15T19:00:00+00:00",
        "url": "https://yelp.com/biz/noosh",
        "title": "Noosh Noshery",
        "visit_count": 3,
        "browser_type": "chrome",
        "source_path": history,
        "file_type": "browser_history",
        "ts": 1773601200,  # numeric copy of the visit time, for time-scoped search
    }
    assert second["last_modified"] == "2024-05-01T00:00:00+00:00"
    assert second["ts"] == 1714521600
    assert "url" not in second
    assert _statuses(db)[-1] == "COMPLETED"


def test_reingest_replaces_existing_chunks_for_path():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db)
    embedder.embed_batch.return_value = [[0.0] * 384]
    calls = MagicMock()
    calls.attach_mock(store.delete, "delete")
    calls.attach_mock(store.add, "add")

    with patch("worker.tasks.parse_pdf", return_value=[_chunk(0)]), \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    assert [c[0] for c in calls.mock_calls] == ["delete", "add"]
    store.delete.assert_called_once_with("/tmp/sample.pdf")


def test_parse_failure_does_not_delete_existing_chunks():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db)

    with patch("worker.tasks.parse_pdf", side_effect=ParseError("bad pdf")), \
         _patch_services(db, embedder, store):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    store.delete.assert_not_called()


# ---------- NER + KG integration tests ----------


def test_ner_extracts_and_upserts_entities(mock_kg):
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db)
    chunks = [_chunk(0), _chunk(1)]
    embedder.embed_batch.return_value = [[0.0] * 384, [0.0] * 384]
    ner = _make_ner_mock([("Tara", "PERSON"), ("Google", "ORG")])

    with patch("worker.tasks.parse_pdf", return_value=chunks), \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store, ner):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    assert ner.extract.call_count == 2  # once per chunk
    assert mock_kg.upsert_entity.call_count == 4  # 2 entities x 2 chunks
    mock_kg.link_cooccurring.assert_called_once()  # once for whole document
    assert _statuses(db)[-1] == "COMPLETED"


def test_ner_no_entities_skips_kg_linking(mock_kg):
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db)
    chunks = [_chunk(0)]
    embedder.embed_batch.return_value = [[0.0] * 384]
    ner = _make_ner_mock([])

    with patch("worker.tasks.parse_pdf", return_value=chunks), \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store, ner):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    mock_kg.upsert_entity.assert_not_called()
    mock_kg.link_cooccurring.assert_not_called()
    assert _statuses(db)[-1] == "COMPLETED"


def test_browser_history_links_per_chunk_not_per_file(mock_kg):
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    history = "/Users/jane/Library/Application Support/Google/Chrome/Default/History"
    _seed_job(db, file_type="browser_history", file_path=history)
    chunks = [_chunk(0), _chunk(1)]
    embedder.embed_batch.return_value = [[0.0] * 384, [0.0] * 384]
    ner = _make_ner_mock([("Tara", "PERSON")])

    with patch("worker.tasks.parse_browser_history", return_value=chunks), \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store, ner):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    # browser_history: link_cooccurring called per chunk, not once for file
    assert mock_kg.link_cooccurring.call_count == 2
    assert _statuses(db)[-1] == "COMPLETED"


def test_reingest_removes_old_graph_contribution_before_upserting(mock_kg):
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db)
    embedder.embed_batch.return_value = [[0.0] * 384]
    ner = _make_ner_mock([("Tara", "PERSON")])

    with patch("worker.tasks.parse_pdf", return_value=[_chunk(0)]), \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store, ner):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    calls = [c[0] for c in mock_kg.mock_calls if c[0] in ("remove_document", "upsert_entity")]
    assert calls[0] == "remove_document"
    mock_kg.remove_document.assert_called_once_with("/tmp/sample.pdf")


def test_browser_history_ner_reads_page_title_not_url():
    db = MagicMock()
    embedder = MagicMock()
    store = MagicMock()
    _seed_job(db, file_type="browser_history", file_path="/Chrome/History")
    visit = _chunk(0)
    visit.content = "Priya Sharma - Google | LinkedIn · https://www.linkedin.com/in/priya"
    visit.metadata = {"title": "Priya Sharma - Google | LinkedIn", "url": "https://www.linkedin.com/in/priya"}
    embedder.embed_batch.return_value = [[0.0] * 384]
    ner = _make_ner_mock([])

    with patch("worker.tasks.parse_browser_history", return_value=[visit]), \
         patch("worker.tasks.os.path.getmtime", return_value=1714521600.0), \
         _patch_services(db, embedder, store, ner):
        tasks_module.ingest_task.apply(args=["job-1"]).get()

    ner.extract.assert_called_once_with("Priya Sharma - Google | LinkedIn", source="title")
