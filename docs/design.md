# 设计文档：为什么是自研 Runtime

## 1. 问题定义

输入是一段 unified diff，输出是一份结构化的代码评审报告。要解决的问题不是“让模型说点什么”，而是：

1. 模型可以调用工具、追加取证、修正输出；
2. 每一次模型调用与工具调用都能被审计和回放；
3. token 和成本有硬上限；
4. 错误有分类、有恢复策略、有降级路径；
5. 多角色之间只通过结构化事实协作，不共享不可控的 thought；
6. 同一输入、同一 trace 能重建同一终态。

非目标：完全自主的通用 agent、自动改代码、自动合并 PR、替代人工 review。

## 2. 为什么不用 LangGraph / CrewAI / AutoGen

这些框架能快速搭出多 agent 流程，但本项目需要四个框架通常不直接提供的性质：

| 需求 | 自研实现 | 框架取舍 |
|---|---|---|
| 确定性 trace / replay | JSONL 事件 + checkpoint + 内容寻址存储 | 框架有自己的状态与回调，回放需要额外适配 |
| 主动上下文预算 | `normal/soft/hard/overflow` 四档 + 摘要 + 原文回取 | 多数框架只提供消息裁剪或外部 memory |
| 角色权限隔离 | `ToolSpec.allowed_roles` 在 dispatch 层强制 | 需要把权限写进每个 agent 的工具配置 |
| 协议适配 | MCP / A2A 直接暴露同一注册表 | 各自生态绑定较深，替换成本高 |

自研的代价是维护成本：状态机、错误分类、trace 契约都要自己保证。取舍是——这个项目的面试主题就是这些机制，而不是“会用一个框架”。

## 3. 状态机

```text
PLAN ──► ACT ──► OBSERVE ──► PLAN
  │        │
  │        └─► NEEDS_HUMAN（写工具待确认）
  └─► DONE / FAILED（completed / blocked / stuck / budget_exceeded / max_steps）
```

- `PLAN`：调用模型；要么得到 tool_calls，要么得到完整 `ReviewReport`。
- `ACT`：按顺序执行 pending tool calls；写工具先过门禁。
- `OBSERVE`：把工具结果或错误写回消息与黑板，应用预算，检查终止条件。
- 终止条件每轮都检查：有报告且无 pending → `completed`；不可重试错误 → `blocked`；重复动作/连续失败 → `stuck`；token 超限 → `budget_exceeded`；步数上限 → `max_steps`。

状态迁移只由代码决定，模型不能直接改 phase。

## 4. 上下文预算

- 预算 `B`，水位 `w = tokens / B`。
- `w < 0.70`：normal；
- `0.70 ≤ w < 0.90`：soft，优先摘要 observation/thought/plan；
- `0.90 ≤ w < 1.00`：hard，截断并保留 pinned 消息；
- `w ≥ 1.00`：overflow，立即终止并记录事件。
- 摘要成本用 `SUMMARY_COST_TOKENS` 估计，收益需超过 `SUMMARY_GAIN_FACTOR` 才执行；被截断的原文写入 ContentStore，模型可用 `fetch_original` 按 ref_id 回取。

A 组关闭主动摘要/裁剪，但保留硬上限与 overflow 终止——否则“无预算”会变成无界运行。

## 5. 多角色与 Verifier 独立性

- 三个审查者并行，只通过黑板写 `Finding` / `Verdict`。
- 汇总层用 IoU + category/rule_id 做确定性去重，不调用模型。
- Verifier 的输入只有：一条 Finding + 原始 diff 的 `fetch_original` 结果。
- D 组：Verifier 使用独立模型配置（`LLM_MODEL_VERIFIER`），且不接收审查者 thought。
- Dprime：放开对应审查者 thought，用来做“thought 泄漏是否有害”的消融。
- 冲突 verdict（同时出现 confirmed/refuted）保留双方证据并标记 `needs_human`，不自动裁决。

## 6. 失败分类与恢复

| code | 策略 | 处理 |
|---|---|---|
| `INVALID_ARG` | feed_back | 把 schema 错误反馈给模型，允许一次修正 |
| `NOT_FOUND` | feed_back | 提示可用 id/ref，允许一次修正 |
| `PARSE_ERROR` | repair | 把校验错误反馈给模型重出 JSON；超限则降级 |
| `TIMEOUT` / `RATE_LIMIT` | backoff | 0.5/1/2 秒退避，最多 3 次 |
| `PERMISSION_DENIED` | blocked | 终止，记录审计 |
| `DIFF_UNPARSABLE` | blocked | 终止 |
| `INTERNAL` | blocked | 结构化返回，不重试 |

恢复次数按 `(signature, code)` 记录在黑板，跨 resume 保留；不会无限重试。

## 7. 幂等与可回放

- `run_id = sha256(diff)[:16]`（加 group 后缀）。
- 工具幂等键 = `sha256(run_id + board_fingerprint + tool + args)`，避免跨 run / 跨 diff 串数据。
- 写黑板工具（`emit_finding`、`verify_finding`）幂等，重放不会重复写。
- Trace 是唯一事实来源；SQLite 只存内容寻址与事件索引。
- 同一 trace 终态再次运行直接恢复，不重复请求模型。

## 8. 生产化缺口

- 并发：当前是单进程 asyncio + 线程内 HTTP 服务；生产需要队列、限流、沙箱池。
- 持久化：JSONL/SQLite 适合单机；多租户需要对象存储与数据库。
- 鉴权：MCP 只有可选 Bearer token；远程部署需要 TLS、OAuth/OIDC、租户隔离。
- 观测：Dashboard 是只读单机控制台；生产需要指标、告警、成本核算。
- 评测：样本量与标注仍是最大限制；需要持续回归集与人工复核流程。

这些缺口是有意保留的——面试时能说清楚“哪里没做、为什么没做、下一步怎么做”，比假装生产就绪更有说服力。