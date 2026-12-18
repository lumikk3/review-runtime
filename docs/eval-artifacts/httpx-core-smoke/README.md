# httpx core smoke（300k）

5 条核心正例、D 组、单次、模型 `deepseek-v4.1-flash`。最终 5/5 完成；按新三层口径
recall 0.4、precision 0.107、line_accuracy 0.067。宽范围 finding 可以命中 recall，
但线定位仍不精确；且有未标注的真实问题。这是 smoke，不是 baseline/重复实验，
也不能当模型效果结论。
