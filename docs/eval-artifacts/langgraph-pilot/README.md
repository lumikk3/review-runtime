# LangGraph 多角色 pilot

这是 `benchmarks/langgraph_multi_role.py` 在 formal-v2 的 `pr-153` 上跑出的单 case pilot，
不是 18 case 的汇总结果。

- 模型：`deepseek-v4.1-flash`
- LangGraph：`1.3.4`，`StateGraph` 三路角色 → 确定性合并
- 规模：1 case，1 次重复
- 限制：没有工具、上下文预算、独立 Verifier、写操作门禁；复用本项目的角色 prompt 与去重

| group | findings | valid | recall | precision | tokens |
|---|---:|---:|---:|---:|---:|
| one-shot baseline | 3 | 0 | 0.000 | 0.000 | 21,833 |
| D 多角色 + Verifier | 6 | 1 | 1.000 | 0.167 | 222,241 |
| Dprecision | 2 | 1 | 1.000 | 0.500 | 234,722 |
| LangGraph 三路角色 | 8 | 1 | 1.000 | 0.125 | 41,006 |

LangGraph 用 41k token 找回了标签（`httpx/dispatch/http2.py:165`），但 8 条 finding 中只有
1 条命中，另外 7 条是误报；Dprecision 只输出 2 条，其中 1 条命中。这个 pilot 说明：
图编排能把角色跑起来，但不会自动带来精度、预算控制和 Verifier 证据。

为什么只有 1 个 case：每个 case 需要 3 次长输出调用，实测单 case wall time 约 424 秒；
并发 3 路时出现过角色超时，最终用 `--concurrency 1` 串行跑通。按此估算，18 case 全量约
2.1 小时，本次没有启动。

复现：

```powershell
python -m pip install -e ".[comparison]"
$env:LLM_API_KEY = "..."
python benchmarks/langgraph_multi_role.py `
  --dataset reports/datasets/formal-v2/dataset.yaml `
  --out reports/eval-langgraph-multi-role `
  --reference reports/eval-formal-v2-baseline-d/evaluation.json `
  --concurrency 1
```

上面的命令默认跑全量 18 case；只跑 pilot 时加 `--limit 1`。结果会写 `results.json`、
`results.md` 与逐 case 报告。
详细分析见 [案例 09](../../case-studies/09-langgraph-pilot.md)。