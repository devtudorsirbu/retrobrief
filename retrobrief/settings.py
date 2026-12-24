"""Claude Code's settings files: find the hook that runs Retrobrief, and turn it on or off."""

from __future__ import annotations

import copy
import json
import os
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from retrobrief.retro import display_path

EVENT = "UserPromptSubmit"
HOOK_TIMEOUT_SECONDS = 10
RUNS_RETROBRIEF = re.compile(r"\bretrobrief\b.*\bhook\b", re.DOTALL)
OWN_SETTINGS = re.compile(r"RETROBRIEF_[A-Z_]+=")
FOLDER_SETTINGS = ("RETROBRIEF_HOME", "RETROBRIEF_STATE_DIR")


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


def show_path(path: Path) -> str:
    return display_path(str(path))


def as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list:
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


def user_file() -> Path:
    """The settings for all projects."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / "settings.json"


def settings_files(folder: Path) -> list[Path]:
    """The settings files that Claude Code uses for a session in this folder.

    Tried with Claude Code 2.1.358: settings.local.json of the repository's main folder counts in its
    subfolders and worktrees as well. settings.json counts only in the folder itself.
    """
    files = [user_file(), folder / ".claude" / "settings.json", folder / ".claude" / "settings.local.json"]
    if main := _main_folder(folder):
        files.append(main / ".claude" / "settings.local.json")
    unique = {file.resolve(): file for file in reversed(files)}
    return [file for file in reversed(unique.values()) if file.is_file()]


def _no_double_names(pairs: list[tuple[str, Any]]) -> dict:
    content = dict(pairs)
    if len(content) < len(pairs):
        raise ValueError("it has the same name twice")
    return content


def parse(text: bytes) -> dict:
    """The content of a settings file. Raises ValueError where Claude Code would ignore the file, and
    where writing it back would lose something."""
    content = json.loads(text.decode("utf-8-sig"), object_pairs_hook=_no_double_names)
    if not isinstance(content, dict):
        raise ValueError("it isn't a list of settings")
    return content


def _runs_retrobrief(hook: Any) -> bool:
    return isinstance(hook, dict) and isinstance(hook.get("command"), str) and bool(RUNS_RETROBRIEF.search(hook["command"]))


def find_hooks(settings: dict[Path, dict]) -> list[Hook]:
    """The hooks that run Retrobrief."""
    return [
        Hook(hook["command"], event, file)
        for file, content in settings.items()
        for event, groups in as_dict(content.get("hooks")).items()
        for group in as_list(groups)
        for hook in as_list(as_dict(group).get("hooks"))
        if _runs_retrobrief(hook)
    ]


def _expand(word: str, folder: Path) -> str:
    for name, value in (("HOME", str(Path.home())), ("CLAUDE_PROJECT_DIR", str(folder))):
        word = word.replace(f"${{{name}}}", value).replace(f"${name}", value)
    return str(Path.home()) + word[1:] if word.startswith("~/") else word


def folder_in(command: str, name: str, folder: Path) -> Path | None:
    """The folder that the command sets for Retrobrief, such as RETROBRIEF_HOME="$HOME/notes"."""
    match = re.search(rf"""\b{name}=(?:"([^"]*)"|'([^']*)'|(\S+))""", command)
    return Path(_expand(next(filter(None, match.groups()), ""), folder)) if match else None


def plain_program(command: str, folder: Path) -> Program | None:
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


def covers(rule: Any, library: Path) -> bool:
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


def may_read(contents: list[dict], library: Path) -> bool:
    """Whether these settings let Claude read the notes without asking."""
    rules = [as_dict(content.get("permissions")) for content in contents]
    extra = [Path(path).expanduser() for permissions in rules for path in as_list(permissions.get("additionalDirectories")) if isinstance(path, str)]
    return any(covers(rule, library) for permissions in rules for rule in as_list(permissions.get("allow"))) or \
        any(library.is_relative_to(path) for path in extra)


def read_rule(library: Path) -> str:
    """The permission to read the notes, and nothing else."""
    path = show_path(library)
    return f"Read({path if path.startswith('~') else '/' + path}/**)"


@dataclass(frozen=True)
class Change:
    """A change of the user's settings that is worked out, but not made yet."""

    file: Path
    before: bytes | None  # None: there is no file yet
    after: dict
    steps: list[str]  # what it does, in words; empty if there is nothing to do
    elsewhere: list[Path]  # other settings files that turn Retrobrief on in this folder


def _start(folder: Path) -> tuple[Path, bytes | None, dict, list[Hook]]:
    """The user's settings file and its content, and the hooks for this folder in other files."""
    file = user_file()
    before = file.read_bytes() if file.is_file() else None
    try:
        content = parse(before) if before is not None else {}
    except ValueError as error:
        raise ValueError(f"{show_path(file)} can't be read ({error}). Nothing is changed. Claude Code ignores the whole file "
                         "until this is fixed.") from None
    others = {}
    for other in settings_files(folder):
        if other.resolve() != file.resolve():
            try:
                others[other] = parse(other.read_bytes())
            except (OSError, ValueError):
                continue  # Claude Code ignores it too
    return file, before, content, [hook for hook in find_hooks(others) if hook.event == EVENT]


