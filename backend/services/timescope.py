"""
Turn time expressions in a query into a search window (episodic memory).

    parse("How much did the mechanic quote last week?", now)
      -> TimeScope(start=Mon 00:00 of last week, end=Mon 00:00 of this week,
                   rest="How much did the mechanic quote", label="last week")

    parse("What was I reading right before I booked the flight to Denver?", now)
      -> TimeScope(anchor="booked the flight to Denver", relation="before",
                   rest="What was I reading")

Calendar phrases (today, last week, in July, 3 days ago, ...) resolve to a
fixed window here. Anchored phrases ("before I ...", "around the time I ...")
need a search for the anchor first, so the window is set by the query service
once it knows when the anchor happened (see `anchor_window`).
"""
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional, Tuple

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"]
UNITS = {"day": 1, "week": 7, "month": 30, "year": 365}
NUMBERS = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
           "eight": 8, "nine": 9, "ten": 10, "couple of": 2, "few": 3}
# ponytail: fixed episode window; segmenting activity into sessions by idle gaps is the upgrade.
EPISODE = timedelta(hours=2)

_NUM = r"(\d+|" + "|".join(sorted(NUMBERS, key=len, reverse=True)) + r")"
_UNIT = r"(day|week|month|year)s?"
# Anchored phrases: "(right) before I ...", "after I ...", "around the time (when) I ...",
# "while I ...", "when I ..." (only mid-sentence, so "When is my ..." never matches).
_ANCHOR = re.compile(
    r"\b(?:right |just |shortly )?(before|after|around the time(?: when| that)?|while|(?<=\w )when)"
    r" i('d| had| was)? (.+?)[?.!]*$",
    re.I,
)
# The same with an event named as a noun: "after my call with the recruiter",
# "before the midterm", "during our trip to Denver".
_ANCHOR_EVENT = re.compile(
    r"\b(?:right |just |shortly )?(before|after|during|around the time of) (my|the|our) (.+?)[?.!]*$",
    re.I,
)


@dataclass
class TimeScope:
    rest: str                       # the query with the time phrase removed
    label: str                      # what was understood, for the UI
    start: Optional[datetime] = None
    end: Optional[datetime] = None
    anchor: Optional[str] = None    # "booked the flight to Denver"
    relation: Optional[str] = None  # before | after | around


def _day(dt: datetime) -> datetime:
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def _num(text: str) -> int:
    return int(text) if text.isdigit() else NUMBERS[text.lower()]


def _month_window(month: int, year: int) -> Tuple[datetime, datetime]:
    return (datetime(year, month, 1), datetime(year + month // 12, month % 12 + 1, 1))


def _calendar(q: str, now: datetime):
    """Return (match, start, end) for the first calendar phrase in q, or None."""
    today = _day(now)
    week = today - timedelta(days=today.weekday())  # Monday
    tz = {"tzinfo": now.tzinfo}

    def local(dt: datetime) -> datetime:
        return dt.replace(**tz)

    rules = [
        (r"\btoday\b", lambda m: (today, now)),
        (r"\byesterday\b", lambda m: (today - timedelta(days=1), today)),
        (r"\b(?:this|the) past week\b|\bpast 7 days\b", lambda m: (now - timedelta(days=7), now)),
        (r"\bthis week\b", lambda m: (week, now)),
        (r"\blast week\b", lambda m: (week - timedelta(days=7), week)),
        (r"\bthis month\b", lambda m: (today.replace(day=1), now)),
        (r"\blast month\b", lambda m: (
            local(_month_window(12 if now.month == 1 else now.month - 1,
                                now.year - (now.month == 1))[0]),
            today.replace(day=1))),
        (r"\bthis year\b", lambda m: (today.replace(month=1, day=1), now)),
        (r"\blast year\b", lambda m: (today.replace(year=now.year - 1, month=1, day=1),
                                      today.replace(month=1, day=1))),
        (r"\b(?:in |over |during )?the (?:past|last) " + _NUM + " " + _UNIT + r"\b",
         lambda m: (now - timedelta(days=_num(m.group(1)) * UNITS[m.group(2).lower()]), now)),
        (r"\b" + _NUM + r" days? ago\b",
         lambda m: (today - timedelta(days=_num(m.group(1))), today - timedelta(days=_num(m.group(1)) - 1))),
        (r"\b" + _NUM + r" weeks? ago\b",
         lambda m: (week - timedelta(days=7 * _num(m.group(1))), week - timedelta(days=7 * (_num(m.group(1)) - 1)))),
        (r"\b(?:in|during|from|back in) (" + "|".join(MONTHS) + r")(?: (\d{4}))?\b", lambda m: _in_month(m, now)),
        (r"\b(?:in|during|from) (20\d\d)\b",
         lambda m: (local(datetime(int(m.group(1)), 1, 1)), local(datetime(int(m.group(1)) + 1, 1, 1)))),
    ]
    for pattern, window in rules:
        m = re.search(pattern, q, re.I)
        if m:
            start, end = window(m)
            return m, start, end
    return None


def _in_month(m, now: datetime) -> Tuple[datetime, datetime]:
    month = MONTHS.index(m.group(1).lower()) + 1
    # "in July" without a year means the most recent July that has started.
    year = int(m.group(2)) if m.group(2) else (now.year if month <= now.month else now.year - 1)
    start, end = _month_window(month, year)
    return start.replace(tzinfo=now.tzinfo), end.replace(tzinfo=now.tzinfo)


def _strip(q: str, start: int, end: int) -> str:
    rest = (q[:start] + " " + q[end:]).strip()
    rest = re.sub(r"\s+([?.!,])", r"\1", " ".join(rest.split()))
    rest = re.sub(r"\b(from|in|during|on)\s*([?.!]*)$", r"\2", rest).strip()
    return rest or q


def parse(query: str, now: datetime) -> Optional[TimeScope]:
    m = _ANCHOR.search(query)
    if m and m.start() > 0:
        relation = m.group(1).lower()
        relation = "around" if relation.startswith(("around", "while", "when")) else relation
        aux = {"'d": "had ", " had": "had ", " was": "were "}.get((m.group(2) or "").lower(), "")
        anchor = m.group(3).strip()
        lead = "around the time" if relation == "around" else relation
        return TimeScope(rest=_strip(query, m.start(), m.end()), anchor=anchor, relation=relation,
                         label=f"{lead} you {aux}{anchor}")

    m = _ANCHOR_EVENT.search(query)
    if m and m.start() > 0:
        relation = m.group(1).lower()
        relation = "around" if relation.startswith(("around", "during")) else relation
        det = {"my": "your", "our": "your"}.get(m.group(2).lower(), m.group(2).lower())
        anchor = m.group(3).strip()
        lead = "around the time of" if relation == "around" else relation
        return TimeScope(rest=_strip(query, m.start(), m.end()), anchor=anchor, relation=relation,
                         label=f"{lead} {det} {anchor}")

    hit = _calendar(query, now)
    if hit is None:
        return None
    m, start, end = hit
    return TimeScope(rest=_strip(query, m.start(), m.end()), start=start, end=end, label=m.group(0).strip())


def anchor_window(scope: TimeScope, at: datetime) -> Tuple[datetime, datetime]:
    if scope.relation == "before":
        return at - EPISODE, at
    if scope.relation == "after":
        return at, at + EPISODE
    return at - EPISODE / 2, at + EPISODE / 2
