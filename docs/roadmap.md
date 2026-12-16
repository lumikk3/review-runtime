# Roadmap

## 已完成（0.2.0）

- 运行时：状态机、上下文预算、错误恢复、幂等、trace/回放/审计。
- 多角色：三个审查者 + 独立 Verifier + D/Dprime 消融。
- 协议：MCP stdio/HTTP-SSE、A2A、SKILLS。
- 工程：ruff / mypy / coverage CI、Docker 沙箱、Dashboard、151+ 测试。
- 安全：写操作一次性确认、CI 禁用写、MCP token、日志脱敏、注入/伪造测试。
- 评测：one-shot baseline、重复运行、bootstrap CI、配对比较、价格配置、真实/注入数据模板与抓取脚本。

## 下一步（建议 10 天）

| 优先级 | 事项 | 产出 |
|---|---|---|
| P0 | 30 条注入缺陷 + 30 条真实 PR 标注 | `reports/eval-real/evaluation.md` 真实结果表 |
| P0 | 五组 + baseline 同批跑 3 次 | 均值 + 95% CI + 配对差值 |
| P0 | 3 个 case study（成功/误报/恢复） | `docs/case-studies/` + trace 链接 |
| P1 | 真实 run 的 Dashboard 截图/录屏 | README demo 区 |
| P1 | prompt 版本化 + 回归集 | `prompts/v1` 或 role frontmatter version |
| P1 | 失败分析 10 例归类 | 对应到代码模块的修复清单 |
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