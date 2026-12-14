"""Claude Code UserPromptSubmit hook: add tips from matching retros to Claude's context.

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

from retrobrief.retro import Retro
from retrobrief.search import Result, search

CHILD_ENV = "RETROBRIEF_CHILD"  # set on Retrobrief's own `claude -p` calls, so they skip this hook
# Share of the best possible score below which a match is too weak to be worth the context.
# Raw BM25 scores grow with the size of the library, so a fixed score floor let more stray
# matches through as retros were added; this share drifts far less. A long, chatty prompt has
# many words no retro covers, so its share stays low. Tuned on the prompts in
# tests/test_hook.py, in libraries of 5 to 502 retros, with and without words shared across
# retros: relevant matches had 0.299 or more, irrelevant ones 0.201 or less.
MIN_STRENGTH = 0.25
MAX_RESULTS = 2
MAX_CONTEXT_CHARS = 1500
MIN_PROMPT_WORDS = 3
KEPT_SECTIONS = ("Outcome", "Dead ends", "Reusable tips")
SECTION = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
SAFE_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]+$")
# Which retros each session was already briefed with is kept this long. Claude Code itself
# keeps session transcripts for 30 days by default.
STATE_MAX_AGE_SECONDS = 30 * 24 * 60 * 60
HEADER = "Retrobrief briefing: lessons from similar past sessions. Use them if they apply; ignore them if not."


def _sections(body: str) -> dict[str, str]:
    parts = SECTION.split(body)
    return {name.strip(): text.strip() for name, text in zip(parts[1::2], parts[2::2])}


def _summary(retro: Retro, limit: int) -> str:
    sections = _sections(retro.body)
    date = retro.started[:10]  # shown so Claude can weigh how current a lesson is
    lines = [f"### {retro.title} (session {retro.session_id[:8]}{', ' + date if date else ''})"]
    lines += [f"{name}:\n{sections[name]}" for name in KEPT_SECTIONS if sections.get(name)]
    text = "\n".join(lines)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _strong_matches(prompt: str, folder: Path, skip: set[str]) -> list[Result]:
    """The best retros for the prompt that clear MIN_STRENGTH, leaving out the ids in skip."""
    results = search(prompt, folder, limit=MAX_RESULTS + len(skip))
    return [r for r in results if r.strength >= MIN_STRENGTH and r.retro.session_id not in skip][:MAX_RESULTS]


def _briefing(results: list[Result]) -> str:
    if not results:
        return ""
    per_result = (MAX_CONTEXT_CHARS - len(HEADER) - 2 * len(results)) // len(results)
    blocks = [_summary(r.retro, per_result) for r in results]
    return "\n\n".join([HEADER, *blocks])


def build_context(prompt: str, folder: Path) -> str:
    return _briefing(_strong_matches(prompt, folder, set()))


def _state_file(briefed_dir: Path | None, session_id: object) -> Path | None:
    """Where this session's briefed retro ids are kept, or None to keep no state."""
    if briefed_dir is None or not isinstance(session_id, str) or not SAFE_SESSION_ID.match(session_id):
        return None
    return briefed_dir / session_id


def _already_briefed(state: Path) -> set[str]:
    try:
        return set(state.read_text(encoding="utf-8").split())
    except FileNotFoundError:
        return set()
    except OSError as error:
        print(f"retrobrief hook: could not read briefing state: {error}", file=sys.stderr)
        return set()


def _remember(state: Path, retro_ids: list[str]) -> None:
    """Record the briefed retros, and drop state older than STATE_MAX_AGE_SECONDS. Never fails the hook."""
    try:
        state.parent.mkdir(parents=True, exist_ok=True)
        with state.open("a", encoding="utf-8") as file:
            file.write("".join(f"{retro_id}\n" for retro_id in retro_ids))
        cutoff = time.time() - STATE_MAX_AGE_SECONDS
        for old in state.parent.iterdir():
            if old.is_file() and old.stat().st_mtime < cutoff:
                old.unlink(missing_ok=True)
    except OSError as error:
        print(f"retrobrief hook: could not save briefing state: {error}", file=sys.stderr)


def run_hook(payload: str, folder: Path, env: Mapping[str, str], briefed_dir: Path | None = None) -> str:
    """Return the hook's JSON output, or "" to add nothing. With briefed_dir, each retro is briefed once per session."""
    if env.get(CHILD_ENV):
        return ""
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return ""
    prompt = data.get("prompt") if isinstance(data, dict) else None
    if not isinstance(prompt, str) or prompt.lstrip().startswith("/") or len(prompt.split()) < MIN_PROMPT_WORDS:
        return ""
    state = _state_file(briefed_dir, data.get("session_id"))
    results = _strong_matches(prompt, folder, _already_briefed(state) if state else set())
    if not results:
        return ""
    if state:
        _remember(state, [r.retro.session_id for r in results])
    context = _briefing(results)
    return json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}})
