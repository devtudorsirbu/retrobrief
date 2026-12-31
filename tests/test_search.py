import tempfile
import unittest
from pathlib import Path

from retrobrief.retro import Retro, write_retro
from retrobrief.search import (
    COMMON_MIN_RETROS, EVERYDAY_WORDS, MAX_PARTS, STOP_WORDS, match_prompt, prompt_parts, search, stem,
)


def _retro(session_id: str, title: str, tags: tuple[str, ...], body: str) -> Retro:
    return Retro(session_id, title, "/work", "2026-12-01", tags, body)


class SearchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        write_retro(_retro("a1", "Fix login test", ("testing", "auth"), "Renamed token header broke login."), self.folder)
        write_retro(_retro("b2", "Set up Stripe webhooks", ("payments",), "Verify the webhook signature."), self.folder)
        write_retro(_retro("c3", "Deploy to Fly", ("deploy",), "Login to fly first, then deploy."), self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ranks_title_and_tag_matches_first(self):
        results = search("login auth", self.folder)
        self.assertEqual([r.retro.session_id for r in results], ["a1", "c3"])

    def test_returns_nothing_for_unknown_words(self):
        self.assertEqual(search("kubernetes", self.folder), [])

    def test_ignores_case_and_punctuation(self):
        self.assertEqual(search("STRIPE!", self.folder)[0].retro.session_id, "b2")

    def test_limits_the_number_of_results(self):
        self.assertEqual(len(search("login", self.folder, limit=1)), 1)

    def test_handles_a_missing_folder(self):
        self.assertEqual(search("login", self.folder / "nope"), [])


    def test_skips_files_that_are_not_retros(self):
        (self.folder / "README.md").write_text("just notes, mentioning stripe")
        self.assertEqual(search("stripe", self.folder)[0].retro.session_id, "b2")

    def test_matches_non_ascii_words(self):
        write_retro(_retro("d4", "Configurar impressão", ("impressão",), "Impressora sem tinta."), self.folder)
        self.assertEqual(search("impressão", self.folder)[0].retro.session_id, "d4")


    def test_filler_words_alone_match_nothing(self):
        self.assertEqual(search("what is the and for from to of you please", self.folder), [])

    def test_other_forms_of_filler_words_match_nothing(self):
        write_retro(_retro("h8", "Use the wanted needs", ("misc",), "It uses what it wanted and needs."), self.folder)
        self.assertEqual(search("uses wanted needs", self.folder), [])

    def test_words_that_stem_like_filler_words_still_count(self):
        # "theme" and "notes" stem to "them" and "not", which are filler words.
        write_retro(_retro("j1", "Add a dark theme", ("ui",), "Wrote the release notes too."), self.folder)
        self.assertEqual([r.retro.session_id for r in search("theme", self.folder)], ["j1"])
        self.assertEqual([r.retro.session_id for r in search("notes", self.folder)], ["j1"])

    def test_filler_words_do_not_add_to_a_real_match(self):
        plain = search("stripe", self.folder)[0].score
        padded = search("please tell me about the stripe and the", self.folder)[0].score
        self.assertAlmostEqual(plain, padded)

    def test_single_letters_match_nothing(self):
        # "let's" and "don't" split into "let" + "s" and "don" + "t"; the stray letters carry no topic.
        write_retro(_retro("e5", "Retry a flaky job", ("ci",), "It's flaky, so don't retry it blindly."), self.folder)
        self.assertEqual(search("s t", self.folder), [])

    def test_claude_and_code_alone_match_nothing(self):
        # Almost every retro of a Claude Code session mentions Claude Code, so these words carry no topic.
        write_retro(_retro("f6", "Install a Claude Code skill", ("claude-code", "skills"), "Clone it into ~/.claude/skills."),
                    self.folder)
        self.assertEqual(search("claude code", self.folder), [])
        self.assertEqual(search("install a claude code skill", self.folder)[0].retro.session_id, "f6")

    def test_matches_other_forms_of_a_word(self):
        write_retro(_retro("g7", "Fixed failing login tests after merging", ("ci",), "The tests failed after merging."),
                    self.folder)
        self.assertEqual(search("the export test fails after a merge", self.folder)[0].retro.session_id, "g7")


class MatchPromptTest(unittest.TestCase):
    """match_prompt decides what to brief on; search answers what the person looks up."""

    setUp, tearDown = SearchTest.setUp, SearchTest.tearDown

    def matched(self, prompt: str) -> list[str]:
        return [m.retro.session_id for m in match_prompt(prompt, self.folder)]

    def test_search_finds_everyday_words_but_a_prompt_needs_a_topic_word(self):
        self.assertEqual([r.retro.session_id for r in search("fix", self.folder)], ["a1"])
        self.assertEqual(self.matched("fix it"), [])
        self.assertEqual(self.matched("fix the login"), ["a1", "c3"])

    def test_words_that_only_join_others_are_not_something_in_common(self):
        write_retro(_retro("k1", "Add reminders", (), "It didn't stop, everyone always got two, without a way out."), self.folder)
        self.assertEqual(self.matched("why doesn't everyone always see it without a login?"), ["a1", "c3"])
        self.assertEqual(self.matched("it didn't work without that, whatever I try"), [])

    def test_space_is_a_topic(self):
        write_retro(_retro("k1", "Clear space on the build server", (), "Remove old images."), self.folder)
        self.assertEqual(self.matched("it ran out of space again, what is safe to remove?"), ["k1"])

    def test_file_endings_are_not_something_in_common(self):
        write_retro(_retro("k1", "Add reminders", (), "The port is listed in SETUP.md."), self.folder)
        self.assertEqual(self.matched("Read docs/INSTALL.md, STYLE.md and CHANGES.md first"), [])

    def test_a_retro_that_covers_more_of_the_prompt_is_stronger(self):
        both, one = match_prompt("login header", self.folder)
        self.assertEqual((both.retro.session_id, one.retro.session_id), ("a1", "c3"))
        self.assertGreater(both.strength, one.strength)
        self.assertLessEqual(both.strength, 1)

    def test_a_long_prompt_is_split_and_a_huge_one_is_capped(self):
        self.assertEqual(len(prompt_parts("fix the login test")), 1)
        self.assertGreater(len(prompt_parts(". ".join(f"alpha{n} beta{n} gamma{n}" for n in range(20)))), 1)
        self.assertLessEqual(len(prompt_parts("\n".join(f"line{n} of{n} a{n} log{n}" for n in range(9000)))), MAX_PARTS)

    def test_everyday_words_are_not_also_filler_words(self):
        self.assertEqual(EVERYDAY_WORDS & STOP_WORDS, set())


class OrderTest(unittest.TestCase):
    """Only a few matches are offered, so the retro about a topic must come before ones that mention it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, session_id: str, title: str, body: str) -> None:
        write_retro(_retro(session_id, title, (), body), self.folder)

    def first(self, prompt: str) -> str:
        return match_prompt(prompt, self.folder)[0].retro.session_id

    def test_the_retro_about_the_topic_beats_passing_mentions(self):
        # The file names of the others sort first, so a tie would hide "z9".
        for n, title in enumerate(("Send the weekly emails again", "Move recipes into the menu", "Shrink the photos")):
            self.add(f"a{n}", title, f"## Goal\n{title}.\n\n## Outcome\nWorked. The checkout page links to it.")
        self.add("z9", "Regroup the order cards", "## Goal\nRegroup the cards on the checkout page.\n\n## Outcome\n"
                 "Worked. The checkout has two columns, and all checkout cards share one component.")
        self.assertEqual(self.first("I want to improve the checkout"), "z9")

    def test_an_everyday_word_does_not_lift_a_passing_mention(self):
        for n in range(12):
            self.add(f"f{n:02d}", f"Work on topic{n}", f"## Goal\nWork on topic{n}.")
        for n in range(3):
            self.add(f"m{n}", f"Work on item{n}", f"## Goal\nWork on item{n}, which the checkout page links to.")
        self.add("a0", "Click through the shop", "## Goal\nClick every page.\n\n## Outcome\nThe checkout looks better now.")
        self.add("z9", "Regroup the checkout cards", "## Goal\nRegroup the cards on the checkout page.")
        self.assertEqual(self.first("I want to make the checkout better"), "z9")


    LONG = ("Some work is still open since the review of last Tuesday. Branch perf/cache-supplier-lookup with migration 0207 waits for "
            "approval, next to chore/prune-old-tokens and docs/handover-checklist, rebased on the staging snapshot. Merge them one by one, "
            "regenerate the types, restart the preview, compare the bundle numbers with the previous deploy, then write the outcome, "
            "the duration and the memory peak in the changelog. {}")

    def test_a_part_that_names_the_retros_topic_beats_a_short_part_that_fits_fully(self):
        for n, title in enumerate(("Rework the gallery page", "Gallery page captions", "Photo upload on the gallery page")):
            self.add(f"a{n}", title, f"## Goal\n{title}.")
        self.add("z9", "Speed up the price import", "## Goal\nCache the supplier lookup.\n\n## Outcome\nMigration 0207 waits on a branch since Tuesday.")
        prompt = self.LONG.format("Then the gallery page.")
        self.assertEqual(len(prompt_parts(prompt)[-1]), 2)  # "gallery" and "page" are a part of their own
        self.assertEqual(self.first(prompt), "z9")
        self.assertIn("0207", match_prompt(prompt, self.folder)[0].words)  # from the part that says most, not the first that fits
        self.assertEqual(self.first("Then the gallery page."), "a0")

    def test_the_line_that_says_what_the_task_is_beats_chance_words_in_a_long_part(self):
        self.add("a0", "Move the shop to another host", "## Goal\nMove the shop.\n\n## Steps\nRegenerated the types, restarted the preview, "
                 "compared bundle, duration and memory, and wrote the changelog.")
        self.add("z9", "Harden the invitation form", "## Goal\nHarden the invitation form against spam.")
        self.assertEqual(self.first("Harden the invitation form.\n" + self.LONG.format("")), "z9")

    def test_the_strength_still_comes_from_the_best_part(self):
        self.add("a0", "Rework the gallery page", "## Goal\nRework the gallery page.")
        short, long = (match_prompt(prompt, self.folder)[0].strength for prompt in ("the gallery page", self.LONG.format("Then the gallery page.")))
        self.assertAlmostEqual(short, long)


class CommonWordsTest(unittest.TestCase):
    """In a big library, a word that many retros use names the project, not a topic."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        body = "## Goal\nRemove an old worktree that held a stale lockfile."
        write_retro(_retro("w0", "Clean up an old worktree", ("git",), body), self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def library_of(self, size: int) -> None:
        """The worktree retro and size - 1 others, of which a third also work in a worktree."""
        for n in range(size - 1):
            where = " in a worktree" if n % 3 == 0 else ""
            write_retro(_retro(f"z{n:02d}", f"Work on topic{n}", (), f"## Goal\nWork on topic{n}{where}."), self.folder)

    def matched(self, prompt: str) -> list[str]:
        return [m.retro.session_id for m in match_prompt(prompt, self.folder)]

    def test_a_word_in_many_retros_is_not_enough_in_a_big_library(self):
        self.library_of(COMMON_MIN_RETROS)
        self.assertEqual(self.matched("remove the old worktree"), [])

    def test_it_still_counts_in_a_small_library(self):
        self.library_of(COMMON_MIN_RETROS - 1)
        self.assertEqual(self.matched("remove the old worktree")[0], "w0")

    def test_a_real_topic_word_next_to_it_still_matches(self):
        self.library_of(COMMON_MIN_RETROS)
        self.assertEqual(self.matched("remove the worktree with the stale lockfile"), ["w0"])


class StemTest(unittest.TestCase):
    def test_joins_common_word_forms(self):
        groups = [
            ("test", "tests", "testing", "tested"),
            ("fail", "fails", "failed", "failing"),
            ("merge", "merges", "merged", "merging"),
            ("fix", "fixes", "fixed", "fixing"),
            ("query", "queries"),
            ("run", "running"),
            ("stop", "stopped"),
            ("cache", "cached", "caching"),
            ("issue", "issues"),
            ("speed", "speeds"),
            ("menu", "menus"),
            ("process", "processes"),
            ("add", "adds", "added", "adding"),
            ("retry", "retries", "retried"),
            ("copy", "copies", "copied"),
        ]
        for group in groups:
            with self.subTest(group=group):
                self.assertEqual({stem(word) for word in group}, {stem(group[0])})

    def test_leaves_short_and_unrelated_words_apart(self):
        self.assertEqual(stem("bus"), "bus")
        self.assertEqual(stem("class"), "class")
        self.assertEqual(stem("settings"), stem("setting"))
        self.assertNotEqual(stem("settings"), stem("set"))
        self.assertNotEqual(stem("deploy"), stem("deployment"))  # only plain inflections are joined


if __name__ == "__main__":
    unittest.main()
