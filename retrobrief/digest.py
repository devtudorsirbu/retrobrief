"""Turn a parsed session into a short, redacted text the model can read.

A session that fits is written out in full. Of a longer one, the steps that teach the most are kept:
what the person asked, what the agent reported back, and what failed.
"""

from __future__ import annotations

import re

from retrobrief.redact import redact
from retrobrief.transcript import Event, Session

DEFAULT_MAX_CHARS = 90_000
# A very long session doesn't fit in that. It gets a bigger log, and its retro costs about twice as much.
LONG_SESSION_STEPS, LONG_SESSION_MAX_CHARS = 2000, 240_000
EVENT_MAX_CHARS = {"prompt": 2000, "summary": 2000, "say": 1200, "tool": 300, "result": 600}
# These say the most, so they may be longer: the agent's report at the end of a turn, an error, and the last of
# Claude Code's recaps after compacting, which covers everything before it.
REPORT_MAX_CHARS, ERROR_MAX_CHARS, LAST_SUMMARY_MAX_CHARS = 4000, 1500, 12_000
LABELS = {"prompt": "USER", "summary": "SUMMARY", "say": "AGENT", "tool": "TOOL", "result": "RESULT"}
# How the room is divided, most important first. A kind that needs less leaves the rest to the others.
# The ends are whole steps from the start and the end of the session.
ASKED, RECAPS, REPORTED, FAILED, SAID, ENDS = 0.20, 0.30, 0.30, 0.10, 0.05, 0.05
# A kind that doesn't fit in its room first gets shorter steps. Only if the shortest don't fit either are some left out.
SCALES = (1, 0.8, 0.6, 0.45, 0.35, 0.25, 0.18, 0.125)
WORD_MAX_CHARS = 60  # a longer word, such as a long address, may be cut in two
MARK_ROOM = len("[… 9999 steps omitted …]\n")
NOTE_ROOM = 90  # for the first line of a shortened log
NEW_STEPS = "[The earlier retro was written here. The steps below are new.]"
NEW_STEPS_SHARE = 2 / 3

# Words of sentences that explain: a cause, a correction, a rule or a fix. They are often in the middle of a long text.
EXPLAINS = re.compile(
    r"\b(?:(because|cause[ds]?|reason|due to|since)|(turn(?:s|ed) out|in fact|actually|found)|(wrong|mistakes?|incorrect|misread)"
    r"|(instead|rather than)|(bugs?|br[eo]ken?|breaks|crash\w*|fail\w*|refused?|den(?:y|ied))|(missing|lacks?|unknown)"
    r"|(fix(?:ed|es)?|solved)|(only|never|always|must|unless|until|limit)|(not|no longer|cannot|without))\b|(n['’]t)\b",
    re.IGNORECASE,
)

# Claude Code puts the same text around every recap, and some sections repeat what the log already has.
# Notices can stand before the first sentence and after it, so everything until the first section goes.
RECAP_START = re.compile(
    r"\A.{0,2000}?^This session is being continued from a previous conversation[^\n]*\s*"
    r"(?:.{0,3000}?(?=^#*[ \t]*1\.[ \t]+\**Primary Request)|(?:Summary:\s*)?)", re.DOTALL | re.MULTILINE,
)
RECAP_ENDS = ("\nIf you need specific details from before compaction", "\nContinue the conversation from where",
              "\nPlease continue the conversation from where")
RECAP_END_MAX_CHARS = 2500
RECAP_SECTIONS = ("Primary Request", "Key Technical", "Files and Code", "Errors and fixes", "Problem Solving")
REPEATED_SECTIONS = ("All user messages", "Pending Tasks", "Current Work", "Optional Next Step")
RECAP_HEADING = re.compile(
    rf"^#*[ \t]*\d+\.[ \t]+\**({'|'.join(RECAP_SECTIONS + REPEATED_SECTIONS)})", re.IGNORECASE | re.MULTILINE,
)
SECTION_MIN_CHARS = 40

Unit = list[int]  # the places of steps that belong together, such as a call and its error


def _worth(text: str) -> int:
    """How much a text explains: the number of different kinds of explaining words in it."""
    return len({match.lastindex for match in EXPLAINS.finditer(text)})


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    half = (limit - len(" […] ")) // 2
    start, end = text[:half], text[-half:]
    # Cut between words. From half a name, the model guesses the rest and gets it wrong.
    if not text[half].isspace() and (cut := re.search(r"\s\S*\Z", start[-WORD_MAX_CHARS:])):
        start = start[:len(start) - len(cut[0])]
    if not text[-half - 1].isspace() and (cut := re.match(r"\S*\s", end[:WORD_MAX_CHARS])):
        end = end[len(cut[0]):]
    return f"{start} […] {end}"


