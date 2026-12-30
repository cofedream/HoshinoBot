# 03 — 维护分类修复的独立复核与回归

Status: resolved
Type: task
Blocked by: 01, 02
Repo: pcr-account、pcr-friends、kanna_connection_redive_2、HoshinoBot

## 交付什么

独立复核工单 01、02 的最终改动与测试，确认维护响应不再被当作会话失效/凭据过期，不触发过码续期循环、不标记共享登录会话失效；运行各仓库离线测试并记录结果。

## 验收标准

- [x] 复核 `pcr-account` 的 `is_maintenance`、`MaintenanceError`、两个 `callapi`、`check_dangerous`、`check_maintenance` 与会话层测试，确认维护优先于会话失效与业务错误分类。
- [x] 复核 `pcr-friends` 的格式化与插件壳异常处理，确认维护时不写 ERROR 堆栈且查询/写都返回维护文案。
- [x] 用离线 fake 响应验证关键路径（101 + status 3 + 标题「维护」）：不抛 `SessionExpiredError`、不调用 `get_access_key`、不置 `session_invalid`、不 invalidate 共享会话。
- [x] 运行 pcr-account 全量 pytest、pcr-friends 全量 pytest、kanna 全量 unittest；记录通过数/失败项及环境命令。
- [x] 检查两仓库 diff 无无关改动、无版本号/依赖 pin 变更，分支与提交信息正确。
- [x] 将结论与测试结果写回工单 Comments 并报告给 lead。

## 备注

- 只读复核；发现缺口先报告，不直接改实现（必要时由 lead 决定重开对应工单）。
- 测试不联网、不使用真实凭据。

## Comments

### 2026-12-30 领取

- 由独立复核者领取；实现工单完成后开始。

### 2026-12-30 完成

- 结论：**通过**。工单 01（pcr-account `33ec98e`）与 02（pcr-friends `6543bbf`，均 `fix/pcr-maintenance-classification`，工作区干净）逐项满足验收；无阻塞问题、无无关改动、未改版本号/CHANGELOG/依赖 pin。
- 测试：
  - pcr-account：`.venv/bin/python -m pytest -q` → `208 passed, 2 skipped, 34 subtests passed`（2 skip 为既有联网 functional 用例）；
  - pcr-friends：`PYTHONPATH=/home/coffee/Projects/github/pcr-account/lib HoshinoBot/.venv/bin/python -m pytest` → `71 passed`；
  - kanna：`PYTHONPATH=/home/coffee/Projects/github/pcr-account/lib HoshinoBot/.venv/bin/python -m unittest discover -s tests` → `Ran 254 tests — OK`；
  - HoshinoBot：设 `HOSHINO_PCR_FRIENDS_ROOT`/`HOSHINO_PCR_ACCOUNT_ROOT` 后 `tests/test_pcr_friends_compat.py` → `3 passed`。扩展运行 `kanna_core`/`pcr_query_compat` 出现 2 个既有失败（`test_kanna_command_matrix_runs_offline` 的旧 fake 不接 `account`/`client_provider`；`test_pcr_query_compat.py::test_detail_image_branch_only_sends_text` 仍断言旧文案），均与本次改动无关，已在 `.scratch/pcr-friends/spec.md` 记录过同类既有漂移。
- 离线 smoke（fake HTTP `result_code=101` + `status=3` + 标题「维护」）：`BCRClient.callapi` 抛 `MaintenanceError` 而非 `SessionExpiredError`，`session_invalid=False`，共享会话 `invalidated=False`/`is_valid()=True`，仅 1 条 WARNING；`ClientSession.query` 的 `get_access_key` 等待 0 次、无缓存/发布；`check_dangerous` 注入维护 `ApiException` 抛 `MaintenanceError`、注入 `MaintenanceError` 原样透传；同 `status 3` +「回到标题界面」仍 `SessionExpiredError`/`session_invalid=True`；`session_error_may_be_business=True` 的请求也先判维护；pcr-friends `format_*` 原样返回 `str(exc)`，普通异常仍带前缀。
- 低风险遗留（不阻塞，范围外）：`probe_client` 仍把 `MaintenanceError` 当普通异常重试（极端边界会转 `UnknowError`）；kanna `start_monitor_session` 对任意异常会 `is_force=True` 重试一次（维护时不会过码循环）；kanna/autopcr/账号壳的通用异常日志仍可能输出堆栈；`is_maintenance` 的文字兜底是「维护」子串匹配（与客户端对齐，未见反例）。
- 合并与推送（2026-12-30）：pcr-account `dec0815`、pcr-friends `da80d66`、HoshinoBot `0378742` 已推送 origin/main；修复分支与旧冗余分支已清理（详情见 spec 的「合并、推送与分支清理」）；未升版本、未打 tag。
- v0.3.3 发布（2026-12-30）：pcr-account `1fe3a3d` + annotated tag `v0.3.3` 已推送；kanna `8c04006`、autopcr `98072f0`、pcr-friends `6388cdf`、pcr-query `ba49654` 均固定 v0.3.3 并推送；HoshinoBot `.venv` 已从 tag 安装 0.3.3，`pip check` 通过。详见 spec 的「v0.3.3 发布」。
