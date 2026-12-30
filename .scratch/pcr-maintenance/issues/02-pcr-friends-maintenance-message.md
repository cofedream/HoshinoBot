# 02 — pcr-friends 维护提示与日志降噪

Status: resolved
Type: task
Blocked by: —
Repo: pcr-friends

## 交付什么

让好友查询与写命令在遇到 `pcr_client.MaintenanceError` 时直接返回其可读维护文案（不添加“查询失败/操作失败”前缀），并在插件壳里以一行 WARNING 代替完整 ERROR 堆栈；维护文案的精确格式由 pcr-account 的 `MaintenanceError` 负责。

## 验收标准

- [x] `friends/texts.py` 的 `format_error` / `format_write_error` 对 `MaintenanceError` 返回 `str(exc).strip()`（空串时回退到通用维护文案），不加标签前缀；普通异常仍保持现有“查询失败：…/操作失败：…”格式。
- [x] `service.py` 的 `_answer` 与 `_answer_write` 在通用 `except Exception` 之前单独处理 `MaintenanceError`：记一行 WARNING（不写 traceback、不调 `logger.error`），仍返回维护文案；其他异常行为不变。
- [x] 查询入口与写入口（群聊/私聊共用）都覆盖；不改变默认账号解析、目标校验、`is_force` 与现有错误提示。
- [x] 测试覆盖：维护异常的格式化（查询/写）、普通异常仍带标签、插件壳对维护错误不记录 ERROR 堆栈且给用户维护文案。
- [x] 测试全部离线通过；pcr-friends 全量测试通过。
- [x] README「登录与顶号」补充维护场景说明（不触发过码重登，提示维护文案）。
- [x] 不修改 pcr-account、不修改依赖 pin、不做版本/发布动作；改动提交在 `fix/pcr-maintenance-classification` 分支。

## 备注

- 设计依据见 [spec](../spec.md) 的「实现决策」「测试决策」。
- 测试不要硬编码维护文案全文：用 `str(error)` 断言 `format_*` 原样返回，文案格式由工单 01 保证。
- `pcr-friends` 只依赖 `pcr_client.MaintenanceError` 类型；不要复制维护判定逻辑。

## Comments

### 2026-12-30 领取

- 由 pcr-friends 实现者领取，分支 `fix/pcr-maintenance-classification`。

### 2026-12-30 完成

- 提交：`6543bbf fix(pcr-friends): 维护错误直接返回可读提示并降噪日志`（`fix/pcr-maintenance-classification`，工作区干净）。
- 测试：`cd /home/coffee/Projects/github/pcr-friends && PYTHONPATH=/home/coffee/Projects/github/pcr-account/lib /home/coffee/Projects/github/HoshinoBot/.venv/bin/python -m pytest` → `71 passed`（离线）。
- 关键交付：`friends/texts.py` 新增 `MAINTENANCE_FALLBACK`，`format_error` 对 `MaintenanceError` 原样返回 `str(exc).strip()`（空串回退通用维护文案），`format_write_error` 复用；`service.py` 新增 `_warn_maintenance`，`_answer`/`_answer_write` 在通用异常前单独捕获维护并记一行 WARNING；`tests/test_texts.py`、`test_plugin.py`、`test_queries.py`、`test_writes.py` 覆盖查询/写、群聊/私聊、空串回退与普通异常格式不变；README 记录维护场景。
- 复核（工单 03）：逐项通过；测试未硬编码维护文案全文，统一断言 `format_*` 原样返回 `str(error)`，精确文案由 pcr-account 的 `MaintenanceError` 负责。
