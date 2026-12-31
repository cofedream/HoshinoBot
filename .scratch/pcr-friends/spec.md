# 公主连结游戏内好友功能（pcr-friends）

- **Status**: 设计已定稿（2026-12-29）；尚未实现
- **Issue tracker**: HoshinoBot 本地 Markdown tracker（`.scratch/pcr-friends/`）
- **涉及仓库**: `pcr-friends`（新建独立插件仓库）、`pcr-account`（好友协议模型与 `重登pcr` 指令）
- **关联决策**: 登录、共享会话与顶号语义沿用 pcr-account 的共享登录会话文档与 ADR 0004
- **术语**:
  - **待我确认的申请**：`friend/pending_list` 返回的列表，首版假设是别人发给我、待我处理的申请（待真实验证）。
  - **我发出的申请**：`friend/request_list` 返回的列表，首版假设是我发出、尚未被对方处理的申请（待真实验证）。
  - **重登pcr**：pcr-account 新增的强制重登默认账号指令，会顶掉正在游戏的玩家。
  - **顶号**：玩家自己登录游戏，导致机器人的游戏登录会话被服务端作废。

## 问题陈述

HoshinoBot 当前的插件里没有公主连结游戏内好友管理功能。`botmanage` 的 `ls -f` 是 QQ 机器人好友列表，且官方平台已不提供该 API；kanna 与 pcr-query 里出现的“好友”只是助战支援位；autopcr 只有 `friend/*` 协议模型，没有任何运行时调用。

用户需要在自己的默认绑定游戏账号上：查看好友列表、查看待我确认的申请、查看我发出的申请，并按 `viewer_id` 发送好友申请、同意或拒绝收到的申请、取消已发出的申请、删除好友。游戏接口不支持按玩家昵称搜索，现有 bot 也没有“昵称 → viewer_id”的解析接口，因此首版加好友只接受用户提供的 13 位 `viewer_id`。

pcr-account 已经是各 PCR 插件共用的账号、登录与游戏客户端库，但它只有少量协议模型，没有 friend 请求/响应，也没有手动恢复登录的入口。好友业务、指令和输出逻辑不应塞进 pcr-account，也不应塞进已经承担出刀/竞技场/BOX/助战的 kanna 或只读、单账号配置的 pcr-query。

## 方案

新建独立外部插件 `pcr-friends`，只负责好友状态机、用户指令、输出与错误提示；账号解析、登录、过码、共享会话全部复用 `pcr-account`。

pcr-account 只做两块改动：

1. `pcr_client` 协议层新增好友请求/响应模型与 `BaseClient` 方法（`friend_list`、`friend_pending_list`、`friend_request_list`、`friend_request`、`friend_accept`、`friend_reject`、`friend_cancel`、`friend_remove`），不包含任何好友指令或业务状态。
2. 账号管理新增强制重登指令 `重登pcr`，作为顶号后的人工恢复入口，各插件共享。

`pcr-friends` 提供：

- 一个 Service：名称 `好友`，`bundle='pcr好友'`，默认启用、群内可见；不单独注册 `好友帮助`，帮助通过宿主自带的 `帮助pcr好友` 分类与 `帮助好友` 服务说明查看。
- 全部好友指令在群聊和私聊都可用：群聊走 Service 触发器，私聊注册对应的全局命令。
- 查询：`查好友`、`查好友申请`、`查已发申请`。
- 写操作：`加好友`、`同意好友`、`拒绝好友`、`取消申请`、`删好友`。
- 只操作发起者自己的默认绑定账号；不解析 @ 选择目标，不支持操作别人的账号。
- 好友列表、申请列表每次实时查询，不落库、不缓存、不定时刷新、不推送。
- 首版文字输出，方便复制 `viewer_id`；图片表格以后再做。

## 用户故事

