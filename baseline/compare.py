"""Replay the messages of your past sessions through an older version of the hook and this one, side by side.

    python3 baseline/compare.py --against <commit> --project my-app --days 8

It shows which offers are gone, which are new, and what Claude would now see. It calls no model, changes no note
and records nothing. Both versions search all notes there are now, so compare only days after your last note was
written. The output quotes your messages, so read it before sharing it.
"""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def worker(root: str, library: str, state: str) -> None:
    """Run each payload on stdin through the hook of the version in root. Prints the hook's text as one JSON string."""
    sys.path.insert(0, root)
    from retrobrief.hook import run_hook
    for line in sys.stdin:
        output = run_hook(line, Path(library), {}, Path(state))
        print(json.dumps(json.loads(output)["hookSpecificOutput"]["additionalContext"] if output else ""))


def messages(files: list[Path]) -> list[dict]:
    """Everything the hook may have received in a session: what the person typed, and what Claude Code sent itself."""
    from retrobrief.transcript import _block_text, read_records
    found = []
    for record in read_records(files):
        if record is None or record.get("isSidechain"):
            continue
        source, content = record, (record.get("message") or {}).get("content")
        if record.get("type") == "attachment" and (record.get("attachment") or {}).get("type") == "queued_command":
            source = record["attachment"]
            content = source.get("prompt")
        elif record.get("type") != "user":
            continue
        kind = (source.get("origin") or {}).get("kind")
        if record.get("isMeta") and kind in (None, "human"):  # Claude Code's own notes to the model
            continue
        text = content if isinstance(content, str) else _block_text(content)
        if text.strip() and record.get("timestamp"):
            typed = kind in (None, "human") and not record.get("isCompactSummary") and source.get("commandMode", "prompt") == "prompt"
            found.append({"session": files[0].stem, "time": record["timestamp"], "text": text, "typed": typed})
    return found


def replay(root: Path, library: Path, items: list[dict]) -> list[dict[str, str]]:
    """For each message, the offers this version makes: note id -> its line."""
    with tempfile.TemporaryDirectory() as state:
        payloads = "".join(json.dumps({"prompt": item["text"], "session_id": item["session"]}) + "\n" for item in items)
        run = subprocess.run([sys.executable, __file__, "--worker", str(root), str(library), state],
                             input=payloads, text=True, capture_output=True, encoding="utf-8")
    if run.returncode:
        sys.exit(run.stderr)
    lines = [[line for line in json.loads(output).splitlines() if line.startswith("- ")] for output in run.stdout.splitlines()]
    return [{Path(line.rsplit(" File: ", 1)[1]).stem: line.rsplit(" File: ", 1)[0] for line in offers} for offers in lines]


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare the offers of two versions of the hook. Calls no model.")
    parser.add_argument("--against", required=True, help="the older version: a commit")
    parser.add_argument("--days", type=int, default=8)
    parser.add_argument("--project", default="", help="only folders with this text in their name")
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    from retrobrief.cli import _files_of, _load, _session_files, _stamp, retros_dir
    from retrobrief.transcript import is_automatic, persons_text

    since = _stamp(time.time() - args.days * 24 * 60 * 60)
    items = [item for path in _session_files(args.project) if not _load(path).by_program
             for item in messages(_files_of(path)) if item["time"] >= since]
    items.sort(key=lambda item: item["time"])
    with tempfile.TemporaryDirectory() as tmp:
        packed = subprocess.run(["git", "-C", str(ROOT), "archive", args.against, "retrobrief"], capture_output=True)
        if packed.returncode:
            sys.exit(packed.stderr.decode())
        safe = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}  # without it, Python 3.12 and 3.13 warn
        tarfile.open(fileobj=io.BytesIO(packed.stdout)).extractall(tmp, **safe)
        before = replay(Path(tmp), retros_dir(), items)
    after = replay(ROOT, retros_dir(), items)

    count = Counter()
    gone, new = [], []
    for item, old_offers, new_offers in zip(items, before, after):
        who = "typed by you" if item["typed"] else "automatic"
        count[who, "messages"] += 1
        count[who, "before"] += len(old_offers)
        count[who, "after"] += len(new_offers)
        about = f"{item['time'][:16]}  {item['session'][:8]}  {who}: {' '.join(persons_text(item['text']).split())[:300]}"
        gone += [f"{about}\n    {line[:260]}" for note, line in old_offers.items() if note not in new_offers]
        new += [f"{about}\n    {line}" for note, line in new_offers.items() if note not in old_offers]
    for who in ("typed by you", "automatic"):
        print(f"{who}: {count[who, 'messages']} messages, {count[who, 'before']} offers before, {count[who, 'after']} now")
    for title, lines in ((f"NEW OFFERS ({len(new)})", new), (f"OFFERS THAT ARE GONE ({len(gone)})", gone)):
        print(f"\n{title}\n" + "\n".join(lines))
    left = [persons_text(i["text"]) for i in items if not i["typed"]]
    starts = Counter(" ".join(text.split())[:90] for text in left if text and not is_automatic(text))
    print(f"\nAUTOMATIC MESSAGES THE HOOK STILL TAKES FOR YOURS ({sum(starts.values())})")
    print("\n".join(f"{number:>4}  {start}" for start, number in starts.most_common(20)))
    wrong = [" ".join(i["text"].split())[:90] for i in items if i["typed"] and is_automatic(persons_text(i["text"]))]
    print(f"\nTAKEN FOR AUTOMATIC, BUT THE SESSION FILE DOESN'T SAY SO ({len(wrong)})\n" + "\n".join(f"      {text}" for text in wrong))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        worker(*sys.argv[2:5])
    else:
        main()
