"""Retrobrief: write retros of your Claude Code sessions, and brief Claude with them before similar work."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from retrobrief.digest import is_long
from retrobrief.doctor import PROBLEM, WARNING, Check, check_setup
from retrobrief.hook import build_context, run_hook
from retrobrief.models import DEFAULT_MODELS, make_model
from retrobrief.report import read_use, report
from retrobrief.retro import Model, display_path, make_retro, read_retro, write_retro
from retrobrief.search import load_retros, search
from retrobrief.settings import make, show_path, turn_off, turn_on
from retrobrief.transcript import Session, load_session

ModelFactory = Callable[[str, "str | None"], Model]
SNIPPET_CHARS = 160
# A session changed this recently may still be running, so --new leaves it for later.
IN_PROGRESS_SECONDS = 10 * 60
DEFAULT_NEW_LIMIT = 5
DEFAULT_MIN_STEPS = 20
DEFAULT_REPORT_DAYS = 7
WORKTREE = re.compile(r"/(?:\.claude/|\.)?worktrees/")  # "shop/.claude/worktrees/brave-turing" belongs to "shop"


def sessions_dir() -> Path:
    return Path(os.environ.get("RETROBRIEF_SESSIONS_DIR", Path.home() / ".claude" / "projects"))


def retros_dir() -> Path:
    return Path(os.environ.get("RETROBRIEF_HOME", Path.home() / ".retrobrief" / "retros"))


def briefed_dir() -> Path:
    """Where the hook remembers which retros each session was already offered."""
    return Path(os.environ.get("RETROBRIEF_STATE_DIR", Path.home() / ".retrobrief" / "briefed"))


def _session_files(project: str | None = None) -> list[Path]:
    """The newest file of each session, newest first. With a project, only sessions of folders with that text in their name."""
    # Claude Code names a session folder after the project's path, with "-" for all but plain letters and digits.
    wanted = re.sub(r"[^a-z0-9]", "-", (project or "").lower())
    files = [p for p in sessions_dir().glob("*/*.jsonl") if p.is_file()]
    newest: dict[str, Path] = {}
    matching = set()
    for path in sorted(files, key=lambda p: p.stat().st_mtime, reverse=True):
        newest.setdefault(path.stem, path)
        if wanted in path.parent.name.lower():
            matching.add(path.stem)
    return [path for session_id, path in newest.items() if session_id in matching]


def _files_of(path: Path) -> list[Path]:
    """All files of this session, this one first."""
    return [path, *(folder / path.name for folder in sorted(sessions_dir().iterdir())
                    if folder != path.parent and (folder / path.name).is_file())]


def _load(path: Path) -> Session:
    """Read a session, from all its files if it has more than one."""
    return load_session(*_files_of(path))


def _find_session(prefix: str) -> Path:
    matches = [p for p in _session_files() if p.stem.startswith(prefix)]
    if not matches:
        raise LookupError(f"No session matches '{prefix}'. Run 'retrobrief list' to see session ids.")
    if len(matches) > 1:
        raise LookupError(f"'{prefix}' matches {len(matches)} sessions. Type more of the id.")
    return matches[0]


def _retro_file(session_id: str) -> Path:
    return retros_dir() / f"{session_id}.md"


def _stamp(seconds: float) -> str:
    """A time, written the way transcripts write it."""
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _changed(path: Path) -> str:
    """When a file last changed."""
    return _stamp(path.stat().st_mtime)


def _covers_until(retro_file: Path) -> str:
    """The time of the last step a retro covers. Older retros don't say, so there it is the file's date."""
    return read_retro(retro_file).ended or _changed(retro_file)


def _steps_since_retro(path: Path, session: Session | None = None) -> int:
    """How many steps a session took after its retro was written. A retro that can't be read is left alone: 0."""
    try:
        covered = _covers_until(_retro_file(path.stem))
    except ValueError:
        return 0
    if _changed(path) <= covered:
        return 0
    return sum(event.time > covered for event in (session or _load(path)).events)


