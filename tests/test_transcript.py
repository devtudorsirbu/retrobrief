import json
import tempfile
import unittest
from pathlib import Path

from retrobrief.transcript import load_session

FIXTURE = Path(__file__).parent / "fixtures" / "abc123.jsonl"


class LoadSessionTest(unittest.TestCase):
    def setUp(self):
        self.session = load_session(FIXTURE)

    def test_reads_session_metadata(self):
        self.assertEqual(self.session.id, "abc123")
        self.assertEqual(self.session.title, "Fix login test")
        self.assertEqual(self.session.cwd, "/work/app")
        self.assertEqual(self.session.started, "2026-12-01T10:00:00.000Z")

    def test_keeps_prompts_replies_tools_and_results_in_order(self):
        kinds = [e.kind for e in self.session.events]
        self.assertEqual(kinds, ["prompt", "say", "tool", "result", "tool", "result", "say"])

    def test_skips_thinking_meta_and_sidechain_records(self):
        text = " ".join(e.text for e in self.session.events)
        self.assertNotIn("secret internal reasoning", text)
        self.assertNotIn("meta stuff", text)
        self.assertNotIn("Sidechain chatter", text)

    def test_summarizes_tool_calls(self):
        bash, edit = [e for e in self.session.events if e.kind == "tool"]
        self.assertEqual(bash.text, "Bash: npm test -- login")
        self.assertEqual(edit.text, "Edit: /work/app/src/auth.js")

    def test_marks_failed_tool_results(self):
        first, second = [e for e in self.session.events if e.kind == "result"]
        self.assertTrue(first.is_error)
        self.assertFalse(second.is_error)
        self.assertEqual(second.text, "File updated")

    def test_counts_unreadable_lines(self):
        self.assertEqual(self.session.bad_lines, 1)

    def test_title_skips_injected_tag_blocks(self):
        lines = FIXTURE.read_text().splitlines()[1:]
        injected = '{"type":"user","message":{"role":"user","content":"<browser_instruction>do things</browser_instruction>"},"sessionId":"abc123","isSidechain":false}'
        tmp = Path(__file__).parent / "fixtures" / "injected.jsonl"
        tmp.write_text("\n".join([injected, *lines]))
        try:
            self.assertEqual(load_session(tmp).title, "The login test fails after the merge. Fix it.")
        finally:
            tmp.unlink()

    def test_title_skips_the_browser_instructions(self):
        intro = "# Claude in Chrome browser automation You have access to browser automation tools"
        records = [{"type": "custom-title", "customTitle": intro + "…"},
                   {"type": "user", "message": {"role": "user", "content": intro}},
                   {"type": "user", "message": {"role": "user", "content": "Fix the signup page."}}]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chrome.jsonl"
            path.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
            self.assertEqual(load_session(path).title, "Fix the signup page.")

    def test_takes_the_best_title_there_is(self):
        def own(title): return {"type": "custom-title", "customTitle": title, "sessionId": "s"}
        def made(title): return {"type": "ai-title", "aiTitle": title, "sessionId": "s"}

        for lines, title in (
            ([own("My cart work"), made("Cart total fix")], "My cart work"),  # the person's title, whichever comes last
            ([made("Cart total fix"), own("My cart work"), made("Cart total fix")], "My cart work"),
            ([made("Cart total fix")], "Cart total fix"),
            ([made("Cart"), made("Cart total fix")], "Cart total fix"),
            ([own("<browser_instruction>"), made("Cart total fix")], "Cart total fix"),
            ([own(""), made("  "), made(None), {"type": "ai-title"}], "can we do this?"),
            ([made("# Claude in Chrome browser automation…")], "can we do this?"),
        ):
            with self.subTest(lines=lines), tempfile.TemporaryDirectory() as folder:
                records = [*lines[:1], {"type": "user", "message": {"role": "user", "content": "can we do this?"}}, *lines[1:]]
                path = Path(folder) / "titles.jsonl"
                path.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
                self.assertEqual(load_session(path).title, title)

    def test_title_of_a_session_that_starts_with_a_paste(self):
        def paste(text: str, end: str = "</pasted_content>") -> str:
            return f'<pasted_content id="a1b2">\n{text}\n{end}'

        long_line = "The order page " + "is slow " * 20
        for first, title in (
            (paste("⏺ The cart total is wrong.\n\n1. Add two items."), "The cart total is wrong."),
            (paste("```\nTypeError: total is undefined\n```"), "TypeError: total is undefined"),
            (paste("## Plan\nMove the button."), "Plan"),
            (paste("The cart total is wrong.", '</pasted_content id="a1b2">'), "The cart total is wrong."),
            (paste("Some long log") + "\n\nWhy is this slow?", "Why is this slow?"),  # the person's own words say more
            ("Why is this slow?\n" + paste("Some long log"), "Why is this slow?"),
            (paste("One") + "\n" + paste("Two"), "One"),
            (paste(long_line), long_line[:79] + "…"),
            (paste("<html><body>Hi</body></html>"), "Second message."),
            (paste("---"), "Second message."),
            ("<command-name>/clear</command-name>", "Second message."),
        ):
            with self.subTest(first=first[:60]), tempfile.TemporaryDirectory() as folder:
                records = [{"type": "user", "message": {"role": "user", "content": text}} for text in (first, "Second message.")]
                path = Path(folder) / "paste.jsonl"
                path.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
                self.assertEqual(load_session(path).title, title)

    def test_falls_back_to_first_prompt_when_no_title(self):
        lines = FIXTURE.read_text().splitlines()[1:]
        path = Path(self.id()).with_suffix(".jsonl").name
        tmp = Path(__file__).parent / "fixtures" / path
        tmp.write_text("\n".join(lines))
        try:
            self.assertEqual(load_session(tmp).title, "The login test fails after the merge. Fix it.")
        finally:
            tmp.unlink()


