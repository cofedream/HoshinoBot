# 插件共享游戏登录会话

- **Status**: implemented & released（pcr-account v0.3.0，2026-12-25；v0.3.1 热修已发布）
- **Issue tracker**: HoshinoBot 本地 Markdown tracker（`.scratch/shared-login-session/`）
- **代码分支**: pcr-account、autopcr、kanna_connection_redive_2 各自 `feat/shared-login-session`
- **领域文档**: pcr-account 集成分支的 `GLOSSARY.md`、`docs/adr/0001-share-game-session-state.md`、`docs/adr/0003-shared-session-scope.md`、`docs/adr/0004-relogin-on-lost-session.md`
- **术语**: 全文使用上述 GLOSSARY 的 **登录凭据**、**游戏登录会话**、**共享登录会话**、**顶号**、**每日重置**、**会话丢失**、**发布**、**采用**、**强制重登**。

## 问题陈述

出刀监控（kanna 的长驻客户端）和 autopcr 会同时使用同一个**游戏角色**。autopcr 清日常时用自己的本地客户端重新登录，拿到新的**游戏登录会话**，游戏服随即作废 kanna 手里的旧会话，监控报“当前账号被顶号”并退出。每日重置也会让 kanna 的旧客户端失效，被现有逻辑当作**顶号**退出。

账号凭据已经通过 pcr-account 共享，但**游戏登录会话**没有共享。另外，玩家自己在游戏里登录时，自动重登会把玩家踢下线，需要区分**顶号**与**每日重置**，并避免非必要的自动重登。autopcr 的定时任务仍必须在到点时继续工作：**共享登录会话**有效就复用，**会话丢失**就重登；但定时任务一旦开始执行，中途检测到**会话丢失**就停止，不能一边执行一边反复重登。

## 方案

在 pcr-account 的 `AccountService` 实例内维护**共享登录会话**，以**游戏角色**和服务器为键，保存游戏会话头、`viewer_id`、`expires_at`、`invalidated` 以及每个会话的串行锁。各插件保留自己的客户端和登录/过码流程：请求前**采用**共享会话，响应后**发布**更新；登录时在锁内“检查 + 登录 + 发布”。

- kanna 与 autopcr 共用同一个**共享登录会话**；autopcr 清日常时若共享会话有效，直接复用，不再重复登录，因此不会顶掉出刀/竞技场监控。
- autopcr 到点的定时任务在启动时检查共享会话：有效则复用；**会话丢失**（包括被玩家**顶号**失效）则重新登录并执行；任务开始后中途检测到**会话丢失**立即停止任务，不再继续重登。
- kanna 出刀监控与竞技场监控跨**每日重置**时惰性恢复：下一次需要会话时重新获取或**采用**共享会话并继续；被**顶号**时仍退出，且不会自动重新挂起。
- **顶号**导致的**共享登录会话**失效，会让 autopcr 的非定时自动重试和后台请求快速失败，不自动重登，也不新增暂停/恢复状态；显式动作（监控启动、绑定、用户手动重登、手动网页动作）仍可**强制重登**。若**共享登录会话**不存在（首次/进程重启）或只是**每日重置**后过期，则按原流程登录。
- 网络错误不标记失效、不重登。进程重启后内存共享会话丢失，下一次需要会话时按原流程登录。

## 用户故事

