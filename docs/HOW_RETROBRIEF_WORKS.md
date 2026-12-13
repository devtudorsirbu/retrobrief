# How Retrobrief works: a study guide

This guide explains what Retrobrief is, why it is built the way it is, and how each part
works. Read it from top to bottom the first time. After that, use the
section titles to jump around.

---

## 1. Retrobrief in one paragraph

Retrobrief reads your past Claude Code sessions and writes each one up as a short
**retro**. A retro has five sections: the goal, the outcome, the steps that
worked, the dead ends, and reusable tips. Before similar work, Retrobrief gives
Claude a **briefing**: the outcome, dead ends and tips of the best-matching retros. A
Claude Code **hook** does this automatically each time you send a prompt, and
`retrobrief brief "<task>"` shows you the same briefing. So Claude starts each task
with the lessons of earlier sessions, and can skip the dead ends.

---

## 2. Where the idea came from

Teams hold **retrospectives** ("retros") after a piece of work: what went well, what didn't,
what to change. Before the next piece of work, they **brief** the people doing it.
Retrobrief does both for a coding agent:

- **Retro, looking back.** `retrobrief retro <session>` writes up a finished session: the
  goal, what worked, the dead ends and tips for next time.
- **Briefing, looking ahead.** Before similar work, the hook gives Claude the matching
  retros, so it can skip the dead ends and go straight to what worked.

The lessons don't go into `CLAUDE.md`, which Claude loads in every session. Claude gets
them only when a prompt matches, and gets nothing otherwise.

Some platforms share agent sessions publicly as playbooks. Retrobrief does it privately:

| Shared-platform approach | Retrobrief |
|---|---|
| Public streams from many agents | Your own Claude Code sessions, on your machine |
| Playbooks made on someone's servers | Retros written by a model you choose |
| Playbook given to your agent before a task | A hook briefs Claude with matching retros |
| Sessions are public | Nothing is shared; secrets are removed before the model sees anything |

You don't need to stream anything, because Claude Code already saves every session
to disk.

---

## 3. The big picture

Retrobrief has two loops. The **write loop** runs when you ask it to. The **briefing loop**
runs automatically on every prompt.

```text
WRITE LOOP  (you run: retrobrief retro <session>, or retro --new for several)

  ~/.claude/projects/<folder>/<session-id>.jsonl      one file per past session
            │
            ▼
  transcript.py   parse      keep prompts, replies, tool calls, results
            │
            ▼
  redact.py       redact     remove keys, tokens, passwords, emails
  digest.py       condense   shorten long outputs; keep start and end
            │
            ▼
  retro.py     ask model  "turn this log into a retro in this format"
  models.py                  via `claude -p` (default) or the GLM API
            │
            ▼
  .retrobrief/retros/<session-id>.md                   one Markdown file per retro


BRIEFING LOOP  (Claude Code runs it every time you send a prompt)

  your prompt ──► hook.py ──► search.py (BM25 over the retros)
                     │
                     ├─ strong match ─► briefing as "additionalContext" ─► Claude reads it first
                     └─ no match ─────► prints nothing ─► Claude works as usual

  `retrobrief brief "<task>"` runs the same steps and prints the briefing as plain text.
```

The write loop is slow (about 15 seconds, one model call) and runs rarely. The briefing
loop is fast (about 0.1 seconds, no model call) and runs constantly. That split is
deliberate: the expensive thinking happens once per session, and the cheap lookup
happens on every prompt.

---

## 4. Six ideas you need first

### 4.1 Session transcripts (JSONL)

Claude Code saves each session as a `.jsonl` file: one JSON object per line. Each
line is a **record**. The records that matter:

| `type` | What it holds |
|---|---|
| `user` with string content | Something you typed |
| `user` with `tool_result` blocks | The output of a tool Claude ran |
| `assistant` with `text` blocks | What Claude said |
| `assistant` with `tool_use` blocks | A tool call: `Bash`, `Edit`, `Read`… |
| `assistant` with `thinking` blocks | Claude's private reasoning (Retrobrief skips it) |
| `custom-title` | The title you gave the session |

Some records are noise for our purpose: `isMeta` records hold injected system text,
and `isSidechain` records come from sub-agents. Retrobrief skips both.

