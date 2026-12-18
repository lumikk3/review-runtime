# 失败分析：10 类问题与归因模板

这份文档不是“已知 bug 列表”，而是把误报、漏报和运行时失败归因到具体模块，避免用一句“模型不稳定”结束分析。

## 1. 分类表

| # | 类别 | 典型信号 | 首先查 | 已观察到的例子 |
|---:|---|---|---|---|
| 1 | 上下文截断/摘要丢失 | `budget_level=soft/hard`、finding 缺上下文 | `runtime/context.py` | 故障矩阵 `context_overflow` |
| 2 | 工具超时/退避耗尽 | `TIMEOUT`、`degraded=true` | `runtime/tools.py`、`tools/*` | 故障矩阵 `static_check_timeout` |
| 3 | 角色超时导致漏检 | `missing_role`、continued 数下降 | `runtime/roles.py` | 故障矩阵 `role_timeout` |
| 4 | 行号漂移/标注错位 | IoU 不命中但语义正确 | 数据集 label、diff 版本 | 旧 D 组报告与当前 diff 错配 |
| 5 | Verifier 误判/孤儿 verdict | confirmed/refuted 与人工判断相反；去重后仍有旧 finding 的 verdict | `tools/findings.py`、聚合 | D 组 1 finding / 2 confirmed（已修） |
| 6 | 冲突未去重 | 同一冲突重复出现 | `aggregation/report.py` | pilot 报告两条相同 `hunk_id_mismatch` |
| 7 | 模型幻觉/证据不实 | evidence 不引用目标行、行号不存在 | prompt、Verifier | `line_drift` 注入场景 |
| 8 | 解析失败/非法 JSON | `parse_error`、`parse_ok=0` | `runtime/messages.py`、baseline | 故障矩阵 `invalid_json_or_schema` |
| 9 | 写操作拒绝/挂起 | `needs_human`、`PERMISSION_DENIED` | `runtime/loop.py`、`cli.py` | 故障矩阵 `sandbox_failure` |
| 10 | 预算/步数耗尽 | `budget_exceeded`、`max_steps`、`stuck` | `runtime/loop.py` | 旧 D 组报告 23 步耗尽 |

## 2. 每条怎么处理

### 1. 上下文截断/摘要丢失

- **识别**：运行有 `hard`/`overflow` 水位，但报告漏掉了后半段 diff 的问题。
- **归因**：摘要把关键代码压掉，或 pinned 消息设置错误。
- **处理**：用 `fetch_original` 回取原文；检查摘要收益阈值；不要把“截断”当成模型能力问题。
- **回归**：构造超长 diff，断言 pinned 消息仍在、原文可按 ref_id 回取。

### 2. 工具超时/退避耗尽

- **识别**：`error_code=TIMEOUT` 重复出现，最终 `degraded=true`。
- **归因**：外部检查器无响应，或超时阈值过短。
- **处理**：确认退避次数与上限；降级后仍保留已完成 finding；不要把超时重试成无限循环。
- **回归**：故障注入 `static_check_timeout`，断言 3 次退避后降级。

### 3. 角色超时导致漏检

- **识别**：某个角色没有产出，`missing_role` 出现在冲突里。
- **归因**：单角色模型/工具慢，或角色 prompt 过长。
- **处理**：其他角色继续；报告显式标记缺失角色；不要静默当成“该角色认为没问题”。
- **回归**：故障注入 `role_timeout`，断言 continued=2 且缺失角色被记录。

### 4. 行号漂移/标注错位

- **识别**：finding 语义正确，但 file/line 对不上；报告和 diff 版本不一致。
- **归因**：PR 更新、报告复用、label 按旧行号标注。
- **处理**：用 `run_id` 校验报告与 diff；重新对当前 diff 运行；标注时记录 diff sha256。
- **已观察**：pilot 的测试回归标签 `tests/test_cart.py:13-18` 跨 6 行、只有 3 行新增；模型报 `17-18`，只覆盖 2/6 行，仍低于 recall 的 50% 门槛。`label_audit.py` 会直接警告这类过宽标签。
- **回归**：`score_report.py` 的 run_id 校验测试；`line_drift` 故障场景；`test_label_audit.py`。

### 5. Verifier 误判/重复验证

