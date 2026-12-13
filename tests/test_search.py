import tempfile
import unittest
from pathlib import Path

from retrobrief.retro import Retro, write_retro
from retrobrief.search import search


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


if __name__ == "__main__":
    unittest.main()
