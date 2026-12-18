# 演示与截图

## 0. 一键 Demo（Windows PowerShell）

在仓库根目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/demo.ps1
```

脚本会：

1. 用 `minimal.diff` 跑一次 `group=D` 的回放评审（仓库自带该 trace，离线可跑）；
2. 启动 Dashboard（`http://127.0.0.1:8765`）；
3. 自动打开浏览器（`-NoBrowser` 可关闭）。

演示时第一句话必须是：“这是回放，用来展示运行时机制，不是效果结论。” 否则面试官会误以为这是真实模型效果。

## 0.1 真实结果 Demo（仓库自带一条）

仓库自带 `examples/real-pr-run/`，所以新克隆的环境也能直接启动真实运行：

```powershell
python scripts/demo_real.py --list
python scripts/demo_real.py
```

脚本扫描 `examples/*/reports/*.json` 和本地 `reports/eval-*/reports/*.json`，挑一条
`live` / `live_labeled`、已完成的真实运行；默认优先选择带 test_auditor 命中
（`test-param-redundant`）的 Dprecision case。它会打印 run_id、模型、prompt 版本和深链，
然后启动只读控制台。仓库自带的 case 是 `review-67e9f9e16aa24965-dprecision`
（`pr-1349-ipv6`）：test_auditor 找到测试参数化标签，同时报告里有未命中的噪音，适合讲
“成功与代价”。它没有密钥和私有数据，但仍只是单 case 演示，不是统计结论。

演示时第一句话改成：“这是真实模型在公开 PR 上的单次运行；它能说明链路和输出形态，
但单次、18 case 的样本量不足以证明稳定增益。”

## 1. 本地 Dashboard

先产生一次真实 run（或回放 run）：

```bash
python -m review_runtime.cli review \
  --diff review_runtime/evals/fixtures/minimal.diff \
  --group D --data-dir ./.review_data
python -m review_runtime.dashboard serve --root .
```

浏览器打开 `http://127.0.0.1:8765`。Dashboard 会扫描 `reports/`、`traces/`、`.review_data` 下的 audit/context/protocol 事件，并为每条数据标注 provenance：

- `deterministic_replay`：回放，不能当效果结论；
- `real_pr_demo`：真实 PR 集成演示；
- `live_labeled`：真实模型 + 真实标注；
- `local_or_ci`：本地或 CI 运行。

面试演示时优先打开 `live_labeled` 或 `real_pr_demo` 的 run；如果没有，就明确说“这是回放，用于展示运行时机制”。

![Dashboard 总览](screenshots/dashboard.png)

![Agent 时间线](screenshots/timeline.png)

![结论与裁决](screenshots/findings.png)

三张截图都来自一次本地回放，用来展示 trace 时间线、预算水位和 Verifier；它们不构成效果结论。

三张图也合成了一个界面轮播（不是实时录屏）：

![Dashboard 界面轮播](screenshots/demo.gif)

## 2. Docker Compose

```bash
docker compose -p review-runtime up --build dashboard mcp
```

- `http://localhost:8765`：只读控制台；
- `http://localhost:8000/sse`：MCP HTTP/SSE（默认无 token，仅限本机演示）。

需要 token 时：

```powershell
$env:REVIEW_MCP_TOKEN = "change-me"
docker compose -p review-runtime up --build dashboard mcp
```

## 3. 3 分钟录屏脚本

1. 输入一段 diff（`review_runtime/evals/fixtures/minimal.diff`；如果要展示 prompt injection，用 `security_command_injection.diff` 配真实模型）；
2. 跑 `--group D`，展示 PLAN/ACT/OBSERVE 与多角色 finding；
3. 打开 `reports/review.json` 与 `review.md`；
4. 展示 Verifier 的 confirmed / refuted 与冲突 `needs_human`；
5. 打开 Dashboard 的 trace、audit、context 视图；
6. 展示一次写操作挂起 + `--confirm <TOKEN>` 确认。

## 4. 截图清单（至少）

- CLI 输出：run_id、stop_reason、findings；
- Dashboard trace 时间线；
- 多角色 finding 与 Verifier verdict；
- 写操作确认令牌提示；
- 评测结果表（真实数据填充后）。

把截图放在 `docs/screenshots/`；仓库已保留三张回放截图，新增截图前先确认没有密钥、租户名或未公开 PR 内容。

## 5. 面试时的 3 分钟节奏

| 时间 | 动作 | 一句话 |
|---|---|---|
| 0:00–0:20 | 打开 Dashboard 总览 | “这是一次回放，用来展示运行时机制，不是效果结论。” |
| 0:20–1:10 | 切到 Agent 时间线 | “每一步都有角色、token、水位、工具和耗时；终止由代码判定。” |
| 1:10–1:50 | 切到结论与裁决 | “finding 必须过 Verifier 三问，冲突保留给人工。” |
| 1:50–2:30 | 展示 `reports/review.md` | “同一份 trace 可以重建这份报告。” |
| 2:30–3:00 | 展示真实 pilot 报告 | “这是 n=1 的真实运行，只能做定性案例。” |

不要在一开始讲架构图；先让面试官看到可操作的产品，再解释背后的状态机和契约。