def _sections(recap: str) -> list[str]:
    starts = [match.start() for match in RECAP_HEADING.finditer(recap)]
    return [part for start, end in zip([0, *starts], [*starts, len(recap)]) if (part := recap[start:end].strip())]


def _is_repeated(section: str) -> bool:
    heading = RECAP_HEADING.match(section)
    return bool(heading) and heading[1].lower() in {name.lower() for name in REPEATED_SECTIONS}


def _recap(text: str, first: bool) -> str:
    """A recap without the text that Claude Code puts around it, and without what the log already has."""
    text = RECAP_START.sub("", text)
    for mark in RECAP_ENDS:
        if (place := text.rfind(mark, max(0, len(text) - RECAP_END_MAX_CHARS))) >= 0:
            text = text[:place]
            break
    return "\n".join(section for section in _sections(text) if first or not _is_repeated(section))


def _shorten_recap(text: str, limit: int) -> str:
    """Every section gets shorter. Cutting the middle of the whole recap would lose the errors and their fixes."""
    sections = _sections(text)
    if len(text) <= limit or limit < SECTION_MIN_CHARS * len(sections):
        return _shorten(text, limit)
    rooms = _divide(limit - len(sections), [len(section) for section in sections], [1] * len(sections))
    return "\n".join(_shorten(section, room) for section, room in zip(sections, rooms))


def _label(event: Event) -> str:
    return "RESULT (error)" if event.kind == "result" and event.is_error else LABELS[event.kind]


def _reports(events: list[Event]) -> list[Unit]:
    """The agent's last words before each new message, and when it is finished: there it says what it did and found.

    A finished answer isn't always followed by a message. A notice can come next, for example from a background task.
    """
    reports, last = set(), None
    for index, event in enumerate(events):
        if event.kind == "say":
            last = index
        if last is not None and (event.kind == "prompt" or event.ends_turn):
            reports.add(last)
            last = None
    if last is not None:
        reports.add(last)
    return [[index] for index in sorted(reports)]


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


def _spread(units: list[Unit], count: int, worth: list[int]) -> list[Unit]:
    """That many units: the session is cut in equal parts, and each part gives the unit that explains the most."""
    if count < 2:
        return units[-1:] if count == 1 else []
    chosen = []
    for n in range(count):
        even = round(n * (len(units) - 1) / (count - 1))
        part = range(n * len(units) // count, (n + 1) * len(units) // count)
        chosen.append(units[max(part, key=lambda place: (max(worth[index] for index in units[place]), -abs(place - even)))])
    return chosen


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
        shorten = _shorten_recap if events[index].kind == "summary" else _shorten
        return f"{_label(events[index])}: {shorten(texts[index], int(limits[index] * scale))}"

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

    worth = [_worth(text) if event.kind != "result" else 0 for event, text in zip(events, texts)]
    kept: dict[int, str] = {}
    needs = [cost(units, 1) for units in kinds]
    for units, limit in zip(kinds, _divide(room, [*needs, float("inf")], [ASKED, RECAPS, REPORTED, FAILED, SAID, ENDS])):
        scale = next((scale for scale in SCALES if cost(units, scale) <= limit), SCALES[-1])
        while (needed := cost(units, scale)) > limit:
            units = _spread(units, min(len(units) - 1, int(len(units) * limit / needed)), worth)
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


def is_long(steps: int) -> bool:
    """Whether this many steps get the bigger log. In an update only the new ones count: the earlier retro has the rest."""
    return steps >= LONG_SESSION_STEPS


def build_digest(session: Session, max_chars: int | None = None, covered: str = "") -> str:
    """The session as a log. If an earlier retro covered it until some time, the steps after that get most of the room."""
    events = list(session.events)
    asked = next((index for index, event in enumerate(events) if event.kind == "prompt"), len(events))
    texts = [redact(_recap(event.text, first=index < asked) if event.kind == "summary" else event.text)
             for index, event in enumerate(events)]
    new = next((index for index, event in enumerate(events) if event.time > covered), len(events)) if covered else 0
    if max_chars is None:
        max_chars = LONG_SESSION_MAX_CHARS if is_long(len(events) - new) else DEFAULT_MAX_CHARS
    if not new:
        return _log(events, texts, max_chars)
    room = max_chars - len(NEW_STEPS) - 2
    earlier = _log(events[:new], texts[:new], room)
    later = _log(events[new:], texts[new:], max(room - len(earlier), int(room * NEW_STEPS_SHARE)))
    if len(earlier) + len(later) > room:
        earlier = _log(events[:new], texts[:new], room - len(later))
    return f"{earlier}\n{NEW_STEPS}\n{later}"