1. 作为出刀监控的使用者，我希望 autopcr 在出刀监控运行期间执行清日常时复用共享会话，不要重新登录把监控顶掉，这样监控能持续运行。
2. 作为出刀监控的使用者，我希望 autopcr 必须登录时发布它的新会话，让 kanna 已持有的客户端下一次请求自动采用新会话，监控不被打断。
3. 作为出刀监控的使用者，我希望监控跨过每日 5:00 重置后自动恢复，而不是被当作被顶号退出。
4. 作为竞技场监控的使用者，我希望竞技场监控也有同样的每日重置恢复行为。
5. 作为玩家，我希望自己登录游戏后，机器人不会在非必要的情况下自动重登把我踢下线；kanna 监控应按被顶号退出并提示。
6. 作为玩家，我希望 autopcr 的普通后台自动重试在会话已被我顶号后快速失败，而不是反复尝试登录。
7. 作为 autopcr 使用者，我希望网页端手动执行日常/单项等动作在会话丢失时仍能按原流程登录并运行，并且仍使用 autopcr 自己的验证码通道。
8. 作为 autopcr 使用者，我希望我配置的到点定时任务在会话丢失（包括玩家顶号失效）时仍能重登并执行，不因为共享会话而丢失定时行为。
9. 作为 autopcr 使用者，我希望定时任务在共享会话仍然有效时直接复用，不重复登录、不额外触发验证码。
10. 作为家中有多个 QQ 绑定同一游戏角色的用户，我希望这些绑定共用同一份共享会话，而不是每个 QQ 各自登录。
11. 作为 kanna 与 autopcr 的并发使用者，我希望两个插件同时访问同一游戏角色时请求和登录串行，不会交错改写会话头。
12. 作为出刀/竞技场监控的使用者，我希望监控被玩家顶号退出后不会自动重新挂起，需要我重新发指令才会重新开启。
13. 作为玩家，我希望发生网络错误时机器人不会误判为被顶号、不会因此自动重登。
14. 作为部署者，我希望进程重启后不依赖磁盘上的旧会话，下一次需要时按正常流程重新登录。
15. 作为 pcr-account 的使用者，我希望单独创建的 `AccountService` 实例不会和其他实例共享会话；只有通过进程级单例的各插件共享同一份。
16. 作为 pcr-query/台服/旧 autopcr 本地账号的使用者，我希望这些未纳入范围的客户端行为保持不变。
17. 作为 support_query 的使用者，我希望后台 BOX 刷新继续绝不主动登录，只在共享会话有效时读取；没有有效会话就跳过。
18. 作为 autopcr 使用者，我希望定时任务开始后如果中途检测到**会话丢失**就停止任务，而不是在任务执行中反复重新登录。
19. 作为维护者，我希望共享会话、锁、失效与重登规则有测试覆盖，并有术语表与 ADR 说明为什么这样设计。
20. 作为维护者，我希望三个仓库的改动在统一命名的集成分支上可审查、可回滚，并且没有把无关的未提交改动混进来。

## 实现决策

- 共享会话状态与串行锁由 pcr-account 提供；pcr-account、autopcr 和 kanna 各自保留自己的客户端对象与登录实现。登录与过码仍使用发起登录的插件原有通道，不统一验证码流程。
- 共享会话以**游戏角色**与服务器为键；`viewer_id` 尚不可知时使用临时键，登录得到 `viewer_id` 后合并到正式键。同一**游戏角色**被多个 QQ 绑定时共用一份。
- 共享的状态包括游戏服会话头（`SID` 头值、`REQUEST-ID`、`DEVICE-ID`、`APP-VER`、`MANIFEST-VER`、`RES-KEY`）、`viewer_id`、`expires_at`、`invalidated`。每日重置时间沿用 `LoadIndex` 的 `daily_reset_time`。
- 每个共享会话有一把锁；请求在锁内“采用当前会话 → 发送 → 把响应中的新头发布回共享会话”，登录在锁内“检查 → 登录 → 发布”。锁必须支持同一个登录任务内的嵌套请求，避免客户端在登录序列中自锁；不同客户端不得交错改写会话头。
- 共享会话由 `AccountService` 实例持有；进程级单例被各插件共用，独立创建的实例互相隔离。
- pcr-account 提供通用共享会话接口，使外部客户端（autopcr 自己的协议客户端）也能取得共享会话、在锁内采用/发布，并为外部登录流程提供“取得登录权 → 检查 → 发布”的能力，而不依赖 `BCRClient` 类型。
- 客户端接入：
  - pcr-account 的客户端缓存与查询路径在共享会话有效时直接创建/复用 `BCRClient` 并采用共享会话，不执行完整登录；登录成功后发布，后续响应继续回写。
  - autopcr 的会话管理器在共享会话有效时跳过完整的 B 站/SDK 登录，但仍执行填充 `datamgr` 所需的初始化请求；请求层在每个请求中采用/回写；没有共享会话时按原流程登录并发布。
  - kanna 的长驻监控在下一次需要会话时通过 pcr-account 的查询路径重新获取/采用共享会话并替换客户端；`live_session` 等只读判断读取共享会话状态。
