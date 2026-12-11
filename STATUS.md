# STATUS
current_phase: 3
phase_status: passed
last_verified_at: 2026-12-12T05:05:50+08:00

## completed
- phase0: scaffold + models + llm + trace + store (commit 4b2522f)
- phase1: context budget + tool dispatch + business tools (commit a1dc509)
- phase2: loop control + error recovery + fault matrix (commit 77e3047)
- phase3: M5 roles + shared blackboard + aggregation + CLI

## in_progress
- none

## known_issues
- none

## assumptions
- 自动客户端选择工厂命名为 create_client；LLM_API_KEY 为空或仅空白时使用 ReplayClient；内置 sample 与 minimal.diff 的 A/D 组 run_id 有包内回放，其他 run_id 需要已有 JSONL trace。
- trace JSONL 使用 trace_event、llm_response、checkpoint 三类记录；SQLite 仅作索引，可通过 rebuild_index 从 JSONL 全量重建。
- 默认 trace 目录为 REVIEW_DATA_DIR/traces；该目录不存在目标文件时，统一从包内 evals/fixtures/trace_<run_id>.jsonl 查找回放。
- apply_budget 契约只返回消息列表；overflow 的 trace 与 stop_reason 由 Phase 2 状态机依据 OBSERVE 后的 budget_level 处理。
- 原始 diff 的 ref_id 保存在 Blackboard.decisions 的 original_diff_ref: 前缀项中，供 read_file_context、静态检查和 Verifier 回取。
- generate_test 与 run_tests 在 Phase 1 仅注册契约并返回未启用状态，不生成测试或调用 Docker。
- 规格自带 minimal.diff 的旧行数声明为 5，但实际包含 6 行旧文件内容；解析器保留其尾部上下文，不修改 fixture。
- 为不改变数据契约，循环的报告、待执行工具、最近错误、水位、恢复次数和角色 Fact 以带前缀的结构化字符串保存在 Blackboard.decisions，并随 checkpoint 恢复。
- run_id 使用 review-<sha256(diff)[:16]>，非 A 组追加小写 group 后缀以隔离 trace；同一 trace 的终态再次运行直接返回已有结果，不重复调用 LLM。
- needs_human 用于工具暂停与冲突报告；工具暂停时 RunState.stop_reason 保持空，再次调用 run_review 表示 CLI 已确认，只放行检查点中等待的那一个工具调用。
- D 组由 orchestrator 解析 diff，三视角通过 asyncio.gather + Semaphore(3) 并行，Verifier 仅接收 Finding、原始 diff 和 verifier.md；真实 API 客户端的 Verifier 模型读取 LLM_MODEL_VERIFIER。
- 汇总层使用确定性 IoU/rule_id 去重；冲突保留双方证据并标 needs_human，refuted finding 丢弃，低置信度 finding 降为 nit。
- build_report 在当前工作目录写 reports/<run_id>.json 与 .md；CLI 的 evals/... 相对路径在当前目录不存在时回退到包内。
- faults.csv 的 expected/actual 是确定性故障行为验收，不是真实 PR 评审指标；本阶段未生成或伪造真实 PR 指标。

## next_step
- phase4: 等待用户确认后实现实验 runner、数据集模板与七项指标。
