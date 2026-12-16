# 开发日志

> 这是按阶段记录的历史开发日志，不是项目门面。面向面试的入口见 [README](../README.md)、[设计文档](design.md)、[评测协议](eval.md)。

current_phase: 5.5
phase_status: passed
last_verified_at: 2026-12-17T00:00:00+08:00

## completed
- review-fix: 修复幂等缓存跨 run 串数据（op_id 加 run_id + board 指纹）、摘要调用写入 trace/token、多角色按 role 回放、多角色共享预算与异常隔离、metrics 改用最终 report、CI 指标 None 断言、真实数据集默认重跑、LLM 重试/错误结构化、run_tests 路径限制、.gitattributes/.gitignore/包元数据；151 tests passed
- phase0: scaffold + models + llm + trace + store (commit 4b2522f)
- phase1: context budget + tool dispatch + business tools (commit a1dc509)
- phase2: loop control + error recovery + fault matrix (commit 77e3047)
- phase3: M5 roles + shared blackboard + aggregation + CLI (commit 619e300)
- phase4: dataset template + sample fixtures + five-group runner + metrics + README
- phase5.1: 测试生成 + Docker 沙箱（generate_test / run_tests，commit db23fdb）
- phase5.2: MCP 化（review_runtime/mcp_server.py，零新增依赖，commit e5704bd）
- phase5.3: SKILLS 化（skills/code-review-runtime，SKILL.md + 转交脚本，commit 578eee3）
- phase5.4: A2A 消息格式（review_runtime/a2a.py，AgentCard + message/send，commit 6956de1）
- phase5.5: GitHub Action CI（.github/workflows/ci.yml，pytest 矩阵 + 回放 smoke）
- phase5.1-fix: 沙箱镜像自带 pytest（docker/sandbox.Dockerfile），真实容器验证通过
- option1: 真实模型 B/C/D/Dprime 四组隔离运行与对比；修复解析恢复消息协议，102 tests passed
- option2: 内置数据集扩充至 12 条分层合成样例（9 正例 + 3 负例），五组 60 条离线 trace 与 metrics CLI 验证通过，104 tests passed
- option3: CI 新增沙箱镜像构建、真实容器 smoke 与 GHCR 发布；本地同命令构建及容器 smoke 通过，105 tests passed
- option4: MCP 新增标准库 HTTP/SSE 传输与客户端会话隔离，真实 HTTP/SSE 端到端验证通过，106 tests passed
- option5: A2A 新增持久化 tasks/get 与 message/stream 状态/artifact 事件，成功、失败及 CLI NDJSON 流验证通过，110 tests passed
- fix1: 修复多角色真实运行的 Verifier 语义、emit_finding schema、静态检查器兼容与多角色 orchestrator 指令；五组同批真实运行全部 completed 且各 1 条命中 finding，110 tests passed

## in_progress
- none