- 重登规则：
  - 共享会话有效：任何一方都直接复用，不重新登录。
  - 会话不存在、进程重启、每日重置后过期：按原流程登录是安全的；kanna 长驻监控惰性恢复，autopcr 定时任务按原流程登录后执行。
  - 顶号（会话失效响应 201 / 4 / 6002 或“回到标题界面”，或探活失败且未到每日重置）：共享会话标记 `invalidated`。kanna 长驻监控退出；autopcr 非定时、非显式的自动请求和重试快速失败、不登出再登录；不新增“暂停账号/通知用户”状态。
  - 显式动作（监控启动 `is_force=True`、绑定、用户手动重登、autopcr 手动网页动作）可以在启动时**强制重登**并发布会话。
  - autopcr 到点定时任务在启动时若共享会话因顶号失效，允许重新登录并执行；任务启动后中途检测到**会话丢失**（含**顶号**）则停止任务，不继续重登；手动网页动作同样只在启动时补登录，中途检测到**会话丢失**停止。
  - 网络错误不标记失效、不重登。
  - 每日重置到点后旧会话失效，重新登录是安全的；已在顶号时退出的 kanna 监控不会自动复活。
- autopcr 用现有 `cron_run` 标记识别到点定时任务；手动网页动作由网页请求上下文标记为显式。未关联 pcr-account 的旧 autopcr 账号保持原行为。
- support_query 的后台刷新保持“不主动登录”，只读取共享会话；其他前台查询通过 pcr-account 查询路径自然共享会话。
- 范围只包括 B服/渠道服、已关联 pcr-account 的账号；台服、pcr-query 单账号客户端和旧 autopcr 账号不参与。共享会话只存在于进程内，不落盘、不支持多进程。
- 代码改动分布在 pcr-account、autopcr、kanna_connection_redive_2 三个仓库；各仓库使用同名集成分支 `feat/shared-login-session`，并按工单使用独立 worktree/分支实现后合并到各集成分支。HoshinoBot 的本地 Markdown tracker 保存这份 spec 与工单。
- 不进行版本号变更、tag、push、PR 或消费方依赖 pin 更新；这些留待用户确认后处理。验证时可用 editable 安装或 `PYTHONPATH` 指向集成分支的 pcr-account 包。

## 测试决策

- 使用 TDD，测试只验证外部行为（会话共享、锁、重登策略、监控恢复），不绑定私有实现细节。
- 测试不访问真实游戏服、B 站或验证码服务，不使用真实凭据；用假客户端、假 SDK、假 HTTP 传输与假共享会话。
- pcr-account：扩展现有 `unittest` / pytest 测试风格（假客户端、假 store）。覆盖共享会话状态流转、采用/发布、并发锁与登录锁重入、有效会话跳过登录、顶号不重登、每日重置安全重登、强制重登、网络错误、实例隔离、`BCRClient` 实际接入、台服不参与、库不 import bot 框架。
- autopcr：当前没有正式测试套件，需要在工单中建立小型测试接缝（假 shared session、假 SDK、假请求/传输，必要时隔离重量级依赖）。覆盖有效会话跳过登录、登录后发布、无会话/过期重登、顶号时非定时自动请求快速失败、定时任务启动重登、手动网页动作启动重登、中途**会话丢失**停止、实例/回退路径不变。
- kanna：沿用 `tests/` 现有的 `unittest` 风格与隔离技术（不启动 bot、不连数据库/游戏服）；覆盖出刀监控与竞技场监控的每日重置惰性恢复、采用其他客户端发布的会话、顶号退出且不自动重挂、`live_session` 读取共享会话、support_query 后台不主动登录。
- 集成验证：在各集成分支合并完成后运行 pcr-account 全量测试、autopcr 与 kanna 相关测试；用指向集成分支的 pcr-account 在 HoshinoBot 环境中做冒烟验证（不联网）；确认现有测试不回归并记录结果到各工单与 spec。

## 不在本次范围

- 统一各插件的登录实现或验证码通道（尤其 autopcr 的网页/本地/远程验证码流程与 pcr-account 的私聊过码）。
- 台服客户端、pcr-query 单账号客户端、未迁移的旧 autopcr 本地账号接入共享会话。
- 跨进程共享会话、持久化会话、外部存储或多进程协调。
- 玩家顶号后自动重新挂起 kanna 出刀/竞技场监控；只允许用户重新发指令。
- 新增账号暂停、恢复、通知或 Web UI 状态。
- 版本号变更、CHANGELOG、tag、push、PR、消费方依赖 pin 更新与发布。
- autopcr 现有未提交改动（网页/账号元数据加载相关）与 kanna 未提交的 `boss_info.json` 改动不在本 spec 范围内。

## 补充说明

