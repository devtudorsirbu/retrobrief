"""Check the setup: is the hook on in this folder, does it work, and may Claude read the notes?

It only looks. It changes no file, makes no model call, and tries the hook without leaving a trace.
"""

from __future__ import annotations

import io
import json
import os
import re
import shlex
import shutil
import subprocess
import time
from contextlib import redirect_stderr
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from retrobrief.hook import CHILD_ENV, find_offers
from retrobrief.retro import Retro, display_path, read_retro

OK, WARNING, PROBLEM = "✓", "!", "✗"
EVENT = "UserPromptSubmit"
HOOK_TIMEOUT_SECONDS = 20
OWN_SETTINGS = re.compile(r"RETROBRIEF_[A-Z_]+=")
MAX_TITLES_TRIED = 10


@dataclass(frozen=True)
class Check:
    mark: str
    text: str
    fix: str = ""


@dataclass(frozen=True)
class Hook:
    command: str
    event: str
    file: Path


@dataclass(frozen=True)
class Program:
    """A hook command that is safe to try out: one program, with settings for Retrobrief only."""

    name: str
    settings: dict[str, str]


def _show(path: Path) -> str:
    return display_path(str(path))


def _when(path: Path) -> str:
    changed = datetime.fromtimestamp(path.stat().st_mtime)
    return f"{changed.day} {changed:%b %Y, %H:%M}"


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _main_folder(folder: Path) -> Path | None:
    """The main folder of the git repository, also from a subfolder or a worktree."""
    command = ["git", "-C", str(folder), "rev-parse", "--path-format=absolute", "--git-common-dir"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    found = Path(done.stdout.strip())
    return found.parent if done.returncode == 0 and found.name == ".git" else None


def settings_files(folder: Path) -> list[Path]:
    """The settings files that Claude Code uses for a session in this folder.

    Tried with Claude Code 2.1.358: settings.local.json of the repository's main folder counts in its
    subfolders and worktrees as well. settings.json counts only in the folder itself.
    """
    user = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / "settings.json"
    files = [user, folder / ".claude" / "settings.json", folder / ".claude" / "settings.local.json"]
    if main := _main_folder(folder):
        files.append(main / ".claude" / "settings.local.json")
    unique = {file.resolve(): file for file in reversed(files)}
    return [file for file in reversed(unique.values()) if file.is_file()]


def _read_all(files: list[Path]) -> tuple[dict[Path, dict], list[Check]]:
    found, problems = {}, []
    for file in files:
        try:
            found[file] = _dict(json.loads(file.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            problems.append(Check(PROBLEM, f"Settings: {_show(file)} can't be read ({error}).",
                                  "Claude Code ignores the whole file until this is fixed."))
    return found, problems


def _hooks(settings: dict[Path, dict]) -> list[Hook]:
    """The hooks that run Retrobrief."""
    return [
        Hook(hook["command"], event, file)
        for file, content in settings.items()
        for event, groups in _dict(content.get("hooks")).items()
        for group in _list(groups)
        for hook in _list(_dict(group).get("hooks"))
        if isinstance(hook, dict) and isinstance(hook.get("command"), str) and re.search(r"\bretrobrief\b.*\bhook\b", hook["command"], re.DOTALL)
    ]


def _hook_to_add() -> str:
    command = f"{shutil.which('retrobrief') or '$HOME/.local/bin/retrobrief'} hook"
    return json.dumps({"hooks": {EVENT: [{"hooks": [{"type": "command", "command": command, "timeout": 10}]}]}})


def _expand(word: str, folder: Path) -> str:
    for name, value in (("HOME", str(Path.home())), ("CLAUDE_PROJECT_DIR", str(folder))):
        word = word.replace(f"${{{name}}}", value).replace(f"${name}", value)
    return str(Path.home()) + word[1:] if word.startswith("~/") else word


def _folder_in(command: str, name: str, folder: Path) -> Path | None:
    """The folder that the command sets for Retrobrief, such as RETROBRIEF_HOME="$HOME/notes"."""
    match = re.search(rf"""\b{name}=(?:"([^"]*)"|'([^']*)'|(\S+))""", command)
    return Path(_expand(next(filter(None, match.groups()), ""), folder)) if match else None


def _program(command: str, folder: Path) -> Program | None:
    """What the command starts, or None if it does more than run Retrobrief: then it isn't tried out."""
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    settings = {}
    while words and OWN_SETTINGS.match(words[0]):
        name, value = words.pop(0).split("=", 1)
        settings[name] = _expand(value, folder)
    if len(words) != 2 or words[1] != "hook":
        return None
    name = _expand(words[0], folder)
    if "$" in name + "".join(settings.values()) or Path(name).name != "retrobrief":
        return None
    return Program(name, settings)


def _check_hook(hooks: list[Hook], settings: dict[Path, dict]) -> Check:
    off = [file for file, content in settings.items() if content.get("disableAllHooks") is True]
    if off:
        return Check(PROBLEM, f"Hook: all hooks are off, because of disableAllHooks in {_show(off[0])}.", "Remove that line.")
    right = [hook for hook in hooks if hook.event == EVENT]
    if not right and hooks:
        return Check(PROBLEM, f"Hook: it is under {hooks[0].event} in {_show(hooks[0].file)}.", f"Move it to {EVENT}.")
    if not right:
        return Check(PROBLEM, "Hook: not on for this folder, so Claude gets no notes here.",
                     f"Add this to ~/.claude/settings.json, next to what is there:\n{_hook_to_add()}")
    files = [_show(hook.file) for hook in right]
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
        return Check(WARNING, f"Notes: {len(notes)} in {_show(library)}, and {len(broken)} can't be read: {', '.join(broken[:3])}",
                     "Rewrite them with: retrobrief retro <session id> --force")
    if not notes:
        return Check(PROBLEM, f"Notes: no notes yet in {_show(library)}.", "Write the first ones with: retrobrief retro --new")
    return Check(OK, f"Notes: {len(notes)} note{'' if len(notes) == 1 else 's'} in {_show(library)}")


def _title_to_try(notes: list[Retro], library: Path) -> Retro | None:
    """A note that must be offered to someone who types its title."""
    with redirect_stderr(io.StringIO()):  # notes that can't be read are reported already
        for note in notes[:MAX_TITLES_TRIED]:
            if note.session_id in {offer.session_id for offer in find_offers(note.title, library, set())}:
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
        done = subprocess.run([found, "hook"], input=message, capture_output=True, text=True, timeout=HOOK_TIMEOUT_SECONDS, cwd=folder,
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


def _covers(rule: Any, library: Path) -> bool:
    """Whether a permission rule is about reading this folder."""
    if rule == "Read":
        return True
    match = re.fullmatch(r"Read\((.+)\)", rule) if isinstance(rule, str) else None
    if not match:
        return False
    base = re.sub(r"/\*.*\Z", "", match[1])
    if base == "~" or base.startswith("~/"):
        base = str(Path.home()) + base[1:]
    elif base.startswith("//"):  # how Claude Code writes a full path
        base = base[1:]
    else:
        return False  # relative to the project or to the settings file
    return library.is_relative_to(base)


def _check_permission(settings: dict[Path, dict], library: Path, folder: Path) -> Check:
    rules = [_dict(content.get("permissions")) for content in settings.values()]
    denied = [rule for permissions in rules for rule in _list(permissions.get("deny")) if _covers(rule, library)]
    if denied:
        return Check(PROBLEM, f"Permission: a deny rule stops Claude from reading the notes: {denied[0]}", "Remove that rule.")
    extra = [Path(path).expanduser() for permissions in rules for path in _list(permissions.get("additionalDirectories")) if isinstance(path, str)]
    allowed = any(_covers(rule, library) for permissions in rules for rule in _list(permissions.get("allow")))
    if allowed or any(library.is_relative_to(path) for path in [folder, *extra]):
        return Check(OK, "Permission: Claude may read the notes without asking you")
    path = _show(library)
    rule = f"Read({path if path.startswith('~') else '/' + path}/**)"
    return Check(WARNING, "Permission: Claude has to ask you before it reads a note.", f'Add "{rule}" to permissions.allow in ~/.claude/settings.json.')


def _check_use(briefed: Path) -> Check:
    files = sorted((path for path in briefed.glob("*") if path.is_file()), key=lambda path: path.stat().st_mtime)
    if not files:
        return Check(OK, "Use: not used yet. That is normal until you send Claude a message in a new session.")
    offers = [path for path in files if path.stat().st_size]
    return Check(OK, f"Use: last search {_when(files[-1])}; " + (f"last offer {_when(offers[-1])}" if offers else "no note has fitted yet"))


def check_setup(folder: Path, library: Path, sessions: Path, briefed: Path) -> list[Check]:
    folder = folder.resolve()
    settings, checks = _read_all(settings_files(folder))
    hooks = _hooks(settings)
    hook_check = _check_hook(hooks, settings)
    checks.append(hook_check)
    active = next((hook for hook in hooks if hook.event == EVENT), None)
    if active:
        library = _folder_in(active.command, "RETROBRIEF_HOME", folder) or library
        briefed = _folder_in(active.command, "RETROBRIEF_STATE_DIR", folder) or briefed
    notes, broken = _read_notes(library)
    checks.append(_check_notes(library, notes, broken))
    if active and hook_check.mark != PROBLEM and notes:
        checks.append(_try_hook(active.command, _program(active.command, folder), folder, _title_to_try(notes, library)))
    checks.append(_check_permission(settings, library.absolute(), folder))
    count = sum(1 for _ in sessions.glob("*/*.jsonl"))
    checks.append(Check(OK, f"Sessions: {count} in {_show(sessions)}") if count else
                  Check(WARNING, f"Sessions: No sessions in {_show(sessions)}, so there is nothing to write notes about."))
    checks.append(Check(OK, "Writing notes: Claude Code is installed") if shutil.which("claude") else
                  Check(WARNING, "Writing notes: the claude command isn't found here, so Retrobrief can't write notes with it."))
    checks.append(_check_use(briefed))
    return checks
