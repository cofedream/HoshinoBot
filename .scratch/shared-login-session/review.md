# Code review：插件共享游戏登录会话

- **固定点**：各仓库 `main`（pcr-account `4455c5a`、autopcr `81c95db`、kanna `a00c5ae`）
- **审查 head**：pcr-account-integration `04e3006`、autopcr-integration `e6160e7`、kanna-integration `a39949d`
- **Spec**：`.scratch/shared-login-session/spec.md`；工单 01–04。
- 两个审查轴彼此独立，不合并排序；下面是六个只读子代理的报告汇总。

## Standards

### pcr-account

- **文档与设计约定**：
  - ADR 0004 用“掉线”，与 GLOSSARY 中“顶号 / 每日重置 / 会话丢失”的词汇约定冲突；ADR 0004 / 0003 中有些“重新登录”实际指**强制重登**（GLOSSARY 将“重新登录”列为避免说法）。
  - README 226/391 行说共享会话“由 `AccountService` 实例持有”，实现却是 `ClientSession` 创建、再由 `AccountService` 用 `getattr`/`setattr` 挂回。文档与实现需要统一（建议由 `AccountService` 创建并注入 `ClientSession`）。
- **判断性 smell**：
  - Duplicated Code：`_use_shared` 与 `_reuse` 的探活/过期/失效/网络容错代码几乎相同，可提取 `_probe_cached`。
  - Repeated Switches：“expired → invalidated → valid”判定在 `_query_shared`、`_login_shared` 中重复，可下沉到 `SharedSessionState`。
  - Middle Man：`_session_expires_at` 只转发；`service.shared_session` 的 `getattr` 回退与 `ClientSession.shared_session` 重复。
  - Speculative Generality：`AccountService.__init__` 为自定义 session 假设做了 `getattr`/`setattr`/`except Exception: pass`；规范没有这个需求，建议构造器注入。
  - Feature Envy：`ClientSession` 大量读取 `SharedSessions` 内部状态决定“是否同一会话、可否复用”，建议下沉到共享会话模块。
  - Primitive Obsession / Data Clumps：`player=(viewer_id, platform)`、`key`/`account` 在多个方法间成组传递；`_mark_shared_invalidated` 参数总是一起出现。
  - Divergent Change / Shotgun Surgery：`ClientSession` 同时承担实例缓存与共享会话编排；`BCRClient.callapi` 同时承担协议与采用/发布/失效策略，顶号标记需要改两处。
  - Mysterious Name：`_detached` 实际含义是“登录中的嵌套请求，不采用/不发布”。
  - 附带观察（非 Fowler smell）：`forget`/`clear` 不清理 `_locks` / `_login_depth`，长期运行键只增不减。

### autopcr

- **文档标准**：README 只描述架构/运行方式，未规定编码规范，无硬性违规。README“目录结构”未列出新增 `tests/` 与 `pytest.ini`（文档同步建议）。
- **判断性 smell**：
  - Duplicated Code：`lease.adopt(headers)`、写 `viewer_id`、`binding.follow(lease)` 在 `sessionmgr.py` 出现 4 次；可提取 `_adopt_lease(lease)`。
  - Duplicated Code / Primitive Obsession：顶号 Error 的消息字符串多处硬编码；“当前任务执行中会话已失效…”重复；`clientpool.py` 仍硬编码 6002/4 与“回到标题界面”，应复用 `is_session_expired_error`。
  - Data Clumps / Primitive Obsession：`_task_active/_task_ready/_startup_relogin_allowed` 三个布尔总成组表示一个生命周期状态，可合成小状态类型。
  - Shotgun Surgery / Repeated Switches：重登策略判断（`invalidated && !expired`、`_task_executing`、`state is None`）散落在 `sessionmgr.py` 三组分支与 `clientpool.py`；改一条规则要改 5 处。
  - Speculative Generality / Middle Man：`_allow_relogin_after_invalidated(self, state)` 忽略 state 参数、只转发 `_startup_relogin_allowed`；`sharedsession.py` 的公开 `expires_at_from_daily_reset` 只是私有实现转发。
  - Duplicated Code（测试）：`make_binding` 在 3 个测试文件重复；`login_publishes`、`RecordingChain` 重复；测试读写私有字段 `_task_active/_task_ready/_startup_relogin_allowed`，耦合内部实现。
  - Feature Envy（轻微）：`PreRequestHandler` 读取 `session._logged`/`login_uid` 并重复 uid 登记逻辑。

### kanna

