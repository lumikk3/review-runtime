---
name: code-review-runtime
description: 用确定性代码评审 Agent Runtime 评审 unified diff，产出结构化 Finding/Verdict 报告与可回放 trace；当用户给出补丁、diff 或 PR 内容并要求可复现评审结论、冲突说明或实验指标时使用。
---

# 代码评审 Runtime

把 unified diff 交给一个带上下文预算、工具分发、循环控制和角色隔离的 Agent Runtime，得到可审计的评审报告。

## 何时使用

- 用户提供 diff / 补丁 / PR 文本，需要带文件、行号、类别、严重度、证据的结构化评审结论。
- 需要可回放、可复现的过程证据（trace JSONL），而不是一段无法核对的对话。
- 需要五组对照实验的口径指标：命中、误报、成本、延迟、上下文峰值。

## 前置条件

- Python 3.11+，工作目录能导入 `review_runtime`（仓库根目录或已 `pip install -e .`）。
- 未设置 `LLM_API_KEY` 时使用回放客户端，只能复现包内样例；真实评审必须配置 `LLM_API_KEY`（可选 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_MODEL_VERIFIER`）。

## 用法

```bash
python skills/code-review-runtime/scripts/review.py --diff path/to/patch.diff --group A
```

可选参数：`--group A|B|C|D|Dprime`、`--data-dir <目录>`（默认 `./.review_data`）。脚本只是把参数转交给 `python -m review_runtime.cli review`，不复制任何评审实现。

## 输出契约

- `reports/<run_id>.json` 与 `reports/<run_id>.md`，并复制为 `reports/review.json`、`reports/review.md`。
- 报告字段：`run_id`、`group`、`findings[]`、`verdicts[]`、`conflicts[]`、`stop_reason`、`metrics`。
- stdout 打印同一份 `ReviewReport` JSON；trace 位于 `--data-dir` 下的 `traces/`。
- 同一 diff 与同一 group 的 `run_id` 固定（`sha256(diff)[:16]`），终态再次运行直接复用结果，不重复请求模型。

## 需要时再接

- 工具层对外暴露：`python -m review_runtime.mcp_server --role orchestrator`（MCP stdio，写操作需 `--allow-write`）。
- 测试草稿与 Docker 沙箱：`generate_test` / `run_tests`（沙箱需要可用 Docker daemon）。
- 五组实验与指标：`python -m review_runtime.evals.runner --groups A,B,C,D,Dprime`、`python -m review_runtime.evals.metrics --from-trace traces/`。

## 限制

- 样例回放输出必须标注「样例数据，非真实评测结果」，不得当作模型能力证据。
- 标注数据（`dataset.yaml` / `sample.yaml` 的 labels）只用于判分，技能不得修改。
- 报告中的指标只从 trace 与 labels 计算，缺失事实不要用看起来合理的默认值填充。

## 安装到技能目录

把 `skills/code-review-runtime/` 整个目录复制到你的技能目录（例如 `~/.trae-cn/skills/` 或项目内 `.trae/skills/`）即可被加载。
