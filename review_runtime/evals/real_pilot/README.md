# 真实模型 pilot（n=1）

这不是统计评测结果，只是一次真实模型运行的可复现快照，用来证明：

1. 报告不是手写的：`report-b.json` 是 playground 一次真实评审的落盘产物。
2. 标签可以先人工补，再对报告逐条评分：`scripts/score_report.py` 直接读取报告与标签。
3. 失败和局限可以被公开记录，而不是只展示成功案例。

## 来源

- 仓库：`lumikk3/review-runtime-playground`
- 分支：`main` 上的演示改动（`app/cart.py`、`app/coupon.py`、`tests/test_cart.py`）
- 实验组：`B`（预算组，单角色；组定义见 `review_runtime/config.py`）
- 文件：
  - `pr.diff`：评审输入
  - `report-b.json`：真实运行落盘报告
  - `report-b.md`：同一报告的可读版本
  - `dataset.yaml`：人工标签
  - `provenance.json`：当前报告的可追溯状态

## 溯源状态（重要）

当前 `report-b.json` 是 **legacy_unverified**：

- 原报告没有记录 `model`、`prompt_version`、`git_sha`、`generated_at`；
- 报告里的 finding id 为 `h00/h01/h02`，这是组 B（单角色）按 hunk_id 输出，不是旧代码证据；
- 本机没有 `LLM_API_KEY`，本轮没有用当前代码重新跑真实模型，因此不伪造新报告。

`provenance.json` 记录了报告和 diff 的 sha256，并明确标记这一状态。当前代码已支持在报告中写入：

```json
"metadata": {
  "model": "...",
  "prompt_version": "...",
  "git_sha": "...",
  "diff_sha256": "...",
  "evaluation_mode": "live",
  "generated_at": "..."
}
```

重新生成需要本机有真实模型 key（`LLM_API_KEY` 或 `review_runtime.local.env`）：

```powershell
python scripts/regenerate_pilot.py --force
```

脚本只接受 `evaluation_mode=live` 的报告；如果运行被回放客户端接管，会拒绝覆盖 pilot。

## 标签怎么来的

项目作者对照 diff 和这份报告整理标签，因此这是一次“报告与标签是否自洽”的检查，不是盲标后的独立 recall 测量。

- 空列表求平均导致除零
- 删除 `first_item` 的空列表守卫
- `apply_coupon` 返回值语义从折后价变成优惠额
- `parse_coupon` 对非法优惠码无校验
- 多个优惠码叠加后金额可超过原价
- 测试断言随实现同步修改，覆盖被删除
- 文件末尾缺少换行

这些标签没有经过第二人独立复核，存在作者偏见；因此下面的分数只能说明“这条报告和这组标签一致”，不能说明模型在真实 PR 上的普遍水平。

## 复现评分

```powershell
python scripts/score_report.py --report review_runtime/evals/real_pilot/report-b.json --dataset review_runtime/evals/real_pilot/dataset.yaml
```

需要注意：`report-b.json` 的 `run_id` 必须与 `pr.diff` + 组 `B` 计算出的 `run_id` 一致，脚本会校验；不一致说明报告和 diff 配错了。

## 怎么在面试里讲

- 先说结论：这是一次 n=1 的真实运行，不是 benchmark。
- 再说它证明了什么：真实模型输出可以落盘、可以按统一指标评分、可以暴露“报告里的 hunk 编号冲突”这类真实问题；新报告还会带模型、prompt、git sha 和 diff sha，能回答“哪版代码、哪个模型跑的”。
- 最后说它没证明什么：样本量为 1、标签非独立、没有重复运行和置信区间；要得到效果结论，必须跑 `docs/eval.md` 里的真实标注集协议。