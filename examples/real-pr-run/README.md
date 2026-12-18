# 真实 PR Demo artifact

这是一条可直接用于 Dashboard Demo 的真实模型运行，不是回放：

- run_id：`review-67e9f9e16aa24965-dprecision`
- 数据：formal-v2 的 `pr-1349` IPv6 测试参数化 case（`encode/httpx` 公开 PR）
- 模型：`deepseek-v4.1-flash`
- prompt：`2026-12-18-r1`
- 组别：`Dprecision`
- 结果：4 条 finding、26 步、`completed`
- 命中：`tests/models/test_url.py:299-307 bug/minor`
- 非命中：同文件 308-313 以及 `httpx/_models.py` 的两条；这是单 case 演示，不是效果结论

报告和 trace 来自本地真实评测，已检查不包含 API key、Bearer token 或运行环境凭据。
它用于让新克隆仓库也能演示 `live` 运行；统计结论仍以 formal-v2 的 artifact 为准。

启动：

```powershell
python scripts/demo_real.py
```

Dashboard 应显示 `Dprecision`、`真实模型运行`、test_auditor 角色和 4 条 finding。