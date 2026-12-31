"""Count which notes were offered to Claude, and which of them it opened.

It reads the session files that Claude Code keeps anyway, so nothing has to be recorded for it: the hook's
offer is stored in the session as an attachment, and opening a note is a tool call that names its file.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from retrobrief.transcript import Session, read_records

# One line of the hook's offer: - "Title" (2026-12-01): goal. From the note: "…" Tags: a, b. File: /folder/<id>.md
OFFER = re.compile(r'^- "(?P<title>.+?)"(?= \(\d{4}-|: | From the note: | Tags: | File: ).* File: .*?(?P<id>[A-Za-z0-9_-]+)\.md$', re.MULTILINE)
OFFER_START = "Retrobrief: "
CHANGES_FILES = ("Write", "Edit", "MultiEdit", "NotebookEdit")  # these name a file without reading it out to Claude
MAX_TITLE_CHARS = 70


@dataclass
class Use:
    """What one session did with the notes."""

    session: Session
    offered: dict[str, str] = field(default_factory=dict)  # note id -> title
    opened: set[str] = field(default_factory=set)
    failed: set[str] = field(default_factory=set)  # tried to open, and never could


def _offers(record: dict) -> dict[str, str]:
    """The notes that the hook offered in this step."""
    attachment = record.get("attachment")
    if not isinstance(attachment, dict) or attachment.get("type") != "hook_additional_context":
        return {}
    content = attachment.get("content")
    texts = content if isinstance(content, list) else [content]
    return {match["id"]: match["title"] for text in texts if isinstance(text, str) and text.startswith(OFFER_START)
            for match in OFFER.finditer(text)}


def _blocks(record: dict, kind: str) -> list[dict]:
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [block for block in content if isinstance(block, dict) and block.get("type") == kind] if isinstance(content, list) else []


def read_use(session: Session, files: list[Path], since: str) -> Use:
    """What the session did with the notes offered since that time. The files include those of its helper agents."""
    use, calls = Use(session), {}
    for record in read_records(files):
        if record is None:
            continue
        if str(record.get("timestamp") or "") >= since:
            use.offered.update(_offers(record))
        for call in _blocks(record, "tool_use"):
            if call.get("name") not in CHANGES_FILES:
                given = json.dumps(call.get("input"), ensure_ascii=False)
                calls[call.get("id")] = {note for note in use.offered if f"{note}.md" in given}
        for result in _blocks(record, "tool_result"):
            (use.failed if result.get("is_error") else use.opened).update(calls.pop(result.get("tool_use_id"), ()))
    use.failed -= use.opened
    return use


def _plural(number: int, one: str, many: str = "") -> str:
    return f"{number} {one if number == 1 else many or one + 's'}"


def _cut(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_TITLE_CHARS else text[:MAX_TITLE_CHARS].rsplit(" ", 1)[0] + "…"


def report(uses: list[Use], notes: dict[str, str], searched: set[str]) -> str:
    """The report on these sessions. Notes are all notes there are now: id -> title.

    Searched are the ids of sessions where the hook left a record, also if no note fitted.
    """
    offered, opened, titles = Counter(), Counter(), {}
    for use in uses:
        titles.update(use.offered)
        offered.update(use.offered.keys())
        opened.update(use.opened)
    titles.update(notes)  # exact, but only there for notes that still exist
    lines = [f"  {_plural(len(uses), 'session')} you worked in"]
    looked = sum(bool(use.offered) or use.session.id in searched for use in uses)
    if not looked:
        return "\n".join([*lines, "", "The hook didn't search in any of them. To see if it works: retrobrief doctor"])
    lines.append(f"  {looked} where the hook searched your notes")
    if not offered:
        return "\n".join([*lines, "", "No note fitted what you asked."])
    readers = [use for use in uses if use.opened]
    lines += [
        f"  {sum(bool(use.offered) for use in uses)} with offers: "
        f"{_plural(sum(offered.values()), 'offer')} of {_plural(len(offered), 'note', 'different notes')}",
        f"  {len(readers)} where Claude opened a note",
        "",
        "How often Claude opened each note it was offered:",
    ]
    for note in sorted(offered, key=lambda note: (-opened[note], -offered[note], titles[note])):
        lines.append(f"  {opened[note]:>2} of {offered[note]:<2} {note[:8]:<8}  {_cut(titles[note])}")
    if readers:
        lines += ["", "Sessions where Claude opened a note:"]
        lines += [f"  {use.session.id[:8]:<8}  {_cut(use.session.title)}  →  {', '.join(sorted(note[:8] for note in use.opened))}" for use in readers]
    failed = sum(len(use.failed) for use in uses)
    if failed:
        lines += ["", f"{_plural(failed, 'time')} Claude tried to open a note and couldn't. Check with: retrobrief doctor"]
    if missing := {note: title for note, title in notes.items() if note not in offered}:
        lines += ["", f"{len(missing)} of your {_plural(len(notes), 'note')} {'was' if len(missing) == 1 else 'were'} not offered:"]
        lines += [f"  {note[:8]:<8}  {_cut(title)}" for note, title in sorted(missing.items(), key=lambda item: item[1])]
    return "\n".join(lines)
