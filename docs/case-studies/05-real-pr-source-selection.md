# 真实 PR 数据源选择：encode/httpx

日期：2026-12-18

## 结论

把 `encode/httpx` 作为真实 PR 正例线索的主候选源；现有的 8 条 Flask PR 继续作为负例 pilot。

这不是“已经拿到 8 条正例”。这一步拿到的是**候选 PR 和人工 review thread**。线程全部标记为
resolved，说明评论大多在合并前已经被作者处理；它们不能直接变成最终 diff 的标签。

候选索引：[httpx-review-commits manifest](../eval-artifacts/httpx-review-commits/manifest.json)

## 为什么需要新的数据源

- Flask 的 8 条真实 PR 已人工确认为负例，只能回答“干净 PR 上会不会误报”，不能回答召回率；
- 正例需要“最终 diff 中仍然存在的真实问题”，而不是“历史上有人提过意见”；
- 公开 PR 的 review comment 可以作为定位线索，但必须回到最终 diff 人工确认，不能自动生成标签。

## 筛选条件

- 公开仓库、许可证允许用于评测；
- 有持续维护和人工 review 文化，不是只有机器人评论；
- 已合并、带 `bug` 标签、存在人工评论；
- diff 控制在 3–150 行，避免超出当前上下文预算；
- 有测试目录，评论里能对应到具体代码和测试；
- 抓取和标注过程可溯源：PR URL、diff sha256、merge commit、线程 URL。

## 为什么选 encode/httpx

- 许可证为 BSD-3-Clause；
- 仓库自身的 PR 列表查询 `is:pr is:merged label:bug comments:>0` 返回 31 条候选；
- 抽样验证 8 条，确认存在真实行内 review thread：
  - 共 17 个线程、30 条 review 评论；
  - diff 规模 20–133 行，总计 413 行新增、100 行删除；
  - 评论包含默认端口、HTTP/2 flow control、URL 解析、测试命名、代码简化等真实讨论；
- 与 Flask 负例分开，能减少同一仓库风格和作者习惯带来的偏差。

## 已验证的候选

