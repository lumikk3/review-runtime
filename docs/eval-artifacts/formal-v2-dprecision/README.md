# formal-v2 Dprecision 精度消融结果

- 数据集：formal-v2，18 case（10 正例 + 8 负例），sha256 `2035c118...`
- 模型：`deepseek-v4.1-flash`，seed 7，单次重复
- 配置：D 的多角色 / 预算 / 独立 Verifier + style 过滤 + 测试角色，300k / 48 步
- 完成率：17/18；`pr-2535-netrc-empty-password` 在 314,007 token 时 `budget_exceeded`
- 标签与三层指标口径未改

| group | completed | recall | precision | FP rate | negative silence | line accuracy | token/case |
|---|---:|---:|---:|---:|---:|---:|---:|
| one-shot baseline | 18/18 | 0.500 [0.200, 0.800] | 0.375 [0.125, 0.625] | 0.417 [0.194, 0.639] | 4/8 | 0.250 [0.000, 0.500] | 13,282 |
| D | 18/18 | 0.600 [0.300, 0.900] | 0.105 [0.034, 0.180] | 0.845 [0.708, 0.953] | 1/8 | 0.049 [0.000, 0.127] | 114,739 |
| Dprecision | 17/18 | 0.778 [0.444, 1.000] | 0.333 [0.135, 0.571] | 0.510 [0.304, 0.721] | 4/8 | 0.115 [0.000, 0.308] | 132,955 |

指标有效样本量不同：recall 10/10/9，precision 12/17/13，FP 18/18/17，负例 8，
line accuracy 12/17/13，token 与完成率 18。

配对差值（Dprecision - D）：

- recall +0.111 [-0.222, 0.444]，跨 0；
- precision +0.196 [0.049, 0.365]；
- FP rate -0.326 [-0.525, -0.147]；
- 负例静默 +0.375 [0.125, 0.750]；
- line accuracy +0.051 [0.000, 0.154]；
- token/case +18,216 [6,154,31,854]；
- completion -0.056 [-0.167, 0.000]。

配对差值（Dprecision - baseline）：

- recall +0.222 [0.000, 0.556]；
- precision -0.046 [-0.241, 0.139]；
- FP rate +0.127 [-0.162, 0.397]；
- 负例静默 0.000 [-0.500, 0.500]；
- line accuracy -0.167 [-0.389, 0.000]；
- token/case +119,673。

解读：style 从 D 的 30 条降到 0 条，精度、误报和负例静默相对 D 显著改善，与 baseline 的
精度差距也不再显著；但 recall 区间仍跨 0 / 触及 0，line accuracy 仍低于 baseline，
`pr-2535` 因第 4 个角色增加 token 而预算失败，总 token 是 baseline 的 10.0 倍。
这轮单次消融不支持“Dprecision 整体优于 baseline”。

关键变化：

- 新增命中 `pr-1349-ipv6`（test_auditor 找到测试参数化问题）与 `pr-3697`；
- 丢失 `pr-2423`；`pr-1349-http` 仍漏检；`pr-2535` 未完成；
- `pr-1469`、`pr-3045`、`pr-3769` 的 precision 为 1.0；
- 31 条 finding 中 8 条命中；23 条非命中里负例 7、其他文件 7、同文件无重叠 7、
  类别不同 2；最终 0 条 style；
- test_auditor 共 7 条 finding：1 条命中、6 条非命中、2 条落在负例上。

限制：单次、n=18；baseline/D 使用 prompt `2026-12-17-r1`，Dprecision 使用
`2026-12-18-r1`，严格消融仍需同版本重跑；只有一个模型和 seed；没有 Dprime / A/B/C
同批数据；部分非命中 finding 可能是真实但未标注的问题；`cost_usd` 为空；p95 是单步延迟。

详细分析见 [案例 08](../../case-studies/08-dprecision-ablation.md)。

后续修复（2026-12-19）：给 test_auditor 增加 40k token 软上限后，单 case 重跑
`pr-2535` 以 243,976 token、27 步完成，不再 `budget_exceeded`；test_auditor 在
44,228 token 时触发软上限。它仍只输出 1 条 security/minor finding（标签是 bug/minor），
所以这个 case 的召回/精度仍是 0；修复解决的是完成率，不是类别判断。完整 18 case
尚未重跑。复现记录见 [budget-fix.md](budget-fix.md)。