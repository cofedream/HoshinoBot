# 04 — pcr-friends 写命令

Status: resolved
Type: task
Blocked by: 03
Repo: pcr-friends

## 交付什么

在 pcr-friends 中实现五条好友写命令：发送好友申请、同意、拒绝、取消申请、删除好友。所有命令只操作发送者的默认绑定账号，目标只接受 13 位 `viewer_id`，群聊和私聊均可用，不做二次确认、不做批量；使用工单 01 的写接口方法。

## 验收标准

- [x] 实现命令：`加好友 <viewer_id>`、`同意好友 <viewer_id>`（别名 `接受好友`）、`拒绝好友 <viewer_id>`、`取消申请 <viewer_id>`（别名 `取消好友申请`）、`删好友 <viewer_id>`（别名 `删除好友`）；群聊和私聊都可触发。
- [x] 所有命令只解析发送者的默认账号，不根据 @ 选择账号；消息 @ 了其他群成员（不含 @bot、@全体成员）时拒绝并提示。
- [x] 写目标只接受完整的 13 位数字 `viewer_id`；非法、缺失或附带额外参数时直接拒绝且不发出游戏请求。
- [x] 每条指令只处理一个目标；不提供批量、全部同意、清空好友等入口；不做二次确认。
- [x] 分别调用 `friend_request`、`friend_accept`、`friend_reject`、`friend_cancel`、`friend_remove`，并传入 `target_viewer_id`；成功反馈包含动作和目标 `viewer_id`，失败时展示可读错误并记录日志，不谎报成功。
- [x] 统一沿用 [03](03-pcr-friends-plugin-query.md) 的账号解析、平台限制、`query()` 默认登录策略、`SessionTakenOverError` 提示与 @ 检查，不传 `is_force=True`。
- [x] 没有任何自动同意、批量执行、定时任务或状态持久化；不缓存好友关系。
- [x] 离线测试使用假服务与假客户端，覆盖每条命令的成功与失败、非法目标、无绑定、台服拒绝、@ 别人拒绝、顶号提示、群聊/私聊触发，以及“每条指令只触发一次带正确 `target_viewer_id` 的请求”；不进行真实写操作。
- [x] 更新 Service 的 `help_` 文本与 README，列出写命令、目标格式、使用场景与“不二次确认”的行为；不新增 `好友帮助`。

## 备注

- 依赖 [03](03-pcr-friends-plugin-query.md) 的插件骨架、账号解析、平台限制、输出与错误处理。
- 写操作的真实账号验证由 [06](06-live-verification.md) 中的人工步骤完成；本工单不拿真实账号做写操作。

## Comments

### 2026-12-29 合并完成

- 工单分支 `ticket/04-pcr-friends-write`（`be28201`）已用 `git merge --no-ff` 合并到集成分支 `feat/pcr-friends`，无冲突；merge commit `058e931`（父提交 `22b8cd1`、`be28201`）。
- 集成 worktree 全量测试：`PYTHONPATH=/home/coffee/Projects/github/_worktrees/pcr-friends/pcr-account-integration/lib /home/coffee/Projects/github/HoshinoBot/.venv/bin/python -m pytest` → `63 passed in 0.76s`（与实现报告一致）。
- 关键交付：`friends/writes.py` 以 `FriendWrite` 命令表定义五条写命令及其别名、对应 `friend_request`/`friend_accept`/`friend_reject`/`friend_cancel`/`friend_remove` 方法，`parse_viewer_id` 只接受完整 13 位 ASCII 数字（`[0-9]{13}` 全匹配，拒绝昵称、序号、缺失、超长与附带额外参数），`run_write` 每次只发一次带 `target_viewer_id: int` 的请求；`friends/access.py` 抽出查询与写操作共用的默认账号入口（无绑定提示、台服拒绝、`query(account)` 默认路径、`SessionTakenOverError`/`SessionExpiredError` 转 `【重登pcr】` 提示，不传 `is_force=True`），`friends/queries.py` 改为复用同一入口；`service.py` 为五条写命令在群聊注册 `sv.on_prefix`、私聊注册全局 `on_command`（非私聊直接返回，避免与触发器重复），入口先做 @ 别人检查、再做 13 位目标校验（非法目标不加载账号服务、不发请求），成功反馈含动作与目标 `viewer_id`，异常记录 traceback 日志并回复“操作失败：…”，不谎报成功；`help_` 与 README 列出五条写命令、别名、13 位目标格式、群聊/私聊入口、单目标与“发出即执行、无需二次确认”、不注册 `好友帮助`。
- 验收核对：五条写命令及别名齐全；群聊 `on_prefix`（Hoshino `PrefixTrigger` 已剥离命令前缀，参数取 `ev.message.extract_plain_text()`）与私聊 `current_arg_text` 两条入口都可触发；只使用发送者默认账号；@ 别人在入口拒绝；仅接受 13 位数字 `viewer_id`；单目标、无批量/全部同意/清空、无二次确认；写接口签名与 `target_viewer_id` 一致；`is_force=True` 仅出现在注释与测试断言中，代码无传入；无自动同意、定时任务、数据库写入或好友关系缓存（仅命令表常量）。
- 测试核对：`tests/test_writes.py` 覆盖命令/别名与方法映射、每条命令成功文案与单次 `target_viewer_id` 请求、不缓存、非法/缺失/额外参数目标零请求、无绑定、台服、顶号与会话失效提示、意外异常不吞；`tests/test_plugin.py` 覆盖群聊前缀与私聊命令及别名、私聊处理忽略群消息、非法目标先于服务与游戏请求被拒、群聊/私聊 @ 别人拒绝、无绑定/台服/顶号/失败日志与“不谎报成功”、`help_` 含写命令与“二次确认”、不注册 `好友帮助`；全部使用假服务与假客户端，无真实写操作。
- 范围核对：未改动 HoshinoBot 代码、pcr-account 仓库、用户主检出或 issue tracker 之外的文件；未 push、未打 tag、未改版本号。集成 worktree 合并后工作区干净。
- 遗留问题：无验收未满足项。真实账号的写操作验证按计划留待工单 06 的人工步骤完成。

### 2026-12-29 代码审查澄清

- 写命令参数口径：只解析消息的纯文本参数（群聊 `extract_plain_text()`、私聊 `current_arg_text`），纯文本必须恰好是 13 位 `viewer_id`；多出来的纯文本（额外数字/昵称/单词）仍拒绝且不发出游戏请求。目标后附带图片、@ 等非文本段不作为目标、不改变校验，也不会让校验失败；若额外 @ 别人且未 @ bot，该群消息仍会被宿主 `_addressed_elsewhere` 跳过（同 [03](03-pcr-friends-plugin-query.md) 的审查澄清）。
- 仅澄清文档口径，未改代码；工单状态保持 resolved。
