# session-map

**A live one-page map of a GitHub Copilot CLI conversation, built only in the conversations where you ask for it.**

Say **"open session map"** (or **"开脉络"**) in a conversation. session-map writes a page about that conversation, shows it in the Copilot app's side panel or in your browser, and updates it after every answer. A week later, that page alone tells you how to pick up the work:

- **The header**: what the conversation achieved, in one line, and the few numbers that drove its decisions.
- **Now**: whose turn it is, what is still running, and what you are waiting for.
- **To do**: decisions for you to make, things to do and dated items. Each is a question with a recommendation and the exact words to tell the AI.
- **Decisions**: what was decided, why, and what was given up.
- **Conversation map**: a top-down tree of the topics, the branches each one grew, and where each branch got to. Options the AI offered that you never took up hang off the tree as dashed leaves. Click a step to see its result; the original turn is one more click away.
- **Outputs**: the files, pages, links and commands the conversation produced, with full paths you can copy.

Conversations you have not switched on are never touched and cost nothing.

> 中文说明见文末 · [Chinese section below](#中文说明)

## Screenshots

**English page, first screen.** The title, key numbers, "Now", and the to-dos with their questions, recommendations and the words to tell the AI:

<img src="docs/screenshot-en.png" width="540" alt="The first screen of an English page: title, three key numbers, the Now box and the to-do list">

**The conversation map.** Topics sit side by side, each branch of a topic is a column, and time runs down. The red card is where the conversation is now. Scroll to zoom and drag to pan; click a step to see what you asked and what came of it:

<img src="docs/screenshot-map-en.png" width="600" alt="The conversation map: the main topic with its branches as columns, a second topic to the right, and the current step marked Now">

**中文页面首屏.** The same layout in Chinese. Below the decisions, the map lists 还没聊的分支: options the AI offered that were never taken up.

<img src="docs/screenshot-zh.png" width="540" alt="中文页面首屏：标题、现在、要你做的、定了什么、对话走向">

All three pages were built by the plugin from the synthetic test conversations in `tests/fixtures/`.

## Install

```shell
copilot plugin install weiwenlan/session-map
```

Once it is listed in the awesome-copilot marketplace (built into Copilot CLI), you can install it with:

```shell
copilot plugin install session-map@awesome-copilot
```

Check with `copilot plugin list`. Copilot CLI shows a deprecation warning for direct installs from a repository; marketplace installs are the long-term path.

**Requirements**
- GitHub Copilot CLI, signed in. Tested with 1.0.115 on Windows and 1.0.123 on macOS.
- Python 3.9 or later: `python3` on macOS and Linux; the `py` launcher or `python` on Windows.
- Nothing else. The plugin uses only the Python standard library.

## Use

| Say in a conversation | What happens |
|---|---|
| open session map · 开脉络 | The agent first tells you what the first build will cost. Then it switches this conversation on and opens the page. |
| close session map · 关脉络 | Updates stop. The page stays readable. |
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
| `off` | Switch it off; the page stays |
| `status` | How far the page is, and its cost so far |
| `estimate` | Expected cost and time of the first build |
| `url`, `open` | Print the page address, or open it |
| `rebuild` | Build the page again from turn 1 |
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
| First build, quality models (the default): reads the whole conversation | Short conversations of 6–8 turns: 161–239 credits, 3½–4½ minutes.<br>20–60 turns: about 250–750 credits, 8–23 minutes (development measurements).<br>About 130 turns: about 900 credits, 21 minutes. |
| First build, economy models (`--tier economy`) | About half of a quality build. Measured: 63–73 credits for a 2-turn conversation. |
| Each later update (economy models) | 13–23 credits and 20–30 seconds for one new turn; 30–40 credits for a batch of three. |
| Conversations you did not switch on | 0. The hook exits at once. |

`sd.py estimate` prints the same estimate the agent shows: credits ≈ 197 × U^0.383, where U is the conversation's size in thousands of rough tokens. It was fitted on nine measured builds, all within ±20%.

## Privacy

- **Your conversation is sent to Copilot's model again.** To write the page, session-map passes the text of the conversation to the model through your own Copilot CLI and account: your questions, the answers, and your answers to forms. It is sent nowhere else.
- **The page server listens on 127.0.0.1 only.**
  - It answers only requests addressed to `127.0.0.1` or `localhost`, which blocks DNS rebinding.
  - It never lists conversations; a page needs the conversation id.
  - Opening a link in your browser (`/api/open`) needs a token that changes every time the server starts, plus a same-origin request, and it accepts only `http(s)` URLs.
- **Where things are stored**:
  - The only file written into a conversation's folder is the switch, `files/digest.on`.
  - Pages, caches, logs and the separate model home are in `<COPILOT_HOME>/session-map/`.
  - When the separate home is created, only your login name is copied into it, never a token.
  - Each model call's own session folder is deleted when the call ends.
- **No recursion.** Model calls run with `SESSION_MAP_CHILD=1`, and the plugin's hook does nothing there. In the separate home the plugin is not even loaded.

## Supported platforms and known limits

| Platform | Status |
|---|---|
| macOS | Tested: Copilot CLI 1.0.123, Python 3.15 (unit tests also on 3.9); Chromium, Firefox and WebKit (the app panel's engine) at 420/720/1200 px, light and dark |
| Windows 11 | Tested: Copilot CLI 1.0.115, Python 3.13 (`py -3`), hook run by PowerShell 7 |
| Linux | Not tested. It uses the same code paths as macOS. |

Known limits:
- **Hooks and `copilot -p`.** The page updates from an `agentStop` hook. Copilot CLI runs plugin hooks in interactive sessions and in the Copilot app. In non-interactive `copilot -p` runs, CLI 1.0.115 on Windows does not run plugin hooks at all; 1.0.123 on macOS does. Without the hook, an open page still catches up on its own (it polls every 15 seconds), or you can run `sd.py rebuild`.
- **Cost of long conversations.** A first build of a long conversation is expensive, about 900 credits for 130 turns.
- **English pages.** They come from Chinese prompts plus an English output directive and a check that rewrites any leftover Chinese. In tests, English pages had no Chinese at all. Conversations in other languages get English pages.
- **The page server** stops after 12 hours without requests. It starts again with the next hook, `sd.py serve`, or when you switch a conversation on.
- **Charts** are simple data charts drawn in CSS; there are no images.

Tests: `python3 tests/test_run.py`, `test_flow.py`, `test_writer.py` and `test_i18n.py` make no model calls. `python3 tests/smoke.py [--acp]` is the end-to-end check in a scratch Copilot home: install, a first build of a fixture, and the hook gate with three real turns. It costs about 250–350 credits.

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

---

## 中文说明

**session-map（脉络页）**：在一段 Copilot 对话里说“开脉络”，就给这段对话生成一页实时纪要。页面显示在 Copilot App 的右侧面板，或者你的浏览器里；之后每轮回答结束都会自动更新。

页面内容：
- 这段对话做成了什么，定了哪些事、为什么。
- 等你拍板或去办的事，每件写成问句，附建议和可以直接对 AI 说的话。
- 一张从上往下分叉的“对话走向”图：聊了哪几件事，每件分出哪几条线，哪些选项还没聊。点一步就能看那一问的结果。
- 产出的文件、页面、链接和命令。

没开脉络的对话一概不动、不花钱。

**安装**：`copilot plugin install weiwenlan/session-map`。进入 awesome-copilot 之后，也可以用 `copilot plugin install session-map@awesome-copilot` 安装。需要已登录的 Copilot CLI 和 Python 3.9 以上，不依赖别的。

**怎么用**

| 你说 | 结果 |
|---|---|
| 开脉络 | 先报预计花费，再打开页面 |
| 关脉络 | 停止更新，页面保留 |
| 脉络页怎么样了 | 查看进度和已花费 |
| 重新整理脉络 | 从第 1 轮重新生成 |

**花费**：**用的是你自己的 Copilot AI credits。**
- 首次生成（质量档）：短对话实测 161–239 credits；20–60 轮约 250–750；约 130 轮约 900。
- 之后每次增量：一轮约 13–23 credits。
- 预估超过 600 credits 时，会先问你。

**语言**：页面跟随对话语言，支持中文和英文。只看你自己说的话，去掉代码、链接和路径后，汉字数不少于英文单词数就出中文页，否则出英文页。也可以在开脉络时指定，或者在设置里固定。

**隐私**
- 对话内容会再发给 Copilot 的模型做整理。
- 本地服务只绑定 127.0.0.1。
- 数据都在 `<COPILOT_HOME>/session-map/`，对话目录里只多一个开关文件 `files/digest.on`。

**已知限制**：Windows 上的 Copilot CLI 1.0.115 在 `copilot -p` 非交互模式下不运行插件 hook。交互会话和 Copilot App 里正常；页面开着时，它也会自己补上更新。

**卸载**：`copilot plugin uninstall session-map`，然后删除 `~/.copilot/session-map`。

**许可证**：MIT。
