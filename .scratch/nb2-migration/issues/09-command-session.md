# 09 — CommandSession / argparse / 权限

Status: resolved
Type: task
Blocked by: 07
Estimate: 3 人日

## 问题

botmanage 等模块使用 `CommandSession`：`session.ctx`、`session.send`、`session.finish`、`session.argv`、`session.current_arg_text`、`session.state`，以及 `nonebot.argparse.ArgumentParser` 与 `nonebot.permission`。nb2 没有这些对象。

## 做法

1. `hoshino/compat/session.py`：`CommandSession` 包装 `event + bot`；`ctx` 提供与 nb1 相同的 dict 形状（`user_id`、`group_id`、`message`、`raw_message`…）；`send/finish` 委托 07。
2. `argv`：按 nb1 规则（命令名之后按空白切分，支持引号）生成；`current_arg_text` 返回命令后的原始文本。
3. `state`：每次命令一个 dict，`finish` 后丢弃。
4. `argparse`：优先用 nb2 内置 `ArgumentParser`，语义不齐时自实现兼容层（`session.argv` 注入）。
5. `permission` / `priv`：`SUPERUSER` / `ADMIN` / `OWNER` / `PRIVATE` / `GROUP` 判断全部基于 **vuin** 与 `sender.role`；`priv.check` 保留 nb1 签名。

## 验收

- [ ] botmanage 的 `帮助`、`服务` 类命令**不改代码**即可运行
- [ ] `session.argv` / `current_arg_text` 对带引号与多参数命令与 nb1 一致
- [ ] 权限判断用 vuin 通过；`sender.role` 缺失时有降级
- [ ] `session.finish` 抛 `FinishedException`，handler 后续不执行
- [ ] 单测覆盖 argv 切分与权限矩阵

## 备注

`session.ctx` 的字典访问是 kanna 的主要依赖之一，必须支持 `ev['group_id']` 这类写法。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/08-09-service-session` @ `1c51d8b`，与 08 同批合并 `2b1e1e5`
- 实现：`hoshino/compat/session.py`（`CommandSession` / `NoticeSession` / `RequestSession`；`ctx` 就是 `CQEvent`、`argv` / `current_arg_text` / `state` / `send` / `finish` / `context_id`）、`hoshino/compat/argparse.py`（nb1 同形 `ArgumentParser`，`--help` 走 `session.finish`）、`hoshino/compat/permission.py` + `hoshino/priv.py`（基于 vuin 与 `sender.role` 的权限矩阵）
- 测试：`pytest -q tests/test_compat_session.py tests/test_compat_permission.py` → **21 passed**（8 个 session 用例 + 权限矩阵参数化；`help`/`服务列表` 的不改插件验收与 08 同批覆盖）
- 关键实现：`session.finish` **同步**抛 `FinishedException`（nb1 插件大量不写 `await`），分发器捕获后 drain 已排队的发送任务，handler 后续代码不执行
- 多轮会话：`get` / `aget` / `pause` / `switch` 与 `on_command.args_parser` 由 ticket 19 补齐（`tests/test_command_session_multi_round.py` **14 passed**）；09 交付的是 07 之上的基础会话形状
- 偏差/后续：`nonebot.permission` 只替换包属性、不顶替真实 nb2 子模块（`b8bca3c` 回归修复）；`session.ctx` 直接复用 `CQEvent`，不另造 dict
