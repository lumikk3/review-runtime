# 团队接入：PR 自动评审（GitHub Actions）

这份文档解决一件事：**别人给你提 PR 时，review-runtime 自动跑一遍，把 major 及以上的问题直接写成 PR 里的行内评论。**

不替代 CI，不阻断合并，只是在你人工看代码前，先把「一眼看不出来的 bug」标出来。

---

## 一、它插在哪一步

```
开发者本地改代码 → commit → push → 开 PR
                                    ↓
                     GitHub Actions 收到 pull_request 事件
                                    ↓
                 ① 取 base...head 的 diff，落成 pr.diff
                 ② 预检：有 key 吗？diff 多大？（不满足就跳过，不报错）
                 ③ 跑评审：cli review → reports/review.json
                 ④ 发布：python -m review_runtime.publish → PR 评论
                                    ↓
                       PR 页面出现一条 review + 若干行内评论
                                    ↓
                        人来看，决定改不改、合不合
```

关键点：**机器自己取 diff**，不需要谁手动导出。你要做的只有配置一次。

工作流会给评审进程设置 `REVIEW_DISABLE_WRITES=1`：`run_tests` / `post_review_comment` 这类写工具在评审循环内一律拒绝，评论由后面的独立 `publish` 步骤发布。这样即使模型被 diff 注入诱导，也无法在评审阶段执行写操作。

---

## 二、五分钟接入

### 第 1 步：确认工作流文件在仓库里

文件已经写好，路径固定：

```
.github/workflows/review.yml
```

不需要改。想改触发条件时再动它。

### 第 2 步：配一个模型 key（唯一必填项）

GitHub 仓库页面 → **Settings** → 左侧 **Secrets and variables** → **Actions** → **New repository secret**

| 名称 | 值 | 必填 |
| --- | --- | --- |
| `LLM_API_KEY` | 你的模型 key（OpenAI 兼容接口） | 是 |

没有这个 secret，工作流会**直接跳过**并在日志里写「没有配置 LLM_API_KEY」，不会报错、不会发空评论。

### 第 3 步（可选）：调参数

同一页面的 **Variables** 标签，加仓库变量即可，不用改代码：

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `LLM_MODEL` | `gpt-4o-mini` | 用哪个模型 |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | 换厂商时填 |
| `REVIEW_GROUP` | `B` | 用哪套评测配置（B 是单审查者，最省；D 是多审查者 + 验证，最准但贵 3 倍） |
| `MAX_DIFF_LINES` | `800` | diff 超过这个行数就跳过（大 PR 评审质量差、成本高） |
| `MIN_SEVERITY` | `major` | 只评论这个级别及以上（`nit`/`minor`/`major`/`blocker`） |

### 第 4 步：确认 Actions 有写评论的权限

仓库 **Settings** → **Actions** → **General** → **Workflow permissions**

选 **Read and write permissions**，保存。

> 工作流文件里已经声明了 `permissions: pull-requests: write`，但有些组织策略会强制只读，那种情况下必须在这里放开，否则第 4 步的评论会拿到 403。

### 第 5 步：开个 PR 试试

随便改一行业务代码，push 到新分支，在 GitHub 上开 PR。

在 PR 页面下方的 checks 里会看到 **review** 这个 job。跑完（通常 1～3 分钟）后，PR 的 **Conversation** 会出现一条 review，**Files changed** 里对应行会出现行内评论。

---

## 三、先在本机验证，不碰 GitHub

接入前想确认输出长什么样，本地两条命令就够，**不需要 token、不会发任何请求**。

### 1. 造一个 diff

手工写也行，从 git 取也行：

```powershell
# 方式 A：和已提交版本比
git diff HEAD > pr.diff

# 方式 B：和远端主干比（更接近 PR 的真实 diff）
git fetch origin master
git diff origin/master...HEAD > pr.diff
```

### 2. 跑评审，拿报告

```powershell
cd E:\项目一
py -3.12 -m review_runtime.cli review --diff pr.diff --group B
```

产出：

```
reports/review.json      完整报告（findings / verdicts / metrics）
reports/review.md        给人看的版本
```

> 一定用 `py -3.12`。默认 `python` 是 3.13，没装 pydantic，跑不起来。

### 3. 预览将要发出的评论