## known_issues
- 官方 `python:*-slim` 镜像不含 pytest，沙箱使用 `docker/sandbox.Dockerfile` 构建的 `review-runtime-sandbox:py312`。CI sandbox job 在 push/PR 构建并做真实容器 smoke，master/main push 时发布 `ghcr.io/lumikk3/review-runtime-sandbox:py312` 与 SHA 标签；其他机器可拉取镜像并设置 REVIEW_DOCKER_IMAGE，不再必须本地重建。
- GHCR 发布依赖仓库 Actions 默认工作流权限为 read-write；该仓库原为 read，导致 `GITHUB_TOKEN` 在 manifest 写入阶段返回 `denied`（镜像层可上传但包无法创建）。改为 write 后重跑 run #12 attempt 2 成功，匿名 tags/list 返回 `py312` 与 `sha-c7bab04…`，`py312` manifest 为 200。该设置是仓库级全局项，若回退为 read，发布步骤会再次失败。
- 真实模型（mimo-v2.6-flash）共跑五轮、单一样例，不构成质量结论：注入约束前 `stuck`（0 finding，5 步）；注入 schema/流程约束后 `completed`（1 finding，5 步，12983 tokens，`fetch_original` 误传 hunk_id）；修正 ref_id 语义后 `completed`（1 finding + 1 自证 verdict，3 步，6834 tokens）；指令对齐工具集并禁止自证后 `completed`（1 finding、`verdicts` 为空，4 步，8941 tokens，提前调用 `dedupe_findings` 得到一次 `NOT_FOUND`）；补时序约束后 `completed`（1 finding、`verdicts` 为空，3 步，6647 tokens，**工具错误 0 次**）。样例五组指标仍全部来自回放，未用真实运行替换或伪造。
- 选项 1 的早期四组真实运行（修复前）曾出现 D/Dprime 终态 0 finding：审查者写入的 finding 被 Verifier 全部 `refuted`。根因是运行时缺陷而非模型能力，已在 fix1 修复，旧结论作废，见下一条。
- fix1 后五组同批真实运行（mimo-v2.6-flash，`minimal.diff`，独立数据目录）全部 `completed`：A 3 步/7032 tokens、B 4 步/9740、C 6 步/15678、D 12 步/16517、Dprime 11 步/16755；五组各保留 1 条命中 `app/db.py:4 security` 的 finding，recall 均为 1.00；D 有 2 条 `confirmed` verdict 并合并为 1 条 finding，Dprime 为 1 条；工具错误 B 1 次（`PARSE_ERROR` 报告修复）、Dprime 1 次（`NOT_FOUND`），均在同次运行内恢复。产物在 reports/real_five_group_comparison.{json,md}（不入库）。单条样例不代表组间差异或真实 PR 质量。
- 真实数据集仍是最大缺口：规划书要求 50 个真实 PR + 30 个注入缺陷，且明确标注须由使用者提供、agent 不得抓取或编造。当前 12 条为分层合成样例，五组 60 条指标全部来自静态回放，不能作为真实效果或简历指标。
- CI 已在 lumikk3/review-runtime 真实触发：run #1（commit 6940c19）与 run #2（commit 82d309d）均 Success，总时长 27s / 28s，test 矩阵 3.11/3.12 两个 job 全部通过，smoke job 23s，产出 1 个 artifact。仓库已由私有改为公开，匿名访问 https://github.com/lumikk3/review-runtime 返回 200 且显示 Public；本机对 api.github.com 存在匿名 403 限流，运行状态改用页面读取。

