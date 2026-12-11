# STATUS
current_phase: 0
phase_status: passed
last_verified_at: 2026-12-12T02:05:07+08:00

## completed
- phase0: scaffold + models + llm + trace + store

## in_progress
- none

## known_issues
- none

## assumptions
- 自动客户端选择工厂命名为 create_client；LLM_API_KEY 为空或仅空白时默认回放内置 sample，其他 run_id 需要已有 JSONL trace。
- trace JSONL 使用 trace_event、llm_response、checkpoint 三类记录；SQLite 仅作索引，可通过 rebuild_index 从 JSONL 全量重建。
- 默认 trace 目录为 REVIEW_DATA_DIR/traces；内置 sample 在该目录不存在时从包内 fixture 读取。

## next_step
- phase1: 等待用户确认后实现 M1 上下文预算与 M2 工具分发。