1. 作为群成员，我希望在群里发送【查好友】就能看到自己的游戏好友列表，方便查看和复制好友的 `viewer_id`。
2. 作为用户，我希望在私聊也能使用全部好友指令，不要求必须在群里操作。
3. 作为用户，我希望看到“待我确认的申请”和“我发出的申请”，并在顶部看到实际条数。
4. 作为用户，我希望用 `加好友 <viewer_id>` 向指定玩家发送好友申请，不需要 bot 按昵称搜索。
5. 作为用户，我希望用 `同意好友 <viewer_id>` 或 `拒绝好友 <viewer_id>` 处理收到的申请。
6. 作为用户，我希望用 `取消申请 <viewer_id>` 取消我发出但对方尚未处理的申请。
7. 作为用户，我希望用 `删好友 <viewer_id>` 删除好友。
8. 作为多账号用户，我希望好友指令只使用我的默认绑定账号；要操作其他账号时先切换默认账号。
9. 作为未绑定账号的用户，我希望收到明确的“尚未绑定账号”提示，而不是没有反应。
10. 作为台服账号用户，我希望明确得知好友功能当前只支持 B服/渠道服，而不是收到一次无效请求。
11. 作为玩家，我希望好友指令在共享会话被顶号时失败并提示我使用【重登pcr】，不要在后台自动强制重登把我踢下线。
12. 作为玩家，我希望只有在我明确发送【重登pcr】时才强制重登，并且知道这会顶掉正在游戏的账号。
13. 作为用户，我希望所有写操作都以明确的 `viewer_id` 为目标、每条指令只处理一个目标，不提供批量或清空入口。
14. 作为群成员，我希望 @ 别人不会被当成操作对象，避免把好友指令误用到别人账号。
15. 作为用户，我希望写操作不要求二次确认，指令发出即执行，结果直接反馈。
16. 作为用户，我希望没有任何自动同意、批量加好友、定时刷新或推送，只在我发指令时执行。
17. 作为维护者，我希望好友协议只在 pcr-account 的 `pcr_client` 维护一份，好友指令与状态只留在 pcr-friends，避免重复实现。
18. 作为维护者，我希望有离线测试覆盖查询、写操作、账号解析、错误路径和会话顶号提示，并记录真实账号验证结果。

## 实现决策

### 插件边界与仓库

- `pcr-friends` 是独立 Git 仓库，以外部插件形态软链到 HoshinoBot 的 `hoshino/modules/pcr-friends`，并加入 `MODULES_ON`；主仓只保留插件目录软链与文档中的扩展说明。
- `pcr-friends` 只依赖安装好的 `pcr-account` 发行版，不复制账号库、登录、过码或共享会话逻辑。
- `pcr-account` 的好友改动仅在协议层 `pcr_client`；好友业务、用户指令、输出格式、目标解析都在 `pcr-friends`。
- 不修改 kanna、pcr-query、autopcr 的代码；不引入 autopcr 的协议模型依赖。

### 命令面

好友 Service（`好友`，`pcr好友`）：

| 命令 | 别名 | 作用 |
| --- | --- | --- |
| `查好友` | `好友列表` | 查看好友列表 |
| `查好友申请` | `收到的申请` | 查看待我确认的申请 |
| `查已发申请` | `发出的申请` | 查看我发出的申请 |
| `加好友 <viewer_id>` | — | 发送好友申请 |
| `同意好友 <viewer_id>` | `接受好友` | 同意待确认的申请 |
| `拒绝好友 <viewer_id>` | — | 拒绝待确认的申请 |
| `取消申请 <viewer_id>` | `取消好友申请` | 取消我发出的申请 |
| `删好友 <viewer_id>` | `删除好友` | 删除好友 |

pcr-account 账号管理：

| 命令 | 别名 | 作用 |
| --- | --- | --- |
| `重登pcr` | — | 强制重登默认账号（会顶号） |

- 所有好友指令在群聊和私聊都可用；查询与写操作都不限制场景。
- 不注册 `好友帮助`；Service 仍保留 `help_` 文本，供宿主 `帮助pcr好友` / `帮助好友` 展示。
- 不使用 `登录`、`重登`、`重新登录` 作为 `重登pcr` 的别名。

### 账号、目标与权限

