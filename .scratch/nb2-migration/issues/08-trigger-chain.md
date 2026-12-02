# 08 — Service 与触发器链

Status: resolved
Type: task
Blocked by: 07, 09
Estimate: 3 人日

## 问题

`hoshino/service.py`（425 行）提供 `Service`、`on_command`、`on_prefix`、`on_suffix`、`on_keyword`、`on_fullmatch`、`on_notice`、`on_startup`、`broadcast`、`scheduler`，以及 `message_preprocessor`。nb2 用 matcher + 优先级模型，语义不同。

## 做法

1. `hoshino/compat/service.py`：`Service` 注册 matcher；触发器映射到 nb2 的 `on_message` + 自定义判断，或直接实现判断后调用 handler。
2. 触发器语义对齐 nb1：`only_to_me`、`prefix` 去空格、`fullmatch` 单段、`keyword` 子串、block 与排序。
3. `message_preprocessor`：在匹配前按注册顺序执行，返回非空则中止（kanna 依赖）。
4. 定时任务：用 nb2 的 apscheduler 插件，暴露与 nb1 `scheduler.scheduled_job` 同形的注册方式；`broadcast` 走群注册表 + 主动消息闸门。

## 验收

- [ ] 触发器行为表：同一输入在 nb1 与 nb2 下命中同一个 handler
- [ ] `only_to_me` 在 @ 与私聊下的行为与 nb1 一致
- [ ] `message_preprocessor` 生效，且不会对同一条消息执行两次
- [ ] 一个 1 分钟测试定时任务能注册、触发、取消
- [ ] `broadcast` 只发给群注册表里的群，且检查主动消息开关

## 备注

kanna 有 8 个 `on_startup`，启动顺序由 17 负责；本 ticket 只保证注册机制可用。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/08-09-service-session` @ `c14e83f`，与 09 同批合并 `2b1e1e5`
- 实现：`hoshino/service.py`（`Service` + 触发器装饰器 + `message_preprocessor` + `broadcast`）、`hoshino/trigger.py`（prefix / suffix / keyword / fullmatch / regex 与 `only_to_me`）、`hoshino/msghandler.py`（按注册顺序分发、命中即 block、preprocessor 只跑一次）、`hoshino/compat/scheduler.py`（apscheduler 同形封装）、`hoshino/compat/nonebot.py`（`nonebot.on_*` / `message_preprocessor` shim）
- 测试：`pytest -q tests/test_service_trigger_chain.py tests/test_compat_scheduler.py tests/test_service_broadcast.py tests/test_botmanage_plugin_compat.py` → **27 passed**（触发器/分发 19、调度器 3、broadcast 4、botmanage 帮助/服务列表不改代码 1）
- 关键事实：`broadcast` 只发群注册表里的群并走主动消息闸门（13/18 复用同一注册表）；同一 `message_id` 的 preprocessor 不会执行两次
- 偏差：kanna 实际注册 **6** 个 `on_startup`（票面写 8 个）；启动顺序由 ticket 17 负责，本票只保证注册机制