- **文档标准**：新测试不启动 bot、不联网、只在 kanna 测自己的逻辑，符合 readme 的开发/测试约定，无硬性违规。
- **依赖约定缺口（需确认）**：readme/requirements 固定 pcr-account `v0.2.0`，升级靠改 tag；但新代码依赖只有集成分支才有的 `service.shared_session`。旧版下有 `getattr` 回退不会崩，但共享会话读取会静默失效。本次按 spec 不更新 pin，应在最终发布说明中明确需要新 pcr-account 版本。
- **判断性 smell**：
  - Duplicated Code（最重）：`ensure_client` / `renew_session_on_error` 在 `clanbattle/model.py:156-200` 与 `jjckiller/model.py:77-113` 几乎逐行相同；两个 `__aexit__` 的恢复分支和轮询入口也重复；可提取共享的会话恢复对象/函数。
  - Duplicated Code / Repeated conditional：`session_kwargs` 与台服判断在 `clanbattle/__init__.py:155-159`、`jjckiller/__init__.py:66-70`、`account.py:62` 重复。
  - Primitive Obsession：恢复结果用裸字符串 `"recovered"/"taken_over"/"alive"/"unavailable"`，调用方用字符串级联；`"alive"` 名字容易误解（实际含网络错误待重试）。
  - Data Clumps：`account` 与 `client_provider` 总是成对传递/保存。
  - Duplicated Code（测试）：`load_methods` / `registry_stub` 复制自 `test_monitor_lifecycle.py`；`_async_value` 与 `test_support_auto_refresh.py` 重复。
  - Speculative Generality（轻）：恢复路径大量 `getattr(obj, "ensure_client"/"renew_session_on_error"/"client_provider", None)` 兼容分支；可收敛成单一兼容边界并更新测试 stub。

## Spec

### pcr-account

- **缺失/部分**：
  - **临时键与正式键各有一把锁，登录没有真正串行**。`_acquire` / `_login_depth` 只针对单个 key；`_merge_pending` 不检查当前状态直接覆盖正式键。实测：pending-key 登录持锁期间，formal-key 登录可并发完成并发布；pending 登录发布 `viewer_id` 时会把正式键改回旧 SID。场景是新绑定（viewer_id 未知）`query(..., True)` 与另一 QQ 对同一角色的 kanna/autopcr 请求/登录并发。这与 spec 用户故事 11（同角色请求/登录串行）和用户故事 10（多 QQ 共用会话）冲突。现有测试只覆盖同键并发。
- **额外行为（scope creep）**：
  - 解绑时 `forget()` 清掉整个游戏角色的共享会话，会连带影响同一角色上其他 QQ 和插件的会话；spec/工单 01 没有要求这样做，README 还把这一语义写进了文档。
- **看似实现但有误**：
  - **发布会话绕过了锁**：`remember()` 调用同步 `SharedSessions.record()`，而 `record()` 不加锁、默认 `clear_invalidated=True`；`_finish_bind` 在锁外调用它。实测 `remember()` 可用旧 SID 覆盖新会话并把 `invalidated` 清成 False。虽然当前唯一调用点在 `check_client` 后没有 await、实际交错窗口小，但锁保证对公开 `record`/`remember` 不成立。
  - 次要：`_update_shared` 探活成功后没有先比较当前状态是否仍是同一份会话，就直接改写 `expires_at`；期间若有其他客户端发布了新会话，会用旧探活结果覆盖 `expires_at`。
- 其余符合：README、ADR、术语；新增测试覆盖有效会话跳过登录、顶号、每日重置、强制、网络错误、台服、实例隔离与单例共享；未改版本/tag。

### autopcr

- **缺失/部分，同时有误**：
  - **顶号尚未被标记时，定时任务启动不会一致地重登**。`_prepare_startup_session` 在首个真实请求前读快照，而 `request()` 在首个真实请求前已把 `_task_ready` 置真（`sessionmgr.py:407-419`）。若首个真实请求返回 6002，`_handle_shared_session_invalid` 按“任务执行中”直接抛 `PanicError`。而 `_logged=False` 的新客户端在同样的 6002 下走 `_ensure_login` 的复用初始化，会经 `_SharedSessionReuseFailed` 回退完整登录。同一个启动场景，池里已登录客户端（cron 常见）不重登，新客户端重登，结论相反。建议把任务的首个真实请求纳入启动窗口，或统一两条路径。
- **有误**：
  - **任务中途“共享会话仍有效、但本地已过期”时错误停止**。`clientpool.py:51` 的 `PreSessionHandler` 只按本地 `session_expire_time` 判断过期，而 `can_relogin_after_session_loss` 在 `_task_executing` 时为假直接返回 False；如果任务跨过每日重置期间 kanna 已重登并发布新有效会话，autopcr 下一请求仍会抛 `PanicError`；发送前检查按共享会话有效性判断，而 `_prepare_startup_session` 采用共享会话时也没把本地 `session_expire_time` 同步为共享的 `expires_at`。这违反验收 1（共享会话有效时复用）。若以验收 1 为准，应同步过期时间并按共享会话有效性判断；同时与验收 6（中途检测到掉线停止）的边界需要一致。
- **范围外改动（合理且必要，保留）**：复用路径补 uid 登记（`clientpool.py:32-43`）与复用时的 `sdk.invoke_post_login()`（`sessionmgr.py:198`）超出工单字面要求，但前者避免池丢弃和防重失效，后者用于结束网页过码等待。
- **spec 冲突待澄清**：spec 方案段原写“没有共享登录会话……autopcr 非定时自动重试和后台请求快速失败”，而工单 03 验收 2 写“会话不存在（首次/重启）……按原流程登录”；实现选择了后者。Lead 已修正 spec 措辞：**会话不存在/每日重置过期按原流程登录；顶号失效才快速失败**，以 ADR 0004 与工单 03 为准。

