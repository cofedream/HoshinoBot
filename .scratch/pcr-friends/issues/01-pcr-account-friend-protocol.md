# 01 — pcr-account 好友协议模型与客户端方法

Status: resolved
Type: task
Blocked by: —
Repo: pcr-account

## 交付什么

在 pcr-account 的 `pcr_client` 协议层补齐好友状态机所需的请求/响应模型和 `BaseClient` 便捷方法，供 pcr-friends 通过 `client.friend_*()` 调用。只加入本次好友查询和写操作会用到的端点；不加入好友指令、好友状态机或 `pcr_account` 账号层改动。

端点：

- 查询：`friend/friend_list`、`friend/pending_list`、`friend/request_list`
- 写操作：`friend/request`、`friend/accept`、`friend/reject`、`friend/cancel`、`friend/remove`

## 验收标准

- [x] `request.py` 新增对应 Request 类：三个查询请求不带参数；五个写操作请求携带 `target_viewer_id`；URL 与协议一致。
- [x] `response.py` 新增对应 Response 类：`friend_list` / `pending_list` / `request_list`、`friend_num`、`campaign_target_list` 按 autopcr 模型字段解析；`friend/request` 响应解析 `favorite_unit`；写操作响应为空模型。
- [x] 复用现有公共模型 `FriendInfo`、`CampaignTarget`、`UnitDataForView`，不复制一套好友数据结构。
- [x] `BaseClient` 增加与上述端点对应的便捷方法：`friend_list`、`friend_pending_list`、`friend_request_list`、`friend_request`、`friend_accept`、`friend_reject`、`friend_cancel`、`friend_remove`，按现有 `callapi` + `parse_obj` 模式实现。
- [x] 不加入 `friend/search`、好友对战、好友任务、支援位等本次范围外的协议模型。
- [x] 不改变 `pcr_account` 现存 API、现有请求/响应行为以及既有测试结果。
- [x] 新增测试覆盖：请求 URL、请求序列化（含 `target_viewer_id`）、响应解析、空响应、便捷方法转发、错误原样抛出；全部离线、不联网、不需要真实凭据。
- [x] pcr-account 全量测试通过；README 记录新增好友协议能力，并注明台服未验证、平台限制由 pcr-friends 负责。

## 备注

- 字段可对照 autopcr 的 `friend/*` 生成模型，但不要引入 autopcr 依赖或复制 autopcr 的整套请求基类。
- 设计依据见 [spec](../spec.md) 的「协议与平台」。本工单是 pcr-friends 查询/写命令工单的前置。
- 真实 B 服响应结构与 `pending_list`/`request_list` 方向尚未验证，实现不得把未确认的字段语义写死到账号层或文档承诺中。

## Comments

### 2026-12-29 合并完成

- 工单分支 `ticket/01-pcr-friends-protocol`（`44e90f8`）已用 `git merge --no-ff` 合并到集成分支 `feat/pcr-friends`，无冲突；merge commit `00d95d7`。
- 集成 worktree 全量测试：`/home/coffee/Projects/github/pcr-account/.venv/bin/python -m pytest -q` → `181 passed, 2 skipped, 31 subtests passed`。
- 关键交付：`lib/pcr_client/request.py` 新增 8 个 Request（3 个无参查询 + 5 个带 `target_viewer_id` 的写操作）；`lib/pcr_client/response.py` 新增对应 Response（响应字段与 autopcr 生成模型逐项一致，写操作响应为空模型）；`lib/pcr_client/base.py` 新增 8 个 `friend_*` 便捷方法；`tests/test_friend_protocol.py` 覆盖 URL、序列化、响应解析、空响应、方法转发与错误原样抛出；README 记录好友协议能力、台服未验证及平台限制归属 pcr-friends。
- 范围核对：未加入 `friend/search`、好友对战、好友任务、支援位等范围外协议；未改动 `pcr_account` 既有 API 或行为。
