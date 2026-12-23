# Build log

Timebox: one evening, Sunday 13 December 2026.
Steps in the order below.
Started from an empty folder. Python standard library only.
Built under the name Recall and renamed to Retrobrief in step 15; the steps below use the new names.

| # | Step |
|---|---|
| 1 | Checked tools: Python 3.14, Claude Code 2.1 with `claude -p --no-session-persistence --tools ""`. Inspected the transcript record types. |
| 2 | Tests first, then the transcript parser and secret redaction. 14 tests. |
| 3 | Tests first, then the session digest (token budget, keep start and end) and retro generation. 22 tests. |
| 4 | BM25 search, Claude and GLM providers, and the `list` / `retro` / `search` / `show` commands. 33 tests. |
| 5 | First run on real sessions. Found that titles came from injected system text and the project column was unclear. Fixed both, test first. |
| 6 | First real retro: a 144-step session became a useful retro in 13 seconds. |
| 7 | The model now writes a clean title. Search snippets skip headings. 35 tests. |
| 8 | Made four retros from real sessions; searches ranked the right one first. Scanned the retros for emails and keys: none. |
| 9 | README, then an independent code review: 2 HIGH, 5 MEDIUM, 4 LOW findings, no CRITICAL. |
| 10 | Fixed all HIGH and MEDIUM findings and the cheap LOW ones, a failing test first for each: the session title and home folder were sent unredacted; JSON-style keys, URL passwords, Basic auth, Stripe/npm/Hugging Face tokens and JWTs got past redaction; file names came from transcript content; broken records, stray Markdown files and `../` ids could crash or mislead. 51 tests. |
| 11 | Remade the four real retros; searches still rank the right one first, and no home paths or emails appear in any retro. |
| 12 | Added `retrobrief hook`, a project-only Claude Code `UserPromptSubmit` hook that adds matching retro tips to Claude's context, with a loop guard for Retrobrief's own `claude -p` calls. Pipe-tested with real retros, then confirmed in a fresh headless session that Claude received the note. 60 tests. |
| 13 | Fixed hook false positives: filler words ("the", "for", "please") made unrelated retros score up to 6.50. Added a stop-word list to search and raised the hook threshold from 3.0 to 5.0, tuned on 9 real prompts (relevant ≥ 8.06, irrelevant ≤ 3.95). 63 tests. |
| 14 | Fixed a second hook false positive, found live: a 26-word chatty prompt scored 6.15 against an unrelated retro by adding up many weak word matches. The hook now also needs 0.45 points per distinct prompt word, tuned on 14 real prompts (relevant ≥ 0.57 per word, irrelevant ≤ 0.34). 65 tests. |
| 15 | Renamed Recall to Retrobrief: playbooks became retros, `make` became `retro`, and a new `brief` command prints the briefing the hook would give Claude for a task. 67 tests. |
| 16 | Fixed a third hook false positive, found live: a message scored 5.08 on "claude", "code" and a stray "s". Search now treats "claude" and "code" as filler words and ignores single letters; the message scores 1.25 and all 16 real prompts behave correctly. 69 tests. |
| 17 | Release prep: a `pyproject.toml` with a `retrobrief` command (install with pipx), a user-level hook in the README, each retro briefed at most once per session (state per session, pruned after 30 days), and a GitHub Actions workflow for Python 3.10 to 3.14 on Linux and macOS. 76 tests. |
| 18 | `retro --new` writes retros for the newest finished sessions without one (default 5, at least 20 steps, skipping sessions changed in the last 10 minutes), lists them and asks before any model call; one failed session doesn't stop the rest. Briefings now show each session's date. Previewed on 210 real sessions in 0.4 s with no model calls. 86 tests. |
| 19 | Fixes from a review of the first release, a failing test first for each. Search now counts forms of a word as one ("fails", "failed", "failing"). It found nothing for the README's own example "the login test fails after a merge", against a retro that said "tests failed after merging". The hook's fixed score cut-offs drifted as the library grew: in a test library of 502 retros, an unrelated retro scored 9.08 on "old" and "page" alone. They are replaced by one cut-off on strength, a score as a share of the best score possible for the prompt (0.25). An independent code review then found that strength still faded in a library whose retros share words, and that stemming made "theme" and "notes" look like filler words. Both were fixed, test first: prompt words no retro contains now count at the library's average idf. The transcript parser now drops the text Claude Code adds to a user turn and labels compaction summaries. In 60 real sessions, prompt events fell from 2,695 to 2,111, and 87 summaries no longer read as the person's words. 99 tests. |
| 20 | Tested on a real repo with `baseline/run.py`, which replays past prompts through the hook: 86 briefings for 1,496 prompts, and none of the 8 rated ones helped. "please fix it" matched on "fix" alone, one retro made up 76 of the 86, and the length limit cut the tips off every time. The hook now needs three topic words in common (two if one is in the title or tags), ignores everyday words such as "fix" and "build" as evidence, and judges a long prompt on its best part. Briefings show whole lessons, the ones about the prompt first. On an invented project kept out of the tuning, helpful briefings rose from 20% to 54% and wrong ones fell from 58 to 11, while lessons found fell from 15 to 13 of 19. 116 tests. |
| 21 | Second round on the same repo: 34 briefings instead of 86, neither of the two rated ones helped. File endings such as ".md" and the verb a title starts with no longer count as something in common, and a word repeated in several names counts once. On an invented project full of long handover tasks this barely helps: 10 of 31 briefings were useful, against 10 of 35 before. Matching on words has reached its limit there. 120 tests. |
| 22 | The hook now offers up to 3 retros in one line each (title, date, goal, tags, file), and Claude reads the ones that fit. Word matching only has to find candidates: one shared topic word and 20% of the prompt covered. In 22 real `claude -p` sessions on an invented project kept out of the tuning, Claude read the right note for 12 of 12 tasks that needed one, and 4 needless notes on the other 10. Reading retros outside the project needs one allow rule, now in the README. `baseline/run.py` asks Claude which notes it would read before asking you whether they helped, and keeps both sets of answers. 110 tests. |
| 23 | Leaner model calls: `claude -p` now runs with `--safe-mode` and a one-line system prompt, so it no longer loads plugins, skills and connectors. Around the text itself that is 1,274 tokens instead of 61,348 in a setup with many connectors. Three real retros written both ways had the same sections and much the same lessons, for 77% fewer tokens and 17% less cost. `--bare` was not an option, because it doesn't accept a Claude subscription login, and skipping the settings files broke a login helper set there. 113 tests. |
| 24 | Fewer offers on the real repo, now with 44 retros. Of the 21 notes Claude would read, 5 helped. Most of the others came on short follow-ups to a task Claude already had, or matched on words most sessions there use. A short follow-up (25 words or fewer, after the session's first search, no pasted error) now needs a strength of 0.5, and with 20+ retros a word in 30% of them counts as an everyday word. On the same 1,363 prompts, offers fell from 385 to 256, all 6 helpful notes are still offered, and 9 of the 16 needless reads are gone. Requiring two shared topic words as well lost a helpful note, so it was left out. `baseline/run.py` keeps Claude's own ratings apart from yours. 125 tests. |

## Decisions

- **Standard library only.** No install step, nothing to break during a demo.
- **Claude Code as the default model.** The session data already lives with that provider,
  and the user is already signed in. GLM is optional (`--provider glm`).
- **Redact before sending.** Keys, tokens, passwords and emails are removed from the digest,
  not only from the output.
- **Keep the start and end of long sessions.** The goal is stated at the start and the
  outcome at the end; the middle is the most expendable part.
