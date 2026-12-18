# 横向对比：为什么自研 Runtime，而不是直接用 LangGraph / CrewAI / AutoGen

## 1. 结论

框架解决的是**编排**：把节点、边、消息和状态串起来。这个项目要解决的是**代码评审策略**：确定性聚合、Verifier 独立性、上下文预算、写操作门禁、可回放审计、按角色隔离工具权限。

用框架能更快搭出“多个角色互相聊天”的 demo，但上面这些性质仍然要自己写。自研的边界只放在“产品核心策略”这一层；LLM 调用、HTTP、YAML、协议暴露都复用现成库。

一句话回答面试官：

> 如果我要做一个通用 agent 工作流，我会先用 LangGraph；但这个项目的卖点是评审策略和可审计运行时，框架的 checkpoint 不能替代我的业务事件契约，所以我选择把核心策略写清楚，而不是把复杂度藏进框架。

## 2. 能力对比

“框架自带”指开箱即用；“需自研”指框架能承载，但业务语义仍要自己实现。

| 能力 | 本运行时 | LangGraph | CrewAI | AutoGen | 最小 one-shot |
|---|---|---|---|---|---|
| 多角色/多 agent 编排 | 自研状态机 | 自带图编排 | 自带角色/任务 | 自带对话编排 | 无 |
| 确定性事件 trace | JSONL 事件 + checkpoint，本地可读 | 有 checkpoint/时间旅行，业务事件契约需自研 | 需自研 | 需自研 | 无 |
| 同输入回放终态 | 有，trace 为唯一事实来源 | 需把业务状态映射进 graph state | 需自研 | 需自研 | 无 |
| 主动上下文预算 | 四档水位 + 摘要 + 原文回取 | 需自研 | 需自研 | 需自研 | 无 |
| 工具权限按角色隔离 | dispatch 层强制白名单 | 需按 agent 配置并自行校验 | 需自研 | 需自研 | 无 |
| 写操作一次性确认令牌 | 有，CI 可硬禁用 | 需自研 | 需自研 | 需自研 | 无 |
| 结构化黑板与冲突保留 | 有，`needs_human` 不自动裁决 | 需自研 | 需自研 | 需自研 | 无 |
| 独立 Verifier | 有，独立输入与可选独立模型 | 需自研 | 需自研 | 需自研 | 无 |
| 确定性去重/聚合 | 文件+类别+行号 IoU，不调用模型 | 需自研 | 需自研 | 需自研 | 无 |
| MCP / A2A 暴露 | 直接复用同一工具注册表 | 需适配 | 需适配 | 需适配 | 无 |
| 错误分类与恢复 | 结构化 code + 策略表 | 需自研 | 需自研 | 需自研 | 无 |
| 评测/置信区间/CI 回归 | 自带 runner + bootstrap + baseline | 需自研 | 需自研 | 需自研 | 无 |
| 代码评审领域语义 | 角色 prompt、规则、发布门禁 | 无 | 无 | 无 | 仅 prompt |

这张表不是“框架不行”，而是说明：**换成框架后，表里大部分“需自研”不会消失，只是从自研编排变成在框架里写业务插件。**

## 3. 代码量对比

本仓库（`review_runtime` 包，不含测试）：

| 模块 | 行数 |
|---|---:|
| `runtime/`（状态机、预算、工具、trace、角色） | 2,026 |
| `tools/`（diff、文件、查找、发布、沙箱） | 1,033 |
| `aggregation/`（去重、冲突、报告） | 187 |
| `evals/`（runner、metrics、baseline、统计） | 1,806 |
| 其他（CLI、MCP、A2A、Dashboard、模型） | 约 2,900 |
| **合计** | **7,988** |
| 测试 | 4,142 |

最小 one-shot 对比实现：[`benchmarks/naive_review.py`](../benchmarks/naive_review.py)，87 行。

这不是“代码少就更好”。87 行能调用模型，但没有 trace、预算、权限、Verifier、聚合和评测；当这些要求出现时，代码量会回到同一个量级。自研的价值是这些代码围绕同一条审计契约组织，而不是散落在各个 agent 配置里。

## 4. 公平对比协议

要证明“自研更好”，不能只比较 demo。按下面的协议跑：

1. **同模型、同 temperature、同数据集**：使用 `--dataset` 指向同一份人工标注 YAML。
2. **同输入**：每个实现都只拿 unified diff，不允许额外读取标注。
3. **至少 3 次重复**：用 `--repeats 3`，报告均值和 bootstrap 95% 区间。
4. **同指标**：用 `scripts/score_report.py` 或 `review_runtime.evals.metrics`，按文件 + 类别匹配；recall 要求覆盖至少一半 label 行，precision 要求至少一行重叠，line accuracy 要求完整落入。
5. **明确对比层级**：
   - “开箱对比”：框架默认能力 vs 本运行时；
   - “等价对比”：在框架里补齐 trace、预算、权限、Verifier 后再比。
   两种都可以，但必须在结果里写清楚是哪一种。