- 所有好友指令只用每次消息发送者的 `user_id` 找默认绑定账号，不根据 @ 选择账号；不支持查询或操作别人绑定的账号。
- 消息 @ 了其他群成员（不含 @bot 与 @全体成员）时，拒绝执行并提示好友指令只操作本人账号。
- 上述 @ 别人拒绝只在消息实际到达 pcr-friends 时生效。HoshinoBot 分发器在进入响应链之前会按 `_addressed_elsewhere` 跳过“@ 了别人且未 @ 本 bot”的群消息（`hoshino/msghandler.py`）；这是宿主的消息分发规则，pcr-friends 拦不到，也不在插件层补发提示，这类消息用户不会收到“只操作本人账号”的提示。同时 @ 了别人与本 bot（或 @全体成员）的群消息仍会到达插件，并按上一条拒绝。
- 写操作目标只接受完整的 13 位数字 `viewer_id`，不接受昵称、列表序号或其他文本；非法目标直接拒绝，不发出游戏请求。
- 写命令只解析消息的**纯文本**参数（群聊取 `message.extract_plain_text()`，私聊取命令的纯文本参数），纯文本必须恰好是一个 13 位数字 `viewer_id`；附带额外的纯文本参数（第二个数字、昵称、多余单词等）时直接拒绝，不发出游戏请求。
- 图片、@ 等非文本段不参与写命令的参数解析：它们不会被当作目标，也不改变目标校验，也不会让校验失败。例如 `加好友 <13位viewer_id>` 后附带图片仍按该 `viewer_id` 执行；若额外 @ 的是别人且未 @ bot，该群消息仍按上面的宿主规则被跳过。
- 每条写指令只处理一个目标，不提供批量、全部同意、清空好友等入口。
- 好友指令不需要群管理权限；群成员均可操作自己的账号。
- 若默认账号的平台是台服，好友指令直接回复“当前好友功能只支持 B服/渠道服”，不调用游戏接口。pcr-account 的 `重登pcr` 不受此限制，按 pcr-account 现有平台能力工作。

### 登录与顶号

- 好友查询与写操作统一通过 pcr-friends 自己的账号解析拿到默认 `Account`，再调用 `pcr-account` 的 `AccountService.query(account)` 默认路径：有效共享会话就复用；没有会话时按正常流程登录。
- 好友指令绝不传 `is_force=True`；共享会话已被标记 `invalidated` 时，`SessionTakenOverError` 转为用户可见提示，并提示“若你已退出游戏，发送【重登pcr】后重试”。
- 请求中遇到会话失效（`SessionExpiredError`）时与 `SessionTakenOverError` 走同一处理：都给出同一条“游戏会话已失效（可能被顶号了）……”提示，都不自动强制重登。`friends/access.py` 对两种异常共用一条提示、用户侧不区分异常类型，是本次代码审查确认保留的已接受行为。
- `重登pcr` 属于 pcr-account 的账号层指令：群聊和私聊都可用，只操作发送者的默认账号，调用 `query(account, is_force=True)`；帮助文本明确写着会顶掉正在游戏中的玩家，不做二次确认。
- 登录可能触发 B 站过码通知；沿用 pcr-account 现有过码通知通道，不新增通知机制。
- 网络错误或普通 API 错误不伪装成功；错误信息回给用户，日志记录异常。

### 协议与平台

- pcr-account 的 `pcr_client` 新增以下请求/响应及 `BaseClient` 方法：
  - `friend/friend_list`
  - `friend/pending_list`
  - `friend/request_list`
  - `friend/request`、`friend/accept`、`friend/reject`、`friend/cancel`、`friend/remove`（均以 `target_viewer_id` 为目标）
- 响应模型复用 pcr_client 已有的 `FriendInfo`、`CampaignTarget`、`UnitDataForView`；写操作响应为空模型。
- `friend/search`、好友对战、好友任务等不在首版协议范围内。
- 首版只支持 B服与渠道服；台服在 pcr-friends 层明确拒绝。好友协议方法的实现在 pcr-account 侧不额外做平台分支，平台限制由 pcr-friends 承担并在文档中写明。

### 输出与数据

- 三种列表都使用文字输出，顶部显示实际返回的条目数：
  - `查好友` 顶部：`好友 N 人`
  - `查好友申请` 顶部：`待我确认的申请 N 条`
  - `查已发申请` 顶部：`我发出的申请 N 条`
