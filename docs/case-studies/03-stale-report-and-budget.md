# 案例 03：报告错配与预算终止

## 1. 输入与标注

- 当前 diff：`review_runtime/evals/real_pilot/pr.diff`（函数式 `app/cart.py`）
- playground 里另有一份 D 组报告：`review-0bb61949009640ab-d.json`
- 该报告的 finding 指向 `app/cart.py:27`、`app/cart.py:45`，来自更早的 class 版本 diff，不是当前输入。

## 2. 运行配置

- 旧报告：run_id `review-0bb61949009640ab-d`，stop_reason `budget_exceeded`
- 旧报告指标：23 步、85,672 token、上下文峰值 5,649、拦截误报 1 条
- 当前 diff + D 组计算出的期望 run_id：`review-c6a83b2e56727d03-d`

## 3. 结果

- 如果直接把旧报告当当前 diff 的结果，会得到 8 条 finding，行号全部错位。
- `scripts/score_report.py` 默认校验 `run_id` 与 `diff + group`，会拒绝这份报告：

```text
报告 'review-0bb61949009640ab-d' 与数据集 diff + 组 D 计算出的
'review-c6a83b2e56727d03-d' 不一致
```

- 旧报告本身以 `budget_exceeded` 停止，说明它在 23 步时耗尽预算；这不是“评审完成但没发现问题”，不能按 completed 解读。

## 4. 归因

- 报告文件按 run_id 命名，但人工复制/改名时仍可能错配；只靠文件名不可靠。
- 预算终止与“正常完成”必须分开统计，否则 recall 会被低估。
- 旧 diff 的 hunk 行号与新 diff 不同，IoU 匹配会系统性失败。

## 5. 改进

1. 评分入口强制校验 run_id（已实现），绕过时必须显式 `--skip-run-id-check`。
2. 报告和数据集一起归档，归档目录记录 diff 的 sha256。
3. 评测汇总把 `budget_exceeded` 单列，不混进 completed 的均值。
4. Dashboard 对 `budget_exceeded` 用不同颜色，并显示峰值水位。

## 6. 不能证明什么

- 不能说明 D 组在旧 diff 上效果差；它只是没有跑完。
- 不能说明当前 diff 上 D 组也会预算耗尽。
- 不能替代真实重复运行。

这个案例的价值是：**错配和预算终止都能被工具发现，而不是变成一张看起来合理的错误结果表。**