import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from retrobrief.hook import CHILD_ENV, MAX_CONTEXT_CHARS, run_hook
from retrobrief.retro import Retro, write_retro

BODY = """## Goal
Restyle the old side menu to match the Settings pages.

## Outcome
Worked after reusing the shared list component.

## Steps that worked
1. Found the menu component.

## Dead ends
- Edited on main instead of a worktree branch.

## Reusable tips
- Reuse the newer page's shared component instead of restyling old markup.
"""


def _payload(prompt: str) -> str:
    return json.dumps({"session_id": "s", "hook_event_name": "UserPromptSubmit", "prompt": prompt})


UNRELATED = (
    ("u1", "Set up Stripe webhooks", ("payments",), "## Goal\nVerify webhook signatures for payments."),
    ("u2", "Deploy a Python API to Fly", ("deploy",), "## Goal\nShip the API container and run migrations."),
    ("u3", "Tune Postgres indexes", ("database",), "## Goal\nSpeed up slow queries with composite indexes."),
)


def write_unrelated_retros(folder: Path) -> None:
    """A realistic small library: BM25 rarity weights mean little in a one- or two-document world."""
    for session_id, title, tags, body in UNRELATED:
        write_retro(Retro(session_id, title, "~/p", "", tags, body), folder)


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        menu = Retro("a1", "Restyle a side menu to match the settings pages", "~/p", "", ("ui", "nextjs"), BODY)
        write_retro(menu, self.folder)
        write_retro(Retro("b2", "Fix a Wi-Fi printer on a Mac", "~/p", "", ("printing",), "## Goal\nPrint."),
                       self.folder)
        write_unrelated_retros(self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def test_injects_the_matching_retro(self):
        out = json.loads(run_hook(_payload("the side menu on the progress page still uses the old settings style"),
                                  self.folder, {}))
        context = out["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertIn("Restyle a side menu", context)
        self.assertIn("Edited on main", context)
        self.assertIn("Reuse the newer page", context)
        self.assertNotIn("Found the menu component", context)  # steps are left out to stay short
        self.assertNotIn("printer", context)

    def test_says_nothing_when_nothing_matches_well(self):
        self.assertEqual(run_hook(_payload("write a haiku about autumn leaves"), self.folder, {}), "")

    def test_skips_short_prompts_and_slash_commands(self):
        self.assertEqual(run_hook(_payload("side menu"), self.folder, {}), "")
        self.assertEqual(run_hook(_payload("/review the side menu settings style"), self.folder, {}), "")

    def test_stays_quiet_inside_retrobrief_own_model_calls(self):
        prompt = _payload("the side menu on the progress page still uses the old settings style")
        self.assertEqual(run_hook(prompt, self.folder, {CHILD_ENV: "1"}), "")

    def test_caps_the_injected_text(self):
        long_body = BODY.replace("- Reuse", "- Reuse " + "very long tip " * 400)
        write_retro(Retro("a1", "Restyle a side menu to match the settings pages", "~/p", "", ("ui",),
                                long_body), self.folder)
        out = json.loads(run_hook(_payload("restyle the side menu to match the settings pages"), self.folder, {}))
        self.assertLessEqual(len(out["hookSpecificOutput"]["additionalContext"]), MAX_CONTEXT_CHARS)

    def test_shows_when_the_retro_was_written(self):
        dated = Retro("a1", "Restyle a side menu to match the settings pages", "~/p", "2026-03-04T10:00:00.000Z",
                      ("ui",), BODY)
        write_retro(dated, self.folder)
        context = json.loads(run_hook(_payload(MENU_PROMPT), self.folder, {}))["hookSpecificOutput"]["additionalContext"]
        self.assertIn("### Restyle a side menu to match the settings pages (session a1, 2026-03-04)", context)

    def test_leaves_the_date_out_when_unknown(self):
        context = json.loads(run_hook(_payload(MENU_PROMPT), self.folder, {}))["hookSpecificOutput"]["additionalContext"]
        self.assertIn("### Restyle a side menu to match the settings pages (session a1)\n", context)

    def test_ignores_bad_input(self):
        self.assertEqual(run_hook("not json", self.folder, {}), "")
        self.assertEqual(run_hook(json.dumps({"prompt": 42}), self.folder, {}), "")


    def test_ignores_prompts_that_share_only_filler_words(self):
        # Shares only filler words with the prompt below ("for", "and", "what", "you", "from", "of", "the").
        filler = BODY + "\nThen what you want from the rest of the team, and for me, please.\n"
        write_retro(Retro("c3", "Rotate the team's on-call schedule", "~/p", "", ("ops",), filler), self.folder)
        prompt = ("great. please make an explanation file for me to study and understand "
                  "what you build from the idea of the project")
        self.assertEqual(run_hook(_payload(prompt), self.folder, {}), "")

    def test_ignores_long_chatty_prompts_with_a_few_stray_overlaps(self):
        # A long message about something else picks up stray topic words ("side", "old", "main",
        # "match", "settings") and used to add up past the old fixed score floor.
        prompt = ("So did you finish the weekend project and how do I check it is working? Leave the side "
                  "ideas from that invitation for another time, the old main plan stands; let me know if the "
                  "first task is done, whether the results match, if I need to change any settings, "
                  "or if we got everything done in the time window.")
        self.assertEqual(run_hook(_payload(prompt), self.folder, {}), "")

    def test_still_injects_for_long_prompts_on_topic(self):
        prompt = ("hey so the side menu on the account page still has the old look, can you restyle it "
                  "to match the newer settings pages with the shared component and ship it once it's done?")
        out = json.loads(run_hook(_payload(prompt), self.folder, {}))
        self.assertIn("Restyle a side menu", out["hookSpecificOutput"]["additionalContext"])


def write_many_unrelated_retros(folder: Path, count: int) -> None:
    """A large library, made of retros that share no topic words with the tests' prompts."""
    for n in range(count):
        topic = f"topic{n}"
        body = f"## Goal\nWork on {topic}.\n\n## Outcome\nWorked: {topic} done.\n\n## Reusable tips\n- Check {topic} first."
        write_retro(Retro(f"z{n:04d}", f"Work on {topic}", "~/p", "", (topic,), body), folder)


class LargeLibraryTest(unittest.TestCase):
    """The limits must mean the same thing for a library of 5 retros and one of 500."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        write_retro(Retro("a1", "Restyle a side menu to match the settings pages", "~/p", "", ("ui", "nextjs"), BODY),
                    self.folder)
        stray = "## Goal\nMove the docs site.\n\n## Outcome\nWorked. The old invoice page link was fixed too."
        write_retro(Retro("i9", "Move the docs site to a new host", "~/p", "", ("docs",), stray), self.folder)
        write_many_unrelated_retros(self.folder, 500)

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_shared_rare_word_is_not_enough(self):
        # "invoice" appears in one retro of 502, so it is rare and weighs a lot. The prompt shares
        # nothing else with that retro.
        self.assertEqual(run_hook(_payload("rename the invoice button on the billing screen"), self.folder, {}), "")

    def test_briefs_the_real_match_without_a_stray_one(self):
        # The docs retro shares only "old" and "page" with this prompt. In a large library those
        # rare-looking words used to score 9.08 and clear the old fixed floor of 5.0.
        context = json.loads(run_hook(_payload(MENU_PROMPT), self.folder, {}))["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Restyle a side menu", context)
        self.assertNotIn("docs site", context)


class SharedWordsLibraryTest(unittest.TestCase):
    """In one project's library, many retros use the same words. A match must not fade as it grows."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        write_retro(Retro("a1", "Restyle a side menu to match the settings pages", "~/p", "", ("ui", "nextjs"), BODY),
                    self.folder)
        shared = ("page", "settings", "style", "old", "menu", "side", "test", "fix", "button", "form", "list", "layout")
        for n in range(300):
            words = " ".join(shared[(n + k) % len(shared)] for k in range(4))
            body = f"## Goal\nWork on topic{n}: {words}.\n\n## Outcome\nDone."
            write_retro(Retro(f"z{n:04d}", f"Work on topic{n}", "~/p", "", (f"topic{n}",), body), self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def test_still_briefs_the_real_match(self):
        context = json.loads(run_hook(_payload(MENU_PROMPT), self.folder, {}))["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Restyle a side menu", context)


MENU_PROMPT = "the side menu on the progress page still uses the old settings style"
ICONS_BODY = """## Goal
Add icons to the side menu items.

## Outcome
Worked with the icon set the settings pages already use.

## Dead ends
- Importing a second icon library doubled the bundle size.

## Reusable tips
- Reuse the settings pages' icon set for side menu icons.
"""


def _session_payload(prompt: str, session_id: str | None) -> str:
    data = {"hook_event_name": "UserPromptSubmit", "prompt": prompt}
    if session_id is not None:
        data["session_id"] = session_id
    return json.dumps(data)


def _context(output: str) -> str:
    return json.loads(output)["hookSpecificOutput"]["additionalContext"] if output else ""


class BriefOncePerSessionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.folder, self.state = root / "retros", root / "briefed"
        write_retro(Retro("a1", "Restyle a side menu to match the settings pages", "~/p", "", ("ui",), BODY), self.folder)
        write_unrelated_retros(self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, prompt: str, session_id: str | None = "sess-1") -> str:
        return run_hook(_session_payload(prompt, session_id), self.folder, {}, self.state)

    def test_briefs_a_retro_only_once_per_session(self):
        self.assertIn("Restyle a side menu", _context(self.hook(MENU_PROMPT)))
        self.assertEqual(self.hook(MENU_PROMPT), "")

    def test_a_new_session_is_briefed_again(self):
        self.hook(MENU_PROMPT, "sess-1")
        self.assertIn("Restyle a side menu", _context(self.hook(MENU_PROMPT, "sess-2")))

    def test_adds_only_retros_not_briefed_yet(self):
        first = _context(self.hook(MENU_PROMPT))
        write_retro(Retro("c3", "Add icons to the side menu", "~/p", "", ("ui", "icons"), ICONS_BODY), self.folder)
        second = _context(self.hook("add icons to the side menu items, like the settings pages and their old style"))
        self.assertIn("Restyle a side menu", first)
        self.assertIn("Add icons to the side menu", second)
        self.assertNotIn("Restyle a side menu", second)

    def test_without_a_session_id_briefs_every_time(self):
        self.assertTrue(self.hook(MENU_PROMPT, None))
        self.assertTrue(self.hook(MENU_PROMPT, None))

    def test_never_uses_an_unsafe_session_id_as_a_file_name(self):
        self.assertTrue(self.hook(MENU_PROMPT, "../escape"))
        self.assertTrue(self.hook(MENU_PROMPT, "../escape"))
        self.assertFalse((self.state.parent / "escape").exists())

    def test_still_briefs_when_the_state_cannot_be_saved(self):
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text("a file where the folder should be")
        err = io.StringIO()
        with redirect_stderr(err):
            output = self.hook(MENU_PROMPT)
        self.assertIn("Restyle a side menu", _context(output))
        self.assertIn("could not save briefing state", err.getvalue())


if __name__ == "__main__":
    unittest.main()
