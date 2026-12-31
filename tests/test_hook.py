import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from retrobrief.hook import CHILD_ENV, FOLLOW_UP_MAX_WORDS, MAX_GOAL_CHARS, MAX_LINE_CHARS, MAX_OFFERS, is_short_follow_up, run_hook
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

    def test_offers_the_matching_retro_in_one_line(self):
        out = json.loads(run_hook(_payload("the side menu on the progress page still uses the old settings style"),
                                  self.folder, {}))
        context = out["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        offers = [line for line in context.splitlines() if line.startswith("- ")]
        self.assertEqual(len(offers), 1)
        self.assertIn('"Restyle a side menu to match the settings pages"', offers[0])
        self.assertIn("Restyle the old side menu to match the Settings pages.", offers[0])  # the goal
        self.assertIn("Tags: ui, nextjs.", offers[0])
        self.assertNotIn("Reuse the newer page", context)  # the lessons stay in the file

    def test_says_nothing_when_nothing_matches_well(self):
        self.assertEqual(run_hook(_payload("write a haiku about autumn leaves"), self.folder, {}), "")

    def test_skips_short_prompts_and_slash_commands(self):
        self.assertEqual(run_hook(_payload("side menu"), self.folder, {}), "")
        self.assertEqual(run_hook(_payload("/review the side menu settings style"), self.folder, {}), "")

    def test_stays_quiet_inside_retrobrief_own_model_calls(self):
        prompt = _payload("the side menu on the progress page still uses the old settings style")
        self.assertEqual(run_hook(prompt, self.folder, {CHILD_ENV: "1"}), "")

    def test_the_offered_file_is_a_full_path_to_the_retro(self):
        context = json.loads(run_hook(_payload(MENU_PROMPT), self.folder, {}))["hookSpecificOutput"]["additionalContext"]
        path = Path(context.rsplit("File: ", 1)[1])
        self.assertTrue(path.is_absolute())
        self.assertIn("Reuse the newer page", path.read_text(encoding="utf-8"))

    def test_a_long_goal_is_cut_between_words(self):
        body = BODY.replace("Restyle the old side menu", "Restyle the old side menu " + "and\nthe drawer " * 100)
        write_retro(Retro("a1", "Restyle a side menu", "~/p", "", ("ui",), body), self.folder)
        context = json.loads(run_hook(_payload(MENU_PROMPT), self.folder, {}))["hookSpecificOutput"]["additionalContext"]
        offer = context.splitlines()[1]
        goal = offer.split(": ", 1)[1].split(" From the note: ")[0]
        self.assertLessEqual(len(goal), MAX_GOAL_CHARS + 1)
        self.assertRegex(goal, r"(and|the|drawer)…$")

    def test_a_retro_without_a_goal_is_offered_by_its_title(self):
        write_retro(Retro("a1", "Restyle a side menu", "~/p", "", (), "Old settings style, reused."), self.folder)
        context = json.loads(run_hook(_payload(MENU_PROMPT), self.folder, {}))["hookSpecificOutput"]["additionalContext"]
        self.assertIn('- "Restyle a side menu" From the note: "Old settings style, reused." File: ', context)

    def test_tells_claude_to_trust_the_project_over_an_old_note(self):
        context = json.loads(run_hook(_payload(MENU_PROMPT), self.folder, {}))["hookSpecificOutput"]["additionalContext"]
        self.assertIn("can be out of date", context.splitlines()[0])
        self.assertIn("trust those", context.splitlines()[0])

    def test_shows_when_the_retro_was_written(self):
        write_retro(Retro("a1", "Restyle a side menu", "~/p", "2026-03-04T10:00:00.000Z", ("ui",), BODY), self.folder)
        context = json.loads(run_hook(_payload(MENU_PROMPT), self.folder, {}))["hookSpecificOutput"]["additionalContext"]
        self.assertIn('"Restyle a side menu" (2026-03-04): ', context)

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
        # Each word is in a sixth of the retros: shared, but below COMMON_SHARE, where it would name the project.
        for n in range(300):
            words = " ".join(shared[(n + k) % len(shared)] for k in range(2))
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


class OfferOncePerSessionTest(unittest.TestCase):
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

    WEAK, STRONG = "check the menu after the merge, then the invoices", "the side menu still uses the old settings style"

    def test_offers_a_retro_again_only_when_a_later_message_fits_it_much_better(self):
        self.assertIn("Restyle a side menu", _context(self.hook(self.WEAK)))
        self.assertEqual(self.hook(self.WEAK), "")
        self.assertIn("Restyle a side menu", _context(self.hook(self.STRONG)))
        self.assertEqual(self.hook(self.STRONG), "")  # it now has to beat the second offer
        self.assertEqual(self.hook(self.WEAK), "")

    def test_a_better_but_still_loose_fit_is_not_offered_again(self):
        self.state.mkdir()
        (self.state / "sess-1").write_text("a1 0.200\n")  # the next message covers 0.38, almost twice as much
        self.assertEqual(self.hook("the side menu hides the invoices, so go through all of them, and then please tell me in a few words "
                                   "what you would do about each one of them"), "")

    def test_a_retro_offered_by_an_older_version_is_not_offered_again(self):
        self.state.mkdir()
        (self.state / "sess-1").write_text("a1\n")
        self.assertEqual(self.hook(self.STRONG), "")

    def test_a_damaged_state_file_does_not_stop_the_offers(self):
        self.state.mkdir()
        (self.state / "sess-1").write_text("a1 lots\n\n")
        with redirect_stderr(io.StringIO()):
            self.assertIn("Restyle a side menu", _context(self.hook(self.STRONG)))

    def test_offers_a_retro_only_once_per_session(self):
        self.assertIn("Restyle a side menu", _context(self.hook(MENU_PROMPT)))
        self.assertEqual(self.hook(MENU_PROMPT), "")

    def test_a_new_session_is_offered_it_again(self):
        self.hook(MENU_PROMPT, "sess-1")
        self.assertIn("Restyle a side menu", _context(self.hook(MENU_PROMPT, "sess-2")))

    def test_adds_only_retros_not_offered_yet(self):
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


class AddedTextTest(unittest.TestCase):
    """Claude Code can put its own text in front of a message. The hook must search only what the person typed."""

    ADDED = ("<browser_instruction># Browser tools\nTake a screenshot of the invoice page before you click. Read the table, "
             "scroll the grid and check the console for errors.\n" + "Prefer the invoice grid over screenshots.\n" * 40
             + "</browser_instruction>\n")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.folder, self.state = root / "retros", root / "briefed"
        write_retro(Retro("a1", "Restyle a side menu to match the settings pages", "~/p", "", ("ui",), BODY), self.folder)
        for n in range(4):
            write_retro(Retro(f"i{n}", f"Fix the invoice grid, part {n}", "~/p", "", ("invoice", "grid"),
                              "## Goal\nFix the invoice table and take a screenshot of the console."), self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def offers(self, prompt: str, session_id: str) -> str:
        return _context(run_hook(_session_payload(prompt, session_id), self.folder, {}, self.state))

    def test_added_text_does_not_change_the_offers(self):
        plain = self.offers(MENU_PROMPT, "plain")
        self.assertIn("Restyle a side menu", plain)
        self.assertEqual(self.offers(self.ADDED + MENU_PROMPT, "added"), plain)

    def test_a_message_that_is_only_added_text_is_not_searched(self):
        self.assertEqual(self.offers(self.ADDED, "sess"), "")
        self.assertFalse((self.state / "sess").exists())  # the next message is still the session's first

    def test_a_message_that_nobody_typed_is_not_searched(self):
        for number, start in enumerate((
            "Another Claude session sent a message:\n<cross-session-message from=\"shop\">\n",
            "<agent-message from=\"helper\">\n",
            "<teammate-message teammate_id=\"helper\" color=\"blue\">\n",
            "[SYSTEM NOTIFICATION - NOT USER INPUT]\n",
            "[SCHEDULED TASK - AUTOMATED FIRING OF A CONFIGURED PROMPT]\n",
            "[Subagent hand-back] The text below is the final report of a subagent.\n",
            "This session is being continued from a previous conversation that ran out of context.\n",
            "<artifact-content-authored-by-others/>\nThe summarized conversation included text by others.\n"
            "This session is being continued from a previous conversation that ran out of context.\n",
            "<system-reminder>A note.</system-reminder>\n<agent-message from=\"helper\">\n",
        )):
            with self.subTest(start=start):
                self.assertEqual(self.offers(start + MENU_PROMPT, f"sess{number}"), "")
                self.assertFalse((self.state / f"sess{number}").exists())  # the next message is still the session's first

    def test_words_about_other_sessions_are_still_the_persons_own(self):
        for number, start in enumerate(("another Claude session sent a message about this: ", "[Settings] ", "continue the previous conversation: ",
                                        "<pasted_content id=\"1\">This session is being continued from a previous conversation.</pasted_content>\n")):
            with self.subTest(start=start):
                self.assertIn("Restyle a side menu", self.offers(start + MENU_PROMPT, f"sess{number}"))

    def test_a_command_after_added_text_is_not_searched(self):
        self.assertEqual(self.offers(self.ADDED + "/review the side menu settings", "sess"), "")

    def test_added_text_does_not_make_a_short_follow_up_long(self):
        self.offers("write a haiku about autumn leaves", "sess")
        self.assertEqual(self.offers(self.ADDED + "check the menu after the merge, then the painting", "sess"), "")


class ShortFollowUpTest(unittest.TestCase):
    """After a session's first search, a short prompt goes on with the task at hand: it needs a stronger match."""

    WEAK = "check the menu after the merge, then the invoices"  # covers about a third of the menu retro
    UNRELATED_FIRST = "write a haiku about autumn leaves"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.folder, self.state = root / "retros", root / "briefed"
        write_retro(Retro("a1", "Restyle a side menu to match the settings pages", "~/p", "", ("ui", "nextjs"), BODY),
                    self.folder)
        write_unrelated_retros(self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def offered(self, prompt: str, session_id: str | None = "sess-1") -> bool:
        return "Restyle a side menu" in _context(run_hook(_session_payload(prompt, session_id), self.folder, {}, self.state))

    def test_the_first_prompt_keeps_the_low_cut_off(self):
        self.assertTrue(self.offered(self.WEAK))

    def test_a_weak_short_follow_up_gets_nothing(self):
        self.assertFalse(self.offered(self.UNRELATED_FIRST))
        self.assertFalse(self.offered(self.WEAK))

    def test_a_strong_short_follow_up_is_still_offered(self):
        self.offered(self.UNRELATED_FIRST)
        self.assertTrue(self.offered("the side menu still uses the old settings style"))

    def test_a_pasted_error_keeps_the_low_cut_off(self):
        self.offered(self.UNRELATED_FIRST)
        self.assertTrue(self.offered("check the menu after the merge\nError: Cannot find module './menu-items' from the invoices page"))

    def test_a_one_line_pasted_error_keeps_the_low_cut_off(self):
        self.offered(self.UNRELATED_FIRST)
        self.assertTrue(self.offered("TypeError: menu is undefined in the invoice grid component"))  # covers 0.28

    def test_a_sentence_about_a_failing_test_is_still_a_follow_up(self):
        self.offered(self.UNRELATED_FIRST)
        self.assertFalse(self.offered("fix the failing menu test on the invoices page"))  # covers 0.44

    def test_prompts_the_hook_does_not_search_leave_the_next_one_first(self):
        self.assertFalse(self.offered("hi"))
        self.assertFalse(self.offered("/clear"))
        self.assertTrue(self.offered(self.WEAK))

    def test_with_no_session_id_every_prompt_counts_as_the_first(self):
        self.offered(self.UNRELATED_FIRST, None)
        self.assertTrue(self.offered(self.WEAK, None))

    def test_unreadable_state_counts_as_the_first(self):
        (self.state / "sess-1").mkdir(parents=True)
        with redirect_stderr(io.StringIO()):
            self.offered(self.UNRELATED_FIRST)
            self.assertTrue(self.offered(self.WEAK))

    def test_long_prompts_and_pasted_errors_are_not_short_follow_ups(self):
        self.assertTrue(is_short_follow_up(self.WEAK))
        self.assertFalse(is_short_follow_up(" ".join(["word"] * (FOLLOW_UP_MAX_WORDS + 1))))
        self.assertFalse(is_short_follow_up("why?\n    at render (src/menu.tsx:12:5)"))
        self.assertFalse(is_short_follow_up("it broke\nTypeError: items is undefined"))
        for error in ("TypeError: items is undefined", "Error: Cannot find module './menu-items'",
                      "npm ERR! missing script: build", "fatal: not a git repository", "FAIL src/menu.test.ts"):
            with self.subTest(error=error):
                self.assertFalse(is_short_follow_up(error))
        for sentence in ("fix the failing test", "the error message on the form is confusing",
                         "why does the build fail on the phone?"):
            with self.subTest(sentence=sentence):
                self.assertTrue(is_short_follow_up(sentence))


IMPORT_BODY = """## Goal
Let the shop import new price lists from its suppliers every night.

## Outcome
Worked. Batch B1 shipped with a Redis queue and a preview page. Batches B2 and B3 were left for later.

## Steps that worked
1. Wrote the parser, then the job that saves the prices.

## Dead ends
- `npm run import` failed on a laptop with "REDIS_URL is not defined". Copy the address from the team vault.
- Reading a whole file into memory crashed on the largest supplier. Read it line by line instead.
- Starting the build before the parser worked wasted an hour. Test the parser first, then commit the fix.
- A comma as decimal sign made prices a hundred times too high. Check the number format of each supplier.
- The nightly job ran twice after a restart. Give every import a key and skip the finished ones.
- The progress bar stayed at zero. Ask the queue for the progress, not the database.

## Reusable tips
- On a laptop without Redis, run import commands with `--dry-run`, which needs no queue.
- After a deploy, import one small file by hand and check three prices in the shop.
- Keep the old prices for a week, so that a bad import can be undone.
- Send price changes above twenty percent to the owner for approval first.
"""


class OnlyOneRetroTest(unittest.TestCase):
    """A new user's library holds one long retro. It must not be offered for everything they type."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        write_retro(Retro("prices1", "Add nightly supplier price imports", "~/p", "2026-10-13", ("imports", "redis"),
                          IMPORT_BODY), self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def offered(self, prompt: str) -> bool:
        return "Add nightly supplier price imports" in _context(run_hook(_payload(prompt), self.folder, {}))

    def test_short_replies_get_nothing(self):
        for prompt in ("please fix it", "make a new build", "ok commit that", "check it first then deploy",
                       "run the tests again please", "now run all the tests"):
            with self.subTest(prompt=prompt):
                self.assertFalse(self.offered(prompt))

    def test_another_task_in_the_same_project_gets_nothing(self):
        self.assertFalse(self.offered("the customer list page is slow, can you make it load faster?"))

    def test_the_same_task_is_offered_it(self):
        self.assertTrue(self.offered("add a new nightly import that reads supplier prices"))

    def test_a_long_task_is_judged_on_its_best_part(self):
        about_something_else = (
            "Some background first. The shop has a public site, an admin area and a phone "
            "app. Keep the colours and the fonts as they are for now. The owner wants the "
            "invoices grouped by month, a cleaner sidebar and larger photos in the gallery. {}"
            "Finish with screenshots of the gallery at phone and laptop width, and write a summary for the owner "
            "that lists the open questions about invoices, photos and the sidebar.")
        self.assertFalse(self.offered(about_something_else.format("")))
        self.assertTrue(self.offered(about_something_else.format(
            "Then run the nightly import of supplier prices on a laptop, with no Redis queue there. ")))

    def test_a_pasted_error_is_offered_it(self):
        error = ("why does this happen\n"
                 "Error: REDIS_URL is not defined, set it before you run `npm run import`\n"
                 + "\n".join(f"    at step{n} (node_modules/lib{n}/dist/bundle{n}.js:{n}:13)" for n in range(30)))
        self.assertTrue(self.offered(error))


class QuotedLineTest(unittest.TestCase):
    """The title and goal can miss what the prompt is about, so an offer quotes the line that fits best."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        write_retro(Retro("prices1", "Add nightly supplier price imports", "~/p", "2026-10-13", ("imports", "redis"),
                          IMPORT_BODY), self.folder)
        write_unrelated_retros(self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def offer(self, prompt: str) -> str:
        return next(line for line in _context(run_hook(_payload(prompt), self.folder, {})).splitlines() if "nightly supplier" in line)

    def test_quotes_the_line_that_fits_the_prompt(self):
        self.assertIn(' From the note: "A comma as decimal sign made prices a hundred times too high. Check the number format of each '
                      'supplier." Tags: imports, redis. File: ', self.offer("supplier prices with a decimal comma come out too high"))
        self.assertIn('From the note: "The progress bar stayed at zero.', self.offer("the import's progress bar shows zero"))

    def test_quotes_nothing_when_the_offer_already_says_it(self):
        self.assertNotIn("From the note", self.offer("add a nightly import of supplier prices"))

    def test_an_everyday_word_is_no_reason_to_quote_a_line(self):
        self.assertNotIn("From the note", self.offer("start the nightly import of supplier prices"))

    def test_one_word_in_common_is_no_reason_to_quote_a_line(self):
        self.assertNotIn("From the note", self.offer("supplier prices on a laptop"))

    def test_a_line_that_covers_little_of_the_prompt_is_not_quoted(self):
        prompt = ("nightly supplier price imports: restart the queue, translate labels, resize thumbnails, export invoices, archive customers, "
                  "rotate logos")
        self.assertNotIn("From the note", self.offer(prompt))

    def test_a_line_that_fits_better_wins_over_an_earlier_one(self):
        body = "## Goal\nImport prices.\n\n## Dead ends\n- The comma was fine.\n- A decimal comma broke the parser.\n- A comma again."
        write_retro(Retro("prices1", "Add nightly supplier price imports", "~/p", "", (), body), self.folder)
        self.assertIn('From the note: "A decimal comma broke the parser."', self.offer("supplier prices with a decimal comma break the parser"))

    def test_a_long_line_that_fits_from_the_start_is_cut_at_the_end(self):
        body = "## Goal\nImport prices.\n\n## Dead ends\n- The decimal comma broke it. " + "The rest went well. " * 12 + "The parser too."
        write_retro(Retro("prices1", "Add nightly supplier price imports", "~/p", "", (), body), self.folder)
        self.assertIn('From the note: "The decimal comma broke it. The rest', self.offer("supplier prices with a decimal comma break the parser"))

    def test_a_long_line_keeps_the_part_that_fits(self):
        body = "## Goal\nImport prices.\n\n## Dead ends\n- " + "The first try went nowhere at all. " * 12 + "The decimal comma broke the parser."
        write_retro(Retro("prices1", "Add nightly supplier price imports", "~/p", "", (), body), self.folder)
        quote = self.offer("supplier prices with a decimal comma").split('From the note: "')[1].split('" File: ')[0]
        self.assertTrue(quote.endswith(" The decimal comma broke the parser."), quote)
        self.assertLessEqual(len(quote), MAX_LINE_CHARS)
        body = "## Goal\nImport prices.\n\n## Dead ends\n- The decimal comma broke " + "the parser and " * 40
        write_retro(Retro("prices1", "Add nightly supplier price imports", "~/p", "", (), body), self.folder)
        quote = self.offer("supplier prices with a decimal comma").split('From the note: "')[1].split('" File: ')[0]
        self.assertTrue(quote.startswith("The decimal comma broke the parser") and quote.endswith("…"))
        self.assertLessEqual(len(quote), MAX_LINE_CHARS + 1)


class ManyMatchesTest(unittest.TestCase):
    def test_offers_only_the_best_few(self):
        with tempfile.TemporaryDirectory() as tmp:
            for n in range(MAX_OFFERS + 3):
                write_retro(Retro(f"r{n}", f"Add nightly supplier price imports, part {n}", "~/p", "", ("imports",), IMPORT_BODY), Path(tmp))
            offers = _context(run_hook(_payload("add nightly supplier price imports"), Path(tmp), {})).splitlines()[1:]
        self.assertEqual(len(offers), MAX_OFFERS)


if __name__ == "__main__":
    unittest.main()
