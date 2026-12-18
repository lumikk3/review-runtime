# 案例 01：简单样例上，多角色没有带来召回增益

## 1. 输入与标注

- 输入：`review_runtime/evals/fixtures/minimal.diff`
- 标注：`app/db.py:4`，`security`，`blocker`（SQL 注入）
- 这是合成样例，不是真实 PR。

## 2. 运行配置

- 模型：`mimo-v2.6-flash`
- 五组：A/B/C/D/Dprime，各 1 次
- 判定：文件 + 类别相同且行号 IoU > 0.50（这是当时的判定口径；当前口径见 `docs/eval.md`）

原始记录（本地运行产物，未入库）：`reports/real_five_group_comparison.md`。

## 3. 结果

| group | stop | steps | tokens | findings | confirmed | refuted | 工具错误 | recall |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| A | completed | 3 | 7,032 | 1 | 0 | 0 | 0 | 1.00 |
| B | completed | 4 | 9,740 | 1 | 0 | 0 | 1 | 1.00 |
| C | completed | 6 | 15,678 | 1 | 0 | 0 | 0 | 1.00 |
| D | completed | 12 | 16,517 | 1 | 2* | 0 | 0 | 1.00 |
| Dprime | completed | 11 | 16,755 | 1 | 1 | 0 | 1 | 1.00 |

\* 这是 2026-12-12 旧聚合口径的计数。D 组最终只有 1 个 finding，却有 2 条 confirmed verdict：两个不同 finding_id 指向同一组被 IoU 去重的 finding，旧版报告把被合并 finding 的 verdict 也保留了下来。当前 `build_report` 会过滤去重后残留的孤儿 verdict，按新口径应为 1。修复与回归见 `tests/test_report.py::test_report_drops_verdicts_for_deduped_duplicate_findings`。

## 4. 归因

- 这条 diff 只有一行明显的 SQL 注入，单角色也能命中，属于“天花板效应”。
- D 组从 3 步涨到 12 步、token 从 7k 涨到 16.5k，但没有提高 recall。
- D 组的 `confirmed=2` 不是模型重复说了两遍，而是去重后残留的孤儿 verdict；当前报告层已过滤，并补了回归测试。
- 该结果不能说明多角色无用，只能说明在这个难度上区分不出来。

## 5. 改进

1. 评测集必须包含单角色容易漏检的案例，否则指标没有区分度。
2. 对 Verifier 做按 `finding_id` 的幂等检查，并过滤被去重 finding 的孤儿 verdict（已实现）。
3. 结果表必须同时报 token/成本，不能只报 recall。
4. 在 README 中把这个案例写成“负结果”，不要藏起来。

## 6. 不能证明什么

- 不能证明 D 组在真实 PR 上更差；
- 不能证明多角色一定更好；
- 不能给出统计显著性。

它只证明：**这套评测能暴露“机制复杂度没有换来效果”的情况**，而项目愿意把这种情况写出来。