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


if __name__ == "__main__":
    unittest.main()
