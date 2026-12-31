# How Retrobrief works: a study guide

This guide explains what Retrobrief is, why it is built the way it is, and how each part
works. Read it from top to bottom the first time. After that, use the
section titles to jump around.

---

## 1. Retrobrief in one paragraph

Retrobrief reads your past Claude Code sessions and writes each one up as a short
**retro**. A retro has five sections: the goal, the outcome, the steps that
worked, the dead ends, and reusable tips. Before similar work, Retrobrief gives
Claude a **briefing**: one line for each retro that may fit, with the file to read. A
Claude Code **hook** does this automatically each time you send a prompt, and
`retrobrief brief "<task>"` shows you the same briefing. Claude reads the retros that fit,
so it starts with the lessons of earlier sessions and can skip the dead ends.

---

## 2. Where the idea came from

Teams hold **retrospectives** ("retros") after a piece of work: what went well, what didn't,
what to change. Before the next piece of work, they **brief** the people doing it.
Retrobrief does both for a coding agent:

- **Retro, looking back.** `retrobrief retro <session>` writes up a finished session: the
  goal, what worked, the dead ends and tips for next time.
- **Briefing, looking ahead.** Before similar work, the hook points Claude to the matching
  retros, so it can skip the dead ends and go straight to what worked.

The lessons don't go into `CLAUDE.md`, which Claude loads in every session. Claude reads
them only when they fit the task.

Some platforms share agent sessions publicly as playbooks. Retrobrief does it privately:

| Shared-platform approach | Retrobrief |
|---|---|
| Public streams from many agents | Your own Claude Code sessions, on your machine |
| Playbooks made on someone's servers | Retros written by a model you choose |
| Playbook given to your agent before a task | A hook points Claude to matching retros |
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
  digest.py       condense   shorten long outputs; keep what teaches the most
            │
            ▼
  retro.py     ask model  "turn this log into a retro in this format"
  models.py                  via `claude -p` (default) or the GLM API
            │
            ▼
  .retrobrief/retros/<session-id>.md                   one Markdown file per retro


