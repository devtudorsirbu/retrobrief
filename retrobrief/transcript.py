"""Read a Claude Code session transcript (.jsonl) into a compact list of events."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TITLE_MAX_CHARS = 80

# Which input field best describes each tool call, in order of preference.
TOOL_SUMMARY_FIELDS = ("command", "file_path", "path", "pattern", "url", "query", "description", "prompt")


@dataclass(frozen=True)
class Event:
    kind: str  # "prompt", "say", "tool" or "result"
    text: str
    is_error: bool = False


@dataclass(frozen=True)
class Session:
    id: str
    title: str
    cwd: str
    started: str
    events: tuple[Event, ...] = field(default_factory=tuple)
    bad_lines: int = 0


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


def _events_from_user(record: dict) -> list[Event]:
    if record.get("isMeta"):
        return []
    content = _content(record)
    if isinstance(content, str):
        return [Event("prompt", content.strip())] if content.strip() else []
    events = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "tool_result":
            events.append(Event("result", _block_text(block.get("content")).strip(), bool(block.get("is_error"))))
        elif block.get("type") == "text" and _text(block.get("text")):
            events.append(Event("prompt", _text(block.get("text"))))
    return events


def _events_from_assistant(record: dict) -> list[Event]:
    content = _content(record)
    events = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and _text(block.get("text")):
            events.append(Event("say", _text(block.get("text"))))
        elif block.get("type") == "tool_use":
            events.append(Event("tool", _summarize_tool(block.get("name", "tool"), block.get("input"))))
    return events


def _first_prompt_title(events: list[Event]) -> str:
    for event in events:
        if event.kind == "prompt" and not event.text.startswith("<"):
            line = event.text.splitlines()[0]
            return line if len(line) <= TITLE_MAX_CHARS else line[: TITLE_MAX_CHARS - 1] + "…"
    return "(untitled session)"


def load_session(path: Path) -> Session:
    """Parse a transcript file. Unreadable lines are counted, not fatal.

    The session id is the file name (Claude Code names transcripts by session id), never
    a value from inside the file, so it is safe to use as a file name.
    """
    events: list[Event] = []
    meta = {"title": "", "cwd": "", "started": ""}
    bad_lines = 0
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                bad_lines += 1
                continue
            if not isinstance(record, dict):
                bad_lines += 1
                continue
            kind = record.get("type")
            if kind == "custom-title" and _text(record.get("customTitle")):
                meta["title"] = _text(record.get("customTitle"))
            if record.get("isSidechain") or kind not in ("user", "assistant"):
                continue
            meta["cwd"] = meta["cwd"] or _text(record.get("cwd"))
            meta["started"] = meta["started"] or _text(record.get("timestamp"))
            events.extend(_events_from_user(record) if kind == "user" else _events_from_assistant(record))
    return Session(
        id=Path(path).stem,
        title=meta["title"] or _first_prompt_title(events),
        cwd=meta["cwd"],
        started=meta["started"],
        events=tuple(events),
        bad_lines=bad_lines,
    )
