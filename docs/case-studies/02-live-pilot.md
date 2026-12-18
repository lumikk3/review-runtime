# 案例 02：真实 pilot 的 9 条 finding，以及第一次失败

## 1. 输入与标注

- 输入：`review_runtime/evals/real_pilot/pr.diff`（playground 的购物车/优惠券改动）
- 标注：`dataset.yaml` 中 7 条（6 条 bug + 1 条 style）
- 模型：`deepseek-v4.1-flash`
- 组：B（单角色、预算组）
- prompt：`2026-12-17-r1`
- 代码版本：`2966805aebca`

## 2. 两次运行

| attempt | stop | steps | tokens | findings | 处理 |
|---:|---|---:|---:|---:|---|
| 1 | `blocked` | 2 | 3,354 | 0 | 保留在 `failed-runs/2026-12-17-blocked/` |
| 2 | `completed` | 3 | 16,700 | 9 | 当前 pilot |

第一次在 2 步后 `blocked`，没有 finding。当时脚本删除了临时 data 目录，没有留下 trace，因此无法归因到具体 error code；重生成脚本已改为失败时保留 trace。第二次同输入成功，说明单次运行不稳定，不能把成功那次当总体效果。

## 3. 结果

| findings | labels | matched | precision | recall | line accuracy | FP |
|---:|---:|---:|---:|---:|---:|---:|
| 9 | 7 | 5 | 66.7% | 71.4% | 55.6% | 3 |

命中的 5 条：`average([])` 除零、`first_item` 空列表守卫、`apply_coupon` 语义变化、优惠码叠加超原价、`parse_coupon` 缺少校验。

未命中的 2 条标签：

- 测试回归标签 `tests/test_cart.py:13-18`，报告报 `17-18`，只覆盖 2/6 行。报告确实抓到了断言改写，是标签区间过宽。
- `app/coupon.py:14` 缺少末尾换行没有报出；报告报的是第 5 行 docstring 引号风格。

不在命中标签范围内的 4 条 finding，其中 3 条进入 FP：

- `app/cart.py:19-20` 安全类“缺少输入校验”，与同区域 bug 标签类别不同；
- `app/coupon.py:5` docstring 引号风格；
- `tests/test_cart.py:17-18` 断言回归，与标签有重叠，算 precision 有效，但没有覆盖一半 label 行；
- `tests/test_cart.py:13-14` 缺少空输入测试，类别为 style，与 bug 标签不匹配。

其中至少两条是“真实但不在标签里”的 finding。旧单一 IoU 标签会惩罚合理的多角度报告；当前三层口径把重叠计入 precision，但仍用 line accuracy 惩罚不精确的行号。

## 4. 归因

- 第一次 blocked 的具体 error code 未保留，不能猜；这是可观测性缺口，已通过失败时保留 trace 修补。
- 测试回归漏检的主因是行号粒度：模型聚焦在断言行，标签覆盖整段测试变更。
- 安全类 finding 与 bug 标签同区域但类别不同，按当前指标只能算 FP；说明“类别”是硬匹配，存在合理争议。
- style 标签只标了末尾换行，模型报了另一个 style 问题；标签覆盖不足。

## 5. 改进

1. 失败运行保留 trace 和 error code（已实现）。
2. 标注规则拆细：一个测试文件里的“删除测试”和“改断言”分别标；style 允许多个问题分别标。
3. 报告里保留 finding 的 `rule_id`，方便人工判断“同类不同角度”是否应合并。
4. 真实评测需要至少 3 次重复，不能只报成功那一次。

## 6. 不能证明什么

- 不能证明模型在真实 PR 上普遍 71% recall；
- 不能证明 B 组优于其他组；
- 不能证明标签没有作者偏见。

它的价值是：**真实运行会失败、会漏检、会被标签粒度影响，而仓库把这三件事都保留下来了。**