# 案例 07：formal-v2 的 D 误差分析

## 1. 目的与范围

分析对象是 formal-v2 单次 baseline + D 结果（36/36 完成）。目标不是改标签或换口径，而是回答：

1. D 的 51 条误报分别来自哪里；
2. 4 个漏检标签为什么漏；
3. 去掉 style 后，D 是否仍然更差；
4. 哪些 finding 可能是“真实但未标注”，不能叫幻觉。

分类规则：同文件、同类别、行重叠算有效；覆盖至少一半 label 行算 recall 命中。类别不同
即使行号重合，也按 precision 误报计，但单独列为 `wrong category`，因为它和完全无关的
误报不是一回事。

## 2. D 的误差分解

D 共 57 条 finding：正例 38 条、负例 19 条。

| 分类 | 数量 | 占 D 总 finding | 说明 |
|---|---:|---:|---|
| 命中标签 | 6 | 10.5% | 4 条与 baseline 重合，另加 `pr-153`、`pr-2423` |
| 行重叠但类别不同 | 9 | 15.8% | 同一行/区域，category 与 label 不一致 |
| 同文件但无行重叠 | 11 | 19.3% | 同一文件的其他区域，定位偏离 |
| 其他文件 | 12 | 21.1% | 审查了与标签无关的文件 |
| 负例 finding | 19 | 33.3% | 8 条零标签负例上的输出 |

51 条非命中 finding 的占比：负例 37.3%、其他文件 23.5%、同文件无重叠 21.6%、
类别不一致 17.6%。

### 2.1 类别不一致

9 条行重叠但类别不同：

| 模型类别 → 标签类别 | 数量 | 例子 |
|---|---:|---|
| security → bug | 4 | `pr-1469`、`pr-2535`、`pr-3045`、`pr-3697` |
| style → bug | 4 | `pr-1469`、`pr-2535`、`pr-3882`、`pr-3769` |
| bug → performance | 1 | `pr-2423` |

这说明 D 的多个角色会围绕同一行给出不同类别的判断。它不是“没看到代码”，而是
类别归因与标签体系不一致。部分属于分类歧义（端口默认值既可说 bug 也可说安全），
但当前指标按标签类别计分，因此仍算未命中。

### 2.2 style 占比

D 的 57 条 finding 中有 **30 条 style**：正例 19 条、负例 11 条。它们全部是非命中。
baseline 只有 4 条 style。D 的 style 角色把大量格式、注释、命名建议带进了核心 bug/performance 评测。

### 2.3 去掉 style 后的诊断口径

这只是诊断，不替换主指标：

| group | 非 style findings | 有效 | case 均值 precision | 负例静默 |
|---|---:|---:|---:|---:|
| baseline | 15 | 5 | 0.625 | 5/8 |
| D | 27 | 6 | 0.317 | 3/8 |

即使把 style 全部排除，D 的精度仍低于 baseline，负例静默仍更差。style 是显著噪音源，
但不是 D 精度退化的唯一原因。

## 3. 四个漏检标签

| case | 标签 | D 附近的输出 | 漏检原因 |
|---|---|---|---|
| `pr-1349-test-param-http` | `tests/models/test_url.py:302` bug/minor | 5 条 finding 全在 `httpx/_models.py` | 没有审查测试文件；模型去看了 URL 实现 |
| `pr-1349-test-param-ipv6` | `tests/models/test_url.py:304` bug/minor | 3 条 finding 全在 `httpx/_models.py` | 同上，文件选择偏差 |
| `pr-2535-netrc-empty-password` | `httpx/_auth.py:158` bug/minor | style/nit 154-162、security/minor 153-163 | 行覆盖了，但类别不是 bug |
| `pr-3697-zstd-truncated-second-frame` | `httpx/_decoders.py:204` bug/minor | security/nit 201-205；bug/major 193-195 | 类别不一致，或行号差 9 行未覆盖 |

