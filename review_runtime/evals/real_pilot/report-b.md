# 代码评审报告 review-c6a83b2e56727d03-b

- 实验组：B
- 停止原因：completed
- Finding 数：9
- 冲突数：0

## Findings

### blocker / bug / app/cart.py:19-21

- ID：`h00-1`
- 证据：apply_coupon 的实现从 `round(amount * (1 - percent), 2)` 改成 `round(amount * percent, 2)`，但新文档字符串仍写“0.1 表示优惠 10%”。按新实现，apply_coupon(100, 0.1) = 10.0，即用户只付 10 元而不是 90 元；percent=0.9 反而实付 90 元，折扣方向完全反了。所有调用方（结算、tests/test_cart.py 中断言 10.0 的用例）都会按错误的金额扣款。
- 触发：任意一次调用 apply_coupon(amount, percent)，例如 apply_coupon(100, 0.1) 返回 10.0；apply_coupon(100, 0.9) 返回 90.0。
- 建议：恢复 `return round(amount * (1 - percent), 2)`，并保留文档字符串语义；若确实要改成“优惠比例”，请同步改成 (1 - percent) 并更新所有调用方与测试断言。
- 置信度：0.95

### major / bug / app/cart.py:14-16

- ID：`h00-2`
- 证据：first_item 删除了 `if not items: return None` 空车保护，并把文档字符串从“空车返回 None”改成“取第一个商品”。现在 first_item([]) 抛 IndexError，破坏了原有对空购物车的契约，且 tests 中对应的 test_first_item_returns_none_when_empty 已被删除，回归无法被发现。
- 触发：first_item([]) 在空购物车结算路径上抛 IndexError: list index out of range。
- 建议：恢复空列表判断并返回 None（或显式抛出文档化的领域异常），同时恢复空列表测试用例。
- 置信度：0.93

### major / bug / app/cart.py:9-11

- ID：`h00-3`
- 证据：新增的 average 直接 `total(prices) / len(prices)`，未处理空序列：average([]) 抛 ZeroDivisionError（total 对空列表返回 0，len 为 0）。另外先经 total() 四舍五入到 2 位再相除，会引入额外舍入误差，例如 average([0.005, 0.005]) 的结果与 sum/len 不一致。
- 触发：average([]) → ZeroDivisionError: division by zero；或对含极小价格的数据集得到与直接求和平均不符的结果。
- 建议：先判空（返回 0.0 或抛明确的 ValueError），并改为 `round(sum(prices) / len(prices), 2)` 避免二次舍入。
- 置信度：0.90

### minor / security / app/cart.py:19-20

- ID：`h00-4`
- 证据：apply_coupon 同时删除了 `if percent < 0 or percent > 1: raise ValueError(...)` 入参校验。折扣值来自外部输入（优惠码、前端参数）时，负数 percent 会得到超过原价的金额，percent>1 会得到负数金额，可被用于构造异常订单或触发下游退款逻辑异常。
- 触发：apply_coupon(100, -0.5) → 返回 -50.0；apply_coupon(100, 2) → 返回 200.0，均无异常。
- 建议：保留对 percent 的范围校验并对不合法输入抛 ValueError（或显式 clamp 到 [0,1] 并记录告警）。
- 置信度：0.85

### major / bug / app/coupon.py:11-14

- ID：`h01-1`
- 证据：apply_codes 用 `rate = rate + parse_coupon(code)` 累加优惠比例，再 `amount * rate`，存在两个问题：(1) 没有码时 rate=0，apply_codes(100, []) 返回 0.0，相当于免单；(2) 累加无上限，SAVE-30 加 SAVE-20 得 rate=0.5，若叠加更多码 rate 可超过 1 使金额为负，且每次叠加是线性相加而不是对剩余金额逐级打折。
- 触发：apply_codes(100, []) → 0.0；apply_codes(100, ['SAVE-60', 'SAVE-60']) → -20.0。
- 建议：按 (1 - rate) 计算折后价并对 rate 做 min(rate, <=1) 约束或改为逐级 `amount *= (1 - rate)`；codes 为空时应返回原价 amount。
- 置信度：0.88

### minor / bug / app/coupon.py:4-6

- ID：`h01-2`
- 证据：parse_coupon 对输入格式没有任何校验，直接 `int(code.split("-")[1]) / 100`：不含 '-' 的码（如 "SAVE"）抛 IndexError，'SAVE-ABC' 抛 ValueError，'SAVE-200' 得到 2.0 从而把整单金额放大。优惠码来自用户输入，属于典型的边界未处理。
- 触发：parse_coupon('SAVE') → IndexError；parse_coupon('SAVE-XYZ') → ValueError；parse_coupon('SAVE-200') → 2.0。
- 建议：用正则或显式 split 校验格式，捕获异常并抛出统一的 ValueError('invalid coupon code')，同时限制数值范围 0 < pct <= 100。
- 置信度：0.87

### nit / style / app/coupon.py:5-5

- ID：`h01-3`
- 证据：parse_coupon 的文档字符串写成 `""""SAVE-20" -> 0.2"""`，开头是四个引号，虽然 Python 能解析（内容为 "SAVE-20" -> 0.2），但可读性差且易被后续编辑破坏。
- 触发：静态阅读/格式化工具处理该 docstring 时出现四连引号的歧义写法。
- 建议：改为使用单引号包裹：'SAVE-20' -> 0.2，或写成普通注释。
- 置信度：0.70

### major / bug / tests/test_cart.py:17-18

- ID：`h02-1`
- 证据：test_apply_coupon 的断言从 `apply_coupon(100, 0.1) == 90.0` 改成了 `== 10.0`，把 app/cart.py 中折扣方向反转的实现固化成了“预期行为”，使 blocker 级回归无法被测试捕获；同时测试名仍叫 apply_coupon，与文档字符串“0.1 表示优惠 10%”矛盾。
- 触发：CI 运行 tests/test_cart.py 时该用例对错误实现（返回 10.0）通过，掩盖真实金额缺陷。
- 建议：改回 `assert apply_coupon(100, 0.1) == 90.0`，并补充负数、>1 边界用例。
- 置信度：0.90

### minor / style / tests/test_cart.py:13-14

- ID：`h02-2`
- 证据：本次改动删除了 test_first_item_returns_none_when_empty（唯一的空购物车用例），新增的 test_first_item 仅覆盖单元素列表；average 与 app/coupon.py 的 apply_codes/parse_coupon 均无空输入、非法输入用例，空列表 IndexError / ZeroDivisionError 和空 codes 免单问题都处于无覆盖状态。
- 触发：CI 全绿但 first_item([])、average([])、apply_codes(100, []) 三条异常路径均未被任何测试执行。
- 建议：恢复空购物车断言（返回 None 或抛预期异常），并为 average([])、apply_codes(amount, [])、parse_coupon('SAVE') 增加参数化异常用例。
- 置信度：0.80


## 指标

- context_peak_tokens: 4782.0
- cumulative_tokens: 16700.0
- false_positive_intercepted: 0.0
- steps: 3.0
