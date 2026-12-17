# 代码评审报告 review-c6a83b2e56727d03-b

- 实验组：B
- 停止原因：completed
- Finding 数：7
- 冲突数：2

## Findings

### major / bug / app/cart.py:14-16

- ID：`h00`
- 证据：first_item 删除了 `if not items: return None` 守卫，直接 `return items[0]`；原调用方依赖空车返回 None（原 docstring 明确承诺），现在 `first_item([])` 抛出 IndexError，属于静默行为回归，且覆盖该行为的测试 test_first_item_returns_none_when_empty 也被删除。
- 触发：删除空列表守卫后，对空列表调用 first_item 由返回 None 变为抛出 IndexError
- 建议：恢复 `if not items: return None` 守卫并保留原测试；若确实要改为抛异常，应在 docstring 中显式声明并同步迁移所有调用方。
- 置信度：0.90

### major / bug / app/cart.py:19-21

- ID：`h00`
- 证据：apply_coupon 由 `round(amount * (1 - percent), 2)`（折后价）改为 `round(amount * percent, 2)`（优惠金额），函数名与调用语义均未变更：apply_coupon(100, 0.1) 从 90.0 变为 10.0。所有仍按“折后价”契约调用的旧代码会静默拿到错误金额（差一个数量级），测试也被改成断言 10.0 从而掩盖了破坏。
- 触发：折后价公式被替换为 discount = amount * percent，返回值语义从最终价格变为优惠额
- 建议：若要保留折后价语义，恢复 `amount * (1 - percent)`；若确实要返回优惠额，应重命名为 coupon_discount/amount_off 并迁移所有调用方与测试。
- 置信度：0.90

### minor / bug / app/cart.py:9-11

- ID：`h00`
- 证据：新增 average 直接 `return total(prices) / len(prices)`，未处理空列表，`average([])` 抛出 ZeroDivisionError，与同文件中 first_item 原先对空输入的防御风格不一致。
- 触发：空列表传入 average 时 len(prices)==0 导致除零
- 建议：对空列表显式处理（返回 None 或抛带清晰信息的 ValueError），并补一条空输入测试。
- 置信度：0.85

### major / bug / app/coupon.py:5-6

- ID：`h01`
- 证据：parse_coupon 用 `int(code.split("-")[1]) / 100` 直接解析用户输入的优惠码：无 `-` 的 code 抛 IndexError（如 "SAVE"），非数字后缀抛 ValueError（如 "SAVE-XX"），且无任何长度/格式校验，异常信息对用户不友好。
- 触发：对非 SAVE-NN 格式的优惠码调用 parse_coupon 时 split/ int 解析失败抛出未捕获异常
- 建议：用正则匹配 ^[A-Z]+-(\d+)$ 并对不匹配的输入抛出带明确信息的 ValueError（或返回 None 由调用方处理）。
- 置信度：0.70

### major / bug / app/coupon.py:10-14

- ID：`h01`
- 证据：apply_codes 将多个优惠码的 rate 线性累加后直接 `amount * rate`，没有上限裁剪：两个 SAVE-60 叠加得到 rate=1.2，返回的优惠额超过原价（100 元返回 120），若调用方做 amount - discount 会得到负数金额。docstring“叠起来用”未说明上限约束。
- 触发：多个优惠码 rate 之和 > 1 时优惠金额超过商品原价，产生负的应付金额
- 建议：对累加后的 rate 做 `min(rate, 1)`（或产品定义的上限）裁剪，并补充叠加上限的测试用例。
- 置信度：0.75

### minor / bug / tests/test_cart.py:13-18

- ID：`h02`
- 证据：空列表返回 None 的回归测试被删除（test_first_item_returns_none_when_empty → test_first_item 只断言非空场景），同时 test_apply_coupon 断言从 90.0 改成 10.0，正好与实现的语义变更同步，使 h00 中的两处行为回归无法被测试捕获。
- 触发：测试断言随实现同步修改，原本覆盖空输入与折后价契约的断言消失
- 建议：保留空列表用例；对 apply_coupon 语义变更先确认契约再决定断言，避免用改断言的方式迁就实现。
- 置信度：0.60

### nit / style / app/coupon.py:14-14

- ID：`h01`
- 证据：文件末尾 `return round(amount * rate, 2)` 后缺少换行符（diff 标注 \ No newline at end of file），同样问题也存在于 app/cart.py 与 tests/test_cart.py。
- 触发：diff 中出现 "No newline at end of file" 标记
- 建议：在各文件末尾补一个换行符，符合 POSIX 文本文件约定，避免后续 diff 噪音。
- 置信度：0.95

## 待人工裁决

- `unknown`：needs_human
- `unknown`：needs_human

## 指标

- context_peak_tokens: 5210.0
- cumulative_tokens: 26053.0
- false_positive_intercepted: 0.0
- steps: 5.0
