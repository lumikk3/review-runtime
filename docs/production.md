# 生产化设计：从单机运行时到多租户服务

这份文档写“要生产化还差什么、怎么补”，不假装当前仓库已经是生产系统。

## 1. 当前能力与边界

| 维度 | 当前实现 | 生产缺口 |
|---|---|---|
| 执行模型 | 单进程 asyncio，本地线程 HTTP 服务 | 队列、worker 池、租约、背压 |
| 持久化 | JSONL trace + SQLite 索引 + 本地 ContentStore | 对象存储、Postgres、保留策略 |
| 并发 | 单机并发请求 | 多租户配额、限流、隔离 |
| 鉴权 | MCP 可选 Bearer token | OIDC、RBAC、租户级密钥 |
| 沙箱 | Docker 一次性容器，默认无网络只读 | 沙箱池、镜像治理、资源配额 |
| 观测 | Dashboard + JSONL | 指标、告警、SLO、集中日志 |
| 计费 | 按模型单价估算 | 租户预算、账单、成本分摊 |

## 2. 目标拓扑

```text
API Gateway / GitHub App / MCP client
        │
        ▼
  Ingress + auth + rate limit
        │
        ▼
  Job queue (SQS / Redis Streams)
        │  run_id + group + prompt_version + tenant_id
        ▼
  Worker pool (stateless, autoscaled)
        │
        ├── LLM provider (per-tenant key or pooled)
        ├── Sandbox pool (Docker/K8s Job)
        └── Object storage (trace/report/diff, SSE-KMS)
        │
        ▼
  Metadata DB (Postgres): runs, leases, findings index, cost
        │
        ▼
  Dashboard / alerts / audit export
```

原则：

- Worker 无状态；状态在 trace/对象存储与数据库。
- 队列消息带幂等键；重复投递不产生重复评审。
- 大对象（diff、trace、报告）进对象存储，数据库只存索引。
- 审计日志与业务日志分开存储、分开授权。

## 3. 并发与幂等

- **幂等键**：`sha256(tenant_id + run_id + group + prompt_version + diff_sha256)`。
- **租约**：worker 取任务时写 `lease_owner`、`lease_expires_at`；超时可重投，但有最大尝试次数。
- **去重**：同一幂等键已有 completed 结果时直接返回；`--resume` 只在显式请求时复用。
- **背压**：队列深度、每租户并发、LLM RPM/TPM 三层限流；超限返回 429，不做无限重试。
- **取消**：收到取消信号后停止新工具调用，写 `cancelled` 终态，保留已完成 trace。
- **隔离**：一个租户的 worker 不能读另一个租户的 ContentStore/存储桶路径。

## 4. 持久化与保留

| 数据 | 位置 | 保留 | 说明 |
|---|---|---|---|
| diff | 对象存储 | 30–90 天 | 可能含密钥，需加密与访问审计 |
| trace JSONL | 对象存储 | 90 天 / 合规要求 | 追加写，不可变 |
| report | 对象存储 + DB 索引 | 1 年 | 发布门禁证据 |
| audit | 独立存储/WORM | 1 年+ | 追责用，不可被业务修改 |
| SQLite 索引 | 迁移到 Postgres | 与 report 一致 | 只做查询加速，不是事实来源 |

- 删除按 `tenant_id` 级联，先删对象再删索引，失败可重试。
- 备份恢复演练要覆盖“trace 在、索引丢”和“索引在、对象丢”两种场景。

## 5. 多租户与鉴权

- **租户模型**：`tenant_id` 进入所有存储路径、数据库行、预算与密钥命名空间。
- **用户鉴权**：OIDC/OAuth2；GitHub App 用安装令牌，不把个人 token 写进配置。
- **服务鉴权**：MCP 使用 OAuth 2.1 或短期 Bearer；token 绑定租户与 scope。
- **权限**：`review:read`、`review:run`、`review:publish`、`admin:keys` 分离；发布评论必须单独授权。
- **密钥**：KMS/Secret Manager 托管；运行时只注入短期凭据；日志脱敏后再落盘。
- **审计**：谁在何时对哪个 run 执行了读/写/发布，单独记录，保留操作者身份。

## 6. 成本控制

- 每租户月度预算、每 run token 上限、每角色模型分级。
- 模型路由：简单任务用小模型，Verifier 可用独立模型；未知模型不借用其他模型价格。
- 缓存：同 diff + prompt_version + model 的响应可缓存；缓存命中要计入成本节省。
- 熔断：单租户成本异常时降级或暂停，不影响其他租户。
- 账单：按 run 记录 input/output token、模型、单价、成本；支持导出。

## 7. 部署与发布

- 容器镜像：应用镜像与沙箱镜像分开；沙箱镜像只读、无网络、非 root。
- 健康检查：`/api/health` 检查进程与存储依赖；readiness 与 liveness 分开。
- 迁移：数据库迁移向前兼容；prompt_version 变更必须可回滚。
- 灰度：按租户或百分比放量；对比 stop_reason、错误率、成本。
- 回滚：保留上一版镜像与 prompt；trace 格式只做向后兼容扩展。
- 灾备：对象存储跨区复制；队列与数据库有恢复演练。

## 8. 故障隔离

- LLM 供应商故障：切换备用 provider 或降级为 one-shot，并标记 `degraded`。
- 沙箱故障：不自动重试权限错误；写操作挂起等人工。
- 队列积压：扩容 worker；超过阈值拒绝新任务，返回可重试错误。
- 单 run 卡死：看门狗按 lease 超时终止，写 `stuck`/`timeout` 终态。
- 单租户异常：配额与熔断隔离，不影响其他租户。

## 9. 迁移顺序

1. 把 trace/report 写入对象存储，DB 只做索引；
2. 引入队列与 worker，CLI 仍可本地同步运行；
3. 加租户字段与鉴权，先单租户试点；
4. 加配额、成本与告警；
5. 最后接 GitHub App 与自动发布，保持写操作人工确认。

## 10. 非目标

- 不在当前阶段做完全自主改代码/合并；
- 不把 Dashboard 做成多租户 SaaS 控制台；
- 不承诺跨模型供应商的完全一致输出；
- 不用框架替代审计契约。

这些非目标写清楚，面试时才能回答“为什么没做”，而不是被追问到答不上来。