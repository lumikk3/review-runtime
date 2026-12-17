# 评测协议

这份文档定义“真实效果”的证据标准。回放数据只用于回归与冒烟；真实 PR 数据才用于效果结论。

## 1. 两种评测模式

| 模式 | 数据 | 作用 | 能不能当效果结论 |
|---|---|---|---|
| `deterministic_replay` | `sample_replays.json` / `dataset.yaml` | 证明状态机、工具、预算、恢复、聚合链路可运行 | **不能** |
| `live_labeled` | 真实模型 + 人工标注 PR | 回答“在真实 PR 上效果如何” | 可以，但必须报告样本量与不确定性 |

`scripts/evaluate.py` 会在输出里显式写 `evaluation_mode`，样例模式还会写 `warning`。不要删除这些字段。

## 2. 数据集

最低可接受配置：

- **30 条注入缺陷 PR**：在干净 PR 上注入一个已知 bug/security/perf/style 问题，标签行号确定；
- **30 条真实 PR**：公开仓库已合并 PR，人工标注或人工复核 review comment 的文件/行号/类别/严重度；
- 每条 case 只有一个主要缺陷，便于归因；
- 负例（没有问题）单独成组，用于 `negative_case_accuracy`；
- 标注规则：
  - `category` ∈ `bug/security/performance/style`
  - `severity` ∈ `blocker/major/minor/nit`
  - 行号是 diff 新文件的真实行号，区间必须包含问题代码；
  - 不要为了让模型命中而修改 label。

模板：

- [real.example.yaml](../review_runtime/evals/datasets/real.example.yaml)
- [injected.example.yaml](../review_runtime/evals/datasets/injected.example.yaml)

抓取公开 PR：

```bash
python scripts/fetch_prs.py --repo pallets/flask --limit 30
# 输出 reports/datasets/pallets-flask/dataset.yaml + pr-*.diff
# labels 初始为空，必须人工标注后再评测
```

标注前先读 [docs/labeling.md](labeling.md)。标完必须运行审计并记下 `dataset_sha256`：

```bash
python scripts/label_audit.py --dataset reports/datasets/pallets-flask/dataset.yaml --strict
```

审计会检查标签是否落在新增行、是否有重复/过宽标签，并生成 `label-audit.json` / `label-audit.md`。

## 3. 运行协议

```bash
export LLM_API_KEY=...
export LLM_MODEL=<你的模型>

python scripts/evaluate.py \
  --dataset reports/datasets/real/dataset.yaml \
  --groups A,B,C,D,Dprime \
  --baseline --repeats 3 \
  --pricing review_runtime/evals/pricing.yaml \
  --out reports/eval-real --trace-dir traces/eval-real
```

- 同模型、同 temperature（当前客户端使用服务端默认值）、同 dataset；
- 每个 case 每组重复 3 次（至少 2 次），用 `--repeats`；
- baseline：同模型、同 diff、单 prompt、无工具、无多角色、无预算；
- 每组独立 trace 与 LLM 缓存目录，重复次数不会误命中上一轮的缓存；
- 默认每次清理旧结果；需要续跑时显式 `--resume`；
- 结果记录 `prompt_version`（`review_runtime/config.py`）；改 prompt 必须递增版本并重跑回归。

## 4. 指标

| key | 含义 |
|---|---|
| `recall` | 被至少一个 finding 命中的 label / label 总数 |
| `precision` | 命中 label 的 finding / finding 总数 |
| `false_positive_rate` | 未命中任何 label 的 finding / finding 总数 |
| `negative_case_accuracy` | 负例中零 finding 的比例 |
| `line_accuracy` | 文件/类别相同且行号区间完整落入 label 的 finding 比例 |
| `hallucinated_findings` | Verdict `code_exists=false` 的去重 finding 数 |
| `context_peak_tokens` | 运行上下文峰值 |
| `cumulative_tokens` | 全部输入/输出 token |
| `cost_usd` | 按 `pricing.yaml` 中该模型单价计算；未配置则为 `null` |
| `latency_p95_ms` | 每步 wall time 的 P95 |
| `stuck_or_overflow_events` | `stuck` / `budget_exceeded` 的运行数 |

命中规则：文件相同、类别相同、闭区间 IoU **> 0.50**。不使用 LLM 或 embedding 打分。

## 5. 统计

- 每个指标报告均值 + bootstrap 95% 置信区间（`--seed` 固定）；
- 组间比较用**按 case 配对**的差值，而不是直接比较两个独立均值；
- 样本量小的时候区间会很宽；不要只报一个点估计；
- 如果 D 相对 baseline 的区间跨 0，就如实说“没有观察到稳定增益”。

输出示例：

```text
| group | n | recall | precision | FP/PR | cost/PR | p95 latency |
|---|---:|---:|---:|---:|---:|---:|
| oneshot | 90 | 0.xx [0.xx, 0.xx] | ... |
| A | 90 | ... |
| D | 90 | ... |
```

## 6. 结果表模板

真实跑完后，把 `reports/eval/evaluation.md` 的主表贴到 README 的“结果”位置，并同时保留：

- 样本量、模型、价格来源；
- 置信区间；
- `deterministic_replay` 与 `live_labeled` 的区分；
- 至少 3 个 case study。

## 7. Case study 模板

每个 case study 写清楚：

1. **输入**：PR 链接/编号、diff 摘要、标注问题；
2. **运行**：group、模型、trace 文件路径；
3. **结果**：finding 是否命中、行号/类别、Verifier 判定；
4. **归因**：上下文截断、工具失败、Verifier 误判、模型幻觉、标注歧义；
5. **改进**：对应到代码模块或 prompt 的具体改动。

至少覆盖：

- 一个成功案例；
- 一个误报案例；
- 一个运行时失败/恢复案例。

## 8. 失败分析

抽 10 个 false positive / false negative，按以下类别归因：

| 类别 | 对应模块 |
|---|---|
| 上下文截断/摘要丢失 | `runtime/context.py` |
| 工具失败/超时 | `runtime/tools.py`、`tools/*` |
| Verifier 误判 | `tools/findings.py::verify_finding` |
| 多角色漏检 | `runtime/roles.py`、`roles/*.md` |
| 模型幻觉/证据不实 | 模型与 prompt |
| 标注歧义/行号漂移 | 数据集与标注流程 |

## 9. 当前证据状态

- 主指标来自确定性回放：只能证明链路正确；
- 真实模型只有 `minimal.diff` 上的单次五组试点（n=1），以及 playground pilot 的两次运行（一次 blocked、一次 completed，9 findings / 5/7 命中）；
- 仓库因此把结果表留为占位，不把回放 1.0 写成效果结论；
- 下一步：30 注入 + 30 真实 PR、3 次重复、baseline 与五组同批运行，替换占位表。

## 10. 成本

- 单价只从 `review_runtime/evals/pricing.yaml` 读取；
- 模型没有配置价格时 `cost_usd = null`，不会借用 `gpt-4o-mini` 的价格；
- 报告实际使用的模型名与价格来源；
- 预算、截断、缓存、模型分级是控制成本的运行时手段，不是评测后的解释。