```powershell
py -3.12 -m review_runtime.publish --report reports/review.json --repo owner/name --pr 1 --dry-run
```

`--dry-run` 只打印 JSON，里面 `payload.comments` 就是将来会贴到 PR 上的每一条评论原文。觉得措辞或过滤规则不合适，改参数再预览，满意了再上 GitHub。

---

## 四、真的发一条评论（本地手动，可选）

工作流里已经自动做了这件事；这里写的是手动发，用来排错。

### 1. 建 token

GitHub → **Settings**（个人）→ **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**

- Repository access：只选目标仓库
- Permissions → **Pull requests**：**Read and write**

### 2. 设环境变量并发

```powershell
$env:GITHUB_TOKEN = "github_pat_xxx"
py -3.12 -m review_runtime.publish --report reports/review.json --repo lumikk3/review-runtime --pr 12
```

成功时输出里有 `"published": true` 和 `"html_url"`，点开就是那条评论。

---

## 五、评论长什么样

真实输出（D 组跑 `app/items.py` 那条 finding）：

> **major · bug** `app/items.py:3`
>
> **证据**
>
> ```
> return values[0]
> ```
>
> **触发**：items 为空时 values 也是空列表，索引越界
>
> **建议**：保留空列表保护并返回 None
>
> <sub>review-runtime · group D · confidence 0.97 · finding `537b40b59366fd9b`</sub>

review 的总览 body 会写清：跑了哪组、为什么停、发了几条、过滤掉几条、以及「不阻断合并，请人工复核」。

### 发什么、不发什么

- 只发 **diff 新增行**上的评论（GitHub 本身也只接受这种）。落不到新增行的 finding 会被跳过，不会硬塞。
- 默认只发 `major` 和 `blocker`。`minor`/`nit` 默认吞掉（统计里会记数）。
- 同一 `文件 + 行号` 只发一条，保留最严重的那条。
- 最多 20 条，按严重度排序取前 20，超出的记在统计里。

这三层过滤是刻意的：**一个 PR 上贴 40 条小毛病，团队第二天就会把这个 bot 关掉。**

---

## 六、出问题怎么查

| 现象 | 原因 | 怎么办 |
| --- | --- | --- |
| job 显示 skipped | 没配 `LLM_API_KEY`，或 diff 为空/超 `MAX_DIFF_LINES` | 看该 job 的日志，预检步骤会写明原因 |
| 422 | 评论行号不在这条 PR 的 diff 新增行里，或 PR 已关闭 | 正常保护，换一条落得住的 finding 或直接跳过；不要绕过 |
| 401 / 403 | token 没有 `pull-requests: write`；或来自 fork 的 PR 拿到的是只读 token | 改 Workflow permissions；fork PR 已在 job 级 `if` 排除 |
| 404 | `--repo` 或 `--pr` 写错 | 检查仓库全名和 PR 编号 |
| 429 / 5xx | GitHub 限流或抖动 | 已内置退避重试（1s、2s 两次），仍失败才报错 |
| 评论贴在错的代码上 | diff 用的不是 PR 的三点 diff | 用 `git diff origin/<base>...HEAD`，注意是三个点 |
| 一条评论都没有 | 这组配置没发现 major 以上问题，属正常 | 看 artifact 里的 `reports/`，确认是「真没发现」还是「被过滤」 |

每次运行都会把 `reports/` 和 `traces/` 作为 artifact 上传，保留 7 天。`traces/` 里是完整决策链，排错和复盘都靠它。

---

## 七、降噪与成本

- **只想先看效果**：`MIN_SEVERITY` 保持 `major`，`REVIEW_GROUP=B`（单审查者，最省）。
- **想更准**：`REVIEW_GROUP=D`（三审查者 + 验证），token 和耗时大约 3 倍。
- **评论太多**：把 `MIN_SEVERITY` 提到 `blocker`，或把 `MAX_DIFF_LINES` 调低。
- **暂时停用**：删掉 `LLM_API_KEY` secret 即可，工作流会自动跳过，不用改代码。
- **彻底关掉**：删 `.github/workflows/review.yml`。

成本量级参考（单样例实测）：B 组约 1 万 token，D 组约 1.7 万 token。按小 PR 估，一天几十个 PR 也在可控范围。

---

## 八、放到真实团队里

