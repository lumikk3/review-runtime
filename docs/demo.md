# 演示与截图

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

1. 输入一段 diff（`review_runtime/evals/fixtures/security_command_injection.diff`）；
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

把截图放在 `docs/screenshots/`（不入库）或 README 的外链，避免仓库体积膨胀。