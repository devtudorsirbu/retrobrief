"""Retrobrief: write retros of your Claude Code sessions, and brief Claude with them before similar work."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Callable

from retrobrief.hook import build_context, run_hook
from retrobrief.models import DEFAULT_MODELS, make_model
from retrobrief.retro import Model, make_retro, read_retro, write_retro
from retrobrief.search import search
from retrobrief.transcript import Session, load_session

ModelFactory = Callable[[str, "str | None"], Model]
SNIPPET_CHARS = 160
# A session changed this recently may still be running, so --new leaves it for later.
IN_PROGRESS_SECONDS = 10 * 60
DEFAULT_NEW_LIMIT = 5
DEFAULT_MIN_STEPS = 20


def sessions_dir() -> Path:
    return Path(os.environ.get("RETROBRIEF_SESSIONS_DIR", Path.home() / ".claude" / "projects"))


def retros_dir() -> Path:
    return Path(os.environ.get("RETROBRIEF_HOME", Path.home() / ".retrobrief" / "retros"))


def briefed_dir() -> Path:
    """Where the hook remembers which retros each session was already briefed with."""
    return Path(os.environ.get("RETROBRIEF_STATE_DIR", Path.home() / ".retrobrief" / "briefed"))


def _session_files() -> list[Path]:
    files = [p for p in sessions_dir().glob("*/*.jsonl") if p.is_file()]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def _find_session(prefix: str) -> Path:
    matches = [p for p in _session_files() if p.stem.startswith(prefix)]
    if not matches:
        raise LookupError(f"No session matches '{prefix}'. Run 'retrobrief list' to see session ids.")
    if len(matches) > 1:
        raise LookupError(f"'{prefix}' matches {len(matches)} sessions. Type more of the id.")
    return matches[0]


def cmd_list(args: argparse.Namespace) -> int:
    shown = 0
    for path in _session_files():
        if args.project and args.project.lower() not in path.parent.name.lower():
            continue
        session = load_session(path)
        if not session.events:
            continue
        mark = "✓" if (retros_dir() / f"{session.id}.md").exists() else " "
        project = Path(session.cwd).name if session.cwd else path.parent.name
        print(f"{mark} {session.id[:8]}  {session.started[:10]}  {len(session.events):>5} steps  {project[:16]:<16}  {session.title}")
        shown += 1
        if shown >= args.limit:
            break
    if not shown:
        print("No sessions found.")
    return 0


def _sessions_needing_retros(limit: int, min_steps: int) -> tuple[list[Session], dict[str, int]]:
    """The newest finished sessions without a retro, and how many were skipped for each reason."""
    chosen: list[Session] = []
    skipped = {"have": 0, "short": 0, "running": 0}
    running_since = time.time() - IN_PROGRESS_SECONDS
    for path in _session_files():
        if len(chosen) >= limit:
            break
        if (retros_dir() / f"{path.stem}.md").exists():
            skipped["have"] += 1
        elif path.stat().st_mtime > running_since:
            skipped["running"] += 1
        else:
            session = load_session(path)
            if len(session.events) < min_steps:
                skipped["short"] += 1
            else:
                chosen.append(session)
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


def _retro_new(args: argparse.Namespace, model_factory: ModelFactory) -> int:
    sessions, skipped = _sessions_needing_retros(args.limit, args.min_steps)
    reasons = [f"{skipped['have']} already have a retro", f"{skipped['short']} under {args.min_steps} steps",
               f"{skipped['running']} changed in the last {IN_PROGRESS_SECONDS // 60} minutes (may still be running)"]
    noted = [reason for reason in reasons if not reason.startswith("0 ")]
    if noted:
        print("Skipped: " + "; ".join(noted) + ".")
    if not sessions:
        print("No sessions need a retro.")
        return 0
    model_name = args.model or DEFAULT_MODELS[args.provider]
    calls = f"{len(sessions)} model call{'s' if len(sessions) != 1 else ''}"
    print(f"Will write {len(sessions)} retro{'s' if len(sessions) != 1 else ''} with {args.provider} ({model_name}), {calls}:")
    for session in sessions:
        print(f"  {session.id[:8]}  {len(session.events):>5} steps  {session.title}")
    if not args.yes and not _confirm("Continue? [y/N] "):
        return 0
    model = model_factory(args.provider, args.model)
    written, failed = 0, 0
    for session in sessions:
        print(f"Reading '{session.title}' ({len(session.events)} steps)…", file=sys.stderr)
        try:
            print(f"Saved {write_retro(make_retro(session, model), retros_dir())}")
            written += 1
        except (ValueError, RuntimeError, OSError) as error:
            print(f"retrobrief: {session.id[:8]} failed: {error}", file=sys.stderr)
            failed += 1
    print(f"Wrote {written} retro{'s' if written != 1 else ''}" + (f", {failed} failed." if failed else "."))
    return 1 if failed else 0


def cmd_retro(args: argparse.Namespace, model_factory: ModelFactory) -> int:
    if bool(args.session) == bool(args.new):
        raise ValueError("Give either a session id or --new.")
    if args.new and (args.limit < 1 or args.min_steps < 0):
        raise ValueError("--limit must be 1 or more, and --min-steps 0 or more.")
    if args.new:
        return _retro_new(args, model_factory)
    path = _find_session(args.session)
    target = retros_dir() / f"{path.stem}.md"
    if target.exists() and not args.force:
        print(f"Retro already exists: {target} (use --force to rewrite it)")
        return 0
    session = load_session(path)
    print(f"Reading '{session.title}' ({len(session.events)} steps) with {args.provider}…", file=sys.stderr)
    retro = make_retro(session, model_factory(args.provider, args.model))
    print(f"Saved {write_retro(retro, retros_dir())}")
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
    """Print the briefing the hook would give Claude for this task."""
    briefing = build_context(" ".join(args.task), retros_dir())
    print(briefing or "No retro matches this task well enough to brief on.")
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


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="retrobrief", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list", help="list recent Claude Code sessions (✓ = has a retro)")
    listing.add_argument("--project", help="only folders whose name contains this text")
    listing.add_argument("--limit", type=int, default=20)
    retro = sub.add_parser("retro", help="write a retro of a finished session")
    retro.add_argument("session", nargs="?", help="session id or its first characters")
    retro.add_argument("--new", action="store_true", help="write retros for recent sessions that don't have one")
    retro.add_argument("--limit", type=int, default=DEFAULT_NEW_LIMIT,
                       help=f"with --new: at most this many retros (default {DEFAULT_NEW_LIMIT})")
    retro.add_argument("--min-steps", type=int, default=DEFAULT_MIN_STEPS,
                       help=f"with --new: skip sessions with fewer steps (default {DEFAULT_MIN_STEPS})")
    retro.add_argument("--yes", action="store_true", help="with --new: don't ask before calling the model")
    retro.add_argument("--provider", choices=sorted(DEFAULT_MODELS), default="claude")
    retro.add_argument("--model", help="model name (default: sonnet for claude, glm-5.3 for glm)")
    retro.add_argument("--force", action="store_true", help="rewrite an existing retro")
    brief = sub.add_parser("brief", help="print the briefing Claude would get for a task")
    brief.add_argument("task", nargs="+", help="the task, as you would type it to Claude")
    find = sub.add_parser("search", help="search your retros")
    find.add_argument("query", nargs="+")
    find.add_argument("--limit", type=int, default=5)
    show = sub.add_parser("show", help="print a retro")
    show.add_argument("session", help="session id or its first characters")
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
        return cmd_show(args)
    except (LookupError, ValueError, RuntimeError, OSError) as error:
        print(f"retrobrief: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