6. **失败也报告**：parse error、超时、预算耗尽、误报都要进入分母。

跑最小下界：

```powershell
$env:LLM_API_KEY = "..."
python benchmarks/naive_review.py --diff review_runtime/evals/real_pilot/pr.diff --out reports/naive.json
python scripts/score_report.py --report reports/naive.json --dataset review_runtime/evals/real_pilot/dataset.yaml --skip-run-id-check
```

跑本运行时同组：

```powershell
python scripts/evaluate.py --dataset review_runtime/evals/real_pilot/dataset.yaml --groups B,D --baseline --repeats 3 --out reports/eval-pilot --trace-dir traces/eval-pilot
```

把框架输出规范化成 `{"findings": [...]}` 后，同样可以用 `score_report.py` 打分。这样对比的是**同一把尺子**，而不是各自的日志格式。

已落地的 LangGraph 近似实现：

```powershell
python -m pip install -e ".[comparison]"
python benchmarks/langgraph_multi_role.py `
  --dataset reports/datasets/formal-v2/dataset.yaml `
  --out reports/eval-langgraph-multi-role `
  --reference reports/eval-formal-v2-baseline-d/evaluation.json `
  --concurrency 1
```

它用 LangGraph `StateGraph` 把 `bug_hunter`、`security_auditor`、`style_perf_auditor`
三个角色 fan-out，再复用本项目的确定性去重。当前只跑了 `pr-153` 单 case pilot：
LangGraph 41,006 token、8 条 finding、1 条命中；同 case 的 Dprecision 是 234,722 token、
2 条 finding、1 条命中。n=1，不能当组间结论，详见
[案例 09](case-studies/09-langgraph-pilot.md) 与
[artifact](eval-artifacts/langgraph-pilot/manifest.json)。

## 5. 什么时候我会选框架

- 目标是快速验证一个通用 agent 产品，流程还会频繁改；
- 团队已经在用 LangGraph/LangSmith，需要复用其部署与观测；
- 需要现成的图编辑器、托管 checkpoint、人工介入 UI；
- 业务策略还没有稳定到值得写死。

反过来，这个项目选择自研，是因为：

- 评审结果是发布门禁的一部分，必须能解释“为什么报/为什么没报”；
- 同一 diff 的回放要能复现终态，不能依赖框架内部状态；
- 写操作必须经过一次性确认，CI 必须能硬禁用；
- 评测要能按 case 配对、按模型计价、按 prompt 版本回归。

## 6. 面试问答

**问：为什么不用 LangGraph？**

答：LangGraph 适合通用图编排。我需要的确定性聚合、Verifier 隔离、预算水位和写门禁，在 LangGraph 里仍要写业务节点；而它的 checkpoint 是框架状态，不是我的审计契约。我的 trace 要能直接回答“第几步、用了什么工具、为什么停”，所以我选择把事件契约握在自己手里。

**问：自研是不是重复造轮子？**

答：我只自研产品核心层。HTTP、LLM 客户端、YAML、MCP/A2A 协议都复用现成库；没有自研图引擎、没有自研向量库。重复的是“评审策略”这一层，因为这层正是岗位要看的能力。

**问：怎么证明自研不是自我感觉良好？**

答：用同一数据集、同一模型、同一指标跑 baseline 和本运行时，报告置信区间；如果区间跨 0，就如实写“没有观察到稳定增益”。仓库已经提供 `--baseline`、`--repeats`、`score_report.py` 和手动触发的真实评测 workflow，并在 18 case formal-v2 上跑过单次 baseline + D + Dprecision。LangGraph 已有一个可运行的多角色实现和 `pr-153` 单 case pilot；全量 18 case 和 CrewAI/AutoGen 同批数字仍未跑。

**问：框架有 checkpoint，为什么还要自己做 replay？**

答：checkpoint 能恢复执行，但不保证业务事件可解释。我的 replay 以 JSONL 为唯一事实来源，checkpoint 只做索引；同一条 trace 能重建报告终态，且 run_id 由 diff 内容决定。这两点需要在业务层定义，不能靠框架默认行为。

## 7. 局限

- 只有 LangGraph 一个框架的可运行实现和 n=1 pilot；CrewAI/AutoGen 仍只有能力分析，没有同数据集数字。
- LangGraph 版是多角色近似实现：没有工具、上下文预算、独立 Verifier、写门禁，不能和 D/Dprecision 当等价对比。
- pilot 单 case 耗时 424 秒，3 路并发时出现角色超时；全量 18 case 预计约 2.1 小时，本次未跑。
- 真实模型只有 n=1 的 pilot 和 formal-v2 单次结果，不能据此宣称“比框架好”。
- 公平对比需要把框架版本、依赖版本、prompt 和模型快照一起记录，否则不可复现。

如果后续要补全量，最小交付是：同一份 18 case 标注集、至少 3 次重复、同一评分脚本，
以及一份包含超时/parse error/误报的对比报告。不要用单 case 的 41k token 去证明全量成本更低。