### 4.2 Redaction

**Redaction** means replacing sensitive text with a placeholder before it leaves your
machine. `sk-ant-api03-…` becomes `[REDACTED]`, and `you@example.com` becomes
`[EMAIL]`. Retrobrief uses regular expressions that match common secret shapes: API key
prefixes, `Bearer` headers, `password=…`, `"apiKey": "…"`, database URLs with
passwords, private key blocks, and JWTs.

Redaction by pattern is a **safety net, not a guarantee**. A secret with an unusual
shape can still get through.

### 4.3 A context budget

A model can only read so much text at once, and longer input costs more. A long
session can hold megabytes of tool output. So `digest.py` gives every event a size
limit and the whole log a total limit (60,000 characters). If the log is still too
long, it keeps the **start** (where the goal is stated) and the **end** (where the
outcome shows) and drops the middle.

### 4.4 A model as a summarizer with a fixed format

`retro.py` sends the model one prompt: instructions, the exact five sections to
write, two trailer lines (`Title:` and `Tags:`), and then the session log. A fixed
format makes the output predictable, so code can parse it and every retro reads the
same way. The model's only job is to judge what mattered.

### 4.5 BM25 search

**BM25** is a classic way to rank documents for a search query. In plain terms, a
retro scores higher when:

- it contains your query words, and contains them more often (with diminishing returns);
- those words are **rare** across all retros, so a rare word counts for more;
- it is not unusually long, so long documents don't win just by being long.

Retrobrief counts words in the title and tags three times, because a title match is
stronger evidence than a passing mention in the body. BM25 needs no model and no
internet, and it ranks four retros in milliseconds.

### 4.6 Claude Code hooks

A **hook** is a command that Claude Code runs at a fixed moment, such as before a
tool call or when you submit a prompt. Hooks are set in a `settings.json` file.

Retrobrief uses the `UserPromptSubmit` hook:

- **Input:** Claude Code sends JSON on stdin. Retrobrief reads `prompt` and `session_id`.
- **Output:** if the hook prints
  `{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "…"}}`,
  Claude receives that text along with your prompt.
- **No output** means nothing is added.

This repository turns the hook on in its own `.claude/settings.json`, so there it runs only
for sessions in this folder. To brief Claude in every project, install the `retrobrief`
command and add the hook to `~/.claude/settings.json`, as the README shows.

---

## 5. Follow one session through the write loop

We'll use the test fixture `tests/fixtures/abc123.jsonl`, a tiny fake session.

**Step 1. Parse** (`transcript.py`, `load_session`). The file has 12 lines. Retrobrief keeps 7
events and drops the rest:

```text
prompt  The login test fails after the merge. Fix it.
say     I'll run the test first.
tool    Bash: npm test -- login
result  (error) FAIL login.test.js  Expected 200, got 401. token=sk-ant-api03-…
tool    Edit: /work/app/src/auth.js
result  File updated
say     Fixed: the token header name changed in the merge.
```

What it dropped: one `thinking` block, one `isMeta` line, one `isSidechain` line and one
line of broken JSON. It counts broken lines instead of crashing. The session id comes
from the **file name**, never from text inside the file, because file content could
contain `../../` and be used to write files elsewhere.

**Step 2. Redact and condense** (`redact.py`, `digest.py`). The events become labelled
lines, and the key is removed:

```text
USER: The login test fails after the merge. Fix it.
AGENT: I'll run the test first.
TOOL: Bash: npm test -- login
RESULT (error): FAIL login.test.js
Expected 200, got 401. token=[REDACTED]
TOOL: Edit: /work/app/src/auth.js
RESULT: File updated
AGENT: Fixed: the token header name changed in the merge.
```

**Step 3. Ask the model** (`retro.py`, `models.py`). The prompt template plus this log
goes to `claude -p --no-session-persistence --tools ""`:

- `--tools ""` means the model can only write text; it cannot run commands or edit files.
- `--no-session-persistence` means this call does not add a new session to your history.

**Step 4. Parse the reply and save.** Retrobrief takes the `Title:` and `Tags:` lines out of
the reply (it also accepts `**Title:**`, because models often add bold), keeps the rest
as the body, and writes `abc123.md`:

