# 案例 03：真实 PR 负例评测先暴露了运行时问题

## 数据集

两套公开、已合并 PR，都经人工确认没有需要报告的问题，因此只适合测误报，
不能用来算召回率：

| 数据集 | case 数 | 来源 | dataset sha256 |
|---|---:|---|---|
| `reports/datasets/flask-12/` | 8 | pallets/flask | `cf1a7c540000a90b526cd0ce27fb6849715b31bae1076d373804ae342e4ae2a2` |
| `reports/datasets/pytest-reviewed/` | 3 | pytest-dev/pytest | `6ee7b025d9bf4a3a50a42f4148dd27d6db81ce8aae99dc40226c381ab9893a2e` |

两套都通过 `label_audit --strict`。它们不是“真实正例”，也没有被用来改标签刷分。

## 第一次运行：解析失败

先跑 baseline + D 各 3 次。结果发现 D 在部分 PR 上返回 `DIFF_UNPARSABLE`。
检查 trace 后确认：模型在 `parse_diff` 工具参数里复述 diff 时被输出上限截断，
最后一个 hunk 少了几行上下文，不是 diff 文件本身有问题。

修复（commit `4cb9763`）：运行时预先保存原始 diff，`parse_diff` 优先读取它，
模型传参只作为兜底。修复前 `pr-5844` 三次都失败，修复后同一条 case 可以解析。

## 第二次运行：D 组预算耗尽

修复解析后，用 D 组各跑 3 次：

- Flask 8 条：24 次里只有 3 次 `completed`，21 次 `budget_exceeded`；
- pytest 3 条：9 次全部 `budget_exceeded`。

检查 checkpoint：旧的 32k token / 8 步对单角色够用，但 D 要跑三个审查者
加 Verifier，真实 PR 上通常要 27k–51k token、10–13 步。D 组不是“偶尔慢”，
是预算设计不适合多角色。

修复（commit `97d21b0`）：D/Dprime 单独使用 160k token / 40 步，A/B/C 保持默认。
单条 `pr-5899` smoke 在 25 步、123k token 下完成，说明提高预算后能收敛，
但成本约为单角色的 4 倍。

## 修复后的 3 条 D 组小样本

在提高预算后，选 3 条代表 PR 各跑 1 次（`pr-6176`、`pr-5899`、`pr-5795`）：

| case | stop | token | p95 延迟 | findings | 严重度分布 |
|---|---|---:|---:|---:|---|
| pr-6176 | completed | 151,441 | 26.2 s | 2 | style minor 1、style nit 1 |
| pr-5899 | completed | 97,580 | 18.7 s | 6 | bug major 1、bug minor 1、bug nit 1、style minor 3 |
| pr-5795 | completed | 118,863 | 110.8 s | 4 | security major 1、bug nit 1、style nit 2 |

- 完成率 3/3，没有 `stuck` 或 `budget_exceeded`；
- 平均 122.6k token/PR，最慢一次 110.8 秒；
- 12 条 finding 全部被 Verifier 标为 `confirmed`，但标签仍是负例，所以按标签口径是
  12/12 “误报”。

这 12 条不能都叫幻觉：8 条是 style/nit，2 条 major 需要人工判断
（`pr-5795` 的 `github.ref_name` 未加引号、`pr-5899` 的 `should_ignore_error`
兼容性）。这说明“干净 PR = 零 finding”这个负例口径过严；要么把可接受的
style/minor 明确排除，要么把这类真实建议补进标签，不能事后二选一。

## 有效观察

- 旧预算下 D 的 3 次完成运行（Flask `pr-6133`、`pr-6013` 相关 trial）没有 finding；
- 未完成的运行在 `pr-5899`、`pr-5795`、`pr-5799` 上产生过 style/nit；
  这些运行被预算截断，不能算最终报告质量；
- 提高预算后的 `pr-5899` 完成报告有 6 条 finding：3 条 style minor、
  1 条 bug major、1 条 bug minor、1 条 bug nit。bug major 指向
  `should_ignore_error: None = None` 的兼容性，是否成立仍需人工判断；
- B 组在 `pr-6176` 完成过一次，报告 4 条 finding，全部是 style/nit，
  例如函数内 `import warnings`、类型注解不一致；之后观察到过一个 4.4GB 的
  Python 进程，但单条 D 复现是 127MB，同一 B case 连跑 3 次是 121MB，
  没有随 trial 增长，不能归因到 runtime。工具结果仍加了 32k 字符的
  token 化窗口上限，避免超大输出把编码缓冲区撑爆。

## 这组数据能说明什么

1. 不能写“真实 PR 误报率 37.5%”这类数字。产生 finding 的运行大多没有完成，
   把半成品当最终报告会误导。
2. 能写“多角色 D 在旧预算下完成率 3/24，单角色/预算修复是必要的”。
   这是可复现的工程结论。
3. 干净 PR 上的 style/nit 不能直接叫幻觉。评测口径要区分
   `bug/security/performance` 与 `style/nit`，否则会把可读性建议算成误报。
4. 真实正例标签仍然缺失。负例只能测误报，不能测召回。

## 下一步

- 3 条小样本已完成：3/3 completed，平均 122.6k token/PR；下一步再决定是否扩到 8 条和重复 3 次；
- 4.4GB 内存进程未复现（单条 120–127MB），保留工具结果上限与外部监控，不把它写成 runtime 泄漏；
- 评测指标增加 `completion_rate`，并把未完成运行从质量均值中排除；
- 需要真实召回率时，继续找人工确认的正例，或明确使用注入缺陷集，不能混报。