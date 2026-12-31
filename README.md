# Retrobrief

**Retros for your coding agent: turn finished Claude Code sessions into lessons, and brief
Claude with them before similar work.**

Every coding-agent session holds hard-won knowledge: the command that finally worked, the
three things that didn't, the setting nobody documents. Then the session ends and the lesson
is gone, and the next session walks into the same dead ends.

Retrobrief works in two steps:

- **Retro, looking back.** It reads a finished Claude Code session and writes a short retro:
  the goal, the outcome, the steps that worked, the dead ends and reusable tips.
- **Briefing, looking ahead.** When you start similar work, a Claude Code hook tells Claude which
  retros may fit, one line each. Claude reads the ones that do before it begins, so it can skip
  known dead ends. If nothing matches, the hook adds nothing.

The lessons stay out of `CLAUDE.md`, which Claude loads in every session. Claude reads a
lesson only when it fits the task.

Everything stays on your machine, apart from the condensed, redacted session log sent to the
model you choose when you write a retro.

> **Redaction is best-effort.** Retrobrief removes common key, token, password and email
> formats before anything leaves your machine, but it matches patterns, so an unusual
> secret can get through. Read a retro before you share it with anyone.

## Install

Needs Python 3.10+, [Claude Code](https://claude.com/claude-code) and pipx, a tool that installs Python programs.
If you don't have pipx yet ("command not found: pipx"), [get it first](#get-pipx).

```bash
pipx install git+https://github.com/devtudorsirbu/retrobrief
```

Then turn it on. This shows you what it changes in Claude Code's settings, asks first, and keeps a copy of the old file:

```bash
retrobrief setup
```

And write your first notes. This also shows you its plan and asks first:

```bash
retrobrief retro --new
```

That's all: from now on, Claude gets offered your notes when they fit. `retrobrief setup --remove` turns it off again.

### Get pipx

On a Mac with [Homebrew](https://brew.sh):

```bash
brew install pipx
```

On Ubuntu 24.04 or newer:

```bash
sudo apt install pipx
```

For other systems, see [pipx's own guide](https://pipx.pypa.io/stable/how-to/install-pipx.html). Then let your terminal find
the programs that pipx installs:

```bash
pipx ensurepath
```

**Open a new terminal window** and go on with the first step above.

pipx puts the `retrobrief` command in `~/.local/bin`. Without pipx, `pip install` with the same address works inside a
virtual environment. From a clone, `python3 -m retrobrief` runs it without installing.

## Quick start

```bash
retrobrief list                                     # recent sessions; ✓ = has a retro, ↻ = went on after it
retrobrief retro 3f2a9c1e                           # write a retro of one session
retrobrief retro --new                              # retros for your 5 newest finished sessions
retrobrief retro --new --project shop               # the same, only for projects with "shop" in their folder
retrobrief brief "the login test fails after a merge"   # see the notes Claude would be offered
retrobrief search login test                        # search your retros
retrobrief show 3f2a9c1e                            # print one retro
```

`retrobrief doctor` checks that it all works, and tells you what to fix if it doesn't.

Session ids can be shortened to their first characters, as long as only one session matches.

`retro --new` lists what it will do and asks before making any model calls:

```text
$ retrobrief retro --new
Skipped: 1 changed in the last 10 minutes (may still be running).
Will write 2 retros with claude (sonnet), 2 model calls:
  7b1e40c2    412 steps  wp-shop           Fix a WordPress child theme after an update
  91d3aa05    276 steps  orders            Rework the order page's activity cards
Continue? [y/N]
```

It skips sessions under 20 steps, and sessions changed in the last 10 minutes, which may still be
running. A session that already has a retro is skipped too, unless you went on with it for 20 steps or
more. Then the retro is brought up to date.

Sessions that a program started are skipped as well, such as `claude -p` in a script or a reviewer that
another agent runs. If you want a retro of one, ask for it by its id.

A session of 2,000 steps or more needs a longer log, so its retro costs about twice as much. The list
marks these sessions with "long session: about twice the price".

Without `--project` it looks at the sessions of all your projects, whichever folder you are in. All
retros go into one library, so check the projects in the list before you say yes.

**Your corrections are kept.** An update starts from the retro as it is now, with any changes you made
by hand. The version before it is saved in the `old` folder next to your retros, which Claude is never
offered.

## Example

A retro has these sections:

```markdown
## Goal            what the person wanted
## Outcome         worked / partly / not, and why
## Steps that worked   exact commands, files and settings
## Dead ends       what failed, why, and what to do instead
## Reusable tips   what was found out about the project, and what to apply next time
```

`brief` prints what Claude would receive for a task: one line for each retro that may fit, with
its date, the line that fits best and the file to read. Claude opens the file if it fits:

```text
$ retrobrief brief "the login test fails with 401 after I merged main"
Retrobrief: notes from past sessions that may fit this task. Each file holds one session's dead ends and tips. (…)
- "Fix a login test broken by a merge" (2026-12-01): Fix the login test that started failing after merging main. From the note: "The 401 came from an old session cookie in the test data, not from the merge." Tags: testing, auth, merge. File: /Users/you/.retrobrief/retros/3f2a9c1e-77b0-4c1d-9e52-0d6a1b8f4e21.md

$ retrobrief brief "write a haiku about autumn"
No retro matches this task.
```

## Options

| Command | Option | Meaning |
|---|---|---|
| `list` | `--project TEXT` | only session folders whose name contains TEXT |
| `list` | `--limit N` | how many sessions to show (default 20) |
| `retro` | `--provider claude\|glm` | which model to use (default `claude`) |
| `retro` | `--model NAME` | model name (default `sonnet` for Claude, `glm-5.3` for GLM) |
| `retro` | `--force` | rewrite a retro from scratch, without looking at the one you have |
| `retro` | `--new` | write retros for recent finished sessions without one, and update those of sessions you went on with |
| `retro` | `--project TEXT` | with `--new`: only session folders whose name contains TEXT |
| `retro` | `--limit N` | with `--new`: at most N retros (default 5) |
| `retro` | `--min-steps N` | with `--new`: skip sessions with fewer steps, or fewer new steps since their retro (default 20) |
| `retro` | `--yes` | with `--new`: don't ask before calling the model |
| `search` | `--limit N` | how many results (default 5) |
| `setup` | `--remove` | turn Retrobrief off again; your notes stay |
| `setup` | `--yes` | don't ask before changing the settings |
| `doctor` | `FOLDER` | the project to check (default: the folder you are in) |
| `report` | `--days N` | how many days to look back (default 7) |
| `report` | `--project TEXT` | only session folders whose name contains TEXT |

| Environment variable | Default | Meaning |
|---|---|---|
| `RETROBRIEF_HOME` | `~/.retrobrief/retros` | where retros are saved |
| `RETROBRIEF_SESSIONS_DIR` | `~/.claude/projects` | where Claude Code keeps session transcripts |
| `RETROBRIEF_STATE_DIR` | `~/.retrobrief/briefed` | which retros each session was already offered |
| `GLM_API_KEY` | (none) | key for `--provider glm` |

## Automatic briefings (Claude Code hook)

`retrobrief hook` is a Claude Code `UserPromptSubmit` hook. Each time you send a prompt, it
searches your retros locally (about 0.1 s, no model call) and offers Claude up to 3 that may
fit, one line each: the title, the goal, and the line of the note that fits your message best, if it says
more. Claude reads the file of any that fits before it starts. If nothing matches,
the hook adds nothing.

**Why offers, not whole notes?** Two tasks in one project share most of their words, so word
matching often picks a note about something else. Claude knows what your task is about, so it
chooses better, and a note that doesn't fit costs one line instead of a page.
[The study guide](docs/HOW_RETROBRIEF_WORKS.md#offers-instead-of-notes) has the measurements.

**A retro is normally offered once per session,** and Claude is told that the list holds for
later tasks too. It is offered again only if a later message fits it much better: at least 50%, and 1.5
times as well as before. So a note that came up in passing is there again when you get to its topic. The hook
keeps a small file per session in `~/.retrobrief/briefed` and deletes files older than 30 days.

- A retro is offered if it shares at least one topic word with your prompt and covers at least 20%
  of it, or of the best part of a long prompt. A long task is matched in parts of about 16 words,
  so one relevant paragraph is enough.
- A short follow-up later in a session (25 words or fewer) needs 50%. It usually goes on with a
  task Claude already has, such as "now try it on the phone layout". The first prompt the hook
  searches in a session keeps the 20% rule, and so does a pasted error, even a single line such
  as `TypeError: items is undefined`. If the hook can't tell whether a prompt is the first, it
  treats it as the first.
- Everyday words such as "fix", "build" and "start" are not topic words, so "please fix it" brings in
  nothing. Neither are file endings such as ".md". Once you have 20 retros, a word found in 30% or
  more of them counts as an everyday word too: in a repo where most sessions use a worktree,
  "worktree" says nothing about the task.
- Filler words such as "the" and "please" are ignored, and so are single letters, stack-trace
  lines and the words "claude" and "code", which nearly every retro of a Claude Code session
  contains.
- Only what you type is searched. Text that Claude Code adds in front of your message, such as its browser
  instructions, is ignored, and so are messages nobody typed: reports of helper agents, messages from other
  sessions, scheduled tasks and the summary of a long conversation.
- Prompts under 3 words and slash commands are skipped.
- Notes can be out of date, so Claude is told to trust the project's own docs and code over a
  note that disagrees with them.
- It never blocks a prompt. Errors go to stderr and the prompt continues.
- Retrobrief's own `claude -p` calls set `RETROBRIEF_CHILD=1`, so the hook skips them.

### Turn it on for all your projects

```bash
retrobrief setup
```

It adds a hook and a permission to `~/.claude/settings.json` and leaves everything else in there alone. If it can't
fully read the file, it changes nothing. Did you turn Retrobrief on for a single project before? Then take it out of that
project's settings, or it searches twice there. To do it by hand, add this:

```json
{
  "permissions": {
    "allow": ["Read(~/.retrobrief/retros/**)"]
  },
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [ { "type": "command", "command": "$HOME/.local/bin/retrobrief hook", "timeout": 10 } ] }
    ]
  }
}
```

**The permission lets Claude read your retros, and only those, without asking.** Without it, Claude
Code asks you before Claude opens a retro, because the folder is outside your project. In
headless runs (`claude -p`) it refuses.

Use the path that `command -v retrobrief` prints, if it differs. A full path works even when
Claude Code was started from an app whose `PATH` doesn't include `~/.local/bin`. To turn it
off, run `retrobrief setup --remove`, or remove both entries.

### Check that it works

```text
$ cd ~/code/shop
$ retrobrief doctor
Retrobrief in ~/code/shop

✓ Hook: on for this folder, in ~/.claude/settings.json
✓ Notes: 44 notes in ~/.retrobrief/retros
✓ Test: the hook offers the right note for "Rework the order page's activity cards", in 0.1 s
! Permission: Claude has to ask you before it reads a note.
    Allow it with: retrobrief setup. It adds Read(~/.retrobrief/retros/**) to permissions.allow in ~/.claude/settings.json.
✓ Sessions: 212 in ~/.claude/projects
✓ Writing notes: Claude Code is installed
✓ Use: last search 24 Dec 2026, 11:05; last offer 24 Dec 2026, 10:41

It works. The lines with ! are worth a look.
```

It says how to fix each problem it finds. It changes nothing and makes no model call.

### See if Claude uses the notes

```text
$ retrobrief report --project shop
Notes in the last 7 days, in folders with "shop" in their name

  12 sessions you worked in
  9 where the hook searched your notes
  7 with offers: 15 offers of 9 different notes
  3 where Claude opened a note

How often Claude opened each note it was offered:
   2 of 3  4f1c9a27  Rework the order page's activity cards
   1 of 1  b80d3e55  Fix the discount code in the cart
   0 of 4  91ac07de  Move the cart button on phones
  …
```

Then it lists the sessions where Claude opened a note, and the notes that were never offered. The hook doesn't
search in sessions from before you turned it on, or where you only typed commands or very short messages, so
compare with the second line and not the first. It counts what is in Claude Code's own session files, so it works
for past weeks too, and makes no model call. It can't tell
whether a note was of any use: for that, look at the sessions it lists.

### Or for one project

Put the same entry in that project's `.claude/settings.json`. To keep the project's retros
separate, set `RETROBRIEF_HOME` in the command:

```json
"command": "RETROBRIEF_HOME=\"$CLAUDE_PROJECT_DIR/.retrobrief/retros\" $HOME/.local/bin/retrobrief hook"
```

Those retros are inside the project, so Claude needs no extra permission to read them.

This repository does that for itself in `.claude/settings.json`, running from the clone with
`python3 -m retrobrief hook`. Claude Code asks you to trust a folder before it runs that
folder's hooks, so if you open this repository in Claude Code, that hook is what you are
trusting.

## Other coding agents

Retrobrief is built for Claude Code. It reads Claude Code's session files, writes retros
through `claude -p` (or the GLM API), and briefs Claude through Claude Code's
`UserPromptSubmit` hook.

The retros themselves are plain Markdown files, and `brief` prints plain text. So you can use
them with any agent: run `retrobrief brief "<task>"` and paste the result into Cursor, Codex,
Gemini CLI or anything else that can read files, or paste a whole retro from `retrobrief show`. Some other agents now have prompt hooks of their own, so
adapters for their session files and hooks are possible. Contributions are welcome.

## How it works

1. **Parse** (`retrobrief/transcript.py`): read the session's `.jsonl` file. Keep your prompts,
   the agent's replies, tool calls and their results. Drop hidden reasoning, sub-agent chatter
   and the text Claude Code adds to your turn (reminders, background-task notices, browser and
   IDE context). Mark Claude Code's summaries after compacting, so the model doesn't read them
   as your words.
2. **Redact** (`retrobrief/redact.py`): remove API keys, tokens, passwords, cookies, private keys and
   email addresses before anything leaves your machine.
3. **Condense** (`retrobrief/digest.py`): shorten long outputs. If the session is still too long,
   keep what teaches the most: your messages, what the agent reported back, what failed and why, and
   Claude Code's own recaps.
4. **Write** (`retrobrief/retro.py`): ask the model for a retro in a fixed format, and save it
   as Markdown with a small header (session id, title, project, first and last step, tags).
5. **Search** (`retrobrief/search.py`): rank retros with BM25, with title and tag matches
   weighted above the body. Forms of one word ("fail", "fails", "failed", "failing") count
   as the same word. The hook matches your prompts in its own way, described
   [above](#automatic-briefings-claude-code-hook).

With the default provider, Retrobrief runs `claude -p` with no tools and no session saving, so
writing a retro never edits files or adds new sessions to your history. The call uses your
normal login but leaves out your plugins, skills, connectors and `CLAUDE.md`, which a retro
doesn't need.

## Privacy

- Redaction is a safety net, not a guarantee: it catches common key formats only. Read a
  retro before you share it.
- `--provider claude` sends the condensed log to Anthropic through your own Claude Code login.
  `--provider glm` sends it to Z.ai.
- A session can hold text from web pages or other people. The model is told not to pass on orders from such
  text, but that is no guarantee either.
- Retros are plain files in `RETROBRIEF_HOME`, with earlier versions in its `old` folder. Delete them
  whenever you like.

## Tests

```bash
python3 -m unittest
```

GitHub Actions runs them on Python 3.10 to 3.14, on Linux and macOS, and checks that the
installed `retrobrief` command works.

## How well does it work on your repo?

`baseline/run.py` replays the prompts you typed in one repo through the hook, in time order. It
asks Claude which of the offered notes it would read, then asks you whether those would have
helped. Run it from inside that repo, from a clone of this one:
`python3 /path/to/retrobrief/baseline/run.py`. It asks before making any model calls and keeps
its results in `~/.retrobrief/baseline/`, so you can compare versions.

`baseline/compare.py` shows what a change to the hook does. It replays the messages of your last days through
an older version and this one, and lists the offers that are new and those that are gone. It calls no model:
`python3 baseline/compare.py --against <commit> --project my-app --days 8`.

## Background

Built from scratch in one evening, 13 December 2026, then tuned on real use. The idea is
simple: an agent should start each task with the lessons of the sessions before it.
See [BUILD_LOG.md](BUILD_LOG.md) for how it was built, and
[docs/HOW_RETROBRIEF_WORKS.md](docs/HOW_RETROBRIEF_WORKS.md) for a guided tour of the code.

## License

MIT. See [LICENSE](LICENSE).
