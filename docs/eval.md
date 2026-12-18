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
| `completion_rate` | `stop_reason=completed` 的运行比例；未完成运行的质量指标为 `null`，不参与均值 |
| `recall` | label 行范围至少有一半被 finding 覆盖的 label / label 总数（同文件、同类别） |
| `precision` | 与至少一个 label 有行重叠的 finding / finding 总数（同文件、同类别） |
| `false_positive_rate` | 与任何 label 都没有行重叠的 finding / finding 总数（同文件、同类别） |
| `negative_case_accuracy` | 负例中零 finding 的比例 |
| `line_accuracy` | finding 行号区间完整落入 label 的 finding 比例（精确行定位） |
| `hallucinated_findings` | Verdict `code_exists=false` 的去重 finding 数 |
| `context_peak_tokens` | 运行上下文峰值 |
| `cumulative_tokens` | 全部输入/输出 token |
| `cost_usd` | 按 `pricing.yaml` 中该模型单价计算；未配置则为 `null` |
| `latency_p95_ms` | 每步 wall time 的 P95 |
| `stuck_or_overflow_events` | `stuck` / `budget_exceeded` 的运行数 |

命中分三层：recall 要求 finding **覆盖至少一半 label 行**（单行标签等价于有重叠）；
precision 只要求同文件、同类别、至少一行重叠；`line_accuracy` 仍要求 finding 完整落入
label，因此“报得宽”会命中 recall 但拉低 line_accuracy。不再用单一 IoU > 0.50 同时决定
recall 和 precision。不使用 LLM 或 embedding 打分。

## 5. 统计

- 每个指标报告均值 + bootstrap 95% 置信区间（`--seed` 固定）；
- 组间比较用**按 case 配对**的差值，而不是直接比较两个独立均值；
- 样本量小的时候区间会很宽；不要只报一个点估计；
- 如果 D 相对 baseline 的区间跨 0，就如实说“没有观察到稳定增益”。

输出示例：

```text
| group | n | completed | recall | precision | FP/PR | cost/PR | p95 latency |
|---|---:|---:|---:|---:|---:|---:|---:|
| oneshot | 90 | 1.00 | 0.xx [0.xx, 0.xx] | ... |
| A | 90 | 1.00 | ... |
| D | 90 | 0.97 | ... |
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

- 确定性回放只能证明链路正确，不是效果结论；真实模型已有 `minimal.diff` 五组单次试点（n=1）、playground 两次运行、8 条 Flask 真实负例单次 pilot，以及 formal-v2 单次 baseline + D；
- 8 条负例 pilot 的 8/8 运行完成，平均 98.7k token/PR；共 17 条 finding，其中 11 条 style/nit、6 条 bug/security、仅 1 条 major；3/8 零 finding、5/8 至少一条。这是误报线索，不是召回率或幻觉率；
- 8 条只有单次、无 baseline、无重复，且负例标签口径偏严；不能据此宣称模型效果；
- 正例数据源已筛选到 `encode/httpx`：31 条 `merged + label:bug + comments:>0` 候选，其中 8 条有 17 个行内 review thread、30 条评论。但这些线程全部标记为 resolved，多数问题在合并前已修复，**不能自动当最终 diff 的标签**；
- 已按路线 A 抓取评论时 diff：17 个 thread 中 12 个能精确定位到评论时 commit 的新增行；语义复核后确认 11 条（5 core bug/performance + 6 style），剔除 1 条只质疑 `-1` 的帧大小评论；两份 dataset 均通过 `label_audit --strict`；
- 11 条已由项目作者逐条人工确认（`confirmed_by_human`，2026-12-18）；随后新增 5 条核心正例，core 扩到 10 条，并与 8 条 Flask 负例合并为 18 case 的 formal-v2 冻结集（sha256 `2035c118...`）；5 条 core smoke 已完成（见下），但不能当完整模型评测；
- 2026-12-18 的 core smoke：160k 首轮 `budget_exceeded` 后，把 D/Dprime 提高到 300k / 48 步并修复 `DiskCachingClient.model`；5 条最终 5/5 completed。按新三层口径，recall 0.4、precision 0.107、FP rate 0.893，平均 138,073 token/case、p95 104s。24 条 finding 中只有 `pr-1469` 精确命中，`pr-1349` 的宽范围 finding 命中 recall 但 line_accuracy 为 0；`pr-153`/`pr-2423` 仍因类别或行范围不覆盖漏检，且有未标注的真实问题。这轮只能作为 smoke，不能报告为模型效果结论；
- 2026-12-18 的 formal-v2 单次评测：18 case、36/36 完成。baseline recall 0.5、precision 0.375、FP 0.417、4/8 负例静默、13,282 token/case；D recall 0.6、precision 0.105、FP 0.845、1/8 负例静默、114,739 token/case。配对 recall +0.1 [-0.2, 0.4] 跨 0；precision -0.243 [-0.458, -0.056] 与 FP +0.429 [0.231, 0.635] 均显著变差。D 只多命中 1 个 case，不能宣称多角色整体更好，详见案例 06；
- 2026-12-18 的 Dprecision 精度消融：同一 18 case、同一模型、单次重复；style 过滤 + 同区 security 合并 + test_auditor。17/18 完成（`pr-2535` 在 314,007 token 时 `budget_exceeded`），recall 0.778 [0.444, 1.000]（n=9）、precision 0.333 [0.135, 0.571]（n=13）、FP 0.510 [0.304, 0.721]（n=17）、负例静默 4/8、line accuracy 0.115、132,955 token/case。相对 D：precision +0.196 [0.049, 0.365]、FP -0.326 [-0.525, -0.147]、负例静默 +0.375 [0.125, 0.750]，但 recall +0.111 [-0.222, 0.444] 跨 0；相对 baseline：recall +0.222 [0.000, 0.556]、precision -0.046 [-0.241, 0.139]、line accuracy -0.167 [-0.389, 0.000]。这轮说明 style 分流和测试角色有效，但还不能证明 Dprecision 整体优于 baseline；详见案例 08；
- 因此 README 已放 formal-v2 单次结果与 Dprecision 消融，但明确标注 repeats=1，不把单次数字写成稳定组间增益。baseline/D 记录于 prompt `2026-12-17-r1`，Dprecision 为 `2026-12-18-r1`，严格同版本消融仍需重跑；
- 下一步：先在同一 prompt 版本下重跑 baseline + D，消除版本差异；给 test_auditor 增加角色级 token 预算或降低步数上限，修复 `pr-2535` 预算失败；随后跑至少 3 次重复与 Dprime/A/B/C 同批对比。冻结集见 [eval-artifacts/formal-v2](eval-artifacts/formal-v2/manifest.json)，单次结果见 [eval-artifacts/formal-v2-eval](eval-artifacts/formal-v2-eval/manifest.json)，精度消融见 [eval-artifacts/formal-v2-dprecision](eval-artifacts/formal-v2-dprecision/manifest.json)，smoke 结果见 [eval-artifacts/httpx-core-smoke](eval-artifacts/httpx-core-smoke/manifest.json)。

## 10. 成本

- 单价只从 `review_runtime/evals/pricing.yaml` 读取；
- 模型没有配置价格时 `cost_usd = null`，不会借用 `gpt-4o-mini` 的价格；
- 报告实际使用的模型名与价格来源；
- 预算、截断、缓存、模型分级是控制成本的运行时手段，不是评测后的解释。