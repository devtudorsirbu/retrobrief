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
from retrobrief.search import Match, match_prompt, query_terms

CHILD_ENV = "RETROBRIEF_CHILD"  # set on Retrobrief's own `claude -p` calls, so they skip this hook
# How much of the prompt a retro must cover to be worth the context, next to having enough topic
# words in common (search.py). Both were tuned on one invented project with 96 labelled prompts
# and then checked on a second one that played no part in the tuning.
MIN_STRENGTH = 0.4
MAX_RESULTS = 2
MAX_CONTEXT_CHARS = 1500
MIN_PROMPT_WORDS = 3
LESSON_SECTIONS = ("Reusable tips", "Dead ends")  # most useful first
LIST_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s")
SECTION = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
SAFE_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]+$")
# Which retros each session was already briefed with is kept this long. Claude Code itself
# keeps session transcripts for 30 days by default.
STATE_MAX_AGE_SECONDS = 30 * 24 * 60 * 60
HEADER = "Retrobrief briefing: lessons from similar past sessions. Use them if they apply; ignore them if not."


def _sections(body: str) -> dict[str, str]:
    parts = SECTION.split(body)
    return {name.strip(): text.strip() for name, text in zip(parts[1::2], parts[2::2])}


def _lessons(section: str) -> list[str]:
    """The bullets of a section, each with its continuation lines."""
    lessons: list[str] = []
    for line in filter(None, map(str.strip, section.splitlines())):
        if lessons and not LIST_ITEM.match(line):
            lessons[-1] += " " + line
        else:
            lessons.append(line)
    return lessons


def _summary(retro: Retro, limit: int, prompt: str, folder: Path) -> str:
    """The retro's most useful lessons that fit the limit, whole. Points to the file if any are left out."""
    sections = _sections(retro.body)
    date = retro.started[:10]  # shown so Claude can weigh how current a lesson is
    title = f"### {retro.title} (session {retro.session_id[:8]}{', ' + date if date else ''})"
    pointer = f"More lessons from this session: {folder / (retro.session_id + '.md')}"
    asked = query_terms(prompt)
    lessons = [(name, text) for name in LESSON_SECTIONS for text in _lessons(sections.get(name, ""))]
    # Lessons that share words with the prompt come first; ties keep tips before dead ends.
    by_use = sorted(range(len(lessons)), key=lambda i: -len(asked & query_terms(lessons[i][1])))
    outcome = " ".join(sections.get("Outcome", "").split())

    def render(chosen: set[int], with_outcome: bool, with_pointer: bool) -> str:
        lines = [title]
        for name in LESSON_SECTIONS:
            texts = [text for i, (section, text) in enumerate(lessons) if i in chosen and section == name]
            lines += [f"{name}:", *texts] if texts else []
        lines += [f"Outcome: {outcome}"] if with_outcome else []
        return "\n".join([*lines, pointer] if with_pointer else lines)

    everything = render(set(by_use), bool(outcome), False)
    if len(everything) <= limit:
        return everything
    chosen: set[int] = set()
    for index in by_use:
        if len(render(chosen | {index}, False, True)) <= limit:
            chosen.add(index)
    with_outcome = bool(outcome) and len(render(chosen, True, True)) <= limit
    text = render(chosen, with_outcome, True)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _strong_matches(prompt: str, folder: Path, skip: set[str]) -> list[Match]:
    """The best retros for the prompt that are clearly about the same thing, leaving out the ids in skip."""
    strong = [r for r in match_prompt(prompt, folder) if r.enough_in_common and r.strength >= MIN_STRENGTH]
    return [r for r in strong if r.retro.session_id not in skip][:MAX_RESULTS]


def _briefing(results: list[Match], prompt: str, folder: Path) -> str:
    if not results:
        return ""
    per_result = (MAX_CONTEXT_CHARS - len(HEADER) - 2 * len(results)) // len(results)
    blocks = [_summary(r.retro, per_result, prompt, folder) for r in results]
    return "\n\n".join([HEADER, *blocks])


def build_context(prompt: str, folder: Path) -> str:
    return _briefing(_strong_matches(prompt, folder, set()), prompt, folder)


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
    context = _briefing(results, prompt, folder)
    return json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}})
