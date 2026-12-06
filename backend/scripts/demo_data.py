"""
Load the memory-benchmark documents into the running app, timed relative to now.

    python backend/scripts/demo_data.py            # writes ~/jas-demo and ingests it
    python backend/scripts/demo_data.py --no-ingest

The scenarios in benchmark/memory_scenarios.py are dated around Sep 30, 2026.
Every timestamp is shifted so that date becomes "now", so "last week" and
"before I booked the flight" mean the same thing today. Prints the questions
to try; a calendar question is listed only if its answer still falls inside
the window today (month-based ones can drift out).

Needs the stack running (docker compose up -d). Files go under your home
folder because that's what the containers can read.
"""
import argparse
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from benchmark import corpus  # noqa: E402
from benchmark.memory_scenarios import MEMORY_SCENARIOS  # noqa: E402
from services import timescope  # noqa: E402

API = "http://localhost:8000"
TYPES = {"note": "txt", "email": "txt", "pdf": "pdf"}


def shifted(at: str, shift) -> datetime:
    return datetime.fromisoformat(at).replace(tzinfo=timezone.utc) + shift


def write(out: str, now: datetime) -> list:
    shift = now - corpus.BASE_TIME
    files, visits = [], []
    for folder in ("notes", "emails", "docs", "browser"):
        os.makedirs(os.path.join(out, folder), exist_ok=True)
    for s in MEMORY_SCENARIOS:
        for d, _ in s["docs"]:
            when = shifted(d["at"], shift)
            if d["type"] == "history":
                visits.append(dict(d, at=when.astimezone(timezone.utc).replace(tzinfo=None).isoformat()))
                continue
            path = os.path.join(out, corpus.doc_id(d))
            if d["type"] == "pdf":
                corpus._write_pdf(path, d["text"])
            else:
                header = (f"From: {d['sender']}\nTo: {corpus.ME}\nDate: {when:%a, %d %b %Y %H:%M}\nSubject: {d['subject']}\n\n"
                          if d["type"] == "email" else "")
                with open(path, "w", encoding="utf-8") as f:
                    f.write(header + d["text"] + "\n")
            os.utime(path, (when.timestamp(), when.timestamp()))
            files.append((path, TYPES[d["type"]]))
    history = os.path.join(out, "browser", "History")
    if os.path.exists(history):
        os.remove(history)
    corpus._write_history(history, visits)
    files.append((history, "browser_history"))
    return files


def ingest(files: list) -> None:
    for path, file_type in files:
        body = json.dumps({"file_path": path, "file_type": file_type, "force": True}).encode()
        req = urllib.request.Request(f"{API}/ingest", data=body, headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=30).read()
        except urllib.error.HTTPError as e:
            print(f"  {os.path.basename(path)}: HTTP {e.code} {e.read()[:120]!r}")
        except urllib.error.URLError:
            sys.exit(f"Can't reach the backend at {API}. Start Docker Desktop, run "
                     "`docker compose up -d --build`, wait for http://localhost:8000/status, then rerun this.")
    print(f"Queued {len(files)} files. Watch the status panel until indexing finishes.")


def questions(now: datetime) -> None:
    shift = now - corpus.BASE_TIME
    print("\nQuestions to try:")
    for s in MEMORY_SCENARIOS:
        if s["kind"] == "temporal":
            scope = timescope.parse(s["query"], now)
            answer = next(d for d, g in s["docs"] if g == 2)
            if not (scope.start <= shifted(answer["at"], shift) < scope.end):
                continue  # this month-based phrase doesn't line up today
        print(f"  [{s['kind']}] {s['query']}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.path.expanduser("~/jas-demo"))
    ap.add_argument("--no-ingest", action="store_true")
    args = ap.parse_args()
    now = datetime.now().astimezone()
    files = write(args.out, now)
    print(f"Wrote {len(files)} files to {args.out}")
    if not args.no_ingest:
        ingest(files)
    questions(now)


if __name__ == "__main__":
    main()