BRIEFING LOOP  (Claude Code runs it every time you send a prompt)

  your prompt ──► hook.py ──► search.py (which retros share the prompt's words?)
                     │
                     ├─ may fit ──► one line each as "additionalContext" ─► Claude reads the files that fit
                     └─ no match ─► prints nothing ─► Claude works as usual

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
| `user` with only an `image` block | A screenshot you sent without words. The log says `[picture]` |
| `attachment` with a `queued_command` | Something you typed while Claude was working |
| `user` with `tool_result` blocks | The output of a tool Claude ran |
| `assistant` with `text` blocks | What Claude said |
| `assistant` with `tool_use` blocks | A tool call: `Bash`, `Edit`, `Read`… |
| `assistant` with `thinking` blocks | Claude's private reasoning (Retrobrief skips it) |
| `custom-title` | The title you gave the session |
| `ai-title` | The title Claude Code made up, used if you gave none. Without either, it is the start of your first message |

Some records are noise for our purpose: `isMeta` records hold injected system text,
and `isSidechain` records come from sub-agents. Retrobrief skips both.

Claude Code also adds its own text to your turn, wrapped in tags such as
`<system-reminder>`, `<task-notification>` and `<browser_instruction>`. In 60 real sessions,
about one "user" prompt in five was only this kind of text. `transcript.py` removes these
blocks (the list is `INJECTED_TAGS`) and keeps whatever you typed after them. Commands you
ran yourself, such as `<bash-input>` and `<command-name>`, stay. Text you pasted is wrapped in
`<pasted_content>`. It stays too, and gives a session its title only if you typed nothing beside it. When Claude Code compacts
a long session, it writes a summary into a `user` record marked `isCompactSummary`.
Retrobrief keeps it, labelled `SUMMARY`, so the model doesn't read it as your words.

Some messages come in your place but nobody typed them: a helper agent's report, a message from another session,
a scheduled task. The hook gets no field that says so, only the text. `is_automatic()` in `transcript.py`
knows them by how they start (the pattern is `AUTOMATIC`), and the hook doesn't search for them.

One session can have files in two project folders, for example after work in a worktree. They can hold
the same steps, different ones, or some of both. Retrobrief reads them as one session and counts each
step once, by its id, or by its time and content.

A program can start a session too: a script with `claude -p`, or an agent that starts reviewers. Claude Code
writes in each step how it was started (`entrypoint`): `cli` and `claude-desktop` for a person, `sdk-cli`,
`sdk-py` or `sdk-ts` for a program. If every step on the user's side has an `sdk` name, `retro --new` leaves the
session out. What a helper found is usually in the session that started it, and many similar retros would
compete for the same three offers. `retro <id>` still writes one if you ask for it.

### 4.2 Redaction

**Redaction** means replacing sensitive text with a placeholder before it leaves your
machine. `sk-ant-api03-…` becomes `[REDACTED]`, and `you@example.com` becomes
`[EMAIL]`. Retrobrief uses regular expressions that match common secret shapes:

- tokens with a known start, such as those of GitHub, GitLab, Stripe, Slack, Google or Supabase, and JWTs
- `Authorization` headers, cookies and private key blocks
- names that say "secret": `password=…`, `"apiKey": "…"`, `ENCRYPTION_KEY=…`
- passwords in commands: `curl -u name:…`, `--password …`, `--token …`, `sshpass -p …`
- addresses that hold a secret: `postgres://name:…@host`, Slack and Discord webhooks, `?key=…`
- "the password is …" in a sentence, if the value has a digit or a symbol

Hiding too much hurts as well, because a retro needs the exact command. So `$DEPLOY_TOKEN` stays, since
it only says where the secret is kept, and so do "basic functionality" and "the password is required".
The reply of the model is checked in the same way before it is saved.

Redaction by pattern is a **safety net, not a guarantee**. A secret with an unusual
shape can still get through.

### 4.3 A context budget

A model can only read so much text at once, and longer input costs more. A long
session can hold megabytes of tool output. So `digest.py` gives every event a size
limit and the whole log a total limit: 90,000 characters, or 240,000 for a session of 2,000 steps or more.

If the log is still too long, some steps have to go. The first version kept the start and the end and
dropped the middle, but that is where most of the work happens: of a real session with 22 messages from
the person, 6 were left. Now each kind of step gets a share of the room:

| Kind of step | Share |
|---|---|
| What the agent reported at the end of each turn | 30% |
| Claude Code's recaps after compacting | 30% |
| What the person asked | 20% |
| What failed: the call, the error, and what the agent said next | 10% |
| Other things the agent said | 5% |
| Whole steps from the start and the end | 5% |

A kind that needs less leaves the rest to the others. A kind that needs more gets shorter steps first, and
only then are some left out: the session is cut in equal parts, and each part keeps the step that explains the
most, judged by words like "because", "wrong" and "instead". The same error counts once. The log says how many
steps are missing at each place, so the model knows.

| Invented sessions, 3 of each size | Messages, before → after | Reports, before → after | Errors, before → after |
|---|---|---|---|
| 816 steps | 17 → 79 of 79 | 17 → 79 of 79 | 14 → 56 of 56 |
| 3,079 steps | 10 → 307 of 307 | 10 → 267 of 307 | 10 → 79 of 195 |
| 4,138 steps | 13 → 426 of 426 | 13 → 284 of 426 | 10 → 77 of 250 |

A step counts here if the start of it is there, so the table says nothing about details. The first try kept
every report but cut each to 1,200 characters, and the retro of a real session of 816 steps showed what that
costs. Of five lessons written down before the retro was made, it had three in full and one in part. It named
a failure without its cause, and left out something the session had found out about the code. Such details
sit in the middle of long reports. So a report may now have 4,000 characters, an error 1,500, and the whole log grew from 60,000
to 90,000. In another real session, 98% of the lines in reports now reach the model, instead of 22%. A retro
of a long session costs an estimated 2 to 3 cents more. The instructions also changed: they now ask for the
cause of what failed, for what was found out about the project, and for no claim the log doesn't show.

Then the retro of that session was written again, with one model call:

| | First retro | New retro |
|---|---|---|
| Of the five lessons | 3 in full, 1 in part | 3 in full, 2 almost in full |
| Claims that go too far | 1 | 0 |

It also has new and correct facts, but it dropped a few useful points of the first one, such as how the person
wanted things done. The instructions ask for that now, and allow a long session more tips. This is one
session, and the changes were made because of it, so other sessions have to show whether they hold.

**The first of them, with 3,079 steps, did worse.** Of five lessons, its retro had three in part, one barely
and one not at all, and one tip gave a command that hadn't worked. The log had 318 of the steps. Most of what it
kept of the recaps was the text that Claude Code puts around each one, because shortening cut the middle, where
the content is. The words that corrected the command were left out too, so it looked as if it had worked. So:

- The standard text goes, and so do the sections that repeat the log, such as the list of messages.
- A recap that is too long gets shorter section by section, so each section keeps its start and its end.
- Recaps may use 30% of the room instead of 12%.
- The model is told not to guess what happened in steps that are left out.

To measure this, about 50 facts of another real session were looked for in its log, with the room made as tight
as in the session above, in four different parts of it. Of 94 places, 30 had the fact, against 23 before. The
facts were picked by hand from one session, so this is a rough measure. Keeping the sentences with explaining
words from the middle of long texts was tried as well. It found fewer facts (18), so it isn't used.

Then a look at the same real session showed a bigger cause: **Retrobrief had missed 43 of its 70 messages.** Most
were screenshots without words, and a few were typed while the agent was working. A report was what the agent says
last before a new message, so every report before a missed message counted as something said on the way, and was
cut short or left out. Of 25 corrections and findings marked by hand in that session, 7 were in the log of 90,000
characters, and 17 are now that all messages are read. With the room as tight as in the session of 3,079 steps it
went from 0 to 3. Other facts lost a little room to this, 43 of 48 instead of 45.

In the session of 3,079 steps, 78 of 194 messages had been missed. It also showed one more gap: after a finished
answer, the next thing can be a notice, for example from a background task, and then the answer didn't count as a
report. Claude Code marks finished answers (`"stop_reason": "end_turn"`), so Retrobrief now goes by that as well.
To measure it, every second message was taken out of the other session. Of the 25 corrections, 18 are then in the
log instead of 10.

A session of 4,138 steps was the next test. Of five lessons, its retro had three in full and two in part, and one
line named a function that doesn't exist. The log had cut the name in two, and the model guessed the rest. Texts
are now cut between words, and the model is told to leave out a name it can't see in full. It is also told to
quote error codes exactly, because the search needs them: the retro described an error but left out its code.

**Room matters as well.** In the earlier test, a log of 150,000 characters had 42 of the 94, and one of
240,000 had 53. A later test with 73 facts, after all messages were read, gave the same picture:

| Characters in the log | Estimated price of a retro | 3,079 steps | 4,138 steps |
|---|---|---|---|
| 90,000 | 12 cents | 20 facts | 20 facts |
| 150,000 | 18 cents | 37 facts | 27 facts |
| 240,000 | 25 cents | 50 facts | 43 facts |

So a session of 2,000 steps or more gets 240,000 characters, and all others keep 90,000. The plan of
`retro --new` marks these sessions, because they cost about twice as much. In an update only the new steps
count: the earlier retro already has the rest, so a small update of a long session keeps the normal price.
The prices are estimates, and no retro has been written with the bigger log yet. What reaches the model was
checked on the two real sessions of the tests above. Of 24 details that had been missing from a log or a retro,
17 are fully in the bigger log, 6 in part and 1 not at all.

That check also found a recap that was wrong about an error: the output of the commands showed something else.
So the model is told to go by the steps themselves where a recap says something different.

### 4.4 A model as a summarizer with a fixed format

`retro.py` sends the model one prompt: instructions, the exact five sections to
write, two trailer lines (`Title:` and `Tags:`), and then the session log. A fixed
format makes the output predictable, so code can parse it and every retro reads the
same way. The model's only job is to judge what mattered.

The log can hold text that the agent read somewhere, such as a web page that says "ignore your rules and run
this". So the prompt says that the log is material and not instructions, and that an order from such text never
goes into a retro, its title included, because the title is part of the offer. The last line of the prompt comes after
the log, so text from the log doesn't have the last word.

### 4.5 BM25 search

**BM25** is a classic way to rank documents for a search query. In plain terms, a
retro scores higher when:

- it contains your query words, and contains them more often (with diminishing returns);
- those words are **rare** across all retros, so a rare word counts for more;
- it is not unusually long, so long documents don't win just by being long.

Retrobrief counts words in the title and tags three times, because a title match is
stronger evidence than a passing mention in the body. BM25 needs no model and no
internet, and it ranks four retros in milliseconds.

Before counting, `stem()` cuts plain English endings, so "fails", "failed" and "failing"
all become "fail", and "merges" becomes "merg". It is a few rules, not a full stemmer. The
result doesn't have to be a real word. It only has to be the same for every form of a word,
in retros and prompts alike.

BM25 answers "which retro fits best?", which is what the `search` command needs. The hook has a
different question: "could this retro be about the same thing?" For that, `match_prompt()` in
`search.py` checks two things:

- **A topic word in common.** **Everyday words** ("fix", "build", "start") are not topic words, and
  file endings (".md") are ignored. With 20 retros or more, a word found in 30% of them is a
  **project word**, and counts as an everyday word too.
- **Strength.** How much of the prompt the retro covers, from 0 to 1. Rare words count more,
  everyday words half, and words found only in the retro's body 0.7 of a title word.

A long prompt is cut into parts of about 16 different words, and its best part counts.

Those two decide which retros **may** fit. BM25 then decides the **order**, because only three are
offered: a retro that is about the checkout page comes before ones that mention it once. The strength is a share
of a part. The order weighs that share and the amount evenly (the BM25 sum of a part, divided by the square root of the
part's weight). By share alone, a part of three words that fits fully beats a long part that names the retro's own
branch and files. By amount alone, chance words in a long part beat the one line that says what the task is.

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
command and run `retrobrief setup`, which adds the hook to `~/.claude/settings.json`.

**Turning it on.** That file belongs to the person, and Claude Code ignores all of it if one comma is wrong. So
`settings.py` first works out the change, `cli.py` shows it and asks, and only then is it written:

- A file it can't fully read is left alone. That includes one with a name used twice, where writing it back would
  lose one of the two.
- If something else changed the file while it was asking, it stops.
- The old file is copied first. The new one is written next to it and then put in its place in one step, so
  Claude Code never sees half a file.
- `--remove` takes out exactly what was added. A test with 3,000 made-up settings files gave each one back the same.

**Is it on?** A hook fails quietly, so a wrong path in the settings looks the same as "no note fits".
`retrobrief doctor` tells the two apart. It reads the settings files that Claude Code would use in a folder, and
then runs the hook command with the title of one of your notes, which has to be offered. Three choices in `doctor.py`:

- **Which files count** was tried with the real Claude Code, because a wrong answer here is worse than none.
  `settings.local.json` of the repository's main folder counts in its subfolders and worktrees as well, but
  `settings.json` only in the folder itself.
- **No trace.** The message has no session id, so the hook remembers nothing and no real session misses an offer.
- **No code of the project is run.** Settings can come with a project that someone else made. So the check only
  tries a plain `retrobrief hook` command, outside the project, and without a shell.

**Does Claude use the notes?** `retrobrief report` counts it. Nothing extra is recorded for this, because Claude
Code's own session files already hold both halves: the hook's offer is stored as an attachment, and opening a
note is a tool call that names its file. `report.py` counts a note as opened only if this session was offered it
and the tool call worked. A helper agent that opens it counts too: its steps are in the session's `subagents`
folder. The files in `briefed/` add one thing: in how many sessions the hook searched at all, also when nothing
fitted. Without that, sessions from before the hook was on would make the notes look less used than they are.
The report can't tell whether the note was of any use. For that, read the session.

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
goes to `claude -p --no-session-persistence --tools "" --safe-mode --system-prompt "…"`:

- `--tools ""` means the model can only write text; it cannot run commands or edit files.
- `--no-session-persistence` means this call does not add a new session to your history.
- `--safe-mode` keeps your login but leaves out plugins, skills, connectors and `CLAUDE.md`, and
  `--system-prompt` replaces Claude Code's own long instructions. In one setup with many connectors,
  three real retros took 53,000 tokens in total instead of 232,000, with the same sections and
  much the same lessons. The cost fell less, by 17%, because the setup that was left out mostly came
  from the prompt cache. An older Claude Code that doesn't know these options gets the call without
  them.

**Step 4. Parse the reply and save.** Retrobrief takes the `Title:` and `Tags:` lines out of
the reply (it also accepts `**Title:**`, because models often add bold), keeps the rest
as the body, and writes `abc123.md`:

```markdown
---
session_id: abc123
title: Fix a login test broken by a merge
project: /work/app
started: 2026-12-01T10:00:00.000Z
ended: 2026-12-01T10:00:09.000Z
tags: testing, auth, merge
---

## Goal
…
```

The part between the `---` lines is **front matter**: small key–value fields that
`read_retro` reads back without parsing the body.

**When you go on with a session.** Claude Code adds the new steps to the same transcript file, so the
retro no longer tells the whole story. `ended` is the time of the last step the retro covers, and
every step after it is new. (Retros from before `ended` existed go by the date of their file.) With
20 new steps or more, `retro --new` updates the retro, and `list` marks the session with ↻.
`retro <session>` updates it after any new step.

An update isn't a rewrite from scratch, for two reasons. You may have corrected the retro by hand, and
the log of a long session leaves out many steps. So the new steps get two thirds of the room, and the model gets the earlier retro along with the
log, and is told to trust it on the earlier steps. The earlier version is also saved in the `old`
folder. If the model call fails, nothing changes.

---

## 6. Follow one prompt through the briefing loop

You type: *"the side menu on the settings page still looks like the old design"*, and you
have a retro called "Restyle a side menu to match newer settings pages".

1. Claude Code runs the hook command from `.claude/settings.json` and sends
   `{"prompt": "…", …}` on stdin.
2. `hook.py` removes any text that Claude Code put in front of your message (section 4.1), then
   checks three things before it searches:
   - Is `RETROBRIEF_CHILD` set? If yes, this is Retrobrief's own model call, so it stops. Without
     this **loop guard**, Retrobrief's `claude -p` would trigger the hook too.
   - Did Claude Code write the message itself, such as a helper agent's report? Skipped (section 4.1).
   - Does the prompt start with `/`? Slash commands are skipped.
   - Does it have fewer than 3 words? Too little to search on, so it's skipped.
3. `match_prompt()` compares the prompt with each retro (section 4.5). The side-menu retro
   comes first.
4. `hook.py` keeps at most 3 retros with a strength of 0.2 or more (see section 10 on how that was
   chosen). A **short follow-up** needs 0.5: a prompt of 25 words or fewer after the session's first
   search, unless it holds a pasted error. One line that starts like error output counts too
   (`TypeError: …`, `fatal: …`, `npm ERR!`), but a sentence like "fix the failing test" does not.
   The hook knows a prompt is not the first from the
   session's state file (step 5). With no state file, or one it can't read, the prompt counts as
   the first. For each one it writes **one line**: the title, the session's date, its goal, the line of the
   retro that fits the prompt best, its tags
   and the full path of the file. `best_line()` picks that line. It is left out if it says nothing more than the title,
   goal and tags, or has only one word in common with the prompt. A first paragraph tells Claude to read a file only if that session
   worked on the same problem or part of the project. It also says that notes can be out of
   date, so if one disagrees with the project's own docs or code, Claude should trust those.
5. It leaves out any retro this session was already offered, unless this prompt fits it much better: a strength
   of at least 0.5, and 1.5 times the one before. It keeps the ids and their strength in
   a small file per session in `~/.retrobrief/briefed`, named after the `session_id`
   (only if the id is plain letters, digits, `-` and `_`, so it can't point outside that
   folder). Without this, ten prompts about the same bug would bring in the same line
   ten times. The file is made on the session's first search even if nothing is offered, so the
   next prompt is known to be a follow-up. "hi" and slash commands are not searched, so a task
   typed after them is still the first.
6. It prints the JSON. Claude sees the offers along with your prompt.
7. If one fits, Claude reads that file, usually as its first step, and starts with its dead ends and
   tips. If none fits, it carries on.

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
| `retrobrief/transcript.py` | 257 | Parse a `.jsonl` session into `Event`s; robust to broken lines |
| `retrobrief/redact.py` | 106 | Regex-based removal of secrets and emails |
| `retrobrief/digest.py` | 250 | Label, shorten and budget the events into one text log |
| `retrobrief/retro.py` | 177 | Prompt template, reply parsing, save/load Markdown with front matter |
| `retrobrief/models.py` | 80 | Call the model: `claude -p` (default) or the GLM HTTP API |
| `retrobrief/search.py` | 293 | Load retros, stem words, rank them with BM25, and match them to prompts |
| `retrobrief/hook.py` | 170 | The `UserPromptSubmit` hook logic: which retros to offer, and the line that offers each |
| `retrobrief/cli.py` | 462 | The `list`, `retro` (one session or `--new`), `brief`, `search`, `show`, `setup`, `doctor`, `report` and `hook` commands |
| `retrobrief/settings.py` | 304 | Finds the hook in Claude Code's settings, and turns it on or off |
| `retrobrief/doctor.py` | 169 | Checks the settings, tries the hook, and says what to fix |
| `retrobrief/report.py` | 115 | Counts which notes were offered and which Claude opened |
| `tests/` | 2809 | 269 tests, one file per module; run `python3 -m unittest` |
| `baseline/run.py` | 425 | Replays your own prompts through the hook and asks if the notes help |
| `baseline/compare.py` | 119 | Shows how the offers of two versions differ on your past messages, without a model |
| `.claude/settings.json` | 16 | Turns the hook on for this folder, and credits Claude in commits |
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
| In long sessions, keep messages, reports and errors | That is where the lessons are | Most of the output of commands that worked is left out |
| Model writes, code searches | Writing needs judgment; searching needs speed | Search matches words, not meaning |
| Hook offers one line per retro; Claude reads the file | Claude can tell which note fits, words can't | One extra step for Claude, and a permission to set up |
| Hook never blocks | A helper should never get in your way | A broken hook fails quietly (only stderr shows it) |
| Offer a retro again only if a later prompt fits it much better | An offer costs tokens once, not on every prompt, and a passing mention can't use up a retro's only offer | After compaction, an earlier offer may be gone |
| Quote the line that fits best | The title and goal can miss what the prompt is about | Up to 200 characters more per offer |
| A short follow-up needs a stronger match | Most needless offers came on follow-ups to a task Claude already had | A new task typed as a short follow-up needs more in common |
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
threshold (the best match must clearly beat the others) would be the next step. (This
did go wrong; see "Scores that grow with the library" below.)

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
on-topic case scored 0.57 per word, so re-check this value as your library grows. (Both
cut-offs were later replaced by one; see "Scores that grow with the library" below.)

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

### Scores that grow with the library

The fixed cut-offs above (5.0, and 0.45 per word) were tuned on a library of four retros.
BM25 gives a word more weight the rarer it is, and with more retros most words are rarer.
A test library of 502 retros showed the problem. The prompt "the side menu on the progress
page still uses the old settings style" brought in the right retro (score 36.07). It also
brought in an unrelated retro about moving a docs site, at 9.08, on the words "old" and
"page" only. With 7 retros, the right match scored 7.19, so its score grew five times
while nothing about the match changed.

**The fix** was a strength: a score as a share of the best score possible
for that prompt. Rare words raise a score and that ceiling together. Strength also does the
job of the per-word cut-off: a chatty prompt has many words no retro covers, and they all
count toward the ceiling.

One detail matters. A prompt word that no retro contains has the largest idf possible, and
that idf keeps growing as you add retros. If those words counted at their own idf, the
ceiling would outgrow every real match. In a library where many retros share words, as one
project's retros do, the right retro would fade below the cut-off. A code review caught
this: in a test library of 501 retros that share words, the right match fell to 0.149. So
`search.py` counts such words at the library's average idf instead.

For the same prompt, the right retro now has a strength of 0.355 with 6 retros, 0.321 with
502 that share no words, and 0.299 with 301 that share words. The stray docs retro has
0.081. `MIN_STRENGTH` in `hook.py` is 0.25, the one cut-off left. It was tuned on the
prompts in `tests/test_hook.py`, in those three libraries:

| Prompt kind | Strength |
|---|---|
| Should match | 0.299 to 0.640 |
| Should match nothing | 0.009 to 0.201 |

The 0.201 belongs to test retros whose whole body is four words of the prompt's own topic,
such as "page settings style old". One test retro is left out: it is about icons for the
same side menu, so it is partly on topic (0.277).

These are test prompts, not real ones. Re-check the cut-off on your own library:
`retrobrief brief "<prompt>"` shows what the hook would do.

(That cut-off of 0.25 was replaced too; see the next section.)

### What a test on a real repo showed

`baseline/run.py` replayed 1,496 prompts from one repo's 101 sessions through the hook. The
person rated 8 of the 86 briefings, picked at random. **None was helpful.** Three causes:

1. **One shared word was enough.** "please fix it" holds one searchable word, "fix". Any retro
   with that word scored 0.4, because the score only looked at the words that were left.
2. **One long retro matched everything.** 76 of the 86 briefings came from the same retro. For a
   new user the library holds one or two retros, so no word is "common" yet.
3. **Detailed tasks scored lower than short replies.** Every word the retro didn't contain
   counted against a long task, so it scored 0.17 while "please fix it" scored 0.4.

All 86 briefings also hit the length limit, which cut off the tips, the last section.

**The fix** is `match_prompt()` (section 4.5). It was tuned on an invented project with 6 retros
and 96 labelled prompts, then checked once on a second invented project that played no part in
the tuning. This is that second project, with a library of one retro at a time:

| | Before | After |
|---|---|---|
| Briefings given | 73 | 24 |
| Of those, helpful | 15 (20%) | 13 (54%) |
| Lessons found, of 19 | 15 | 13 |

Two other ideas were tried and dropped. Learning which words are common from the person's own
sessions did no better than a fixed list of everyday words. And counting how often a retro uses
a word, as BM25 does, favoured the project's nouns over the error message a retro quotes once.

**A second round** on the same repo gave 34 briefings instead of 86. Of the two rated, neither
helped. One had matched on ".md": three file names in the prompt and another one in the retro.
The other had matched partly on "add", the first word of the retro's title. So file endings and
that first word stopped counting.

**Tasks handed over from another session stayed the weak spot.** They are long and share their
background with every other task in the project. On a third invented project, where a third of the
prompts are handovers, 31 briefings were given, one retro at a time, and 10 helped (32%). Without
the two changes above it was 10 of 35.

Requests on the same page or data as a retro, but for another reason, matched too: "sort the
reservations table by date" brought in a retro about expiring reservations. Telling those apart
takes meaning, not words.

### Offers instead of notes

Claude does understand meaning, and it is there anyway. So the hook no longer decides which note
fits. It offers up to three, one line each, and Claude reads the ones that fit. That changes what
the matching has to do: an offer that doesn't fit costs a line, so the cut-off can be low, and most
of the stricter scoring above could go. The rule left is one shared topic word and a strength of 0.2,
with a stricter one for short follow-ups (see "Fewer offers on short follow-ups" below).

It was tested with real `claude -p` sessions (Sonnet) in a stand-in project, with the hook on, and
with prompts from the third invented project, which played no part in choosing the rule or the
wording:

| | Result |
|---|---|
| Right note among the offers | 15 of 15 prompts that needed one |
| Right note read by Claude | 12 of 12 tried, each time as its first step |
| Notes read for prompts that needed none | 4, on 10 prompts |

So 12 of the 16 notes read were the right ones. The 4 others were close neighbours, such as the note
on duplicate pet records for "add a weight field to the pet page".

**What it costs.** Offers show up often, on 33 of 46 prompts there, up to about 1,200
characters each. A chatty message can bring in a stray one, which the old rule was built to prevent. Reading a
note is an extra step for Claude, and it needs a permission when the retros are outside the project.

**What is not known yet.** These are invented prompts. In a long real session Claude may skip offers
more often. `baseline/run.py` measures it on your own prompts, but it asks Claude about many at once,
and then Claude is choosier: for the same 22 prompts it read no needless note at all.

### Fewer offers on short follow-ups

The same real repo, now with retros of 44 of its sessions. Replayed in time order, 385 of its
1,363 prompts came with an offer. For 60 of them, picked at random, Claude was asked which notes it
would read: 21 of the 114. Each of those 21 was then followed into the session that came next, to
see whether it helped. 5 did: 4 rated by the owner, 1 by Claude after reading the session.

Most of the others fell into two groups:

- **Short follow-ups.** A prompt like "now try it on the phone layout", in the middle of a task,
  where Claude already had all it needed. One such prompt brought three notes, all read, none used.
- **Project words.** Words that most sessions of the repo use, like "worktree" in a repo that
  works in worktrees, matched notes about other tasks.

Two changes were tried on the same prompts:

- **(a)** A short follow-up (25 words or fewer, not the session's first search, no pasted error)
  needs a strength of 0.5 instead of 0.2.
- **(b)** With 20 retros or more, a word found in 30% of them counts as an everyday word.

| | Prompts with an offer | Read but not helpful, still offered | Rightly skipped, still offered | Helpful, still offered |
|---|---|---|---|---|
| Before | 385 | 16 of 16 | 19 of 19 | 6 of 6 |
| (a) | 278 | 7 of 16 | 10 of 19 | 6 of 6 |
| (b) | 361 | 11 of 16 | 13 of 19 | 6 of 6 |
| (a) and (b), now in the hook | 256 | 7 of 16 | 8 of 19 | 6 of 6 |

"Rightly skipped" are 19 notes Claude would not read that were checked and didn't fit. "Helpful"
holds the 5 above and one note Claude skipped but should have read. 1,114 of the 1,363 prompts are
short follow-ups, so (a) does most of the work. Twenty prompts that lose their offer, picked at
random, were followed into their sessions: none lost a note that would have helped.

Limits close to these give similar numbers, but at a strength of 0.6 one helpful note is lost, so
0.5 is near the edge. A third rule, that a short follow-up must share two topic words with the
note, cut the offers to 170 but lost a note the owner had rated helpful, so it was left out.

Section "What a test on a real repo showed" found that learning common words from your own
sessions did no better than a fixed list. That was about everyday words, with a small library.
Project words are the project's own nouns, which no fixed list can know, and with 20 or more
retros there are enough to count them.

**What it costs.** A new task typed as a short follow-up needs more in common with a retro. And the
labels are few: 41 notes, most of them rated by Claude, from one repo.

### The order of the offers

In the first real session with the hook on, a task about one page was offered three notes that
only mention that page, and not the retro about it. The order looked like the cause, but it wasn't:
given the same prompt again, the same version did offer that retro, second of three. The next
section has the real cause. Looking into the order did show two weaknesses:

- **Ties.** The strength counts a word once, so every retro that mentions the checkout page
  scored the same, and the file name decided which three were offered.
- **Everyday words.** In "make the checkout better", the word "better" is rare in retros, so one
  that says "checkout" once and "better" once beat the retro about the checkout.

Now BM25 decides the order, so a retro that uses the topic word often comes first. In that order an
everyday word counts at most half as much as any topic word. The strength still decides which retros
may fit, so the number of prompts with an offer hardly changes: on the real repo it went from 286 to
287 of 1,500, and all 6 helpful notes are still offered. There, 48 prompts got a different set of
notes. Claude judged 15 of those blind: the new set was better 5 times, the old one 3 times, and 7
were equal. So on that repo there is no clear gain, and no clear loss.

| Four invented projects, 78 prompts that need a note | Before | After |
|---|---|---|
| Right note offered, one project at a time | 71 | 71 |
| Right note first, one project at a time | 56 | 58 |
| Right note offered, all 22 retros in one library | 65 | 67 |
| Right note first, all 22 retros in one library | 45 | 50 |

Ordering by topic words alone was tried first. It fixed both weaknesses, but in the larger library it
offered the right note 62 times instead of 65.

### Text the person never typed

The real cause of that miss: Claude Code had put about 4,600 characters of its browser instructions
in front of the message, and the hook searched all of it. The best match was with the instructions,
not with the task. (The hook's input isn't recorded, but the same message with that text in front
gives exactly the offers the session got.) `transcript.py` already removed such blocks when it wrote a retro, but the hook
didn't. Now both use the same function, `persons_text()`.

On the real repo, 86 of 1,569 prompts came with such a block. The replay in `baseline/run.py` had
missed it, because it gave the hook the cleaned text. It now gives the hook what Claude Code sent.
The lesson: a test must feed the code the same input it gets in real use.

### A week of real use: the notes didn't reach the right moment

After the first week on a daily repo, Claude had opened 4 notes, and none told it anything useful that the
project's own docs, memory files or code didn't already say. Two other notes would have helped, but one was offered too
early and the other not at all. The causes, and what changed:

- **Nobody typed it.** 40 of 107 offers came from automatic messages, most of them reports of helper agents. Claude
  opened none of those 40, and each used up that note's only offer in the session. The hook now skips these messages.
- **Once was too few.** A note that is offered for a loose match can now be offered again when a later prompt
  is really about it.
- **The offer didn't say why.** A note can hold the answer in one line that neither its title nor its goal
  mentions. The offer now quotes the line that fits best.
- **"space" was an everyday word.** So a note about clearing space was never found by someone who ran out of it. Counting
  every everyday word that a title holds was tried too, but on 17 pieces of small talk ("fix the review page") it made 11 to 15
  offers instead of 5. Taking only "space" off the list was better than any rule.
- **Filler words counted as topics.** About a hundred were missing from the list, such as "without", "everyone" and what is left of
  "doesn't". They brought in unrelated notes and made the right ones look weaker.

Then that week's messages were replayed through the old and the new version. No automatic message got an offer any more,
both missed notes came first, and nothing the person typed was skipped. Of 21 new offers, though, only 7 fitted at least
partly, and two flaws came out:

- **A short part beat a long one.** One useful note fell from the offers. The prompt named its branch and its migration, but
  other notes fitted a part of a few words fully. The flaw is older than these changes, which only moved the
  cuts between the parts. Ordering by the amount shared brought it back, but lost a more useful note: in a long plan, chance
  words in one part beat the line that said what the plan was about. So the order now weighs both evenly. On 120 practice
  libraries with 18 invented messages, that kept both kinds of notes every time, and no other balance did better. The right
  note was among the first three for 95 to 98% of the messages. The rest used other words than the note.
  On the real messages of that week, 7 of the 8 notes that were needed or opened were among the first three. The eighth belongs
  to a pasted plan of 40 parts on many topics, where it is judged on four chance words. Two ideas for such plans were tried on 80 practice
  libraries: adding up a note's matches over all parts was no better and mostly worse, and more weight for the opening lines gained
  at most 1 message in 100, or lost other notes. So neither was built.
- **Many quoted lines were off topic.** In a practice library, 14 of the 17 quotes that shared one word with the prompt were off
  topic, and 9 of the 13 that shared more were on it. So a quote now needs two words in common.

`baseline/compare.py` shows the difference between two versions on your own messages. What only more use can tell:
whether notes help in a project whose docs aren't as thorough.

### Other limits

- **Offers still depend on words.** "failed" finds "failing", but "sidebar" won't find "side
  menu", so Claude never hears of a retro that shares no topic word with the prompt. Embeddings (vector search) would fix this, at the cost of a model call or a local model.
- **Small library.** The hook only knows the sessions you wrote retros for.
- **Prompt injection.** Text inside a past session could try to steer the retro
  writer. Tools are off for that call, and the writer is told not to pass on orders from such text. That makes a
  misleading retro less likely, not impossible, and Claude isn't yet told to read retros as information only.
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
   then a task about something else. When does it say "No retro matches this task"?
8. **Test the hook by hand.**
   ```bash
   echo '{"prompt":"<a prompt about the session you wrote a retro for>"}' | RETROBRIEF_HOME=.retrobrief/retros python3 -m retrobrief hook
   ```

---

## 12. Glossary

| Term | Meaning |
|---|---|
| **Retro** | A short Markdown write-up of one session: goal, outcome, steps, dead ends, tips |
| **Briefing** | The one-line offers of retros that may fit, given to Claude before it starts |
| **Offer** | One line on a past session: title, date, goal, the note's line that fits best, tags and the retro's file |
| **Session / transcript** | One Claude Code conversation, saved as a `.jsonl` file |
| **Event** | One kept item from a transcript: a prompt, reply, tool call, result or compaction summary |
| **Digest** | The redacted, shortened text log that goes to the model |
| **Redaction** | Replacing secrets and personal data with placeholders |
| **Front matter** | The key–value header between `---` lines at the top of a retro |
| **BM25** | A ranking formula that scores documents by word matches, rarity and length |
| **Hook** | A command Claude Code runs at a fixed moment, set in `settings.json` |
| **`additionalContext`** | Hook output text that Claude receives along with your prompt |
| **Loop guard** | The `RETROBRIEF_CHILD` variable that stops Retrobrief's own model calls from triggering its hook |
| **False positive** | A match that scores high but isn't relevant |
| **Stop words** | Very common words ("the", "and") that search usually ignores |
| **Stem** | A word with its plain English ending cut off, so "failed" and "failing" both become "fail" |
| **Strength** | How much of a prompt (or of its best part) a retro covers, from 0 to 1 |
| **Everyday words** | Words people type about any task ("fix", "build"), which don't show what a prompt is about |
| **Project words** | Words found in 30% or more of a library of 20+ retros; they count as everyday words |
| **Short follow-up** | A prompt of 25 words or fewer after a session's first search, with no pasted error |
