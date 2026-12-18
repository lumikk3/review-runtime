# 案例 09：LangGraph 多角色 pilot，编排能跑但不等于评审精度

## 1. 目的

横向对比不能只有能力矩阵。这个案例交付一个可运行的 LangGraph 多角色实现，先用一个真实
case 验证：**框架的图编排能否把三个角色跑起来，以及它是否自动带来精度或成本优势。**

实现：[`benchmarks/langgraph_multi_role.py`](../../benchmarks/langgraph_multi_role.py)
（LangGraph `1.3.4`）。

- `START` 分叉到 `bug_hunter`、`security_auditor`、`style_perf_auditor` 三个异步节点；
- 三个节点复用本项目的角色 prompt，并追加“没有工具、只输出 JSON”的契约；
- 汇聚节点调用本项目确定性去重 `resolve_conflicts`；
- 没有工具、上下文预算、独立 Verifier、写操作门禁。

因此这是**框架原生近似实现**，不是等价实现。它比较的是“只换编排层”能拿到什么，而不是
“把运行时所有能力搬进 LangGraph”后的结果。

## 2. 运行配置

- 数据集：formal-v2 的 `pr-153-redundant-write`；
- 标签：`httpx/dispatch/http2.py:165 performance/minor`；
- 模型：`deepseek-v4.1-flash`，prompt `2026-12-18-r1`；
- 规模：1 case，1 次重复；
- 并发：先用 3 路并发，`bug_hunter` 连续超时；改为 `--concurrency 1` 串行后跑通；
- 实测单 case wall time 424 秒，token 41,006。

## 3. 结果

| group | findings | valid | recall | precision | tokens |
|---|---:|---:|---:|---:|---:|
| one-shot baseline | 3 | 0 | 0.000 | 0.000 | 21,833 |
| D 多角色 + Verifier | 6 | 1 | 1.000 | 0.167 | 222,241 |
| Dprecision | 2 | 1 | 1.000 | 0.500 | 234,722 |
| LangGraph 三路角色 | 8 | 1 | 1.000 | 0.125 | 41,006 |

LangGraph 的 8 条 finding 中：

- `style_perf_auditor` 5 条，其中 1 条 164-165 行覆盖标签；
- `bug_hunter` 3 条，命中同一区域的性能/超时问题但没有标签要求的完整行覆盖；
- `security_auditor` 0 条；
- 7 条误报，最终没有 Verifier 过滤。

它用比 D/Dprecision 少得多的 token 找回了这条标签，但精度只有 0.125。Dprecision 只输出
2 条 finding，precision 0.5。两者不是等价对比：LangGraph 版没有工具、预算和 Verifier，
Dprecision 有；但结果至少说明：**图编排本身不会自动提高精度。**

## 4. 这个 pilot 证明什么

1. LangGraph 的 `StateGraph` 可以承载三角色 fan-out / merge，和本项目运行时对接没有
   结构性障碍；
2. 同一模型、同一 case 上，框架版能拿到标签，但输出的误报更多；
3. token 更低不是“更高效”的同义词：它跳过了工具取证、Verifier 和预算控制，成本被转移
   到了输出质量和人工复核；
4. 3 路并发长输出会触发模型超时，串行才稳定；这说明“多 agent 并行”在真实 API 上还受
   延迟/限流约束，框架不会自动解决。

## 5. 为什么没有跑 18 case

单 case 3 次角色调用实测 424 秒；18 case 按同样延迟约 2.1 小时，而且期间可能遇到超时和
重试。这个 session 先交付可运行实现和单 case pilot，不把 1 个 case 的数字包装成 18 case
的统计结论。全量命令已经写进 artifact README，后续可以在后台补跑。

## 6. 边界

- n=1，不能报告均值、置信区间或“框架更好/更差”；
- LangGraph 版没有工具、预算、Verifier、写门禁，和 D/Dprecision 不是等价对比；
- baseline/D 使用 prompt `2026-12-17-r1`，LangGraph 使用 `2026-12-18-r1`；
- 角色 prompt 复用本项目文件，不是独立实现；
- 单 case 的 token 低，不代表全量成本低；模型延迟和超时才是当前主要瓶颈；
- 不能拿这个 pilot 替代重复实验，也不能据此说 LangGraph 不适合生产。

## 7. 下一步

优先级：

1. 用 `--limit` 先跑 3–5 个覆盖成功/失败/负例的 case，确认稳定性和失败率；
2. 再跑 18 case 全量，报告完成率、token、case wall time 和配对差值；
3. 如果要做“等价对比”，在 LangGraph 中补工具节点、上下文预算和独立 Verifier，而不是
   只增加角色节点；
4. 全量结果出来前，文档只写“实现已落地 + n=1 pilot”，不写“框架不如自研”。

原始结果：`reports/eval-langgraph-smoke/`（本地，未入库）。
可提交索引：`docs/eval-artifacts/langgraph-pilot/manifest.json`。