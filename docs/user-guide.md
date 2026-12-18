# 使用说明（新手版）

这份文档假设你没有用过这个项目，甚至不熟悉命令行。照着做即可跑起来。

配套的图形页面：[`docs/index.html`](./index.html) —— 双击用浏览器打开，可以拖入报告 JSON 直接看结果，也能一键加载示例。

---

## 一、这个项目是做什么的

一句话：**你给它一段代码改动（diff），它给你一份结构化的代码评审报告。**

- 输入：`unified diff`，就是 GitHub / GitLab 的 PR 页面里那种带 `+`、`-` 号的补丁文本。
- 输出：`reports/review.json` 和 `reports/review.md`，里面列出问题所在的文件、行号、类别、严重程度、证据和修改建议。
- 特点：不需要数据库，不需要启动服务器；没有 API Key 时能用内置样例离线演示；所有运行过程都记录成可复查的 trace。

它**不能**做的事也要提前说清楚：

- 不是自动改代码的工具，它只给报告和建议；
- 没有真实标注数据集时，内置样例的指标只能证明流程能跑通，不能证明模型效果；
- 真实模型的质量取决于你用的模型和 diff 复杂度，单次结果不代表普遍水平。

---

## 二、你会得到哪些文件

跑完一次评审后，项目根目录会出现：

```text
reports/
├── review.json        # 机器可读的完整报告（重点）
├── review.md          # 给人看的 Markdown 报告
└── <run_id>.json/.md  # 本次运行的独立副本
traces/
└── <run_id>.jsonl     # 运行过程记录，可回放、可复查
```

`run_id` 是这次运行的编号，由 diff 内容算出来。**同一个 diff 再跑一次，编号不变，也不会重复调用模型**。

---

## 三、准备工作

### 1. 安装 Python

需要 **Python 3.11 或更高版本**。

- Windows：到 python.org 下载安装包，安装时勾选 **Add Python to PATH**。
- macOS：`brew install python` 或到官网下载。
- 检查是否装好：

```bash
python --version
```

看到 `Python 3.11.x` 或更高即可。如果提示找不到命令，Windows 可以试 `py --version`。

### 2. 打开终端并进入项目目录

- Windows：开始菜单搜索 **PowerShell**，打开后执行：

```powershell
cd C:\Users\ASUS\Documents\Trae-CN\temp_20261212_01
```

- macOS / Linux：打开“终端”，执行 `cd 你的项目路径`。

> 路径里有空格也没关系，用引号包起来即可。

### 3. 安装项目（只需一次）

```bash
python -m pip install -e ".[dev]"
```

这条命令会把项目装成“可编辑模式”，之后你改代码不用重新安装。看到 `Successfully installed review-runtime` 就成功了。

### 4. 自检（可选，但推荐）

```bash
python -m pytest -q
```

最后一行显示 `205 passed` 之类即表示环境正常。这一步不需要 API Key，也不需要 Docker。

---

## 四、第一次运行（不需要 API Key）

在项目根目录执行：

```bash
python -m review_runtime.cli review --diff review_runtime/evals/fixtures/minimal.diff --group A
```

参数解释：

| 参数 | 含义 |
|---|---|
| `--diff` | 要评审的补丁文件路径 |
| `--group A` | 使用 A 组配置，单角色、最快 |
| `--confirm <TOKEN>` | 确认一次待人工审批的写操作；TOKEN 来自上一次运行输出的确认令牌 |

然后查看报告：

```powershell
Get-Content reports\review.md        # Windows
```

```bash
cat reports/review.md                # macOS / Linux
```

或者直接用浏览器打开 [`docs/index.html`](./index.html)，把 `reports/review.json` 拖进去，会有排版好的卡片视图。

> 没有 Key 时，只有项目自带的样例 diff 有离线回放。拿自己的 diff 跑会报“找不到 trace”，这是正常的，解决方法见第五节。

---

## 五、接入真实模型（评审你自己的代码）

### 1. 准备 API Key

项目使用 **OpenAI 兼容协议**，所以 OpenAI、以及兼容该协议的第三方服务都可以。

