# encode/httpx 评论时正例候选

`manifest.json` 记录 11 条由项目作者逐条人工确认的标签（confirmed_by_human，2026-12-18）。
后续新增 5 条核心正例，合并后的 10 条 core v2 与 8 条负例见
[`formal-v2`](../formal-v2/manifest.json)。

- 核心集：5 个 case / 5 条 bug+performance 标签；
- 风格集：6 个 case / 6 条 style 标签，单独统计；
- 1 条 `pr-153-frame-size` 因只是询问、不能证明缺陷而剔除；
- 两份 dataset 均通过 `label_audit --strict`，sha256 已冻结；
- category/severity 已由项目作者抽查确认。
