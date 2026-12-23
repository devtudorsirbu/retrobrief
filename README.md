# Retrobrief

**Retros for your coding agent: turn finished Claude Code sessions into lessons, and brief
Claude with them before similar work.**

Every coding-agent session holds hard-won knowledge: the command that finally worked, the
three things that didn't, the setting nobody documents. Then the session ends and the lesson
is gone, and the next session walks into the same dead ends.

Retrobrief works in two steps:

- **Retro, looking back.** It reads a finished Claude Code session and writes a short retro:
  the goal, the outcome, the steps that worked, the dead ends and reusable tips.
- **Briefing, looking ahead.** When you start similar work, a Claude Code hook gives Claude the
  matching retros before it begins, so it can skip known dead ends. If nothing matches, it
  adds nothing.

The lessons stay out of `CLAUDE.md`, which Claude loads in every session. Claude gets a
lesson only when your prompt matches it.

Everything stays on your machine, apart from the condensed, redacted session log sent to the
model you choose when you write a retro.

> **Redaction is best-effort.** Retrobrief removes common key, token, password and email
> formats before anything leaves your machine, but it matches patterns, so an unusual
> secret can get through. Read a retro before you share it with anyone.

## Install

Needs Python 3.10+ and [Claude Code](https://claude.com/claude-code). No other dependencies.

```bash
pipx install git+https://github.com/devtudorsirbu/retrobrief
```

`pipx` puts the `retrobrief` command on your path, usually in `~/.local/bin`. Plain
`pip install git+https://github.com/devtudorsirbu/retrobrief` works too. From a clone, `python3 -m retrobrief` runs it
without installing.

## Quick start

```bash
retrobrief list                                     # recent sessions; ✓ = has a retro
retrobrief retro 3f2a9c1e                           # write a retro of one session
retrobrief retro --new                              # retros for your 5 newest finished sessions
retrobrief brief "the login test fails after a merge"   # see the briefing Claude would get
retrobrief search login test                        # search your retros
retrobrief show 3f2a9c1e                            # print one retro
```

Then turn on [automatic briefings](#automatic-briefings-claude-code-hook), so Claude gets
them without you asking.

Session ids can be shortened to their first characters, as long as only one session matches.

`retro --new` lists what it will do and asks before making any model calls:

```text
$ retrobrief retro --new
Skipped: 1 changed in the last 10 minutes (may still be running).
Will write 2 retros with claude (sonnet), 2 model calls:
  7b1e40c2    412 steps  Fix a WordPress child theme after an update
  91d3aa05    276 steps  Rework the dashboard's activity cards
Continue? [y/N]
```

It skips sessions that already have a retro, sessions under 20 steps, and sessions changed
in the last 10 minutes, which may still be running.

## Example

A retro has these sections:

```markdown
## Goal            what the person wanted
## Outcome         worked / partly / not, and why
## Steps that worked   exact commands, files and settings
## Dead ends       what failed, and what to do instead
## Reusable tips   up to five things to apply next time
```

`brief` prints what Claude would receive for a task. It shows only the tips, dead ends and
outcome, because those change what Claude does next, plus the date of each session, so
Claude can weigh how current a lesson is:

```text
$ retrobrief brief "the login test fails with 401 after I merged main"
Retrobrief briefing: lessons from similar past sessions. Use them if they apply; ignore them if not.

### Fix a login test broken by a merge (session 3f2a9c1e, 2026-12-01)
Reusable tips:
- When a test flips to 401 right after a merge, diff the auth headers before touching tokens.
Dead ends:
- Regenerating the test token did nothing: the token was fine, the header name was wrong.
Outcome: Worked. The merge renamed the auth token header, so the API answered 401.

$ retrobrief brief "write a haiku about autumn"
No retro matches this task well enough to brief on.
```

## Options

| Command | Option | Meaning |
|---|---|---|
| `list` | `--project TEXT` | only session folders whose name contains TEXT |
| `list` | `--limit N` | how many sessions to show (default 20) |
| `retro` | `--provider claude\|glm` | which model to use (default `claude`) |
| `retro` | `--model NAME` | model name (default `sonnet` for Claude, `glm-5.3` for GLM) |
| `retro` | `--force` | rewrite a retro that already exists |
| `retro` | `--new` | write retros for recent finished sessions that don't have one |
| `retro` | `--limit N` | with `--new`: at most N retros (default 5) |
| `retro` | `--min-steps N` | with `--new`: skip sessions with fewer steps (default 20) |
| `retro` | `--yes` | with `--new`: don't ask before calling the model |
| `search` | `--limit N` | how many results (default 5) |

| Environment variable | Default | Meaning |
|---|---|---|
| `RETROBRIEF_HOME` | `~/.retrobrief/retros` | where retros are saved |
| `RETROBRIEF_SESSIONS_DIR` | `~/.claude/projects` | where Claude Code keeps session transcripts |
| `RETROBRIEF_STATE_DIR` | `~/.retrobrief/briefed` | which retros each session was already briefed with |
| `GLM_API_KEY` | (none) | key for `--provider glm` |

## Automatic briefings (Claude Code hook)

`retrobrief hook` is a Claude Code `UserPromptSubmit` hook. Each time you send a prompt, it
searches your retros locally (about 0.1 s, no model call). If one matches well, it adds the
same briefing that `brief` prints to Claude's context before Claude starts. If nothing
matches well, it adds nothing.

**Each retro is briefed at most once per session.** If you send ten prompts about the same
bug, Claude gets that lesson with the first one only, so it costs tokens once. A later
prompt can still bring in a different retro. The hook keeps a small file per session in
`~/.retrobrief/briefed` and deletes files older than 30 days. After Claude Code compacts a
long conversation, a lesson briefed earlier is not repeated.

- At most 2 retros and 1,500 characters per briefing. If a retro doesn't fit, the lessons that
  share words with your prompt go first, each one whole, with the path of the full retro.
- A retro must have enough in common with your prompt: three topic words, or two if one is in
  its title or tags. Everyday words such as "fix", "build" and "start" don't count as topic
  words, so "please fix it" brings in nothing. Neither do file endings such as ".md", nor the verb a
  title starts with.
- It must also cover at least 40% of the prompt, or of the best part of a long prompt. A long
  task is matched in parts of about 16 words, so one relevant paragraph is enough.
- Filler words such as "the" and "please" are ignored, and so are single letters, stack-trace
  lines and the words "claude" and "code", which nearly every retro of a Claude Code session
  contains.
- Prompts under 3 words and slash commands are skipped.
- It never blocks a prompt. Errors go to stderr and the prompt continues.
- Retrobrief's own `claude -p` calls set `RETROBRIEF_CHILD=1`, so the hook skips them.

### Turn it on for all your projects

Add this to `~/.claude/settings.json`, merging it with any hooks you already have:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [ { "type": "command", "command": "$HOME/.local/bin/retrobrief hook", "timeout": 10 } ] }
    ]
  }
}
```

Use the path that `command -v retrobrief` prints, if it differs. A full path works even when
Claude Code was started from an app whose `PATH` doesn't include `~/.local/bin`. To turn it
off, remove that entry.

### Or for one project

Put the same entry in that project's `.claude/settings.json`. To keep the project's retros
separate, set `RETROBRIEF_HOME` in the command:

```json
"command": "RETROBRIEF_HOME=\"$CLAUDE_PROJECT_DIR/.retrobrief/retros\" $HOME/.local/bin/retrobrief hook"
```

This repository does that for itself in `.claude/settings.json`, running from the clone with
`python3 -m retrobrief hook`. Claude Code asks you to trust a folder before it runs that
folder's hooks, so if you open this repository in Claude Code, that hook is what you are
trusting.

## Other coding agents

Retrobrief is built for Claude Code. It reads Claude Code's session files, writes retros
through `claude -p` (or the GLM API), and briefs Claude through Claude Code's
`UserPromptSubmit` hook.

The retros themselves are plain Markdown files, and `brief` prints plain text. So you can use
them with any agent: run `retrobrief brief "<task>"` and paste the briefing into Cursor,
Codex, Gemini CLI or anything else. Some other agents now have prompt hooks of their own, so
adapters for their session files and hooks are possible. Contributions are welcome.

## How it works

1. **Parse** (`retrobrief/transcript.py`): read the session's `.jsonl` file. Keep your prompts,
   the agent's replies, tool calls and their results. Drop hidden reasoning, sub-agent chatter
   and the text Claude Code adds to your turn (reminders, background-task notices, browser and
   IDE context). Mark Claude Code's summaries after compacting, so the model doesn't read them
   as your words.
2. **Redact** (`retrobrief/redact.py`): remove API keys, tokens, passwords, private keys and email
   addresses before anything leaves your machine.
3. **Condense** (`retrobrief/digest.py`): shorten long outputs. If the session is still too long,
   keep its start and end and drop the middle.
4. **Write** (`retrobrief/retro.py`): ask the model for a retro in a fixed format, and save it
   as Markdown with a small header (session id, title, project, date, tags).
5. **Search** (`retrobrief/search.py`): rank retros with BM25, with title and tag matches
   weighted above the body. Forms of one word ("fail", "fails", "failed", "failing") count
   as the same word. The hook uses a stricter match, described
   [above](#automatic-briefings-claude-code-hook).

With the default provider, Retrobrief runs `claude -p` with no tools and no session saving, so
writing a retro never edits files or adds new sessions to your history.

## Privacy

- Redaction is a safety net, not a guarantee: it catches common key formats only. Read a
  retro before you share it.
- `--provider claude` sends the condensed log to Anthropic through your own Claude Code login.
  `--provider glm` sends it to Z.ai.
- Retros are plain files in `RETROBRIEF_HOME`. Delete them whenever you like.

## Tests

```bash
python3 -m unittest
```

GitHub Actions runs them on Python 3.10 to 3.14, on Linux and macOS, and checks that the
installed `retrobrief` command works.

## How well does it work on your repo?

`baseline/run.py` replays the prompts you typed in one repo through the hook, in time order,
and asks whether each briefing would have helped. Run it from inside that repo, from a clone of
this one: `python3 /path/to/retrobrief/baseline/run.py`. It asks before making any model calls
and keeps its results in `~/.retrobrief/baseline/`, so you can compare versions.

## Background

Built from scratch in one evening, 13 December 2026, then tuned on real use. The idea is
simple: an agent should start each task with the lessons of the sessions before it.
See [BUILD_LOG.md](BUILD_LOG.md) for how it was built, and
[docs/HOW_RETROBRIEF_WORKS.md](docs/HOW_RETROBRIEF_WORKS.md) for a guided tour of the code.

## License

MIT. See [LICENSE](LICENSE).
