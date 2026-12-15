---
name: session-map
description: Opens a live one-page map of the current Copilot conversation (what was asked, what was decided, what is waiting for the user, and a top-down tree of where the conversation branched) and keeps it updated after every answer, only in conversations where the user switches it on. Use when the user says 开脉络 / 打开脉络 / 关脉络 / 关掉脉络 / 重新整理脉络 / 脉络页怎么样了, "open session map", "close session map", "show the session map", "rebuild the session map", or asks for a live summary page of this conversation.
---

# Session map

A page about THIS conversation, served on this computer at `http://127.0.0.1:<port>/?s=<conversation id>`. It is built once from the whole conversation, then updated in the background after each answer, and only for conversations switched on here. Never switch it on for other conversations.

All commands use the helper `sm.py` in this skill's base directory:

- macOS / Linux: `python3 "<skill base directory>/sm.py" <command>`
- Windows: `py -3 "<skill base directory>\sm.py" <command>` (or `python` if `py` is missing)

It finds the current conversation by itself (`COPILOT_AGENT_SESSION_ID`). If you know the id from your session folder (`…/session-state/<id>`), add it as the last argument. Every command prints JSON; reply to the user in their language.

## Open: 开脉络 / open session map

1. If `sm.py status` shows `"page_through"` above 0, the page exists: skip to step 3.
2. Run `sm.py estimate`. Tell the user in one sentence what the first build costs, for example "第一次生成预计 300–520 credits、约 6–12 分钟；之后每次更新约 10–40 credits" / "The first build should take about 300–520 credits and 6–12 minutes; each later update costs about 10–40 credits."
   - If `credits_high` is above 600, ask before going on, and offer the economy tier (`--tier economy`, about 40% of the cost, somewhat less careful).
3. Switch it on:
   - Copilot app (you have the `open_canvas` tool): run `sm.py on --no-open`, then call `open_canvas` with `canvasId: "browser"`, `instanceId: "session-map"`, `input: {"url": <url from the JSON>}`.
   - Terminal only: run `sm.py on`. It opens the system browser. Also print the URL.
   - Add `--lang zh` or `--lang en` only when the user asks for a page language. Otherwise the language follows the conversation. Add `--tier economy` when the user chose the cheaper build.
4. Tell the user:
   - the page shows progress until the first build finishes;
   - after that it updates by itself after each answer, usually within a minute;
   - "关脉络 / close session map" stops it.

## Close: 关脉络 / close session map

Run `sm.py off`. Updates stop and nothing more is spent. The page server also stops showing this conversation (its page and its original turns); the files stay, and 开脉络 / open session map brings the page back.

## Other requests

| User says | Run |
|---|---|
| 脉络页怎么样了 / is the map up to date | `sm.py status`, then report `turns_done` vs `page_through`, `running`, `credits_total` |
| 重新整理脉络 / rebuild the session map | Run `sm.py estimate` and confirm the cost first. Then run `sm.py rebuild` (add `--tier economy` if chosen). It works only while the conversation is switched on; if it is off, offer to switch it on first. |
| 地址 / where is the page | `sm.py url` |
| Something fails | `sm.py doctor`, then show the user the lines marked `BAD` |

## What to tell the user if they ask

- **Cost:** model calls run through the user's own Copilot CLI and use their plan's credits.
- **Privacy:**
  - the conversation text is sent to Copilot's model again to write the page;
  - the page is served only on 127.0.0.1, and only while the conversation is switched on;
  - everything is stored under `<COPILOT_HOME>/session-map/`.
