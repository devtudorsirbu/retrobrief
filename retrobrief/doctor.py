"""Check the setup: is the hook on in this folder, does it work, and may Claude read the notes?

It only looks. It changes no file, makes no model call, and tries the hook without leaving a trace.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import time
from contextlib import redirect_stderr
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from retrobrief.hook import CHILD_ENV, find_offers
from retrobrief.retro import Retro, read_retro
from retrobrief.settings import (
    EVENT, Hook, Program, as_dict, as_list, covers, find_hooks, folder_in, may_read, plain_program, read_rule, settings_files, show_path, user_file,
)

OK, WARNING, PROBLEM = "✓", "!", "✗"
TEST_TIMEOUT_SECONDS = 20
MAX_TITLES_TRIED = 10


@dataclass(frozen=True)
class Check:
    mark: str
    text: str
    fix: str = ""


def _when(path: Path) -> str:
    changed = datetime.fromtimestamp(path.stat().st_mtime)
    return f"{changed.day} {changed:%b %Y, %H:%M}"


def _read_all(files: list[Path]) -> tuple[dict[Path, dict], list[Check]]:
    found, problems = {}, []
    for file in files:
        try:
            found[file] = as_dict(json.loads(file.read_text(encoding="utf-8-sig")))
        except (OSError, ValueError) as error:
            problems.append(Check(PROBLEM, f"Settings: {show_path(file)} can't be read ({error}).",
                                  "Claude Code ignores the whole file until this is fixed."))
    return found, problems


def _check_hook(hooks: list[Hook], settings: dict[Path, dict]) -> Check:
    off = [file for file, content in settings.items() if content.get("disableAllHooks") is True]
    if off:
        return Check(PROBLEM, f"Hook: all hooks are off, because of disableAllHooks in {show_path(off[0])}.", "Remove that line.")
    right = [hook for hook in hooks if hook.event == EVENT]
    if not right and hooks:
        return Check(PROBLEM, f"Hook: it is under {hooks[0].event} in {show_path(hooks[0].file)}.", f"Move it to {EVENT}.")
    if not right:
        return Check(PROBLEM, "Hook: not on for this folder, so Claude gets no notes here.",
                     "Turn it on with: retrobrief setup")
    files = [show_path(hook.file) for hook in right]
    if len(right) > 1:
        return Check(WARNING, f"Hook: on twice, in {' and '.join(files)}.", "Remove one of them, or it searches twice for each message.")
    return Check(OK, f"Hook: on for this folder, in {files[0]}")


def _read_notes(library: Path) -> tuple[list[Retro], list[str]]:
    notes, broken = [], []
    for path in sorted(library.glob("*.md"), key=lambda path: path.stat().st_mtime, reverse=True):
        try:
            notes.append(read_retro(path))
        except (OSError, ValueError):
            broken.append(path.name)
    return notes, broken


def _check_notes(library: Path, notes: list[Retro], broken: list[str]) -> Check:
    if broken:
        return Check(WARNING, f"Notes: {len(notes)} in {show_path(library)}, and {len(broken)} can't be read: {', '.join(broken[:3])}",
                     "Rewrite them with: retrobrief retro <session id> --force")
    if not notes:
        return Check(PROBLEM, f"Notes: no notes yet in {show_path(library)}.", "Write the first ones with: retrobrief retro --new")
    return Check(OK, f"Notes: {len(notes)} note{'' if len(notes) == 1 else 's'} in {show_path(library)}")


def _title_to_try(notes: list[Retro], library: Path) -> Retro | None:
    """A note that must be offered to someone who types its title."""
    with redirect_stderr(io.StringIO()):  # notes that can't be read are reported already
        for note in notes[:MAX_TITLES_TRIED]:
            if note.session_id in {offer.retro.session_id for offer in find_offers(note.title, library, {})}:
                return note
    return None


def _try_hook(command: str, program: Program | None, folder: Path, note: Retro | None) -> Check:
    """Run the hook the way Claude Code does, with the title of a note as the message.

    Without a session id in the message, the hook remembers nothing, so no real session misses an offer.
    """
    found = shutil.which(program.name) if program else None
    if program and not found:
        return Check(PROBLEM, f"Test: there is no program at {program.name}.",
                     f"Change the command in the settings to: {shutil.which('retrobrief') or 'the path of retrobrief'} hook")
    # The settings can come with someone else's project, so nothing in the project is run.
    if not program or not found or Path(found).resolve().is_relative_to(folder):
        return Check(WARNING, f"Test: not tried out, because it isn't a plain Retrobrief command: {command}")
    if not note:
        return Check(WARNING, "Test: not tried out, because there is no note to look for.")
    env = {name: value for name, value in os.environ.items() if name != CHILD_ENV}
    message = json.dumps({"hook_event_name": EVENT, "prompt": note.title, "cwd": str(folder)})
    start = time.monotonic()
    try:
        done = subprocess.run([found, "hook"], input=message, capture_output=True, text=True, timeout=TEST_TIMEOUT_SECONDS, cwd=folder,
                              env={**env, **program.settings, "CLAUDE_PROJECT_DIR": str(folder)})
    except (OSError, subprocess.TimeoutExpired) as error:
        return Check(PROBLEM, f"Test: the hook doesn't run ({error}).", "Install Retrobrief again.")
    seconds = time.monotonic() - start
    if f"{note.session_id}.md" not in done.stdout:
        said = (done.stderr.strip().splitlines() or [f"it offered nothing for \"{note.title}\""])[-1]
        return Check(PROBLEM, f"Test: the hook runs, but doesn't work: {said}", "Install Retrobrief again.")
    if "/" not in program.name:
        return Check(WARNING, "Test: the hook works here, but Claude's app may not find it without its full path.",
                     f"Change the command in the settings to: {found} hook")
    return Check(OK, f"Test: the hook offers the right note for \"{note.title}\", in {seconds:.1f} s")


def _check_permission(settings: dict[Path, dict], library: Path, folder: Path) -> Check:
    rules = [as_dict(content.get("permissions")) for content in settings.values()]
    denied = [rule for permissions in rules for rule in as_list(permissions.get("deny")) if covers(rule, library)]
    if denied:
        return Check(PROBLEM, f"Permission: a deny rule stops Claude from reading the notes: {denied[0]}", "Remove that rule.")
    if library.is_relative_to(folder) or may_read(list(settings.values()), library):
        return Check(OK, "Permission: Claude may read the notes without asking you")
    return Check(WARNING, "Permission: Claude has to ask you before it reads a note.",
                 f"Allow it with: retrobrief setup. It adds {read_rule(library)} to permissions.allow in {show_path(user_file())}.")


def _check_use(briefed: Path) -> Check:
    files = sorted((path for path in briefed.glob("*") if path.is_file()), key=lambda path: path.stat().st_mtime)
    if not files:
        return Check(OK, "Use: not used yet. That is normal until you send Claude a message in a new session.")
    offers = [path for path in files if path.stat().st_size]
    return Check(OK, f"Use: last search {_when(files[-1])}; " + (f"last offer {_when(offers[-1])}" if offers else "no note has fitted yet"))


def check_setup(folder: Path, library: Path, sessions: Path, briefed: Path) -> list[Check]:
    folder = folder.resolve()
    settings, checks = _read_all(settings_files(folder))
    hooks = find_hooks(settings)
    hook_check = _check_hook(hooks, settings)
    checks.append(hook_check)
    active = next((hook for hook in hooks if hook.event == EVENT), None)
    if active:
        library = folder_in(active.command, "RETROBRIEF_HOME", folder) or library
        briefed = folder_in(active.command, "RETROBRIEF_STATE_DIR", folder) or briefed
    notes, broken = _read_notes(library)
    checks.append(_check_notes(library, notes, broken))
    if active and hook_check.mark != PROBLEM and notes:
        checks.append(_try_hook(active.command, plain_program(active.command, folder), folder, _title_to_try(notes, library)))
    checks.append(_check_permission(settings, library.absolute(), folder))
    count = sum(1 for _ in sessions.glob("*/*.jsonl"))
    checks.append(Check(OK, f"Sessions: {count} in {show_path(sessions)}") if count else
                  Check(WARNING, f"Sessions: No sessions in {show_path(sessions)}, so there is nothing to write notes about."))
    checks.append(Check(OK, "Writing notes: Claude Code is installed") if shutil.which("claude") else
                  Check(WARNING, "Writing notes: the claude command isn't found here, so Retrobrief can't write notes with it."))
    checks.append(_check_use(briefed))
    return checks
