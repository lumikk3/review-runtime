# 真实标注数据集获取方案

目标：按规划书 9.1 与附录 C，为 `review-runtime` 准备 **50 个真实 PR + 30 个注入缺陷** 的标注数据集，使五组实验能产出可比较的真实指标。

约束边界（规划书硬性要求）：

- 标注必须由使用者完成或确认，**agent 不抓取、不编造、不修改标注**。
- 本方案只描述流程、规范与校验方法；文中命令由使用者在自己的环境执行。
- 数据集与真实 PR 内容默认**不入公开仓库**，除非已确认许可与脱敏。

---

## 1. 验收目标

| 维度 | 目标 |
|---|---|
| 真实 PR 用例 | 50 个，来自公开仓库的已合并 PR |
| 注入缺陷用例 | 30 个，基于真实代码注入，保留原始/注入后 diff 对 |
| 负例 | ≥ 10 个（真实 PR 中无缺陷的改动），保证 `false_positive_rate` 有分母 |
| 类别覆盖 | bug / security / performance / style 各 ≥ 10 条 label |
| 严重度覆盖 | blocker / major / minor / nit 各 ≥ 5 条 label |
| 定位准确率 | label 行号 100% 落在新增行（`+` 行）上 |
| 标注一致性 | 双人复核 20% 样本，Cohen's kappa ≥ 0.80，分歧有仲裁记录 |
| 可追溯 | 每个 case 可回溯到 PR URL / commit / 评审评论 / 注入规则与种子 |

