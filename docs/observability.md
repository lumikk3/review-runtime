# 可观测性设计：trace、指标、告警与审计

## 1. 四类数据

| 数据 | 用途 | 存储 | 是否可改 |
|---|---|---|---|
| trace JSONL | 调试、回放、状态重建 | 本地/对象存储 | 追加写，不可变 |
| report JSON/MD | 评审结论、发布门禁 | `reports/`/对象存储 | 终态不可改 |
| audit JSONL | 追责：谁允许/拒绝了什么 | 独立目录/WORM | 只追加 |
| metrics | 趋势、告警、成本 | Prometheus/时序库 | 可聚合 |

Trace 是事实来源；SQLite 与 Dashboard 都只是索引/视图。

## 2. Trace 事件字段

每条 `TraceEvent` 至少包含：

- `run_id`、`step`、`role`、`phase`（PLAN/ACT/OBSERVE/DONE/FAILED）
- `input_tokens`、`output_tokens`、`context_watermark`、`budget_level`
- `tool`、`args_hash`、`result_size`、`latency_ms`
- `error_code`、`stop_reason`
- 终态快照：`findings`、`verdicts`、`context_peak`、`token_budget`

约定：

- 不记录原始 prompt/thought 到指标；需要时进 trace 并脱敏。
- `args_hash` 用于幂等与去重，不暴露参数明文。
- 终态只附加在最后一条事件，避免重复计入。

## 3. 核心指标

### 运行

- `review_runs_total{group,stop_reason,provenance}`
- `review_duration_seconds{group}`（直方图）
- `review_steps{group}`（直方图）
- `review_queue_depth{tenant}`
- `review_lease_expired_total`

### 质量

- `review_recall`、`review_precision`、`review_false_positive_rate`（仅 live_labeled）
- `review_negative_case_accuracy`
- `review_line_accuracy`
- `review_hallucinated_findings_total`
- `review_verifier_refuted_total`
- `review_conflicts_total{kind}`

### 成本与上下文

- `review_tokens_total{model,direction}`
- `review_cost_usd_total{tenant,model}`
- `review_context_peak_tokens{group}`
- `review_budget_level_total{level}`
- `review_cache_hit_total`

### 工具与安全

- `review_tool_calls_total{tool,decision}`
- `review_tool_errors_total{tool,code}`
- `review_tool_latency_seconds{tool}`
- `review_write_denied_total{reason}`
- `review_confirmation_pending`
- `review_auth_failures_total{surface}`

## 4. SLO 示例

| SLO | 目标 | 说明 |
|---|---|---|
| 可用性 | 99.5%/月 | `/api/health` 与 run 提交成功率 |
| 运行时延 | P95 < 10 min | 单 PR 从入队到终态 |
| 失败可见性 | 100% | 所有失败都有 stop_reason 与 trace |
| 预算遵守 | 99% | 不出现超过硬上限的运行 |
| 审计完整 | 100% | 写操作与拒绝都有 audit 记录 |

SLO 是示例，真实值要按模型与仓库规模压测后定。

## 5. 告警

| 告警 | 条件 | 动作 |
|---|---|---|
| 错误率升高 | 5xx/parse_error 比例 > 阈值 5 min | 查 provider、schema、prompt |
| 队列积压 | depth > 阈值 10 min | 扩容 worker / 限流 |
| 预算耗尽异常 | `budget_exceeded` 比例突增 | 查 diff 规模、循环、工具 |
| Verifier 异常 | refuted 比例突增/骤降 | 查 verifier 模型与行号契约 |
| 写拒绝异常 | `write_denied` 突增 | 查 token/CI 配置/攻击 |
| 成本异常 | 租户小时成本 > 预算 | 降级/熔断/通知 |
| 审计写入失败 | audit 写失败 | 停写操作，避免无审计执行 |

告警必须带 run_id 或 tenant_id 的查询入口，不能只报“错误率高了”。

## 6. Dashboard

当前 Dashboard 是只读控制台，展示：

- run 列表与 provenance（回放/真实/本地 CI）；
- 总览：步数、token、水位、finding 漏斗；
- Agent 时间线：角色、phase、工具、耗时、水位；
- 结论与裁决：finding、verdict、冲突；
- 上下文管理、工具/MCP、原始 JSON；
- 消融实验、协议对话、故障矩阵、审计日志。

生产化需要补：

- 按租户/仓库/时间过滤；
- 成本与 SLO 面板；
- 告警跳转与 run 深链（当前支持 `?run=<id>&tab=<tab>`）；
- 权限控制，不能让所有登录用户看所有租户。

## 7. 脱敏与隐私

- 日志写入前对环境变量中的 KEY/TOKEN/SECRET/PASSWORD 做递归脱敏。
- diff 可能包含密钥、内部 URL、用户数据；对象存储加密，访问审计。
- trace 默认不落原始 thought；需要时单独开关并限权。
- 审计保留操作者身份，但不记录凭据明文。
- 删除请求按租户级联，保留必要的合规审计副本。

## 8. 当前实现与缺口

已实现：

- JSONL trace/checkpoint、audit/context/protocol 日志；
- 指标计算与 bootstrap 置信区间；
- Dashboard 的 run/trace/context/audit 视图；
- 失败矩阵与 provenance 标注；
- 日志脱敏与 MCP token。

缺口：

- 没有 Prometheus 指标端点与集中日志；
- 没有队列/租户/SLO；
- Dashboard 没有鉴权与多租户过滤；
- 告警规则尚未落地为代码。

这些缺口在 `docs/production.md` 的迁移顺序里，不假装已经完成。