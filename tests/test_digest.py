"""Long sessions: the digest has to leave steps out, and must keep the ones that teach something."""

import random
import re
import unittest

from retrobrief.digest import DEFAULT_MAX_CHARS as MAX
from retrobrief.digest import build_digest
from retrobrief.transcript import Event, Session

OMITTED = re.compile(r"^\[… (\d+) steps? omitted …\]$", re.MULTILINE)
KINDS = ("prompt", "summary", "say", "tool", "result")


def session(*events: Event) -> Session:
    return Session("s", "t", "", "", tuple(events))


def turn(number: int, steps: int = 12) -> list[Event]:
    """One request with its work: a call that fails, the words after it, more calls, and a report at the end."""
    work = []
    for step in range(steps):
        work += [Event("tool", f"Bash: npm run part-{number}-{step}"), Event("result", f"output {number}-{step} " + "x" * 500)]
    return [
        Event("prompt", f"Request {number}: change the order page."),
        Event("tool", f"Bash: failing-command-{number}"),
        Event("result", f"Error number {number}: column missing", is_error=True),
        Event("say", f"Cause {number}: the migration never ran."),
        *work,
        Event("say", f"Report {number}: done, the order page works."),
    ]


class LongSessionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events = [event for number in range(60) for event in turn(number)]  # 1,740 steps
        cls.digest = build_digest(session(*cls.events))

    def test_keeps_what_was_asked_reported_and_what_failed(self):
        for text in ("Request {}:", "Report {}:", "failing-command-{}\n", "Error number {}:", "Cause {}:"):
            found = sum(text.format(number) in self.digest + "\n" for number in range(60))
            self.assertEqual(found, 60, text)
        self.assertLessEqual(len(self.digest), MAX)

    def test_uses_the_room_there_is(self):
        self.assertGreater(len(self.digest), 0.9 * MAX)

    def test_keeps_the_order_and_counts_what_is_left_out(self):
        places = [self.digest.index(f"Request {number}:") for number in range(60)]
        self.assertEqual(places, sorted(places))
        kept = sum(line.startswith(("USER: ", "AGENT: ", "TOOL: ", "RESULT")) for line in self.digest.splitlines())
        self.assertEqual(kept + sum(int(n) for n in OMITTED.findall(self.digest)), len(self.events))
        self.assertIn(f"{kept} of its {len(self.events)} steps", self.digest.splitlines()[0])

    def test_a_session_that_fits_is_not_changed(self):
        self.assertEqual(
            build_digest(session(*turn(1, steps=1))),
            "USER: Request 1: change the order page.\nTOOL: Bash: failing-command-1\n"
            "RESULT (error): Error number 1: column missing\nAGENT: Cause 1: the migration never ran.\n"
            f"TOOL: Bash: npm run part-1-0\nRESULT: output 1-0 {'x' * 500}\nAGENT: Report 1: done, the order page works.",
        )

    def test_reports_keep_their_details(self):
        # The cause and the findings are often in the middle of a long report.
        def long_turn(number: int) -> list[Event]:
            *work, report = turn(number)
            details = f"Intro {number}. " + "word " * 180 + f"THE CAUSE {number}: the price list was empty. " + "word " * 180 + "Done."
            return [*work, Event("say", details)]

        for turns in (2, 30):  # a session that fits, and one that is too long, with room for its reports
            with self.subTest(turns=turns):
                digest = build_digest(session(*(event for number in range(turns) for event in long_turn(number))))
                self.assertEqual(sum(f"THE CAUSE {number}:" in digest for number in range(turns)), turns)

    def test_errors_keep_their_details(self):
        error = "Build failed. " + "at line 1 " * 50 + "CAUSE: the disk is full. " + "at line 2 " * 50
        digest = build_digest(session(*self.events[:900], Event("result", error, is_error=True), *self.events[900:]))
        self.assertIn("CAUSE: the disk is full", digest)

    def test_long_messages_get_shorter_before_any_is_left_out(self):
        events = [Event("prompt", f"Request {n}: " + "please " * 400) for n in range(100)]
        digest = build_digest(session(*events))
        self.assertEqual(sum(f"Request {n}:" in digest for n in range(100)), 100)
        self.assertLessEqual(len(digest), MAX)

    def test_with_too_many_messages_it_keeps_some_from_every_part(self):
        events = [Event("prompt", f"Request {n}: " + "please " * 40) for n in range(3000)]
        digest = build_digest(session(*events))
        kept = [int(n) for n in re.findall(r"Request (\d+):", digest)]
        self.assertLessEqual(len(digest), MAX)
        self.assertEqual((kept[0], kept[-1]), (0, 2999))
        self.assertLess(max(b - a for a, b in zip(kept, kept[1:])), 100)

    def test_the_same_error_counts_once(self):
        again = [Event("tool", "Bash: npm test"), Event("result", "Error: port in use " + "z" * 400, is_error=True)] * 400
        digest = build_digest(session(*turn(0), *again, *turn(1), *turn(2), *again, *turn(3)))
        for number in range(4):
            self.assertIn(f"Error number {number}:", digest)

    def test_finds_the_call_that_failed_among_parallel_calls(self):
        filler = [event for number in range(30) for event in turn(number)]
        parallel = [
            Event("tool", "Bash: the-one-that-failed", call="a"), Event("tool", "Bash: the-one-that-worked", call="b"),
            Event("result", "Permission denied", is_error=True, call="a"), Event("result", "fine", call="b"),
        ]
        digest = build_digest(session(*filler, *parallel, *filler))
        self.assertIn("TOOL: Bash: the-one-that-failed\n", digest)
        self.assertNotIn("the-one-that-worked", digest)

    def test_gives_the_last_recap_more_room(self):
        # Claude Code's recap after compacting covers everything before it, so the last one says the most.
        recap = "Start. " + "a " * 1200 + "THE LESSON " + "b " * 1200 + "End."
        digest = build_digest(session(*self.events[:900], Event("summary", recap), *self.events[900:]))
        self.assertIn("THE LESSON", digest)

    def test_new_steps_get_most_of_the_room_in_an_update(self):
        old = [Event(e.kind, "old " + e.text, e.is_error, time="2026-12-01T10:00:00.000Z") for e in self.events]
        new = [Event(e.kind, "new " + e.text, e.is_error, time="2026-12-02T10:00:00.000Z") for e in self.events]
        digest = build_digest(session(*old, *new), covered="2026-12-01T10:00:00.000Z")
        before, after = digest.split("The steps below are new.")
        self.assertGreater(len(after), 1.5 * len(before))
        self.assertGreater(len(before), 0.25 * MAX)
        self.assertNotIn("new Request", before)
        self.assertNotIn("old Request", after)
        self.assertEqual(sum(f"new Request {n}:" in after for n in range(60)), 60)
        self.assertLessEqual(len(digest), MAX)

    def test_never_goes_over_the_limit(self):
        chance = random.Random(7)
        for _ in range(60):
            size = chance.choice((5, 80, 700))
            events = [Event(chance.choice(KINDS), f"{n} " + "w" * int(chance.expovariate(1 / 300)), chance.random() < 0.2,
                            time=f"2026-12-01T10:00:{n:05d}") for n in range(size)]
            limit = chance.choice((1500, 6000, MAX))
            covered = chance.choice(("", f"2026-12-01T10:00:{size // 2:05d}"))
            digest = build_digest(session(*events), max_chars=limit, covered=covered)
            self.assertLessEqual(len(digest), limit)
            self.assertTrue(digest)


if __name__ == "__main__":
    unittest.main()