- **识别**：人工确认 finding 正确，但 Verifier `refuted`；或去重后一个 finding 仍带多条 verdict。
- **归因**：三问检查过严/过松；或 `resolve_conflicts` 合并 finding 后，旧 finding id 的 verdict 没有从报告里过滤。
- **处理**：看 `code_exists`/`trigger_valid`/`fix_safe` 哪一问失败；`verify_finding` 对同一 finding 返回首次 verdict；`build_report` 只保留最终 finding id 的 verdict（已实现）。
- **回归**：`test_verify_finding_is_idempotent`、`test_report_drops_verdicts_for_deduped_duplicate_findings`。

### 6. 冲突未去重

- **识别**：`conflicts` 里同一条 note 重复出现，Dashboard 冲突数虚高。
- **归因**：多轮/多角色各自写冲突，聚合层没按 `(kind, note, finding_id)` 去重。
- **处理**：聚合时去重；保留首次出现的时间与来源。已在 `publish` 与 `build_report` 双层实现。
- **回归**：pilot 报告回归测试，断言重复 `hunk_id_mismatch` 只保留 1 条。

### 7. 模型幻觉/证据不实

- **识别**：finding 的文件/行号不存在，或 evidence 没有引用该行标识符。
- **归因**：模型根据常识补代码，未真正读 diff。
- **处理**：Verifier `code_exists=false` 直接 refuted；prompt 明确“不猜测未出现的代码”。
- **回归**：`line_drift` 场景；prompt 契约测试。

### 8. 解析失败/非法 JSON

- **识别**：`parse_error`、`parse_ok=0`，报告为空。
- **归因**：模型输出 markdown/多余文字；schema 变化。
- **处理**：一次修复重试；仍失败就按失败计入，不要用正则“猜”出 finding。
- **回归**：故障注入 `invalid_json_or_schema`；baseline 测试 parse failure。

### 9. 写操作拒绝/挂起

- **识别**：`needs_human`、`PERMISSION_DENIED`、确认令牌未消费。
- **归因**：工具被门禁拦截、CI 禁用写、沙箱拒绝。
- **处理**：确认是否为预期；`REVIEW_DISABLE_WRITES=1` 下必须硬拒绝；一次性令牌只能消费一次。
- **回归**：写门禁、prompt injection、MCP 401 测试。

### 10. 预算/步数耗尽

- **识别**：`budget_exceeded`、`max_steps`、`stuck`。
- **归因**：工具循环、重复调用、上下文膨胀、任务本身过大。
- **处理**：单列统计，不混入 completed；看峰值水位与重复动作；调整预算或拆任务。
- **回归**：`context_overflow`、`repeated_tool_call` 故障场景；旧 D 组报告作为真实预算案例。

## 3. 抽 10 例的流程

1. 从评测结果里取 5 个 false positive + 5 个 false negative（没有就跑故障矩阵）。
2. 每条记录：run_id、group、模型、prompt_version、输入 diff sha256、finding/verdict 原文。
3. 先判“标注是否歧义”，再判“运行时/模型问题”；标注问题不算模型失败。
4. 归因到上表的一个主类别，允许写一个次类别。
5. 给出一个可执行的回归测试或监控项；没有回归项的结论不算完成。

## 4. 记录模板

```text
case_id:
run_id:
group / model / prompt_version:
diff sha256:
期望:
实际:
主归因: <上表编号>
次归因:
证据: <trace 行号 / finding id / verdict>
修复:
回归:
还不能确定:
```

## 5. 当前状态

- 故障矩阵 10/10 场景通过，说明恢复路径可运行；
- 真实 pilot 第一次 `blocked` 且 0 finding，当时未保留 trace；重生成脚本已改为失败时保留 trace；
- 第二次真实运行 9 条 finding、命中 5/7：测试回归标签行号过宽（只覆盖 2/6 行）、style 标签只覆盖换行、安全 finding 与 bug 标签类别不同，是已观察到的标注粒度问题；
- 真实 pilot 暴露的重复冲突、去重后孤儿 verdict 已修并补回归；
- 原 pilot 缺 model/prompt/git 元数据的问题已通过 `metadata` 与 `provenance.json` 修补，当前报告已是 live；
- 还没有足量真实 PR 的误报/漏报样本，因此这份文档是归因框架，不是完整统计。