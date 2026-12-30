# 01 — pcr-account 维护分类与登录会话语义

Status: resolved
Type: task
Blocked by: —
Repo: pcr-account

## 交付什么

在 `pcr_client` 中把游戏维护响应从会话失效/凭据续期中分离出来：命中维护错误码（101、2700–2999）或维护文案时抛带可读文案的 `MaintenanceError`，不标记客户端/共享登录会话失效，不进入 `NeedRefreshError`/续期/过码路径；`check_maintenance()` 对无开服时间的维护文案容错。补齐协议层、共享会话层与会话层的离线测试，并在 README 记录维护语义。

## 验收标准

- [x] 导出 `is_maintenance(result_code, title="", message="") -> bool`：`result_code` 为 101 或 2700–2999，或 `title`/`message` 含「维护」时为真；接受 `CuteResultCode` 枚举与整型；普通业务错误、201/4/6002、「回到标题界面」为假。
- [x] `MaintenanceError` 支持 `open_time` 与 `detail`：有开服时间时文案为 `游戏维护中，预计 {open_time} 开服`，无时间时为 `游戏正在维护中，请耐心等待维护完成。`；保留原位置参数表示开服时间的兼容。
- [x] `BCRClient.callapi` 与 `TWClient.callapi` 在 `server_error` 分支先判维护：抛 `MaintenanceError`，不置 `session_invalid`，不 `invalidated` 共享登录会话，日志写 WARNING 不写 ERROR；维护判定优先于 `session_error_may_be_business` 与 `is_session_expired`。
- [x] `check_dangerous` 遇到维护 `ApiException` 时抛 `MaintenanceError`，不再转成 `NeedRefreshError`；`sdk_login` 返回 `result_code=101` + `status=3` + 标题「维护」时 `login()` 不会触发账密续期或过码。
- [x] `check_maintenance()` 的 `maintenance_message` 含开服时间时给出带时间的维护错误；不含时间时给出通用文案，不抛 `AttributeError`。
- [x] `ClientSession` 在 `login()` 抛 `MaintenanceError` 时不调用 `get_access_key`、不写本地缓存、不发布共享会话，异常原样上抛。
- [x] 真会话失效（201 / 4 / 6002、回到标题界面）与普通业务错误仍保持现有分类与日志级别。
- [x] 新增/扩展测试全部离线通过；pcr-account 全量测试通过。
- [x] README 的「登录缓存与顶号保护」补充维护语义：维护不是会话失效、不触发续期/过码、`source_ini` 不保证带维护标记。
- [x] 不修改版本号、CHANGELOG、tag、消费方依赖 pin；改动提交在 `fix/pcr-maintenance-classification` 分支。

## 备注

- 设计依据见 [spec](../spec.md) 的「实现决策」「测试决策」。
- 不新增维护查询接口；不改过码、重登策略与共享会话锁逻辑。
- 现有 `is_session_expired` 的判定保持兼容，调用方须先判维护。

## Comments

### 2026-12-30 领取

- 由 pcr-account 实现者领取，分支 `fix/pcr-maintenance-classification`。

### 2026-12-30 完成

- 提交：`33ec98e fix(pcr-client): 维护响应不当作会话失效或凭据过期`（`fix/pcr-maintenance-classification`，工作区干净）。
- 测试：`cd /home/coffee/Projects/github/pcr-account && .venv/bin/python -m pytest -q` → `208 passed, 2 skipped, 34 subtests passed`（2 个 skip 为既有联网 functional 用例，离线预期跳过）。
- 关键交付：`errors.py` 新增 `is_maintenance` 与 `MaintenanceError(open_time=None, detail="")`；`apiclient.py` 的 `BCRClient.callapi`/`TWClient.callapi` 先判维护（不置 `session_invalid`、不 `lease.invalidate()`、WARNING 非 ERROR、`except (ApiException, MaintenanceError): raise` 避免堆栈日志），`check_dangerous` 维护 `ApiException` 兜底不再转 `NeedRefreshError`，`check_maintenance` 无开服时间容错；`__init__.py` 导出 `is_maintenance`；测试覆盖 `test_client.py`（分类/文案/BCR/TW/`check_dangerous`/`check_maintenance`）、`test_shared_bcrclient.py`（共享会话保持有效）、`test_session.py`（不续期/不缓存/不发布）；README 记录维护语义。
- 复核（工单 03）：逐项通过；离线 smoke 确认 `101 + status 3 + 标题「维护」` 抛 `MaintenanceError`、不抛 `SessionExpiredError`、不调用 `get_access_key`、共享会话不被 `invalidated`；真实会话失效与普通业务错误分类不变。
- 备注：`probe_client`/`check_client` 对 `MaintenanceError` 的重试与转换未扩展（低风险遗留，见 spec 的已知低风险遗留）；`pcr_account.session` 无需改动，已由测试锁定。
