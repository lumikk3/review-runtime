# STATUS
current_phase: 2
phase_status: passed
last_verified_at: 2026-12-12T04:05:46+08:00

## completed
- phase0: scaffold + models + llm + trace + store (commit 4b2522f)
- phase1: context budget + tool dispatch + business tools (commit a1dc509)
- phase2: loop control + error recovery + fault matrix

## in_progress
- none

## known_issues
- none

## assumptions
- 自动客户端选择工厂命名为 create_client；LLM_API_KEY 为空或仅空白时默认回放内置 sample，其他 run_id 需要已有 JSONL trace。
- trace JSONL 使用 trace_event、llm_response、checkpoint 三类记录；SQLite 仅作索引，可通过 rebuild_index 从 JSONL 全量重建。
- 默认 trace 目录为 REVIEW_DATA_DIR/traces；内置 sample 在该目录不存在时从包内 fixture 读取。
- apply_budget 契约只返回消息列表；overflow 的 trace 与 stop_reason 由 Phase 2 状态机依据 OBSERVE 后的 budget_level 处理。
- 原始 diff 的 ref_id 保存在 Blackboard.decisions 的 original_diff_ref: 前缀项中，供 read_file_context、静态检查和 Verifier 回取。
- generate_test 与 run_tests 在 Phase 1 仅注册契约并返回未启用状态，不生成测试或调用 Docker。
- 规格自带 minimal.diff 的旧行数声明为 5，但实际包含 6 行旧文件内容；解析器保留其尾部上下文，不修改 fixture。
- 为不改变数据契约，循环的报告、待执行工具、最近错误、水位与恢复次数以带前缀的结构化字符串保存在 Blackboard.decisions，并随 checkpoint 恢复。
- run_id 使用 review-<sha256(diff)[:16]>；同一 trace 的终态再次运行直接返回已有结果，不重复调用 LLM。
- needs_human 仅作为暂停报告的结果值，RunState.stop_reason 保持空；再次调用 run_review 表示 CLI 已确认，只放行检查点中等待的那一个工具调用。
- Phase 2 主循环仅驱动 orchestrator；role_timeout 与 conflicting_verdicts 由故障 runner 注入并验证预期行为，多角色编排与冲突消解仍属 Phase 3。
- faults.csv 的 expected/actual 是确定性故障行为验收，不是真实 PR 评审指标。

## next_step
- phase3: 等待用户确认后实现 M5 多角色、共享黑板、汇总层与 CLI。