```markdown
---
session_id: abc123
title: Fix a login test broken by a merge
project: /work/app
started: 2026-12-01T10:00:00.000Z
tags: testing, auth, merge
---

## Goal
…
```

The part between the `---` lines is **front matter**: small key–value fields that
`read_retro` reads back without parsing the body.

---

## 6. Follow one prompt through the briefing loop

You type: *"the side menu on the settings page still looks like the old design"*, and you
have a retro called "Restyle a side menu to match newer settings pages".

1. Claude Code runs the hook command from `.claude/settings.json` and sends
   `{"prompt": "…", …}` on stdin.
2. `hook.py` checks three things before it searches:
   - Is `RETROBRIEF_CHILD` set? If yes, this is Retrobrief's own model call, so it stops. Without
     this **loop guard**, Retrobrief's `claude -p` would trigger the hook too.
   - Does the prompt start with `/`? Slash commands are skipped.
   - Does it have fewer than 3 words? Too little to search on, so it's skipped.
3. `search.py` ranks the retros. The side-menu retro scores about 10, well above 5.0.
4. `hook.py` keeps at most 2 results scoring 5.0 or more, and at least 0.45 per distinct
   prompt word (see section 10 on long prompts). From each one it takes only
   **Outcome**, **Dead ends** and **Reusable tips**, the parts that change what Claude
   does next, and heads each one with the session's date, so Claude can tell an old
   lesson from a fresh one. It caps the total at 1,500 characters.
5. It leaves out any retro this session was already briefed with. It keeps those ids in
   a small file per session in `~/.retrobrief/briefed`, named after the `session_id`
   (only if the id is plain letters, digits, `-` and `_`, so it can't point outside that
   folder). Without this, ten prompts about the same bug would bring in the same lesson
   ten times.
6. It prints the JSON. Claude reads the briefing before it reads your prompt.

To see a briefing without Claude, run `retrobrief brief "<your prompt>"`. It uses the same
`build_context` function and the same thresholds, and prints plain text.

If anything fails, the hook writes to stderr and exits 0. **A broken helper must never
stop your prompt.**

This was tested for real: a fresh headless Claude Code session, asked whether it had
received a Retrobrief note, quoted its first line and the right retro title.

---

## 7. File map

| File | Lines | Job |
|---|---|---|
| `retrobrief/transcript.py` | 134 | Parse a `.jsonl` session into `Event`s; robust to broken lines |
| `retrobrief/redact.py` | 44 | Regex-based removal of secrets and emails |
| `retrobrief/digest.py` | 47 | Label, shorten and budget the events into one text log |
| `retrobrief/retro.py` | 128 | Prompt template, reply parsing, save/load Markdown with front matter |
| `retrobrief/models.py` | 71 | Call the model: `claude -p` (default) or the GLM HTTP API |
| `retrobrief/search.py` | 84 | Load retros and rank them with BM25 |
| `retrobrief/hook.py` | 121 | The `UserPromptSubmit` hook logic, including once-per-session briefings |
| `retrobrief/cli.py` | 245 | The `list`, `retro` (one session or `--new`), `brief`, `search`, `show` and `hook` commands |
| `tests/` | 830 | 86 tests, one file per module; run `python3 -m unittest` |
| `.claude/settings.json` | 15 | Turns the hook on for this folder |
| `pyproject.toml` | 30 | Makes it installable, with a `retrobrief` command |
| `.github/workflows/tests.yml` | 30 | Runs the tests on Python 3.10 to 3.14 on every push |

Each module does one job, and the data passes between them as small frozen
dataclasses (`Event`, `Session`, `Retro`, `Result`). "Frozen" means they can't be
changed after creation, so no function can quietly alter data another one relies on.

---

## 8. Design decisions and their trade-offs

