# 06 — 真实账号验证与发布确认

Status: ready-for-human
Type: task
Blocked by: 05
Repo: HoshinoBot

## 交付什么

在用户明确授权下完成真实账号验收，并确认 pcr-account / pcr-friends 的发布与依赖固定：只读冒烟确认好友列表与两个申请列表的响应结构及方向；用户手动验证写操作；最后决定版本号、tag、依赖 pin、安装与推送等发布动作。

## 验收标准

- [ ] 用户明确授权后，用其绑定的 B服/渠道服账号完成只读冒烟：`friend_list`、`friend_pending_list`、`friend_request_list`（命令或等价只读调用）；记录真实返回与用户可见输出。
- [ ] 确认真实场景下 `pending_list` 与 `request_list` 的收发方向；若与首版假设相反，更新 pcr-friends 的方向映射、相关文案与测试，并重新回归。
- [ ] 真实响应与 autopcr 静态模型的字段差异（如有）被记录；必要时在 pcr-account 工单补充修复。
- [ ] 写操作真实流程由用户手动在两个账号间完成：加好友、同意/拒绝、取消申请、删除好友；记录哪些已验证、哪些尚未验证。agent 不执行真实写操作。
- [ ] 用户确认 pcr-account 新版本号、CHANGELOG、tag、push/PR、pcr-friends 的依赖 pin、HoshinoBot 的安装/重启与 README 状态更新；未获确认前不执行这些发布动作。
- [ ] 验证结果与例外情况追加到本工单的 `## Comments` 与 [spec](../spec.md) 的 Comments。

## 备注

- 本工单主要是人工验证与发布确认，标记为 `ready-for-human`。用户授权后，agent 可以协助执行只读部分，但必须先获得明确授权。
- 若只读请求失败或需要验证码，沿用 pcr-account 的登录/过码通道；不要用真实账号做写操作来排除问题。
- 任何与设计不一致的发现都要先更新 spec，再改实现或文档，不在验证过程中悄悄改变行为。

## Comments

### 2026-12-29 只读冒烟（部分）

- 用户授权后，用默认 B服账号通过默认 `query(account)` 路径（未传 `is_force=True`）只读调用 `friend_list()`；真实返回 38 位好友，`campaign_target_list` 为空。
- 真实响应字段与 `FriendInfo` 模型一致：`viewer_id`、`name`、`emblem`、`level`、`favorite_unit`、`last_login_time`、`total_power`、`friend_num` 均可解析；`last_login_time` 按 Asia/Shanghai 格式化正确。
- 每个 `FriendInfo.friend_num` 值不同（12–38），不等于实际列表长度 38，印证首版不以 `friend_num` 作为好友数量/上限；顶部数量使用实际列表长度。
- 本次只验证了 `friend_list`；`pending_list` / `request_list` 的收发方向与写操作仍未验证，工单保持 `ready-for-human`。
- 运行注意：本次只读查询走默认登录，可能让运行中的 bot 原先持有的该账号共享会话失效；如出现会话失效，需使用包含 `重登pcr` 的新 pcr-account 版本或重绑恢复。

### 2026-12-30 本地启用配置

- 现象：用户重启 `python run.py` 后好友指令无响应。离线 `HOSHINO_INIT_ONLY=1` 启动确认两个原因：HoshinoBot venv 里仍是旧 pcr-account 0.3.2，`pcr-account` 插件因缺少新导出的 `NOT_BOUND_TEXT` 导入失败；同时 `MODULES_ON` 没有 `pcr-friends`、`hoshino/modules/` 下也没有对应软链。
- 处置（本地配置，均未提交）：创建 `hoshino/modules/pcr-friends` 指向 `/home/coffee/Projects/github/pcr-friends`；在 `hoshino/config/__bot__.py` 的 `MODULES_ON` 加入 `pcr-friends`；在 HoshinoBot venv 中以 editable 方式安装 pcr-account 的 main checkout（`pip install --no-deps --no-build-isolation -e`；版本号仍为 0.3.2，未发布、未改 pin）。
- 验证：`HOSHINO_INIT_ONLY=1` 加载成功模块列表含 `pcr-account`、`pcr-friends`，`好友` 与 `账号管理` Service 已注册；`tests/test_pcr_friends_compat.py` 3 passed。
- 仍需：重启当前正在运行的 HoshinoBot 进程后配置才生效；真实账号的写操作、`pending_list`/`request_list` 方向、版本号/CHANGELOG/tag/push/依赖 pin 仍待用户确认。

### 2026-12-30 发布与依赖固定（用户授权）

