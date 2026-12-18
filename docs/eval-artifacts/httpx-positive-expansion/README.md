# httpx 正例扩展候选

`manifest.json` 记录 5 条新的 bug 候选标签，全部按 `original_commit_id`（评论时提交）
重建 diff，并通过 `label_audit --strict`。

- 2 条来自已合并 PR：`pr-2535`、`pr-3045`；
- 3 条来自选择时仍开放的 PR：`pr-3882`、`pr-3769`、`pr-3697`；
- 5 条均已由项目作者逐条确认（`confirmed_by_human`），并合入 core v2；
- 开放 PR 的评论有明确复现，但修复尚未合并；正式报告必须保留这个限制。

候选 dataset 在本地 `reports/datasets/httpx-review-commits/dataset.core.candidates.yaml`，
sha256 为 `8b626163...`。确认后已与原有 5 条核心标签合并为
`dataset.core.v2.yaml`（sha256 `b454273c...`），正式合并数据集见
`docs/eval-artifacts/formal-v2/`。