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
WATCHER_POLL_SECONDS = 5
TYPES = {"note": "txt", "email": "txt", "pdf": "pdf"}

# College files for the demo video, dated relative to now: (path, days ago, text).
COLLEGE_FILES = [
    ("docs/cmpe272_syllabus.pdf", 60,
     "CMPE 272 Enterprise Software Platforms, Fall 2026. Syllabus. Instructor: Professor Elena Lindqvist. "
     "Midterm exam on October 21. Final project demo on December 14. Grading: homework 30 percent, "
     "midterm 25 percent, final project 45 percent. Late homework loses 10 percent per day."),
    ("docs/cmpe272_lecture09_midterm_review.pdf", 50,
     "CMPE 272 Lecture 9: Midterm review. The midterm is open notes, 75 minutes long, and covers lectures 1 to 8. "
     "Expect two system design questions and ten short answer questions on REST, microservices and message queues."),
]
# A screenshot (indexed with OCR): (path, days ago, lines of text).
COLLEGE_SCREENSHOT = ("screenshots/canvas_hw4.png", 3, [
    "CMPE 272 Homework 4 is due Friday, December 11 at 11:59 PM.",
    "Topic: microservices with Kafka.",
    "Submit your GitHub link on Canvas.",
])
# Browser visits from yesterday evening: (title, url, hour of day).
COLLEGE_VISITS = [
    ("Attention Is All You Need - arXiv", "https://arxiv.org/abs/1706.03762", 21),
    ("The Illustrated Transformer - Jay Alammar", "https://jalammar.github.io/illustrated-transformer/", 22),
]
# Not indexed up front: added live during the demo (Upload Files, and a drag into the watched folder).
LIVE_FILES = [
    ("study_group.txt",
     "CMPE 272 midterm study group moved to Thursday at 6 PM in King Library, room 255. Bring the lecture 9 review sheet."),
    ("midterm_result.txt",
     "Got my CMPE 272 midterm back today: 88 out of 100. Lost points on the Kafka partitioning question."),
]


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
    files += write_college(out, now)
    for d in college_visits(now):
        visits.append(d)

    history = os.path.join(out, "browser", "History")
    if os.path.exists(history):
        os.remove(history)
    corpus._write_history(history, visits)
    files.append((history, "browser_history"))
    return files


def write_college(out: str, now: datetime) -> list:
    from datetime import timedelta
    from PIL import Image, ImageDraw, ImageFont

    files = []
    for rel, days, text in COLLEGE_FILES:
        path = os.path.join(out, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        corpus._write_pdf(path, text)
        t = (now - timedelta(days=days)).timestamp()
        os.utime(path, (t, t))
        files.append((path, "pdf"))

    rel, days, lines = COLLEGE_SCREENSHOT
    path = os.path.join(out, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 40)
    img = Image.new("RGB", (1400, 80 + 70 * len(lines)), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        draw.text((50, 40 + 70 * i), line, fill="black", font=font)
    img.save(path)
    t = (now - timedelta(days=days)).timestamp()
    os.utime(path, (t, t))
    files.append((path, "image"))

    for name, text in LIVE_FILES:
        path = os.path.join(os.path.dirname(out), "jas-demo-drop", name)  # outside the watched folder
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    return files


def college_visits(now: datetime) -> list:
    from datetime import timedelta
    yesterday = (now - timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
    return [{"type": "history", "title": title, "url": url,
             "at": yesterday.replace(hour=hour).astimezone(timezone.utc).replace(tzinfo=None).isoformat()}
            for title, url, hour in COLLEGE_VISITS]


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


def _call(method: str, path: str, body: dict = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{API}{path}", data=data, method=method, headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=60))


def reset(out: str) -> None:
    import shutil
    import time
    from urllib.parse import quote

    try:
        watched = _call("GET", "/settings/watch")["paths"]
    except urllib.error.URLError:
        # Quitting the app stops the backend; the index and watched folders are
        # kept on disk, so a later --reset with the app open clears them.
        print("Backend not running: skipped emptying the index (it keeps whatever is there).")
        watched = None
    if watched is not None:
        for path in watched:
            _call("DELETE", f"/settings/watch/{quote(path, safe='')}")
        if watched:
            # The watcher re-reads the folder list every few seconds; let it stop
            # before files are rewritten, or it indexes them all again.
            time.sleep(WATCHER_POLL_SECONDS + 2)
        removed = _call("DELETE", "/ingest")["files_removed"]
        print(f"Stopped watching {len(watched)} folder(s), removed {removed} file(s) from the index.")
    drop = os.path.join(os.path.dirname(out), "jas-demo-drop")
    for name, _ in LIVE_FILES:
        placed = os.path.join(out, "notes", name)
        if os.path.exists(placed):
            shutil.move(placed, os.path.join(drop, name))

    # The app keeps "onboarding finished" in its local storage; clear it so the
    # next launch starts with onboarding. Only while the app is closed.
    import subprocess
    storage = os.path.expanduser("~/Library/Application Support/Personal Memory/Local Storage")
    if subprocess.run(["pgrep", "-f", "Personal Memory.app"], capture_output=True).returncode == 0:
        print("The app is open: quit it and run --reset again so onboarding shows on the next launch.")
    elif os.path.isdir(storage):
        shutil.rmtree(storage)
        print("Onboarding will show on the next launch.")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.path.expanduser("~/jas-demo"))
    ap.add_argument("--no-ingest", action="store_true")
    ap.add_argument("--history-only", action="store_true",
                    help="index only the sample browser history; the folder is then indexed live in the demo")
    ap.add_argument("--reset", action="store_true",
                    help="before the demo: stop watching folders, empty the index and put the live files back. "
                         "Leaves the files (and their dates) alone, and indexes nothing.")
    args = ap.parse_args()
    now = datetime.now().astimezone()
    if args.reset:
        reset(args.out)
        return
    files = write(args.out, now)
    print(f"Wrote {len(files)} files to {args.out}")
    if args.history_only:
        files = [f for f in files if f[1] == "browser_history"]
    if not args.no_ingest:
        ingest(files)
    questions(now)


if __name__ == "__main__":
    main()
