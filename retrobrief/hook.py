"""Claude Code UserPromptSubmit hook: offer Claude the retros that may fit the prompt.

Each offer is one line: what a past session was about, the line of its retro that fits the prompt
best, and where the retro is. Matching words can't tell two tasks in one project apart, but Claude
can, so Claude decides which to read.

Reads the hook payload (JSON with a "prompt" field) and returns the hook's JSON output,
or an empty string when nothing should be added.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Mapping

from retrobrief.search import STACK_FRAME, Match, best_line, match_prompt
from retrobrief.transcript import is_automatic, persons_text

CHILD_ENV = "RETROBRIEF_CHILD"  # set on Retrobrief's own `claude -p` calls, so they skip this hook
# How much of the prompt a retro must cover to be offered. Low on purpose: an offer that doesn't
# fit costs Claude one line, and a lesson that isn't offered is lost.
MIN_STRENGTH = 0.2
# A short follow-up in the middle of a session ("now try it on the phone layout") goes on
# with a task Claude already has. It brought most of the needless offers, so it needs a stronger match.
# The first prompt the hook searches in a session, and a pasted error, keep the low cut-off.
FOLLOW_UP_MAX_WORDS, FOLLOW_UP_STRENGTH = 25, 0.5
# A retro is offered again in the same session only when a later prompt fits it this well, and this many times better
# than the prompt it was offered for. An offer for a passing mention must not hide it from the task it is about.
AGAIN_STRENGTH, AGAIN_TIMES = 0.5, 1.5
ERROR_WORDS = re.compile(r"error|exception|traceback|fail|exit code|enoent|denied|not found|cannot|undefined", re.I)
# A line that starts the way error output does, so even one pasted line counts:
# "TypeError: …", "error: …", "fatal: …", "npm ERR! …", "FAIL tests/…". "fix the failing test" does not.
ERROR_OUTPUT = re.compile(
    r"^\s*(?:\w*(?:Error|Exception|error)(?:\[\w+\])?:\s|fatal:\s|npm ERR!|FAIL\s|Traceback \(most recent call last\))",
    re.MULTILINE,
)
MAX_OFFERS = 3
MIN_PROMPT_WORDS = 3
MAX_TITLE_CHARS, MAX_GOAL_CHARS, MAX_LINE_CHARS = 100, 160, 200
SECTION = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
SAFE_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]+$")
# Which retros each session was already offered is kept this long. Claude Code itself
# keeps session transcripts for 30 days by default.
STATE_MAX_AGE_SECONDS = 30 * 24 * 60 * 60
HEADER = (
    "Retrobrief: notes from past sessions that may fit this task. Each file holds one session's dead ends and tips. "
    "If a session worked on the same problem or part of the project as this task, read its file before you start. "
    "Sharing the project, the stack or house rules is not enough, so often none fits. "
    "Notes can be out of date: if one disagrees with the project's own docs or code, trust those. "
    "The list also holds for later tasks in this conversation."
)


def _short(text: str, limit: int) -> str:
    """The text on one line, cut between words if it is over the limit."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def _offer(match: Match, folder: Path) -> str:
    """One line on what the session was about, and the file to read. The date shows how current it is."""
    retro = match.retro
    parts = SECTION.split(retro.body)
    goal = dict(zip(parts[1::2], parts[2::2])).get("Goal", "")
    date = f" ({retro.started[:10]})" if retro.started else ""
    about = f'"{_short(retro.title, MAX_TITLE_CHARS)}"{date}: {_short(goal, MAX_GOAL_CHARS)}'.rstrip(": ")
    tags = f" Tags: {', '.join(retro.tags)}." if retro.tags else ""
    line = best_line(match, about + tags, MAX_LINE_CHARS)
    quote = f' From the note: "{_short(line, MAX_LINE_CHARS)}"' if line else ""
    return f"- {about}{quote}{tags} File: {folder.absolute() / (retro.session_id + '.md')}"


def is_pasted_error(prompt: str) -> bool:
    """A stack trace, a line that starts like error output, or a line with error words under the first line."""
    lines = [line for line in prompt.splitlines() if line.strip()]
    return (bool(STACK_FRAME.search(prompt) or ERROR_OUTPUT.search(prompt))
            or any(ERROR_WORDS.search(line) for line in lines[1:]))


