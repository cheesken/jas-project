import json
import logging
from datetime import datetime, timedelta
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import List, Optional

from services import faithfulness
from services.query import Retrieval, retrieve, count, get_embedder
from services.ollama import OllamaService, OllamaUnavailableError, OllamaTimeoutError

logger = logging.getLogger(__name__)
router = APIRouter()

EMPTY_INDEX = "No documents have been indexed yet. Please upload a file first."
NO_MATCHES = "No matches for that query. Try different wording."
NOTHING_RELEVANT = "I couldn't find anything about that in your documents."
LLM_DOWN = "LLM unavailable. Showing raw search results only."
CONTEXT_CHUNKS = 5


class ResultModel(BaseModel):
    chunk_id: str
    content: str
    file_name: str
    source_type: str
    last_modified: str
    score: float
    entities: List[str] = []


class QueryResponse(BaseModel):
    results: List[ResultModel]
    response: str
    # How the query was understood: a time window, or the event it was anchored on.
    interpretation: Optional[str] = None
    # Knowledge-graph links that connect the shown results.
    connections: List[str] = []
    # Per-sentence support check of the answer (see services.faithfulness).
    verification: Optional[dict] = None


def _day(dt: datetime, year: bool = False) -> str:
    # Windows are already in the user's time zone (built from local "now").
    return dt.strftime("%b %d, %Y" if year else "%b %d").replace(" 0", " ")


def interpretation(r: Retrieval) -> Optional[str]:
    if r.scope is None:
        return None
    if r.scope.anchor:
        if r.anchor is None:
            return f"Couldn't find when you {r.scope.anchor}."
        at = datetime.fromisoformat(r.anchor.last_modified).astimezone()
        return (f"Showing what you were doing {r.scope.relation} you {r.scope.anchor} "
                f"(matched \"{r.anchor.file_name}\", {_day(at, True)} {at:%I:%M %p}).")
    start, end = r.window
    last = end - timedelta(seconds=1)
    span = _day(start, True) if start.date() == last.date() else f"{_day(start)} – {_day(last, True)}"
    return f"Limited to {r.scope.label} ({span})."


def _results_payload(r: Retrieval) -> List[dict]:
    # source_path is intentionally NOT exposed — only file_name goes to the frontend.
    return [
        {"chunk_id": x.chunk_id, "content": x.content, "file_name": x.file_name, "source_type": x.source_type,
         "last_modified": x.last_modified, "score": x.score, "entities": x.entities}
        for x in r.results
    ]


def _llm_inputs(r: Retrieval):
    notes = [n for n in [interpretation(r)] if n] + r.connections
    return [x.content for x in r.results[:CONTEXT_CHUNKS]], notes


def _verify(answer: str, excerpts: List[str]) -> Optional[dict]:
    if not faithfulness.claims(answer):
        return None
    try:
        return faithfulness.verify(answer, excerpts, get_embedder())
    except Exception:
        logger.exception("Answer verification failed")
        return None


@router.get("/query", response_model=QueryResponse)
def get_query(
    q: str = Query(..., min_length=1),
    top_k: int = Query(10, ge=1, le=50),
):
    # Detect empty DB. Uses the services.query singleton — do NOT instantiate
    # VectorStore() here directly; that would create a redundant ChromaDB PersistentClient.
    if count() == 0:
        return QueryResponse(results=[], response=EMPTY_INDEX)

    # Whitespace-only queries pass Pydantic's min_length=1 but are rejected by QueryService.
    try:
        r = retrieve(query=q, k=top_k)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    base = {"results": _results_payload(r), "interpretation": interpretation(r), "connections": r.connections}
    if not r.results:
        return QueryResponse(**base, response=NO_MATCHES)
    if r.nothing_relevant:
        return QueryResponse(**base, response=NOTHING_RELEVANT)

    excerpts, notes = _llm_inputs(r)
    try:
        answer = OllamaService().generate(query=q, context_chunks=excerpts, notes=notes)
    except (OllamaUnavailableError, OllamaTimeoutError):
        logger.exception("Ollama call failed; falling back to results-only response")
        return QueryResponse(**base, response=LLM_DOWN)

    return QueryResponse(**base, response=answer, verification=_verify(answer, excerpts))


def _event(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@router.get("/query/stream")
def stream_query(
    q: str = Query(..., min_length=1),
    top_k: int = Query(10, ge=1, le=50),
):
    def event_stream():
        if count() == 0:
            yield _event({"type": "error", "message": EMPTY_INDEX})
            return

        try:
            r = retrieve(query=q, k=top_k)
        except ValueError as e:
            yield _event({"type": "error", "message": str(e)})
            return

        yield _event({"type": "results", "results": _results_payload(r),
                      "interpretation": interpretation(r), "connections": r.connections})

        if not r.results or r.nothing_relevant:
            yield _event({"type": "token", "token": NO_MATCHES if not r.results else NOTHING_RELEVANT})
            yield _event({"type": "done"})
            return

        excerpts, notes = _llm_inputs(r)
        answer = []
        try:
            for token in OllamaService().generate_stream(query=q, context_chunks=excerpts, notes=notes):
                answer.append(token)
                yield _event({"type": "token", "token": token})
        except (OllamaUnavailableError, OllamaTimeoutError):
            logger.exception("Ollama streaming failed")
            yield _event({"type": "token", "token": LLM_DOWN})
            answer = []

        verification = _verify("".join(answer), excerpts) if answer else None
        if verification:
            yield _event({"type": "verification", "verification": verification})
        yield _event({"type": "done"})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
