# 学习通页面自动化工具包（CDP）

> 基于浏览器调试协议（CDP）的页面题目读取与填答脚本，可在获得授权的学习、测试与个人效率场景中使用。
> Python 负责批量读取页面题面并派发鼠标事件；可选的 DSH（DeepSeek Harness）智能体或其他模型只负责生成答案文件。在本地模拟页上，85 题的整卷读取约 **10 ms**，填答约 **5.6 s**。

[English summary](#english-summary) · [快速开始](#2-十分钟快速开始) · [详细教程](#3-详细使用教程) · [故障排查](#6-故障排查-faq) · [边界与合规](#7-边界合规与免责声明)

---

## 1. 这是什么

一个基于 **浏览器调试协议（CDP）** 的轻量工具包，可选配合 **DSH（DeepSeek Harness）** 或其它模型使用：

| 环节 | 常见做法 | 本工具 |
|---|---|---|
| 读题 | 每题截图或由模型读取，再输出下一步动作 | 通过 CDP 的 `Runtime.evaluate` 读取当前页面的 DOM，得到题干、题型、选项与题号 |
| 作答 | 模型逐题选择并点击 | Python 读取 `answers.json`，按 DOM 坐标派发浏览器鼠标事件（`Input.dispatchMouseEvent`） |
| 切题 | 每次由模型定位「下一题」 | 轮询 DOM 变化直到题目切换，不依赖固定等待 |
| 模型的职责 | 同时读题、答案生成与点击 | 只生成答案文本（可离线一次完成，或按题目 ID 映射） |

该实现将点击循环从模型调用中分离出来：页面读取与点击由脚本执行，答案内容由使用者或外部模型提供。

> 本项目不内置答案、不调用答案 API、不破解验证码，也不替用户点击「交卷」。

---

## 2. 前期准备

### 2.1 环境要求

- Windows 10/11（PowerShell 5.1+ 可用；PowerShell 7 更好）
- Python **3.10+**（本机实测 3.13）；`websocket-client` 已内置在 `_vendor/`，**无需联网安装**
- Microsoft Edge 或 Google Chrome（`launch_edge.ps1` 自动寻找常见安装路径）
- 能访问学习通（`i.chaoxing.com`）的网络环境；你自己的学习通账号
- 可选：DSH（DeepSeek Harness）及一个能调用 `pwsh` 工具的智能体。没有 DSH 也能纯命令行手动使用

### 2.2 安装

```powershell
git clone <本仓库地址>
cd dsh-xuexitong-exam-kit
```

不需要 `pip install`。若想使用系统级依赖代替内置版本：

```powershell
pip install -r requirements.txt
```

### 2.3 启动「可调试的独立浏览器」

```powershell
powershell -ExecutionPolicy Bypass -File .\launch_edge.ps1
```

- 它用**独立的 profile** `%LOCALAPPDATA%\fast-cdp-edge-profile`，以 `--remote-debugging-port=9333` 打开新 Edge 窗口，**不会动你平时用的 Edge**（Cookies、书签、插件均隔离）。
- 首次打开后，在这个新窗口里手动登录学习通（扫码/账号都行，登录一次以后 Cookie 会留在独立 profile）。
- 验证调试端口正常：浏览器打开 `http://127.0.0.1:9333/json/version` 能看到 JSON，或

```powershell
python -X utf8 fast_quiz.py tabs --port 9333
```

- 想换端口：`launch_edge.ps1 -Port 9444`（后续命令带上 `--port 9444`）。
- 想用 Chrome：`launch_edge.ps1` 找不到 Edge 时会回退到 Chrome；也可自己改脚本里的 `$candidates`。
- 调试端口只绑定本机 `127.0.0.1`，不要暴露到公网或共享机器。

### 2.4 手动进入考试页面

**由你自己**在学习通里完成所有考前步骤：进入课程 → 考试 → 开始考试 → 通过身份验证/拍照/人脸校验等（如有）→ 到达正式答题页。

注意事项：

1. 仪表盘/考试列表页可能没有题目；答题页才执行 `extract`。
2. 如果页面是「一屏一题」（绝大多数在线考试），最适合自动填答；如果整卷所有题目同时显示在一页，`extract` 可读全卷，但 `fill` 会报错（见限制）。
3. 中途不要关掉这个 Edge 窗口，不要手动切到其它标签页后不切回来。
4. 本工具**不会自动提交**；所有题目填完后，由你检查并手动点击交卷。

### 2.5 （可选）用 DSH 当大脑

在 DSH 里直接对智能体说：

```text
请在浏览器考试页面用 fast-cdp 工具：
1) python -X utf8 fast_quiz.py extract --port 9333 --url-contains chaoxing --out questions.json
2) 读 questions.json，把每道题按题号作答，生成 answers.json（数组，判断题对/错分别写 A/B）
3) python -X utf8 fast_quiz.py fill --port 9333 --answers answers.json --next ".nextDiv a" --verbose
4) 把结果汇总给我确认，不要点交卷。
```

把智能体从「逐题点击」里解放出来之后，它只需一次生成整份答案或分块生成，然后交给脚本。

---

## 3. 详细使用教程

以下假设工作目录在本仓库根目录，调试端口 9333。

### 第 1 步：确认连上了正确的页面

```powershell
python -X utf8 fast_quiz.py tabs --port 9333
```

输出每行 `标签页ID  标题  地址`。确认有一条是学习通答题页。如果有多个标签页，`extract` 时加 `--url-contains chaoxing`。

### 第 2 步：读取整张试卷

```powershell
python -X utf8 fast_quiz.py extract --port 9333 --url-contains chaoxing --out questions.json
```

终端输出：`wrote questions.json: 85 question(s) from https://...`

`questions.json` 结构示例（截断，以下内容为虚构示例）：

```json
{
  "url": "https://.../exam/test/reVersionTestStartNew?...",
  "title": "...",
  "count": 3,
  "questions": [
    {
      "n": 1,
      "id": "100000001",
      "type": "单选题",
      "stem": "示例题干：以下哪一项是浏览器调试协议的常见用途？",
      "options": [
        {"label": "A", "text": "在获得授权的环境中读取页面状态"},
        {"label": "B", "text": "选项二"},
        {"label": "C", "text": "选项三"},
        {"label": "D", "text": "选项四"}
      ],
      "full_name": "1. (单选题, 2.0 分) 标记 示例题干：以下哪一项是浏览器调试协议的常见用途？"
    }
  ]
}
```

字段说明：

- `n`：页面上的题序（1 开始）
- `id`：题目 DOM 的 `data` 属性（学习通内部题目 ID，用于精确映射答案）
- `type`：`单选题` / `多选题` / `判断题` 等
- `stem`：去掉题号与「标记」后的题干
- `options[].label`：页面显示的选项字母（A/B/C/D…），`options[].text`：选项文字
- 一次 `extract` 的快慢：85 题约 **10 ms**（本机实测，含 CDP 往返）

> 如果页面一屏一题：`extract` 只返回当前 1 题；此时可以写少量脚本或用下一节 `fill` 时边填边走。真题卷的整卷结构验证需要整卷预览/打印页（通常不可在考试进行中使用）。

### 第 3 步：准备答案 `answers.json`

支持两种格式：

**格式 A：按题序数组**（最简单，适合整卷一次解完）

```json
["A", "B", "ABD", "B", "A", "C", "..."]
```

- 第 i 个元素对应第 i 道题（**注意是当前答题顺序**，不是纯题号；如果从中间开始，请数清楚顺序）。
- 单选：`"A"`；多选：`"ABD"`（任意顺序字母均可，脚本逐个点击）；判断题：看页面给的选项标签，一般是 `A=对`、`B=错`（**请以 DOM 中实际 label 为准**，不要写 `T/F`）。

**格式 B：题目 ID 映射**（推荐给脚本/模型生成，避免顺序错位）

```json
{
  "886059981": "ABD",
  "886059978": "A",
  "886059996": "B"
}
```

或者带一层 `answers` 包装：`{"answers": {"<id>": "A"}}`。

`fill` 遇到缺 id/空字符串会报错或填空，务必让每道题的 id 都有答案。可以在 fill 前用一小段脚本核对 `questions.json` 里每个 `id` 都在答案里。

### 第 4 步：批量填答

```powershell
python -X utf8 fast_quiz.py fill --port 9333 --url-contains chaoxing --answers answers.json --next ".nextDiv a" --verbose
```

`--verbose` 下每题输出一行 `[38/85] B qid=... 66ms`，最后输出总数、总耗时、平均耗时，并把每题明细（点击坐标、DOM 切换耗时）写入 `answers.result.json`。

脚本每一步做什么：

1. 读取当前唯一一道题（要求页面上恰有 1 个 `.questionLi`）；
2. 对答案字符串中每个字母，查找到对应选项元素：`scrollIntoView` → 取 `getBoundingClientRect` 中心坐标；
3. 用 `Input.dispatchMouseEvent` 发送 `mouseMoved → mousePressed → mouseReleased`（浏览器级可信事件，不是 `element.click()`）；
4. 点「下一题」（默认选择器 `.nextDiv a`），随后**轮询 DOM 直到题目 id / 文本 / URL 变化**才进入下一题（超时默认 6 秒报错停下）。

可调参数：

| 参数 | 说明 | 默认 |
|---|---|---|
| `--port` | 调试端口 | 9333 |
| `--url-contains` | 只连接 URL 包含该串的标签页 | 无（取第一个页面标签） |
| `--next` | 「下一题」按钮选择器 | `.nextDiv a` |
| `--advance-last` | 最后一题也点下一题（可能触发交卷/保存） | 关闭 |
| `--settle-ms` | 每次点击选项后的等待毫秒 | 25 |
| `--verbose` | 打印每题耗时并写明细 JSON | 关闭 |

> 脚本刻意**不点击最后一题的「下一题」**（除非加 `--advance-last`），避免自动交卷。填完后由你检查、提交。

### 第 5 步：检查与提交

- 重新 `extract` 一遍或看页面高亮，确认每题都已选中；
- 打开 `answers.result.json` 对照 `clicked` 数量（多选应等于答案字母数）；
- 确认无误后**手动点击交卷**；
- 任意一道题题号对不上、页面结构变化、超时，脚本会抛错停止，不会乱点下一题。此时先看错误信息再处理。

---

## 4. 基准与自测

仓库自带 85 题本地模拟页基准（只在本机临时浏览器中运行，不访问外部网站）：

```powershell
python -X utf8 bench.py
```

它会：生成 `demo/single.html` / `demo/all.html` → 用独立临时 profile 启动 headless Edge → 测整卷提取、85 题填答（鼠标事件+切题等待）、截图往返 → 输出 `results/benchmark.json`。

本地测试环境实测：

| 指标 | 数值 |
|---|---|
| 整卷提取 85 题（含 CDP 往返） | **10.3 ms** |
| 85 题填答总时间（选项点击 + 下一题 + DOM 变化轮询） | **5.64 s** |
| 平均 / p95 每题 | **66.3 ms / 68.5 ms** |
| 答案记录不符 | **0**（85/85 正确） |
| 单次截图往返（对照） | ~31 ms |
| 真实页面结构样本提取 85 题（单选/多选/判断） | **10.9 ms**（样本仅用于本地验证，不随仓库发布） |

> 5.64 s 是本地模拟页（下一题渲染几乎 0 延迟）的数字；真实网站还要加上每题的渲染/网络等待。它证明的是：**识别与点击管线本身不再是瓶颈**，瓶颈只剩「答案从哪里来」。

---

## 5. 工作原理与目录

```
答题页 DOM ──Runtime.evaluate(一次)──▶ questions.json ──▶ 模型/人一次解完 ──▶ answers.json
                                                                                  │
浏览器 ◀──Input.dispatchMouseEvent(选项/下一题)── Python 循环 ◀── 读 answers.json ────┘
```

使用到的页面选择器（基于真实页面结构样本验证，样本内容不随仓库发布）：

| 用途 | 选择器 |
|---|---|
| 每道题容器 | `.questionLi`（题目 ID 在 `data` 属性） |
| 题型（隐藏字段） | `input[name^="typeName"]` 的 `value` |
| 题干区 | `.mark_name` 及其 `[aria-label]` |
| 每个选项可点击块 | `.answerBg` |
| 选项字母 | `.num_option`（单选/判断）或 `.num_option_dx`（多选） |
| 选项文字 | `.answer_p` |
| 下一题按钮 | `.nextDiv a` |

目录结构：

```text
.
├─ fast_quiz.py        # 命令行：tabs / extract / fill
├─ cdp.py              # 最小 Chrome DevTools Protocol 客户端
├─ launch_edge.ps1     # 以独立 profile + 调试端口启动 Edge/Chrome
├─ bench.py            # 自测：生成 85 题模拟页 + 跑基准
├─ demo/               # 自测生成的模拟页面（可打开看）
├─ results/            # 基准结果 JSON
├─ _vendor/            # 内置 websocket-client（含许可）
├─ requirements.txt    # 可选：系统安装 websocket-client
├─ LICENSE             # MIT
└─ README.md
```

与 DSH / OpenSkydive 的分工：

- **系统级、跨应用、非网页操作**：交给 DSH 的桌面控制工具（例如本机配的 OpenSkydive `openskydive_*`）。
- **网页内部的批量读取和批量点击**：走本项目的 CDP 脚本（`fast_quiz.py`）。
- 如果 DSH 插件里加载了桌面模式提示，可同时使用：先用桌面控制把浏览器打开/切到前台，再用 CDP 批量操作页面。

---

## 6. 故障排查 FAQ

| 现象 | 原因 / 处理 |
|---|---|
| `Connection refused 127.0.0.1:9333` | Edge 不是用 `launch_edge.ps1` 启动的，或端口被占用。先关掉独立 profile 窗口再重跑 `launch_edge.ps1`，或加 `-Port 9444`。 |
| `python: can't open file` | 没在仓库根目录运行；先 `cd` 到本目录。 |
| 找不到 Edge/Chrome | 编辑 `launch_edge.ps1` 开头 `$candidates`，把浏览器 exe 的完整路径加进去。 |
| `websocket` 导入失败 | 确认 `_vendor/` 目录在；或 `pip install websocket-client`。 |
| `no page targets` | 没有打开的页面；确认浏览器窗口还在。 |
| `extract` 返回 0 题或不是考试题 | 当前标签页不是答题页；先 `tabs` 看 URL，用 `--url-contains` 选中考试页；或页面还在加载/在 iframe 里。 |
| `expected exactly 1 .questionLi on live page, got N` | 页面同时显示了多道题（整卷模式）。`fill` 只支持一屏一题，请换回正常考试一题一屏；或自行按 `.questionLi` 改脚本。 |
| `option label not found: X` | 答案字母和页面显示不符，或题型不是选择题。检查 `questions.json` 中该题 `options[].label`；判断题要用 A/B。 |
| `next transition did not happen` | 「下一题」选择器变了/网络慢/出现弹题。看页面是否要关闭弹窗或选择器不同，调整 `--next`；超时即停止，不会乱点。 |
| 多选题只选上一个或标签空 | 请用最新版 `fast_quiz.py`（同时识别 `.num_option` 与 `.num_option_dx`）。 |
| 填空题/简答题/计算题 | 不是 `.answerBg` 选项体系，当前 `fill` 不支持；需扩展或手动填。 |
| 验证码/人脸识别 | 不属于本项目范围，请手动完成。 |
| 页面在 iframe 内 | 当前脚本只查顶层文档；需要自行 `Runtime.evaluate` 切 frame 或让页面在顶层打开。 |

调试小技巧：

```powershell
# 只读查看当前连接到的第一题
python -X utf8 fast_quiz.py extract --port 9333 | Select-Object -First 40
# 检查页面脚本的选择器：在 DevTools Console 输入
document.querySelectorAll('.questionLi').length
```

---

## 7. 边界、合规与免责声明

1. **仅用于学习、研究与个人效率探索**。在考试中使用任何自动化工具前，请先确认该考试/学校/课程的规则允许；因使用本工具产生的任何成绩、纪律或账号后果由使用者自负。
2. 本工具**只提供通用识别与点击自动化**，不提供答案、不代替思考，不绕过监考、人脸识别、防作弊检测或访问控制。
3. **不自动交卷**；最后一步由人确认。
4. 自动生成的答案可能出错，使用前请检查关键题。
5. 调试端口相当于本机浏览器控制权限，请勿暴露到公网；不要把这个 profile 借给他人使用。
6. 本项目与超星学习通、DeepSeek、Microsoft、Google 均无官方关联。
7. 目前公开的端到端基准仅基于本地模拟页；真实页面的提取能力以本地结构样本验证为准，尚未在真实限时考试环境中做端到端基准测试。不同课程/版本的页面结构可能不同。

---

## English summary

**CDP-based quiz page automation kit for Chaoxing (Xuexitong)-style pages.** `fast_quiz.py` reads questions from the DOM through one `Runtime.evaluate` call and fills answers by dispatching mouse events through the Chrome DevTools Protocol. On a local synthetic page with 85 questions, extraction took about 10 ms and filling took about 5.6 seconds. An LLM (optionally coordinated by DSH) may be used only to produce `answers.json`. Launch Edge with a separate debuggable profile via `launch_edge.ps1`, sign in and open the target page manually, extract questions, supply `answers.json`, fill, review, and submit manually. MIT licensed. Use only for research, learning, or efficiency work where automation is permitted; follow the rules of your institution and platform.

---

## License

MIT © 2026 dsh-xuexitong-exam-kit contributors. Vendored `websocket-client` is Apache-2.0; see `_vendor/websocket_client-1.9.2.dist-info/licenses/`.
