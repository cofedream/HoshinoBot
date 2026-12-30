# 维护响应不当作会话失效或凭据过期

- **Status**: 已发布 pcr-account v0.3.3（2026-12-30）；消费方 pin 已同步
- **Issue tracker**: HoshinoBot 本地 Markdown tracker（`.scratch/pcr-maintenance/`）
- **代码分支**: `pcr-account`、`pcr-friends` 各自 `fix/pcr-maintenance-classification`
- **领域文档**: `pcr-account` 的 `README.md`、`GLOSSARY.md`、`docs/adr/0001`、`0003`、`0004`
- **术语**: 游戏登录会话、共享登录会话、顶号、每日重置、登录凭据、强制重登（沿用 pcr-account GLOSSARY）

## 问题陈述

2026-12-30 11:20 B服维护期间，`pcr-friends` 的一次好友查询进入登录流程。`tool/sdk_login` 返回：

- `data_headers.result_code = 101`（`RESULT_CODE_MAINTENANCE_COMMON`）
- `server_error = {"status": 3, "title": "维护", "message": "现在正在维护。\n请耐心等待维护完成。"}`

`pcr_client` 先按 `status == 3` 判定为会话失效：`is_session_expired` 返回真，`callapi` 抛 `SessionExpiredError` 并置 `session_invalid`、把共享登录会话标记失效；`check_dangerous` 又把任意 `ApiException` 包成 `NeedRefreshError`；`ClientSession._perform_login` 收到 `NeedRefreshError` 后用保存的 B 站账密调用 `get_access_key` 续期（触发过码/排队），再次登录仍被维护拦截，形成重复登录与过码循环，日志是 ERROR 堆栈和 `api failed`。

登录前已有 `check_maintenance()` 请求 `source_ini/get_maintenance_status`，但 B 服这次维护期间该接口返回 `result_code: 1`、`login_stop: 0`、无 `maintenance_message`（2026-12-30 11:26、11:56 实测），因此放行。对 APK 11.7.2 的检查确认：客户端仍保留 `source_ini/get_maintenance_status`、`Cute.CheckMaintenance`、`ApiType.CheckMaintenance`、`CuteNetworkDefine.RESULT_CODE_MAINTENANCE_COMMON/FROM/TO`、`maintenance_message`、`maintenance_end_time`、`maintenance_popup_type`、`login_stop` 等；维护检查没有从客户端移除，`source_ini` 的响应也不是唯一或可靠信号。

`MaintenanceError` 已存在但只在 `check_maintenance()` 里按“有开服时间”构造，且无捕获点；`re.search(...).group()` 在文案没有时间时会抛 `AttributeError`。维护响应仍会落进会话失效/续期路径。

## 方案

1. **先判维护，再判会话失效**（`pcr_client`）。
   - 维护判定：`result_code` 为 `101`（`RESULT_CODE_MAINTENANCE_COMMON`）或在 `2700..2999`（`RESULT_CODE_MAINTENANCE_FROM..TO`），或 `server_error.title`/`message` 含「维护」。
   - 在 `BCRClient.callapi` 与 `TWClient.callapi` 的 `server_error` 分支最先判定：命中则抛 `MaintenanceError`；不置 `session_invalid`、不把共享登录会话标成 `invalidated`、不写 ERROR（写一条 WARNING）。
   - `check_dangerous` 的 `ApiException` 兜底也先识别维护，避免任何路径把维护转成 `NeedRefreshError`。
   - 会话层不捕获 `MaintenanceError`：`_perform_login` 只对 `NeedRefreshError` 续期，因此维护错误原样上抛，不调用 `get_access_key`、不触发过码/重登。
2. **让 `MaintenanceError` 自带可读文案**。
   - 有开服时间：`游戏维护中，预计 {open_time} 开服`；
   - 没有开服时间：`游戏正在维护中，请耐心等待维护完成。`
   - `open_time` 与 `detail` 作为属性保留；`check_maintenance` 的文案解析对“没有时间/无匹配”容错，不再崩溃。
