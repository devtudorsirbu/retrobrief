import tempfile
import unittest
from pathlib import Path

from retrobrief.digest import build_digest
from retrobrief.retro import Retro, make_retro, read_retro, write_retro
from retrobrief.transcript import Event, Session, load_session

FIXTURE = Path(__file__).parent / "fixtures" / "abc123.jsonl"

FAKE_REPLY = """## Goal
Fix the failing login test.

## Outcome
Worked.

## Steps that worked
1. Ran the login test to see the failure.

## Dead ends
- None.

## Reusable tips
- Check renamed headers after a merge.

Title: Fix a login test broken by a merge
Tags: testing, auth, merge
"""


class DigestTest(unittest.TestCase):
    def test_lists_events_with_labels_and_redacts(self):
        digest = build_digest(load_session(FIXTURE))
        self.assertIn("USER: The login test fails", digest)
        self.assertIn("TOOL: Bash: npm test -- login", digest)
        self.assertIn("RESULT (error):", digest)
        self.assertNotIn("abcdefghijklmnop", digest)

    def test_labels_a_compaction_summary_apart_from_the_person(self):
        session = Session("s", "t", "", "", (Event("summary", "Earlier: fixed the API."), Event("prompt", "Add docs")))
        self.assertEqual(build_digest(session), "SUMMARY: Earlier: fixed the API.\nUSER: Add docs")

    def test_shortens_long_results(self):
        session = Session("s", "t", "", "", (Event("result", "x" * 5000),))
        self.assertLess(len(build_digest(session)), 1000)

    def test_keeps_start_and_end_when_over_budget(self):
        events = tuple(Event("say", f"step {i} " + "y" * 100) for i in range(200))
        digest = build_digest(Session("s", "t", "", "", events), max_chars=3000)
        self.assertLessEqual(len(digest), 3000)
        self.assertIn("step 0 ", digest)
        self.assertIn("step 199 ", digest)
        self.assertIn("steps omitted", digest)


class RetroTest(unittest.TestCase):
    def setUp(self):
        self.session = load_session(FIXTURE)
        self.prompts = []

        def fake_model(prompt: str) -> str:
            self.prompts.append(prompt)
            return FAKE_REPLY

        self.retro = make_retro(self.session, fake_model)

    def test_sends_the_digest_to_the_model(self):
        self.assertIn("TOOL: Bash: npm test -- login", self.prompts[0])

    def test_keeps_session_details_and_tags(self):
        self.assertEqual(self.retro.session_id, "abc123")
        self.assertEqual(self.retro.title, "Fix a login test broken by a merge")
        self.assertEqual(self.retro.project, "/work/app")
        self.assertEqual(self.retro.tags, ("testing", "auth", "merge"))
        self.assertNotIn("Title:", self.retro.body)
        self.assertNotIn("Tags:", self.retro.body)

    def test_keeps_the_session_title_when_the_model_gives_none(self):
        reply = FAKE_REPLY.replace("Title: Fix a login test broken by a merge\n", "")
        self.assertEqual(make_retro(self.session, lambda prompt: reply).title, "Fix login test")

    def test_round_trips_through_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write_retro(self.retro, Path(folder))
            self.assertEqual(path.name, "abc123.md")
            self.assertEqual(read_retro(path), self.retro)

    def test_rejects_an_empty_model_reply(self):
        with self.assertRaises(ValueError):
            make_retro(self.session, lambda prompt: "   ")

    def test_rejects_a_session_with_no_prompts(self):
        empty = Session("s", "t", "", "", ())
        with self.assertRaises(ValueError):
            make_retro(empty, lambda prompt: FAKE_REPLY)


class RetroSafetyTest(unittest.TestCase):
    def test_redacts_the_title_and_home_folder_sent_to_the_model_and_saved(self):
        home = str(Path.home())
        session = Session("s1", "deploy with key sk-ant-api03-abcdefghijklmnopqrstuvwxyz", home + "/work/app", "",
                          (Event("prompt", "deploy it"),))
        prompts = []
        reply = FAKE_REPLY.replace("Title: Fix a login test broken by a merge\n", "")
        book = make_retro(session, lambda prompt: prompts.append(prompt) or reply)
        self.assertNotIn("abcdefghijklmnop", prompts[0])
        self.assertNotIn(home, prompts[0])
        self.assertNotIn("abcdefghijklmnop", book.title)
        self.assertEqual(book.project, "~/work/app")

    def test_reads_markdown_styled_title_and_tags(self):
        reply = FAKE_REPLY.replace("Title: Fix a login test broken by a merge", "**Title:** Fix a login test")
        reply = reply.replace("Tags: testing, auth, merge", "**Tags:** testing, auth")
        book = make_retro(load_session(FIXTURE), lambda prompt: reply)
        self.assertEqual(book.title, "Fix a login test")
        self.assertEqual(book.tags, ("testing", "auth"))
        self.assertNotIn("Tags", book.body)

    def test_refuses_to_write_a_retro_with_an_unsafe_id(self):
        book = make_retro(load_session(FIXTURE), lambda prompt: FAKE_REPLY)
        unsafe = Retro("../../etc/x", book.title, book.project, book.started, book.tags, book.body)
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(ValueError):
            write_retro(unsafe, Path(folder))


class ClaudeModelTest(unittest.TestCase):
    def test_marks_its_own_claude_calls_so_the_hook_skips_them(self):
        import subprocess
        from unittest import mock
        from retrobrief import models
        from retrobrief.hook import CHILD_ENV
        done = subprocess.CompletedProcess([], 0, stdout="ok", stderr="")
        with mock.patch.object(models.shutil, "which", return_value="/bin/claude"), \
             mock.patch.object(models.subprocess, "run", return_value=done) as run:
            models.claude_model("sonnet")("prompt")
        self.assertEqual(run.call_args.kwargs["env"][CHILD_ENV], "1")


if __name__ == "__main__":
    unittest.main()
