# session-map（脉络页）

[English](README.md) · **简体中文**

[![test](https://github.com/weiwenlan/session-map/actions/workflows/test.yml/badge.svg)](https://github.com/weiwenlan/session-map/actions/workflows/test.yml)
[![release](https://img.shields.io/github/v/release/weiwenlan/session-map?color=c8102e)](https://github.com/weiwenlan/session-map/releases)
[![license](https://img.shields.io/badge/license-MIT-555)](LICENSE)
![GitHub Copilot CLI plugin](https://img.shields.io/badge/GitHub%20Copilot%20CLI-plugin-24292f)
![tested on macOS and Windows](https://img.shields.io/badge/tested%20on-macOS%20·%20Windows-555)

**再长的 Copilot 对话，一页接上：定了什么、等你做什么，还有哪些分支没聊。**

<p align="center"><img src="assets/hero-zh.gif" width="720" alt="脉络页：上面是简报，下面是对话走向图。点一步看它的结果；点虚线叶子，看 AI 提过、但还没聊的选项。"></p>

一个给 [GitHub Copilot CLI](https://github.com/github/copilot-cli) 和 Copilot App 用的插件。在对话里说 **“开脉络”**，它就为这段对话写一页实时纪要：一句话结论、定了什么和为什么、等你做的事、产出的文件和命令，还有一张从上往下分叉的对话走向图。AI 提过、你没接着聊的选项，以虚线叶子留在图上，点一下就能接着聊。每轮回答结束后自动更新，只在你打开的对话里生效。

```shell
copilot plugin install weiwenlan/session-map
```

装好后，在任意对话里说 **开脉络**。第一次生成前，agent 会先告诉你预计花多少：session-map 用的是你自己的 Copilot AI credits。

**做过盲测。** 页面布局的每一次改动，都要先在真实对话上赢过上一版才上线。全新上下文的 AI 读者不知道哪版是哪版，挑出更能让自己快速接上工作的那一页；模型评审只看页面，回答关于这段对话的留出问题：

| 轮次 | 改了什么 | 选新版的读者 | 只看页面答得出的问题 |
|---|---|---:|---:|
| 1 | 一页简报，取代每个问题一张卡片 | **12 / 12** | 68% 对 70% |
| 2 | 路径完整带标签、最终数字放前面、待办按日期排 | **17 / 18** | **75%** 对 64% |
| 3 | 每件事只出现一次、关键决定放前面 | **10 / 15** | 73% 对 75% |

18 段真实对话，每段 3 位读者：[方法、结果和局限](docs/EVALUATION.md)（英文）。对话走向图是第 3 轮之后加的，还没有单独做过盲测。

## 页面上有什么

| 部分 | 告诉你什么 |
|---|---|
| **页首** | 这段对话做成了什么（一句话），以及左右决定的几个数字 |
| **现在** | 轮到谁、还有什么在跑、在等什么 |
| **要你做的** | 等你拍板的事和要你去办的事，带日期的排在前面。每件都写成问句，附建议和可以直接对 AI 说的话 |
| **定了什么** | 定了什么、为什么、放弃了什么 |
| **对话走向** | 话题左右并排，每个话题的子线各占一列，时间从上往下。点一步看那一问的结果和原文；点虚线叶子，看它是哪一轮提出的，并拿到一句可以贴回给 AI 的话 |
| **产出清单** | 对话产出的文件、页面、链接和命令，路径完整，可以复制 |

不编内容。每条决定、待办、数字和日期都带对话原文引文，由程序逐字核对；走向图上的每个选项，都必须能在那一轮 AI 的回答里找到原文。找不到的一律丢掉。

| 简报 | 对话走向 | 侧边面板 · 深色 |
|---|---|---|
| <img src="assets/brief-zh.png" alt="首屏：标题、关键数字、现在、按日期排的待办"> | <img src="assets/map-zh.png" alt="对话走向图：子线分列，虚线叶子是没聊的选项，红色标出现在"> | <img src="assets/panel-dark-zh.png" alt="同一页在侧边面板宽度下的深色模式"> |

*示例对话是虚构的（把 WordPress 博客搬到 Astro），放在 [`examples/`](examples/)，里面有自己生成这一页的命令。*

## 安装

```shell
copilot plugin install weiwenlan/session-map
```

进入 awesome-copilot marketplace（Copilot CLI 内置）之后，也可以这样装：

```shell
copilot plugin install session-map@awesome-copilot
```

用 `copilot plugin list` 确认。直接从仓库安装时，Copilot CLI 会显示一条弃用提示；长期来看走 marketplace 安装。以后更新：`copilot plugin update session-map`。

**需要**
- 已登录的 GitHub Copilot CLI。Windows 上测过 1.0.115，macOS 上测过 1.0.123。
- Python 3.9 或以上：macOS 和 Linux 用 `python3`；Windows 用 `py` 启动器或 `python`。
- 不需要别的。插件只用 Python 标准库。

## 怎么用

| 在对话里说 | 结果 |
|---|---|
| 开脉络 · open session map | agent 先报第一次生成的预计花费，然后打开这段对话的开关和页面 |
| 关脉络 · close session map | 停止更新，页面服务也不再显示这段对话。文件还在，再说“开脉络”页面就回来 |
| 脉络页怎么样了 · is the session map up to date? | 页面整理到了哪一轮，到目前花了多少 |
| 重新整理脉络 · rebuild the session map | 先报花费，再从第 1 轮重新生成 |

页面在哪打开：
- **Copilot App**：右侧面板。
- **终端**：默认浏览器，地址是 `http://127.0.0.1:<port>/?s=<对话 id>`。

生成期间，页面会显示进度。之后每轮回答结束都会自动更新，通常一分钟以内。

### 可以自己运行的命令

```text
python3 <plugin>/engine/sd.py <command> [对话 id]      （Windows：py -3 …）
```

| 命令 | 作用 |
|---|---|
| `on [--lang zh\|en] [--tier quality\|economy]` | 打开一段对话的开关，并显示它的页面 |
| `off` | 关掉开关：停止更新，页面不再提供（文件保留） |
| `status` | 页面整理到哪一轮，到目前花了多少 |
| `estimate` | 第一次生成的预计花费和用时 |
| `url`、`open` | 打印页面地址，或直接打开 |
| `rebuild` | 从第 1 轮重新生成（对话要开着） |
| `serve`、`stop` | 启动或停止本地页面服务 |
| `doctor [--model-check]` | 检查 Python、Copilot CLI、目录和服务；加 `--model-check` 时再做一次很小的模型调用 |

不给 id 时，命令作用于当前对话（`COPILOT_AGENT_SESSION_ID`，在 Copilot 对话里会自动设置）。

### 设置

所有设置都是可选的，写在 `<COPILOT_HOME>/session-map/config.json`；`COPILOT_HOME` 默认是 `~/.copilot`。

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

- **port**：先试的端口。被别的程序占用时，依次往后找空闲端口，最多再试 20 个。实际用的端口写在 `server.json`。
- **models**：每一档用的模型。你的套餐里没有这个模型时，改用 Copilot 的默认模型，并记住一小时。
- **every**：你发了新消息就更新；或者攒够这么多轮新内容再更新。其他 session 发来的回报，要等攒够轮数才更新。
- **timezone**：IANA 时区名。留空表示用电脑的本地时间；Python 没有时区数据时（Windows 上可能出现）也退回本地时间。
- **child_home**：模型调用在哪个 Copilot home 里跑。
  - `isolated`：单独的 Copilot home，不带插件、hook 和 MCP 服务器。
  - `shared`：你自己的 home，调用时关掉插件。
  - `auto`：先用单独的 home；它登录不上时，再改用 shared。

### 页面语言

页面跟随对话的语言，支持中文和英文。

按以下顺序决定：
1. 开脉络时给的 `--lang`。
2. 设置里的 `language`。
3. 这一页第一次生成时用的语言，所以对话中途不会变。
4. 都没有时，**只看你自己说的话**：先去掉代码、链接和路径，汉字数不少于英文单词数就出中文页，否则出英文页。其他语言的对话也出英文页。

提示词本身是中文写的；每个提示词做什么、英文输出怎么保证，见 [docs/PROMPTS.md](docs/PROMPTS.md)（英文）。

## 花费

**session-map 用的是你自己的 Copilot AI credits。** 它通过你的 Copilot CLI 和你的套餐自己调用模型，而且只为打开了开关的对话调用。每次第一次生成前，agent 都会先给出预估；预估超过 600 credits 时，会先问你。

| | 实测 |
|---|---|
| 第一次生成，质量档模型（默认）：读完整段对话 | 6–8 轮的短对话：161–239 credits，3.5–4.5 分钟。<br>12 轮（[`examples/`](examples/) 里的示例）：259–282 credits，6–7 分钟。<br>20–60 轮：约 250–750 credits，8–23 分钟（开发期测量）。<br>约 130 轮：约 900 credits，21 分钟。 |
| 第一次生成，省钱档模型（`--tier economy`） | 约为质量档的一半。实测 2 轮对话 63–73 credits。 |
| 之后每次增量（省钱档） | 一轮新内容 13–23 credits、20–30 秒；三轮一批 30–40 credits。 |
| 没打开开关的对话 | 0。hook 立刻退出。 |

`sd.py estimate` 给出的预估和 agent 报的一样：credits ≈ 197 × U^0.383，U 是对话的大小（以千为单位的粗略 token 数）。它由 9 次实测拟合，误差都在 ±20% 以内。

## 隐私

- **对话内容会再发给 Copilot 的模型。** 为了写这一页，session-map 通过你自己的 Copilot CLI 和账号，把对话文字发给模型：你的提问、回答，以及你在表单里的回答。不会发到别处。
- **页面服务只监听 127.0.0.1。**
  - 只响应发给 `127.0.0.1` 或 `localhost` 的请求，挡住 DNS rebinding。
  - 从不列出对话；要看某一页，得知道对话 id。
  - 只在对话开着时提供它：页面、`#n` 背后的原始对话和生成进度，每次请求都先检查 `files/digest.on`。其他 id 一律只回“没开”，对话存不存在都是同一个回答，也不读它的任何文件。
  - 在浏览器里打开链接（`/api/open`）需要一个每次启动都会变的 token，还要求同源请求，而且只接受 `http(s)` 地址。
- **东西存在哪**：
  - 写进对话目录的只有开关文件 `files/digest.on`。
  - 页面、缓存、日志和单独的模型 home 都在 `<COPILOT_HOME>/session-map/`。
  - 读不出来的模型回复会留在 `<COPILOT_HOME>/session-map/failed/` 方便排查（只留最新 20 份），里面有对话内容。
  - 页面上“新 / 已变”标记用到的“你看过什么”，只存在那个浏览器的本地存储里。
  - 创建单独的 home 时，只复制你的登录名，从不复制 token。
  - 每次模型调用自己的 session 目录，调用结束就删掉。
- **不会递归。** 模型调用带 `SESSION_MAP_CHILD=1`，插件的 hook 在那里什么都不做。在单独的 home 里，插件根本不会加载。

## 支持的平台和已知限制

| 平台 | 状态 |
|---|---|
| macOS | 完整测过：Copilot CLI 1.0.123，Python 3.15（单元测试也在 3.9 上跑过）；页面在 Chromium、Firefox 和 WebKit（App 面板用的引擎）下，420/720/1200 px、浅色和深色 |
| Windows 11 | 完整测过：Copilot CLI 1.0.115，Python 3.13（`py -3`），hook 由 PowerShell 7 执行 |
| Linux | CI 里跑单元测试；没有完整测过。它和 macOS 走同样的代码路径。 |

已知限制：
- **hook 与 `copilot -p`。** 页面靠 `agentStop` hook 更新。Copilot CLI 在交互会话和 Copilot App 里会运行插件 hook。在非交互的 `copilot -p` 模式下，Windows 上的 CLI 1.0.115 完全不运行插件 hook；macOS 上的 1.0.123 会运行。没有 hook 时，开着的页面也会自己补上（每 15 秒检查一次），或者运行 `sd.py rebuild`。
- **长对话的花费。** 长对话第一次生成很贵，130 轮约 900 credits。
- **英文页。** 英文页由中文提示词加英文输出指令生成，再检查一遍，把残留的中文改写掉。测试里英文页没有出现任何中文。其他语言的对话出英文页。
- **页面服务** 连续 12 小时没有请求就会停止。下一次 hook、`sd.py serve` 或者打开某段对话的开关时会重新启动。
- **图表** 是用 CSS 画的简单数据图，没有图片。

## 测试

- **单元测试**：`python3 tests/test_run.py`、`tests/test_flow.py`、`tests/test_writer.py`、`tests/test_i18n.py` 和 `tests/test_server.py`（在真实的本地服务上检查页面服务的开关门控）。不调用模型，只需要标准库。CI 在 Linux、macOS 和 Windows 上跑。
- **端到端**：`python3 tests/smoke.py [--acp]` 在临时的 Copilot home 里跑：安装、为一段 fixture 对话做第一次生成，再用三轮真实对话检查 hook 和页面服务的门控。大约花 250–350 credits。

## 卸载

```shell
copilot plugin uninstall session-map
```

然后删除数据目录 `<COPILOT_HOME>/session-map`：
- macOS / Linux：`rm -rf ~/.copilot/session-map`
- Windows：`Remove-Item -Recurse $HOME\.copilot\session-map`

需要的话，再删掉各对话里的开关文件 `session-state/*/files/digest.on`。

## 许可证

[MIT](LICENSE) © 2026 weiwenlan
