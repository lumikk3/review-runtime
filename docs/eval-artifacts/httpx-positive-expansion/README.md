# httpx 正例扩展候选

`manifest.json` 记录 5 条新的 bug 候选标签，全部按 `original_commit_id`（评论时提交）
重建 diff，并通过 `label_audit --strict`。

- 2 条来自已合并 PR：`pr-2535`、`pr-3045`；
- 3 条来自选择时仍开放的 PR：`pr-3882`、`pr-3769`、`pr-3697`；
- 状态统一为 `confirmed_by_assistant`，仍需项目作者逐条确认；
- 开放 PR 的评论有明确复现，但修复尚未合并，正式数据集可要求只保留已合并项。

候选 dataset 在本地 `reports/datasets/httpx-review-commits/dataset.core.candidates.yaml`，
sha256 为 `8b626163...`。确认后再与已冻结的 5 条核心标签合并，生成新的 v2 dataset。