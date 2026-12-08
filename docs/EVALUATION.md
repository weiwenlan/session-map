# How the page was tested

The page layout was not designed once and shipped. Each change had to win a blind side-by-side test on real conversations before it replaced the previous layout. This file describes how those tests worked, what they found, and what they do not show.

## Summary

| Round | Change tested | Conversations | Readers who preferred the change | Held-out questions answered from the page alone (new vs. old) |
|---|---|---:|---:|---:|
| 1 | A one-page brief (bottom line, "you asked → result" table, decision log, outputs, open items) instead of one card per question with a drawn figure | 4 (readers), 7 (questions) | **12 of 12** | 68.3% vs 69.8% |
| 2 | The readers' fixes: labelled full paths, final numbers first, dated to-dos, status tables for bookings and purchases, "to-do" items written as a question with a recommendation | 6, none seen during development | **17 of 18** | **75.4% vs 63.9%** |
| 3 | Every item in one place only, two or three key decisions near the top, debug files and status questions filtered out | 5, none seen during development | **10 of 15** | 72.7% vs 75.2% |

The conversation map shipped in 0.1.0 was added after round 3; see [What has not been tested](#what-has-not-been-tested).

## Material

- **18 real Copilot conversations**, all the author's own: coding, research, planning, travel and personal admin. They are private, so the numbers above cannot be re-run by others. The demo conversation in [`examples/`](../examples/) is fictional and was not part of any test.
- **Held-out conversations.** Rounds 2 and 3 were judged only on conversations that the page writer had never been run on during development (6 in round 2, 5 new ones in round 3).

## Blind side-by-side reading

For each conversation, both versions of the page were captured as screenshots at 420 px (the width of the Copilot app's side panel), top to bottom with a little overlap.

Each reader was a fresh AI agent (a general-purpose Copilot subagent) with no other context. It was not told which version was which, and the A/B order was randomized per conversation. The reader was asked to take the point of view of the conversation's owner coming back a week later, wanting four things as fast as possible:

1. what I asked;
2. what was finally decided, and why;
3. what I can use right away (links, files, commands);
4. what is still waiting for my decision.

The reader viewed every screenshot of A, then every screenshot of B, and returned scores from 1 to 10 for clarity, focus on what matters, usable right away and information density; an estimate of the minutes needed to understand the page; the three biggest problems of each version, quoting the page; and which version it preferred. Page length earned nothing by itself. There were three readers per conversation.

Mean scores (new / old, out of 10):

| | Round 1 | Round 2 |
|---|---|---|
| Clear | 7.50 / 6.08 | 7.78 / 6.33 |
| Focused on what matters | 7.83 / 5.83 | 7.06 / 7.33 |
| Usable right away | 7.42 / 6.75 | **8.89 / 5.83** |
| Information density | 8.17 / 4.17 | 5.94 / 7.72 |
| Minutes to understand | 3.4 / 7.7 | 5.1 / 3.4 |

Round 2 won on usability but lost density and reading time: the same item showed up in three to five places. That is what round 3 fixed. Its readers preferred the de-duplicated page 10 of 15 times, which only just met the bar set before the round.

## Held-out questions

For each conversation, a model wrote a fixed set of about 40 to 60 questions from the transcript (your messages, the final answers and the files produced). The questions cover what was asked, what was decided and why, numbers and constraints, what changed along the way, and where things are. Each question has a weight: 2 if it is about something you asked, decided or will use later; 1 if it is an engineering detail.

Within each category and weight, the questions were sorted by a hash of their text and split alternately into a development half and a test half. The split is fixed and reproducible. From round 2 on, the page writer never saw the questions of either half. Changes were driven only by the readers' comments, checks against the transcript and deterministic checks of the page.

Three model judges (Claude Opus) answered the test questions from the page's visible text alone: no folded sections, no source turns, no transcript. Each answer scored 1 (key point right), 0.5 (partly right or vague) or 0 (missing or wrong). Coverage is the weighted mean.

| Round | New | Old | Difference |
|---|---:|---:|---|
| 1 | 68.3% | 69.8% | −1.5 points, 95% CI −7.3 to +3.1: a tie |
| 2 | 75.4% | 63.9% | +11.5 points, 95% CI +5.8 to +17.7 |
| 3 | 72.7% | 75.2% | −2.5 points |

## Checks on every build

These run every time a page is built or updated, not only in tests:

- **Every fact is quoted.** Each decision, to-do, number and date carries a quote from the conversation, and code checks it word for word (ignoring Markdown and spacing). A fact whose quote cannot be found never reaches the page. On the map, every option the AI offered must be found in that turn's answer, or it is dropped.
- **Code lays out the page.** Decisions, to-dos, key numbers, dates, checklists and outputs come from one ledger and are placed by code, so an item cannot be repeated or silently dropped. The model writes only the headline, the summary lines and up to three small charts, and code checks those too: no "see above" in place of content, no number without its scope, no old value shown as current.
- **Outputs are real.** A file is listed only if this conversation created, edited or named it and it exists on disk. Debug files and generic folders are filtered out.
- **Page checks in three browser engines.** During development the page was checked in Chromium, Firefox and WebKit (the engine of the Copilot app's panel) at 420, 720 and 1,200 px, in light and dark mode: no overflow, no script errors, every link and control reachable.

## What has not been tested

- **The conversation map.** It replaced the "you asked → result" table after round 3. Each step's result is still on the page (click a step), but the map has had no blind round of its own. Its layout was chosen by the author from three prototypes.
- **People.** The readers and judges are AI models, not people. They see what a person would see, screenshots and visible text, but they may value different things.
- **Other conversations.** 18 conversations from one person is a small sample. Coverage differs a lot from one conversation to the next.

Measured costs are in the [README](../README.md#cost).
