import tempfile
import unittest
from pathlib import Path

from retrobrief.retro import Retro, write_retro
from retrobrief.search import MAX_PARTS, EVERYDAY_WORDS, STOP_WORDS, match_prompt, prompt_parts, search, stem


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

    def test_search_still_finds_everyday_words_but_a_prompt_needs_more(self):
        self.assertEqual([r.retro.session_id for r in search("fix", self.folder)], ["a1"])
        self.assertFalse(any(r.enough_in_common for r in match_prompt("fix it", self.folder)))

    def test_two_topic_words_are_enough_when_one_is_in_the_title(self):
        best = match_prompt("the login header is wrong", self.folder)[0]
        self.assertEqual((best.retro.session_id, best.enough_in_common), ("a1", True))

    def test_two_topic_words_from_the_body_are_not_enough(self):
        self.assertFalse(match_prompt("which token header", self.folder)[0].enough_in_common)

    def _enough(self, prompt: str) -> bool:
        body = "The port is listed in SETUP.md. Work in a worktree. Check the token header."
        write_retro(_retro("k1", "Add login reminders", ("auth",), body), self.folder)
        return any(m.enough_in_common for m in match_prompt(prompt, self.folder) if m.retro.session_id == "k1")

    def test_file_endings_are_not_something_in_common(self):
        self.assertFalse(self._enough("Read docs/INSTALL.md, STYLE.md and CHANGES.md first"))

    def test_one_word_typed_in_several_names_counts_once(self):
        self.assertFalse(self._enough("compare worktree-one, worktree-two and worktree-three"))

    def test_the_first_verb_of_a_title_is_not_something_in_common(self):
        self.assertFalse(self._enough("add a token header"))
        self.assertTrue(self._enough("port reminders in the header"))

    def test_a_long_prompt_is_split_and_a_huge_one_is_capped(self):
        self.assertEqual(len(prompt_parts("fix the login test")), 1)
        self.assertGreater(len(prompt_parts(". ".join(f"alpha{n} beta{n} gamma{n}" for n in range(20)))), 1)
        self.assertLessEqual(len(prompt_parts("\n".join(f"line{n} of{n} a{n} log{n}" for n in range(9000)))), MAX_PARTS)

    def test_everyday_words_are_not_also_filler_words(self):
        self.assertEqual(EVERYDAY_WORDS & STOP_WORDS, set())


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
