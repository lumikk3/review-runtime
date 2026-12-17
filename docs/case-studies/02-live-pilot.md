# 案例 02：真实 pilot 的 7 条 finding

## 1. 输入与标注

- 输入：`review_runtime/evals/real_pilot/pr.diff`（playground 的购物车/优惠券改动）
- 标注：`dataset.yaml` 中 7 条（6 条 bug + 1 条 style）
- 来源：真实模型在 playground 上的一次运行，实验组 B

## 2. 运行配置

- 报告：`report-b.json`
- run_id：`review-c6a83b2e56727d03-b`
- stop_reason：`completed`
- 步数：5；累计 token：26,053；上下文峰值：5,210

## 3. 结果

`score_report.py` 按文件 + 类别 + 行号 IoU > 0.50 评分：

| findings | labels | matched | precision | recall | line accuracy | FP |
|---:|---:|---:|---:|---:|---:|---:|
| 7 | 7 | 7 | 100.0% | 100.0% | 100.0% | 0 |

报告命中了：

1. `average([])` 除零；
2. 删除 `first_item` 空列表守卫；
3. `apply_coupon` 返回值语义变化；
4. `parse_coupon` 无格式校验；
5. 优惠码叠加可超过原价；
6. 测试断言跟随实现改写；
7. 文件末尾缺少换行。

## 4. 归因

- 这个 diff 很小、问题集中，B 组（预算组）已经足够。
- 报告中记录了 `hunk_id_mismatch` 冲突：`parse_diff` 与 `list_hunks` 对 hunk 编号/行号的理解不一致。说明工具之间存在契约漂移，运行时把它保留为冲突，而不是静默覆盖。
- 同一条冲突在 `conflicts` 里出现了两次。已在 `publish` 和 `build_report` 两层按归一化内容去重；旧报告保留原样，不重写历史。
- 报告 ID 为 `h00/h01/h02`，这是组 B（单角色）按 hunk_id 输出，不是旧代码证据。
- 原报告没有 `model`、`prompt_version`、`git_sha`、`generated_at`；`provenance.json` 已标记为 `legacy_unverified`。当前环境没有 `LLM_API_KEY`，所以没有伪造新报告；有 key 后用 `scripts/regenerate_pilot.py --force` 重跑，新报告会带完整元数据。
- 标签由作者对照 diff 和报告整理，**不是盲标**；所以 100% 分数只说明“报告与这组标签自洽”，不能当作独立 recall。

## 5. 改进

1. 给 `parse_diff` 和 `list_hunks` 加同一个 hunk 编号契约测试，消除 `hunk_id_mismatch`。
2. 聚合层对 `conflicts` 去重（已实现）。
3. 真实评测时由第二人盲标，或至少先锁标签再看报告。
4. 有真实模型 key 时重跑 pilot，把 model / prompt / git sha / diff sha 写进报告（脚本已就绪，当前因无 key 未执行）。

## 6. 不能证明什么

- 不能证明模型在真实 PR 上普遍能到 100%；
- 不能证明 B 组优于其他组；
- 不能证明标签没有作者偏见。

它的价值是：**真实模型报告可以被统一口径评分，且工具契约冲突能被记录和复核。**