# review-runtime

[![ci](https://github.com/lumikk3/review-runtime/actions/workflows/ci.yml/badge.svg)](https://github.com/lumikk3/review-runtime/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

一个面向代码评审的 **Agent Runtime**：把不可控的模型探索收敛成可观测、可恢复、可回放、可评测的循环。输入是 unified diff，输出是带文件、行号、类别、证据和修复建议的结构化报告。

技术主体是运行时而不是 prompt：工具注册与权限、PLAN → ACT → OBSERVE 状态机、上下文预算、结构化错误恢复、多角色黑板、确定性聚合、Trace / 回放 / 审计，以及 MCP / A2A / Docker 沙箱。

## 先看结论（2026-12-18）

- **机制与工程完成度可以作为面试材料**：214 个测试、CI 矩阵、ruff / mypy / 覆盖率门禁、Docker 沙箱、MCP/A2A、Dashboard、回放与审计。
- **真实效果证据开始有 pilot，但仍不够**：确定性回放只证明链路正确；真实模型目前有 `minimal.diff` 五组单次试点、playground 两次运行，以及 8 条 Flask 真实负例单次 pilot（8/8 完成、17 条 finding，其中 11 条 style/nit、6 条 bug/security、仅 1 条 major）。n=8、单次、无 baseline，只能作为误报线索，不能当召回率或幻觉率。负例索引见 [manifest](docs/eval-artifacts/real-pr-8/manifest.json)；正例已按评论时 commit 生成 10 条核心 bug/performance + 6 条风格标签，全部由项目作者逐条人工确认（`confirmed_by_human`）；与 8 条 Flask 负例合并为 18 case 的 formal-v2 冻结数据集，core smoke 在 300k / 48 步下 5/5 完成，但 recall 0.4、precision 0.107：多条 finding 与标签同区域却类别/行范围不一致，且存在未标注的真实问题，不能当效果结论，见 [案例 05](docs/case-studies/05-real-pr-source-selection.md)。
- 仓库已提供 32 条注入缺陷 + 10 条安全负例的受控数据集；真实 PR 已有 10 条正例 + 8 条负例。`scripts/evaluate.py` 支持 one-shot baseline、同 case 重复运行、bootstrap 95% 置信区间、配对比较、按模型配置价格；下方是 formal-v2 的单次结果，不是重复实验。
- **精度消融只解决了一部分问题**：Dprecision 去掉 style、合并同区 security 重复判断并增加 test_auditor 后，precision / FP / 负例静默相对 D 显著改善，但与 baseline 的差距只是不再显著；recall 区间仍跨 0 / 触及 0，17/18 完成，token 是 baseline 的 10 倍，仍不能宣称整体更好，见 [案例 08](docs/case-studies/08-dprecision-ablation.md)。
- **横向对比开始有实跑**：LangGraph 多角色实现已落地，`pr-153` 单 case pilot 用 41k token 找回标签，但 8 条 finding 中 7 条误报；n=1 只能做实现验证，不能当组间结论，见 [案例 09](docs/case-studies/09-langgraph-pilot.md)。
- 安全边界已补：写操作一次性确认令牌、CI 禁用写操作、MCP 可选 Bearer token、日志密钥脱敏、prompt injection / 角色伪造测试。
- 横向对比、案例、失败分析、生产化与可观测设计已单独成文，见文末文档索引。

> 结果来自 formal-v2 冻结集的单次 baseline + D + Dprecision 运行（n=18，repeats=1）；不是重复实验，不能当稳定的组间增益。
>
> | group | n | Recall | Precision | FP rate | 负例静默 | token/case | 单步 p95 |
> |---|---:|---:|---:|---:|---:|---:|---:|
> | one-shot baseline | 18 | 0.500 [0.200, 0.800] | 0.375 [0.125, 0.625] | 0.417 [0.194, 0.639] | 4/8 | 13,282 | 94.9s |
> | D 多角色 + 独立 Verifier | 18 | 0.600 [0.300, 0.900] | 0.105 [0.034, 0.180] | 0.845 [0.708, 0.953] | 1/8 | 114,739 | 59.1s |
> | Dprecision 精度消融 | 17/18 | 0.778 [0.444, 1.000] | 0.333 [0.135, 0.571] | 0.510 [0.304, 0.721] | 4/8 | 132,955 | 47.0s |
>
> 配对差值：D 的 recall +0.100 [-0.200, 0.400]，precision -0.243 [-0.458, -0.056]，FP rate +0.429 [0.231, 0.635]。D 只多命中 1 个 case，但 finding 从 19 增至 57、token 是 baseline 的 8.64 倍；这组单次结果不支持“多角色整体更好”，详见 [案例 06](docs/case-studies/06-formal-v2-baseline-d.md)。误差分解见 [案例 07](docs/case-studies/07-formal-v2-error-analysis.md)：30/57 是 style，9 条行重叠但类别不对。Dprecision 相对 D 的 precision +0.196 [0.049, 0.365]、FP -0.326 [-0.525, -0.147]，但相对 baseline 的 recall 区间触及 0、line accuracy 仍更低，且 `pr-2535` 预算失败；详见 [案例 08](docs/case-studies/08-dprecision-ablation.md)。

评测协议、标注要求和失败分析模板见 [docs/eval.md](docs/eval.md)，已观察到的失败案例见 [docs/case-studies/](docs/case-studies/README.md)。

## 3 分钟 Demo

```powershell
powershell -ExecutionPolicy Bypass -File scripts/demo.ps1
```

脚本会跑一次离线回放评审并启动 Dashboard。第一句话必须说明：**这是回放，用来展示运行时机制，不是效果结论。**

如果本地已经跑过真实评测，可以改用真实结果 Demo（仓库也自带一条 `examples/real-pr-run/`，新克隆可直接跑）：

```powershell
python scripts/demo_real.py --list
python scripts/demo_real.py
```

它只挑选 `live` / `live_labeled`、已完成的报告，默认优先展示 test_auditor 找到
`pr-1349-ipv6` 测试参数化标签的 Dprecision case，并打印 Dashboard 深链。真实单次运行
能说明链路和输出形态，但仍不能当稳定效果结论。

![Dashboard 总览](docs/screenshots/dashboard.png)

| Agent 时间线 | 结论与裁决 |
|---|---|
| ![Agent 时间线](docs/screenshots/timeline.png) | ![结论与裁决](docs/screenshots/findings.png) |

更多录屏节奏与截图说明见 [docs/demo.md](docs/demo.md)。

## 快速开始

需要 Python 3.11+。

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
python -m review_runtime.cli review \
  --diff review_runtime/evals/fixtures/minimal.diff \
  --group A --data-dir ./.review_data
```

未设置 `LLM_API_KEY` 时使用回放客户端；设置后使用 OpenAI 兼容客户端。常用环境变量：`LLM_MODEL`、`LLM_BASE_URL`、`LLM_MODEL_VERIFIER`、`REVIEW_DATA_DIR`。密钥只放在本地 `review_runtime.local.env`（已 gitignore）或 CI Secret，仓库只保留 [.env.example](.env.example)。

CLI 在 `reports/` 写入 `<run_id>.json` / `<run_id>.md`，并复制为 `review.json` / `review.md`。`run_id` 由 diff 内容与实验组确定性生成；同一 trace 的终态再次运行会恢复，不重复请求模型。

看本地控制台：

```bash
python -m review_runtime.dashboard serve --root .
```

浏览器打开 `http://127.0.0.1:8765`。控制台只读扫描 reports / traces / audit / protocol 事件，并为每条数据标注 provenance（回放 / 真实 PR / 本地 CI），不会把回放数据伪装成真实模型结果。

## 架构

```text
unified diff
    │
    ▼
CLI / evaluate / dashboard ──────► GROUP_CONFIGS（唯一实验配置表）
    │
    ▼
PLAN → ACT → OBSERVE 状态机 ──────► Trace JSONL（唯一事实来源）
    │                                  ├─ trace_event
    │                                  ├─ llm_response
    │                                  └─ checkpoint → resume / replay / metrics
    ├─► Context Budget
    │     ├─ normal / soft / hard / overflow
    │     └─ 摘要、裁剪、原文 ContentStore 回取
    │
    ├─► Tool Registry → 权限、参数校验、幂等、超时、结构化错误
    │
    └─► Shared Blackboard
          ├─ 单角色：orchestrator
          └─ 多角色：bug / security / style-perf 并行审查
                        ↓ 结构化 Finding + 原始 diff
                     Verifier → 去重、冲突处理、ReviewReport
```

设计取舍、状态机与预算公式见 [docs/design.md](docs/design.md)。安全威胁模型见 [docs/security.md](docs/security.md)。

## 真实评测怎么做

```bash
# 30 条注入缺陷 + 30 条真实 PR，3 次重复，带 one-shot baseline
python scripts/evaluate.py \
  --dataset path/to/dataset.yaml \
  --groups A,B,C,D,Dprime \
  --baseline --repeats 3 --pricing review_runtime/evals/pricing.yaml

# 只跑管线冒烟：内置回放样例，输出会显式标注 deterministic_replay
python scripts/evaluate.py \
  --dataset review_runtime/evals/fixtures/sample.yaml \
  --groups A,B,C,D,Dprime

# 精度消融：Dprecision 的 style 过滤与 test_auditor 只在 live 模式启用
python scripts/evaluate.py \
  --dataset reports/datasets/formal-v2/dataset.yaml \
  --groups D,Dprecision --baseline --repeats 1
```

输出 `reports/eval/evaluation.json` 与 `evaluation.md`：每组均值 + bootstrap 95% CI、相对 one-shot baseline 的配对差值、每组样本量、模型与价格来源。`cost_usd` 只在 `pricing.yaml` 显式配置该模型单价时可用，不会借用别的模型价格。

需要抓取公开 PR 时：

```bash
python scripts/fetch_prs.py --repo owner/name --limit 30
# 生成 reports/datasets/owner-name/dataset.yaml + diff 文件；labels 必须人工标注
```

如果默认抓到的都是干净合并 PR，可以只抓有人工行内 review 评论的候选（需要 `GITHUB_TOKEN`）：

```bash
python scripts/fetch_prs.py --repo owner/name --reviewed --limit 10 --review-pages 2
# 额外生成 reviews.json / review-threads.md；评论只是标注线索，不是自动标签
```

标注协议见 [docs/labeling.md](docs/labeling.md)。标完先审计，再冻结数据：

```powershell
python scripts/label_audit.py --dataset reports/datasets/owner-name/dataset.yaml --strict
```

审计会检查标签是否落在 diff 新增行、是否有重复/过宽标签，并输出 `dataset_sha256`；通过后才能真正跑评测。

数据模板：[real.example.yaml](review_runtime/evals/datasets/real.example.yaml)、[injected.example.yaml](review_runtime/evals/datasets/injected.example.yaml)。

### 受控注入数据集

仓库内置 32 条注入缺陷 + 10 条安全负例，位于 [review_runtime/evals/datasets/injected/](review_runtime/evals/datasets/injected/README.md)。每条 diff 由脚本生成，标签行号由生成器计算并由解析器校验，覆盖 bug / security / performance / style：

```bash
python -m pytest tests/test_injected_dataset.py -q
python scripts/evaluate.py \
  --dataset review_runtime/evals/datasets/injected/dataset.yaml \
  --groups A,B,C,D,Dprime --baseline --repeats 3 \
  --out reports/eval-injected --trace-dir traces/eval-injected
```

这是**机制评测**，不是真实 PR 质量结论；它的价值是可控、可复现、能暴露漏检和误报。

### 真实报告评分

`scripts/score_report.py` 直接对已落盘的 report JSON + 人工标签打分，不要求 trace。pilot 数据在 [review_runtime/evals/real_pilot/](review_runtime/evals/real_pilot/README.md)：

```powershell
python scripts/score_report.py --report review_runtime/evals/real_pilot/report-b.json --dataset review_runtime/evals/real_pilot/dataset.yaml --markdown
```

脚本默认校验 `report.run_id` 与 `diff + group` 是否一致，防止把旧 diff 的报告当新结果。

样例数据的完整链路（runner + metrics）：

```bash
python -m review_runtime.evals.runner \
  --groups A,B,C,D,Dprime \
  --dataset review_runtime/evals/fixtures/sample.yaml \
  --out reports/ --trace-dir traces/
python -m review_runtime.evals.metrics --from-trace traces/
```

**样例输出显式标注「样例数据，非真实评测结果」。这些数值只能证明跑批和计算链路可运行，不能作为模型效果或简历指标。**

### 真实模型试点（n=1，仅证明链路）

2026-12-12 用 `mimo-v2.6-flash` 对同一个 `minimal.diff` 按 A/B/C/D/Dprime 各跑一次，五组均 `completed`：

| group | steps | tokens | findings | confirmed verdict | 工具错误 | recall |
|---|---:|---:|---:|---:|---:|---:|
| A | 3 | 7032 | 1 | 0 | 0 | 1.00 |
| B | 4 | 9740 | 1 | 0 | 1 | 1.00 |
| C | 6 | 15678 | 1 | 0 | 0 | 1.00 |
| D | 12 | 16517 | 1 | 2* | 0 | 1.00 |
| Dprime | 11 | 16755 | 1 | 1 | 1 | 1.00 |

\* 旧聚合口径把去重后残留的孤儿 verdict 也计入；当前 `build_report` 会过滤，按新口径 D 组应为 1。回归见 `tests/test_report.py`。

这是**真实模型在单条合成样例上的单次运行**，不是真实 PR 质量结论，也不能用于证明组间差异。保留它是为了说明多角色、Verifier、预算与恢复链路在真实模型下确实跑通。对应的负结果分析见 [案例 01](docs/case-studies/01-five-group-easy-case.md)。

### 真实 pilot（n=1，playground）

playground 上的一次真实 B 组运行。模型是 `deepseek-v4.1-flash`，代码版本 `2966805aebca`，prompt `2026-12-17-r1`。第一次运行 `blocked` 且 0 finding，保留为失败样本；第二次 `completed`，9 条 finding 命中 5/7 个标签：

| report | findings | labels | precision | recall | line accuracy | stop | provenance |
|---|---:|---:|---:|---:|---:|---|---|
| playground B | 9 | 7 | 55.6% | 71.4% | 55.6% | completed | `live` |

这不是“全对”的演示：4 条 finding 未命中标签，其中至少两条是真实但不在标签内的多角度报告；测试回归标签的行号区间也过宽。标签由作者对照 diff 与报告整理，**不是盲标**，所以只能说明报告与这组标签的吻合程度。失败尝试、原因缺口和标签问题都保留在 [real_pilot/README.md](review_runtime/evals/real_pilot/README.md) 与 [案例 02](docs/case-studies/02-live-pilot.md)。

评分命令与限制见 [real_pilot/README.md](review_runtime/evals/real_pilot/README.md)，分析见 [案例 02](docs/case-studies/02-live-pilot.md)。

### 多角色链路修复过的真实缺陷

初次真实运行中 D/Dprime 的 finding 全部被 Verifier 判为 `refuted`，排查确认是运行时缺陷，不是模型能力问题：

- `verify_finding` 原先用整段 `evidence` 做子串匹配，模型写解释性证据几乎必然被 refute。现在 `code_exists` 只判断行号是否落在原始 diff 新增行；`trigger_valid` 额外要求 evidence 引用该行至少一个标识符；`fix_safe` 要求建议非空。判定仍完全确定性。
- `emit_finding` 的 schema 直接给出 category/severity 枚举；`author_role` 与 `step` 由运行时填写，模型传入值被忽略，杜绝角色伪造。
- 多角色入口明确要求先调用一次 `parse_diff`；审查者 goal 暴露 `available_checkers`，未安装 ruff/bandit 时不再反复调用。
- `run_static_check` 兼容 ruff 0.17 的 `location.row` 输出结构。
- 聚合层会按归一化内容去重 `conflicts`；`verify_finding` 对同一 finding 返回首次 verdict；`build_report` 只保留最终 finding 的 verdict，避免去重后残留孤儿 verdict 被重复计数。
- CLI / runner 生成的报告会带 `metadata`：model、prompt_version、git_sha、diff_sha256、evaluation_mode、generated_at；该字段不进入模型可见 schema，防止模型伪造。

## 六组对照实验

六组由 `GROUP_CONFIGS` 一张配置表驱动，runner 不复制实验实现。

| group | 角色 | 主动上下文预算 | 自我复查 | Verifier 独立性 |
|---|---|---|---|---|
| A | 单角色 | off | 0 | n/a |
| B | 单角色 | on | 0 | n/a |
| C | 单角色 | on | 2 | n/a |
| D | 多角色 | on | 0 | on，不接收审查者 thought |
| Dprime | 多角色 | on | 0 | off，仅放开对应审查者 thought |
| Dprecision | 多角色 + test_auditor | on | 0 | on，额外做 style 过滤与同区 security 合并 |

A 的 `off` 只表示不执行主动摘要与裁剪；token 硬上限和 overflow 终止仍然保留。C 的两轮复查都要求返回完整、可校验的 `ReviewReport`。Dprecision 的过滤与 test_auditor 只在 `live_labeled` 模式启用；回放样例仍走确定性链路。

## 数据集与指标

`review_runtime/evals/dataset.yaml` 内置 12 条分层合成样例：9 条正例覆盖 bug/security/performance/style，3 条负例覆盖安全修复与空值保护。每条 label 都经测试确认落在新增行上；`GROUP_CONFIGS` 现有六组，显式运行 `A,B,C,D,Dprime,Dprecision` 会产生 72 条独立 trace，覆盖九项指标的正例、负例和零分母路径。静态回放定义单独保存在 `sample_replays.json`，不会读取或推导 labels。

这些样例是**可重复的分层验收输入，不是真实 PR 上的统计结论**。真实 PR 与人工标注由使用者提供；项目不会为了改善分数修改标注。

指标口径：

| key | 计算方式 |
|---|---|
| `recall` | 行范围至少一半被同文件、同类别 finding 覆盖的 label 数 / label 总数 |
| `precision` | 与至少一个同文件、同类别 label 有行重叠的 finding 数 / finding 总数 |
| `false_positive_rate` | 与任何同文件、同类别 label 都没有行重叠的 finding 数 / finding 总数 |
| `line_accuracy` | 文件和类别相同，且完整行号区间落入同一 label 区间的 finding 比例 |
| `hallucinated_findings` | 终态 Verdict 中 `code_exists=false` 的去重 finding 数 |
| `context_peak_tokens` | trace 中记录的运行上下文峰值 |
| `cumulative_tokens` | 所有 TraceEvent 的输入与输出 token 之和 |
| `cost_usd` | 按 `pricing.yaml` 中该模型的显式单价计算 |
| `latency_p95_ms` | 每步 wall time 的 nearest-rank P95 |
| `stuck_or_overflow_events` | 终态 `stop_reason` 为 `stuck` / `budget_exceeded` 的运行数 |

命中分三层：recall 要求 finding 覆盖至少一半 label 行（单行标签等价于有重叠）；precision 只要求同文件、同类别且至少一行重叠；`line_accuracy` 仍要求 finding 完整落入 label。不再用单一 IoU > 0.50 同时决定 recall 和 precision。不使用 LLM 或 embedding 打分。零分母或不适用指标返回 `null`，不当成 0 分。指标只从同一 JSONL 的最后一个 checkpoint 取事实，不读取报告文本反推分数。

## 安全边界

- **写操作门禁**：`run_tests` / `post_review_comment` 触发时挂起为 `NEEDS_HUMAN`，返回一次性 `confirmation_id`；只有 `--confirm <TOKEN>` 匹配才执行，重跑不再等于确认。
- **无人值守禁用**：设置 `REVIEW_DISABLE_WRITES=1` 后写工具直接 `PERMISSION_DENIED`，即使模型被 prompt injection 诱导也无法发评论或跑沙箱。GitHub Action 自动评审默认开启该开关。
- **角色伪造**：`author_role` / `step` 由运行时填写，模型传入值被忽略。
- **MCP**：HTTP/SSE 默认只监听回环地址；可加 `--token` / `REVIEW_MCP_TOKEN`，要求 `Authorization: Bearer <token>`；远程部署仍需自行提供 TLS 与认证。
- **沙箱**：`--network=none`、`--read-only`、`--cap-drop ALL`、`--no-new-privileges`、内存/CPU/PID 限制。
- **密钥**：环境变量与本地 env 文件，日志写入前递归脱敏；审计/协议日志不落明文 key/token。

相关回归测试：`tests/test_security.py`、`tests/test_loop.py`、`tests/test_mcp.py`。威胁模型与审计日志说明见 [docs/security.md](docs/security.md)。

## 它是 Agent 还是 workflow

准确说，这是 **agent runtime / agent infrastructure**，不是完全自主 agent。角色集合和阶段顺序是代码固定的受控工作流；模型真正做决策的地方是：

- 调哪个工具、是否继续取证；
- finding 的 file/line/category/severity/evidence/suggestion；
- C 组的两轮自我复查；
- D 组 Verifier 的确认/降级/反驳三问。

这样设计是为了让 trace、预算、权限、回放和聚合可验证。A/B/C/D/Dprime 的差异用来量化这些决策点是否真的带来增益，Dprecision 单独用于精度消融，而不是为了“更像 Agent”增加自主性。

## 为什么不用 LangGraph / CrewAI / AutoGen

一句话：框架解决“怎么编排”，这个项目解决“评审策略怎么被审计”。确定性聚合、Verifier 独立性、预算水位、写操作门禁、trace/replay 契约，换框架后仍要自己写；LLM、HTTP、MCP/A2A 这些通用层则直接复用现成库。

完整能力矩阵、代码量对比、公平对比协议和面试问答见 [docs/comparison.md](docs/comparison.md)。最小 one-shot 下界在 [benchmarks/naive_review.py](benchmarks/naive_review.py)（87 行）。LangGraph 多角色近似实现已落地在 [benchmarks/langgraph_multi_role.py](benchmarks/langgraph_multi_role.py)，目前只有 `pr-153` 单 case pilot（41,006 token、8 条 finding、1 条命中），全量 18 case 尚未跑；pilot 见 [案例 09](docs/case-studies/09-langgraph-pilot.md)，不能当组间结论。

## 设计取舍

- **JSONL 优先于 SQLite**：事件与检查点可审计、可重建；SQLite 只加速索引和内容寻址存储。
- **确定性优先于语义相似度**：run_id、finding id、工具幂等键和去重都使用 SHA-256 或明确规则，保证 replay 可复现。
- **结构化事实优先于共享历史**：多角色只通过黑板交换 Finding、Verdict 等事实；D 组 Verifier 不看其他角色 thought，Dprime 单独做消融。
- **主动预算与硬终止分离**：A 可以关闭主动裁剪，但不能关闭硬上限；overflow 必须留下可观测事件。
- **冲突不自动裁决**：矛盾 Verdict 保留双方证据并标记 `needs_human`；`refuted` finding 不进入最终报告。
- **样例只验证管线**：静态回放不是模型能力证据；真实结论必须使用真实标注数据集与置信区间。

## 实现细节

### 测试生成与 Docker 沙箱

`generate_test` 从黑板 finding 生成确定性 pytest 草稿（显式 `pytest.fail`，提醒补全断言），草稿写入 ContentStore 并返回 `ref_id`。`run_tests` 在 Docker 沙箱内执行单个测试文件，`test_path` 可为真实路径或 `ref_id`：

```bash
docker build -t review-runtime-sandbox:py312 -f docker/sandbox.Dockerfile docker
```

沙箱固定约束：`--rm --network=none --read-only --tmpfs /tmp:rw,size=64m --cap-drop ALL --security-opt no-new-privileges --memory 256m --cpus 1 --pids-limit 128`，超时 60 秒。CI 每次 push/PR 构建镜像并跑真实容器 smoke；master/main push 通过后发布 `py312` 与 `sha-<commit>` 到 GHCR。

### MCP

`review_runtime/mcp_server.py` 用标准库实现 MCP stdio 与 HTTP/SSE，暴露同一份工具注册表：

```bash
python -m review_runtime.mcp_server --role orchestrator --data-dir ./.review_data
python -m review_runtime.mcp_server --transport sse --role orchestrator \
  --data-dir ./.review_data --token "$REVIEW_MCP_TOKEN"
```

角色映射、权限、参数校验、幂等、工具超时与结构化错误完全复用 `dispatch`。写工具默认不出现在 `tools/list`，只有显式 `--allow-write` 才开放。已实现 `initialize`、`ping`、`tools/list`、`tools/call`；不含 Streamable HTTP、resources、prompts、sampling。

### SKILLS

`skills/code-review-runtime/` 是可直接加载的技能包：`SKILL.md` 写明使用契约，`scripts/review.py` 只把参数转交给 CLI，不复制评审逻辑。

### A2A

`review_runtime/a2a.py` 提供 AgentCard、`message/send`、`message/stream` 与持久化 `tasks/get`。Task id 为 `sha256(messageId:group:diff)[:16]`，终态映射 `completed` / `input-required`（needs_human）/ `failed`；流式事件对应真实状态迁移，失败不伪造 artifact。CLI 的流式输出为 NDJSON。

### GitHub Action

`.github/workflows/ci.yml` 四个 job：pytest 3.11/3.12 矩阵、ruff + mypy + 覆盖率、Docker 沙箱 smoke + GHCR 发布、CLI/五组/新评测入口回放 smoke、上传 reports 工件。`.github/workflows/review.yml` 在 PR 上自动评审并发布 major 及以上评论，未配置 `LLM_API_KEY` 时跳过，且始终设置 `REVIEW_DISABLE_WRITES=1`。`.github/workflows/eval-live.yml` 只在手动触发时调用真实模型，必须配置 `LLM_API_KEY` secret，运行结果作为 artifact 与 job summary 保留。

## 文档与仓库结构

- [docs/design.md](docs/design.md)：为什么自研 runtime、状态机、预算、角色隔离、失败分类、生产化缺口
- [docs/comparison.md](docs/comparison.md)：与 LangGraph / CrewAI / AutoGen 的能力对比、公平对比协议与面试问答
- [docs/eval.md](docs/eval.md)：真实数据集、标注、统计、结果表与 case study 模板
- [docs/labeling.md](docs/labeling.md)：真实 PR 标注保姆级教程、标签粒度与冻结流程
- [docs/case-studies/](docs/case-studies/README.md)：负结果、真实 pilot、报告错配、预算终止与真实 PR 负例评测
- [docs/failure-analysis.md](docs/failure-analysis.md)：10 类失败归因与回归模板
- [docs/production.md](docs/production.md)：并发、持久化、多租户、鉴权、成本与迁移顺序
- [docs/observability.md](docs/observability.md)：trace、指标、SLO、告警、脱敏
- [docs/security.md](docs/security.md)：威胁模型、prompt injection、权限、沙箱、密钥与日志
- [docs/roadmap.md](docs/roadmap.md)：下一步与暂不做的事
- [docs/demo.md](docs/demo.md)：一键 Demo、本地 Dashboard、Docker Compose 与录屏脚本
- [docs/user-guide.md](docs/user-guide.md)：新手使用说明
- [docs/github-integration.md](docs/github-integration.md)：PR 自动评审接入
- [docs/devlog.md](docs/devlog.md)：开发日志（历史阶段记录）

```text
review_runtime/
├── runtime/        状态机、上下文预算、工具分发、trace、审计、错误恢复
├── aggregation/    去重、冲突、报告渲染
├── tools/          diff 解析、finding/verdict、静态检查、发布、沙箱
├── evals/          dataset、runner、metrics、pricing、stats、baseline、evaluate
├── dashboard/      只读控制台（静态资源 + /api/bundle）
├── roles/          多角色 prompt
├── mcp_server.py   MCP stdio / HTTP-SSE
└── a2a.py          A2A 消息与任务
```

## 限制

- 真实 PR 样本量与人工标注仍是最大限制；当前有 10 条已人工确认的真实正例、8 条真实负例和 42 条受控注入数据。已在 18 case formal-v2 上跑单次 baseline + D + Dprecision，但没有重复、Dprime 与 A/B/C 同批对比；D 的 recall 增益区间跨 0，Dprecision 的 recall 区间也跨 0 或触及 0，不能宣称稳定提升。
- D 单次平均 114.7k token/case，是 baseline 的 8.64 倍；57 条 finding 中 30 条 style、9 条 security、14 条 bug，8 条负例中只有 1 条保持静默。当前瓶颈是精度、误报与成本，不是完成率。
- Dprecision 消融把 style 降到 0、precision/FP/负例静默改善到接近 baseline，但原始单次结果只完成 17/18（`pr-2535` 预算失败），token 是 baseline 的 10 倍，line accuracy 仍低于 baseline；40k test_auditor 软上限已在 `pr-2535` 单 case 验证修复，完整重跑仍未做；且 baseline/D 与 Dprecision 的 prompt 版本不同，严格消融还需同版本重跑。
- 多角色是受控工作流，不是完全自主 agent；模型决策点集中在工具选择、finding 内容、自查和 Verifier 三问。
- 与 LangGraph / CrewAI / AutoGen 只有能力矩阵，没有同数据集实跑数字；不能用它宣称“比框架好”。
- 成本、延迟与并发尚未做生产级优化；Dashboard、审计与沙箱是单机形态。生产化设计见 [docs/production.md](docs/production.md)，但尚未实现。
- prompt injection 测试覆盖已知攻击面，不构成完备安全证明。

## License

MIT，见 [LICENSE](LICENSE)。