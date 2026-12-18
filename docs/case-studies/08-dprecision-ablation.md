# 案例 08：Dprecision 精度消融，精度回到 baseline 附近但召回仍不稳

## 1. 目的与配置

案例 07 的误差分析给出两个主要噪音源：D 的 57 条 finding 中 30 条是 style，9 条与标签
行重叠但类别不一致；另有 2 个漏检标签位于测试文件。于是做一轮**只改运行时、不改标签**
的精度消融：

- 数据集：formal-v2 不变，18 case（10 正例 + 8 负例），sha256 `2035c118...`；
- 模型：`deepseek-v4.1-flash`，seed 7，单次重复；
- 组别：新增 `Dprecision`，与 D 相同：多角色、上下文预算、独立 Verifier、300k token / 48 步；
- 额外改动：
  - `precision_mode`：报告前丢弃 `style` category；security 与同区 bug 的 IoU > 0.5 且
    security 严重度不高于 bug 时，合并 security 重复判断；
  - `test_auditor`：新增第 4 个审查角色，只允许审查 `tests/` / `test_*.py`，finding 的
    category 强制为 `bug`，最多 8 步；本次运行后又加了 40k token 软上限；
  - 过滤在 Verifier 前和冲突处理后再各执行一次，丢弃数量写入 trace decisions。
- 标签、指标口径、模型温度均未改。

需要明确一个条件差异：baseline 与 D 的结果记录在 prompt `2026-12-17-r1`；本次新增角色与
过滤逻辑后，`PROMPT_VERSION` 递增为 `2026-12-18-r1`。现有角色 prompt 文件没有改写，但版本号
已经变化，因此 Dprecision 与旧 D 的配对只能算**方向性消融**，不是严格同版本对照。

## 2. 主结果

| group | completed | recall | precision | FP rate | 负例静默 | line accuracy | token/case |
|---|---:|---:|---:|---:|---:|---:|---:|
| one-shot baseline | 18/18 | 0.500 [0.200, 0.800] | 0.375 [0.125, 0.625] | 0.417 [0.194, 0.639] | 4/8 | 0.250 [0.000, 0.500] | 13,282 |
| D | 18/18 | 0.600 [0.300, 0.900] | 0.105 [0.034, 0.180] | 0.845 [0.708, 0.953] | 1/8 | 0.049 [0.000, 0.127] | 114,739 |
| Dprecision | 17/18 | 0.778 [0.444, 1.000] | 0.333 [0.135, 0.571] | 0.510 [0.304, 0.721] | 4/8 | 0.115 [0.000, 0.308] | 132,955 |

表内每个指标的有效样本量不同：recall 为 10/10/9，precision 为 12/17/13，FP 为 18/18/17，
负例静默固定 8，line accuracy 为 12/17/13，token 与完成率为 18。Dprecision 的 `pr-2535`
未完成，因此不进入 recall / precision 等质量均值。

配对差值（Dprecision - D）：

- recall：+0.111 [-0.222, 0.444]，区间跨 0；
- precision：+0.196 [0.049, 0.365]；
- FP rate：-0.326 [-0.525, -0.147]；
- 负例静默：+0.375 [0.125, 0.750]；
- line accuracy：+0.051 [0.000, 0.154]；
- token/case：+18,216 [6,154,31,854]；
- completion：-0.056 [-0.167, 0.000]。

配对差值（Dprecision - baseline）：

- recall：+0.222 [0.000, 0.556]；
- precision：-0.046 [-0.241, 0.139]；
- FP rate：+0.127 [-0.162, 0.397]；
- 负例静默：0.000 [-0.500, 0.500]；
- line accuracy：-0.167 [-0.389, 0.000]；
- token/case：+119,673。

和 D 相比，precision、FP 和负例静默的改善区间都不跨 0，说明去掉 style 与增加测试角色
确实改变了输出选择；但和 baseline 相比，precision / FP / 负例静默的区间都跨 0，不能再说
Dprecision 显著更差，也不能说它已经更好。

## 3. 逐 case 变化

正例命中：

- baseline 5/10：`pr-1469`、`pr-3045`、`pr-3697`、`pr-3769`、`pr-3882`；
- D 6/10：`pr-153`、`pr-1469`、`pr-2423`、`pr-3045`、`pr-3769`、`pr-3882`；
- Dprecision 7/9 个已完成的 case：`pr-153`、`pr-1349-ipv6`、`pr-1469`、`pr-3045`、
  `pr-3697`、`pr-3769`、`pr-3882`；
- 相对 D 新增 `pr-1349-ipv6`、`pr-3697`，丢失 `pr-2423`；
- `pr-1349-http` 仍然漏检；`pr-2535` 因预算失败，没有可用召回；
- `pr-1469`、`pr-3045`、`pr-3769` 的 precision 达到 1.0，报告里不再混入同 case 的其他 finding。

`pr-1349-ipv6` 是 test_auditor 直接找到的：finding 位于 `tests/models/test_url.py:299-307`，
类别 `bug`，指出参数化组合重复、原 URL 的 host 形态没有参与断言。这条命中说明误差分析里的
“测试文件盲区”判断是对的。test_auditor 共输出 7 条 finding，其中 1 条命中标签、6 条未命中，
另外还有 2 条落在零标签负例上；它补上了盲区，同时也带来了新的噪音。

负例：

- baseline 4/8 静默，D 只有 1/8，Dprecision 恢复到 4/8；
- Dprecision 的 7 条负例 finding 全是 bug / security，没有 style；
- 这说明负例噪音不只是 style 问题，测试审查与多角色的高召回倾向仍会在零标签 PR 上输出。

## 4. 误差分解

