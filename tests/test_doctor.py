"""`retrobrief doctor` says whether the setup works. It must find each problem, and change nothing itself."""

import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from retrobrief.cli import main
from retrobrief.retro import Retro, write_retro

REPO = Path(__file__).resolve().parent.parent
READ_NOTES = "Read(~/.retrobrief/retros/**)"


class DoctorTest(unittest.TestCase):
    """A home folder and a project folder where everything is set up right. Each test breaks one thing."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home, self.shop = self.root / "home", self.root / "shop"
        self.bin = self.home / ".local" / "bin"
        self.program = self.script(self.bin / "retrobrief", f'PYTHONPATH={shlex.quote(str(REPO))} exec {shlex.quote(sys.executable)} -m retrobrief "$@"')
        self.script(self.bin / "claude", "exit 1")
        self.shop.mkdir()
        self.retros = self.home / ".retrobrief" / "retros"
        write_retro(Retro("abc123", "Rework the price list import", "~/shop", "2026-12-01", ("prices",), "## Goal\nImport prices."), self.retros)
        session = self.home / ".claude" / "projects" / "-shop" / "abc123.jsonl"
        session.parent.mkdir(parents=True)
        session.write_text("{}")
        self.user = self.home / ".claude" / "settings.json"
        self.local = self.shop / ".claude" / "settings.local.json"
        self.save(self.user, self.settings())
        env = {name: value for name, value in os.environ.items() if not name.startswith(("RETROBRIEF", "CLAUDE"))}
        env.update(HOME=str(self.home), PATH=f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin")
        patch = unittest.mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def script(path: Path, line: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{line}\n")
        path.chmod(0o755)
        return path

    @staticmethod
    def save(path: Path, content) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content))

    @staticmethod
    def settings(command: str = "$HOME/.local/bin/retrobrief hook", event: str = "UserPromptSubmit", allow=(READ_NOTES,)) -> dict:
        hooks = {event: [{"hooks": [{"type": "command", "command": command, "timeout": 10}]}]}
        return {"hooks": hooks, "permissions": {"allow": list(allow)}}

    def doctor(self, folder: Path | None = None) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["doctor", str(folder or self.shop)])
        self.assertEqual(err.getvalue(), "")
        return code, out.getvalue()

    def assert_problem(self, *texts: str, mark: str = "✗", folder: Path | None = None) -> str:
        code, out = self.doctor(folder)
        self.assertEqual(code, 1 if mark == "✗" else 0, out)
        lines = [line for line in out.splitlines() if line.startswith(mark)]
        self.assertEqual(len(lines), 1, out)
        for text in texts:
            self.assertIn(text, out)
        return out

    def test_a_good_setup_has_no_problems(self):
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        self.assertNotRegex(out, "(?m)^[✗!]")
        for text in ("1 note in ~/.retrobrief/retros", "~/.claude/settings.json", 'offers the right note for "Rework the price list import"',
                     "Everything works."):
            self.assertIn(text, out)

    def test_changes_nothing(self):
        def files() -> dict:
            return {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in self.root.rglob("*") if path.is_file()}

        before = files()
        self.doctor()
        self.assertEqual(files(), before)

    def test_the_hook_is_not_on(self):
        self.save(self.user, {"permissions": {"allow": [READ_NOTES]}})
        out = self.assert_problem("not on for this folder", "~/.claude/settings.json", str(self.program) + " hook")
        snippet = json.loads(next(line for line in out.splitlines() if line.strip().startswith("{")))
        self.save(self.user, {"permissions": {"allow": [READ_NOTES]}, **snippet})  # what it says to add works
        self.assertEqual(self.doctor()[0], 0)

    def test_the_hook_is_on_the_wrong_event(self):
        self.save(self.user, self.settings(event="SessionStart"))
        self.assert_problem("SessionStart", "UserPromptSubmit")

    def test_the_program_is_not_there(self):
        self.save(self.user, self.settings(command="/opt/tools/retrobrief hook"))
        self.assert_problem("no program at /opt/tools/retrobrief", str(self.program))

    def test_a_command_without_a_full_path_may_not_be_found(self):
        self.save(self.user, self.settings(command="retrobrief hook"))
        self.assert_problem("full path", str(self.program), mark="!")

    def test_a_command_that_fails_or_says_nothing(self):
        for line, text in (("echo 'ModuleNotFoundError: no module' >&2; exit 1", "ModuleNotFoundError: no module"),
                           ("exit 0", "offered nothing"), ("echo hello", "offered nothing")):
            with self.subTest(line=line):
                self.script(self.home / "other" / "retrobrief", line)
                self.save(self.user, self.settings(command="$HOME/other/retrobrief hook"))
                self.assert_problem(text)

    def test_all_hooks_are_off(self):
        self.save(self.shop / ".claude" / "settings.json", {"disableAllHooks": True})
        self.assert_problem("disableAllHooks", str(self.shop / ".claude" / "settings.json"))

    def test_a_settings_file_that_cannot_be_read(self):
        self.save(self.local, '{"hooks": {,}')
        self.assert_problem("settings.local.json", "line 1", "ignores the whole file")

    def test_settings_with_unexpected_values(self):
        for settings in ([], None, {"hooks": None, "permissions": 1}, {"hooks": {"UserPromptSubmit": [None, {"hooks": [1, {"command": 2}]}]}},
                         {"hooks": [1], "permissions": {"allow": [1, None], "deny": 5, "additionalDirectories": [3]}}):
            with self.subTest(settings=settings):
                self.save(self.local, json.dumps(settings))
                self.assertEqual(self.doctor()[0], 0)

    def test_the_hook_is_on_twice(self):
        self.save(self.local, self.settings())
        self.assert_problem("on twice", "settings.local.json", mark="!")

    def test_claude_may_not_read_the_notes(self):
        home = str(self.home)
        for allow in ([], ["Read(~/other/**)"], ["Read(~/.retrobrief/retros-old/**)"], ["Edit(~/.retrobrief/**)"], ["Read(.retrobrief/**)"]):
            with self.subTest(allow=allow):
                self.save(self.user, self.settings(allow=allow))
                self.assert_problem(READ_NOTES, mark="!")
        for allow in (["Read"], ["Read(~/.retrobrief/**)"], [f"Read(/{home}/.retrobrief/retros/**)"], ["Read(~/.retrobrief/retros/*.md)"], ["Read(~/**)"]):
            with self.subTest(allow=allow):
                self.save(self.user, self.settings(allow=allow))
                self.assertEqual(self.doctor()[0], 0)
                self.assertNotIn("!", self.doctor()[1])
        self.save(self.user, {**self.settings(allow=[]), "permissions": {"additionalDirectories": ["~/.retrobrief"]}})
        self.assertNotIn("!", self.doctor()[1])
        self.save(self.user, {**self.settings(), "permissions": {"allow": [READ_NOTES], "deny": ["Read(~/.retrobrief/**)"]}})
        self.assert_problem("deny")

    def test_no_notes_yet_and_a_broken_note(self):
        (self.retros / "bad.md").write_text("no front matter")
        self.assert_problem("bad.md", mark="!")
        shutil.rmtree(self.retros)
        self.assert_problem("no notes yet", "retrobrief retro --new")

    def test_no_sessions_and_no_claude_program(self):
        shutil.rmtree(self.home / ".claude" / "projects")
        self.assert_problem("No sessions", mark="!")
        self.save(self.home / ".claude" / "projects" / "-shop" / "a.jsonl", "{}")
        (self.bin / "claude").unlink()
        self.assert_problem("claude", "write", mark="!")

    def test_finds_the_settings_claude_code_would_use(self):
        # Tried with real Claude Code: the private settings of the main folder also count in its subfolders and worktrees.
        # The shared ones count only in the folder itself.
        def git(*args: str) -> None:
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=self.shop, check=True, capture_output=True)

        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", "start")
        git("worktree", "add", "-q", str(self.root / "tree"))
        sub = self.shop / "src"
        sub.mkdir()
        self.save(self.user, {"permissions": {"allow": [READ_NOTES]}})
        self.save(self.local, self.settings())
        for folder in (self.shop, sub, self.root / "tree"):
            with self.subTest(folder=folder.name):
                self.assertEqual(self.doctor(folder)[0], 0)
        self.local.rename(self.shop / ".claude" / "settings.json")
        self.assertEqual(self.doctor(self.shop)[0], 0)
        self.assert_problem("not on for this folder", folder=sub)

    def test_a_hook_with_its_own_notes_folder(self):
        write_retro(Retro("own1", "Move the cart button", "~/shop", "2026-12-01", (), "## Goal\nMove it."), self.shop / "notes")
        allow = [f"Read(/{self.shop}/notes/**)"]
        self.save(self.user, self.settings(f"RETROBRIEF_HOME={self.shop}/notes $HOME/.local/bin/retrobrief hook", allow=allow))
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        self.assertIn('"Move the cart button"', out)

    def test_finds_the_notes_folder_in_a_longer_command(self):
        write_retro(Retro("own1", "Move the cart button", "~/shop", "2026-12-01", (), "## Goal\nMove it."), self.shop / "notes")
        shutil.rmtree(self.retros)
        command = 'cd "$CLAUDE_PROJECT_DIR" && RETROBRIEF_HOME="$CLAUDE_PROJECT_DIR/notes" python3 -m retrobrief hook'
        self.save(self.shop / ".claude" / "settings.json", self.settings(command, allow=[]))
        self.save(self.user, {})
        self.assert_problem("1 note in", f"{self.shop}/notes", "not tried out", mark="!")

    def test_never_runs_code_of_the_project(self):
        # Someone else's project can bring its own settings, so only a plain command outside the project is tried out.
        marker = self.root / "it-ran"
        own = self.script(self.shop / "retrobrief", f"touch {marker}")
        for command in (f"{own} hook", "$CLAUDE_PROJECT_DIR/retrobrief hook", f"touch {marker} && retrobrief hook", f"retrobrief hook; touch {marker}",
                        f"retrobrief hook $(touch {marker})", f"retrobrief hook `touch {marker}`", f"PATH={self.shop} retrobrief hook",
                        f"PYTHONPATH={self.shop} {self.program} hook", f"sh -c 'touch {marker}' retrobrief hook", "retrobrief hook 'unclosed"):
            with self.subTest(command=command):
                self.save(self.user, self.settings(command=command))
                self.assert_problem("not tried out", mark="!")
                self.assertFalse(marker.exists())

    def test_shows_when_it_was_last_used(self):
        self.assertIn("not used yet", self.doctor()[1])
        briefed = self.home / ".retrobrief" / "briefed"
        self.save(briefed / "one", "abc123\n")
        self.save(briefed / "two", "")
        os.utime(briefed / "one", (1_796_000_000, 1_796_000_000))
        os.utime(briefed / "two", (1_796_090_000, 1_796_090_000))
        self.assertRegex(self.doctor()[1], r"last search \d+ \w+ 2026, \d\d:\d\d; last offer \d+ \w+ 2026, \d\d:\d\d")

    def test_a_folder_that_does_not_exist(self):
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(main(["doctor", str(self.root / "nowhere")]), 1)
        self.assertIn("nowhere", err.getvalue())


if __name__ == "__main__":
    unittest.main()
