# review-runtime

[![ci](https://github.com/lumikk3/review-runtime/actions/workflows/ci.yml/badge.svg)](https://github.com/lumikk3/review-runtime/actions/workflows/ci.yml)

一个以 unified diff 为输入的轻量代码评审 Agent Runtime。技术主体是上下文预算、工具分发、循环控制、错误恢复和角色隔离；代码评审是这些机制的承载场景。

## 架构

```text
unified diff
    │
    ▼
CLI / 五组实验 runner ──────► GROUP_CONFIGS（唯一实验配置表）
    │
    ▼
PLAN → ACT → OBSERVE 状态机 ──────► Trace JSONL（唯一事实来源）
    │                                  ├─ trace_event
    │                                  ├─ llm_response
    │                                  └─ checkpoint → resume / replay / metrics
    ├─► Context Budget
    │     ├─ normal / soft / hard / overflow
    │     └─ 摘要、裁剪、原文 ContentStore 回取
    │
    ├─► Tool Registry → 权限、参数校验、幂等、超时、结构化错误
    │
    └─► Shared Blackboard
          ├─ 单角色：orchestrator
          └─ 多角色：bug / security / style-perf 并行审查
                        ↓ 结构化 Finding + 原始 diff
                     Verifier → 去重、冲突处理、ReviewReport

Trace JSONL + labels → compute_metrics → experiments.json / stdout
SQLite 仅保存 ContentStore 与 trace 索引，不替代 JSONL 事实来源。
```

## 安装与单次运行

需要 Python 3.11+。

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
python -m review_runtime.cli review --diff evals/fixtures/minimal.diff --group A --dry-run
```

CLI 在 `reports/` 写入 `<run_id>.json`、`<run_id>.md`，并复制为 `review.json`、`review.md`。`run_id` 是 diff 内容与实验组的确定性 SHA-256 标识；同一 trace 的终态再次运行会直接恢复，不重复请求模型。

未设置 `LLM_API_KEY` 时使用 `ReplayClient`；设置后使用 OpenAI 兼容客户端。可通过 `LLM_MODEL`、`LLM_BASE_URL`、`LLM_MODEL_VERIFIER` 和 `REVIEW_DATA_DIR` 配置运行。

第一次使用可以看 [使用说明（新手版）](docs/user-guide.md)，或直接用浏览器打开 [docs/index.html](docs/index.html)，把 `reports/review.json` 拖进去查看排版后的报告。

想让 PR 自动出一个评审结果，看 [团队接入：PR 自动评审](docs/github-integration.md)。

## 五组对照实验

五组由 `GROUP_CONFIGS` 一张配置表驱动，runner 不复制实验实现。

| group | 角色 | 主动上下文预算 | 自我复查 | Verifier 独立性 |
|---|---|---|---|---|
| A | 单角色 | off | 0 | n/a |
| B | 单角色 | on | 0 | n/a |
| C | 单角色 | on | 2 | n/a |
| D | 多角色 | on | 0 | on，不接收审查者 thought |
| Dprime | 多角色 | on | 0 | off，仅放开对应审查者 thought |

A 的 `off` 只表示不执行主动摘要与裁剪；token 硬上限和 overflow 终止仍然保留，避免无界运行。C 的两轮复查都要求返回完整、可校验的 `ReviewReport`，不是额外空转。

运行规格中的样例验收：

```bash
python -m review_runtime.evals.runner --groups A,B,C,D,Dprime --dataset evals/fixtures/sample.yaml --out reports/
python -m review_runtime.evals.metrics --from-trace traces/
```

runner 默认把独立 JSONL 写入 `traces/`，把单次报告与 `experiments.json` 写入 `reports/`；可用 `--trace-dir` 修改 trace 目录。默认每次重新运行并清理旧 trace；需要复用已有结果时显式加 `--resume`，避免改了 prompt/工具后静默复用旧数据。显式使用三条 `sample.yaml` 乘五组共 15 个 run；默认 `dataset.yaml` 的 12 条分层样例乘五组共 60 个 run。样例响应来自静态回放文件，不读取 labels 生成 finding。样例与真实客户端统一以 `sha256(messages + tools)` 为键，将 LLM JSON 响应落盘到每次 run 的 `llm_cache/`；后续运行默认命中缓存，不重复调用客户端。

**样例输出显式标注「样例数据，非真实评测结果」。这些数值只能证明跑批和计算链路可运行，不能作为真实模型效果或简历指标。**

### 真实模型五组同批运行（2026-12-12 复验）

已用 `mimo-v2.6-flash` 对同一 `minimal.diff` 按 A/B/C/D/Dprime 顺序各运行一次；每组使用独立数据目录，避免跨 run 的幂等缓存跳过工具副作用。五组均为 `completed`：

| group | steps | tokens | 最终 findings | confirmed verdict | 工具错误 | recall |
|---|---:|---:|---:|---:|---:|---:|
| A | 3 | 7032 | 1 | 0 | 0 | 1.00 |
| B | 4 | 9740 | 1 | 0 | 1 | 1.00 |
| C | 6 | 15678 | 1 | 0 | 0 | 1.00 |
| D | 12 | 16517 | 1 | 2 | 0 | 1.00 |
| Dprime | 11 | 16755 | 1 | 1 | 1 | 1.00 |

D 的两名审查者分别提交了同一定位、不同 author_role 的 finding，Verifier 两条均给出 `code_exists=true`，汇总层按 IoU 与类别合并为 1 条；Dprime 同理为 1 条。B 的 1 次工具错误是报告 JSON 校验失败后的 `PARSE_ERROR` 修复，Dprime 的 1 次是 `NOT_FOUND`，均在同一次运行内恢复，不影响终态。逐条 trace 保留完整请求与工具结果，汇总产物为 `reports/real_five_group_comparison.json` 与 `.md`（运行产物不入库）。

**这仍是真实模型在单条合成样例上的单次运行，不是真实 PR 质量结论或统计基准。** 五个组各只有 1 个样本，不能用于证明组间差异；差异论证依赖后续真实数据集的多案例成对运行。

### 多角色链路的两处真实缺陷修复

初次真实运行中 D/Dprime 的 finding 全部被 Verifier 判为 `refuted`，排查后确认是运行时缺陷，不是模型能力问题：

- `verify_finding` 原先用整段 `evidence` 在代码行中做子串匹配。模型写的是解释性证据，几乎不可能逐字等于代码，导致正确 finding 必然被 refute。现改为：`code_exists` 只判断 finding 行号是否落在原始 diff 的新增行内；`trigger_valid` 额外要求 evidence 引用了该行至少一个标识符；`fix_safe` 要求 suggestion 非空。判定仍完全确定性，不调用模型。
- `emit_finding` 的 schema 把 `category`/`severity` 暴露成自由字符串，模型因此传入 `high`、`sql_injection` 等非法值得到 `INVALID_ARG`。现在 schema 直接给出枚举；`author_role` 与 `step` 由运行时按调用角色和当前步数填写，模型传入值被忽略，既杜绝伪造角色，也兼容旧 trace 回放。
- 多角色入口的 orchestrator 原先只有一句「先解析 diff」，模型会直接输出文本不调工具。现在明确要求先调用一次 `parse_diff`；审查者 goal 中新增 `available_checkers`，为空时不再反复调用未安装的 ruff/bandit。
- `run_static_check` 兼容 ruff 0.17 的 `location.row` 输出结构；此前新版 ruff 会直接抛 `KeyError`。

## 数据集

`review_runtime/evals/dataset.yaml` 内置 12 条分层合成样例：9 条正例覆盖 bug/security/performance/style，3 条负例覆盖安全修复与空值保护。每条 label 都经测试确认落在对应文件的新增行上；默认五组运行产生 60 条独立 trace，覆盖九项指标的正例、负例和零分母路径。静态回放定义单独保存在 `sample_replays.json`，不会读取或推导 labels。

这些样例使指标计算具有可重复的分层验收输入，**仍不构成真实 PR 上的统计显著性或模型质量结论**。真实 PR 与人工标注由使用者通过外部数据集提供，项目不会自动抓取或为了改善分数修改标注。显式传入的 `--dataset` 路径不存在时直接报错；只有未传数据集或数据集为空时才回退到 `evals/fixtures/sample.yaml` 的三条合成冒烟样例，后者会打印警告。

```yaml
cases:
  - case_id: pr-001
    diff_path: evals/fixtures/minimal.diff
    labels:
      - file: app/db.py
        line_start: 4
        line_end: 4
        category: security
        severity: blocker
    is_negative: false
```

加载器校验 case 字段、唯一 `case_id`、diff 路径、标签字段、类别、严重度和行号区间。`category` 为 `bug/security/performance/style`，`severity` 为 `blocker/major/minor/nit`。

## 指标口径

规格中的七类指标展开为九个 float key：

| key | 计算方式 |
|---|---|
| `recall` | 至少被一个 finding 命中的 label 数 / label 总数 |
| `false_positive_rate` | 未命中任何 label 的 finding 数 / finding 总数 |
| `line_accuracy` | 文件和类别相同，且完整行号区间落入同一 label 区间的 finding 比例 |
| `hallucinated_findings` | 终态 Verdict 中 `code_exists=false` 的去重 finding 数 |
| `context_peak_tokens` | trace 中记录的运行上下文峰值 |
| `cumulative_tokens` | 所有 TraceEvent 的输入与输出 token 之和 |
| `cost_usd` | 输入、输出 token 分别乘显式单价后求和 |
| `latency_p95_ms` | 每步 wall time 的 nearest-rank P95 |
| `stuck_or_overflow_events` | 终态 `stop_reason` 为 `stuck` 或 `budget_exceeded` 的运行数 |

命中必须同时满足：文件相同、类别相同、闭区间 IoU **严格大于 0.50**。不使用 LLM 或 embedding 打分。零分母或指标不适用（例如负例的 recall、没有输出 finding 的 precision）返回 `null`，不要当成 0 分；`group_summaries` 会在求平均时跳过 `null`。

成本常量采用 `gpt-4o-mini` 的显式假设：输入 `$0.15 / 1M tokens`，输出 `$0.60 / 1M tokens`。更换模型时必须同步调整单价，不能把该成本用于其他模型的真实账单。

`TraceEvent` 的既有契约不变。指标读取器从**同一个 JSONL 的最后一个 checkpoint**取得 findings、verdicts、stop_reason 和上下文峰值，并动态附加到最后一个内存事件；不会读取报告文本反推分数，也不会用看似合理的默认值伪造缺失事实。缺少事件或 checkpoint 的 trace 会报错。

## 可选补丁：测试生成与 Docker 沙箱（Phase 5.1）

这两个工具属于可选的 Phase 5 补丁，主线评审流程不依赖它们。

`generate_test` 读取黑板上已提交的 `Finding`，用确定性模板生成 pytest 草稿：文件、行号、类别、严重度、证据、触发条件与建议修复都以注释形式写入，测试体是显式的 `pytest.fail(...)`，提醒补全复现与断言。草稿写入 `ContentStore`，返回 `ref_id`；同一个 finding 反复调用返回同一份内容。

`run_tests` 在 Docker 沙箱内执行单个测试文件，`test_path` 可以是真实文件路径，也可以是 `generate_test` 返回的 `ref_id`（会先物化到临时目录）。沙箱镜像需要自带 pytest，仓库提供 `docker/sandbox.Dockerfile`：

```bash
docker build -t review-runtime-sandbox:py312 -f docker/sandbox.Dockerfile docker
```

CI 会在每次 push / PR 构建同一镜像并运行真实容器 smoke；master/main 的 push 在 smoke 通过后将 `py312` 与 commit SHA 两个标签发布到 GHCR。新机器可直接拉取已发布镜像，无需本地重建：

```bash
docker pull ghcr.io/lumikk3/review-runtime-sandbox:py312
export REVIEW_DOCKER_IMAGE=ghcr.io/lumikk3/review-runtime-sandbox:py312
```

Windows PowerShell 用 `$env:REVIEW_DOCKER_IMAGE = "ghcr.io/lumikk3/review-runtime-sandbox:py312"` 设置同一变量。未设置该变量时仍默认使用本地 `review-runtime-sandbox:py312`，保持现有离线开发方式。

发布步骤使用 `GITHUB_TOKEN` 登录 GHCR，因此仓库需要在 Settings → Actions → General → Workflow permissions 中选择 read and write；只读默认值会在 manifest 写入时返回 `denied`，即使镜像层已上传成功。

沙箱固定使用以下约束：

```text
--rm --network=none --read-only
--tmpfs /tmp:rw,size=64m --cap-drop ALL --security-opt no-new-privileges
--memory 256m --cpus 1 --pids-limit 128
-v <测试目录>:/sandbox:ro -w /sandbox
review-runtime-sandbox:py312 python -m pytest -q -p no:cacheprovider <file>
```

超时为 60 秒（`SANDBOX_TIMEOUT_S`），镜像可通过 `REVIEW_DOCKER_IMAGE` 覆盖。官方 `python:*-slim` 镜像不含 pytest，直接使用会返回 `NOT_FOUND` 并提示改用自带 pytest 的镜像。Docker 不可用、daemon 未启动、镜像拉取失败或沙箱超时都返回既有错误码的结构化 `ToolResult`（`NOT_FOUND` / `TIMEOUT`），不会抛出异常；测试自身失败（退出码 1）属于正常结果，返回 `passed=false` 与输出。`run_tests` 是 `write` 工具，运行时仍会在执行前把调用挂起为 `NEEDS_HUMAN` 等待确认。

已在 Docker 28.4.0（linux 容器）下真实验证：通过用例 `passed=true`、失败用例 `passed=false`、容器内访问外网失败（`--network=none` 生效）、向 `/sandbox` 写入失败（只读挂载生效）、`generate_test` 草稿经 `ref_id` 进入容器后按预期失败。

## 可选补丁：MCP 化（Phase 5.2）

`review_runtime/mcp_server.py` 把同一份工具注册表以 MCP stdio 或 HTTP/SSE 服务暴露，供外部 Agent 直接调用评审工具。实现只用标准库，未新增依赖，也不需要 `mcp` / `fastapi` 包。

```bash
# stdio：JSON-RPC 2.0 换行分帧
python -m review_runtime.mcp_server --role orchestrator --data-dir ./.review_data

# HTTP/SSE：默认仅监听回环地址 127.0.0.1:8000
python -m review_runtime.mcp_server --transport sse --role orchestrator --data-dir ./.review_data
```

stdio 客户端配置示例：

```json
{
  "mcpServers": {
    "review-runtime": {
      "command": "python",
      "args": ["-m", "review_runtime.mcp_server", "--role", "orchestrator"],
      "env": { "REVIEW_DATA_DIR": "./.review_data" }
    }
  }
}
```

- **角色映射**：服务进程固定一个角色（`--role`，默认 `orchestrator`）。`tools/list` 只返回该角色在 `ToolSpec.allowed_roles` 中可见的工具；`tools/call` 仍走 `dispatch`，权限、参数校验、幂等键、10s 工具超时与结构化错误码完全复用，不在 MCP 层重复实现。
- **写操作门禁**：`run_tests` 与 `post_review_comment` 默认不出现在 `tools/list`，也不可调用；只有显式加 `--allow-write` 才开放，对应循环里 `NEEDS_HUMAN` 的人工确认。该门禁对 stdio 与 HTTP/SSE 一致。
- **会话状态**：stdio 会话随进程存活；HTTP/SSE 为每个连接分配独立 `session_id`、`RunState`、`Blackboard` 与 ContentStore，避免不同客户端互相读取黑板。`parse_diff` 写入的 hunk 与 finding 能被同一会话后续的 `list_hunks`、`verify_finding` 看到；HTTP 会话的幂等键分别落在 `sessions/<session_id>/mcp-content.sqlite3`。
- **HTTP/SSE 流程**：客户端 `GET /sse`，从 `endpoint` 事件取得 `/messages/?session_id=...`；随后向该地址 `POST` JSON-RPC 消息，POST 返回 `202`，实际响应通过 SSE 的 `message` 事件送达。未知会话返回 `404`， malformed JSON 返回 `-32700`；默认仅绑定回环地址，不代表已提供远端部署所需的认证或 TLS。
- **协议子集**：已实现 `initialize`、`notifications/initialized`、`ping`、`tools/list`、`tools/call`；返回 JSON-RPC 标准错误码 `-32700` / `-32600` / `-32601` / `-32602` / `-32603`。HTTP/SSE 是 2024-11-05 风格的 `GET /sse` + `POST /messages`，未实现 Streamable HTTP、resources、prompts、sampling 与 logging。
- 它只暴露工具层，不包含 PLAN→ACT→OBSERVE 循环与报告聚合；完整评审仍用 CLI 或 runner。

## 可选补丁：SKILLS 化（Phase 5.3）

`skills/code-review-runtime/` 是一个可直接加载的技能包：

```text
skills/code-review-runtime/
├── SKILL.md            # YAML frontmatter: name / description，正文为使用契约
└── scripts/review.py   # 仅把参数转交给 python -m review_runtime.cli review
```

- 入口脚本不复制任何评审逻辑，只做路径引导与参数转交，避免技能与 Runtime 实现漂移。
- `SKILL.md` 写明何时使用、前置条件、命令、输出契约（`reports/review.json` + `review.md` + trace 位置）、可选的 MCP / Docker / 指标入口，以及不得修改 labels、样例数据必须标注等限制。
- 安装：把 `skills/code-review-runtime/` 整个目录复制到技能目录（例如 `~/.trae-cn/skills/` 或项目内 `.trae/skills/`）。
- 验证：`tests/test_skill.py` 会检查 frontmatter、`--help` 转交，并在临时目录真实跑一次样例回放，断言 `reports/review.json`、`review.md` 与 `--data-dir` 下的 trace 目录都存在。

## 可选补丁：A2A 消息格式（Phase 5.4）

`review_runtime/a2a.py` 提供 Agent2Agent 的消息编解码、`message/send`、`message/stream` 与 `tasks/get`。任务和流式结果可直接在 Python 中调用；CLI 的流式输出为逐行 JSON（NDJSON）。仍不包含 HTTP 传输与逐 token 推送：

```bash
python -m review_runtime.a2a --card
python -m review_runtime.a2a --request request.json --data-dir ./.review_data
python -m review_runtime.a2a --request stream-request.json --data-dir ./.review_data
python -m review_runtime.a2a --method tasks/get --request get-params.json --data-dir ./.review_data
```

完整 JSON-RPC 请求的 `method` 会被自动识别，也可用 `--method message/send|message/stream|tasks/get` 覆盖；省略时为 `message/send`。

- **AgentCard**：`name`、`protocolVersion: 0.3.0`、`preferredTransport: JSONRPC`、`capabilities`（streaming=true、pushNotifications=false）、默认输入输出模式，以及 `code-review` 技能（tags、examples、inputModes、outputModes）。
- **输入 Message**：`kind: "message"`、`role: "user"`、非空 `messageId`、非空 `parts`。diff 可以放在 `{"kind":"data","data":{"diff":"...","group":"A"}}`，也可以直接放在 `{"kind":"text","text":"..."}`；`group` 也可来自 `message.metadata.group`，缺省 `A`，非法 group 直接返回 JSON-RPC `-32602`。
- **输出 Task**：`id = task-<sha256(messageId:group:diff)[:16]>`，`contextId` 缺省同 `id`，终态 `status.state` 映射为 `completed` / `input-required`（`needs_human`）/ `failed`，`history` 保留请求与当前状态两条消息。
- **任务查询**：每次状态迁移都以原子替换写入 `<data-dir>/a2a-tasks/<task-id>.json`，进程重启后仍可通过 `tasks/get` 的 `{"id":"task-..."}` 查询；可选 `historyLength` 裁取最近历史，零表示不返回历史。未知任务返回 `-32001`，非法 id 或 `historyLength` 返回 `-32602`。
- **流式状态**：`message/stream` 依次产生 `submitted` Task、`working` 状态事件（`final=false`）、每个完整 Artifact 的 `artifact-update`、终态状态事件（`final=true`）。这些事件对应真实任务迁移；失败任务直接产生 failed 终态，不伪造进度或 artifact。
- **Artifacts**：`review-report.json`（`kind: "data"` 的完整 ReviewReport）与 `review-summary.md`（`kind: "text"` 的 Markdown 报告），与 CLI 使用同一渲染函数。流式 artifact 事件使用 `append=false`、`lastChunk=true`，不是逐 token 输出。
- **失败语义**：消息结构错误抛 `A2AError(-32602)`；评审过程中的异常（缺少回放 trace、diff 无法解析等）不抛出，而是返回或推送 `state=failed` 的 Task 状态并持久化，在状态消息中说明原因。

## 可选补丁：GitHub Action CI（Phase 5.5）

`.github/workflows/ci.yml` 三个 job，都在 `LLM_API_KEY` 为空的环境下运行，只走回放，不在 CI 调用付费模型：

- `test`：Python 3.11 / 3.12 矩阵，`pip install -e ".[dev]"` 后跑全量 `python -m pytest -q`。
- `sandbox`：构建 `docker/sandbox.Dockerfile`，通过运行时真实执行一个容器内 pytest smoke；仅在 master/main push 时登录 GHCR 并发布已通过 smoke 的 `py312` 与 `sha-<commit>` 标签，PR 不发布。
- `smoke`：先跑一次 CLI 回放评审并断言 `reports/review.json` 的 `run_id` 与 `stop_reason`；再用 runner 跑 A/B/C/D/Dprime 五组样例，调用 metrics 并断言每个 run 的九个指标 key 都存在且为 `float`；最后上传 `reports/` 工件（`if: always()`）。

本地等价命令：

```bash
python -m pytest -q
python -m review_runtime.cli review --diff review_runtime/evals/fixtures/minimal.diff --group A --dry-run --data-dir ./.review_data
python -m review_runtime.evals.runner --groups A,B,C,D,Dprime --dataset review_runtime/evals/fixtures/sample.yaml --out reports/ --trace-dir traces/
python -m review_runtime.evals.metrics --from-trace traces/ --dataset review_runtime/evals/fixtures/sample.yaml
```

## 设计取舍

- **JSONL 优先于 SQLite**：事件与检查点可审计、可重建；SQLite 只加速索引和内容寻址存储。
- **确定性优先于语义相似度**：run_id、finding id、工具幂等键和去重都使用 SHA-256 或明确规则，保证 replay 可复现。
- **结构化事实优先于共享历史**：多角色只通过黑板交换 Finding、Verdict 等事实；D 组 Verifier 不看其他角色 thought，Dprime 单独做消融。
- **主动预算与硬终止分离**：A 可以关闭主动裁剪，但不能关闭硬上限；overflow 必须留下可观测事件。
- **冲突不自动裁决**：矛盾 Verdict 保留双方证据并标记 `needs_human`；`refuted` finding 不进入最终报告。
- **样例只验证管线**：静态回放避免无 API key 时访问网络，但其输出不是模型能力证据。真实结论必须使用使用者提供的真实标注数据集。