- 每行固定字段：`viewer_id 昵称 Lv.等级 最近登录 时间 战力 total_power`。
- `last_login_time` 转成 Asia/Shanghai 本地时间并格式化为 `YYYY-MM-DD HH:MM`；字段缺失时显示“未知”。
- 数量使用返回列表的实际长度，不使用语义未确认的 `FriendInfo.friend_num`；不显示好友上限。
- 不改写列表顺序，按接口返回顺序输出；首版不做图片表格。
- 列表数据不写数据库、不做缓存、不定时刷新、不推送；每次指令实时请求。
- 首版把 `friend/pending_list` 当作“待我确认的申请”，把 `friend/request_list` 当作“我发出的申请”；实现中用集中的映射常量维护方向，真实验证若发现相反，对调映射与文案即可。

### 错误与提示

- 未绑定任何账号：提示用户先绑定账号（沿用 pcr-account 的绑定说明语境），不调用游戏接口。
- 默认账号为台服：提示好友功能不支持台服。
- 共享会话被顶号或请求中遇到会话失效（`SessionTakenOverError` / `SessionExpiredError`）：给同一条会话失效提示，建议稍后重试或发送 `重登pcr`，不自动强制重登。
- 目标 `viewer_id` 缺失、非法或附带额外纯文本参数：提示需要 13 位数字，不调用游戏接口。
- 游戏接口报错：把可读错误反馈给用户，日志记录异常堆栈，不谎报成功。

## 测试决策

- 所有自动化测试离线运行，使用假账号服务、假客户端、假响应与假配置，不访问游戏服、B 站或验证码服务，不使用真实凭据。
- pcr-account：
  - 覆盖好友 Request 的 URL/参数/序列化、Response 字段解析、`BaseClient` 方法转发、空响应；
  - 覆盖 `重登pcr` 的群聊与私聊触发、默认账号解析、`is_force=True`、无绑定提示、帮助文本与无别名；
  - 现有 pcr-account / pcr_client 测试保持通过。
- pcr-friends：
  - 覆盖三条查询命令与五条写命令的命令名/别名、群聊与私聊入口、默认账号解析、@ 别人拒绝、平台限制、`viewer_id` 校验、错误提示、列表数量与字段格式；
  - 覆盖查询和写操作都走默认 `query()`、不传 `is_force=True`，以及顶号异常的提示文案；
  - 覆盖不缓存、不自动执行、不做批量操作（以行为测试确认每条命令只触发一个目标请求）；
  - 新仓库提供 pytest 测试夹具与 README；测试不启动完整 bot，不连数据库与游戏服。
- 真实账号验证：
  - 实现后由用户明确授权，才用其绑定 B服账号做只读冒烟：好友列表、待确认申请、已发申请；确认 `pending_list` 与 `request_list` 的方向；
  - 写操作的真实验证由用户手动在两个账号间完成，自动化或 agent 不拿真实账号做写操作；
  - 验证结果与方向确认写入对应工单的 `## Comments`，若方向相反则更新映射并回归测试。
- 集成验证：在 HoshinoBot 中加载插件、检查 Service 注册与命令触发、运行相关离线测试；pcr-account 新版本发布前可用 editable/PYTHONPATH 验证。

## 不在本次范围

- 按玩家昵称搜索、`friend/search`、按等级段找好友候选人、按名字解析 `viewer_id`。
- 好友对战、支援位、友情点、好友任务、BSM 好友战等其它 friend 端点。
- 自动同意/拒绝好友申请、批量加好友、批量删除、清空好友、定时刷新、推送与缓存。
- 跨账号、管理员代他人操作、通过 @ 别人指定目标。
- 台服、日服好友功能。
- 好友列表图片表格（以后需要时再设计）。
- 版本号变更、CHANGELOG、tag、push、PR、pcr-account 版本发布与 pcr-friends 依赖 pin 更新（留待用户确认）。
- kanna、pcr-query、autopcr 的业务改造。

## 已知取舍与待验证

