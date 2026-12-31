"""`retrobrief report` counts which notes were offered and opened, from the session files alone."""

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

from retrobrief.hook import _briefing
from retrobrief.report import _offers
from retrobrief.retro import Retro, write_retro
from retrobrief.search import Match, load_retros
from tests.test_cli import CliCase


def ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class ReportTest(CliCase):
    def setUp(self):
        super().setUp()
        for note, title in (("note1", "Rework the price list import"), ("note2", "Price list fails on empty rows"), ("note3", "Move the cart button")):
            write_retro(Retro(note, title, "~/shop", "2026-12-01", ("prices",), "## Goal\nDo it."), self.retros)
        for old in self.sessions.glob("*/*.jsonl"):
            os.utime(old, (0, 0))

    def add(self, name: str, *steps: tuple, days: float = 1, project: str = "-work-shop", entrypoint: str = "cli") -> None:
        """A session file. Steps: ("ask", text), ("offer", ids), ("open", id), ("cat", id), ("denied", id), ("write", id)."""
        records, stamp = [], {"timestamp": ago(days), "entrypoint": entrypoint, "cwd": "/work/shop"}
        for number, (kind, value) in enumerate(steps):
            if kind == "ask":
                records.append({"type": "user", "message": {"role": "user", "content": value}, **stamp})
            elif kind == "offer":
                offers = _briefing([Match(note, 1.0) for note in load_retros(self.retros) if note.session_id in value], self.retros)  # what the hook says
                context = {"type": "hook_additional_context", "hookEvent": "UserPromptSubmit", "content": [offers]}
                records.append({"type": "attachment", "attachment": context, **stamp})
            else:
                path = f"{self.retros}/{value}.md"
                tool, given = {"cat": ("Bash", {"command": f"cat {path}"}), "write": ("Write", {"file_path": path})}.get(kind, ("Read", {"file_path": path}))
                call = {"type": "tool_use", "id": f"t{number}", "name": tool, "input": given}
                result = {"type": "tool_result", "tool_use_id": f"t{number}", "content": "text", "is_error": kind == "denied"}
                records += [{"type": "assistant", "message": {"content": [call]}, **stamp}, {"type": "user", "message": {"content": [result]}, **stamp}]
        path = self.sessions / project / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(map(json.dumps, records)))
        os.utime(path, (time.time() - days * 86400,) * 2)

    def report(self, *args: str) -> str:
        code, out, err = self.run_cli("report", *args)
        self.assertEqual((code, err, self.model_calls), (0, "", 0))
        return out

    def test_counts_offers_and_opened_notes(self):
        self.add("one", ("ask", "Fix the import."), ("offer", ["note1", "note2"]), ("open", "note1"))
        self.add("two", ("ask", "Import again."), ("offer", ["note1"]), ("cat", "note1"), ("open", "note1"))
        self.add("three", ("ask", "Change the colour."), ("offer", ["note2"]))
        self.add("four", ("ask", "Something else."))
        out = self.report()
        self.assertRegex(out, r"(?m)^ +4 sessions you worked in$")
        self.assertRegex(out, r"(?m)^ +3 with offers: 4 offers of 2 different notes$")
        self.assertRegex(out, r"(?m)^ +2 where Claude opened a note$")
        self.assertRegex(out, r"(?m)^ +2 of 2  note1 +Rework the price list import$")
        self.assertRegex(out, r"(?m)^ +0 of 2  note2 +Price list fails on empty rows$")
        self.assertIn("1 of your 3 notes was not offered:\n  note3     Move the cart button", out)
        self.assertRegex(out, r"(?m)^ +one .*Fix the import\.  →  note1$")

    def test_says_in_how_many_sessions_the_hook_searched(self):
        # Sessions from before the hook was turned on say nothing about the notes.
        self.add("before", ("ask", "Go."))
        self.add("nothing-fitted", ("ask", "Go."))
        self.assertIn("The hook didn't search in any of them.", self.report())
        briefed = self.retros.parent / "briefed"
        briefed.mkdir()
        (briefed / "nothing-fitted").touch()
        out = self.report()
        self.assertRegex(out, r"(?m)^ +2 sessions you worked in\n +1 where the hook searched your notes$")
        self.assertIn("No note fitted what you asked.", out)
        self.add("offered", ("ask", "Go."), ("offer", ["note1"]))  # its record in briefed can be gone: it is kept for 30 days
        self.assertRegex(self.report(), r"(?m)^ +3 sessions you worked in\n +2 where the hook searched your notes\n +1 with offers: ")

    def test_only_an_offered_note_counts_and_only_reading_it(self):
        self.add("one", ("open", "note1"), ("ask", "Go."), ("offer", ["note1", "note2"]), ("write", "note2"), ("open", "note3"))
        self.assertIn("0 where Claude opened a note", self.report())

    def test_a_note_that_could_not_be_opened(self):
        self.add("one", ("ask", "Go."), ("offer", ["note1"]), ("denied", "note1"))
        out = self.report()
        self.assertIn("0 where Claude opened a note", out)
        self.assertIn("1 time Claude tried to open a note and couldn't. Check with: retrobrief doctor", out)
        self.add("one", ("ask", "Go."), ("offer", ["note1"]), ("denied", "note1"), ("open", "note1"))  # you said yes the second time
        self.assertNotIn("couldn't", self.report())

    def test_a_helper_agent_that_opens_a_note(self):
        self.add("one", ("ask", "Go."), ("offer", ["note1", "note2"]))
        self.add("agent-1", ("open", "note2"), project="-work-shop/one/subagents")
        out = self.report()
        self.assertIn("1 session you worked in", out)
        self.assertRegex(out, r"(?m)^ +1 of 1  note2 ")

    def test_only_the_chosen_days_and_project(self):
        self.add("new", ("ask", "Go."), ("offer", ["note1"]), days=1)
        self.add("old", ("ask", "Go."), ("offer", ["note2"]), days=10)
        self.add("other", ("ask", "Go."), ("offer", ["note3"]), days=1, project="-work-blog")
        self.assertIn("2 sessions you worked in", self.report())
        self.assertIn("3 sessions you worked in", self.report("--days", "14"))
        out = self.report("--project", "shop")
        self.assertIn("1 session you worked in", out)
        self.assertIn('"shop"', out)
        self.assertRegex(out, r"(?m)^ +0 of 1  note1 ")
        self.assertIn("2 of your 3 notes were not offered:\n  note3 ", out)

    def test_an_old_session_that_went_on_counts_only_its_new_part(self):
        self.add("one", ("ask", "Go."), ("offer", ["note1"]), days=10)
        path = self.sessions / "-work-shop" / "one.jsonl"
        old = path.read_text()
        self.add("one", ("ask", "Go on."), ("offer", ["note2"]), days=1)
        path.write_text(old + "\n" + path.read_text())
        self.assertIn("1 offer of 1 note", self.report())

    def test_leaves_out_sessions_of_programs(self):
        self.add("robot", ("ask", "Review area 1."), ("offer", ["note1"]), ("open", "note1"), entrypoint="sdk-ts")
        self.assertIn("No sessions", self.report())

    def test_reads_the_title_from_any_offer(self):
        titles = {"plain": "Fix it", "quoted": 'Say "hello": the greeting', "dated": "Plan (2026-12-01): part 2"}
        for number, (note, title) in enumerate(titles.items()):
            tags, goal = (("a", "b"), "## Goal\nSee File: x.md and \"y\".") if number else ((), "No goal")
            write_retro(Retro(note, title, "~/shop", "2026-12-01" if number else "", tags, goal), self.retros)
        self.add("one", ("ask", "Go."), ("offer", list(titles)))
        out = self.report()
        for note, title in titles.items():
            with self.subTest(note=note):
                self.assertRegex(out, rf"(?m)^ +0 of 1  {note} +{re.escape(title)}$")

    def test_a_quoted_line_is_not_part_of_the_title(self):
        note = Retro("plain", "Fix it", "~/shop", "", (), 'The "decimal" comma broke the parser.')
        write_retro(note, self.retros)
        offer = _briefing([Match(note, 1.0, {"decimal": 1.0, "comma": 1.0})], self.retros)
        self.assertIn('From the note: "The "decimal" comma', offer)
        self.assertEqual(_offers({"attachment": {"type": "hook_additional_context", "content": [offer]}}), {"plain": "Fix it"})

    def test_a_note_that_was_deleted_keeps_its_title(self):
        self.add("one", ("ask", "Go."), ("offer", ["note1"]))
        (self.retros / "note1.md").unlink()
        self.assertIn("Rework the price list import", self.report())

    def test_text_that_only_looks_like_an_offer(self):
        fake = {"type": "hook_additional_context", "content": [f"Other tool\n- \"x\" File: {self.retros}/note1.md"]}
        self.add("one", ("ask", "Go."))
        with open(self.sessions / "-work-shop" / "one.jsonl", "a") as file:
            for attachment in (fake, {"type": "hook_additional_context", "content": None}, {"type": "hook_additional_context", "content": [3]}, None):
                file.write("\n" + json.dumps({"type": "attachment", "attachment": attachment, "timestamp": ago(1)}))
        self.assertIn("The hook didn't search", self.report())

    def test_days_must_be_at_least_one(self):
        code, _, err = self.run_cli("report", "--days", "0")
        self.assertEqual(code, 1)
        self.assertIn("--days", err)
