# 01 — 共享游戏登录会话核心（pcr-account）

Status: resolved
Type: task
Blocked by: None (can start immediately)
Repo: pcr-account

## 交付什么

在 pcr-account 中交付完整的**共享登录会话**核心：按**游戏角色**和服务器保存会话状态与串行锁，提供通用的采用/发布与登录权接口；接入 pcr-account 的客户端缓存和 `BCRClient`，使有效会话可被直接采用、登录结果可发布、后续响应可回写；并按 ADR 0004 实现顶号、每日重置、强制重登和网络错误的语义。交付后，其他仓库可以通过公开接口接入，而不需要依赖 `BCRClient` 类型。

## 验收标准

- [ ] 共享会话状态保存游戏会话头（`SID` 头值、`REQUEST-ID`、`DEVICE-ID`、`APP-VER`、`MANIFEST-VER`、`RES-KEY`）、`viewer_id`、`expires_at`、`invalidated`；以 (`viewer_id`, `platform`) 为键，仅覆盖 B服/渠道服。
- [ ] 同一**游戏角色**被多个用户绑定/多个客户端使用时共用一份；登录前 `viewer_id` 未知时用临时键串行，拿到 `viewer_id` 后合并到正式键。
- [ ] 每个共享会话的异步锁覆盖请求的“采用 → 发送 → 回写”和登录的“检查 → 登录 → 发布”；同一登录任务内的嵌套请求不会死锁；并发请求不会交错改写会话头。
- [ ] 共享会话由 `AccountService` 实例持有；通过进程级单例取服务的调用方共享同一份，独立创建的 `AccountService` 互相隔离。
- [ ] 提供通用共享会话接口：外部客户端可取得共享会话、在锁内采用/发布，并可取得登录权（检查会话状态、登录、发布），不依赖 `BCRClient`。
- [ ] 共享会话有效时，`ClientSession.query` 能创建或复用 `BCRClient` 并采用共享会话，不执行 B 站登录或完整游戏登录；没有共享会话或已过期时按原流程登录并发布新会话。
- [ ] 后续响应会把新会话头回写到共享会话；登录成功会发布最新会话并更新 `expires_at`、清除 `invalidated`；登录失败不得把会话误标为有效。
- [ ] 顶号（201 / 4 / 6002、“回到标题界面”、探活失败且未到每日重置时间）会把共享会话标记 `invalidated`；默认 `query` 抛出 `SessionTakenOverError` 且不自动重登；`is_force=True` 允许重登并发布。
- [ ] 每日重置过期（`expires_at` 已到）允许安全重登并清除失效标记；网络错误保留会话、不标记失效、不重登。
- [ ] 未接入共享会话的客户端（台服 `TWClient`、独立使用的 `pcr_client`、旧行为）不受影响。
- [ ] 现有测试全部通过；新增测试覆盖上述行为；README 记录共享会话的用法、接口与语义。
- [ ] 库的隔离测试仍通过：`pcr_client` / `pcr_account` 不 import hoshino / nonebot。

## 备注

设计依据见 pcr-account 集成分支中的 `GLOSSARY.md`、`docs/adr/0001`、`0003`、`0004`。本工单完成后，autopcr 与 kanna 的接入工单才可开始。

## Comments

### 2026-12-25 完成

- 实现分支 `ticket/01-shared-session-core`（基于 `feat/shared-login-session` 的 `bead687`），提交 `6fe2400`、`51a34b1`。
- 合并提交 `04e3006` 以 `--no-ff` 进入 pcr-account 集成分支 `feat/shared-login-session`；合并后的树与 `51a34b1` 一致，worktree 干净。
- 全量测试（pcr-account 集成分支 worktree）：`/home/coffee/Projects/github/pcr-account/.venv/bin/python -m pytest -q` → `155 passed, 2 skipped, 27 subtests passed`。
- 关键交付：共享会话状态/每会话可重入锁、临时键合并、`ClientSession`/`BCRClient` 采用与发布、顶号/每日重置/强制/网络错误语义、面向外部客户端的 `SharedSessions.request/login` 接口；README 已记录接口与语义。