### kanna

- **缺失/部分**：
  - **监控启动时的强制重登未按 spec 实现**。`jjc_monitor` 只执行 `await query(account)`，异常直接回显并返回，没有 `is_force=True` 的回退；clanbattle 也要第二次尝试才强制重登。顶号失效后用户重新发送【竞技场监控】，会收到 `SessionTakenOverError` 文案，监控无法重启。
  - **“已有其他客户端发布有效共享会话时直接采用、不重复登录”没有被真正测试**。`test_adopting_other_client_session_does_not_login` 只断言假 provider 以 `is_force=False` 被调用；其余测试直接驱动新增私有方法并断言内部字段，与“测试只验证外部行为”的测试决策不符。
- **额外行为（scope creep）**：
  - `account.py:41-63` 在服务对象没有 `shared_session`、快照没有 `is_valid` 时回退到旧的 `session.cache` 判断；spec 只排除台服等，对 B服/渠道服旧对象回退到旧缓存不在要求内。**Lead 备注**：requirements 仍固定 v0.2.0，为兼容旧版可保留并明确注释，但需记录为兼容性决定。
- **有误/风险**：
  - `renew_session_on_error` 对所有异常（包括网络错误）都调用 `ensure_client()`；后者再调用 `query()`。当共享会话缺失或刚过 `expires_at` 时，这次调用会触发登录，与“网络错误不重登”（用户故事 13）不一致。会话有效时不会触发登录，但需按错误类型/会话状态区分。
  - support_query 仍先检查 `live_session` 再调用 `service.query`；若检查通过后恰好跨过每日重置，`query` 会触发登录，与工单 04“不触发任何登录或强制重登”有竞态。目前只靠两次调用之间的时间窗口保证。

## Lead 处置决定（供修复实现者）

1. **必须修复的正确性问题**，并补回归测试：
   - pcr-account：pending/formal 并发登录与过期发布；`remember()` 无锁发布/清失效；`forget()` 误清同角色共享会话；探活成功后过期时间被旧结果覆盖；锁表清理/泄漏；`AccountService` 与文档的共享会话归属统一。
   - autopcr：cron/手动启动时已登录客户端与新客户端对首个 6002 的处理不一致；任务中途共享会话仍有效但本地过期的错误停止（同步 `session_expire_time` 并按共享会话有效性判断）。
   - kanna：竞技场监控在顶号失效后重新发指令必须能强制重登并挂起；网络错误恢复路径不得触发登录；support_query 后台“不触发任何登录”的竞态需要用可验证的方式消除（如需扩展 pcr-account 的只读查询接口，可一起改并加测试）。
   - 测试：补充真正走共享会话的“另一客户端发布、监控采用”测试；减少对私有实现字段的断言，优先测公开行为。
2. **兼容性底线**：不更新 pcr-account 版本号/tag、requirements pin、不 push。保留对 pcr-account 0.2.0 的旧路径回退（但用清晰注释/README 说明完整功能需要集成分支对应的新版本）；不要因为 smell 评审而删除兼容回退。
3. **Standards smell**：上述判断性建议尽量处理；若某项重构会明显扩大范围/ destabilize 行为，可在提交说明中记录“暂缓+理由”，优先保证行为正确与测试通过。
4. **Spec 冲突已消解**：会话不存在/每日重置过期按原流程登录；顶号失效才让非显式自动请求快速失败；任务启动后中途会话丢失停止且不重登。spec 措辞已由 lead 修正。
5. 每个仓库在每个集成分支上提交修复；修复后运行全部测试与跨仓库 smoke，并报告 commit、测试结果与未处理项。

## Resolution（2026-12-25）

- 修复提交：pcr-account `09f5a33`、autopcr `bd677fe`、kanna `b1e8e62`；三个仓库的集成分支均已合并进 `main`。
- 重新验证：pcr-account `172 passed, 2 skipped, 27 subtests passed`；autopcr `63 passed, 23 subtests passed`；kanna `Ran 251 tests — OK`；跨仓库 smoke `cross-repo smoke ok`。
- 正式发布：`pcr-account v0.3.0`（tag `5ccf4b3` → `0ca5796`），main 与 tag 已推送；autopcr / kanna main 已推送并将 requirements pin 更新到 `v0.3.0`；HoshinoBot `.venv` 已安装 0.3.0。
- 未修复的判断性 smell（pcr-account 探活流程合并、状态判断下沉、参数聚合、ClientSession 与协议层分层）已在修复提交说明中记录为暂缓；兼容 pcr-account 0.2.0 的回退保留。
- 已知开发注意事项：autopcr 在名为 `autopcr` 的检出目录直接跑 pytest 会遇到外层包遮蔽内层 `autopcr` 包；已在 README 记录使用改名 worktree/目录运行测试。
