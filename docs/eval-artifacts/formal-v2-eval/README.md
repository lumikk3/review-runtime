# formal-v2 单次 baseline + D 结果

- 数据集：formal-v2，18 case（10 正例 + 8 负例），sha256 `2035c118...`
- 模型：`deepseek-v4.1-flash`，prompt `2026-12-17-r1`，seed 7
- 配置：one-shot baseline + D，单次重复，D 预算 300k / 48 步
- 完成率：baseline 18/18，D 18/18，36 次运行无失败

| group | recall | precision | FP rate | negative silence | line accuracy | token/case |
|---|---:|---:|---:|---:|---:|---:|
| one-shot baseline | 0.500 [0.200, 0.800] | 0.375 [0.125, 0.625] | 0.417 [0.194, 0.639] | 4/8 | 0.250 [0.000, 0.500] | 13,282 |
| D | 0.600 [0.300, 0.900] | 0.105 [0.034, 0.180] | 0.845 [0.708, 0.953] | 1/8 | 0.049 [0.000, 0.127] | 114,739 |

配对差值（D - baseline）：

- recall：+0.100 [-0.200, 0.400]，区间跨 0；
- precision：-0.243 [-0.458, -0.056]；
- FP rate：+0.429 [0.231, 0.635]。

解读：D 只多命中 1 个 case（`pr-153`、`pr-2423` 新增，`pr-3697` 丢失），但
finding 从 19 条增到 57 条，8 条负例中只有 1 条保持静默，token 是 baseline 的 8.64 倍。
这组单次结果不支持“多角色整体更好”的结论；主要问题是精度、误报和成本，不是完成率。

限制：单次重复；3 条正例来自开放 PR；没有 A/B/C/Dprime；`cost_usd` 因未配置价格为空；
p95 是单步延迟，不是 case 端到端时间。

误差归因见 [案例 07](../../case-studies/07-formal-v2-error-analysis.md) 与
`error-analysis.json`：D 的 51 条非命中 finding 中 19 条来自负例、12 条来自其他文件、
11 条同文件无行重叠、9 条行重叠但类别不对；30 条是 style。

后续精度消融见 [formal-v2-dprecision](../formal-v2-dprecision/README.md) 与
[案例 08](../../case-studies/08-dprecision-ablation.md)。