# 案例研究索引

这九个案例都来自仓库里可核对的数据，不是事后编的故事：

| 案例 | 类型 | 数据来源 | 结论 |
|---|---|---|---|
| [01 五组在简单样例上的负结果](01-five-group-easy-case.md) | 失败/负结果 | `reports/real_five_group_comparison.md`（本地，未入库） | 简单 diff 上多角色没有带来召回增益，只增加成本 |
| [02 真实 pilot 的 9 条 finding](02-live-pilot.md) | 成功与失败各一次 | `review_runtime/evals/real_pilot/` | 第一次 blocked，第二次 9 条 finding、5/7 命中；标签粒度影响分数 |
| [03 报告错配与预算终止](03-stale-report-and-budget.md) | 失败/防护 | playground 的 D 组报告 | run_id 校验拦住旧 diff 报告；预算终止需单独归因 |
| [04 真实 PR 负例评测](04-real-pr-negative-eval.md) | 失败/工程结论 | `reports/datasets/flask-12/`、`reports/datasets/pytest-reviewed/`（本地，未入库） | 解析截断与 D 组预算耗尽先暴露；未完成运行不能当误报率 |
| [05 真实 PR 数据源选择](05-real-pr-source-selection.md) | 数据源/工程结论 | `docs/eval-artifacts/formal-v2/manifest.json` | 选定 encode/httpx；11 条标签经人工确认后扩展 5 条，core 共 10 条；与 8 条负例合并为 18 case 冻结集 |
| [06 formal-v2 单次评测](06-formal-v2-baseline-d.md) | 正式结果/负结论 | `docs/eval-artifacts/formal-v2-eval/manifest.json` | 10 正例 + 8 负例；36/36 完成；D recall +0.1 但区间跨 0，precision/FP 显著变差，token 8.64 倍 |
| [07 formal-v2 误差分析](07-formal-v2-error-analysis.md) | 误差归因/改进 | `docs/eval-artifacts/formal-v2-eval/error-analysis.json` | D 的 51 条误报中 30 条 style；9 条同区域类别错；4 个漏检源于测试文件盲区和类别/行号偏差 |
| [08 Dprecision 精度消融](08-dprecision-ablation.md) | 消融/部分成功 | `docs/eval-artifacts/formal-v2-dprecision/manifest.json` | style 归零后 precision/FP/负例静默显著改善，但 recall 仍不稳，17/18 完成，token 是 baseline 的 10 倍 |
| [09 LangGraph 多角色 pilot](09-langgraph-pilot.md) | 横向对比/pilot | `docs/eval-artifacts/langgraph-pilot/manifest.json` | 图编排能跑三角色，41k token 找回标签，但 8 条中 7 条误报；n=1，不能当汇总结论 |

每个案例按同一结构写：

1. 输入与标注；
2. 运行配置；
3. 结果；
4. 归因；
5. 改进行动；
6. 这个案例不能证明什么。

写案例时优先保留失败和反例。只写成功案例，面试官会怀疑数据是挑过的。