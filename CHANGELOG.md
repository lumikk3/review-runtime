# Changelog

## [Unreleased]

### Added

- Dprecision 精度消融组：style 输出过滤、同区 security/bug 重复合并、test_auditor 测试审查角色，并加入对应聚合与工具权限测试。
- formal-v2 真实 PR 单次 baseline + D 结果、误差分析与 Dprecision 结果；可提交索引在 `docs/eval-artifacts/`。
- 三层命中口径：recall 覆盖至少一半 label 行，precision 只要求同文件、同类别、行重叠，line_accuracy 仍要求完整落入。
- `benchmarks/langgraph_multi_role.py` 与 `[comparison]` 可选依赖：LangGraph 三路角色实现和 `pr-153` 单 case pilot。
- `scripts/demo_real.py`：从本地真实评测报告或仓库自带 `examples/real-pr-run/` 启动 Dashboard，优先展示 test_auditor 命中的 Dprecision case。
- Dashboard 识别 `traces/eval-*/` 下的评测 trace、`Dprecision` group、报告 metadata 中的 `live` 溯源。
- test_auditor 增加 40k token 软上限；`config_for_group()` 统一 CLI、runner、evaluate 的组配置。
- CI 的测试与质量任务安装 `[comparison]`，LangGraph 图集成测试不再在干净环境跳过。

### Changed

- `GROUP_CONFIGS` 从 5 组扩为 6 组（Dprecision 需显式加入）；六组回放为 72 条 trace；测试数 214。
- 指标测试与文档同步到新口径，`PROMPT_VERSION` 递增至 `2026-12-18-r1`。

### Known issues

- `pr-2535` 原始 Dprecision 运行在 300k 预算下失败；40k test_auditor 软上限后单 case 以 243,976 token 完成，但完整 Dprecision 尚未重跑。
- baseline/D 与 Dprecision 的 prompt 版本不同，严格消融仍需同版本重跑。
- LangGraph 只有单 case pilot，18 case 全量约需 2.1 小时，尚未跑。

## [0.2.0] - 2026-12-17

### Added

- `scripts/evaluate.py` / `review_runtime.evals.evaluate`：one-shot baseline、重复运行、bootstrap 95% CI、配对比较、结果表。
- `review_runtime/evals/pricing.py` + `pricing.yaml`：按模型显式配置单价，未知模型不借用其他价格。
- `scripts/fetch_prs.py`：PR 行数/文档/lock/二进制过滤、PR 元数据、HTML 回退与标注工作表。
- `scripts/label_audit.py`：标签行号、重复、负例、过宽跨度审计，输出 dataset sha256。
- `docs/labeling.md`：真实 PR 标注保姆级教程与冻结流程。
- 真实/注入缺陷数据集模板与评测协议 `docs/eval.md`。
- 写操作一次性确认令牌 `--confirm <TOKEN>`；`REVIEW_DISABLE_WRITES=1` 供 CI 硬禁用。
- MCP HTTP/SSE 可选 Bearer token（`--token` / `REVIEW_MCP_TOKEN`）。
- 日志递归脱敏；prompt injection、角色伪造、MCP 访问控制回归测试。
- ruff / mypy / pytest-cov 配置与 CI 质量门禁；覆盖率阈值 80%。
- GitHub Action CI 中的评测入口 smoke。
- `docs/design.md`、`docs/security.md`、`docs/roadmap.md`、`docs/devlog.md`、`README.en.md`。
- MIT LICENSE、包元数据、console entry points。
- 32 条注入缺陷 + 10 条安全负例数据集，生成脚本与标签行号校验测试。
- `scripts/score_report.py`：对报告 JSON + 人工标签直接评分，校验 run_id 与 diff/group 的配对。
- `review_runtime/evals/real_pilot/`：playground 真实 B 组报告、diff、人工标签与限制说明。
- `.github/workflows/eval-live.yml`：手动触发的真实模型评测，缺少 key 时拒绝运行。
- `docs/comparison.md`、`benchmarks/naive_review.py`：框架能力对比与 87 行 one-shot 下界。
- `docs/case-studies/`（3 例）、`docs/failure-analysis.md`（10 类）、`docs/production.md`、`docs/observability.md`。
- `scripts/demo.ps1` 一键回放 Demo、Dashboard `?run=&tab=&view=` 深链、3 张截图与界面轮播。
- 角色 prompt 契约测试、Demo 资产测试。
- 报告 `metadata`（model / prompt_version / git_sha / diff_sha256 / evaluation_mode），不进入模型可见 schema。
- `scripts/regenerate_pilot.py`：只接受 live 报告，缺 key 或回放时拒绝覆盖 pilot；现有 pilot 增加 `provenance.json`。
- 报告层修复：冲突按归一化内容去重；`verify_finding` 对同一 finding 返回首次 verdict；过滤去重后残留的孤儿 verdict。
- 真实 pilot 重跑：`deepseek-v4.1-flash`，第一次 blocked、第二次 9 条 finding / 5/7 个标签命中；失败尝试与 live 元数据均已入库。

### Changed

- `build_report` 改为纯函数；报告落盘走显式 `write_report(report, output_dir)`，不再写当前工作目录。
- CLI 移除无效的 `--dry-run`，改为 `--confirm`；文档与工作流同步。
- 多角色/Verifier 回放与角色测试适配新确认流程。
- Dashboard 只保留包内静态资源，删除 `docs/console` 重复副本与 1.9MB 生成数据。
- 指标成本改由 pricing 配置驱动；TraceEvent 增加可选终态快照字段，指标读取更类型安全。
- `STATUS.md` 移至 `docs/devlog.md`；`docs/real-dataset-plan.md` 改为 `docs/roadmap.md`。

### Fixed

- Windows 下 MCP / CLI / skill 子进程输出编码导致的测试失败。
- MCP HTTP 未认证时的访问控制缺口。
- 指标对缺失终态字段的 `hasattr` 误判。
- ruff 全量清零、mypy 全量清零。

## [0.1.0] - 2026-12-12

- 初始版本：状态机、上下文预算、工具分发、错误恢复、多角色、Trace/回放、五组实验、Docker 沙箱、MCP、SKILLS、A2A、GitHub Action。