def is_short_follow_up(prompt: str) -> bool:
    """Short enough to go on with the task at hand. Only asked about prompts after a session's first."""
    return len(prompt.split()) <= FOLLOW_UP_MAX_WORDS and not is_pasted_error(prompt)


def find_offers(prompt: str, folder: Path, offered: Mapping[str, float], follow_up: bool = False) -> list[Match]:
    """The retros that may fit the prompt, best first. Offered holds the ids of those offered before, and how well
    they fitted then."""
    floor = FOLLOW_UP_STRENGTH if follow_up else MIN_STRENGTH

    def enough(match: Match) -> bool:
        before = offered.get(match.retro.session_id)
        return match.strength >= (floor if before is None else max(AGAIN_STRENGTH, AGAIN_TIMES * before))

    return [match for match in match_prompt(prompt, folder) if enough(match)][:MAX_OFFERS]


def _briefing(matches: list[Match], folder: Path) -> str:
    return "\n".join([HEADER, *(_offer(match, folder) for match in matches)]) if matches else ""


def build_context(prompt: str, folder: Path) -> str:
    return _briefing(find_offers(prompt, folder, {}), folder)


def _state_file(briefed_dir: Path | None, session_id: object) -> Path | None:
    """Where the retros offered to this session are kept, or None to keep no state."""
    if briefed_dir is None or not isinstance(session_id, str) or not SAFE_SESSION_ID.match(session_id):
        return None
    return briefed_dir / session_id


def _already_offered(state: Path) -> dict[str, float] | None:
    """The retros offered to this session so far and how well each fitted, or None if the hook has not searched in it
    yet, or can't tell. A line that holds only an id, as older versions wrote it, counts as a perfect fit."""
    try:
        lines = [line.split() for line in state.read_text(encoding="utf-8").splitlines() if line.strip()]
        return {line[0]: float(line[1]) if len(line) > 1 else 1.0 for line in lines}
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        print(f"retrobrief hook: could not read briefing state: {error}", file=sys.stderr)
        return None


def _remember(state: Path, matches: list[Match]) -> None:
    """Record the offered retros (none creates the file, which marks the session as searched once),
    and drop state older than STATE_MAX_AGE_SECONDS. Never fails the hook."""
    try:
        state.parent.mkdir(parents=True, exist_ok=True)
        with state.open("a", encoding="utf-8") as file:
            file.write("".join(f"{match.retro.session_id} {match.strength:.3f}\n" for match in matches))
        cutoff = time.time() - STATE_MAX_AGE_SECONDS
        for old in state.parent.iterdir():
            if old.is_file() and old.stat().st_mtime < cutoff:
                old.unlink(missing_ok=True)
    except OSError as error:
        print(f"retrobrief hook: could not save briefing state: {error}", file=sys.stderr)


def run_hook(payload: str, folder: Path, env: Mapping[str, str], briefed_dir: Path | None = None) -> str:
    """Return the hook's JSON output, or "" to add nothing. With briefed_dir, a retro is offered again in
    the same session only if a later prompt fits it much better."""
    if env.get(CHILD_ENV):
        return ""
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return ""
    prompt = data.get("prompt") if isinstance(data, dict) else None
    if not isinstance(prompt, str):
        return ""
    # Claude Code can put thousands of characters of its own, such as browser instructions, before the message.
    prompt = persons_text(prompt)
    if is_automatic(prompt) or prompt.startswith("/") or len(prompt.split()) < MIN_PROMPT_WORDS:
        return ""
    state = _state_file(briefed_dir, data.get("session_id"))
    offered = _already_offered(state) if state else None
    # With no state, this is the session's first search, or the hook can't tell: both count as the first.
    follow_up = offered is not None and is_short_follow_up(prompt)
    matches = find_offers(prompt, folder, offered or {}, follow_up)
    if state and (matches or offered is None):
        _remember(state, matches)
    if not matches:
        return ""
    context = _briefing(matches, folder)
    return json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}})