3. **`pcr-friends` 指令层明确提示**。
   - `format_error` / `format_write_error` 对 `MaintenanceError` 直接返回其文案，不加“查询失败/操作失败”前缀；
   - 好友插件壳在维护时记一行 WARNING，不再 `logger.error(traceback)`；
   - 查询与写命令都覆盖。
4. **不把 `source_ini` 维护状态当作唯一依据**；不依赖 `login_stop`（本次维护期间仍为 0，语义未确认），不新增维护查询接口。

## 用户故事

1. 作为 bot 使用者，维护期间发好友查询/写命令，收到明确的维护提示（有开服时间时附带时间），而不是“会话失效/重连”。
2. 作为 bot 使用者，维护期间不会反复被要求过码、排队或重登。
3. 作为部署者，维护期间的日志只有简短 WARNING，不再刷 `api failed` 和 ERROR 堆栈。
4. 作为部署者，维护错误不会把共享登录会话标成 `invalidated`，不误判顶号。
5. 作为维护者，真正的会话失效（201 / 4 / 6002、回到标题界面，且不含维护文案）仍走 `SessionExpiredError`/顶号语义。
6. 作为维护者，普通业务错误仍走 `ApiException`，不被误判为维护。
7. 作为维护者，`MaintenanceError` 的两种文案和 `check_maintenance` 无时间场景有离线测试。
8. 作为维护者，现有 pcr-account、pcr-friends、kanna 测试不回归。

## 实现决策

- 维护错误码与客户端 11.7.2 的 `CuteNetworkDefine` 保持一致（101、2700–2999）；文字兜底只检查 `server_error.title`/`message` 中的「维护」。不改 `is_session_expired` 的既有判定，由调用方先判维护。
- 新增公开函数 `pcr_client.is_maintenance(result_code, title="", message="") -> bool` 并导出；接受枚举或整数 `result_code`。
- `MaintenanceError(open_time=None, detail="")`：沿用第一个位置参数表示开服时间；`str()` 按上述两种文案生成。
- `BCRClient.check_maintenance()` 解析 `maintenance_message` 中的 `YYYY-MM-DD HH:MM:SS`；匹配不到时间仍抛 `MaintenanceError`，不抛 `AttributeError`。
- 维护响应优先于 `session_error_may_be_business` 的「预期业务错误」分支；维护时日志为 WARNING。
- `pcr-friends` 用 `isinstance(exc, MaintenanceError)` 判断并返回 `str(exc)`；插件壳在通用 `except Exception` 之前处理 `MaintenanceError`。维护文案的精确格式由 pcr-account 负责，pcr-friends 测试断言“原样返回 `str(exc)`”，避免跨仓库锁死文案。
- 不改 autopcr 自带协议客户端、pcr-query、kanna 的业务/重登策略；只通过共享的 `MaintenanceError` 文案让既有兜底可读。
- 版本号、CHANGELOG、tag、push、消费方依赖 pin 不在本次范围；改动留在各仓库同名修复分支。

## 测试决策

- 全部离线，不联网、不使用真实凭据。
- `pcr-account`：
  - `is_maintenance`：101、2700、2999、标题/消息含「维护」为真；201/4/6002、普通 102 错误、status 3 且「回到标题界面」为假。
  - `BCRClient.callapi`：维护响应（101 + status 3 + 标题「维护」，以及 2700–2999）抛 `MaintenanceError`，不抛 `SessionExpiredError`，`session_invalid` 为 False；共享会话不被 `invalidated`；日志 WARNING 而非 ERROR。
  - `check_dangerous`：维护 `ApiException` 不转成 `NeedRefreshError`。
  - `check_maintenance`：有开服时间 → 含时间文案；无时间 → 通用文案且不崩溃。
  - `ClientSession`：`login()` 抛 `MaintenanceError` 时不调用 `get_access_key`、不写缓存、不发布会话，异常原样上抛；共享会话保持原样。
  - 真会话失效与普通业务错误分类保持原结果。
