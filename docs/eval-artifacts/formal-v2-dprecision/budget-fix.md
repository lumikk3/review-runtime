# test_auditor 角色预算验证

2026-12-19 对 `pr-2535-netrc-empty-password` 做单 case 重跑，验证 40k token 软上限。

- 命令：

  ```powershell
  python -m review_runtime.cli review `
    --diff reports/datasets/httpx-review-commits/review-2535-fe7e4e79.diff `
    --group Dprecision `
    --data-dir ./.review_data_pr2535_budget
  ```

- run_id：`review-9850545c9e9e5dd0-dprecision`
- diff sha256：`9850545c9e9e5dd021c1b6c35eb9bad2209df928870601f50b22c19c5fb2eeba`
- 结果：`completed`，27 步，243,976 token
- test_auditor：40k 软上限，实际在 44,228 token 时触发（允许当前步骤完成后停止）
- finding：1 条 `httpx/_auth.py:158-163 security/minor`
- 指标：recall 0、precision 0，因为标签是 `httpx/_auth.py:158 bug/minor`，类别不一致

结论：预算失败已修复；这条 case 仍然是类别漏检，不能说修复提升了召回。完整 18 case
尚未重跑，历史 Dprecision 汇总仍以 17/18 的结果为准。

机器可读记录见 `manifest.json` 的 `budget_fix` 字段。