| Decision | Why | What it costs |
|---|---|---|
| Python standard library only | No install step; nothing to break | We wrote BM25 and redaction by hand instead of using libraries |
| Claude Code as the default model | Your sessions already live with that provider, and you're signed in | Each retro uses some of your Claude usage |
| Redact before sending, not after | A secret never reaches the model at all | Pattern matching can miss unusual secrets |
| Keep the start and end of long sessions | Goal at the start, outcome at the end | Lessons from the middle of a very long session can be lost |
| Model writes, code searches | Writing needs judgment; searching needs speed | Search matches words, not meaning |
| Hook adds only Outcome, Dead ends, Tips | They change behavior; steps are long | Claude doesn't see the full steps unless it asks |
| Hook never blocks | A helper should never get in your way | A broken hook fails quietly (only stderr shows it) |
| Brief each retro once per session | A lesson costs tokens once, not on every prompt | After compaction, an earlier briefing isn't repeated |
| Project-only hook | Safe trial before going global | Other projects don't benefit yet |

---

## 9. What the code review taught us

An independent review found 2 HIGH and 5 MEDIUM issues. Every one is now fixed and has
a test. The general lessons are worth keeping:

1. **Redact every path out, not just the main one.** We redacted the session log but
   sent the session **title** raw. A key in your first message would have leaked.
2. **Secrets come in many shapes.** `KEY=value` was caught, but `"apiKey": "value"`,
   `postgres://user:pass@host` and `Basic …` headers were not.
3. **Never build file paths from data you didn't create.** The file name came from inside
   the transcript, so a crafted file could have written anywhere.
4. **One bad input shouldn't break everything.** One broken line or stray `.md` file used
   to crash a whole command. Now it's skipped with a warning.
5. **Models don't follow formats exactly.** They write `**Title:**` instead of `Title:`.
   Parsers must allow for that.

---

## 10. Known weaknesses

### A live example: a false positive, and how we fixed it

During development, a request to write this guide made the hook give Claude two
retros that had nothing to do with it. The scores were 6.50 and 6.16, well above the threshold
of 3.0 at the time. The words that matched were:

```text
an, and, build, file, for, from, make, of, the, to, what, you, dev
```

These are almost all **filler words**. BM25 is meant to discount common words, but with
only four retros, "common" is not well defined: a word missing from just one retro
still looks a bit rare.

**The fix** has two parts:

1. **Stop words.** `search.py` has a `STOP_WORDS` list ("the", "and", "for", "please"…).
   It drops them from both the query and the retros, so the two are counted the same way.
2. **A higher threshold.** `MIN_SCORE` in `hook.py` went from 3.0 to 5.0.

5.0 was chosen by measuring, not guessing: 9 real prompts were scored against four real
retros: 4 that should match one of them and 5 that should match nothing.

| Prompt kind | Before the fix | After the fix |
|---|---|---|
| Should match (best score) | 8.46 to 13.84 | 8.06 to 12.52 |
| Should match nothing (best score) | 2.00 to **6.50** | 1.12 to **3.95** |

Before the fix, the two groups overlapped, so no threshold could separate them. After it,
there is a gap between 3.95 and 8.06, and 5.0 sits inside it. The request for this guide
now scores 2.76, and the hook adds nothing.

**What could still go wrong.** A fixed score means different things at 4 and 400
retros. As the library grows, re-run the 9 prompts and re-check the gap. A relative
threshold (the best match must clearly beat the others) would be the next step.

### The second false positive: long, chatty prompts

Stop words were not enough. A long, chatty message asking whether the project was finished
got an unrelated UI retro. It scored **6.15**, above 5.0. Nothing in it was about menus. It
shared 8 of its 26 words with that retro, such as "side", "check", "done", "first"
and "script". Each match was weak, but BM25 **adds** the scores of all matching words, so
a long prompt has many chances to collect small, accidental matches.

**The fix** divides the score by the number of distinct words in the prompt.
`MIN_SCORE_PER_TERM` in `hook.py` is 0.45. The hook's real cut-off is now the higher of
5.0 and 0.45 × the word count. A short prompt still needs 5.0. A 26-word prompt needs 11.7.

It was measured on 14 real prompts, including two long prompts that *are* on topic:

| Prompt kind | Best score per prompt word |
|---|---|
| Should match | 0.57 to 1.79 |
| Should match nothing | 0.04 to 0.34 |