指标口径沿用项目既有实现：命中要求 `file`、`category` 相同且闭区间 IoU **严格大于 0.50**（[metrics.py](file:///C:/Users/ASUS/Documents/Trae-CN/temp_20261212_01/review_runtime/evals/metrics.py)）。

---

## 2. 数据格式（与加载器严格一致）

加载器对字段实行**精确匹配**：case 只能有 4 个键，label 只能有 5 个键，多一个都会报错。因此来源信息必须放在旁挂文件，不能塞进 `dataset.yaml`。

`dataset.yaml`：

```yaml
cases:
  - case_id: real-pr-0001
    diff_path: evals/real/diffs/real-pr-0001.diff
    labels:
      - file: src/session.py
        line_start: 88
        line_end: 90
        category: security
        severity: blocker
    is_negative: false
```

`provenance.yaml`（旁挂，加载器不读，供人工审计）：

```yaml
cases:
  - case_id: real-pr-0001
    kind: real_pr
    repo: org/project
    pr_number: 1234
    pr_url: https://github.com/org/project/pull/1234
    merge_commit: 3f2a1c9
    review_comment_url: https://github.com/org/project/pull/1234#discussion_r5678
    license: Apache-2.0
    annotator: alice
    reviewer: bob
    decided_at: 2026-12-13
  - case_id: injected-0001
    kind: injected
    base_repo: org/project
    base_commit: 9d8e7f6
    injection_rule: sql_string_interpolation
    seed: 20261213
    mutated_file: src/db.py
    annotator: alice
    reviewer: bob
```

建议目录：

```text
evals/real/
├── dataset.yaml          # 只含 4 个字段的 case
├── provenance.yaml       # 来源、许可、标注人、注入规则
├── diffs/<case_id>.diff  # unified diff，唯一事实来源
├── injections/rules.yaml # 注入规则与种子
└── audit/                # 一致性统计、校验输出
```

若数据集含未公开代码，把 `evals/real/` 放到仓库外，用 `--dataset /abs/path/dataset.yaml` 指向即可。

---

## 3. 真实 PR 的获取流程

### 3.1 候选检索

使用 GitHub REST API（`GET /search/issues`）与 GraphQL（评审评论），按仓库筛选。查询骨架：

```text
repo:<owner>/<repo> is:pr is:merged -label:dependencies
```

筛选条件建议：

- 语言为 Python、TS/JS、Go 等与项目评审能力匹配的栈；
- 改动规模 5–200 行、文件数 ≤ 10，避免超大 PR 触发上下文预算终止；
- PR 内存在**指出缺陷的评审评论**，且后续 commit 修改了评论定位的行；
- 排除依赖升级、格式化、生成代码、`.lock`、二进制、超大 fixture。

### 3.2 抓取与脱敏

抓取 diff 时只取 patch，不克隆整个仓库：

```text
GET /repos/{owner}/{repo}/pulls/{number}
Accept: application/vnd.github.v3.diff
```

脱敏规则（写进流程，不靠人工记忆）：

- 删除含 `.env`、`*.pem`、`*.key`、凭证、内网地址的 hunk；
- 跳过二进制、重命名、超大文件（例如 > 100 KB）；
- 去掉作者邮箱、token、内部工单号等个人信息；
- 记录仓库 license；GPL/AGPL 等 copyleft 仓库只保留最小 patch 片段或直接排除。

### 3.3 从评审评论生成候选 label

GitHub 评审评论自带 `path`、`line`、`original_line`，可作为客观锚点：

1. 取评论所在文件与行号；
2. 确认该行属于本 PR 的新增行（`+` 行）；
3. 确认评论之后存在修复 commit，且修复触及同一行区间；
4. 人工判定类别与严重度，写入 `labels`；
5. 评论未指向缺陷、或修复与评论无关的，不生成 label。

这一步只产出**候选**，是否入库由标注人确认。

### 3.4 负例选取

从同一批仓库中选取「已合并、经评审但未发现缺陷」的 PR，`labels: []`、`is_negative: true`。优先选择包含安全相关改动（如把拼接 SQL 改为参数化）的 PR，用来检验误报。

---

## 4. 注入缺陷的生成流程

30 个注入用例基于真实文件构造，保留原始与注入后两份 diff，保证可复现。

规则表（10 类 × 3 个用例 = 30）：

| # | 注入规则 | 目标类别 | 预期可观测行为 |
|---|---|---|---|
| 1 | SQL 字符串拼接替换参数化查询 | security | 外部输入进入 SQL 文本 |
| 2 | `os.path.join` 替换为字符串拼接 | security | 路径穿越 |
| 3 | `shell=False` 改为 `shell=True` 或 f-string 命令 | security | 命令注入 |
| 4 | 删除鉴权/权限判断分支 | security | 越权访问 |
| 5 | 边界条件由 `<` 改为 `<=` | bug | 越界/重复处理 |
| 6 | 删除空值/NULL 判断 | bug | 空指针或 KeyError |
| 7 | 可变默认参数（`arg=[]`） | bug | 跨调用状态污染 |
| 8 | 循环内发起 I/O（N+1） | performance | 请求次数随数据量线性增长 |
| 9 | 循环内重复排序/重复计算 | performance | 复杂度上升 |
| 10 | 异常吞掉（`except: pass`）或裸 `True` 判断 | style | 错误不可观测 |

生成要求：

- 每次注入记录 `rule`、`seed`、`base_commit`、`mutated_file`；
- 注入后必须能被人为触发（给出触发输入）；
- 注入不得引入语法错误，确保 `run_static_check` 与单测可运行；
- 同一规则至少覆盖两个不同文件/模块，避免模型记住单一模式。

---

## 5. 标注规范

### 5.1 一条 label 的准入条件

同时满足才写入：

1. **可定位**：`file` 与行号区间落在本 diff 的新增行；
2. **可复现**：`trigger` 能被描述为具体输入或调用路径；
3. **有证据**：能引用该行代码或评审评论链接；
4. **有修复方向**：`suggestion` 指向明确改法，而非「优化一下」。

### 5.2 类别与严重度

- `bug`：错误行为、边界、回归；
- `security`：注入、越权、敏感信息暴露、不安全反序列化；
- `performance`：明显的复杂度或 I/O 放大；
- `style`：可读性、一致性、错误处理缺失但不影响正确性。
- `blocker`：可导致数据损坏、安全漏洞或线上故障；`major`：功能错误但有绕行；`minor`：局部质量问题；`nit`：风格建议。

同一位置多类别时只保留主类别，避免重复计入 recall。

### 5.3 复核机制

- 每条 label 由 1 人标注、1 人复核；
- 抽 20% 做双盲标注，计算 Cohen's kappa；低于 0.80 回到规范讨论，不直接改数据；
- 分歧记录在 `audit/disagreements.md`，写明仲裁结论与依据。

---

## 6. 入库校验（必须全绿）

| 校验 | 方法 | 失败处理 |
|---|---|---|
| schema 合法 | `load_dataset` 已实现精确字段校验 | 修正 YAML |
| 行号落在新增行 | 用项目 diff 解析器逐条比对 `added_lines` | 修 label 或换 hunk |
| 类别/严重度合法 | 枚举校验 | 修正取值 |
| case_id 唯一 | 加载器校验 | 重命名 |
| 负例无 label | 规则检查 | 清空 labels |
| diff 可解析 | `parse_diff` 跑通 | 重新导出 patch |
| 无敏感信息 | 关键词与正则扫描 | 删除该 hunk |
| 数量与分布达标 | 统计脚本对照第 1 节 | 补采 |

建议把第 2、5、6 项固化为一次性脚本，输出 `audit/report.md`，作为数据集冻结前的门禁。

---

## 7. 与项目对接的命令

冻结数据集后（假设放在 `evals/real/`）：

```bash
# 1) 小样本冒烟：先取 3 个 case 的临时 dataset.yaml，跑 A 组
python -m review_runtime.evals.runner \
  --groups A --dataset evals/real/dataset.smoke.yaml \
  --out reports/real_smoke --trace-dir traces/real_smoke

# 2) 全量五组：同一 dataset 上成对运行
python -m review_runtime.evals.runner \
  --groups A,B,C,D,Dprime --dataset evals/real/dataset.yaml \
  --out reports/real --trace-dir traces/real

# 3) 指标（runner 已写 experiments.json，也可单独重算）
python -m review_runtime.evals.metrics \
  --from-trace traces/real --dataset evals/real/dataset.yaml

# 4) 真实模型
export LLM_API_KEY=...          # PowerShell: $env:LLM_API_KEY="..."
export LLM_MODEL=...
export LLM_MODEL_VERIFIER=...   # 可用更便宜的模型
```

运行注意：

- 外部数据集（非内置 sample/dataset）自动走 `create_client`，有 key 时调用真实模型，无 key 时按 `run_id` 找已有 trace；
- `run_id = review-<sha256(diff)[:16]>`，非 A 组追加组后缀，因此**每个 case 的 diff 必须唯一**，否则不同 case 会共用同一 trace；
- runner 不重跑已有终态 trace，补跑单个 case 时直接重跑对应 diff 即可；
- LLM 响应按 `sha256(messages + tools)` 落盘缓存，失败重试不会重复计费；
- 80 个 case × 5 组 = 400 次运行，建议按 3 → 10 → 全部 三批放量，先看 `stop_reason` 分布再继续；
- 成本口径目前按 `gpt-4o-mini` 假设，换模型必须同步改单价，或明确声明不计算成本。

---

## 8. 结果分析口径

- **配对比较**：以 `case_id` 为配对键，逐 case 计算组间指标的差值；
- **区间估计**：对每对指标差做 bootstrap 95% 置信区间，区间跨 0 的结论标注为「未观察到差异」；
- **主结论只看**：`recall`、`false_positive_rate`、`line_accuracy`、`hallucinated_findings`、`stuck_or_overflow_events`；`cost_usd` 与 `latency_p95_ms` 作为工程代价单独报告；
- **分组论证**：B vs A（预算）、C vs B（多轮自查）、D vs B/C（角色隔离）、D vs Dprime（Verifier 独立性）；
- 负例只进入误报与 `false_positive_rate` 口径，不进入 recall 分母。

---

## 9. 风险与对策

| 风险 | 对策 |
|---|---|
| 评审评论不等于缺陷 | 只保留「评论指出问题 + 后续修复触及同一行」的样本 |
| 标注主观性 | 双人复核 + kappa 门禁 + 仲裁记录 |
| 数据泄漏进公开仓库 | 数据集与 provenance 不入库，用绝对路径引用 |
| 许可问题 | 只保留最小 patch；copyleft 仓库排除或仅本地使用 |
| 敏感信息 | 入库前正则扫描，命中即删 hunk |
| 样本偏置（语言/规模） | 按仓库与语言配额采集，记录分布 |
| 超大 PR 触发预算终止 | 采集阶段限制行数与文件数，统计 `stop_reason` 异常率 |
| 过拟合评审风格 | 注入缺陷与真实 PR 混合，避免单一来源 |

---

## 10. 交付清单

- [ ] `dataset.yaml`：80 个 case，字段精确匹配加载器；
- [ ] `provenance.yaml`：每个 case 的来源、许可、标注人、复核人；
- [ ] `diffs/`：80 份可解析的 unified diff；
- [ ] `injections/rules.yaml`：10 条规则与种子记录；
- [ ] `audit/report.md`：数量、分布、行号校验、kappa；
- [ ] `audit/disagreements.md`：分歧与仲裁；
- [ ] 冻结版本号（如 `dataset-v1`）与 `sha256` 清单。

完成以上清单后，即可用第 7 节命令产出真实指标，并按第 8 节口径撰写实验结论；在此之前，README 与 STATUS 中的样例指标仍必须标注「样例数据，非真实评测结果」。