## assumptions
- 自动客户端选择工厂命名为 create_client；LLM_API_KEY 为空或仅空白时使用 ReplayClient；内置 sample 与 minimal.diff 的 A/D 组 run_id 有包内回放，其他 run_id 需要已有 JSONL trace。
- trace JSONL 使用 trace_event、llm_response、checkpoint 三类记录；SQLite 仅作索引，可通过 rebuild_index 从 JSONL 全量重建。
- 默认 trace 目录为 REVIEW_DATA_DIR/traces；该目录不存在目标文件时，统一从包内 evals/fixtures/trace_<run_id>.jsonl 查找回放。
- apply_budget 契约只返回消息列表；overflow 的 trace 与 stop_reason 由 Phase 2 状态机依据 OBSERVE 后的 budget_level 处理。
- 原始 diff 的 ref_id 保存在 Blackboard.decisions 的 original_diff_ref: 前缀项中，供 read_file_context、静态检查和 Verifier 回取。
- generate_test 与 run_tests 在 Phase 1 仅注册契约；Phase 5.1 起真正实现：generate_test 返回确定性 pytest 草稿并写入 ContentStore（risk 仍为 read，不落盘仓库），run_tests 接受文件路径或草稿 ref_id，在 Docker 沙箱中只读挂载、--network=none 执行。
- 规格自带 minimal.diff 的旧行数声明为 5，但实际包含 6 行旧文件内容；解析器保留其尾部上下文，不修改 fixture。
- 为不改变数据契约，循环的报告、待执行工具、最近错误、水位、恢复次数和角色 Fact 以带前缀的结构化字符串保存在 Blackboard.decisions，并随 checkpoint 恢复。
- run_id 使用 review-<sha256(diff)[:16]>，非 A 组追加小写 group 后缀以隔离 trace；同一 trace 的终态再次运行直接返回已有结果，不重复调用 LLM。
- needs_human 用于工具暂停与冲突报告；工具暂停时 RunState.stop_reason 保持空，再次调用 run_review 表示 CLI 已确认，只放行检查点中等待的那一个工具调用。
- D/Dprime 由 orchestrator 解析 diff，三视角通过 asyncio.gather + Semaphore(3) 并行；D 的 Verifier 仅接收 Finding、原始 diff 和 verifier.md，Dprime 仅额外接收对应审查者 thought。真实 API 客户端的独立 Verifier 模型读取 LLM_MODEL_VERIFIER，磁盘缓存包装不会绕过该选择。
- verify_finding 的判定是确定性的：code_exists 表示 finding 行号落在原始 diff 的新增行内；trigger_valid 还要求 evidence 至少引用该行一个长度≥4 的标识符且 trigger 非空；fix_safe 要求 suggestion 非空。不再用整段 evidence 做子串相等匹配，避免解释性证据被误判为 refuted。
- emit_finding 的 author_role 与 step 由运行时按调用角色（RunState.actor_role）和当前步数填写，模型传入值被忽略；category/severity 在 JSON Schema 中直接暴露枚举，避免模型自造取值。保留两个可选字段只为兼容旧 trace 回放。
- 多角色入口的 orchestrator 指令要求先且只调用一次 parse_diff，不直接输出报告；审查者 goal 附带 available_checkers，为空时不调用 run_static_check。run_static_check 同时兼容 ruff 0.17 的 location.row 与旧版 row 字段。
- 汇总层使用确定性 IoU/rule_id 去重；冲突保留双方证据并标 needs_human，refuted finding 丢弃，低置信度 finding 降为 nit。
- build_report 在当前工作目录写 reports/<run_id>.json 与 .md；CLI review 另写 reports/review.json 与 review.md 别名，evals/... 相对路径在当前目录不存在时回退到包内。
- faults.csv 的 expected/actual 是确定性故障行为验收，不是真实 PR 评审指标；本阶段未生成或伪造真实 PR 指标。
- GROUP_CONFIGS 是五组实验唯一配置表；A 仅关闭主动摘要/裁剪而保留 token 硬限，B 开启预算，C 接受报告前追加两轮自查，D/Dprime 使用多角色。
- 内置 dataset.yaml 包含 12 条分层合成样例：9 条正例覆盖四类缺陷，3 条负例；label 均定位到新增行。默认数据集与三条 sample.yaml 都使用独立静态回放，回放不读取 labels；外部空数据集或缺失文件回退到三条 sample.yaml。所有内置样例输出标注「样例数据，非真实评测结果」，分层验收不代表真实 PR 统计显著性。
- runner 为每个 case/group 使用独立 trace 与 ContentStore；样例重跑会重置工具幂等 SQLite，但保留 sha256(messages+tools) LLM JSON 磁盘缓存。
- 七类指标展开为九个 float key；命中要求 file+category+闭区间 IoU>0.50，P95 使用 nearest-rank，零分母为 0.0。成本按 gpt-4o-mini 输入 $0.15/M、输出 $0.60/M 的显式假设计算。
- compute_metrics 只读 TraceEvent 与 labels；CLI 从同一 JSONL 最后 checkpoint 动态附加 findings、verdicts、stop_reason 和上下文峰值，不修改 TraceEvent/Config 契约，也不从报告文本算指标。
- MCP 服务是工具层适配器：一个进程固定一个 --role（默认 orchestrator），tools/list 只返回该角色可见工具，tools/call 复用 dispatch 的权限/校验/幂等/超时；run_tests 与 post_review_comment 仅在 --allow-write 下暴露，等价于循环中的 NEEDS_HUMAN 确认。
- MCP 实现 initialize、notifications/initialized、ping、tools/list、tools/call 与 JSON-RPC 标准错误码，支持 stdio 和 2024-11-05 风格 HTTP/SSE（GET /sse + POST /messages），未实现 Streamable HTTP、resources、prompts、sampling、logging。stdio 会话随进程存活；HTTP/SSE 每个连接有独立 session_id 与 RunState/Blackboard/ContentStore，数据位于 data_dir/sessions/<session_id>/，默认仅绑定 127.0.0.1，不自带远端认证或 TLS。
- SKILLS 化只提供技能清单与参数转交脚本，SKILL.md 的 frontmatter name 固定为 code-review-runtime；脚本通过 parents[3] 定位仓库根目录，因此技能目录必须与仓库保持 `skills/<name>/scripts/` 的相对结构，复制到外部技能目录时需保留该结构或已安装 review_runtime 包。
- A2A 实现 AgentCard、message/send、message/stream 与 tasks/get：Task id 为 sha256(messageId:group:diff)[:16]，status.state 由 stop_reason 映射（completed / needs_human→input-required / 其余→failed），评审异常收敛为 failed Task。任务在 data_dir/a2a-tasks/<task-id>.json 原子落盘，tasks/get 支持 historyLength，未知任务为 -32001、参数错误为 -32602；message/stream 产生真实 submitted→working→终态及完整 artifact-update，失败不伪造 artifact，AgentCard streaming=true、pushNotifications=false。不含 HTTP 传输与逐 token 推送。为复用报告渲染，report 模块的 `_markdown` 改名为公开的 `render_markdown`，行为不变。
- CI 工作流在 LLM_API_KEY 为空下只跑回放与沙箱 smoke，不产生真实模型调用与指标；test 矩阵运行全量测试，sandbox job 构建镜像并做真实容器 smoke，smoke job 的断言逻辑（九个 float 指标）已在本地用同一脚本对五组样例 trace 验证通过，tests/test_ci_workflow.py 守护工作流结构、镜像发布门禁与 fixture 路径。
- 远端为 https://github.com/lumikk3/review-runtime.git（公开），推送分支为 master；CI 触发条件为 master/main 的 push 与 pull_request。凭据由本机 Git Credential Manager 提供，仓库与令牌均未写入仓库文件，也未在命令中回显。
- 真实端点适配：Message 保留 assistant 的 `tool_calls` 与 tool 消息的 `tool_call_id`（可选字段，旧 trace 仍可加载），请求按 OpenAI 协议序列化；响应中的 `tool_calls: null` 归零处理；客户端读超时由 `LLM_TIMEOUT_S` 控制，默认 120s。LLM 报告解析失败不是工具调用，修复提示以 `user` 消息回传，避免无 `tool_call_id` 的 tool 消息被真实端点以 400 拒绝。上述适配均在真实调用中验证。
- 本地真实模型配置从仓库根的 `review_runtime.local.env` 读取（已被 `*.local.env` 忽略），只用于本机验证，不进入代码、日志或提交。
- 沙箱默认镜像为 review-runtime-sandbox:py312（python:3.12-slim + pytest 9.2.0），可用 REVIEW_DOCKER_IMAGE 覆盖；镜像缺 pytest 时返回 NOT_FOUND 而不是把导入错误当成测试失败。已实测：通过/失败用例的 passed 与退出码正确，容器内无外网、/sandbox 只读，generate_test 草稿经 ref_id 在容器内按预期失败。

## next_step
- 代码交付与多角色质量复验已完成；fix1 尚未推送，按「一个补丁一次提交」保留在本地。
- 剩余唯一实验缺口是真实数据集：需使用者提供 50 个真实 PR + 30 个注入缺陷的 diff 与人工标注，再跑五组成对实验、九项指标与 B vs A、C vs B、D vs B/C、D vs Dprime 的论证。规划书明确禁止 agent 抓取或编造标注，项目只负责加载、校验与计算。
- 真实模型运行需要本机 review_runtime.local.env 提供 LLM_API_KEY；该文件与运行产物均不入库。