- 好友协议来自 autopcr 的静态生成模型，所有 `friend/*` 端点在 B 服都没有运行时代码或测试；只读冒烟会首次验证请求与响应结构，写操作由用户手动验证。
- `friend/pending_list` 与 `friend/request_list` 的收发方向没有确凿证据，首版按字面含义假设（pending=待我确认，request=我发出的），真实调用后确认。
- `FriendInfo.friend_num` 与 `FriendSetting.limit_accept/request/pending` 语义未确认，本设计不依赖它们。
- 群聊写操作无二次确认、好友列表在群聊可见，这是用户明确接受的取舍；任何群成员只能操作自己的账号。
- `重登pcr` 会强制登录并可能把正在游戏的玩家顶下线；它是用户显式发起的账号层动作，且群聊和私聊都开放，属于已接受的取舍。
- pcr-account 新增好友协议与 `重登pcr` 需要新的 pcr-account 版本才能被 pcr-friends 正常安装；在版本发布前，本地验证使用 editable 安装或 `PYTHONPATH`。

## 工单

- [01 — pcr-account 好友协议模型与客户端方法](issues/01-pcr-account-friend-protocol.md)
- [02 — pcr-account 重登pcr 强制重登指令](issues/02-pcr-account-relogin-command.md)
- [03 — pcr-friends 插件骨架与查询命令](issues/03-pcr-friends-plugin-query.md)
- [04 — pcr-friends 写命令](issues/04-pcr-friends-write-commands.md)
- [05 — HoshinoBot 接入与离线验收](issues/05-hoshinobot-integration.md)
- [06 — 真实账号验证与发布确认](issues/06-live-verification.md)

## Comments

### 2026-12-29 设计定稿

- 通过多轮 grilling 与用户确认：独立 `pcr-friends` 插件、完整好友状态机、只操作本人默认账号、无二次确认、无自动化；群聊和私聊都开放查询与写操作。
- 删除“搜索玩家”：游戏 `friend/search` 只有 `level_group_id`，无名字参数；没有可用接口把昵称解析为 `viewer_id`。
- `pcr-account` 只增加协议模型与 `重登pcr` 指令；好友业务全部留在 `pcr-friends`。
- 好友指令默认走 `query()`、不强制重登；顶号时报错并提示使用 `重登pcr`。
- 名单与标题：首版文字列表，字段为 `viewer_id`、昵称、等级、最近登录、战力；顶部只显示实际条目数。
- 待验证：B 服好友端点真实响应、`pending_list`/`request_list` 方向。
- 文档创建时尚未开始实现；代码与 pcr-account 版本发布需用户另行确认。

### 2026-12-29 代码审查修复

- A（宿主 @ 跳过）：明确“@ 别人且未 @ bot”的群消息由 HoshinoBot `_addressed_elsewhere` 在响应链前跳过，插件收不到、不会提示；插件层只对实际到达的消息拒绝。spec 与 pcr-friends README 同步更正原先“会提示”的承诺。
- B（纯文本参数口径）：明确写命令只解析纯文本参数，纯文本必须恰好是 13 位 `viewer_id`，额外纯文本拒绝；图片、@ 等非文本段不作为目标、不改变校验。仅文档澄清，不改变代码行为。
- C（HoshinoBot README 标题）：第 9 节标题改回 `kanna / pcr-query / pcr-friends`，去掉超出工单 05 范围的 `autopcr`；autopcr 原有说明 bullet 保留。
- D（会话失效提示）：将 `SessionExpiredError` 与 `SessionTakenOverError` 共用会话失效提示、都不强制重登写成已接受行为（原 spec 只覆盖顶号）；代码保持不变。
- 本次仅改文档/spec 与 tracker，不改运行时代码；pcr-friends 测试复核通过。

### 2026-12-29 合并 main 与回归

- 用户后续指示把 `pcr-friends` 合并到 main 并清理 worktree。三个仓库均本地合并（未 push、未打 tag、未改版本号）：
  - pcr-account `main`：`ce4c4a2`（merge `feat/pcr-friends`）
  - pcr-friends `main`：`c947a5e`（merge `feat/pcr-friends`）
  - HoshinoBot `main`：`44a4573`（merge `feat/pcr-friends`）
- main 上回归：pcr-account `187 passed, 2 skipped, 31 subtests passed`；pcr-friends `63 passed`；HoshinoBot 新增 `tests/test_pcr_friends_compat.py` `3 passed`。
- HoshinoBot 在有外部 kanna 仓库的主检出上跑全量：`383 passed, 16 skipped, 1 failed`。失败为未改动的 `tests/test_kanna_core.py::test_kanna_command_matrix_runs_offline`：外部 kanna 的 `ClanBattle.init` 已增加 `account`/`client_provider` 关键字参数，而该兼容用例的旧 fake 不接受；不涉及本次新增代码，本次未改该用例。
- 工单 06 的真实账号只读冒烟（`friend_list`）结果记在工单 Comments；`pending_list`/`request_list` 方向、写操作、版本发布与依赖 pin 仍待用户完成。