0.45 sits in that gap. A long on-topic prompt scored 21.42 over 17 words (1.26 per word),
so it still passes. The chatty prompt scored 0.24 per word, so it doesn't. The tightest
on-topic case scored 0.57 per word, so re-check this value as your library grows.

### A third false positive: words every retro shares

A message about whether to support other coding apps got an unrelated retro about
installing a skill. It scored **5.08**, and 0.46 per word, just past both cut-offs. The
matching words were "claude", "code", "tool", "keep" and a stray "s" from "let's".

In a library of Claude Code sessions, "claude" and "code" appear in almost every retro,
so they say nothing about the topic. A single letter never does. `search.py` now treats
"claude" and "code" as filler and ignores words shorter than 2 letters (`MIN_WORD_LENGTH`).
The message now scores 1.25. On the 16 real prompts measured so far, every on-topic prompt
still gets the right retro, and every off-topic one gets nothing.

The cost: a query that is only about Claude Code itself, like "claude code settings",
now leans on its other words ("settings"). And a one-letter name, like the C language,
no longer counts as a search word.

### Other limits

- **Word matching only.** "sidebar" won't find "side menu". Embeddings (vector search)
  would fix this, at the cost of a model call or a local model.
- **Small library.** The hook only knows the sessions you wrote retros for.
- **Prompt injection.** Text inside a past session could try to steer the retro
  writer. Tools are off for that call, so the worst case is a misleading retro.
- **Redaction is pattern-based.** Read a retro before you share it.

---

## 11. Exercises

Do these in order. Each one should take 5 to 15 minutes.

1. **Run the tests.** `python3 -m unittest`. Then open `tests/test_transcript.py` and
   match each test to a line of the fixture file.
2. **Write and read.** `python3 -m retrobrief list`, pick a session, then
   `RETROBRIEF_HOME=.retrobrief/retros python3 -m retrobrief retro <id>` and `… show <id>`. Compare
   the retro with what you remember of that session.
3. **See the digest.** In a Python shell:
   ```python
   from pathlib import Path
   from retrobrief.transcript import load_session
   from retrobrief.digest import build_digest
   print(build_digest(load_session(Path("tests/fixtures/abc123.jsonl"))))
   ```
   Find the `[REDACTED]`.
4. **Break the redactor.** Add a test to `tests/test_redact.py` with a secret shape it
   misses. Watch it fail, then fix the pattern in `retrobrief/redact.py`.
5. **Feel BM25.** Run `search` with one rare word, then one common word, and compare the
   scores.
6. **Study the false-positive fix.** Read `STOP_WORDS` in `retrobrief/search.py` and
   `test_ignores_prompts_that_share_only_filler_words` in `tests/test_hook.py`. Remove
   "please" from the list and run the tests. Which test fails, and why?
7. **Read a briefing.** Run `python3 -m retrobrief brief "<a task like one you wrote a retro for>"`,
   then a task about something else. When does it say "No retro matches"?
8. **Test the hook by hand.**
   ```bash
   echo '{"prompt":"<a prompt about the session you wrote a retro for>"}' | RETROBRIEF_HOME=.retrobrief/retros python3 -m retrobrief hook
   ```

---

## 12. Glossary

| Term | Meaning |
|---|---|
| **Retro** | A short Markdown write-up of one session: goal, outcome, steps, dead ends, tips |
| **Briefing** | The outcome, dead ends and tips of the best-matching retros, given to Claude before it starts |
| **Session / transcript** | One Claude Code conversation, saved as a `.jsonl` file |
| **Event** | One kept item from a transcript: a prompt, reply, tool call or result |
| **Digest** | The redacted, shortened text log that goes to the model |
| **Redaction** | Replacing secrets and personal data with placeholders |
| **Front matter** | The key–value header between `---` lines at the top of a retro |
| **BM25** | A ranking formula that scores documents by word matches, rarity and length |
| **Hook** | A command Claude Code runs at a fixed moment, set in `settings.json` |
| **`additionalContext`** | Hook output text that Claude receives along with your prompt |
| **Loop guard** | The `RETROBRIEF_CHILD` variable that stops Retrobrief's own model calls from triggering its hook |
| **False positive** | A match that scores high but isn't relevant |
| **Stop words** | Very common words ("the", "and") that search usually ignores |