class BrokenTranscriptTest(unittest.TestCase):
    def _load(self, name: str, data: bytes):
        path = Path(__file__).parent / "fixtures" / name
        path.write_bytes(data)
        self.addCleanup(path.unlink)
        return load_session(path)

    def test_survives_null_messages_and_text(self):
        data = (
            b'{"type":"user","message":null,"sessionId":"x"}\n'
            b'{"type":"assistant","message":{"content":[{"type":"text","text":null}]},"sessionId":"x"}\n'
            b'{"type":"user","message":{"content":"hello"},"sessionId":"x"}\n'
        )
        session = self._load("nulls.jsonl", data)
        self.assertEqual([e.text for e in session.events], ["hello"])

    def test_survives_invalid_utf8(self):
        session = self._load("badbytes.jsonl", b'{"type":"user","message":{"content":"caf\xe9"}}\n')
        self.assertEqual(len(session.events), 1)

    def test_uses_the_file_name_as_the_session_id(self):
        session = self._load("realid.jsonl", b'{"type":"user","message":{"content":"hi"},"sessionId":"../../evil"}\n')
        self.assertEqual(session.id, "realid")


def _user_line(content, **extra) -> str:
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}, **extra})


class InjectedTextTest(unittest.TestCase):
    """Claude Code adds its own text to the user's turn. The model must not read it as the person's words."""

    def _load(self, *lines: str):
        path = Path(__file__).parent / "fixtures" / f"{self.id().rsplit('.', 1)[-1]}.jsonl"
        path.write_text("\n".join(lines))
        self.addCleanup(path.unlink)
        return load_session(path)

    def test_drops_prompts_that_are_only_injected_text(self):
        session = self._load(
            _user_line("<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n</task-notification>"),
            _user_line("<system-reminder>\nThe session is idle.\n</system-reminder>"),
            _user_line("<side-sessions-event>\nNotes from linked sessions.\n</side-sessions-event>"),
            _user_line([{"type": "text", "text": "<local-command-stdout>Set model to opus</local-command-stdout>"}]),
            _user_line("Fix the flaky upload test"),
        )
        self.assertEqual([(e.kind, e.text) for e in session.events], [("prompt", "Fix the flaky upload test")])

    def test_joins_the_files_of_one_session(self):
        def record(uuid: str, time: str, text: str) -> str:
            return json.dumps({"type": "user", "uuid": uuid, "timestamp": time, "message": {"role": "user", "content": text}})

        first, late, second, third = (
            record("1", "2026-12-01T10:00:01Z", "one"), record("2", "2026-12-01T10:00:00Z", "written late"),
            record("3", "2026-12-01T10:00:03Z", "two"), record("4", "2026-12-01T10:00:04Z", "three"),
        )
        copy = record("9", "2026-12-01T10:00:03Z", "two")  # the same step under a new id
        with tempfile.TemporaryDirectory() as tmp:
            for name, files in {
                "parts": ([first, late], [second, third]), "overlap": ([first, late, second], [second, third]),
                "newer part first": ([second, third], [first, late]), "new ids": ([first, late, second], [copy, third]),
            }.items():
                with self.subTest(name):
                    paths = [Path(tmp) / f"{n}.jsonl" for n in range(2)]
                    for path, lines in zip(paths, files):
                        path.write_text("\n".join(lines))
                    self.assertEqual([e.text for e in load_session(*paths).events], ["one", "written late", "two", "three"])

    def test_keeps_the_persons_text_after_injected_text(self):
        session = self._load(_user_line("<system-reminder>\nBackground notes.\n</system-reminder>\nRename the export button"))
        self.assertEqual([e.text for e in session.events], ["Rename the export button"])
        self.assertEqual(session.title, "Rename the export button")

    def test_keeps_commands_the_person_ran(self):
        session = self._load(
            _user_line("<bash-input>npm test</bash-input>"),
            _user_line("<command-message>review</command-message>\n<command-name>/review</command-name>"),
        )
        self.assertEqual(len(session.events), 2)
        self.assertTrue(all(e.kind == "prompt" for e in session.events))

    def test_marks_a_compaction_summary_as_a_summary(self):
        session = self._load(
            _user_line("This session is being continued from a previous conversation. Summary: fixed the API.",
                       isCompactSummary=True),
            _user_line("Now add the docs page"),
        )
        self.assertEqual([e.kind for e in session.events], ["summary", "prompt"])
        self.assertEqual(session.title, "Now add the docs page")


