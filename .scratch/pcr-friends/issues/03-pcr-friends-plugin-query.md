# 03 — pcr-friends 插件骨架与查询命令

Status: resolved
Type: task
Blocked by: 01
Repo: pcr-friends

## 交付什么

新建独立外部插件仓库 `pcr-friends`，实现插件壳、`好友` Service 与三条查询命令。好友查询复用 pcr-account 的绑定默认账号和登录会话，使用工单 01 新增的 `friend_list` / `friend_pending_list` / `friend_request_list` 方法；输出可复制的文字列表。写命令留给工单 04。

## 验收标准

- [x] 建立独立 Git 仓库 `pcr-friends`，可按 HoshinoBot 外部插件方式加载；仓库包含插件入口、测试、README 与依赖声明。
- [x] 注册 Service：名称 `好友`，`bundle='pcr好友'`，默认启用、可见；提供 `help_` 文本，但不注册 `好友帮助` 命令。
- [x] 群聊与私聊均可用 `查好友`（别名 `好友列表`）、`查好友申请`（别名 `收到的申请`）、`查已发申请`（别名 `发出的申请`）；群聊与私聊入口按 HoshinoBot 现有 Service + 全局 `on_command` 方式实现。
- [x] 所有查询只使用发送者的默认绑定账号，不解析 @ 作为目标；消息 @ 了其他群成员（不含 @bot、@全体成员）时拒绝并提示只操作本人账号。
- [x] 无绑定账号时提示绑定；默认账号为台服时提示当前好友功能只支持 B服/渠道服，不发游戏请求。
- [x] 查询通过 `AccountService.query(account)` 默认路径获取客户端，不传 `is_force=True`；遇到 `SessionTakenOverError` 时转为用户可见提示，并提示可发送 `重登pcr` 后重试。
- [x] 调用工单 01 的 `friend_list`、`friend_pending_list`、`friend_request_list`；`pending_list` 暂作“待我确认的申请”，`request_list` 暂作“我发出的申请”，方向映射集中在常量中便于实证后对调。
- [x] 输出为文字：顶部显示实际条目数（`好友 N 人` / `待我确认的申请 N 条` / `我发出的申请 N 条`），每行依次显示 `viewer_id`、昵称、等级、最近登录、战力；时间使用 Asia/Shanghai 的 `YYYY-MM-DD HH:MM`，缺失字段显示“未知”。
- [x] 条目数取返回列表长度，不依赖 `friend_num`，不显示好友上限；按接口返回顺序展示；首版不出图。
- [x] 每次查询实时调用接口，不写数据库、不缓存、不定时刷新、不推送。
- [x] 离线测试使用假账号服务与假客户端，覆盖命令触发、别名、默认账号、无绑定、台服拒绝、@ 别人拒绝、会话顶号提示、列表数量/字段格式、空列表；不联网、不使用真实凭据。
- [x] README 写明安装方式、命令、群聊/私聊入口、平台限制、登录与顶号行为、帮助入口，以及 `pending_list`/`request_list` 方向尚待实测。

## 备注

- 依赖 [01](01-pcr-account-friend-protocol.md) 的协议方法；在 pcr-account 新版本发布前，本地可用 editable 安装或 `PYTHONPATH` 验证。
- 不实现写命令；`加好友` 等写命令由 [04](04-pcr-friends-write-commands.md) 交付。
- 首版不实现 `好友帮助`；Service 的 `help_` 文本由宿主 `帮助pcr好友` / `帮助好友` 展示。

## Comments

### 2026-12-29 合并完成

- 工单分支 `ticket/03-pcr-friends-query`（`2902a09`）已用 `git merge --no-ff` 合并到集成分支 `feat/pcr-friends`，无冲突；merge commit `22b8cd1`。
- 集成 worktree 全量测试：`PYTHONPATH=/home/coffee/Projects/github/_worktrees/pcr-friends/pcr-account-integration/lib /home/coffee/Projects/github/HoshinoBot/.venv/bin/python -m pytest` → `39 passed`。
- 关键交付：`__init__.py`（Hoshino 插件入口，导出 `sv`）；`service.py` 注册 `Service("好友", help_=..., enable_on_default=True, visible=True, bundle="pcr好友")`，群聊用 `sv.on_fullmatch`、私聊用全局 `on_command`（非私聊直接返回，避免与触发器重复），共用处理函数；`friends/queries.py` 通过默认账号与 `AccountService.query(account)` 实时请求 `friend_list`/`friend_pending_list`/`friend_request_list`，方向映射集中在 `INCOMING_ENDPOINT`/`OUTGOING_ENDPOINT`，无绑定/台服/顶号/会话失效转用户提示；`friends/texts.py` 输出 `好友 N 人`/`待我确认的申请 N 条`/`我发出的申请 N 条` 与固定字段行，Asia/Shanghai 的 `YYYY-MM-DD HH:MM`、缺失显示“未知”；`friends/mentions.py` 检测 @ 其他群成员（放行 @bot、@全体成员）；`tests/` 离线覆盖命令名/别名、群聊/私聊入口、默认账号、@ 别人拒绝、无绑定、台服拒绝、顶号提示、列表数量/字段格式/空列表、不缓存与单次请求、错误反馈与日志；README 覆盖安装、命令、入口、平台限制、登录与顶号、帮助入口及方向待实测。
- 范围核对：未注册写命令与 `好友帮助`；无数据库写入、无缓存、无定时刷新与推送；未改动 HoshinoBot 代码或其他仓库文件。
- 集成注意：HoshinoBot 分发器会对“@ 了别人且未 @ 本 bot”的消息跳过响应器（`hoshino/msghandler.py` 的 `_addressed_elsewhere`），此时不会执行也不会回复；插件自身的 @ 别人拒绝与提示在入口被调用时生效，宿主链路的实际表现留待工单 05 离线验收确认。

### 2026-12-29 代码审查澄清

- 确认插件层“@ 别人拒绝”只在消息实际到达时生效：宿主按 `_addressed_elsewhere` 在响应链前跳过“@ 了别人且未 @ 本 bot”的群消息，插件收不到、也不会提示。spec 与 pcr-friends README 已按此更正；工单状态保持 resolved，无代码改动。
- 写命令的纯文本参数口径（额外纯文本拒绝、图片/@ 等非文本段不参与解析）记录在 [04](04-pcr-friends-write-commands.md) 的审查澄清中。