| PR | 主题 | diff | 行内线程 / 评论 |
|---|---|---:|---:|
| [#153](https://github.com/encode/httpx/pull/153) | HTTP/2 最大帧大小计算 | 118+/15- | 5 / 10 |
| [#780](https://github.com/encode/httpx/pull/780) | 代理 URL 凭据与 Proxy-Authorization | 42+/4- | 1 / 2 |
| [#995](https://github.com/encode/httpx/pull/995) | POST/PUT/PATCH 自动补 Content-Length: 0 | 21+/0- | 1 / 1 |
| [#1130](https://github.com/encode/httpx/pull/1130) | Base URL 行为改进 | 71+/13- | 1 / 2 |
| [#1170](https://github.com/encode/httpx/pull/1170) | content-length 存在时忽略 transfer-encoding | 20+/0- | 1 / 1 |
| [#1349](https://github.com/encode/httpx/pull/1349) | URL 中的 IPv6 地址处理 | 54+/1- | 2 / 2 |
| [#1469](https://github.com/encode/httpx/pull/1469) | WSGITransport 默认端口 | 30+/0- | 1 / 1 |
| [#2423](https://github.com/encode/httpx/pull/2423) | LineDecoder 对齐 stdlib splitlines | 57+/67- | 5 / 11 |

## 关键限制

这 8 条 PR 的 17 个 review thread **全部是 resolved**。这通常意味着：

1. 评论指出的问题已经在合并前修掉，最终 diff 里不再存在；
2. 如果直接把这些评论当标签，标签会指向已经消失的代码，评测会失真；
3. 因而不能把本文件当成“8 条正例已完成”。

另外，`comments:>0` 包含 issue 评论，不等于行内 review；本文件只统计了网页中能拿到的
review thread，没有把 issue 评论冒充标签。

## 下一步的两条可行路线

### 路线 A：按评论时的 commit 重建 diff（推荐）

GitHub review comment 带有 `commit_id`。用 API 拉取该 commit 与 base 的 diff，评论的
path/line 就能和当时代码对齐。这样得到的是“reviewer 当时看到的 diff + 真实评论”，
适合做正例；但仍要人工确认评论是否真的构成 bug，以及问题是否在后续 commit 被修复。

需要补的能力：

- 抓取 review comment 时保留 `commit_id`、`path`、`line`、`original_line`；
- 用 `GET /repos/{owner}/{repo}/compare/{base}...{commit}` 或 git 生成 review-time diff；
- 在 label 中记录 `review_commit`，避免把后续修复后的代码误当输入。

当前 `scripts/fetch_prs.py --reviewed` 已经保留 path/line/diff_hunk，但没有保留 `commit_id`；
这是下一步最小的代码改动。

### 已执行的第一版（2026-12-18）

GitHub API 匿名限额被共享 IP 耗尽后，改用网页完成第一版：

- `pull/{n}/files` 取 base/head SHA；
- `pull/{n}/commits` 取 commit 列表与日期；
- `compare/{base}...{commit}.diff` 取评论时 diff；
- thread 页面取目标行、上下文和评论正文。

17 个 thread 中，12 个能精确满足“目标行文本出现在该 commit 的新增行”；语义复核后确认 11 条、剔除 1 条：

- 核心 5 个 case / 5 条标签（bug/performance）：
  `pr-153` 冗余写、`pr-1349` 两个测试参数、`pr-1469` 默认端口、
  `pr-2423` LineDecoder 性能；
- 风格 6 个 case / 6 条标签（style，单独统计）：
  `pr-153` 测试命名、`pr-153` 注释、`pr-780` 代码简化、`pr-995` typo、
  `pr-1130` 私有属性命名、`pr-1170` 测试命名。

排除 6 个 thread：

- 1 个目标行是 context，不是新增行；
- 2 个目标行只存在于旧 thread diff，评论时 commit 已被 rebase 掉；
- 1 个评论时 commit 无法重建；
- 1 个只有 `Suggested change`，没有正文，无法可靠归类；
- 1 个 `pr-153` 帧大小评论只是询问 `-1`，不能证明缺陷，语义复核时剔除。

两份 dataset 均通过 `label_audit --strict`，并由项目作者逐条人工确认
（`confirmed_by_human`，2026-12-18）；冻结后的 sha256 分别是
`04972859...`（core）和 `58bf3d9b...`（style）。审计证明行号落在新增行，
人工确认覆盖评论有效性、`category` 与 `severity`。

### 正例扩展 v2（2026-12-18）

在原有 5 条核心标签上新增 5 条 bug 标签：`pr-2535` netrc 空密码、`pr-3045`
RFC 2069 摘要、`pr-3882` WSGI 崩溃后保留 200、`pr-3769` mount 清理中断、
`pr-3697` zstd 截断第二帧。新增标签按 `original_commit_id` 重建评论时 diff，均通过
`label_audit --strict`，并由项目作者逐条确认。

其中 `pr-2535`、`pr-3045` 来自已合并 PR；另外 3 条来自选择时仍开放的 PR，评论有具体复现，
但上游修复尚未合并，正式报告中必须保留这个限制。core v2 为 10 条正例（sha256
`b454273c...`），再与 8 条 Flask 负例合并为 18 case 的 formal-v2 冻结集（sha256
`2035c118...`，见 `docs/eval-artifacts/formal-v2/manifest.json`）。

### 路线 B：open PR + changes requested

筛选 `is:pr is:open review:changes_requested`，评论通常仍对应当前 head。优点是标签和最终
diff 更容易对齐；缺点是被放弃的 PR 可能长期不更新、代码质量参差，而且需要确认评论是否
仍然成立。可作为补充，不应单独作为主数据集。

### Core smoke（2026-12-18）

第一轮用 160k 预算跑 `pr-153-redundant-write`，在 24 步、184,763 token 时
`budget_exceeded`，完成率 0/1。把 D/Dprime 提高到 300k / 48 步，并修复
`DiskCachingClient` 的 `model` 透传后重跑：

- 第一条完成：1/1，245,683 token，单步 p95 约 68s；
- 5 条首轮 3/5 完成，另 2 条是外部 LLM `ConnectError`（一条 `needs_human`、一条
  `blocked`），不是预算问题；
- 把两条失败 trace 移出活动目录后重试，最终 **5/5 completed**；
- 最终指标（新三层口径）：recall **0.4** [0.0, 0.8]，precision **0.107** [0.0, 0.24]，
  false positive rate **0.893**，line_accuracy **0.067**，平均累计 token
  **138,073**/case，p95 **104,260 ms**；
- 报告 `metadata.model` 已恢复为 `deepseek-v4.1-flash`。

但召回/精确率不能直接当模型质量结论：

- 24 条 finding 中，2 个 case 的标签被覆盖命中；
- `pr-1469` 的 `wsgi.py:90` bug/major 精确命中；
- `pr-1349` 的模型 finding 覆盖 `test_url.py:296-322` bug/major，覆盖了标签 `:302`
  bug/minor，因此 recall 命中，但 line_accuracy 为 0；
- `pr-153` 的模型 finding 覆盖 `http2.py:159-165` bug/major，标签是 `:165`
  performance/minor；类别和行范围都不一致，不命中；
- `pr-2423` 的模型 finding 在 `_decoders.py:271` / `270-292`，没有覆盖标签 `:276`
  performance/minor；
- 这些 finding 中有些看起来是未标注的真实问题，不能一律叫误报；反过来也不能拿模型
  输出补标签，否则就是标注泄漏。

所以这轮只证明：300k 预算下 D 组能完成真实 PR，模型能找到部分真实问题。新口径把
“报得宽但覆盖标签”的 finding 计入 recall，避免旧 IoU 规则直接判漏检；但
line_accuracy 仍只有 0.067，说明定位精度确实不够，标签集也可能不完整。这不是 baseline、
重复 3 次或统计结论；样本只有 5 条。

## 本地工作产物

- `reports/datasets/httpx-review-commits/`：
  - `dataset.core.yaml`：5 个 case / 5 条 bug+performance 标签；
  - `dataset.style.yaml`：6 个 case / 6 条 style 标签，单独统计；
  - `confirmed-labels.md`：逐条评论、review commit、路径行号、确认理由与剔除项；
  - `review-*.diff`：评论时 commit 相对 base 的 compare diff；
- `docs/eval-artifacts/httpx-review-commits/manifest.json`：可提交的索引，记录 PR/thread URL、
  review commit、diff sha256、标签与排除原因；
- `reports/` 被 gitignore，所以工作文件不提交；
- core smoke 结果在 `reports/eval-httpx-core-smoke-300k/`；这是 5 条单次 smoke，
  不是 baseline/重复实验。

## 当前建议

先补足正例样本，再在同一份冻结数据集上跑 baseline 与重复实验。