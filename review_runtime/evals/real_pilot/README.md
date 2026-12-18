# 真实模型 pilot（n=1，含一次失败尝试）

这不是统计评测结果，而是一次真实模型运行的可复现快照，用来证明：

1. 报告不是手写的：`report-b.json` 是真实模型在 playground diff 上的落盘产物。
2. 标签可以先人工补，再对报告逐条评分：`scripts/score_report.py` 直接读取报告与标签。
3. 失败和局限可以被公开记录，而不是只展示成功案例。

## 来源

- 仓库：`lumikk3/review-runtime-playground`
- 输入：`pr.diff`（`app/cart.py`、`app/coupon.py`、`tests/test_cart.py`）
- 实验组：`B`（预算组，单角色）
- 模型：`deepseek-v4.1-flash`
- prompt：`2026-12-17-r1`
- 代码版本：`2966805aebca`
- 运行时间：2026-12-17T14:02:39Z

文件：

- `pr.diff`：评审输入
- `report-b.json`：当前 live 报告
- `report-b.md`：同一报告的可读版本
- `dataset.yaml`：人工标签
- `provenance.json`：报告与两次尝试的溯源记录
- `failed-runs/2026-12-17-blocked/`：第一次失败尝试

## 两次尝试

| attempt | stop_reason | findings | 处理 |
|---:|---|---:|---|
| 1 | `blocked` | 0 | 保留为失败样本；当时未保留 trace，无法归因到具体 error code |
| 2 | `completed` | 9 | 作为当前 pilot |

第一次运行在 2 步、3,354 token 后 `blocked`，没有产出 finding。第二次同 diff / 同模型 / 同组运行成功。这说明单次真实运行并不稳定，不能只拿“成功那一次”当总体效果；重生成脚本已改为失败时保留 trace。

## 评分

`score_report.py` 按文件 + 类别匹配：recall 要求 finding 覆盖至少一半 label 行，
precision 要求至少一行重叠，line accuracy 要求 finding 完整落入 label。

| findings | labels | matched | precision | recall | line accuracy | FP |
|---:|---:|---:|---:|---:|---:|---:|
| 9 | 7 | 5 | 66.7% | 71.4% | 55.6% | 3 |

命中的 5 个标签：

1. `average([])` 除零；
2. `first_item` 空列表守卫被删除；
3. `apply_coupon` 返回值语义变化；
4. 多个优惠码叠加超过原价；
5. `parse_coupon` 缺少输入校验。

未命中的 2 个标签：

- 测试回归标签是 `tests/test_cart.py:13-18`，报告只报了 `17-18`，只覆盖标签 2/6 行，
  低于 recall 要求的 50%；报告实际上抓到了断言被改写，是标签区间过宽。
- `app/coupon.py:14` 缺少末尾换行没有报出；报告报的是第 5 行 docstring 引号风格。

不在命中标签范围内的 4 条 finding：

- `app/cart.py:19-20` 安全类“缺少输入校验”，与同区域的 bug 标签类别不同；
- `app/coupon.py:5` docstring 引号风格；
- `tests/test_cart.py:17-18` 断言回归，与标签有行重叠，算 precision 有效，但没有覆盖一半
  label 行，因此不算 recall 命中；
- `tests/test_cart.py:13-14` 缺少空输入测试，类别是 style，与 bug 标签不匹配。

这 4 条里只有 3 条进入 FP。这些 finding 并非都“错”：有的是类别/行号粒度不一致，有的是
真实但不在标签内。旧单一 IoU 口径会把这些重叠 finding 一并判成 FP，三层口径把“报到了
同一区域”和“精确定位到标签”分开，后者由 line accuracy 单独惩罚。

## 标签怎么来的

项目作者对照 diff 和报告整理标签，因此这是一次“报告与标签是否自洽”的检查，不是盲标后的独立 recall 测量。标签覆盖：

- 空列表求平均导致除零
- 删除 `first_item` 的空列表守卫
- `apply_coupon` 返回值语义从折后价变成优惠额
- `parse_coupon` 对非法优惠码无校验
- 多个优惠码叠加后金额可超过原价
- 测试断言随实现同步修改，覆盖被删除
- 文件末尾缺少换行

这些标签没有经过第二人独立复核，存在作者偏见；分数只能说明报告与这组标签的吻合程度，不能说明模型在真实 PR 上的普遍水平。

`label_audit.py` 对这组标签给出 1 条 warning：`tests/test_cart.py:13-18` 跨 6 行、只有 3 行新增，建议拆细。这里保留 v1 标签并在报告中公开 warning，而不是看到模型结果后回头改标签；v2 应该在使用新数据时按标注协议重新冻结。

## 复现评分

```powershell
python scripts/score_report.py --report review_runtime/evals/real_pilot/report-b.json --dataset review_runtime/evals/real_pilot/dataset.yaml --markdown
```

`report-b.json` 的 `run_id` 必须与 `pr.diff` + 组 `B` 计算出的 `run_id` 一致，脚本会校验；不一致说明报告和 diff 配错了。

## 重新生成

需要真实模型 key（`LLM_API_KEY` 或 `review_runtime.local.env`）：

```powershell
python scripts/regenerate_pilot.py --force
```

脚本只接受 `evaluation_mode=live` 且 `stop_reason=completed` 的报告；失败运行会保留到 `failed-runs/`，不会覆盖当前 pilot。

## 怎么在面试里讲

- 先说结论：这是 n=1 的真实运行，而且第一次失败了；不是 benchmark。
- 再说它证明了什么：真实模型输出可以落盘、可以按统一指标评分、能暴露标签粒度问题，且报告带 model / prompt / git sha / diff sha。
- 最后说它没证明什么：样本量为 1、标签非独立、没有重复运行和置信区间；要得到效果结论，必须跑 `docs/eval.md` 里的真实标注集协议。