def _steps_project_title(session: Session, folder: str = "") -> str:
    project = Path(WORKTREE.split(session.cwd)[0]).name or folder
    return f"{len(session.events):>5} steps  {project[:16]:<16}  {session.title}"


def cmd_list(args: argparse.Namespace) -> int:
    shown = 0
    for path in _session_files(args.project):
        session = _load(path)
        if not session.events:
            continue
        mark = " "
        if _retro_file(session.id).exists():
            mark = "↻" if _steps_since_retro(path, session) >= DEFAULT_MIN_STEPS else "✓"
        print(f"{mark} {session.id[:8]}  {session.started[:10]}  {_steps_project_title(session, path.parent.name)}")
        shown += 1
        if shown >= args.limit:
            break
    if not shown:
        print("No sessions found.")
    return 0


def _sessions_needing_retros(paths: list[Path], limit: int, min_steps: int) -> tuple[list[tuple[Session, int]], dict[str, int]]:
    """The first of these sessions that are finished and need a retro, and how many were skipped for each reason.

    Each comes with its number of steps since its retro: 0 means it has none yet. A session that went on
    after its retro needs an update once it has min_steps new steps, the same as for a new session.
    """
    chosen: list[tuple[Session, int]] = []
    skipped = {"have": 0, "short": 0, "program": 0, "running": 0}
    running_since = time.time() - IN_PROGRESS_SECONDS
    for path in paths:
        if len(chosen) >= limit:
            break
        has_retro = _retro_file(path.stem).exists()
        new_steps = _steps_since_retro(path) if has_retro else 0
        if has_retro and new_steps < max(min_steps, 1):
            skipped["have"] += 1
        elif path.stat().st_mtime > running_since:
            skipped["running"] += 1
        else:
            session = _load(path)
            if session.by_program:
                skipped["program"] += 1
            elif len(session.events) < min_steps:
                skipped["short"] += 1
            else:
                chosen.append((session, new_steps))
    return chosen, skipped


def _confirm(question: str) -> bool:
    try:
        answer = input(question)
    except EOFError:
        print("\nCancelled: can't ask for confirmation here. Add --yes to run without asking.")
        return False
    if answer.strip().lower() in ("y", "yes"):
        return True
    print("Cancelled.")
    return False


def _count(number: int, word: str) -> str:
    return f"{number} {word}{'' if number == 1 else 's'}"


def _price_mark(steps: int) -> str:
    return "  (long session: about twice the price)" if is_long(steps) else ""


def _write_and_update(write: str, new: int, update: str, updates: int) -> str:
    """Like "Wrote 2 retros", "Updated 1 retro" or "Wrote 2 retros and updated 1"."""
    if not updates:
        return f"{write} {_count(new, 'retro')}"
    return f"{write} {_count(new, 'retro')} and {update} {updates}" if new else f"{update} {_count(updates, 'retro')}"


def _update_or_make(session: Session, model: Model, update: bool) -> Path:
    file = _retro_file(session.id)
    earlier = replace(read_retro(file), ended=_covers_until(file)) if update else None
    return write_retro(make_retro(session, model, earlier), retros_dir())


