# 真实 PR 标注保姆级教程

这份教程假设你只负责“人判断”的部分；抓取候选、校验格式、跑评测都由脚本完成。

## 0. 先记住三条底线

1. **只对照 diff 标注，不要先看模型报告。** 看了报告再标，分数就没有意义。
2. **一条 label 只描述一个可复现的问题**，行号尽量缩到最小。
3. **标完先冻结 dataset sha256，再跑模型。** 跑完再改标签必须升版本并重跑，不能静默改。

## 1. 抓候选 PR（我来做或你做都行）

需要 GitHub token 更稳（没有 token 每小时只有 60 次 API 配额）：

```powershell
$env:GITHUB_TOKEN = "你的token"
python scripts/fetch_prs.py --repo pallets/flask --limit 20 --scan 40 --max-lines 120 --out reports/datasets/flask-20
```

如果仓库里大量 PR 是无人评论的干净合并，直接随手标只能得到负例。可以只抓有人工行内
review 评论的 PR；它一次读取仓库最近 100 条评论（`--review-pages` 可加到 200 条），
比逐个 PR 查详情省配额，但仍然建议设置 token：

```powershell
python scripts/fetch_prs.py --repo pytest-dev/pytest --limit 10 --reviewed --review-pages 2 --out reports/datasets/pytest-reviewed
```

它会额外输出 `reviews.json`（结构化评论）和 `review-threads.md`（每条评论的路径、行号、
diff hunk 与正文）。**评论只是定位线索，不是自动标签**：评论可能只是文档建议、风格意见，
也可能已经被作者解释或驳回；你仍要对照 diff 判断，再自己填 `labels`。

没有 token、API 被限流时，加 `--source html` 走 GitHub 页面回退；它不消耗 API 配额，但网络不稳定时会跳过个别 PR，属正常现象。

输出：

```text
reports/datasets/flask-20/
├── dataset.yaml     # 待标注骨架，labels 全是空数组
├── prs.json         # PR URL / base sha / head sha / license / 改动行数
├── labeling.csv     # 进度表
├── README.md
├── reviews.json     # --reviewed 模式：人工行内评论原始数据
├── review-threads.md# --reviewed 模式：可直接阅读的评论线索
└── pr-*.diff        # 每个 PR 的 diff
```

如果脚本一直跳过 PR，说明过滤条件太严；把 `--max-lines` 调到 200，或换一个仓库。不要为了凑数把大 PR 硬塞进来。

## 2. 逐个 PR 标注

打开 `dataset.yaml`，每个 case 长这样：

```yaml
  # https://github.com/pallets/flask/pull/1234 @ 2026-01-01T...
  - case_id: pr-1234
    diff_path: pr-1234.diff
    labels: []  # TODO: 人工标注 file/line_start/line_end/category/severity
    is_negative: false
```

再打开对应的 `pr-1234.diff`，按下面的规则填：

```yaml
    labels:
      - file: src/flask/app.py
        line_start: 42
        line_end: 42
        category: bug
        severity: major
```

### 行号怎么取

- 用 **diff 新文件的行号**，不是旧文件行号；
- 只包含真正有问题的代码行，能一行就一行；
- 不要把整个函数、整个测试块都框进去；
- 如果问题跨多行，`line_start` 到 `line_end` 连续覆盖即可。

### 类别怎么选

| category | 用在什么情况 |
|---|---|
| `bug` | 错误行为、边界条件、回归、测试把错误行为固化 |
| `security` | 注入、越权、密钥、TLS、输入校验导致的安全边界 |
| `performance` | N+1、重复计算、无界增长、阻塞 I/O |
| `style` | 命名、格式、docstring、可读性；不影响行为 |

### 严重度怎么选

| severity | 含义 |
|---|---|
| `blocker` | 必然崩溃、数据损坏、安全边界被绕过 |
| `major` | 常见输入下可触发的错误行为 |
| `minor` | 边界条件/错误处理缺失，影响有限 |
| `nit` | 格式/命名建议，不影响行为 |

### 同一区域有多个问题怎么办

写多条 label。例如“删除空列表测试”和“把断言从 90 改成 10”是两个问题：

