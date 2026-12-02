# PyKnora 代码协作规范

> 目标：在不限制个人发挥的前提下，让四人并行开发尽量少产生冲突。
> 原则少而硬；细则（模块内部怎么写）见 [DEVELOPMENT.md](DEVELOPMENT.md)。

## 1. 组织方式

- **D（组长）总负责**：主干合并人、共享文件维护人、CI 与验收把关。
- **不按人分模块**。小组一次共同开发一个功能/模块，做哪个由小组商定。
- 一个模块内的分工按层认领（契约+接口 / 业务 / 数据 / 测试），见 DEVELOPMENT.md §3。
- **同一个文件，同一时间只归一个人**。要改别人正在改的文件，先在群里协调。

## 2. 分支与合并

1. **短分支，小 PR**：从 `main` 拉 `feat/<模块>-<事项>` 或 `fix/...`，一两天内合回。
   **不再使用长命名的个人分支**（wang/li/Shen 这类）——分支活得越久，冲突越大。
2. **提交前**：`make format && make lint && make test` 全绿再提 PR。
3. **合并**：由组长串行执行。PR 作者在合并前先 `git rebase main` 解决自己分支上的冲突，
   冲突在最小的分支上解，不在主干上解。
4. **每天至少与主干同步一次**：`git fetch origin && git rebase origin/main`，
   哪怕功能没写完——同步越频繁，冲突越小。
5. PR 描述按模板填（做了什么 / 怎么验证 / 影响面）。

## 3. 哪些文件容易冲突、怎么处理

| 文件 | 归属 | 规则 |
| --- | --- | --- |
| `modules/<m>/**` | 当前模块内认领该层的人 | 随便改 |
| `contracts/<模块>.py` | 生产方模块（本期该模块的接口层认领者） | 变更需 @ 调用方评审；优先只增字段 |
| `shared/**` | 组长 | 需要新增能力提 issue/PR 说明动机，组长合入 |
| `app/**`、`migrations/env.py` | 组长 | 基本不再需要改（路由/表自动发现） |
| `pyproject.toml`、`uv.lock` | 组长 | 加依赖提 PR 说明用途；**`uv.lock` 冲突一律 `git checkout --theirs uv.lock && uv lock` 重新生成，禁止手工合并**；本机配了镜像源时 `uv run` 可能把 `uv.lock` 的源地址整体改写成镜像 URL——那是本机环境产物，**不要提交**（提交前 `git checkout -- uv.lock` 恢复，或用 `uv run --frozen`） |
| `ruff.toml`、`pytest.ini`、`.importlinter`、`.gitignore`、`.gitattributes` | 组长 | 不接受功能性 PR |
| `devtools/**` | 组长（测试支撑） | 本期验证层成员可改，改前在 PR 里说明 |
| `docs/**` | 全员 | 各写各的文件；`DEVELOPMENT`/`COLLABORATION` 由组长维护 |

守不住这一条的教训都在 git 历史里：`pyproject.toml` 的合并丢过 A 的依赖和三段工具配置，
`contracts/ports.py` 四个人各写各的，`docs/Day01` 冲突过两次。

## 4. 接口怎么统一（渐进式）

现状：`contracts/` 里的定义来自不同成员，尚不一致；`devtools/compat/` 里有一份按
《01》《02》整理的镜像。**不搞一次性大对齐**，改为按模块渐进：

1. 本期开发某模块时，对齐会上以
   [统一接口契约](contracts/01-统一接口契约.md)和
   [字段规范](contracts/02-统一数据与字段规范.md)为蓝本，
   把该模块的 `contracts/<模块>.py` 定稿（这几份文档是唯一蓝本，修改也走 PR）。
2. 该模块定稿后：
   - 把 `devtools/compat/loader.py` 的 `ADOPTED_REAL_MODULES` 加上该模块名
     （devtools 从此用真实契约）；
   - 删除 `devtools/compat/` 里对应的镜像类型；
   - 相关 Fake 与测试同步校准。
3. 全部模块统一后，删除整个 compat 层。

## 5. 提交与验收

- **commit message**：`<类型>(<模块>): <说明>`，如 `feat(identity): 会话过期与 CSRF 轮换`、
  `fix(retrieval): 稳定键覆盖写入幂等`、`chore(deps): 增加 trafilatura`。
- **每个 PR 必须有测试**：新功能带正反用例；修 bug 带复现用例。
- **CI 是底线**：lint（含结构护栏 import-linter）+ 测试全绿才可合并。
  模块互不 import、依赖方向单向，这两条是结构红线，不接受"临时例外"。
- **验收证据**：阶段性功能在 `integration-tests/scenarios/<场景>/` 落场景用例，
  运行命令写进场景 README。

## 6. 冲突处理三条铁律

1. **小步快合**：功能做完一小块就合，别攒。
2. **冲突在分支上解**：先 rebase 主干，解在自己的 PR 里；主干上永远不做冲突解决。
3. **结构性冲突找组长**：涉及契约、表结构、目录布局的分歧不私下各写一版——
   开对齐会定一个版本，写进契约文件。

## 7. 个人工作目录

智能体的 PLAN/DESIGN/日志等个人文件一律放在 git 忽略的本地目录（例如各自机器上的
`.git/info/exclude`），**不写进 `.gitignore`**，避免这个共享文件反复冲突。
