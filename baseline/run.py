"""Measure how well Retrobrief works on one repo, using your own past sessions.

Run it from inside the repo you want to test:

    python3 /path/to/retrobrief/baseline/run.py

1. Write retros of the newest finished sessions in that repo (asks first; one model call each).
2. Replay the prompts you really typed, in time order, through the real hook. Each prompt sees
   only retros of sessions that had already ended, so no retro can match its own session.
3. Ask Claude which of the offered notes it would read, for a random sample of those prompts
   (asks first; a few model calls). The answers are kept, so running this again is free. Asked
   about many prompts at once, Claude is choosier than in a real session, so expect a few more
   needless reads in real use.
4. Ask you whether those notes would have helped, then save a report. Your answers are kept too.

The first results are kept as before.json, and later versions of Retrobrief are compared with them.
It changes neither Retrobrief nor your repo. Everything is saved in
~/.retrobrief/baseline/<repo>/. The report quotes your prompts, so read it before sharing it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit("This needs Python 3.10 or newer. Yours is " + sys.version.split()[0] + ".")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from retrobrief.cli import DEFAULT_MIN_STEPS, IN_PROGRESS_SECONDS, _session_files  # noqa: E402
from retrobrief.hook import HEADER, MIN_PROMPT_WORDS, run_hook  # noqa: E402
from retrobrief.models import DEFAULT_MODELS, make_model  # noqa: E402
from retrobrief.redact import redact  # noqa: E402
from retrobrief.retro import make_retro, read_retro, write_retro  # noqa: E402
from retrobrief.search import SENTENCE_END, match_prompt  # noqa: E402
from retrobrief.transcript import _block_text, _content, _events_from_user, is_automatic, load_session, persons_text  # noqa: E402

MAX_READ_TO_RATE, MAX_SKIPPED_TO_RATE = 15, 8
PROMPTS_TO_ASK_ABOUT, PROMPTS_PER_CALL = 60, 20
PROMPT_START_CHARS, PROMPT_END_CHARS = 4000, 2000  # of a very long prompt, only these are sent
PARALLEL_CALLS = 4
TAIL_BYTES = 256 * 1024
LONG_PROMPT_CHARS, PASSAGE_CHARS = 220, 150
ASK = """Each numbered item below is a separate conversation with a coding agent: the message it \
received, then the notes it was offered. For each item, decide which notes you would read before \
you start, if you were that agent. The agent was told:

{rule}