Dprecision 最终 31 条 finding：正例 24 条、负例 7 条。

| 分类 | 数量 | 说明 |
|---|---:|---|
| 命中标签 | 8 | 7 个正例 case，其中 `pr-3045` 有 2 条有效 finding |
| 负例 finding | 7 | 4 个负例 case 产生输出 |
| 其他文件 | 7 | 审查了与标签无关的文件 |
| 同文件但无行重叠 | 7 | 同一文件的其他区域 |
| 行重叠但类别不同 | 2 | 都是 security/nit 落在 bug 标签行上 |

31 条中 8 条命中、23 条非命中。其中 1 条非命中来自未完成的 `pr-2535`；其余 22 条来自
已完成 case：负例 7、其他文件 7、同文件无重叠 6、类别不同 2。

与 D 的 51 条误报相比，style 从 30 条降到 0 条，类别错从 9 条降到 2 条。剩下的主要问题
是“其他文件”和“同文件但没打到标签行”，不是格式噪音。部分 finding 仍可能是真实但未标注的
问题，例如 `pr-153` 的 window update 无超时、`pr-2423` 的 `splitlines()` 语义变化；精度数字
仍然应理解为“与当前标签集的重合度”，不是“所有非标签输出都是幻觉”。

## 5. 预算失败与成本

`pr-2535-netrc-empty-password` 在 314,007 token 时以 `budget_exceeded` 终止；同 case 的 D
运行在 230,819 token 完成。trace 按角色拆分的 token 为：

| role | tokens |
|---|---:|
| orchestrator | 10,399 |
| bug_hunter | 73,432 |
| security_auditor | 87,089 |
| style_perf_auditor | 78,857 |
| test_auditor | 64,230 |

test_auditor 本身消耗 64,230 token；把这一角色从该 case 中去掉，剩余约 249,777 token，
低于 300k 上限。这不能证明所有预算失败都由它造成，但至少说明第 4 个角色让原本接近上限的
case 越过了预算。该 case 的 diff 确实包含测试改动，因此“只有 diff 含测试文件才启用
test_auditor”这一条件过滤救不了它；更合适的修复是给 test_auditor 单独的角色 token 预算，
或降低其步数上限，而不是简单抬高全局预算。

后续修复（2026-12-19）：给 test_auditor 设 40k token 软上限后，单 case 重跑
`pr-2535` 以 243,976 token、27 步 `completed`，不再预算失败；test_auditor 实际在
44,228 token 时触发软上限（允许当前步骤完成后再停）。它仍只输出 1 条
security/minor finding（标签是 bug/minor），召回和精度仍是 0；修复解决的是完成率，
不是类别判断。完整 18 case 尚未重跑。

成本汇总：

- Dprecision 总 token 2,393,188，D 为 2,065,301，增加 15.9%；
- Dprecision 是 baseline 239,074 token 的 10.0 倍；
- 单步 p95 47.0s，低于 D 的 59.1s，但 p95 只描述单步，不是 case 端到端时间；
- `cost_usd` 仍为空，`pricing.yaml` 没有该模型单价。

## 6. 结论

这轮消融支持三个判断：

1. **style 分流有效**：D 的报告里有 30 条 style；Dprecision 原始 `emit_finding` 仍有 29 条
   style，但运行时过滤把它们全部挡在报告外，最终 0 条。precision / FP / 负例静默相对 D
   都有显著改善，且没有通过改标签或删除主指标实现；
2. **测试文件角色补上了真实盲区**：`pr-1349-ipv6` 从漏检变成命中，但该角色也输出了 6 条
   非命中 finding，不能只报命中不报噪音；
3. **仍不能宣称 Dprecision 整体更好**：recall 相对 D 和 baseline 的区间都跨 0 或触及 0，
   precision 只是“与 baseline 的差距不再显著”，line accuracy 仍明显低于 baseline，
   并且多花 15.9% token、少完成 1 个 case。

因此当前项目的诚实结论是：多角色的精度问题可以被运行时过滤和角色分工明显缓解，但在这组
18 case、单次、单模型的样本上，还没有证据支持“多角色整体优于 one-shot baseline”。

## 7. 下一步

优先级从高到低：

1. 在同一 `PROMPT_VERSION` 下重跑 baseline + D，消除版本差异，再判断 Dprecision 的真实
   配对增益；这需要额外约 230 万 token；
2. 已给 test_auditor 增加 40k 角色级软上限，并完成 `pr-2535` 单 case 验证；还需重跑
   完整 Dprecision 确认其他 case 的召回不降；
3. 在修复后跑 Dprecision 重复实验（至少 3 次），报告完成率、均值与区间，而不是继续扩大
   case 数掩盖单次波动；
4. 如果 precision 和负例静默稳定接近 baseline，且 recall 不降，再做 Dprime 与 A/B/C 的
   同批对比。

## 8. 这个案例不能证明什么

- 单次重复，n=18，bootstrap 区间不是显著性检验；
- baseline / D 与 Dprecision 的 prompt 版本不同，严格消融仍需同版本重跑；
- 只有一种模型、一个 seed；没有 Dprime / A/B/C 同批数据；
- 验证集只有 18 case，正例标签稀疏，部分非命中 finding 可能是真实但未标注的问题；
- 不能把“style 已归零”当成整体精度问题解决；其他文件、同文件错位和类别错仍存在；
- 不能因为 test_auditor 找到 1 条标签，就忽略它带来的 6 条非命中和额外 token 成本。

原始结果：`reports/eval-formal-v2-dprecision/`（本地，未入库）。
可提交索引：`docs/eval-artifacts/formal-v2-dprecision/manifest.json`。