### 2. 设置环境变量

Windows PowerShell（只在当前窗口有效）：

```powershell
$env:LLM_API_KEY = "sk-你的密钥"
$env:LLM_MODEL = "gpt-4o-mini"
# 如果用第三方兼容端点，再设置这一行
$env:LLM_BASE_URL = "https://你的端点/v1"
```

macOS / Linux：

```bash
export LLM_API_KEY="sk-你的密钥"
export LLM_MODEL="gpt-4o-mini"
export LLM_BASE_URL="https://你的端点/v1"   # 可选
```

可选变量 `LLM_MODEL_VERIFIER`：给 D 组的 Verifier 单独指定更便宜的模型。

**安全提醒**：不要把密钥写进代码、README、命令历史或提交记录。项目只从环境变量读取。

### 3. 准备你自己的 diff

任选一种方式：

- **从 GitHub PR 页面拿**：在 PR 链接后面加 `.diff`，例如
  `https://github.com/owner/repo/pull/123.diff`，浏览器打开后另存为 `my.diff`。
- **从本地 Git 仓库生成**：

```bash
git diff origin/main...HEAD > my.diff
```

Windows PowerShell 5.1 直接用 `>` 可能写出 UTF-16 文件，导致解析失败。推荐用 Git Bash，或者：

```powershell
cmd /c "git diff origin/main...HEAD > my.diff"
```

### 4. 运行

```bash
python -m review_runtime.cli review --diff my.diff --group B
```

组别怎么选：

| 你的目的 | 推荐组 |
|---|---|
| 第一次试跑、省 token | A |
| 日常评审 | B |
| 希望模型多自查两轮 | C |
| 安全敏感、要独立复核 | D |
| 做对照实验 | Dprime |

想一次跑完五组对比：

```bash
python -m review_runtime.evals.runner --groups A,B,C,D,Dprime --dataset evals/fixtures/sample.yaml --out reports/
python -m review_runtime.evals.metrics --from-trace traces/
```

注意：这个例子用的是**内置样例数据集**，输出会标注“样例数据，非真实评测结果”。真实数据集怎么准备见 [`docs/eval.md`](./eval.md)。

---

## 六、看懂报告

`reports/review.json` 最常用的字段：

| 字段 | 含义 |
|---|---|
| `run_id` | 运行编号，由 diff 算出 |
| `group` | 使用的实验组 |
| `stop_reason` | 结束原因，`completed` 最理想 |
| `findings` | 最终保留的问题列表 |
| `verdicts` | 多角色组的核对结论 |
| `conflicts` | 需要人工裁决的矛盾结论 |
| `metrics` | 步数、token、上下文峰值等运行数据 |

一条 `finding` 长这样：

```json
{
  "file": "app/db.py",
  "line_start": 4,
  "line_end": 4,
  "category": "security",
  "severity": "blocker",
  "evidence": "return db.query(f\"SELECT * FROM users WHERE id = {uid}\")",
  "trigger": "外部可控的 uid 被直接插入 SQL 文本",
  "suggestion": "恢复参数化查询",
  "confidence": 0.98
}
```

字段含义：

- `category`：`bug` / `security` / `performance` / `style`；
- `severity`：`blocker` > `major` > `minor` > `nit`；
- `evidence`：引用的代码证据；
- `trigger`：什么情况下会出问题；
- `suggestion`：怎么改；
- `confidence`：模型自评的置信度。

`stop_reason` 常见取值：

| 取值 | 含义 | 怎么办 |
|---|---|---|
| `completed` | 正常完成 | 看 findings |
| `stuck` | 连续失败触发保护 | 换更大模型或缩小 diff |
| `budget_exceeded` | 超出 token 预算 | 拆小 diff 或调大预算 |
| `needs_human` | 写操作等待确认 | 用输出的一次性令牌 `--confirm <TOKEN>` 重跑 |

---

## 七、常见问题

**Q1：提示 `No trace found for run_id=...`**

没有 API Key，并且 diff 不是内置样例。解决：设置 `LLM_API_KEY`，或先跑内置样例确认环境。

**Q2：报告里 `findings` 是空的**

