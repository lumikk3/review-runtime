# 案例 06：formal-v2 单次评测，多角色召回 +1 但精度显著变差

## 1. 数据与配置

- 数据集：formal-v2，18 case（10 条 `encode/httpx` 正例 + 8 条 `pallets/flask` 负例），sha256 `2035c118...`
- 正例标签：项目作者逐条人工确认；其中 `pr-3882`、`pr-3769`、`pr-3697` 来自选择时仍开放的 PR；
- 模型：`deepseek-v4.1-flash`，prompt `2026-12-17-r1`，seed 7；
- 组别：one-shot baseline + D，单次重复；
- D：多角色 + 独立 Verifier，300k token / 48 步。

## 2. 主结果

| group | completed | recall | precision | FP rate | negative silence | line accuracy | token/case |
|---|---:|---:|---:|---:|---:|---:|---:|
| one-shot baseline | 18/18 | 0.500 [0.200, 0.800] | 0.375 [0.125, 0.625] | 0.417 [0.194, 0.639] | 4/8 | 0.250 [0.000, 0.500] | 13,282 |
| D | 18/18 | 0.600 [0.300, 0.900] | 0.105 [0.034, 0.180] | 0.845 [0.708, 0.953] | 1/8 | 0.049 [0.000, 0.127] | 114,739 |

配对差值：

- recall：+0.100 [-0.200, 0.400]；
- precision：-0.243 [-0.458, -0.056]；
- FP rate：+0.429 [0.231, 0.635]。

recall 的区间跨 0，不能宣称稳定提升；precision 与 FP 的区间不跨 0，说明这组样本里
多角色确实带来了更多误报。

## 3. 逐 case 变化

正例命中：

- baseline 命中 5/10：`pr-1469`、`pr-3045`、`pr-3697`、`pr-3769`、`pr-3882`；
- D 命中 6/10：`pr-153`、`pr-1469`、`pr-2423`、`pr-3045`、`pr-3769`、`pr-3882`；
- D 新增 `pr-153`、`pr-2423`；D 丢失 `pr-3697`；
- 两组都漏掉 `pr-1349` 的两个测试参数、`pr-2535` netrc 空密码；
- D 的 line accuracy 只有 0.049，说明 finding 即使碰到标签，也很少完整落在标签行内。

负例：

- baseline 产生 6 条 finding，4/8 负例保持静默；
- D 产生 19 条 finding，只有 `pr-5903` 保持静默，1/8 静默；
- D 全量 57 条 finding 中 30 条是 style、9 条 security、14 条 bug、4 条 performance；
- 这不是“幻觉率”，因为负例本身可能有合理但未标注的风格意见；但它清楚说明 D 更吵，
  在零标签 PR 上更容易输出未被要求的内容。

## 4. 成本与延迟

- baseline 总 token 239,074；D 总 token 2,065,301，D 是 baseline 的 **8.64 倍**；
- baseline 单步 p95 94,896 ms；D 单步 p95 59,083 ms；
- p95 只描述单步，不是端到端；D 的总运行时间仍明显更长；
- `cost_usd` 为空，因为 `pricing.yaml` 没有 `deepseek-v4.1-flash` 的单价，不能伪造成本。

## 5. 结论

这轮结果不是“多角色更好”，而是一个更有用的负结果：

1. 完成率不是瓶颈：36/36 全部完成，预算和恢复链路可用；
2. 召回只多 1 个 case，且区间跨 0，不能当稳定增益；
3. 主要退化发生在 precision、负例静默和 token：D 的 finding 数量约为 baseline 的 3 倍；
4. 下一步应优先做 Verifier/聚合层的误报抑制、按类别调整输出预算，再做 Dprime 与重复实验，
   而不是直接扩大样本掩盖精度问题。

## 6. 边界

- 单次重复，n=18；bootstrap 区间不是显著性检验；
- 3 条正例来自开放 PR，修复未合并；
- 只有一种模型和 prompt，没有 A/B/C/Dprime 同批对比；
- 负例的“静默”口径偏严，未标注的风格建议也会被计为 FP。

原始结果：`reports/eval-formal-v2-baseline-d/`（本地，未入库）。
可提交索引：`docs/eval-artifacts/formal-v2-eval/manifest.json`。