**谁来做**：一个人配一次 secret，全仓库生效。不需要每个人装东西。

**门禁策略**：**不要设成 required check**。它是 advisory——只提醒，不拦人。理由很实在：这个项目自己的 recall 是 0.67，会漏，也会误报；设成门禁会把「机器没看懂」变成「你合不了代码」。

**什么时候别开**：

- 大重构 PR（diff 几千行）——已经用 `MAX_DIFF_LINES` 挡住。
- fork 贡献者多的开源仓库——拿不到写权限，只能跳过；想支持就得换成 `pull_request_target` + 严格的代码执行隔离，那是另一套安全设计。
- 强合规要求的仓库——模型会把代码片段发到外部 API，先过安全评审。

**和 CI 的分工**：

| | CI（测试） | review-runtime |
| --- | --- | --- |
| 查什么 | 你**想到并写成断言**的东西 | 你没写测试的地方 |
| 判定 | 通过 / 不通过，硬门禁 | 有建议，人来定 |
| 失败含义 | 代码错了 | 可能错了，需要人看 |

一句话：CI 守底线，它帮你补视野。

---

## 九、面试怎么讲这段（三句话）

1. 「我把它接成了 GitHub Actions 的一个 job，PR 打开或更新时自动取 `base...head` 的 diff 跑评审，再把 major 以上的 finding 回写成行内评论。」
2. 「接入层做了三层降噪：只发 diff 新增行、按严重度阈值过滤、同位置去重并限 20 条——因为评审 bot 的真实敌人是噪音，不是漏报。」
3. 「它是 advisory 不是 gate。自己的 recall 只有 0.67，设成 required check 就会把误报变成阻塞，团队一周内必然关掉它。」

---

## 十、改了哪些代码

| 文件 | 作用 |
| --- | --- |
| `review_runtime/publish/github.py` | 评论规划（过滤/去重/限流）+ payload 构造 + HTTP 发布 + CLI |
| `review_runtime/publish/__init__.py` | 对外导出 |
| `review_runtime/publish/__main__.py` | `python -m review_runtime.publish` 入口 |
| `review_runtime/tools/publish.py` | `post_review_comment` 的 `dry_run=False` 分支接上真实发布 |
| `.github/workflows/review.yml` | PR 触发的工作流 |
| `tests/test_publish_github.py` | 19 个单测，传输层可注入，全程离线 |

只用了标准库 `urllib`，没有新增依赖。

---

## 十一、练手：用玩具仓库跑一遍

不想动自己的真项目，就用这个：

- 仓库：`https://github.com/lumikk3/review-runtime-playground`（私有）
- `main` 是干净版本，`feature/discount` 分支上埋了 5 个坑

干净版本一共 3 个函数、21 行，全读完不用一分钟：

```python
def total(prices):          # 加总
def first_item(items):      # 取第一个，空车返回 None
def apply_coupon(amount, percent):   # 0.1 表示立减 10%
```

PR 里改了什么：

| 位置 | 埋的坑 |
| --- | --- |
| `app/cart.py:11` | 新增 `average()`，但没判空，空列表直接除零 |
| `app/cart.py:16` | `first_item()` 删了空判断，空车 `items[0]` 越界 |
| `app/cart.py:21` | `apply_coupon` 把「立减 10%」写成「只收 10%」，顺带删了 0~1 校验 |
| `app/coupon.py:6` | `split("-")[1]` 不校验格式，`"SAVE20"` 直接 IndexError |
| `app/coupon.py:14` | 折扣线性相加且不封顶，三个 40% 的码叠成 120% |

测试也一起改成了只覆盖 happy path（而且把 `apply_coupon(100, 0.1)` 断言成 `10.0`），所以 **CI 会全绿**——正是「测试过了，但代码有问题」的场景。

三步跑起来：

1. 仓库 Settings → Secrets and variables → Actions → New repository secret，名字填 `LLM_API_KEY`。
2. 打开 `https://github.com/lumikk3/review-runtime-playground/compare/main...feature/discount`，点 **Create pull request**。
3. 等 2～4 分钟，PR 的 Conversation 出总览、Files changed 出行内评论。

想看更便宜的跑法，把 `.github/workflows/review.yml` 里的 `REVIEW_GROUP: D` 改成 `B`（单审查者，token 约为 D 的三分之一，但漏报会多一些）。