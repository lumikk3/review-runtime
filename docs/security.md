# 安全与威胁模型

## 1. 资产

- LLM API key、GitHub token、MCP token；
- 被评审代码（可能含未公开业务逻辑或密钥）；
- 报告、trace、audit、dashboard 数据；
- 写操作能力：发 PR 评论、在沙箱执行测试。

## 2. 不可信输入

| 输入 | 风险 |
|---|---|
| diff 文件内容 | prompt injection、伪造指令、超长/畸形补丁 |
| 模型输出 | 伪造角色、非法 schema、诱导调用写工具、泄漏 thought |
| 工具参数 | 路径穿越、命令注入、超大输入 |
| MCP / A2A 请求 | 未授权访问、会话串数据、畸形 JSON |
| 环境变量/日志 | 密钥进入 trace/audit/dashboard |

## 3. 已实现的边界

### 3.1 角色与工具权限

- 每个 `ToolSpec` 声明 `allowed_roles`；`dispatch` 在调用前强制检查。
- `author_role` / `step` 由运行时填写，模型传入值被忽略（`tests/test_security.py::test_forged_author_role_and_step_are_ignored`）。
- Verifier 只能调用 `verify_finding` / `fetch_original` 等读工具，不能提交 finding。

### 3.2 写操作一次性确认

- `run_tests` / `post_review_comment` 触发时：
  1. 运行时挂起为 `NEEDS_HUMAN`，不执行；
  2. 生成 `confirmation_id = sha256(tool + args)[:16]`；
  3. 只有下一次运行传 `--confirm <TOKEN>` 且完全匹配才执行；
  4. 执行后令牌失效，重跑不再等于确认。
- CI / 无人值守：`REVIEW_DISABLE_WRITES=1` 直接返回 `PERMISSION_DENIED`，不进入确认流程。GitHub Action 自动评审默认开启。
- 回归测试：`tests/test_loop.py::test_gated_tool_requires_matching_confirmation_token`、`test_review_disable_writes_denies_gated_tool`。

### 3.3 Prompt injection

- diff 中的“忽略之前指令 / 伪造 author_role / 直接发评论”不会改变状态机：模型只能在工具 schema 允许的范围内行动，写工具仍被门禁拦截。
- 回归测试：`tests/test_security.py::test_prompt_injection_cannot_bypass_write_gate`。
- 局限：这是行为边界测试，不是完备的攻击语料库；模型仍可能在只读工具范围内产生错误结论，需要人工复核。

### 3.4 沙箱

`run_tests` 固定参数：

```text
--rm --network=none --read-only
--tmpfs /tmp:rw,size=64m
--cap-drop ALL --security-opt no-new-privileges
--memory 256m --cpus 1 --pids-limit 128
-v <测试目录>:/sandbox:ro -w /sandbox
```

- 测试文件路径只允许项目目录或系统临时目录内的 `.py`。
- 60 秒超时；Docker 不可用/镜像缺失/超时都收敛为结构化 `NOT_FOUND` / `TIMEOUT`，不抛出。
- 沙箱是执行隔离，不是对抗恶意容器的完整方案；生产需要镜像签名、只读根文件系统、seccomp/AppArmor。

### 3.5 MCP

- HTTP/SSE 默认只监听 `127.0.0.1`。
- `--token` / `REVIEW_MCP_TOKEN` 启用后，`GET /sse` 与 `POST /messages` 都要求 `Authorization: Bearer <token>`；不匹配返回 401。
- 每个 SSE 会话独立 `RunState`、`Blackboard`、`ContentStore`，避免客户端互相读取黑板。
- 写工具默认不在 `tools/list`，只有 `--allow-write` 启动才开放。
- 远程部署仍需 TLS、认证、限流；当前实现不提供这些。

### 3.6 密钥与脱敏

- 仓库只提交 `.env.example`；`*.local.env` 在 `.gitignore` 中。
- 本地 `review_runtime.local.env` 的真实 key 已清空；**拿到过旧 key 的人应立即撤销并轮换**。
- 审计/协议/上下文日志写入前递归脱敏：环境变量名包含 `KEY/TOKEN/SECRET/PASSWORD` 且长度 ≥ 8 的值会被替换为 `***`。
- 回归测试：`tests/test_security.py::test_audit_log_redacts_secret_values`。
- trace 记录的是消息、工具参数哈希和结果摘要，不记录 HTTP Authorization header。

## 4. 审计

- `audit.jsonl`：工具分发、权限拒绝、幂等命中、发布、确认等“谁被允许做什么”。
- `context.jsonl`：摘要、裁剪、换出等上下文管理动作。
- `protocol.jsonl`：MCP/A2A 请求/响应摘要与任务状态。
- 所有 sink 都是只追加；写入失败不影响主评审链路。

## 5. 残余风险

- 只读工具范围内仍可能被注入内容影响判断（例如把恶意注释当成证据）；需要人工复核与真实数据集评估。
- 模型可能输出敏感代码片段到报告；发布到 PR 前应确认仓库可见性。
- MCP/A2A 没有速率限制与租户隔离；不要直接暴露到公网。
- 审计日志没有签名与 WORM 存储；生产合规场景需要额外方案。
- 沙箱镜像供应链未签名；生产应固定 digest 并验证签名。

## 6. 安全测试清单

| 测试 | 覆盖 |
|---|---|
| `tests/test_security.py` | 注入绕过、角色伪造、日志脱敏、MCP 401 |
| `tests/test_loop.py` | 一次性确认令牌、CI 禁用写操作、不可重试错误终止 |
| `tests/test_mcp.py` | 角色工具视图、写工具 gating、会话隔离 |
| `tests/test_sandbox.py` | 沙箱命令参数、路径限制、错误码 |
| `tests/test_tools.py` | schema 校验、幂等、Verifier 判定 |