class FinishedAnswerTest(unittest.TestCase):
    def test_knows_which_answers_are_finished(self):
        def said(text: str, reason) -> dict:
            return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}], "stop_reason": reason}}

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "s1.jsonl"
            path.write_text("\n".join(map(json.dumps, (said("Looking.", "tool_use"), said("Done.", "end_turn"), said("Hm.", None)))))
            self.assertEqual([event.ends_turn for event in load_session(path).events], [False, True, False])


class PersonsMessagesTest(unittest.TestCase):
    """Every message of the person starts a new turn, so none may be missed, whatever its form."""

    PICTURE = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "aaaa"}}

    def events(self, *records: dict) -> list[tuple[str, str]]:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "s1.jsonl"
            path.write_text("\n".join(json.dumps(record) for record in records))
            self.session = load_session(path)
        return [(event.kind, event.text) for event in self.session.events]

    @staticmethod
    def queued(prompt, **extra) -> dict:
        attachment = {"type": "queued_command", "prompt": prompt, "commandMode": "prompt", **extra}
        return {"type": "attachment", "attachment": attachment, "timestamp": "2026-12-01T10:00:00.000Z"}

    def test_a_message_with_only_a_picture_is_a_message(self):
        for text in ([], [{"type": "text", "text": ""}]):
            with self.subTest(text=text):
                picture = {"type": "user", "message": {"role": "user", "content": [self.PICTURE, *text]}}
                asked = {"type": "user", "message": {"role": "user", "content": "Fix the cart."}}
                self.assertEqual(self.events(picture, asked), [("prompt", "[picture]"), ("prompt", "Fix the cart.")])
                self.assertEqual(self.session.title, "Fix the cart.")

    def test_a_message_with_a_picture_and_text_keeps_the_text(self):
        content = [self.PICTURE, {"type": "text", "text": "The cart is empty."}]
        self.assertEqual(self.events({"type": "user", "message": {"content": content}}), [("prompt", "The cart is empty.")])

    def test_a_picture_in_the_output_of_a_tool_is_not_a_message(self):
        result = {"type": "tool_result", "tool_use_id": "t1", "content": [self.PICTURE]}
        self.assertEqual(self.events({"type": "user", "message": {"content": [result]}}), [("result", "")])
        self.assertEqual(self.events({"type": "user", "message": {"content": [result, self.PICTURE]}}), [("result", "")])

    def test_reads_messages_typed_while_the_agent_was_working(self):
        records = (self.queued("Use the blue one."), self.queued([self.PICTURE, {"type": "text", "text": ""}]))
        self.assertEqual(self.events(*records), [("prompt", "Use the blue one."), ("prompt", "[picture]")])
        self.assertEqual(self.session.events[0].time, "2026-12-01T10:00:00.000Z")

    def test_notices_from_the_tool_are_not_messages(self):
        notice = "<task-notification>\n<task-id>1</task-id>\n</task-notification>"
        self.assertEqual(self.events(
            self.queued(notice, commandMode="task-notification"), self.queued(notice),
            self.queued("From another agent.", origin={"kind": "peer"}),
            {"type": "attachment", "attachment": {"type": "task_reminder", "content": "Use the task list."}},
            {"type": "attachment", "attachment": None}, self.queued(None),
        ), [])


if __name__ == "__main__":
    unittest.main()