def _retro_new(args: argparse.Namespace, model_factory: ModelFactory) -> int:
    paths = _session_files(args.project)
    if args.project and not paths:
        print(f'No sessions in a project folder with "{args.project}" in its name.')
        return 0
    sessions, skipped = _sessions_needing_retros(paths, args.limit, args.min_steps)
    reasons = [f"{skipped['have']} already have a retro", f"{skipped['short']} under {args.min_steps} steps",
               f"{skipped['program']} started by a program, not by you",
               f"{skipped['running']} changed in the last {IN_PROGRESS_SECONDS // 60} minutes (may still be running)"]
    noted = [reason for reason in reasons if not reason.startswith("0 ")]
    if noted:
        print("Skipped: " + "; ".join(noted) + ".")
    if not sessions:
        print("No sessions need a retro.")
        return 0
    model_name = args.model or DEFAULT_MODELS[args.provider]
    updates = sum(new_steps > 0 for _, new_steps in sessions)
    plan = _write_and_update("write", len(sessions) - updates, "update", updates)
    print(f"Will {plan} with {args.provider} ({model_name}), {_count(len(sessions), 'model call')}:")
    for session, new_steps in sessions:
        since = f"  ({_count(new_steps, 'new step')} since its retro)" if new_steps else ""
        print(f"  {session.id[:8]}  {_steps_project_title(session)}{since}{_price_mark(new_steps or len(session.events))}")
    if not args.yes and not _confirm("Continue? [y/N] "):
        return 0
    model = model_factory(args.provider, args.model)
    written, updated, failed = 0, 0, 0
    for session, new_steps in sessions:
        print(f"Reading '{session.title}' ({len(session.events)} steps)…", file=sys.stderr)
        try:
            print(f"Saved {_update_or_make(session, model, new_steps > 0)}")
            written, updated = (written, updated + 1) if new_steps else (written + 1, updated)
        except (ValueError, RuntimeError, OSError) as error:
            print(f"retrobrief: {session.id[:8]} failed: {error}", file=sys.stderr)
            failed += 1
    done = _write_and_update("wrote", written, "updated", updated)
    print(done[0].upper() + done[1:] + (f", {failed} failed." if failed else "."))
    return 1 if failed else 0


def cmd_retro(args: argparse.Namespace, model_factory: ModelFactory) -> int:
    if bool(args.session) == bool(args.new):
        raise ValueError("Give either a session id or --new.")
    if args.project and not args.new:
        raise ValueError("--project only works with --new.")
    if args.new and (args.limit < 1 or args.min_steps < 0):
        raise ValueError("--limit must be 1 or more, and --min-steps 0 or more.")
    if args.new:
        return _retro_new(args, model_factory)
    path = _find_session(args.session)
    target = _retro_file(path.stem)
    session = _load(path)
    update = target.exists() and not args.force
    if update and not (new_steps := _steps_since_retro(path, session)):
        print(f"Retro already exists: {target} (use --force to rewrite it)")
        return 0
    since = f", {new_steps} new since its retro" if update else ""
    mark = _price_mark(new_steps if update else len(session.events))
    print(f"Reading '{session.title}' ({len(session.events)} steps{since}) with {args.provider}…{mark}", file=sys.stderr)
    print(f"Saved {_update_or_make(session, model_factory(args.provider, args.model), update)}")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    results = search(" ".join(args.query), retros_dir(), limit=args.limit)
    if not results:
        print("No retros match. Write one with 'retrobrief retro <session id>'.")
        return 0
    for result in results:
        retro = result.retro
        prose = [line for line in retro.body.splitlines() if not line.lstrip().startswith("#")]
        snippet = " ".join(" ".join(prose).split())[:SNIPPET_CHARS]
        print(f"{retro.session_id[:8]}  {result.score:5.2f}  {retro.title}\n          [{', '.join(retro.tags)}] {snippet}…\n")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    matches = [p for p in sorted(retros_dir().glob("*.md")) if p.stem.startswith(args.session)]
    if len(matches) != 1:
        raise LookupError(f"Found {len(matches)} retros for '{args.session}'. Need exactly one.")
    retro = read_retro(matches[0])
    print(f"# {retro.title}\n\nProject: {retro.project}  ·  Started: {retro.started[:10]}  ·  Tags: {', '.join(retro.tags)}\n")
    print(retro.body)
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    """Print the notes the hook would offer Claude for this task."""
    briefing = build_context(" ".join(args.task), retros_dir())
    print(briefing or "No retro matches this task.")
    return 0