Don't do any of the tasks. Reply with only a JSON object from item number to a list of note \
letters, leaving out items where you would read none, like {{"2": ["a"], "7": ["b", "c"]}}.
{items}"""
# Ratings that Claude made, kept apart from yours: they are carried over, but not counted in the summary.
CLAUDE_RATING_FIELDS = ("claude_useful", "claude_why")
# What the same line was called before the hook made offers.
FORMER_LABELS = {"Helpful notes, of those Claude would read": "Helpful briefings"}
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


def typed_prompts(path: Path) -> list[tuple[str, str, str]]:
    """(time, what the person typed, what the hook received) for each prompt the hook would have searched for.

    The hook receives the whole message, with any text Claude Code put in front of it.
    """
    prompts = []
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict) or record.get("type") != "user" or record.get("isSidechain"):
                continue
            if not any(event.kind == "prompt" for event in _events_from_user(record)):
                continue
            stamp, received = record.get("timestamp"), _block_text(_content(record))
            text = persons_text(received)
            if (isinstance(stamp, str) and not text.startswith(("<", "/", "[Request interrupted")) and not is_automatic(text)
                    and len(text.split()) >= MIN_PROMPT_WORDS):
                prompts.append((stamp, text, received))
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


def replay(sessions: list[Path], retros: Path) -> tuple[int, list[dict]]:
    """Run every prompt through the hook in time order. Returns the number of prompts, and those with an offer."""
    ready = sorted((ended(p), retros / f"{p.stem}.md") for p in sessions if (retros / f"{p.stem}.md").exists())
    prompts = sorted((stamp, p.stem, text, received) for p in sessions for stamp, text, received in typed_prompts(p))
    count, offered = 0, []
    with tempfile.TemporaryDirectory() as tmp:
        library, state = Path(tmp) / "retros", Path(tmp) / "briefed"
        library.mkdir()
        for stamp, session_id, text, received in prompts:
            while ready and ready[0][0] < stamp:
                shutil.copy(ready.pop(0)[1], library)
            # The hook sees every prompt, so it knows which one came first in a session,
            # but prompts from before the first retro are not counted.
            output = run_hook(json.dumps({"prompt": received, "session_id": session_id}), library, {}, state)
            if not any(library.iterdir()):
                continue
            count += 1
            if output:
                context = json.loads(output)["hookSpecificOutput"]["additionalContext"]
                notes = [{"retro": Path(line.rsplit(" File: ", 1)[1]).stem, "line": line.rsplit(" File: ", 1)[0]}
                         for line in context.splitlines() if line.startswith("- ")]
                offered.append({"session": session_id, "time": stamp, "prompt": text, "notes": notes, "chars": len(context)})
    return count, offered


def key(item: dict) -> tuple[str, str]:
    return item["session"], item["time"]


def ask_claude(items: list[dict], cache_file: Path, assume_yes: bool) -> None:
    """Mark each offered note with "read": would Claude read it? Answers are kept in cache_file."""
    cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}
    calls = []
    for start in range(0, len(items), PROMPTS_PER_CALL):
        batch = items[start:start + PROMPTS_PER_CALL]
        blocks = []
        for number, item in enumerate(batch, 1):
            prompt = item["prompt"]
            if len(prompt) > PROMPT_START_CHARS + PROMPT_END_CHARS:
                prompt = f"{prompt[:PROMPT_START_CHARS]}\n[…]\n{prompt[-PROMPT_END_CHARS:]}"
            notes = "\n".join(f"{chr(97 + i)}. {note['line'][2:]}" for i, note in enumerate(item["notes"]))
            blocks.append(f"\n### Item {number}\nMessage:\n{redact(prompt)}\n\nOffered notes:\n{notes}")
        text = ASK.format(rule=HEADER, items="\n".join(blocks))
        calls.append((batch, text, hashlib.sha256(text.encode()).hexdigest()))
    todo = {name: text for _, text, name in calls if name not in cache}
    if not todo:
        print("Reusing Claude's answers from last time.")
    else:
        size = sum(map(len, todo.values())) // 4000
        print(f"This asks Claude ({DEFAULT_MODELS['claude']}) about {len(items)} of those prompts, picked at random: "
              f"{len(todo)} model call{'s' if len(todo) != 1 else ''}, about {max(size, 1)},000 tokens of text.")
        print("It sends those prompts, redacted, through your Claude Code login.")
        if not assume_yes and input("Continue? [y/N] ").strip().lower() not in ("y", "yes"):
            sys.exit("Stopped. Nothing was sent.")
        model = make_model("claude", None)
        with ThreadPoolExecutor(PARALLEL_CALLS) as pool:
            for name, answer in zip(todo, pool.map(lambda text: answers(model, text), todo.values())):
                if answer is not None:
                    cache[name] = answer
        cache_file.write_text(json.dumps(cache), encoding="utf-8")
    for batch, _, name in calls:
        for number, item in enumerate(batch, 1):
            for index, note in enumerate(item["notes"]):
                if name in cache:
                    note["read"] = chr(97 + index) in cache[name].get(str(number), [])


def answers(model, text: str) -> dict | None:
    """Claude's choices, or None if the call failed or the reply isn't the JSON object asked for."""
    try:
        reply = model(text)
        found = json.loads(reply[reply.index("{"):reply.rindex("}") + 1])
        return {number: [str(letter).lower() for letter in letters] for number, letters in found.items()}
    except (RuntimeError, OSError, ValueError, AttributeError, TypeError) as error:
        print(f"  One call failed and is left out: {error}", file=sys.stderr)
        return None


def short(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def closest_part(prompt: str, retros: Path, retro_id: str) -> str:
    """For a long prompt, the passage of whole sentences that fits the retro best, so the note can be judged.

    Each passage is at least PASSAGE_CHARS long: a short heading would always win, and say little.
    """
    if len(prompt) <= LONG_PROMPT_CHARS:
        return ""
    sentences = [part for part in SENTENCE_END.split(prompt) if part.strip()][:200]
    passages = []
    for start in range(len(sentences)):
        end = start + 1
        while end < len(sentences) and len(" ".join(sentences[start:end])) < PASSAGE_CHARS:
            end += 1
        passages.append(" ".join(sentences[start:end]))
    # The last few start too late to be long enough, and only repeat the end of the ones before.
    passages = [passage for passage in passages if len(passage) >= PASSAGE_CHARS] or passages[:1]
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy(retros / f"{retro_id}.md", tmp)
        strengths = [sum(match.strength for match in match_prompt(passage, Path(tmp))) for passage in passages]
    return passages[strengths.index(max(strengths))] if any(strengths) else ""


def lessons(retros: Path, retro_id: str) -> str:
    """The tips and dead ends of a retro, one short line each."""
    lines, wanted = [], False
    for line in read_retro(retros / f"{retro_id}.md").body.splitlines():
        if line.startswith("## "):
            wanted = line[3:].strip() in ("Reusable tips", "Dead ends")
            lines += [f"     {line[3:].strip()}:"] if wanted else []
        elif wanted and line.lstrip().startswith("-"):
            lines.append("     " + short(line))
    return "\n".join(lines)


def rate(items: list[dict], limit: int, question: str, retros: Path) -> None:
    """Ask about a random sample; store "useful": True or False. Skipped items stay unrated, rated ones aren't asked again.

    Random order, so the sample is fair even if you stop early. In time order, the first items
    all come from when the library held only a retro or two. The seed keeps the order the same
    on every run.
    """
    sample = random.Random(0).sample(items, min(len(items), limit))
    sample = [item for item in sample if "useful" not in item]
    for number, item in enumerate(sample, 1):
        print(f"\n{number}/{len(sample)}  Prompt: {short(item['prompt'], LONG_PROMPT_CHARS)}")
        part = closest_part(item["prompt"], retros, item["retro"])
        if part:
            print(f"     Closest part: {short(part, 450)}")
        print(f"     Note: {item['title']}\n{lessons(retros, item['retro'])}")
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
    count, offered = replay(sessions, retros)
    if not count:
        sys.exit("No prompt came after a finished session, so there is nothing to replay. Try --retros 20.")
    print(f"{count} prompts replayed. {len(offered)} of them came with an offer of one to three notes.")
    if not offered:
        sys.exit("No prompt came with an offer, so there is nothing to ask about. Try --retros 20.")

    # The same seed picks the same prompts on every run, so Claude's answers can be reused.
    sample = random.Random(0).sample(offered, min(len(offered), PROMPTS_TO_ASK_ABOUT))
    rejected = {(b["session"], b["time"], b["retro"]) for b in (before or {}).get("briefings", []) if b.get("useful") is False}
    again = [i for i in offered if i not in sample and any((*key(i), n["retro"]) in rejected for n in i["notes"])]
    print("\nStep 3. Which of those notes would Claude read?")
    ask_claude(sample + again, out / "answers.json", args.yes)
    titles = {path.stem: read_retro(path).title for path in retros.glob("*.md")}
    asked = [{**{k: item[k] for k in ("session", "time", "prompt")}, **note, "title": titles[note["retro"]]}
             for item in sample for note in item["notes"] if "read" in note]
    if not asked:
        sys.exit("Claude gave no usable answers. Run this again to retry.")
    if results_file.exists():  # keep the ratings from an earlier run, yours and Claude's
        last = json.loads(results_file.read_text(encoding="utf-8")).get("notes", [])
        kept = ("useful", *CLAUDE_RATING_FIELDS)
        rated = {(*key(n), n["retro"]): {f: n[f] for f in kept if f in n} for n in last}
        for note in asked:
            note.update(rated.get((*key(note), note["retro"]), {}))
    read, skipped = [n for n in asked if n["read"]], [n for n in asked if not n["read"]]
    prompts_asked = len({key(n) for n in asked})
    print(f"Of {len(asked)} notes offered with {prompts_asked} prompts, Claude would read {len(read)}.")

    if sys.stdin.isatty():
        if read:
            print("\nStep 4. Claude would read these. Would they have helped with that prompt?")
            rate(read, MAX_READ_TO_RATE, "Helpful?", retros)
        if skipped:
            print("\nStep 5. Claude would skip these. Should it have read them?")
            rate(skipped, MAX_SKIPPED_TO_RATE, "Should it have?", retros)

    summary = [
        f"Retros in the library: {len(titles)}",
        f"Prompts replayed: {count}",
        f"Prompts with an offer: {len(offered)}, {statistics.mean(i['chars'] for i in offered):.0f} characters each on average",
        f"Notes Claude would read: {len(read)} of the {len(asked)} offered with {prompts_asked} prompts",
        f"Helpful notes, of those Claude would read: {tally(read)}",
        f"Skipped notes it should have read: {tally(skipped)}",
        f"Hook time per prompt: {hook_ms(retros):.0f} ms",
    ]
    if before:
        earlier = dict(line.split(": ", 1) for line in before["summary"])
        for index, line in enumerate(summary):
            label = line.split(": ", 1)[0]
            former = earlier.get(label) or earlier.get(FORMER_LABELS.get(label, ""))
            summary[index] += f"   (before: {former})" if former else ""
        now_read = {(*key(i), n["retro"]) for i in sample + again for n in i["notes"] if n.get("read")}
        summary.append(f"Notes you rated not helpful before, that Claude would read now: {len(rejected & now_read)} of {len(rejected)}")
    results_file.write_text(json.dumps({"retrobrief": commit, "summary": summary, "notes": asked}, indent=1, ensure_ascii=False),
                            encoding="utf-8")
    mark = {True: "helpful", False: "not helpful", None: "not rated"}
    lines = ["# Retrobrief baseline", "", *[f"- {s}" for s in summary]]
    for heading, notes in (("Notes Claude would read", read), ("Notes Claude would skip", skipped)):
        lines += ["", f"## {heading}", "", *[f"- **{n['title']}** ({mark[n.get('useful')]}): {short(n['prompt'])}" for n in notes]]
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
