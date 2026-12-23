"""Measure how well Retrobrief works on one repo, using your own past sessions.

Run it from inside the repo you want to test:

    python3 /path/to/retrobrief/baseline/run.py

1. Write retros of the newest finished sessions in that repo (asks first; one model call each).
2. Replay the prompts you really typed, in time order, through the real hook. Each prompt sees
   only retros of sessions that had already ended, so no retro can match its own session.
3. Ask you whether each briefing would have helped, then save a report.

The first results are kept as before.json, and later versions of Retrobrief are compared with them.
It changes neither Retrobrief nor your repo. Everything is saved in
~/.retrobrief/baseline/<repo>/. The report quotes your prompts, so read it before sharing it.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit("This needs Python 3.10 or newer. Yours is " + sys.version.split()[0] + ".")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from retrobrief.cli import DEFAULT_MIN_STEPS, IN_PROGRESS_SECONDS, _session_files  # noqa: E402
from retrobrief.hook import MIN_PROMPT_WORDS, MIN_STRENGTH, run_hook  # noqa: E402
from retrobrief.models import DEFAULT_MODELS, make_model  # noqa: E402
from retrobrief.retro import make_retro, read_retro, write_retro  # noqa: E402
from retrobrief.search import SENTENCE_END, match_prompt  # noqa: E402
from retrobrief.transcript import _events_from_user, load_session  # noqa: E402

NEAR_MISS = 0.25  # below MIN_STRENGTH but above this: worth asking whether the hook missed it
MAX_BRIEFINGS_TO_RATE, MAX_MISSES_TO_RATE = 20, 8
PARALLEL_CALLS = 4
TAIL_BYTES = 256 * 1024
LONG_PROMPT_CHARS = 220
TIMESTAMP = re.compile(r'"timestamp"\s*:\s*"([^"]+)"')


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else ""


def repo_folders() -> list[Path]:
    """The main checkout first, then its other worktrees."""
    lines = git("worktree", "list", "--porcelain").splitlines()
    folders = [Path(line[len("worktree "):]) for line in lines if line.startswith("worktree ")]
    if not folders:
        sys.exit("Run this from inside the git repo you want to test.")
    return folders


def first_cwd(path: Path) -> str:
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if '"cwd"' in line:
                try:
                    cwd = json.loads(line).get("cwd")
                except (json.JSONDecodeError, AttributeError):
                    continue
                if isinstance(cwd, str) and cwd:
                    return cwd
    return ""


def ended(path: Path) -> str:
    """The last timestamp in the transcript (ISO, so it sorts as text)."""
    with open(path, "rb") as handle:
        handle.seek(max(0, path.stat().st_size - TAIL_BYTES))
        stamps = TIMESTAMP.findall(handle.read().decode("utf-8", "replace"))
    return max(stamps) if stamps else ""


def typed_prompts(path: Path) -> list[tuple[str, str]]:
    """(time, text) of each prompt the hook would have searched for."""
    prompts = []
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict) or record.get("type") != "user" or record.get("isSidechain"):
                continue
            stamp = record.get("timestamp")
            for event in _events_from_user(record):
                text = event.text
                if (event.kind == "prompt" and isinstance(stamp, str) and not text.startswith(("<", "/", "[Request interrupted"))
                        and len(text.split()) >= MIN_PROMPT_WORDS):
                    prompts.append((stamp, text))
    return prompts


def write_retros(paths: list[Path], folder: Path, assume_yes: bool) -> None:
    todo = [load_session(p) for p in paths if not (folder / f"{p.stem}.md").exists()]
    if not todo:
        print(f"Reusing the {len(paths)} retros from last time.")
        return
    print(f"\nStep 1. Write {len(todo)} retros with Claude ({DEFAULT_MODELS['claude']}), one model call each:")
    for session in todo:
        print(f"  {session.started[:10]}  {len(session.events):>5} steps  {session.title}")
    print("Each call sends a shortened, redacted log of that session through your Claude Code login.")
    if not assume_yes and input("Continue? [y/N] ").strip().lower() not in ("y", "yes"):
        sys.exit("Stopped. Nothing was sent.")
    model = make_model("claude", None)

    def one(session) -> str:
        begun = time.time()
        try:
            retro = make_retro(session, model)
            write_retro(retro, folder)
        except (ValueError, RuntimeError, OSError) as error:
            return f"  FAILED  {session.title}: {error}"
        return f"  {time.time() - begun:4.0f} s  {retro.title}"

    with ThreadPoolExecutor(PARALLEL_CALLS) as pool:
        for line in pool.map(one, todo):
            print(line, flush=True)


def replay(sessions: list[Path], retros: Path) -> tuple[int, list[dict], list[dict]]:
    """Run every prompt through the hook in time order. Returns (prompts, briefings, near misses)."""
    ready = sorted((ended(p), retros / f"{p.stem}.md") for p in sessions if (retros / f"{p.stem}.md").exists())
    prompts = sorted((stamp, p.stem, text) for p in sessions for stamp, text in typed_prompts(p))
    count, briefings, misses = 0, [], {}
    with tempfile.TemporaryDirectory() as tmp:
        library, state = Path(tmp) / "retros", Path(tmp) / "briefed"
        library.mkdir()
        for stamp, session_id, text in prompts:
            while ready and ready[0][0] < stamp:
                shutil.copy(ready.pop(0)[1], library)
            if not any(library.iterdir()):
                continue
            count += 1
            seen_file = state / session_id
            before = seen_file.read_text().split() if seen_file.exists() else []
            output = run_hook(json.dumps({"prompt": text, "session_id": session_id}), library, {}, state)
            results = {r.retro.session_id: r for r in match_prompt(text, library)}
            item = {"session": session_id, "time": stamp, "prompt": text}
            if output:
                context = json.loads(output)["hookSpecificOutput"]["additionalContext"]
                blocks = re.split(r"\n\n(?=### )", context)[1:]  # one per retro, best first
                for retro_id, block in zip(seen_file.read_text().split()[len(before):], blocks):
                    found = results[retro_id]
                    briefings.append({**item, "retro": retro_id, "title": found.retro.title,
                                      "strength": round(found.strength, 3), "cut_short": block.endswith("…"),
                                      "all_tips": all(tip in block for tip in tip_lines(found.retro.body)),
                                      "matched": matched_part(text, library, retro_id),
                                      "shown": block.split("\n", 1)[-1].replace(str(library), str(retros))})
            elif results:
                best = next(iter(results.values()))
                key = (session_id, best.retro.session_id)
                if (best.enough_in_common and NEAR_MISS <= best.strength < MIN_STRENGTH and best.retro.session_id not in before
                        and best.strength > misses.get(key, {"strength": 0})["strength"]):
                    misses[key] = {**item, "retro": best.retro.session_id, "title": best.retro.title,
                                   "matched": matched_part(text, library, best.retro.session_id),
                                   "strength": round(best.strength, 3)}
    briefed = {(b["session"], b["retro"]) for b in briefings}
    near = [m for key, m in misses.items() if key not in briefed]
    return count, briefings, sorted(near, key=lambda m: -m["strength"])


def short(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def matched_part(prompt: str, library: Path, retro_id: str) -> str:
    """For a long prompt, the two sentences in a row that fit the retro best, so the match can be judged."""
    if len(prompt) <= LONG_PROMPT_CHARS:
        return ""

    def strength(text: str) -> float:
        return next((m.strength for m in match_prompt(text, library) if m.retro.session_id == retro_id and m.enough_in_common), 0)

    sentences = [part for part in SENTENCE_END.split(prompt) if part.strip()][:200]
    pairs = [" ".join(sentences[i:i + 2]) for i in range(len(sentences))]
    best = max(pairs, key=strength, default="")
    return best if best and strength(best) else ""


def tip_lines(body: str) -> list[str]:
    section = body.split("## Reusable tips", 1)[-1] if "## Reusable tips" in body else ""
    return [line.strip() for line in section.splitlines() if line.strip().startswith("-")]


def tips(retros: Path, retro_id: str) -> str:
    return "\n".join("     " + short(line) for line in tip_lines(read_retro(retros / f"{retro_id}.md").body))[:700]


def still_shown(before: dict, briefings: list[dict]) -> str:
    """How many briefings rated not helpful last time are still given for the same prompt."""
    rejected = [b for b in before["briefings"] if b.get("useful") is False]
    now = {(b["session"], b["time"], b["retro"]) for b in briefings}
    return f"{sum((b['session'], b['time'], b['retro']) in now for b in rejected)} of {len(rejected)}"


def rate(items: list[dict], limit: int, question: str, retros: Path) -> None:
    """Ask about a random sample; store "useful": True or False. Skipped items stay unrated.

    Random order, so the sample is fair even if you stop early. In time order, the first items
    all come from when the library held only a retro or two. The seed keeps the order the same
    on every run.
    """
    sample = random.Random(0).sample(items, min(len(items), limit))
    for number, item in enumerate(sample, 1):
        print(f"\n{number}/{len(sample)}  Prompt: {short(item['prompt'], LONG_PROMPT_CHARS)}")
        if item["matched"]:
            print(f"     It matched on this part: {short(item['matched'], 450)}")
        print(f"     Retro: {item['title']} (strength {item['strength']})")
        # For a briefing, show exactly what Claude would get, cut short or not.
        print("\n".join("     " + line for line in item["shown"].splitlines()) if "shown" in item else tips(retros, item["retro"]))
        answer = input(f"     {question} [y/n, Enter = skip, q = stop] ").strip().lower()
        if answer == "q":
            return
        if answer in ("y", "n"):
            item["useful"] = answer == "y"


def hook_ms(retros: Path) -> float:
    """Median time of the real hook command, as Claude Code would run it."""
    payload = json.dumps({"prompt": "why does the settings page test fail after the merge"})
    env = {"PATH": "/usr/bin:/bin", "RETROBRIEF_HOME": str(retros), "PYTHONPATH": str(ROOT)}
    times = []
    for _ in range(5):
        begun = time.perf_counter()
        subprocess.run([sys.executable, "-m", "retrobrief", "hook"], input=payload, text=True, capture_output=True, env=env)
        times.append((time.perf_counter() - begun) * 1000)
    return statistics.median(times)


def tally(items: list[dict]) -> str:
    rated = [i["useful"] for i in items if "useful" in i]
    return f"{sum(rated)} of {len(rated)} rated" if rated else "not rated"


def most_shown(briefings: list[dict]) -> int:
    """A high share means one broad retro matches too many prompts."""
    return max(Counter(b["retro"] for b in briefings).values(), default=0)


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure how well Retrobrief works on this repo.")
    parser.add_argument("--retros", type=int, default=10, help="how many sessions to write retros for (default 10)")
    parser.add_argument("--yes", action="store_true", help="don't ask before calling the model")
    args = parser.parse_args()

    folders = repo_folders()
    out = Path.home() / ".retrobrief" / "baseline" / folders[0].name
    commit = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%h", "--", "retrobrief"],
                            capture_output=True, text=True).stdout.strip()
    results_file, before_file = out / "results.json", out / "before.json"
    if results_file.exists() and not before_file.exists() and json.loads(results_file.read_text())["retrobrief"] != commit:
        shutil.copy(results_file, before_file)
    before = json.loads(before_file.read_text(encoding="utf-8")) if before_file.exists() else None
    if before and before["retrobrief"] == commit:
        before = None  # same version: nothing to compare
    retros = out / "retros"
    now = time.time()
    sessions = []
    for path in _session_files():  # newest first
        cwd = first_cwd(path)
        if cwd and any(Path(cwd).is_relative_to(f) for f in folders) and now - path.stat().st_mtime > IN_PROGRESS_SECONDS:
            sessions.append(path)
    print(f"Repo: {folders[0].name}. Found {len(sessions)} finished sessions on this computer.")
    long_enough = []
    for path in sessions:
        if len(long_enough) >= args.retros:
            break
        session = load_session(path)
        if len(session.events) >= DEFAULT_MIN_STEPS and any(e.kind == "prompt" for e in session.events):
            long_enough.append(path)
    if len(long_enough) < 2:
        sys.exit(f"Only {len(long_enough)} of them have {DEFAULT_MIN_STEPS}+ steps. That is too few to test with.")
    retros.mkdir(parents=True, exist_ok=True)
    write_retros(long_enough, retros, args.yes)

    print("\nStep 2. Replaying your prompts through the hook…")
    count, briefings, misses = replay(sessions, retros)
    if not count:
        sys.exit("No prompt came after a finished session, so there is nothing to replay. Try --retros 20.")
    print(f"{count} prompts replayed: {len(briefings)} briefings, {len(misses)} near misses.")

    if sys.stdin.isatty():
        if briefings:
            print("\nStep 3. Would these briefings have helped you or Claude?")
            rate(briefings, MAX_BRIEFINGS_TO_RATE, "Helpful?", retros)
        if misses:
            print("\nStep 4. The hook stayed quiet here. Should it have shown this retro?")
            rate(misses, MAX_MISSES_TO_RATE, "Should it have?", retros)

    sessions_briefed = len({b["session"] for b in briefings})
    summary = [
        f"Retros in the library: {len(list(retros.glob('*.md')))}",
        f"Prompts replayed: {count}",
        f"Briefings given: {len(briefings)}, in {sessions_briefed} sessions",
        f"Helpful briefings: {tally(briefings)}",
        f"Briefings that came from the most-shown retro: {most_shown(briefings)} of {len(briefings)}",
        f"Briefings cut short by the length limit: {sum(b['cut_short'] for b in briefings)} of {len(briefings)}",
        f"Briefings that show every tip of the retro: {sum(b['all_tips'] for b in briefings)} of {len(briefings)}",
        f"Near misses it should have shown: {tally(misses)} ({len(misses)} found)",
        f"Hook time per prompt: {hook_ms(retros):.0f} ms",
    ]
    if before:
        earlier = dict(line.split(": ", 1) for line in before["summary"])
        summary = [f"{line}   (before: {earlier[label]})" if (label := line.split(": ", 1)[0]) in earlier else line
                   for line in summary]
        summary.append(f"Briefings you rated not helpful before, still shown: {still_shown(before, briefings)}")
    results_file.write_text(json.dumps({"retrobrief": commit, "summary": summary, "briefings": briefings,
                                                  "near_misses": misses}, indent=1, ensure_ascii=False), encoding="utf-8")
    mark = {True: "helpful", False: "not helpful", None: "not rated"}
    lines = ["# Retrobrief baseline", "", *[f"- {s}" for s in summary], "", "## Briefings", ""]
    lines += [f"- **{b['title']}** ({b['strength']}, {mark[b.get('useful')]}): {short(b['prompt'])}" for b in briefings]
    lines += ["", "## Near misses", ""]
    lines += [f"- **{m['title']}** ({m['strength']}, {mark[m.get('useful')]}): {short(m['prompt'])}" for m in misses]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("\n===== RESULTS (numbers only, safe to paste) =====")
    print("\n".join(summary))
    print("=================================================")
    print(f"Full report, with your prompts: {out / 'report.md'}\nThe retros themselves: {retros}")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped.")
    except RuntimeError as error:  # for example, the claude command is missing
        sys.exit(f"retrobrief baseline: {error}")