def cmd_hook() -> int:
    """Claude Code UserPromptSubmit hook. Never blocks the prompt: problems go to stderr, exit 0."""
    try:
        output = run_hook(sys.stdin.read(), retros_dir(), os.environ, briefed_dir())
    except Exception as error:  # noqa: BLE001 - a broken hook must not stop the user's prompt
        print(f"retrobrief hook: {error}", file=sys.stderr)
        return 0
    if output:
        print(output)
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    if args.days < 1:
        raise ValueError("--days must be 1 or more.")
    since = _stamp(time.time() - args.days * 24 * 60 * 60)
    period = f"the last {_count(args.days, 'day')}" if args.days > 1 else "the last day"
    where = f', in folders with "{args.project}" in their name' if args.project else ""
    uses = []
    for path in _session_files(args.project):
        if _changed(path) < since:
            break  # they come newest first
        session = _load(path)
        if session.by_program or not any(event.kind == "prompt" and event.time >= since for event in session.events):
            continue
        files = _files_of(path)
        helpers = [helper for file in files for helper in sorted((file.parent / file.stem / "subagents").rglob("*.jsonl"))]
        uses.append(read_use(session, files + helpers, since))
    if not uses:
        print(f"No sessions in {period}{where}.")
        return 0
    notes = {note.session_id: note.title for note in load_retros(retros_dir())}
    searched = {file.name for file in briefed_dir().glob("*")}
    print(f"Notes in {period}{where}\n\n{report(uses, notes, searched)}")
    return 0


def _print_checks(checks: list[Check]) -> list[str]:
    """Print what the check of the setup found, and return the marks."""
    for check in checks:
        print(f"{check.mark} {check.text}")
        for line in check.fix.splitlines():
            print(f"    {line}")
    return [check.mark for check in checks]


def _own_program() -> str:
    """The full path of the installed retrobrief command: the one that is running, or else the one on the PATH."""
    running = Path(sys.argv[0])
    found = str(running) if running.name == "retrobrief" and running.is_file() else shutil.which("retrobrief")
    if not found or "/.cache/" in os.path.abspath(found):  # uvx and "pipx run" delete theirs again later
        raise LookupError("Retrobrief isn't installed yet. First run: pipx install git+https://github.com/devtudorsirbu/retrobrief")
    return os.path.abspath(found)


