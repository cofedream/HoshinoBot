# 02 — pcr-account 重登pcr 强制重登指令

Status: resolved
Type: task
Blocked by: —
Repo: pcr-account

## 交付什么

在 pcr-account 的账号管理插件壳中新增 `重登pcr` 指令，作为顶号后的人工恢复入口：只操作发送者的默认绑定账号，强制重登，群聊和私聊都可用，不做二次确认。该指令属于账号层，不包含任何好友业务。

## 验收标准

- [x] 账号管理 Service 注册 `重登pcr`，群聊和私聊都能触发；私聊入口按现有 pcr-account 全局 `on_command` 方式注册。
- [x] 指令解析发送者的默认账号；没有绑定账号时给出与现有账号管理一致的明确提示，不调用登录。
- [x] 有默认账号时调用 `AccountService.query(account, is_force=True)`；登录成功与失败都给用户可见的反馈，失败详情写日志。
- [x] 只注册 `重登pcr` 一个命令名；不注册 `登录`、`重登`、`重新登录` 别名。
- [x] 账号管理帮助文本包含 `重登pcr` 的说明，明确写“会顶掉正在游戏的你”；不新增单独的帮助指令。
- [x] 不改变现有绑定、查看、切换默认、解绑、上传文件指令的行为。
- [x] 新增离线测试，使用假账号服务和假客户端覆盖：群聊/私聊触发、默认账号解析、`is_force=True`、无绑定提示、成功/失败反馈、帮助文本；不进行真实登录。
- [x] 现有 pcr-account 测试全部通过；README 记录该指令的用途、入口与顶号风险。

## 备注

- 好友指令遇到 `SessionTakenOverError` 时只会提示用户使用 `重登pcr`，不会自己强制重登；此工单必须与好友功能在同一 pcr-account 版本中可用。
- 与 [01](01-pcr-account-friend-protocol.md) 同在 pcr-account 仓库，开发时注意 `service.py` 与 README 的合并冲突；两者可并行，最终由集成验证统一检查。
- 设计依据见 [spec](../spec.md) 的「登录与顶号」。

## Comments

### 2026-12-29 合并完成

- 工单分支 `ticket/02-pcr-friends-relogin`（`23aa1c5`，已基于 `00d95d7`）已用 `git merge --no-ff` 合并到集成分支 `feat/pcr-friends`，无冲突；merge commit `17a31a5`（父提交 `00d95d7` + `23aa1c5`）。
- 集成 worktree 全量测试：`/home/coffee/Projects/github/pcr-account/.venv/bin/python -m pytest -q` → `187 passed, 2 skipped, 31 subtests passed`。
- 关键交付：`service.py` 的账号管理 Service 注册群聊全匹配 `重登pcr` 与全局 `on_command("重登pcr")` 私聊入口（非私聊直接返回，交给 Service 触发器）；只解析发送者默认账号并调用 `AccountService.query(account, is_force=True)`；无绑定复用 `NOT_BOUND_TEXT` 提示且不调用登录；成功返回 `format_relogin_done`，失败返回 `重登失败：<原因>` 并把 traceback 写日志；帮助文本 `sv_help` 增加 `重登pcr` 说明并写明“会顶掉正在游戏的你”；`texts.py` 抽出 `NOT_BOUND_TEXT`、新增 `format_relogin_done`，`lib/pcr_account/__init__.py` 导出；README 更新指令列表、用途/入口/顶号风险与测试清单；`tests/test_relogin_command.py` 离线覆盖群聊/私聊触发、默认账号解析、`is_force=True`、无绑定提示、成功/失败反馈与日志、帮助文本及无 `登录`/`重登`/`重新登录` 别名。
- 范围核对：diff 仅 5 个文件（`README.md`、`lib/pcr_account/__init__.py`、`lib/pcr_account/texts.py`、`service.py`、`tests/test_relogin_command.py`），未加入任何好友业务；现有绑定/查看/切换默认/解绑/上传文件指令行为未变（`NOT_BOUND_TEXT` 抽取后文案逐字一致）。
