import io
import os
import shutil
import tempfile
import time
import unittest
import unittest.mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from retrobrief.cli import main
from tests.test_retro import FAKE_REPLY

FIXTURE = Path(__file__).parent / "fixtures" / "abc123.jsonl"


class CliCase(unittest.TestCase):
    """Temporary sessions and retros folders, and a fake model that counts its calls."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.sessions = root / "projects"
        project = self.sessions / "-work-app"
        project.mkdir(parents=True)
        shutil.copy(FIXTURE, project / "abc123.jsonl")
        self.retros = root / "retros"
        self.env = {"RETROBRIEF_SESSIONS_DIR": str(self.sessions), "RETROBRIEF_HOME": str(self.retros),
                    "RETROBRIEF_STATE_DIR": str(root / "briefed")}
        self.old_env = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self.model_calls = 0

    def tearDown(self):
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def _fake_factory(self, provider: str, model: str):
        def complete(prompt: str) -> str:
            self.model_calls += 1
            return FAKE_REPLY

        return complete

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args), model_factory=self._fake_factory)
        return code, out.getvalue(), err.getvalue()


class CliTest(CliCase):
    def test_list_shows_sessions(self):
        code, out, _ = self.run_cli("list")
        self.assertEqual(code, 0)
        self.assertIn("abc123", out)
        self.assertIn("Fix login test", out)

    def test_retro_writes_a_retro_and_search_finds_it(self):
        code, out, _ = self.run_cli("retro", "abc")
        self.assertEqual(code, 0)
        self.assertTrue((self.retros / "abc123.md").exists())
        code, out, _ = self.run_cli("search", "merge headers")
        self.assertEqual(code, 0)
        self.assertIn("Fix a login test broken by a merge", out)
        self.assertIn("Fix the failing login test.", out)
        self.assertNotIn("##", out)

    def test_retro_skips_existing_retros_unless_forced(self):
        self.run_cli("retro", "abc")
        self.run_cli("retro", "abc")
        self.assertEqual(self.model_calls, 1)
        self.run_cli("retro", "abc", "--force")
        self.assertEqual(self.model_calls, 2)

    def test_retro_reports_an_unknown_session(self):
        code, _, err = self.run_cli("retro", "zzz")
        self.assertEqual(code, 1)
        self.assertIn("No session matches", err)

    def test_show_prints_the_retro(self):
        self.run_cli("retro", "abc")
        code, out, _ = self.run_cli("show", "abc")
        self.assertEqual(code, 0)
        self.assertIn("## Reusable tips", out)

    def test_search_with_no_retros_says_so(self):
        code, out, _ = self.run_cli("search", "anything")
        self.assertEqual(code, 0)
        self.assertIn("No retros match", out)


    def test_show_ignores_path_tricks_in_the_id(self):
        self.run_cli("retro", "abc")
        (self.retros.parent / "outside.md").write_text("---\ntitle: outside\n---\nsecret")
        code, out, err = self.run_cli("show", "../outside")
        self.assertEqual(code, 1)
        self.assertNotIn("secret", out)

    def test_brief_prints_the_briefing_for_a_matching_task(self):
        from tests.test_hook import write_unrelated_retros
        self.run_cli("retro", "abc")
        write_unrelated_retros(self.retros)
        code, out, _ = self.run_cli("brief", "the", "login", "test", "fails", "again", "after", "a", "merge")
        self.assertEqual(code, 0)
        self.assertIn("Fix a login test broken by a merge", out)
        self.assertIn("Reusable tips", out)
        self.assertNotIn("additionalContext", out)  # plain text for people, not hook JSON

    def test_brief_says_so_when_nothing_matches(self):
        from tests.test_hook import write_unrelated_retros
        self.run_cli("retro", "abc")
        write_unrelated_retros(self.retros)
        code, out, _ = self.run_cli("brief", "write a haiku about autumn leaves")
        self.assertEqual(code, 0)
        self.assertIn("No retro matches this task well enough", out)

    def test_hook_command_prints_context_for_a_matching_prompt(self):
        import json
        from tests.test_hook import write_unrelated_retros
        self.run_cli("retro", "abc")
        write_unrelated_retros(self.retros)
        payload = json.dumps({"prompt": "the login test fails again after a merge"})
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), unittest.mock.patch("sys.stdin", io.StringIO(payload)):
            code = main(["hook"], model_factory=self._fake_factory)
        self.assertEqual(code, 0)
        self.assertIn("additionalContext", out.getvalue())

    def test_hook_command_briefs_each_retro_once_per_session(self):
        import json
        from tests.test_hook import write_unrelated_retros
        self.run_cli("retro", "abc")
        write_unrelated_retros(self.retros)
        payload = json.dumps({"session_id": "sess-1", "prompt": "the login test fails again after a merge"})
        outputs = []
        for _ in range(2):
            out = io.StringIO()
            with redirect_stdout(out), unittest.mock.patch("sys.stdin", io.StringIO(payload)):
                main(["hook"], model_factory=self._fake_factory)
            outputs.append(out.getvalue())
        self.assertIn("additionalContext", outputs[0])
        self.assertEqual(outputs[1], "")

    def test_hook_command_never_fails_the_prompt(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), unittest.mock.patch("sys.stdin", io.StringIO("{bad")):
            code = main(["hook"], model_factory=self._fake_factory)
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue(), "")


HOUR_AGO = time.time() - 3600
ONE_PROMPT = '{"type":"user","message":{"role":"user","content":"Quick question."},"sessionId":"x","timestamp":"2026-12-01T10:00:00.000Z"}\n'
NO_PROMPT = ('{"type":"assistant","message":{"role":"assistant","content":[{"type":"text","text":"Hi."}]},'
             '"sessionId":"x","timestamp":"2026-12-01T10:00:00.000Z"}\n') * 3


class RetroNewTest(CliCase):
    """retrobrief retro --new: retros for recent finished sessions that don't have one yet."""

    def setUp(self):
        super().setUp()
        self.project = self.sessions / "-work-app"
        os.utime(self.project / "abc123.jsonl", (HOUR_AGO, HOUR_AGO))

    def add_session(self, session_id: str, text: str | None = None, mtime: float = HOUR_AGO) -> None:
        path = self.project / f"{session_id}.jsonl"
        if text is None:
            shutil.copy(FIXTURE, path)
        else:
            path.write_text(text)
        os.utime(path, (mtime, mtime))

    def run_new(self, *args: str, answer: str = "") -> tuple[int, str, str]:
        with unittest.mock.patch("sys.stdin", io.StringIO(answer)):
            return self.run_cli("retro", "--new", "--min-steps", "3", *args)

    def test_writes_retros_for_sessions_without_one(self):
        self.add_session("def456", mtime=HOUR_AGO - 60)
        self.run_cli("retro", "def456")
        code, out, _ = self.run_new("--yes")
        self.assertEqual(code, 0)
        self.assertEqual(self.model_calls, 2)  # def456 once by hand, abc123 once by --new
        self.assertTrue((self.retros / "abc123.md").exists())
        self.assertIn("Wrote 1 retro", out)

    def test_skips_short_and_still_running_sessions(self):
        self.add_session("tiny01", ONE_PROMPT)
        self.add_session("live01", mtime=time.time())
        code, out, _ = self.run_new("--yes")
        self.assertEqual(code, 0)
        self.assertEqual(self.model_calls, 1)
        self.assertFalse((self.retros / "tiny01.md").exists())
        self.assertFalse((self.retros / "live01.md").exists())
        self.assertIn("1 under 3 steps", out)
        self.assertIn("1 changed in the last 10 minutes", out)

    def test_takes_the_newest_sessions_up_to_the_limit(self):
        self.add_session("new001", mtime=HOUR_AGO + 60)
        self.add_session("old001", mtime=HOUR_AGO - 60)
        self.run_new("--yes", "--limit", "2")
        self.assertEqual(sorted(p.stem for p in self.retros.glob("*.md")), ["abc123", "new001"])

    def test_asks_before_calling_the_model(self):
        code, out, _ = self.run_new(answer="n\n")
        self.assertEqual(self.model_calls, 0)
        self.assertIn("1 model call", out)
        self.assertIn("Cancelled", out)
        self.run_new(answer="y\n")
        self.assertEqual(self.model_calls, 1)

    def test_cancels_when_it_cannot_ask(self):
        code, out, _ = self.run_new(answer="")
        self.assertEqual(self.model_calls, 0)
        self.assertIn("--yes", out)

    def test_says_so_when_nothing_needs_a_retro(self):
        self.run_cli("retro", "abc")
        code, out, _ = self.run_new("--yes")
        self.assertEqual(code, 0)
        self.assertIn("No sessions need a retro", out)

    def test_keeps_going_when_one_session_fails(self):
        self.add_session("noprompt", NO_PROMPT, mtime=HOUR_AGO + 60)
        code, out, err = self.run_new("--yes")
        self.assertEqual(code, 1)
        self.assertTrue((self.retros / "abc123.md").exists())
        self.assertIn("noprompt", err)
        self.assertIn("Wrote 1 retro", out)

    def test_needs_either_a_session_or_new(self):
        code, _, err = self.run_cli("retro")
        self.assertEqual(code, 1)
        self.assertIn("session id or --new", err)
        code, _, err = self.run_cli("retro", "abc", "--new")
        self.assertEqual(code, 1)
        code, _, err = self.run_cli("retro", "--new", "--limit", "0")
        self.assertEqual(code, 1)
        self.assertIn("--limit must be 1 or more", err)


if __name__ == "__main__":
    unittest.main()
