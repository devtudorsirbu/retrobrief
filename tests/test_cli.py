import io
import json
import os
import shutil
import tempfile
import time
import unittest
import unittest.mock
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

from retrobrief.cli import main
from retrobrief.transcript import load_session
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
        self.prompts: list[str] = []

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
            self.prompts.append(prompt)
            return FAKE_REPLY

        return complete

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args), model_factory=self._fake_factory)
        return code, out.getvalue(), err.getvalue()

    def go_on(self, session_id: str = "abc123", steps: int = 4, when: float | None = None) -> None:
        """Continue a session: add steps to its file, the way Claude Code does when you resume it."""
        when = when or time.time() - 60 * 60
        stamp = datetime.fromtimestamp(when, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        path = self.sessions / "-work-app" / f"{session_id}.jsonl"
        with path.open("a") as handle:
            for n in range(steps):
                message = {"role": "user", "content": f"Also change the logout page, part {n}."}
                handle.write("\n" + json.dumps({"type": "user", "timestamp": stamp, "message": message}))
        os.utime(path, (when, when))

    def old_versions(self) -> list[Path]:
        return sorted((self.retros / "old").glob("*.md"))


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

    def test_retro_updates_a_session_that_went_on_and_keeps_corrections(self):
        self.run_cli("retro", "abc")
        file = self.retros / "abc123.md"
        file.write_text(file.read_text().replace("Ran the login test", "Ran the SIGN-IN test"))  # corrected by hand
        corrected = file.read_text()
        self.go_on(steps=1)
        code, out, _ = self.run_cli("retro", "abc")
        self.assertEqual((code, self.model_calls), (0, 2))
        self.assertIn("Ran the SIGN-IN test", self.prompts[1])  # the model sees the corrected retro
        self.assertIn("Also change the logout page", self.prompts[1])
        self.assertEqual([old.read_text() for old in self.old_versions()], [corrected])
        code, out, _ = self.run_cli("retro", "abc")
        self.assertIn("already exists", out)
        self.assertEqual(self.model_calls, 2)

    def test_force_starts_over_but_keeps_the_old_version(self):
        self.run_cli("retro", "abc")
        file = self.retros / "abc123.md"
        file.write_text(file.read_text().replace("Ran the login test", "Ran the SIGN-IN test"))
        self.run_cli("retro", "abc", "--force")
        self.assertEqual(self.prompts[0], self.prompts[1])
        self.assertIn("Ran the SIGN-IN test", self.old_versions()[0].read_text())

    def test_old_versions_are_never_offered_or_found(self):
        self.run_cli("retro", "abc")
        self.run_cli("retro", "abc", "--force")
        self.assertEqual(len(self.old_versions()), 1)
        _, out, _ = self.run_cli("search", "login", "test")
        self.assertEqual(out.count("Fix a login test"), 1)
        _, out, _ = self.run_cli("brief", "the login test fails after a merge")
        self.assertEqual(out.count("Fix a login test"), 1)

    def test_list_marks_a_session_that_went_on(self):
        self.assertTrue(self.run_cli("list")[1].startswith("  abc123"))
        self.run_cli("retro", "abc")
        self.go_on(steps=19)
        self.assertTrue(self.run_cli("list")[1].startswith("✓ abc123"))
        self.go_on(steps=1)
        self.assertTrue(self.run_cli("list")[1].startswith("↻ abc123"))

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
        self.assertIn("File: ", out)
        self.assertNotIn("additionalContext", out)  # plain text for people, not hook JSON

    def test_brief_says_so_when_nothing_matches(self):
        from tests.test_hook import write_unrelated_retros
        self.run_cli("retro", "abc")
        write_unrelated_retros(self.retros)
        code, out, _ = self.run_cli("brief", "write a haiku about autumn leaves")
        self.assertEqual(code, 0)
        self.assertIn("No retro matches this task.", out)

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

    def test_hook_command_offers_each_retro_once_per_session(self):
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

    def add_session_from(self, session_id: str, *entrypoints: str) -> None:
        """A session where each step says how Claude Code was started, taking turns over the given ways."""
        records = [json.loads(line) for line in FIXTURE.read_text().splitlines() if line.startswith("{") and line.endswith("}")]
        text = "\n".join(json.dumps({**r, "entrypoint": entrypoints[n % len(entrypoints)]}) for n, r in enumerate(records))
        self.add_session(session_id, text)

    def test_skips_sessions_that_a_program_started(self):
        self.add_session_from("helper1", "sdk-cli")
        self.add_session_from("helper2", "sdk-py")
        for number, entrypoint in enumerate(("cli", "claude-desktop", "claude-vscode", "")):
            self.add_session_from(f"person{number}", entrypoint)
        self.add_session_from("resumed", "sdk-cli", "cli")  # the person went on with it
        code, out, _ = self.run_new("--yes", "--limit", "20")
        self.assertEqual(code, 0)
        self.assertIn("2 started by a program, not by you", out)
        made = {path.stem for path in self.retros.glob("*.md")}
        self.assertEqual(made, {"abc123", "person0", "person1", "person2", "person3", "resumed"})

    def test_writes_a_retro_of_a_program_session_when_asked_for_it(self):
        self.add_session_from("helper1", "sdk-cli")
        self.assertEqual(self.run_cli("retro", "helper1")[0], 0)
        self.assertTrue((self.retros / "helper1.md").exists())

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

    def test_updates_a_retro_when_the_session_went_on(self):
        self.run_new("--yes")
        self.go_on(steps=4)
        code, out, _ = self.run_new("--yes")
        self.assertEqual((code, self.model_calls), (0, 2))
        self.assertIn("Will update 1 retro with claude", out)
        self.assertIn("4 new steps since its retro", out)
        self.assertIn("Updated 1 retro.", out)
        self.run_new("--yes")
        self.assertEqual(self.model_calls, 2)  # up to date again

    def test_the_plan_marks_long_sessions_because_they_cost_more(self):
        mark, steps = "(long session: about twice the price)", len(load_session(FIXTURE).events)
        with unittest.mock.patch("retrobrief.digest.LONG_SESSION_STEPS", steps + 1):
            with unittest.mock.patch("builtins.input", return_value="n"):
                self.assertNotIn(mark, self.run_new()[1])
                self.go_on(steps=1)
                self.assertIn(mark, self.run_new()[1])
            self.assertIn(mark, self.run_cli("retro", "abc123")[2])
            self.go_on(steps=4)  # an update: only the new steps count
            self.assertNotIn(mark, "".join(self.run_new("--yes")[1:]))
            self.assertIn(mark, self.run_cli("retro", "abc123", "--force")[2])  # everything again

    def test_a_few_new_steps_are_not_worth_an_update(self):
        self.run_new("--yes")
        self.go_on(steps=2)
        _, out, _ = self.run_new("--yes")
        self.assertEqual(self.model_calls, 1)
        self.assertIn("1 already have a retro", out)

    def test_a_session_that_is_still_going_on_waits(self):
        self.run_new("--yes")
        self.go_on(when=time.time())
        _, out, _ = self.run_new("--yes")
        self.assertEqual(self.model_calls, 1)
        self.assertIn("1 changed in the last 10 minutes", out)

    def test_a_retro_from_before_this_was_recorded_goes_by_its_file_date(self):
        self.run_new("--yes")
        file = self.retros / "abc123.md"
        file.write_text("".join(line for line in file.read_text().splitlines(True) if not line.startswith("ended:")))
        self.go_on(when=HOUR_AGO)
        os.utime(file, (HOUR_AGO + 60, HOUR_AGO + 60))  # written after the last step
        self.run_new("--yes")
        self.assertEqual(self.model_calls, 1)
        os.utime(file, (HOUR_AGO - 60, HOUR_AGO - 60))  # written before the new steps
        self.run_new("--yes")
        self.assertEqual(self.model_calls, 2)

    def test_new_and_resumed_sessions_together(self):
        self.run_new("--yes")
        self.go_on()
        self.add_session("def456")
        _, out, _ = self.run_new("--yes")
        self.assertIn("Will write 1 retro and update 1 with claude", out)
        self.assertIn("2 model calls", out)
        self.assertIn("Wrote 1 retro and updated 1.", out)

    def test_a_failed_update_keeps_the_retro(self):
        self.run_new("--yes")
        before = (self.retros / "abc123.md").read_text()
        self.go_on()
        with unittest.mock.patch("tests.test_cli.FAKE_REPLY", ""):
            code, _, err = self.run_new("--yes")
        self.assertEqual(code, 1)
        self.assertIn("abc123 failed", err)
        self.assertEqual((self.retros / "abc123.md").read_text(), before)
        self.assertEqual(self.old_versions(), [])

    def test_leaves_a_file_it_cannot_read_alone(self):
        self.retros.mkdir()
        (self.retros / "abc123.md").write_text("my own notes")
        self.go_on()
        code, _, _ = self.run_new("--yes")
        self.assertEqual((code, self.model_calls), (0, 0))
        self.assertEqual(self.run_cli("list")[0], 0)
        self.assertEqual((self.retros / "abc123.md").read_text(), "my own notes")

    def test_can_stay_within_one_project(self):
        other = self.sessions / "-work-Side-Project"
        other.mkdir()
        shutil.copy(FIXTURE, other / "side01.jsonl")
        os.utime(other / "side01.jsonl", (HOUR_AGO, HOUR_AGO))
        _, out, _ = self.run_new("--yes", "--project", "side project")  # a space is a "-" in the folder's name
        self.assertEqual([p.stem for p in self.retros.glob("*.md")], ["side01"])
        self.assertIn("Will write 1 retro with", out)
        _, out, _ = self.run_new("--yes", "--project", "side project")
        self.assertIn("Skipped: 1 already have a retro.", out)
        self.assertEqual(self.run_cli("list", "--project", "Side Project")[1].count("steps"), 1)

    def second_file(self, hours_ago: float = 2) -> None:
        """Give abc123 a second file in a worktree's folder: a copy of its steps, plus 3 of its own."""
        self.go_on(steps=3, when=time.time() - hours_ago * 60 * 60)
        folder = self.sessions / "-work-app--claude-worktrees-menu"
        folder.mkdir()
        shutil.move(self.project / "abc123.jsonl", folder / "abc123.jsonl")
        self.add_session("abc123")

    def test_a_session_with_two_files_is_one_session(self):
        self.second_file()
        steps = len(load_session(FIXTURE).events)
        self.assertEqual(self.run_cli("list")[1].count("abc123"), 1)
        _, out, _ = self.run_new("--yes")
        self.assertEqual(self.model_calls, 1)
        self.assertIn(f"{steps + 3} steps", out)  # each step once
        self.assertEqual(self.prompts[0].count("The login test fails"), 1 + self.prompts[0].split("Session log:")[0].count("The login test fails"))
        for part in range(3):
            self.assertEqual(self.prompts[0].count(f"Also change the logout page, part {part}."), 1)
        self.run_new("--yes")
        self.assertEqual(self.model_calls, 1)

    def test_a_session_with_two_files_can_be_named(self):
        self.second_file()
        code, _, err = self.run_cli("retro", "abc")
        self.assertEqual((code, self.model_calls, "matches 2" in err), (0, 1, False))

    def test_a_session_with_two_files_belongs_to_both_folders(self):
        self.second_file()
        for project in ("worktrees-menu", "work-app"):
            self.assertIn("abc123", self.run_cli("list", "--project", project)[1])

    def test_a_session_is_running_if_either_file_is(self):
        self.second_file(hours_ago=0)
        _, out, _ = self.run_new("--yes")
        self.assertEqual(self.model_calls, 0)
        self.assertIn("1 changed in the last 10 minutes", out)

    def test_the_plan_shows_the_project_of_a_worktree(self):
        path = self.project / "abc123.jsonl"
        path.write_text(path.read_text().replace("/work/app", "/work/app/.claude/worktrees/brave-turing"))
        os.utime(path, (HOUR_AGO, HOUR_AGO))
        _, out, _ = self.run_new(answer="n\n")
        self.assertRegex(out, r"steps  app  ")
        self.assertNotIn("brave-turing", out)

    def test_says_so_when_no_folder_has_that_name(self):
        code, out, _ = self.run_new("--yes", "--project", "nothing-like-it")
        self.assertEqual((code, self.model_calls), (0, 0))
        self.assertIn('No sessions in a project folder with "nothing-like-it" in its name', out)

    def test_the_plan_names_the_project_of_each_session(self):
        _, out, _ = self.run_new(answer="n\n")
        self.assertRegex(out, r"abc123 .* steps  app  ")

    def test_needs_either_a_session_or_new(self):
        code, _, err = self.run_cli("retro")
        self.assertEqual(code, 1)
        self.assertIn("session id or --new", err)
        code, _, err = self.run_cli("retro", "abc", "--new")
        self.assertEqual(code, 1)
        code, _, err = self.run_cli("retro", "abc", "--project", "app")
        self.assertEqual((code, self.model_calls), (1, 0))
        self.assertIn("--project only works with --new", err)
        code, _, err = self.run_cli("retro", "--new", "--limit", "0")
        self.assertEqual(code, 1)
        self.assertIn("--limit must be 1 or more", err)


if __name__ == "__main__":
    unittest.main()