def cmd_setup(args: argparse.Namespace) -> int:
    folder = Path.cwd().resolve()
    change = turn_off(folder, retros_dir()) if args.remove else turn_on(_own_program(), folder, retros_dir())
    file, elsewhere = show_path(change.file), " and ".join(map(show_path, change.elsewhere))
    if change.steps:
        print(f"This changes {file}, your Claude Code settings for all projects:\n")
        print("\n".join(f"  {step}" for step in change.steps))
        print(f"\nEverything else in it stays as it is{', and you get a copy of the old file' if change.before is not None else ''}.")
        if not args.yes and not _confirm("Continue? [y/N] "):
            return 0
        backup = make(change)
        print("Done." + (f" The old file is {show_path(backup)}" if backup else ""))
    if args.remove:
        print("Retrobrief is off." if change.steps else f"Retrobrief isn't on in {file}.")
        if elsewhere:
            print(f"It is still on for this folder, in {elsewhere}. Take it out there by hand.")
        print(f"Your notes stay in {show_path(retros_dir())}.")
        return 0
    if not change.steps and not elsewhere:
        print("Retrobrief is already on for all your projects.")
    if elsewhere:
        print(f"Retrobrief is on only for this folder, in {elsewhere}. To turn it on for all your projects, take the hook out "
              "there and run this again. On in both places, it would search twice.")
    print("\nThe check:")
    checks = check_setup(folder, retros_dir(), sessions_dir(), briefed_dir())
    first_notes = any(check.text.startswith("Notes: no notes yet") for check in checks)
    marks = _print_checks([check for check in checks if not check.text.startswith("Notes: no notes yet")])
    if PROBLEM in marks:
        print("\nThe lines with ✗ still stop it from working.")
        return 1
    if first_notes:
        print("\nLast step: write your first notes with: retrobrief retro --new\nIt shows what it will do and asks first.")
    else:
        print("\nEverything works." if WARNING not in marks else "\nIt works. The lines with ! are worth a look.")
    if change.steps:
        print("New Claude Code sessions use it. To undo this: retrobrief setup --remove")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    folder = Path(args.folder).expanduser()
    if not folder.is_dir():
        raise LookupError(f"There is no folder {folder}.")
    checks = check_setup(folder, retros_dir(), sessions_dir(), briefed_dir())
    print(f"Retrobrief in {display_path(str(folder.resolve()))}\n")
    marks = _print_checks(checks)
    problems = marks.count(PROBLEM)
    if problems:
        print(f"\n{_count(problems, 'problem')} to fix (✗).")
    else:
        print("\nIt works. The lines with ! are worth a look." if WARNING in marks else "\nEverything works.")
    return 1 if problems else 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="retrobrief", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list", help="list recent Claude Code sessions (✓ = has a retro, ↻ = went on after it)")
    listing.add_argument("--project", help="only folders whose name contains this text")
    listing.add_argument("--limit", type=int, default=20)
    retro = sub.add_parser("retro", help="write a retro of a finished session")
    retro.add_argument("session", nargs="?", help="session id or its first characters")
    retro.add_argument("--new", action="store_true", help="write retros for recent sessions without one, and update those of sessions that went on")
    retro.add_argument("--project", help="with --new: only folders whose name contains this text")
    retro.add_argument("--limit", type=int, default=DEFAULT_NEW_LIMIT,
                       help=f"with --new: at most this many retros (default {DEFAULT_NEW_LIMIT})")
    retro.add_argument("--min-steps", type=int, default=DEFAULT_MIN_STEPS,
                       help=f"with --new: skip sessions with fewer steps (default {DEFAULT_MIN_STEPS})")
    retro.add_argument("--yes", action="store_true", help="with --new: don't ask before calling the model")
    retro.add_argument("--provider", choices=sorted(DEFAULT_MODELS), default="claude")
    retro.add_argument("--model", help="model name (default: sonnet for claude, glm-5.3 for glm)")
    retro.add_argument("--force", action="store_true", help="rewrite an existing retro from scratch")
    brief = sub.add_parser("brief", help="print the notes Claude would be offered for a task")
    brief.add_argument("task", nargs="+", help="the task, as you would type it to Claude")
    find = sub.add_parser("search", help="search your retros")
    find.add_argument("query", nargs="+")
    find.add_argument("--limit", type=int, default=5)
    show = sub.add_parser("show", help="print a retro")
    show.add_argument("session", help="session id or its first characters")
    setup = sub.add_parser("setup", help="turn Retrobrief on in Claude Code's settings, for all projects; asks first")
    setup.add_argument("--remove", action="store_true", help="turn it off again; your notes stay")
    setup.add_argument("--yes", action="store_true", help="don't ask before changing the settings")
    doctor = sub.add_parser("doctor", help="check that everything is set up and works; changes nothing")
    doctor.add_argument("folder", nargs="?", default=".", help="the project to check (default: this folder)")
    use = sub.add_parser("report", help="show which notes Claude was offered, and which it opened")
    use.add_argument("--days", type=int, default=DEFAULT_REPORT_DAYS, help=f"how many days to look back (default {DEFAULT_REPORT_DAYS})")
    use.add_argument("--project", help="only folders whose name contains this text")
    sub.add_parser("hook", help="Claude Code UserPromptSubmit hook: reads the hook JSON on stdin")
    return parser


def main(argv: list[str] | None = None, model_factory: ModelFactory = make_model) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "list":
            return cmd_list(args)
        if args.command == "retro":
            return cmd_retro(args, model_factory)
        if args.command == "brief":
            return cmd_brief(args)
        if args.command == "search":
            return cmd_search(args)
        if args.command == "hook":
            return cmd_hook()
        if args.command == "report":
            return cmd_report(args)
        if args.command == "setup":
            return cmd_setup(args)
        if args.command == "doctor":
            return cmd_doctor(args)
        return cmd_show(args)
    except (LookupError, ValueError, RuntimeError, OSError) as error:
        print(f"retrobrief: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
