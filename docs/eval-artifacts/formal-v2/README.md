# formal-v2 冻结数据集

正式评测数据：10 条 `encode/httpx` 真实 PR 正例 + 8 条 `pallets/flask` 真实 PR 负例。  
dataset sha256：`2035c118...`；18 个 case，10 条标签，已通过 `label_audit --strict`。

- 正例：5 条原有核心标签 + 5 条 2026-12-18 新增标签，全部 `confirmed_by_human`；
- 负例：8 条零标签 Flask PR，用于检查静默/误报；
- 新增正例中有 3 条来自开放 PR，评论有复现但修复未合并，报告中必须注明；
- 已跑单次 baseline + D：36/36 完成，结果见 `docs/eval-artifacts/formal-v2-eval/`；
- 还没有重复实验、Dprime 或 A/B/C 同批对比。

候选来源见 `eval-artifacts/httpx-positive-expansion/` 与 `eval-artifacts/httpx-review-commits/`。