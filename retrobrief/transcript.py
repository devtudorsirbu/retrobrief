"""Read a Claude Code session transcript (.jsonl) into a compact list of events."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Iterator

TITLE_MAX_CHARS = 80

# Which input field best describes each tool call, in order of preference.
TOOL_SUMMARY_FIELDS = ("command", "file_path", "path", "pattern", "url", "query", "description", "prompt")

# Blocks Claude Code adds to the user's turn (reminders, background-task notices, browser and
# IDE context). They are not the person's words. Commands the person ran (<bash-input>,
# <command-name>) are kept. Found by counting the tags that open user turns in 212 real sessions.
INJECTED_TAGS = (
    "system-reminder", "task-notification", "side-sessions-event", "local-command-stdout", "local-command-stderr",
    "browser_instruction", "wake", "ide_opened_file", "project_claude_message", "relay", "ci-monitor-event",
    "preview-annotation-context", r"artifact-[\w-]+",
)
# (?![\w-]) ends the tag name without backtracking into it, which \b would do on "artifact-…".
INJECTED_BLOCK = re.compile(rf"\s*<({'|'.join(INJECTED_TAGS)})(?![\w-])[^>]*>.*?</\1>", re.DOTALL)
# How Claude Code marks text that the person pasted into a message.
PASTE = re.compile(r"<pasted_content\b[^>]*>(.*?)</pasted_content\b[^>]*>", re.DOTALL)
# The start of a message that nobody typed: Claude Code sends reports of helper agents, messages from other
# sessions and summaries of a long conversation the same way as the person's own messages.
AUTOMATIC = re.compile(
    r"(?:<[\w-]+/>\s*(?:The summarized conversation [^\n]*\n\s*)?)*(?:"
    r"(?:Another Claude session|A peer session) sent a message\b|Activity was observed in the bound conversation\b"
    r"|<(?:agent|teammate|cross-session)-message\b"
    r"|\[[^\]\n]* - NOT USER INPUT\]|\[SCHEDULED TASK - |\[Subagent hand-back\]"
    r"|This session is being continued from a previous conversation\b)"
)
LINE_MARK = re.compile(r"^(?:[#>⏺]+|[-*])\s+")  # a heading, a quote, a list item, or the dot before Claude's own text
PICTURE = "[picture]"  # stands for a message that is only a picture
# Where a session keeps its titles, the best first: the one from the person, then the one Claude Code made up.
TITLE_FIELDS = {"custom-title": "customTitle", "ai-title": "aiTitle"}
# Titles that start like this are Claude Code's own text: the app can name a session after its browser instructions.
NOT_A_TITLE = ("<", "# Claude in Chrome browser automation", PICTURE)


@dataclass(frozen=True)
class Event:
    kind: str  # "prompt", "say", "tool", "result", or "summary" (Claude Code's summary after compacting)
    text: str
    is_error: bool = False
    time: str = field(default="", compare=False)  # like "2026-12-01T10:00:00.000Z", so it sorts as text
    call: str = field(default="", compare=False)  # the same for a tool call and its result
    ends_turn: bool = field(default=False, compare=False)  # the agent was finished after saying this


@dataclass(frozen=True)
class Session:
    id: str
    title: str
    cwd: str
    started: str
    events: tuple[Event, ...] = field(default_factory=tuple)
    bad_lines: int = 0
    by_program: bool = False  # a script or another agent started it, and no person went on with it

    @property
    def ended(self) -> str:
        """The time of the last step."""
        return max((event.time for event in self.events), default="")


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _content(record: dict) -> Any:
    message = record.get("message")
    return message.get("content") if isinstance(message, dict) else None


def _block_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [_text(b.get("text")) for b in content if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(p for p in parts if p)
    return ""


def _summarize_tool(name: str, tool_input: Any) -> str:
    if isinstance(tool_input, dict):
        for key in TOOL_SUMMARY_FIELDS:
            value = tool_input.get(key)
            if isinstance(value, str) and value.strip():
                return f"{name}: {value.strip().splitlines()[0]}"
    return name


def persons_text(text: str) -> str:
    """The text with the injected blocks at its start removed."""
    start = 0
    while match := INJECTED_BLOCK.match(text, start):
        start = match.end()
    return text[start:].strip()


def is_automatic(text: str) -> bool:
    """Whether Claude Code wrote this message itself. Expects the text that persons_text() returns."""
    return bool(AUTOMATIC.match(text))


def _events_from_user(record: dict) -> list[Event]:
    if record.get("isMeta"):
        return []
    content = _content(record)
    if record.get("isCompactSummary"):
        summary = _block_text(content).strip()
        return [Event("summary", summary)] if summary else []
    if isinstance(content, str):
        text = persons_text(content)
        return [Event("prompt", text)] if text else []
    events = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "tool_result":
            text = _block_text(block.get("content")).strip()
            events.append(Event("result", text, bool(block.get("is_error")), call=_text(block.get("tool_use_id"))))
        elif block.get("type") == "text" and (text := persons_text(_text(block.get("text")))):
            events.append(Event("prompt", text))
    if not events and isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "image" for b in content):
        return [Event("prompt", PICTURE)]
    return events


def _events_from_queue(record: dict) -> list[Event]:
    """A message that the person typed while the agent was working. Claude Code stores it as an attachment."""
    queued = record.get("attachment")
    if not isinstance(queued, dict) or queued.get("type") != "queued_command" or queued.get("commandMode", "prompt") != "prompt":
        return []
    origin = queued.get("origin")
    if isinstance(origin, dict) and origin.get("kind", "human") != "human":
        return []
    return _events_from_user({"message": {"content": queued.get("prompt")}})


def _events_from_assistant(record: dict) -> list[Event]:
    content = _content(record)
    message = record.get("message")
    ends_turn = isinstance(message, dict) and message.get("stop_reason") == "end_turn"
    events = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and _text(block.get("text")):
            events.append(Event("say", _text(block.get("text")), ends_turn=ends_turn))
        elif block.get("type") == "tool_use":
            text = _summarize_tool(block.get("name", "tool"), block.get("input"))
            events.append(Event("tool", text, call=_text(block.get("id"))))
    return events


EVENTS_FROM = {"user": _events_from_user, "assistant": _events_from_assistant, "attachment": _events_from_queue}


def _title_line(prompt: str) -> str:
    """The first line with words in it: the person's own words if there are any, or else what they pasted."""
    text = PASTE.sub("", prompt).strip() or "\n".join(PASTE.findall(prompt)).strip()
    if text.startswith(NOT_A_TITLE):
        return ""
    lines = (LINE_MARK.sub("", line.strip()) for line in text.splitlines())
    return next((line for line in lines if re.search(r"\w", line) and not line.startswith("```")), "")