def _drop_hooks(content: dict, unwanted: Callable[[str, str], bool]) -> list[str]:
    """Take the unwanted hooks (by event and command) that run Retrobrief out of the settings. Returns their commands."""
    dropped, events = [], as_dict(content.get("hooks"))
    for event, groups in list(events.items()):
        kept = []
        for group in as_list(groups):
            hooks = as_list(as_dict(group).get("hooks"))
            bad = [hook for hook in hooks if _runs_retrobrief(hook) and unwanted(event, hook["command"])]
            dropped += [hook["command"] for hook in bad]
            rest = [hook for hook in hooks if hook not in bad]
            if rest or not bad:
                kept.append({**group, "hooks": rest} if bad else group)
        if groups and not kept:
            del events[event]
        elif isinstance(groups, list):
            events[event] = kept
    if dropped and not events:
        del content["hooks"]
    return dropped


def _place(content: dict, *names: str) -> list:
    """The list at this place in the settings, made if it isn't there."""
    for name in names[:-1]:
        content = content.setdefault(name, {})
        if not isinstance(content, dict):
            raise ValueError(f'"{name}" in {show_path(user_file())} isn\'t what Claude Code expects. Nothing is changed.')
    place = content.setdefault(names[-1], [])
    if not isinstance(place, list):
        raise ValueError(f'"{names[-1]}" in {show_path(user_file())} isn\'t what Claude Code expects. Nothing is changed.')
    return place


def turn_on(program: str, folder: Path, library: Path) -> Change:
    """Work out how to turn Retrobrief on for all projects. The program is the full path of retrobrief."""
    file, before, content, elsewhere = _start(folder)
    after, steps = copy.deepcopy(content), []

    def cannot_work(event: str, command: str) -> bool:
        plain = plain_program(command, folder)
        return event != EVENT or (plain is not None and not ("/" in plain.name and shutil.which(plain.name)))

    broken = _drop_hooks(after, cannot_work)
    steps += [f"- take out a hook that can't work: {command}" for command in broken]
    command = next((hook.command for hook in [*find_hooks({file: after}), *elsewhere]), "")
    if not command:
        plain = next(filter(None, (plain_program(old, folder) for old in broken)), None)
        settings = plain.settings if plain else {name: os.path.abspath(os.environ[name]) for name in FOLDER_SETTINGS if os.environ.get(name)}
        command = " ".join([*(f"{name}={shlex.quote(value)}" for name, value in settings.items()), shlex.quote(program), "hook"])
        _place(after, "hooks", EVENT).append({"hooks": [{"type": "command", "command": command, "timeout": HOOK_TIMEOUT_SECONDS}]})
        steps.append(f"+ search your notes each time you send Claude a message, with: {command}")
    library = (folder_in(command, "RETROBRIEF_HOME", folder) or library).absolute()
    contents = [after, *(parse(hook.file.read_bytes()) for hook in elsewhere)]
    if not may_read(contents, library) and not (elsewhere and library.is_relative_to(folder)):
        _place(after, "permissions", "allow").append(read_rule(library))
        steps.append(f"+ let Claude read your notes, and only those, without asking: {read_rule(library)}")
    return Change(file, before, after, steps, [hook.file for hook in elsewhere])


def turn_off(folder: Path, library: Path) -> Change:
    """Work out how to undo what turn_on does."""
    file, before, content, elsewhere = _start(folder)
    after = copy.deepcopy(content)
    dropped = _drop_hooks(after, lambda event, command: True)
    steps = [f"- take out the hook: {command}" for command in dropped]
    rules = {read_rule((folder_in(command, "RETROBRIEF_HOME", folder) or library).absolute()) for command in [*dropped, ""]}
    permissions = as_dict(after.get("permissions"))
    allow = as_list(permissions.get("allow"))
    if found := [rule for rule in allow if isinstance(rule, str) and rule in rules]:
        steps += [f"- take out the permission: {rule}" for rule in found]
        permissions["allow"] = [rule for rule in allow if rule not in found]
        if not permissions["allow"]:
            del permissions["allow"]
        if not permissions:
            del after["permissions"]
    return Change(file, before, after, steps, [hook.file for hook in elsewhere])


def make(change: Change) -> Path | None:
    """Write the change, and return the copy of the old file if there was one."""
    file = change.file.resolve()  # it can be a link, for example to a folder of dotfiles
    if (file.read_bytes() if file.is_file() else None) != change.before:
        raise RuntimeError(f"{show_path(change.file)} was changed by something else just now. Nothing is changed. Please run this again.")
    file.parent.mkdir(parents=True, exist_ok=True)
    backup, indent = None, "  "
    if change.before is not None:
        stamp, number = time.strftime("%Y%m%d-%H%M%S"), 1
        backup = change.file.with_name(f"{change.file.name}.bak-{stamp}")
        while backup.exists():
            number += 1
            backup = change.file.with_name(f"{change.file.name}.bak-{stamp}-{number}")
        shutil.copy2(file, backup)
        if match := re.search(rb'\n([ \t]+)"', change.before):
            indent = match[1].decode()
    new = file.with_name(f"{file.name}.retrobrief-new")
    new.write_text(json.dumps(change.after, indent=indent, ensure_ascii=False) + "\n", encoding="utf-8")
    if change.before is not None:
        shutil.copymode(file, new)
    os.replace(new, file)  # in one step, so Claude Code never sees half a file
    return backup