```yaml
    labels:
      - file: tests/test_cart.py
        line_start: 13
        line_end: 14
        category: bug
        severity: minor
      - file: tests/test_cart.py
        line_start: 18
        line_end: 18
        category: bug
        severity: major
```

不要用一条 `13-18` 把两个问题包住；pilot 已经证明这会让模型明明报对了却因 IoU 只有 0.33 判为漏检。

### 负例

没有问题就写：

```yaml
    labels: []
    is_negative: true
```

负例不是“没看懂”，而是你确认这个 PR 没有值得报告的缺陷。建议 30 条里至少有 5 条负例，用来看误报。

### 找不到真实正例时怎么办

公开仓库里大部分已合并 PR 是干净的；没有人工 review 评论的 PR 往往只能当负例。
这时不要为了凑正例把“代码看起来不顺眼”硬标成 bug，也不要把 review 评论直接当标签。
可以拆成两部分诚实报告：

- **真实负例集**：人工确认过的干净 PR，只用于统计误报率；
- **受控注入集**：`review_runtime/evals/datasets/injected/`，只用于统计召回率。

两部分要分开写结论，不能把“干净 PR 上没报问题”说成“真实 PR 召回率高”。

## 3. 标注进度建议

- 每条 PR 先花 3 分钟读 diff，确认有没有问题；
- 再花 2 分钟写 label 和理由；
- 30 条大约 2.5–3 小时，不要一次标完，分 3 批；
- 标完一批就运行审计，不要攒到最后。

## 4. 自动审计（我来做，你只需看结果）

```powershell
python scripts/label_audit.py --dataset reports/datasets/flask-20/dataset.yaml --strict
```

它会检查：

- 标签行号是否落在 diff 新增行；
- 是否有重复 label；
- 负例是否误带 label；
- 长跨度标签是否应该拆细；
- 输出 dataset sha256，作为冻结版本。

`--strict` 会把 warning 也当失败。pilot 的 `tests/test_cart.py:13-18` 就是因为跨 6 行、只有 3 行新增，被审计直接点名。

## 5. 两人复核（有第二人时）

1. 两人各自独立标，不交流；
2. 对比 `dataset.yaml`，只讨论不一致的 case；
3. 第三人裁决，或记录“保留两人标签，不强行统一”；
4. 最终 dataset 记录 `annotator_count` 与裁决规则。

没有第二人时，不要写“独立双标”。写“单人两轮，间隔 24 小时”，这是诚实的。

## 6. 冻结数据再跑模型

```powershell
python scripts/label_audit.py --dataset reports/datasets/flask-20/dataset.yaml --strict
```

审计通过后，记下 `dataset_sha256`，然后跑第一阶段：

```powershell
python scripts/evaluate.py `
  --dataset reports/datasets/flask-20/dataset.yaml `
  --groups D --baseline --repeats 3 `
  --pricing review_runtime/evals/pricing.yaml `
  --out reports/eval-real-20 --trace-dir traces/eval-real-20
```

先看：

- blocked / parse_error 比例是否高；
- D 相对 baseline 的配对差值区间是否跨 0；
- 成本与耗时能否接受。

稳定后再加 A/B/C/Dprime，不要一开始跑 540 次。

## 7. 常见错误

| 错误 | 后果 | 正确做法 |
|---|---|---|
| 先看报告再标 | 分数虚高 | 只打开 diff |
| 标签框整个函数 | IoU 低、误判漏检 | 缩到问题行 |
| 测试改动只写一条 | 删除测试和改断言混在一起 | 拆成两条 |
| 同一区域只标一个类别 | 安全 finding 被算误报 | 多类别分别标 |
| 标完再改标签 | 结果不可复现 | 升 dataset 版本并重跑 |
| 没有负例 | 只有 recall，没有误报 | 至少 5 条负例 |

## 8. 最小交付

如果时间紧，先交：

- 10 条真实 PR（8 正例 + 2 负例）；
- 每条都有最小行号标签；
- `label_audit --strict` 通过；
- baseline + D 各 3 次；
- 一份包含失败案例的短报告。

这比 30 条随手标注更能支撑面试。30 条是目标，不是最低门槛。