- `pcr-friends`：
  - `format_error` / `format_write_error` 对 `MaintenanceError` 返回其 `str`，不带标签前缀；普通错误仍带标签。
  - 插件壳处理维护异常时不写 ERROR 堆栈（日志为 WARNING），查询与写命令都返回维护文案。
- 回归：pcr-account 全量 pytest、pcr-friends 全量 pytest、kanna 全量 unittest；如环境允许，跑 HoshinoBot 现有相关离线用例。

## 不在本次范围

- `source_ini/get_maintenance_status` 或 `login_stop` 的语义确认与接口改造；新增专门的维护查询接口或缓存。
- autopcr 自带协议客户端、pcr-query、台服独立行为；kanna 的业务与监控策略改动。
- 统一过码流程；新增/修改重登与顶号策略。
- 版本号、CHANGELOG、tag、push、PR、发布与消费方依赖 pin 更新。
- 其他插件的日志降噪与报错文案统一（本次只处理 pcr-friends 观察路径）。

## Comments

### 2026-12-30 启动

- 已确认 APK 11.7.2 仍保留维护相关端点/字段；实测 B 服维护期间 `source_ini` 无维护标记，而 `tool/sdk_login` 返回 `result_code=101` + `status=3` / 标题「维护」。
- 工单 01（pcr-account）与 02（pcr-friends）并行；03 独立复核。

### 2026-12-30 实现与验证

- pcr-account：`33ec98e fix(pcr-client): 维护响应不当作会话失效或凭据过期`（分支 `fix/pcr-maintenance-classification`）。新增 `is_maintenance`；`MaintenanceError(open_time, detail)` 两种可读文案；`BCRClient.callapi`/`TWClient.callapi` 先判维护，不置 `session_invalid`、不 `invalidate` 共享会话、记 WARNING；`check_dangerous` 兜底不再转 `NeedRefreshError`；`check_maintenance` 无开服时间不崩溃；README 记录维护语义；`pcr_account.session` 无需改动（`_perform_login` 只对 `NeedRefreshError` 续期，维护错误原样上抛）。
- pcr-friends：`6543bbf fix(pcr-friends): 维护错误直接返回可读提示并降噪日志`（同名分支）。`format_error`/`format_write_error` 对 `MaintenanceError` 原样返回 `str(exc)`（空串回退通用文案），不加标签前缀；插件壳 `_answer`/`_answer_write` 在通用异常前单独捕获维护，只记一行 WARNING，不写 ERROR 堆栈；README 补维护说明。
- 验证结果：pcr-account `208 passed, 2 skipped, 34 subtests passed`；pcr-friends `71 passed`；kanna `Ran 254 tests — OK`；HoshinoBot `tests/test_pcr_friends_compat.py` `3 passed`（设置 `HOSHINO_PCR_FRIENDS_ROOT`/`HOSHINO_PCR_ACCOUNT_ROOT`）。
- 独立复核（工单 03）通过：离线 fake `101 + status 3 + 标题「维护」` 下 `BCRClient.callapi` 抛 `MaintenanceError`、`session_invalid=False`、共享会话保持有效、日志仅 WARNING；`ClientSession` 不调用 `get_access_key`、不写缓存、不发布会话；同 `status 3` 但「回到标题界面」仍为 `SessionExpiredError`/`session_invalid=True`；`check_dangerous` 的维护 `ApiException` 不会再变成 `NeedRefreshError`。
- 已知低风险遗留（本次范围外，未改）：`probe_client` 仍把 `MaintenanceError` 当普通异常重试，极端边界（登录成功后、`load_index` 探活时刚好进入维护）会由 `check_client` 返回 `None` 并转成 `UnknowError`；kanna `start_monitor_session` 对任意异常会 `is_force=True` 重试一次（维护时只多发一次登录请求，不会过码循环）；kanna/pcr-account 壳等其它插件的通用异常日志仍可能输出堆栈。均不违反本次工单验收。
- 发布状态：修复分支已 `--no-ff` 合并到 main 并推送；未修改版本号、CHANGELOG、消费方依赖 pin，未 tag/PR。

