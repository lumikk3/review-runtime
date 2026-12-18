# encode/httpx 评论时正例候选

`manifest.json` 记录已做助手语义复核的候选标签（confirmed_by_assistant），不是正式人工金标准。

- 核心集：5 个 case / 5 条 bug+performance 标签；
- 风格集：6 个 case / 6 条 style 标签，单独统计；
- 1 条 `pr-153-frame-size` 因只是询问、不能证明缺陷而剔除；
- 两份 dataset 均通过 `label_audit --strict`；尚未跑模型；
- 正式冻结前仍建议人工抽查，尤其是 category/severity。
