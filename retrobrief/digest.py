"""Turn a parsed session into a short, redacted text the model can read.

A session that fits is written out in full. Of a longer one, the steps that teach the most are kept:
what the person asked, what the agent reported back, and what failed.
"""

from __future__ import annotations

from retrobrief.redact import redact
from retrobrief.transcript import Event, Session

DEFAULT_MAX_CHARS = 90_000
EVENT_MAX_CHARS = {"prompt": 2000, "summary": 2000, "say": 1200, "tool": 300, "result": 600}
# These say the most, so they may be longer: the agent's report at the end of a turn, an error, and the last of
# Claude Code's recaps after compacting, which covers everything before it.
REPORT_MAX_CHARS, ERROR_MAX_CHARS, LAST_SUMMARY_MAX_CHARS = 4000, 1500, 6000
LABELS = {"prompt": "USER", "summary": "SUMMARY", "say": "AGENT", "tool": "TOOL", "result": "RESULT"}
# How the room is divided, most important first. A kind that needs less leaves the rest to the others.
# The ends are whole steps from the start and the end of the session.
ASKED, RECAPS, REPORTED, FAILED, SAID, ENDS = 0.25, 0.12, 0.38, 0.13, 0.06, 0.06
# A kind that doesn't fit in its room first gets shorter steps. Only if the shortest don't fit either are some left out.
SCALES = (1, 0.8, 0.6, 0.45, 0.35, 0.25, 0.18, 0.125)
MARK_ROOM = len("[… 9999 steps omitted …]\n")
NOTE_ROOM = 90  # for the first line of a shortened log
NEW_STEPS = "[The earlier retro was written here. The steps below are new.]"
NEW_STEPS_SHARE = 2 / 3

Unit = list[int]  # the places of steps that belong together, such as a call and its error


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    half = (limit - len(" […] ")) // 2
    return f"{text[:half]} […] {text[-half:]}"


def _label(event: Event) -> str:
    return "RESULT (error)" if event.kind == "result" and event.is_error else LABELS[event.kind]


def _reports(events: list[Event]) -> list[Unit]:
    """The agent's last words before each new message, and at the end: there it says what it did and found."""
    reports, last = [], None
    for index, event in enumerate(events):
        if event.kind == "say":
            last = index
        elif event.kind == "prompt" and last is not None:
            reports.append([last])
            last = None
    return reports + ([[last]] if last is not None else [])


def _failures(events: list[Event]) -> list[Unit]:
    """Each different error, with the call that failed and what the agent said next."""
    calls = {event.call: index for index, event in enumerate(events) if event.kind == "tool" and event.call}
    failures, seen = [], set()
    for index, event in enumerate(events):
        if not event.is_error or event.text in seen:
            continue
        seen.add(event.text)
        before = calls.get(event.call, index - 1 if index and events[index - 1].kind == "tool" else index)
        after = next((i for i in range(index + 1, len(events)) if events[i].kind in ("say", "prompt")), index)
        failures.append(sorted({before, index, after if events[after].kind == "say" else index}))
    return failures


def _spread(units: list[Unit], count: int) -> list[Unit]:
    """That many units, evenly over the session, with the first and the last."""
    if count < 2:
        return units[-1:] if count == 1 else []
    return [units[round(n * (len(units) - 1) / (count - 1))] for n in range(count)]


def _divide(room: int, needs: list[float], shares: list[float]) -> list[int]:
    """Give each kind its share of the room, or just what it needs. What it leaves is divided among the others."""
    given, waiting = [0] * len(needs), set(range(len(needs)))
    while waiting:
        total = sum(shares[kind] for kind in waiting)
        content = {kind for kind in waiting if needs[kind] <= room * shares[kind] / total}
        for kind in content or waiting:
            given[kind] = int(needs[kind] if content else room * shares[kind] / total)
        room -= sum(given[kind] for kind in content)
        waiting = waiting - content if content else set()
    return given


def _log(events: list[Event], texts: list[str], room: int) -> str:
    """The log in at most this many characters. If it is too long: the steps that teach the most, in their order."""
    summaries = [[index] for index, event in enumerate(events) if event.kind == "summary"]
    limits = [ERROR_MAX_CHARS if event.is_error else EVENT_MAX_CHARS[event.kind] for event in events]
    for [index] in _reports(events):
        limits[index] = REPORT_MAX_CHARS
    for [index] in summaries[-1:]:
        limits[index] = LAST_SUMMARY_MAX_CHARS

    def line(index: int, scale: float = 1) -> str:
        return f"{_label(events[index])}: {_shorten(texts[index], int(limits[index] * scale))}"

    lines = [line(index) for index in range(len(events))]
    if sum(len(line) + 1 for line in lines) <= room:
        return "\n".join(lines)

    def cost(units: list[Unit], scale: float) -> int:
        return sum(len(line(index, scale)) + 1 + MARK_ROOM for unit in units for index in unit)

    room -= NOTE_ROOM
    kinds, taken = [], set()
    for units in (
        [[index] for index, event in enumerate(events) if event.kind == "prompt"], summaries, _reports(events),
        _failures(events), [[index] for index, event in enumerate(events) if event.kind == "say"],
    ):
        units = [new for unit in units if (new := [index for index in unit if index not in taken])]
        taken.update(index for unit in units for index in unit)
        kinds.append(units)

    kept: dict[int, str] = {}
    needs = [cost(units, 1) for units in kinds]
    for units, limit in zip(kinds, _divide(room, [*needs, float("inf")], [ASKED, RECAPS, REPORTED, FAILED, SAID, ENDS])):
        scale = next((scale for scale in SCALES if cost(units, scale) <= limit), SCALES[-1])
        while (needed := cost(units, scale)) > limit:
            units = _spread(units, min(len(units) - 1, int(len(units) * limit / needed)))
        kept.update({index: line(index, scale) for unit in units for index in unit})

    left = room - len(_join(kept, len(events)))
    for places, limit in ((range(len(events)), left // 2), (range(len(events) - 1, -1, -1), left - left // 2)):
        for index in places:
            whole = lines[index]
            extra = len(whole) - len(kept[index]) if index in kept else len(whole) + 1
            if extra > limit:
                break
            kept[index] = whole
            limit -= extra
    return f"[Long session: {len(kept)} of its {len(events)} steps, the ones that matter most.]\n{_join(kept, len(events))}"


def _join(kept: dict[int, str], count: int) -> str:
    lines, previous = [], -1
    for index in [*sorted(kept), count]:
        if gap := index - previous - 1:
            lines.append(f"[… {gap} step{'' if gap == 1 else 's'} omitted …]")
        if index in kept:
            lines.append(kept[index])
        previous = index
    return "\n".join(lines)


def build_digest(session: Session, max_chars: int = DEFAULT_MAX_CHARS, covered: str = "") -> str:
    """The session as a log. If an earlier retro covered it until some time, the steps after that get most of the room."""
    events = list(session.events)
    texts = [redact(event.text) for event in events]
    new = next((index for index, event in enumerate(events) if event.time > covered), len(events)) if covered else 0
    if not new:
        return _log(events, texts, max_chars)
    room = max_chars - len(NEW_STEPS) - 2
    earlier = _log(events[:new], texts[:new], room)
    later = _log(events[new:], texts[new:], max(room - len(earlier), int(room * NEW_STEPS_SHARE)))
    if len(earlier) + len(later) > room:
        earlier = _log(events[:new], texts[:new], room - len(later))
    return f"{earlier}\n{NEW_STEPS}\n{later}"
