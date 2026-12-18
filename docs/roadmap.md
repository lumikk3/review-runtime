# Roadmap

## 已完成（0.2.0）

- 运行时：状态机、上下文预算、错误恢复、幂等、trace/回放/审计。
- 多角色：三个审查者 + 独立 Verifier + D/Dprime 消融。
- 协议：MCP stdio/HTTP-SSE、A2A、SKILLS。
- 工程：ruff / mypy / coverage CI、Docker 沙箱、Dashboard、214 测试。
- 安全：写操作一次性确认、CI 禁用写、MCP token、日志脱敏、注入/伪造测试。
- 评测：one-shot baseline、重复运行、bootstrap CI、配对比较、价格配置、`completion_rate`，未完成运行不再污染质量均值。
- 数据：32 条注入缺陷 + 10 条安全负例（`review_runtime/evals/datasets/injected/`）。
- 报告评分：`scripts/score_report.py`，带 run_id 校验。
- 真实评测：手动触发的 `eval-live` workflow，结果写入 job summary 与 artifact。
- 材料：5 个 case study、10 类失败归因、横向对比、生产化/可观测设计。
- Demo：`scripts/demo.ps1` 一键回放 + Dashboard，三张截图与界面轮播。
- 回归：角色 prompt 契约测试、Demo 资产测试、真实报告评分测试。
- 聚合：冲突去重、Verifier 幂等、过滤去重后孤儿 verdict。
- 溯源：报告 `metadata`（model/prompt/git/diff/mode）；pilot 增加 `provenance.json` 与重生成脚本。
- 真实 pilot：第二次 live 运行 9 条 finding、5/7 命中；第一次 blocked 已保留为失败样本。
- 数据工具：PR 过滤抓取、HTML 回退、标签审计、标注协议与候选工作表；`--reviewed` 可按仓库抓人工行内 review 评论并导出线索。
- 候选数据：`reports/datasets/flask-12/` 8 条与 `reports/datasets/pytest-reviewed/` 3 条经人工确认为负例；审计通过。
- 真实负例评测：修复 diff 截断与 D 组预算后，旧预算下 D 完成率仅 3/24（Flask），pytest 0/9；8 条 D 单次最终完成，平均 98.7k token/PR，17 条 finding 中 11 条是 style/nit。详见案例 04。
- 真实正例源：筛选 `encode/httpx` 的 31 条 `merged + bug + comments` 候选，验证 8 条有 17 个行内 review thread；但线程全部 resolved，不能直接当最终 diff 标签。详见案例 05。
- 真实正例：按评论时 commit 重建 diff，原有 11 条完成人工确认后，新增 5 条核心标签并扩到 10 条；与 8 条 Flask 负例合并为 18 case 的 formal-v2 冻结集（sha256 `2035c118...`）。2026-12-18 已跑单次 baseline + D：36/36 完成，D recall 0.6 vs baseline 0.5，但配对区间跨 0；D precision 0.105 vs 0.375、负例静默 1/8 vs 4/8，token 是 8.64 倍。当前瓶颈是精度、误报与成本。详见案例 06 与 `docs/eval-artifacts/formal-v2-eval/manifest.json`。
- 精度消融：新增 Dprecision（style 分流 + 同区 security 合并 + test_auditor），同集单次跑完。17/18 完成；relative to D，precision +0.196 [0.049, 0.365]、FP -0.326 [-0.525, -0.147]、负例静默 +0.375 [0.125, 0.750]，但 recall +0.111 [-0.222, 0.444] 跨 0；relative to baseline，precision -0.046 [-0.241, 0.139]、line accuracy -0.167 [-0.389, 0.000]。style 从 30 降到 0，test_auditor 找到 `pr-1349-ipv6`；`pr-2535` 原始预算失败已用 40k 角色软上限在单 case 验证修复，完整重跑仍未做。详见案例 08 与 `docs/eval-artifacts/formal-v2-dprecision/manifest.json`。

## 下一步（建议 10 天）

| 优先级 | 事项 | 产出 |
|---|---|---|
| P0 | 同一 prompt 版本重跑 baseline + D，消除 Dprecision 与旧结果的版本差异 | 严格同条件配对差值 |
| P0 | 完整重跑 Dprecision 验证 40k test_auditor 软上限不伤召回 | 18/18 完成且成本可控 |
| P0 | Dprecision 重复至少 3 次 | 均值 + 95% CI + 完成率分布 |
| P0 | 30 条真实 PR 标注 | `reports/eval-real/evaluation.md` 真实结果表 |
| P0 | 注入数据集五组 + baseline 同批跑 3 次 | 均值 + 95% CI + 配对差值 |
| P0 | pilot 重复 3 次，统计 blocked / parse 失败率 | 不稳定的真实运行分布 |
| P1 | LangGraph 18 case 全量对比（实现与 n=1 pilot 已完成，还差全量跑批） | 同指标、同评分脚本的框架对比表 |
| P1 | 真实 run 的录屏（不是截图轮播） | README demo 区 |
| P1 | 第二人盲标与标注一致性检查 | 降低作者偏见 |
| P2 | memory / 团队规则检索 | 有 A/B 数据再上线 |
| P2 | 动态角色路由 | 用 A/B 证明成本/效果 |

## 暂不做

- 再增加新协议（MCP/A2A 已够，深度优先）。
- 为了“更像 Agent”而无限增加自主性。
- 没有评测支撑的 memory、自动改代码、自动合并。
- 多租户/鉴权/限流的生产化实现（先讲清缺口与方案）。

## 判断标准

- 没有真实数字，不把回放结果放到 README 的“结果”位置；
- 组间差异不显著就如实报告；
- 任何新能力先有评测口径，再谈上线。