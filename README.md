# session-map

**English** · [简体中文](README.zh-CN.md)

[![test](https://github.com/weiwenlan/session-map/actions/workflows/test.yml/badge.svg)](https://github.com/weiwenlan/session-map/actions/workflows/test.yml)
[![release](https://img.shields.io/github/v/release/weiwenlan/session-map?color=c8102e)](https://github.com/weiwenlan/session-map/releases)
[![license](https://img.shields.io/badge/license-MIT-555)](LICENSE)
![GitHub Copilot CLI plugin](https://img.shields.io/badge/GitHub%20Copilot%20CLI-plugin-24292f)
![tested on macOS and Windows](https://img.shields.io/badge/tested%20on-macOS%20·%20Windows-555)

**Pick up any long Copilot conversation from one page: what was decided, what's waiting for you, and the branches you never took.**

<p align="center"><img src="assets/hero-en.gif" width="720" alt="A session-map page: the brief at the top, then the conversation map. Clicking a step shows its result; clicking a dashed leaf shows an option the AI offered that was never taken up."></p>

A plugin for [GitHub Copilot CLI](https://github.com/github/copilot-cli) and the Copilot app. Say **"open session map"** in a conversation, and it writes a live page about that conversation: the outcome in one line, what was decided and why, what is waiting for you, the files and commands it produced, and a top-down map of where the conversation branched. Options the AI offered that you never took up stay on the map as dashed leaves, one click away from picking them up again. The page updates after every answer, and only in conversations you switch on.

```shell
copilot plugin install weiwenlan/session-map
```

Then say **open session map** in any conversation. Before the first build, the agent tells you what it will cost: session-map uses your own Copilot AI credits.

**Tested blind.** Every change to the layout had to beat the previous layout on real conversations before it shipped. Fresh AI readers, not told which page was which, picked the one that got them back up to speed, and model judges answered held-out questions about each conversation from the page alone:

| Round | Change | Readers who preferred it | Questions answered from the page |
|---|---|---:|---:|
| 1 | One-page brief instead of one card per question | **12 of 12** | 68% vs 70% |
| 2 | Labelled full paths, final numbers first, dated to-dos | **17 of 18** | **75%** vs 64% |
| 3 | Each item in one place only, key decisions first | **10 of 15** | 73% vs 75% |

18 real conversations, three readers each: [method, results and caveats](docs/EVALUATION.md). The conversation map came after round 3 and has not had a blind round of its own.

## What's on the page

| Part | What it tells you |
|---|---|
| **Header** | What the conversation achieved, in one line, and the few numbers that drove its decisions |
| **Now** | Whose turn it is, what is still running, and what you are waiting for |
| **To do** | Decisions for you and things to do, dated items first. Each is a question with a recommendation and the exact words to tell the AI |
| **Decisions** | What was decided, why, and what was given up |
| **Conversation map** | Topics side by side, each topic's branches as columns, time running down. Click a step for its result and the original turn; click a dashed leaf for the turn that offered it and a sentence to paste back to the AI |
| **Outputs** | Files, pages, links and commands the conversation produced, with full paths you can copy |

Nothing is made up. Every decision, to-do, number and date carries a quote from the conversation that code checks word for word, and every option on the map must match the AI's actual answer in that turn. Anything that can't be found is dropped.

| The brief | The conversation map | Side panel, dark mode |
|---|---|---|
| <img src="assets/brief-en.png" alt="The first screen: title, key numbers, Now, and the to-do list with dated items"> | <img src="assets/map-en.png" alt="The conversation map with branches as columns, dashed leaves for options never taken up, and the current step marked Now"> | <img src="assets/panel-dark-en.png" alt="The same page at side-panel width in dark mode"> |

*The demo conversation is fictional (moving a WordPress blog to Astro). It is in [`examples/`](examples/), with the commands to build its page yourself.*

## Install

```shell
copilot plugin install weiwenlan/session-map
```

Once it is listed in the awesome-copilot marketplace (built into Copilot CLI), you can also install it with:

```shell
copilot plugin install session-map@awesome-copilot
```

Check with `copilot plugin list`. Copilot CLI shows a deprecation warning for direct installs from a repository; marketplace installs are the long-term path. To update later: `copilot plugin update session-map`.

**Requirements**
- GitHub Copilot CLI, signed in. Tested with 1.0.115 on Windows and 1.0.123 on macOS.
- Python 3.9 or later: `python3` on macOS and Linux; the `py` launcher or `python` on Windows.
- Nothing else. The plugin uses only the Python standard library.

## Use

| Say in a conversation | What happens |
|---|---|
| open session map · 开脉络 | The agent first tells you what the first build will cost. Then it switches this conversation on and opens the page. |
| close session map · 关脉络 | Updates stop, and the page server stops showing this conversation. Its files stay; open session map brings the page back. |
| is the session map up to date? · 脉络页怎么样了 | How far the page is and what it has cost so far. |
| rebuild the session map · 重新整理脉络 | Builds the page again from the first turn, after telling you the cost. |

Where the page opens:
- **Copilot app**: in the side panel.
- **Terminal**: in your default browser, at `http://127.0.0.1:<port>/?s=<conversation id>`.

While a build runs, the page shows its progress. After that it updates by itself after each answer, usually within a minute.

### Commands you can run yourself

```text
python3 <plugin>/engine/sd.py <command> [conversation id]      (Windows: py -3 …)
```

| Command | What it does |
|---|---|
| `on [--lang zh\|en] [--tier quality\|economy]` | Switch a conversation on and show its page |
| `off` | Switch it off: updates stop and the page is no longer served (its files stay) |
| `status` | How far the page is, and its cost so far |
| `estimate` | Expected cost and time of the first build |
| `url`, `open` | Print the page address, or open it |
| `rebuild` | Build the page again from turn 1 (the conversation must be switched on) |
| `serve`, `stop` | Start or stop the local page server |
| `doctor [--model-check]` | Check Python, the Copilot CLI, folders and the server; with `--model-check`, also make one tiny model call |

Without an id, the command acts on the current conversation (`COPILOT_AGENT_SESSION_ID`, which is set inside a Copilot conversation).

### Settings

All settings are optional. They go in `<COPILOT_HOME>/session-map/config.json`; `COPILOT_HOME` defaults to `~/.copilot`.

```json
{
  "port": 47862,
  "models": {"quality": "claude-opus-5.5", "economy": "claude-sonnet-5.5"},
  "first_tier": "quality",
  "update_tier": "economy",
  "every": 3,
  "language": "auto",
  "timezone": "",
  "child_home": "auto",
  "open_browser": true
}
```

- **port**: the first port tried. If another program holds it, the next free one is used, up to 20 further. The port in use is written to `server.json`.
- **models**: the model behind each tier. If your plan does not offer one, Copilot's default model is used instead, and that is remembered for an hour.
- **every**: an update runs as soon as you have sent a message, or after this many new turns. Reports from other sessions wait until enough turns have piled up.
- **timezone**: an IANA name. Empty means your computer's local time, which is also the fallback when Python has no time-zone data, as can happen on Windows.
- **child_home**: where model calls run.
  - `isolated`: a separate Copilot home with no plugins, hooks or MCP servers.
  - `shared`: your own home, with plugins turned off for the call.
  - `auto`: isolated first, then shared if the separate home cannot sign in.

### Page language

The page follows the conversation's language; Chinese and English are supported.

How the language is chosen:
1. `--lang` when switching on.
2. The `language` setting.
3. The language the page was first built in, so it never switches mid-conversation.
4. Otherwise, detection on **your own messages only**. Code, links and paths are removed first. The page is Chinese if there are at least as many Chinese characters as Latin words; otherwise it is English, which is also the choice for every other language.

The prompts themselves are written in Chinese; see [docs/PROMPTS.md](docs/PROMPTS.md) for what each one does and how English output is enforced.

## Cost

**session-map uses your own Copilot AI credits.** It makes its own model calls through your Copilot CLI and your plan, and only for conversations you switched on. Before every first build the agent shows an estimate, and it asks you to confirm when the estimate is above 600 credits.

| | Measured |
|---|---|
| First build, quality models (the default): reads the whole conversation | Short conversations of 6–8 turns: 161–239 credits, 3½–4½ minutes.<br>12 turns (the demo in [`examples/`](examples/)): 259–282 credits, 6–7 minutes.<br>20–60 turns: about 250–750 credits, 8–23 minutes (development measurements).<br>About 130 turns: about 900 credits, 21 minutes. |
| First build, economy models (`--tier economy`) | About half of a quality build. Measured: 63–73 credits for a 2-turn conversation. |
| Each later update (economy models) | 13–23 credits and 20–30 seconds for one new turn; 30–40 credits for a batch of three. |
| Conversations you did not switch on | 0. The hook exits at once. |

`sd.py estimate` prints the same estimate the agent shows: credits ≈ 197 × U^0.383, where U is the conversation's size in thousands of rough tokens. It was fitted on nine measured builds, all within ±20%.

## Privacy

- **Your conversation is sent to Copilot's model again.** To write the page, session-map passes the text of the conversation to the model through your own Copilot CLI and account: your questions, the answers, and your answers to forms. It is sent nowhere else.
- **The page server listens on 127.0.0.1 only.**
  - It answers only requests addressed to `127.0.0.1` or `localhost`, which blocks DNS rebinding.
  - It never lists conversations; a page needs the conversation id.
  - It serves a conversation only while it is switched on: the page, the original turns behind `#n` and the build status each check `files/digest.on` on every request. For any other id it answers only "not switched on", the same whether or not that conversation exists, and reads none of its files.
  - Opening a link in your browser (`/api/open`) needs a token that changes every time the server starts, plus a same-origin request, and it accepts only `http(s)` URLs.
- **Where things are stored**:
  - The only file written into a conversation's folder is the switch, `files/digest.on`.
  - Pages, caches, logs and the separate model home are in `<COPILOT_HOME>/session-map/`.
  - A model reply that could not be read is kept in `<COPILOT_HOME>/session-map/failed/` for diagnosis (the newest 20). It contains text from the conversation.
  - What you have already seen on a page (for the New / Changed marks) is kept in that browser's local storage only.
  - When the separate home is created, only your login name is copied into it, never a token.
  - Each model call's own session folder is deleted when the call ends.
- **No recursion.** Model calls run with `SESSION_MAP_CHILD=1`, and the plugin's hook does nothing there. In the separate home the plugin is not even loaded.

## Supported platforms and known limits

| Platform | Status |
|---|---|
| macOS | Tested end to end: Copilot CLI 1.0.123, Python 3.15 (unit tests also on 3.9); the page in Chromium, Firefox and WebKit (the app panel's engine) at 420/720/1200 px, light and dark |
| Windows 11 | Tested end to end: Copilot CLI 1.0.115, Python 3.13 (`py -3`), hook run by PowerShell 7 |
| Linux | Unit tests run in CI; not tested end to end. It uses the same code paths as macOS. |

Known limits:
- **Hooks and `copilot -p`.** The page updates from an `agentStop` hook. Copilot CLI runs plugin hooks in interactive sessions and in the Copilot app. In non-interactive `copilot -p` runs, CLI 1.0.115 on Windows does not run plugin hooks at all; 1.0.123 on macOS does. Without the hook, an open page still catches up on its own (it polls every 15 seconds), or you can run `sd.py rebuild`.
- **Cost of long conversations.** A first build of a long conversation is expensive, about 900 credits for 130 turns.
- **English pages.** They come from Chinese prompts plus an English output directive and a check that rewrites any leftover Chinese. In tests, English pages had no Chinese at all. Conversations in other languages get English pages.
- **The page server** stops after 12 hours without requests. It starts again with the next hook, `sd.py serve`, or when you switch a conversation on.
- **Charts** are simple data charts drawn in CSS; there are no images.

## Tests

- **Unit tests**: `python3 tests/test_run.py`, `tests/test_flow.py`, `tests/test_writer.py`, `tests/test_i18n.py` and `tests/test_server.py` (the page server's switch-on gate, on a real local server). They make no model calls and need only the standard library. CI runs them on Linux, macOS and Windows.
- **End to end**: `python3 tests/smoke.py [--acp]` runs in a scratch Copilot home: install, a first build of a fixture conversation, and the hook and page-server gates with three real turns. It costs about 250–350 credits.

## Uninstall

```shell
copilot plugin uninstall session-map
```

Then delete the data folder `<COPILOT_HOME>/session-map`:
- macOS / Linux: `rm -rf ~/.copilot/session-map`
- Windows: `Remove-Item -Recurse $HOME\.copilot\session-map`

Optionally, also delete the switch files `session-state/*/files/digest.on`.

## License

[MIT](LICENSE) © 2026 weiwenlan