- pcr-account 集成分支应包含已确认的 `GLOSSARY.md` 与 `docs/adr/0001`、`0003`、`0004`；它们也是本 spec 的设计依据。
- 参考会话（插件登录会话共享分析）与 `pcr-account` 的现有缓存行为是背景；任何现有 ADR 冲突需显式指出，不要静默覆盖。
- 实现后新增的工单状态与验证结果会追加到对应工单的 `## Comments`；不修改 spec 以外的 tracker 文件。
- 由于功能跨三个仓库，“单一集成分支”在各仓库分别体现为同名 `feat/shared-login-session`；合并顺序为 pcr-account 核心工单 → autopcr/kanna 适配工单 → 集成验证。

## Comments

### 2026-12-25 已发布

- 功能实现与合并：工单 01~04 均已合并到各仓库 `feat/shared-login-session`；代码审查后的修复提交：pcr-account `09f5a33`、autopcr `bd677fe`、kanna `b1e8e62`。
- 正式发布：`pcr-account v0.3.0`（annotated tag `5ccf4b3`，解引用为 `0ca5796`）；`main` 与 tag 已推送。
  - pcr-account `main`：`0ca5796`
  - autopcr `main`：`7f9c276`（requirements pin `v0.3.0`）
  - kanna `main`：`852507b`（requirements pin `v0.3.0`）
- HoshinoBot `.venv` 已安装 `pcr-account 0.3.0`（从 tag 安装，`pip check` 通过；`shared_session` / `query_existing` 可导入）。
- 验证结果：pcr-account `172 passed, 2 skipped, 27 subtests passed`；autopcr `63 passed, 23 subtests passed`（在改名校验 worktree 中运行）；kanna `Ran 251 tests — OK`；跨仓库共享会话 smoke 通过。
- 用户本地未提交改动已保留并恢复（未进入本次发布）：备份在 `/home/coffee/Projects/github/.release-backups/shared-login-session-20261225-1225/`。
- 已知开发注意事项：autopcr 仓库根目录名与内层包同名且带 `__init__.py`，在名为 `autopcr` 的检出目录中直接运行 pytest 会对 `autopcr` 包产生遮蔽（`No module named 'autopcr.core'`）；已在 autopcr README 记录，请在改名后的 worktree/目录运行测试。运行时不受影响。

### 2026-12-25 v0.3.1 热修

- 现象：boss 击破后行会币变化，`clan_battle/top` 带旧行会币会返回 `status 3` / “回到标题界面”；共享会话把该业务错误当作顶号并持续标记 `invalidated`，即使 Kanna 刷新行会币重试成功，下一次 `query` 仍抛 `SessionTakenOverError`，导致监控误报“被顶号”退出。
- 修复：`ClanBattleTopRequest` 标记 `session_error_may_be_business = True`；`BCRClient` 对该请求不再把这类响应标记成共享会话失效，由 Kanna 刷新行会币后重试；若真被顶号，后续 `load_index`/请求会正常判定。补回归测试：pcr-account `test_shared_bcrclient.py` 与 kanna `test_monitor_recovery.py`。
- 发布：pcr-account `v0.3.1`（commit `963b6b3`）、autopcr `main` `711470f`、kanna `main` `6fa7515`；HoshinoBot `.venv` 已安装 pcr-account 0.3.1。
- 测试：pcr-account `173 passed, 2 skipped, 27 subtests passed`；kanna 全量 OK；autopcr `63 passed, 23 subtests passed`。

### 2026-12-25 v0.3.2 日志降噪

- 现象：行会币变化时 `clan_battle/top` 返回 `status 3`，业务错误已不再误判顶号，但 `pcr_client` 在分类前先按 ERROR 记录，日志仍像会话失效。
- 修改：`BCRClient.callapi` 先判断 `session_error_may_be_business` 与 `is_session_expired`，预期的业务错误记 `WARNING`，真实会话失效仍记 `ERROR`；补充日志级别回归测试。行为不变。
- 发布：pcr-account `v0.3.2`（commit `adea525`，修复 commit `eb0b14c`）、autopcr `main` `4d245e9`、kanna `main` `07dd7b9`；HoshinoBot `.venv` 已安装 pcr-account 0.3.2。
- 测试：pcr-account `175 passed, 2 skipped, 27 subtests passed`；kanna `252 tests OK`；autopcr `63 passed, 23 subtests passed`。
- 说明：运行中的 HoshinoBot 进程需重启后才会加载 0.3.2；kanna 的 `boss_info.json` 与 autopcr 的既有未提交改动未纳入本次发布。
