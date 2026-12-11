# STATUS
current_phase: 1
phase_status: passed
last_verified_at: 2026-12-12T02:37:04+08:00

## completed
- phase0: scaffold + models + llm + trace + store (commit 4b2522f)
- phase1: context budget + tool dispatch + business tools

## in_progress
- none

## known_issues
- none

## assumptions
- 自动客户端选择工厂命名为 create_client；LLM_API_KEY 为空或仅空白时默认回放内置 sample，其他 run_id 需要已有 JSONL trace。
- trace JSONL 使用 trace_event、llm_response、checkpoint 三类记录；SQLite 仅作索引，可通过 rebuild_index 从 JSONL 全量重建。
- 默认 trace 目录为 REVIEW_DATA_DIR/traces；内置 sample 在该目录不存在时从包内 fixture 读取。
- apply_budget 契约只返回消息列表；overflow 的 trace 与 stop_reason 将由 Phase 2 状态机依据 budget_level 处理。
- 原始 diff 的 ref_id 保存在 Blackboard.decisions 的 original_diff_ref: 前缀项中，供 read_file_context、静态检查和 Verifier 回取。
- generate_test 与 run_tests 在 Phase 1 仅注册契约并返回未启用状态，不生成测试或调用 Docker。
- 规格自带 minimal.diff 的旧行数声明为 5，但实际包含 6 行旧文件内容；解析器保留其尾部上下文，不修改 fixture。

## next_step
- phase2: 等待用户确认后实现 M3 循环控制与 M4 错误恢复。