先看 `stop_reason` 和 `metrics.steps`。若 `stop_reason` 正常但结果为空，可能是这段 diff 确实没有明显问题，或模型没有找到；可以换 C 组（多轮自查）再试。

**Q3：Windows 报编码错误，或 diff 解析失败**

多半是 diff 文件被保存成了 UTF-16 或带了 BOM。用 Git Bash 重新生成，或用 `cmd /c "git diff > my.diff"`。

**Q4：D 组跑一半停下来**

`run_tests`、`post_review_comment` 属于写操作，会暂停等待人工确认，并输出一次性确认令牌。这是安全设计：只有用 `--confirm <TOKEN>` 重跑才会执行；重跑本身不再等于确认。CI / 无人值守环境请设置 `REVIEW_DISABLE_WRITES=1`，写工具会被直接拒绝。

**Q5：想跑 Docker 沙箱测试**

```bash
docker build -t review-runtime-sandbox:py312 -f docker/sandbox.Dockerfile docker
```

或者直接拉取已发布镜像：

```bash
docker pull ghcr.io/lumikk3/review-runtime-sandbox:py312
```

Windows 设置：`$env:REVIEW_DOCKER_IMAGE = "ghcr.io/lumikk3/review-runtime-sandbox:py312"`。

**Q6：怎么确认环境没问题**

```bash
python -m pytest -q
python -m review_runtime.evals.faults --all
```

第二个命令会验证 10 类故障的恢复行为，全部 `expected == actual` 即通过。

---

## 八、进阶功能（暂时用不到可以跳过）

| 功能 | 命令 / 说明 |
|---|---|
| MCP 服务（stdio） | `python -m review_runtime.mcp_server --role orchestrator --data-dir ./.review_data` |
| MCP 服务（HTTP/SSE） | 加 `--transport sse --host 127.0.0.1 --port 8000`，浏览器/客户端连 `GET /sse` |
| A2A AgentCard | `python -m review_runtime.a2a --card` |
| A2A 发消息 | `python -m review_runtime.a2a --request request.json` |
| 技能包 | `skills/code-review-runtime/`，可复制到技能目录 |
| 查看历史运行 | `python -m review_runtime.cli replay --run-id <run_id>` |
| 从 trace 重建报告 | `python -m review_runtime.cli report --run-id <run_id>` |

这些功能的细节见 [README](../README.md)。

---

## 九、术语小抄

| 术语 | 白话解释 |
|---|---|
| diff / patch | 一段代码改动文本，`+` 是新增，`-` 是删除 |
| unified diff | Git 使用的标准 diff 格式，带 `@@ -1,5 +1,6 @@` 这样的行号标记 |
| hunk | diff 里的一个改动片段 |
| token | 模型计费和计量的单位，约等于“字/词”的碎片 |
| trace | 运行过程日志，记录每一步的输入输出，可回放 |
| ReplayClient | 没有 API Key 时用的“假客户端”，按预先录好的响应回放 |
| Finding | 一条结构化问题记录 |
| Verdict | Verifier 对某条 Finding 的核对结论 |
| 组（group） | 六种实验配置 A/B/C/D/Dprime/Dprecision |
| Verifier | 专门复核别人提出的问题是否成立的角色 |

---

## 十、一条命令速查

```bash
# 安装
python -m pip install -e ".[dev]"

# 自检
python -m pytest -q

# 单次评审（无 Key，内置样例）
python -m review_runtime.cli review --diff review_runtime/evals/fixtures/minimal.diff --group A

# 单次评审（真实模型）
python -m review_runtime.cli review --diff my.diff --group B

# 标准五组实验 + 指标（Dprecision 精度消融需显式加入 groups）
python -m review_runtime.evals.runner --groups A,B,C,D,Dprime --dataset evals/fixtures/sample.yaml --out reports/
python -m review_runtime.evals.metrics --from-trace traces/

# 故障恢复验收
python -m review_runtime.evals.faults --all
```

---

有看不懂的地方，优先看报告页 [`docs/index.html`](./index.html) 里的字段说明，再回来看本文章节六。
