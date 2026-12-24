"""`retrobrief setup` changes a file that Claude Code depends on, so it must never lose anything in it."""

import io
import json
import os
import shutil
import stat
import unittest
import unittest.mock
from contextlib import redirect_stderr, redirect_stdout

from retrobrief.cli import main
from tests.test_doctor import READ_NOTES, HomeCase

OTHERS = {
    "model": "opus",
    "permissions": {"allow": ["Bash(npm test)"], "deny": ["Read(.env)"]},
    "hooks": {"UserPromptSubmit": [{"matcher": "", "hooks": [{"type": "command", "command": "say hello"}]}],
              "Stop": [{"hooks": [{"type": "command", "command": "echo done — ✓"}]}]},
    "statusLine": {"type": "command", "command": "date"},
}


class SetupTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.user.unlink()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.shop)

    def setup(self, *args: str, answer: str = "y", during=None) -> tuple[int, str, str]:
        def reply(question: str) -> str:
            print(question)
            if during:
                during()
            return answer

        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), unittest.mock.patch("builtins.input", reply):
            code = main(["setup", *args])
        return code, out.getvalue(), err.getvalue()

    def content(self) -> dict:
        return json.loads(self.user.read_text())

    def backups(self) -> list:
        return sorted(self.user.parent.glob("settings.json.bak-*"))

    def test_turns_it_on_when_there_are_no_settings_yet(self):
        code, out, _ = self.setup()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.content(), self.settings(f"{self.program} hook"))
        self.assertEqual(self.backups(), [])  # there was nothing to keep
        self.assertIn("Everything works.", out)
        self.assertEqual(self.doctor()[0], 0)

    def test_keeps_everything_else_and_a_copy(self):
        self.save(self.user, OTHERS)
        before = self.user.read_bytes()
        code, out, _ = self.setup()
        self.assertEqual(code, 0, out)
        after = self.content()
        self.assertEqual(after["hooks"]["UserPromptSubmit"][0], OTHERS["hooks"]["UserPromptSubmit"][0])
        self.assertEqual(len(after["hooks"]["UserPromptSubmit"]), 2)
        self.assertEqual(after["hooks"]["Stop"], OTHERS["hooks"]["Stop"])
        self.assertEqual(after["permissions"], {"allow": ["Bash(npm test)", READ_NOTES], "deny": ["Read(.env)"]})
        self.assertEqual(list(after), list(OTHERS))
        self.assertIn("✓", self.user.read_text())  # not written as \u2713
        self.assertEqual([copy.read_bytes() for copy in self.backups()], [before])
        self.assertIn(self.backups()[0].name, out)

    def test_undoing_it_brings_the_old_settings_back(self):
        for settings in (OTHERS, {}, {"hooks": {}, "model": "opus"}, {"permissions": {"defaultMode": "plan"}}):
            with self.subTest(settings=settings):
                self.save(self.user, settings)
                self.setup()
                self.assertNotEqual(self.content(), settings)
                code, out, _ = self.setup("--remove")
                self.assertEqual(code, 0, out)
                self.assertEqual({key: value for key, value in self.content().items() if value}, {key: value for key, value in settings.items() if value})
                self.assertTrue(any(self.retros.iterdir()))  # the notes stay
                self.assertIn("notes stay", out)

    def test_keeps_another_hook_in_the_same_block(self):
        other = {"type": "command", "command": "say hello"}
        settings = self.settings()
        settings["hooks"]["UserPromptSubmit"][0]["hooks"].insert(0, other)
        self.save(self.user, settings)
        self.assertEqual(self.setup("--remove")[0], 0)
        self.assertEqual(self.content(), {"hooks": {"UserPromptSubmit": [{"hooks": [other]}]}})

    def test_asks_first(self):
        self.save(self.user, OTHERS)
        before = self.user.read_bytes()
        for args in ((), ("--remove",)):
            code, out, _ = self.setup(answer="n")
            self.assertEqual((code, self.user.read_bytes(), self.backups()), (0, before, []))
            self.assertIn("Cancelled", out)
        self.assertIn(f"{self.program} hook", out)
        self.assertIn(READ_NOTES, out)
        self.assertEqual(self.setup("--yes", answer="n")[0], 0)
        self.assertNotEqual(self.user.read_bytes(), before)

    def test_running_it_twice_changes_nothing_more(self):
        self.setup()
        before = self.user.read_bytes()
        code, out, _ = self.setup(answer="n")
        self.assertEqual((code, self.user.read_bytes(), self.backups()), (0, before, []))
        self.assertIn("already on", out)
        self.assertNotIn("Continue?", out)

    def test_leaves_a_file_alone_that_it_cannot_fully_read(self):
        # Claude Code itself ignores a file with a comment or an extra comma. Writing it back would lose text.
        for text in ('{"hooks": {,}', '{"model": "opus",}', '{\n// mine\n"model": "opus"}', "[]", '{"hooks": []}', '{"hooks": {"UserPromptSubmit": {}}}',
                     '{"permissions": []}', '{"permissions": {"allow": "Read"}}', '{"model": "a", "model": "b"}', ""):
            for args in ((), ("--remove",)):
                with self.subTest(text=text, args=args):
                    self.user.write_text(text)
                    code, out, err = self.setup(*args)
                    self.assertEqual((self.user.read_text(), self.backups()), (text, []))
                    if not args:
                        self.assertEqual(code, 1, out)
                        self.assertIn("settings.json", err)

    def test_the_file_changes_while_it_asks(self):
        self.save(self.user, OTHERS)
        code, _, err = self.setup(during=lambda: self.save(self.user, {"model": "sonnet"}))
        self.assertEqual((code, self.content(), self.backups()), (1, {"model": "sonnet"}, []))
        self.assertIn("again", err)

    def test_keeps_the_indentation_the_mode_and_a_link(self):
        real = self.root / "dotfiles" / "claude.json"
        real.parent.mkdir()
        real.write_text(json.dumps(OTHERS, indent=4))
        real.chmod(0o600)
        self.user.symlink_to(real)
        self.assertEqual(self.setup()[0], 0)
        self.assertTrue(self.user.is_symlink())
        self.assertEqual(stat.S_IMODE(real.stat().st_mode), 0o600)
        self.assertIn('\n    "model": "opus"', real.read_text())
        self.assertEqual([path.name for path in real.parent.iterdir()], ["claude.json"])  # no leftovers

    def test_repairs_a_hook_that_cannot_work(self):
        for command, event in (("/opt/gone/retrobrief hook", "UserPromptSubmit"), ("retrobrief hook", "UserPromptSubmit"), (f"{self.program} hook", "SessionStart")):
            with self.subTest(command=command, event=event):
                self.save(self.user, self.settings(command, event=event))
                code, out, _ = self.setup()
                self.assertEqual(code, 0, out)
                self.assertEqual(self.content(), self.settings(f"{self.program} hook"))
                self.assertIn(command, out)

    def test_repairing_keeps_a_notes_folder_of_its_own(self):
        own = self.home / "my notes"
        shutil.copytree(self.retros, own)
        self.save(self.user, self.settings('RETROBRIEF_HOME="$HOME/my notes" /opt/gone/retrobrief hook', allow=[]))
        code, out, _ = self.setup()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.content(), self.settings(f"RETROBRIEF_HOME='{own}' {self.program} hook", allow=["Read(~/my notes/**)"]))
        self.assertIn("Everything works.", out)

    def test_uses_the_notes_folder_you_set(self):
        own = self.root / "notes"
        shutil.copytree(self.retros, own)
        with unittest.mock.patch.dict(os.environ, {"RETROBRIEF_HOME": str(own)}):
            code, out, _ = self.setup()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.content(), self.settings(f"RETROBRIEF_HOME={own} {self.program} hook", allow=[f"Read(/{own}/**)"]))
        self.assertEqual(self.doctor()[0], 0)  # also without the variable

    def test_already_on_for_this_project_only(self):
        # On in both places, the hook would search twice for each message.
        self.save(self.local, self.settings())
        code, out, _ = self.setup()
        self.assertEqual(code, 0, out)
        self.assertFalse(self.user.exists())
        self.assertIn("only for this folder", out)
        self.assertIn("settings.local.json", out)
        code, out, _ = self.setup("--remove")
        self.assertEqual(json.loads(self.local.read_text()), self.settings())
        self.assertIn("settings.local.json", out)

    def test_before_the_first_note(self):
        shutil.rmtree(self.retros)
        code, out, _ = self.setup()
        self.assertEqual(code, 0, out)
        self.assertNotIn("✗", out)
        self.assertIn("retrobrief retro --new", out)

    def test_says_what_still_stops_it(self):
        self.save(self.user, {"disableAllHooks": True})
        code, out, _ = self.setup()
        self.assertEqual(code, 1)
        self.assertIn("disableAllHooks", out)

    def test_the_program_is_not_installed(self):
        self.program.unlink()
        code, _, err = self.setup()
        self.assertEqual((code, self.user.exists()), (1, False))
        self.assertIn("pipx install", err)

    def test_removing_what_is_not_there(self):
        code, out, _ = self.setup("--remove")
        self.assertEqual((code, self.user.exists()), (0, False))
        self.assertIn("isn't on", out)


if __name__ == "__main__":
    unittest.main()
