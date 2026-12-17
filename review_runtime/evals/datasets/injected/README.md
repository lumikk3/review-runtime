# 注入缺陷数据集

- 正例：32 条，覆盖 bug/security/performance/style；
- 负例：10 条，均为安全修复；
- 每条正例只有一个主要缺陷，标签行号落在 diff 新增行；
- 重新生成：`python scripts/build_injected_dataset.py --force`；
- 用途：机制评测与回归，不是真实 PR 质量结论。
