# 02 — autopcr 采用并发布共享登录会话

Status: resolved
Type: task
Blocked by: 01
Repo: autopcr

## 交付什么

让 autopcr 的已关联账号接入 pcr-account 的**共享登录会话**：请求前**采用**共享会话、响应后**发布**新状态；共享会话有效时跳过完整的 B 站/SDK 登录，但仍执行填充 `datamgr` 所需的初始化请求；没有可复用共享会话时按 autopcr 原流程登录并在成功后发布会话。交付后，与 autopcr 共用同一**游戏角色**的另一个客户端（如 kanna）能够采用 autopcr 的会话，不再被 autopcr 的重复登录顶掉。

## 验收标准

- [ ] 已关联 pcr-account 的 autopcr 账号，在共享会话有效时，不执行 B 站/SDK 完整登录，但继续执行 `LoadIndex` / `HomeIndex` 等初始化请求来填充本地数据；本地登录标记被正确置为已完成。
- [ ] 没有共享会话、共享会话已过期或尚未登录时，仍按 autopcr 原有流程登录；成功后把 `viewer_id`、每日重置时间和会话头发布到共享会话。
- [ ] autopcr 的每次游戏请求都在共享锁内采用当前会话并在响应后回写更新（包括返回错误但已更新会话头的响应）；与共享登录锁配合，不与其他客户端交错。
- [ ] 用第二个假客户端模拟 kanna/其他插件：在 autopcr 登录或刷新会话后，该客户端下一次请求采用到最新会话，且不会发生第二次登录。
- [ ] 未关联 pcr-account 的旧 autopcr 本地账号、pcr-account 不可用时的旧凭据路径保持原行为。
- [ ] 新增 autopcr 测试，使用假 SDK、假共享会话与假请求/传输，不联网、不使用真实凭据；现有相关测试与依赖不回归。

## 备注

只实现会话的共享、采用、发布与有效会话复用；顶号后的自动重试保护、定时任务/手动网页动作的重登规则由工单 03 交付。不要在该工单中引入暂停状态、通知机制或统一验证码流程。

## Comments

### 2026-12-25 完成

- 实现分支 `ticket/02-autopcr-shared-session`（基于 autopcr 集成分支 `feat/shared-login-session` 的 `81c95db`），提交 `fced1af`、`30ff977`。
- 合并提交 `da61ee4` 以 `--no-ff` 进入 autopcr 集成分支；无冲突，合并后工作区干净，未带入 main 的未提交 httpserver/validator/accountmgr 改动。
- 测试（指向 pcr-account 集成分支 lib）：`PYTHONPATH=.:/home/coffee/Projects/github/_worktrees/shared-login-session/pcr-account-integration/lib /home/coffee/Projects/github/HoshinoBot/.venv/bin/python -m pytest -q` → `26 passed, 2 subtests passed`。旧 0.2.0 回退路径：`22 passed, 4 skipped`。
- 关键交付：autopcr 有效共享会话跳过 B站/SDK 完整登录并保留初始化请求；无会话/过期走原登录并发布；每请求在共享锁内采用/回写；为工单 03 留下 `_allow_relogin_after_invalidated`、`_handle_shared_session_invalid` 等策略接缝。