### 2026-12-29 真实账号只读冒烟（部分）

- 用户授权后，默认 B服账号通过默认 `query(account)` 路径（未传 `is_force=True`）只读调用 `friend_list()`；实测返回 38 位好友，`campaign_target_list` 为空。
- 真实响应字段与 `FriendInfo` 一致；`friend_num` 每行不同（12–38）且不等于实际列表条数 38，确认首版不依赖它；`last_login_time` 按 Asia/Shanghai 格式化。
- `pending_list` / `request_list` 的收发方向与所有写操作尚未验证；真实登录可能使运行中的 bot 原共享会话失效，必要时用 `重登pcr` 恢复。详见工单 06 Comments。
- Standards 代码审查没有硬性规范违反；报告中的重复性/数据团等均为判断性线索，且与现有协议层及测试隔离风格一致，本次未做代码重构。

### 2026-12-30 pcr-account v0.3.3 发布与依赖固定

- 用户授权发布后，pcr-account v0.3.3 已打 tag 并推送（release commit `1fe3a3d`，annotated tag `v0.3.3`）；该版本包含好友协议、`重登pcr` 与本次维护识别修复。
- `pcr-friends/requirements.txt` 已固定 `pcr-account @ git+https://github.com/cofedream/pcr-account.git@v0.3.3`（commit `6388cdf`，已推送 origin/main）；README 的「尚未 pin」说明同步更新。
- HoshinoBot README 第 9 节更新为 pcr-account v0.3.3 已发布、pcr-friends requirements 已固定；`.venv` 已从 tag 安装 0.3.3（`pip check` 通过）。工单 06 中真实写操作、`pending_list`/`request_list` 方向仍待人工验证。

### 2026-12-31 删除好友报错：成功空响应被误判为网络异常

- 用户手动验证删除好友时触发：`friend/remove` 成功响应 `result_code=1`、`data=[]`，但 `pcr-account` 的 `BCRClient.callapi` 把空 `data` 当 `NoneResponseError`，最终变成“操作失败：网络异常，请稍后再试”。
- 修复 `pcr-account`：`callapi` 在 `result_code=1` 时接受空 `data` 并返回空响应 `{}`（`request.header` 时附 `data_headers`），非成功码仍按无响应处理；补了离线重放真实响应的回归测试。`friend/accept`、`friend/reject`、`friend/cancel`、`friend/remove` 都走同一空响应路径，均覆盖。
- 未改 pcr-friends 业务逻辑、未做版本号/CHANGELOG/tag/push/依赖 pin；这些发布动作仍待用户确认。详见工单 06 Comments。

### 2026-12-31 pcr-account v0.3.4 与 pcr-friends 依赖 pin

- 修复提交 `1f50d4a` 后发布 pcr-account 0.3.4：release commit `ceb7be1`、annotated tag `v0.3.4`（本地已打，尚未 push）；`pyproject.toml` 版本 0.3.4，CHANGELOG/README 同步更新。
- pcr-friends 的 `requirements.txt` 与 README 已从 v0.3.3 改为 v0.3.4（commit `ae29f50`）；HoshinoBot `.venv` 为 editable 本地 0.3.4，回归通过（pcr-account 211 passed、pcr-friends 71 passed、HoshinoBot 兼容 3 passed）。
- 未 push、未重启 bot；待用户确认后执行。

### 2026-12-31 推送与远端合并

- 已推送 pcr-account `main`（`13adb01`，合并远端 `7088dfb` 台服引继）、tag `v0.3.4`（`ceb7be1`）、pcr-friends `main`（`ae29f50`）与 HoshinoBot 文档提交。
- 远端合并时 CHANGELOG 保留 `Unreleased`（台服引继）在上、`0.3.4`（好友空响应修复）在下；`v0.3.4` 仅含好友空响应修复发布。回归结果同工单 06；运行中的 bot 仍需重启。