### 2026-12-30 合并、推送与分支清理

- 合并到 main 并推送 origin/main：
  - pcr-account：`dec0815 Merge fix/pcr-maintenance-classification: 维护响应不当作会话失效或凭据过期`（内容提交 `33ec98e`）；
  - pcr-friends：`da80d66 Merge fix/pcr-maintenance-classification: 维护错误直接返回可读提示并降噪日志`（内容提交 `6543bbf`）；
  - HoshinoBot tracker：`0378742 docs(pcr-maintenance): 记录维护识别修复的 spec、工单与验证结果`。
- 删除本地已合并/等价冗余分支：
  - pcr-account：`fix/pcr-maintenance-classification`、`feat/pcr-friends`、`feat/shared-login-session`、`fix/clan-top-session-false-positive`、`ticket/01-pcr-friends-protocol`、`ticket/01-shared-session-core`、`ticket/02-pcr-friends-relogin`；
  - pcr-friends：`fix/pcr-maintenance-classification`、`feat/pcr-friends`、`ticket/03-pcr-friends-query`、`ticket/04-pcr-friends-write`；
  - HoshinoBot：`dsh-ade6a977-81b7`、`fix/priconne-default-off-news-comic`、`feat/pcr-friends`、`ticket/05-hoshinobot-integration`（后两者提交已以等价补丁在 main，`git cherry` 全为 `-`）；
  - 顺带清理 autopcr、kanna_connection_redive_2、pcr-query 中已合并进 main 的冗余分支；pcr-query 未合并的 `dsh-dc76a171-dcda` 保留。
- 未升 pcr-account 版本、未打 tag、未更新消费方依赖 pin；运行中的 HoshinoBot 已由用户重启确认提示正常。

### 2026-12-30 v0.3.3 发布

- pcr-account：`1fe3a3d chore(release): 发布 pcr-account 0.3.3`；annotated tag `v0.3.3`（tag object `0c2f16d`，指向 `1fe3a3d`），`main` 与 tag 已推送 origin；`pyproject.toml`、`CHANGELOG.md`、`README.md` 同步到 0.3.3。
- 消费方 pin 已统一到 `pcr-account v0.3.3` 并推送 origin/main：
  - kanna：`8c04006 chore(deps): pcr-account 升级到 v0.3.3`（README 同步）；
  - autopcr：`98072f0 chore(deps): pcr-account 升级到 v0.3.3`（README 同步，说明 0.3.3 的维护识别）；
  - pcr-friends：`6388cdf chore(deps): 固定 pcr-account v0.3.3`（新增 pin，README 去掉待固定说明）；
  - pcr-query：`ba49654 chore(deps): pcr-account 升级到 v0.3.3`（README 同步）。
- HoshinoBot：`.venv` 已从 tag 安装 `pcr-account 0.3.3`（不再 editable 指向 0.3.2；`pip check` 通过、`pcr_client.__version__ == 0.3.3`）；README 的第 9 节扩展模块说明更新为 `pcr-account` v0.3.3 已发布、`pcr-friends/requirements.txt` 已固定该版本。
- 测试与兼容性（均离线，消费方测试使用 venv 中安装的 `pcr-account 0.3.3`）：pcr-account `208 passed, 2 skipped, 34 subtests passed`；pcr-friends `71 passed`；pcr-query `217 passed`；kanna `Ran 254 tests — OK`；autopcr `66 passed, 23 subtests passed`；HoshinoBot `tests/test_pcr_friends_compat.py` `3 passed`。pcr-query 推送时一并包含此前本地未推送的 `43d64f5`、`39e0845` 两个提交；kanna/autopcr 推送时也包含此前各自 ahead 的 `7a68d22`/`dcd60f4`。
- 说明：未创建 pcr-friends 仓库 tag；pcr-friends 的真实写操作与 `pending_list`/`request_list` 方向仍待工单 06 人工验证；运行中的 bot 需下次重启后才会从 tag 安装的包加载（代码内容与当前生效的修复一致）。
