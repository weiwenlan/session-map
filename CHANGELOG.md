# Changelog

## 0.1.3 — 2026-12-27

- Added: the page marks what is new or changed since you last looked (green "New", amber "Changed"), with a count at the top and "Mark all as read". It remembers what you saw in this browser only; nothing is sent anywhere and no model call is added. The automatic refresh never clears the marks.
- Added: every step on the conversation map has "Ask about this step", which copies a sentence you can paste back to the AI. Nothing is sent for you.
- Fixed: a build no longer fails when the model quotes a phrase with plain `"` inside a JSON string, which is common in Chinese prose; the reply is repaired before a retry is spent. A reply that still cannot be read is kept in `<COPILOT_HOME>/session-map/failed/` (the newest 20), and the retry tells the model where its JSON broke.

## 0.1.2 — 2026-12-15

A security fix for the local page server, from the maintainer review of [github/awesome-copilot#6947](https://github.com/github/awesome-copilot/issues/6947). The prompts, the build pipeline and the hook are unchanged.

- Fixed: `/api/session` returned the original turns of any conversation whose id was known, whether or not it was switched on. The `files/digest.on` switch gated the hook and the builder, but not this route. Now every route that answers about a conversation (its page at `/`, its original turns at `/api/session`, its build status at `/api/status`) checks the switch first, on every request. For any other id the server answers only "not switched on", the same whether or not the conversation exists, and reads none of its files.
- Changed: after you switch a conversation off ("close session map"), its page is no longer served. Its files stay in `<COPILOT_HOME>/session-map/sessions/<id>/`, and switching on again brings the page back.
- Changed: `sd.py rebuild` needs the conversation to be switched on, so it never spends credits on a page the server would not show.
- Changed: the "not switched on" notice takes its language from the `language` setting or from your browser, because the server no longer reads the conversation to pick one.
- Tests: `tests/test_server.py` runs the real server on a scratch home. A conversation that is not switched on gets nothing from any route, and its conversation file is never read; one that is switched on works as before; removing or restoring the switch takes effect on the next request. CI runs it on Linux, macOS and Windows. `tests/smoke.py` checks the same gate against a real, model-built page.

## 0.1.1 — 2026-12-07

A release for first-time visitors, plus two small display fixes in the page template. The prompts, the build pipeline and the hook are unchanged.

- README rewritten for first-time visitors: a demo GIF, badges, the blind-test results and a one-line install near the top. The Chinese README is now a full translation in [`README.zh-CN.md`](README.zh-CN.md), with a language switch at the top of both.
- [`docs/EVALUATION.md`](docs/EVALUATION.md): how the page layout was tested (blind side-by-side reading and held-out questions on 18 real conversations), the results of each round, and what has not been tested.
- [`examples/`](examples/): a fictional demo conversation (moving a WordPress blog to Astro), in English and Chinese. The GIFs and screenshots are built from it.
- CI: unit tests on Linux (Python 3.10 and 3.13), macOS and Windows, plus a manifest check that keeps `plugin.json`, the hook, the skill and this changelog in step.
- Fixed: English pages said "Unpursued branches 5 branchs"; they now say "Unpursued branches 5", and a step's sheet says "branches".
- Fixed: a step's label on the conversation map no longer breaks right before a question mark or other closing punctuation ("Why giscus / ?").

## 0.1.0 — 2026-12-07

First public release.

- Say **open session map** (or **开脉络**) in a Copilot CLI conversation, and session-map writes a one-page brief of it:
  - a one-line outcome and the numbers that drove its decisions;
  - **Now**: whose turn it is and what is still running;
  - **To do**: each item a question with a recommendation and the words to tell the AI, plus dated items in date order;
  - **Decisions**, with why and what was given up;
  - **Outputs**: files, pages, links and commands, with full paths;
  - a top-down **conversation map**: topics side by side, each topic's branches as columns, options the AI offered that were never taken up as dashed leaves, and the current step marked **Now**. Click a step to see its result and the original turn.
- The page updates after each answer through an `agentStop` hook, only in conversations that were switched on. Other conversations cost nothing.
- Before the first build, the agent shows the expected cost, and asks for confirmation when it is above 600 credits. The first build uses the quality models; later updates use the economy models.
- Pages in Chinese or English, following the language of your own messages.
- The page server listens on 127.0.0.1 only, checks the Host header, and opens links in your browser only with a per-start token.
- Tested on macOS (Copilot CLI 1.0.123) and Windows 11 (Copilot CLI 1.0.115, PowerShell 7).
