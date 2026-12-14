"""Turn a parsed session into a short, redacted text the model can read."""

from __future__ import annotations

from retrobrief.redact import redact
from retrobrief.transcript import Event, Session

DEFAULT_MAX_CHARS = 60_000
EVENT_MAX_CHARS = {"prompt": 2000, "summary": 2000, "say": 1200, "tool": 300, "result": 600}
OMITTED_MARKER_RESERVE = 40  # room for the "[… N steps omitted …]" line
LABELS = {"prompt": "USER", "summary": "SUMMARY", "say": "AGENT", "tool": "TOOL", "result": "RESULT"}


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    half = (limit - len(" […] ")) // 2
    return f"{text[:half]} […] {text[-half:]}"


def _format_event(event: Event) -> str:
    label = LABELS[event.kind]
    if event.kind == "result" and event.is_error:
        label = "RESULT (error)"
    return f"{label}: {_shorten(redact(event.text), EVENT_MAX_CHARS[event.kind])}"


def build_digest(session: Session, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """Format every event; if too long, keep the start and end and drop the middle."""
    lines = [_format_event(e) for e in session.events]
    if sum(len(line) + 1 for line in lines) <= max_chars:
        return "\n".join(lines)
    budget = (max_chars - OMITTED_MARKER_RESERVE) // 2
    head, used = [], 0
    for line in lines:
        if used + len(line) + 1 > budget:
            break
        head.append(line)
        used += len(line) + 1
    tail, used = [], 0
    for line in reversed(lines[len(head):]):
        if used + len(line) + 1 > budget:
            break
        tail.append(line)
        used += len(line) + 1
    omitted = len(lines) - len(head) - len(tail)
    return "\n".join([*head, f"[… {omitted} steps omitted …]", *reversed(tail)])