其中 `pr-1349` 的两条不是“看不懂”，而是 **没有看测试文件**；`pr-2535` 和 `pr-3697`
是“看到了同一区域，但 category/行号没对上”。

## 4. 命中并不等于定位准确

D 的 6 条命中里，多数是宽范围覆盖：

- `pr-153`：finding 160-165 覆盖标签 165；
- `pr-2423`：finding 270-288 覆盖标签 276；
- `pr-3882`：finding 134-150 覆盖标签 145；
- `pr-3769`：finding 1270-1275 覆盖标签 1275；
- `pr-3045`：finding 283 精确命中；
- `pr-1469`：finding 90 行号精确，但 `minor` vs 标签 `major`。

这解释了 D 的 line_accuracy 只有 0.049：recall 命中依赖宽范围覆盖，行定位并不精确。

## 5. 哪些不是幻觉

以下 finding 看起来是真实但未标注的问题，不能一律叫误报：

- `pr-153` `http2.py:118-120`：window update 等待没有 timeout；
- `pr-153` `http2.py:113-125`：循环切片造成 O(n²) 复制；
- `pr-2423` `_decoders.py:282-294`：`splitlines()` 丢弃行终止符，可能改变 `LineDecoder` 语义；
- `pr-1349` `_models.py:200-202`：`lstrip("[")` / `rstrip("]")` 会剥掉所有括号字符。

这些说明 formal-v2 的 10 条标签仍然稀疏。精度数字应理解为“与当前标签集的重合度”，
不是“模型所有非标签输出都是错误”。

负例里的 style 输出（docstring 空行、CI 配置注释、`CHANGES.rst` 措辞）更像是范围外的
格式建议：不一定错，但对一个 bug/security reviewer 来说是噪音。

## 6. 根因与改进行动

按影响排序：

1. **style 输出没有与核心审查分离**  
   30/57 是 style，负例 11/19 也是 style。先做产品层分流：核心模式默认不输出 style，
   或把 style 放到单独报告/单项开关；不要靠改标签解决。
2. **类别漂移**  
   9 条同区域 finding 的类别与标签不一致，security/style 角色尤其明显。Verifier 增加
   category 一致性检查：同一行已有 bug 证据时，security/style 需要更强的独立证据，
   否则降级或合并。
3. **测试文件盲区**  
   `pr-1349` 两条标签都在 tests，D 完全没看测试文件。增加 test-quality 角色，或在
   多角色任务里显式把测试文件分配给一个角色。
4. **定位偏移**  
   同文件无重叠 11 条、其他文件 12 条。要求 finding 锚定新增行；Verifier 对不在新增行
   的 finding 直接降级，而不是让宽范围 finding 靠覆盖标签拿 recall。
5. **负例高置信门槛**  
   19 条负例 finding 中 11 条 style、8 条非 style。对零标签 PR，先要求静态检查或明确
   证据再输出；不要用简单 confidence 阈值刷分，阈值需要单独预注册并报告。

## 7. 下一步实验

先做一个**只改运行时、不改标签**的 D 精度消融：

- D + style 分流 + category 一致性检查；
- 同一 formal-v2、同一模型、同一 prompt 版本；
- 指标保持三层口径不变；
- 跑单次 D，和当前 D、baseline 做同 case 配对；
- 如果 precision/负例静默改善且 recall 不降，再跑重复实验和 Dprime。

不要在看到结果后回头改标签，也不要把 style 从主指标里静默删掉。style 只能作为诊断
口径单独报告。

## 8. 这个分析不能证明什么

- 不能证明 D 的架构必然更差；它只说明当前配置下的输出选择和类别归因有问题；
- 不能证明 51 条都是错误；其中有些可能是真实但未标注的问题；
- 不能替代重复实验；当前仍是单次、单模型、单 prompt；
- 不能把非 style 诊断口径当成新的主指标。