- 用户授权后完成 pcr-account v0.3.3 发布：`1fe3a3d chore(release): 发布 pcr-account 0.3.3`，annotated tag `v0.3.3`，main 与 tag 已推送。
- `pcr-friends/requirements.txt` 固定 `pcr-account @ git+https://github.com/cofedream/pcr-account.git@v0.3.3`（commit `6388cdf`，已推送）；README 安装说明同步更新。
- 消费方同步：kanna `8c04006`、autopcr `98072f0`、pcr-query `ba49654` 均改为 v0.3.3 并推送；HoshinoBot `.venv` 已从 tag 安装 0.3.3（`pip check` 通过），README 第 9 节说明更新。
- 仍待人工：`pending_list`/`request_list` 收发方向、好友写操作真实流程；HoshinoBot 当前进程需重启后才会加载 tag 安装的包（代码内容与已生效修复一致）。工单保持 `ready-for-human`。

### 2026-12-31 删除好友报错：成功空响应被误判为网络异常

- 现象：用户发送 `删除好友 1128516805182`，日志出现 `NoneResponseError` → `DetailHttpError: 网络异常，请稍后再试`，用户收到“操作失败”。真实响应为 `result_code=1`（成功）且 `data=[]`。
- 根因：`pcr-account` 的 `BCRClient.callapi` 把任何空 `data` 都抛 `NoneResponseError`；`friend/accept`、`friend/reject`、`friend/cancel`、`friend/remove` 成功时 `data` 为空（`[]`/`{}`），响应模型也是空模型。请求本身正确（`friend/remove` 且 `target_viewer_id` 正确编码），不是请求发错。
- 修复：`pcr-account` 的 `callapi` 在 `data` 为空且 `result_code=1` 时返回空响应 `{}`（`request.header` 时连 `data_headers` 返回）；非成功码的空 `data` 仍报错。新增 `tests/test_client.py` 空成功/空失败用例与 `tests/test_friend_protocol.py` 用真实 `friend/remove` 响应重放的回归用例。
- 验证：用日志响应做离线重放，修复前报 `DetailHttpError`、修复后 `friend_remove` 返回 `FriendRemoveResponse` 且用户文案为 `已删除好友 1128516805182。`；`pcr-account` 211 passed，`pcr-friends` 71 passed，HoshinoBot `tests/test_pcr_friends_compat.py` 3 passed。
- 待确认：pcr-account 版本号/CHANGELOG/tag/push、pcr-friends 依赖 pin、HoshinoBot 重启；未获确认前不执行发布动作。

### 2026-12-31 pcr-account v0.3.4 与 pcr-friends 依赖 pin

- 用户要求修复“pcr-friends 按版本号引入 pcr-account”的发布链路：在修复提交 `1f50d4a` 之上发布 pcr-account 0.3.4（release commit `ceb7be1`，annotated tag `v0.3.4` 已在本地创建，尚未 push；CHANGELOG 与 README 已更新）。
- pcr-friends `requirements.txt` 与 README 已固定 `pcr-account @ git+https://github.com/cofedream/pcr-account.git@v0.3.4`（commit `ae29f50`）。
- HoshinoBot `.venv` 已重新以 editable 方式安装本地 pcr-account 0.3.4（版本 0.3.4、`pip check` 通过）；`pcr-account` 211 passed、`pcr-friends` 71 passed、`tests/test_pcr_friends_compat.py` 3 passed。
- 待用户确认：push pcr-account `main` + `v0.3.4` tag、push pcr-friends `main`（远端 tag 存在后 `pip install -r requirements.txt` 才能按 v0.3.4 安装）；重启运行中的 HoshinoBot 进程。

### 2026-12-31 推送结果与远端合并

- 用户确认后已推送：pcr-account `main`（合并远端台服引继功能提交 `7088dfb` 后的 merge commit `13adb01`，tag `v0.3.4` 指向发布提交 `ceb7be1`）；pcr-friends `main`（`ae29f50`）；HoshinoBot 文档提交（`359575b`）。
- 推送 `pcr-account main` 时远端已有 `7088dfb feat(tw)`，按 merge 集成：CHANGELOG 保留 `Unreleased`（台服引继）在上、`0.3.4`（好友空响应修复）在下；`v0.3.4` tag 仍是不含台服引继功能的修复发布。
- 合并后回归：pcr-account `297 passed, 2 skipped`（另有既有的 `test_shared_tw_http_client_uses_tls_verification` 在本会话代理环境变量下失败，干净的 `origin/main` 上同样失败，与本次改动无关）；pcr-friends `71 passed`；HoshinoBot 兼容 `3 passed`；kanna 测试仅既有 `test_kanna_command_matrix_runs_offline` 失败。
- 远端 tag `v0.3.4` 已可安装；HoshinoBot `.venv` 为 editable 本地 0.3.4（含合并后的代码）；运行中的 bot 进程仍需重启。