def _first_prompt_title(events: list[Event]) -> str:
    for event in events:
        if event.kind == "prompt" and (line := _title_line(event.text)):
            return line if len(line) <= TITLE_MAX_CHARS else line[: TITLE_MAX_CHARS - 1] + "…"
    return "(untitled session)"


def _records(path: Path) -> Iterator[dict | None]:
    """Each line of a transcript file, or None for a line that can't be read."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                record = None
            yield record if isinstance(record, dict) else None


def _joined(files: list[Iterator[dict | None]]) -> list[dict | None]:
    """The records of all files of one session, each once, in order of time.

    The files can hold the same steps, different steps, or some of both.
    """
    records, seen = [], set()
    for file in files:
        time = ""
        for record in file:
            if record is not None:
                stamp, message = _text(record.get("timestamp")), record.get("message")
                time = max(stamp, time)  # a step can carry an earlier time than the one above it: keep the file's order
                same_step = (stamp, json.dumps(message, sort_keys=True)) if stamp and message else ""
                names = {_text(record.get("uuid")), same_step} - {""}
                if names & seen:
                    continue
                seen |= names
            records.append((time, record))
    return [record for _, record in sorted(records, key=lambda item: item[0])]


def read_records(files: list[Path]) -> Iterable[dict | None]:
    """Each step in these files of one session, or None for a line that can't be read."""
    return _joined([_records(file) for file in files]) if len(files) > 1 else _records(files[0])


def load_session(path: Path, *others: Path) -> Session:
    """Parse a transcript file. Unreadable lines are counted, not fatal.

    A session can have files in more than one project folder, for example after working in a worktree.
    Give the others too, to read them as one session.

    The session id is the file name (Claude Code names transcripts by session id), never
    a value from inside the file, so it is safe to use as a file name.
    """
    events: list[Event] = []
    titles = dict.fromkeys(TITLE_FIELDS, "")
    meta = {"cwd": "", "started": ""}
    bad_lines = 0
    started_from = set()  # like "cli" or "claude-desktop"; for a program "sdk-cli", "sdk-py" or "sdk-ts"
    for record in read_records([path, *others]):
        if record is None:
            bad_lines += 1
            continue
        kind = record.get("type")
        title = _text(record.get(TITLE_FIELDS[kind])) if kind in TITLE_FIELDS else ""
        if title and not title.startswith(NOT_A_TITLE):
            titles[kind] = title
        if record.get("isSidechain") or kind not in EVENTS_FROM:
            continue
        if kind == "user":
            started_from.add(_text(record.get("entrypoint")))
        meta["cwd"] = meta["cwd"] or _text(record.get("cwd"))
        meta["started"] = meta["started"] or _text(record.get("timestamp"))
        events.extend(replace(event, time=_text(record.get("timestamp"))) for event in EVENTS_FROM[kind](record))
    return Session(
        id=Path(path).stem,
        title=next(filter(None, titles.values()), "") or _first_prompt_title(events),
        cwd=meta["cwd"],
        started=meta["started"],
        events=tuple(events),
        bad_lines=bad_lines,
        by_program=bool(started_from) and all(name.startswith("sdk") for name in started_from),
    )
