# 19 — on_command.args_parser 与多轮会话

Status: resolved
Type: task
Blocked by: 09
Estimate: 2 人日

## 问题

nb1 的 `on_command` 返回的 handler 支持：

```python
@upload.args_parser
async def _(session): ...

@upload.handle()
async def _(session):
    arg = session.get('arg', prompt='请输入')
```

`hoshino/service.py` 的 09 版只实现单轮 `CommandSession`，没有 `.args_parser` 属性，也没有 `get/aget/pause/switch`。后果：

- `hoshino/modules/priconne/arena/__init__.py:215` 在 import 期执行 `@upload.args_parser` → `AttributeError: 'function' object has no attribute 'args_parser'`，整个 `priconne.arena` 包注册失败，`上传作业` 命令缺失；
- `translate`（未启用）同样写法；
- 14 里已用 `xfail(strict=False)` 标记，补齐后应自动 XPASS。

## 做法

1. `Service.on_command` 返回的 wrapper 增加 `.args_parser` 装饰器：把解析函数挂到 handler 上，命令触发时先跑解析器，再按 nb1 语义执行 handler。
2. `CommandSession.get/aget`：多轮状态机（`_current_key`、`_current_arg`、`_state`），未提供参数时发 prompt 并暂停，下一条消息继续；`pause`/`switch` 与 `CanceledException` 行为对齐 nb1。
3. 不破坏单轮命令：没有 `args_parser`、没有 `get()` 的 handler 行为不变。
4. 测试：`priconne.arena` 能 import；`上传作业` 走 fake 多轮消息（提供参数 / prompt / 取消三条路径）；`translate` 的 `@handler.args_parser` 不再 import 失败。

## 验收

- [ ] `priconne.arena` 包加载成功，`plugin_loader` 不再报 ERROR
- [ ] `tests/test_priconne_commands.py` 的 arena xfail 移除后 PASS
- [ ] `session.get` 的 prompt/继续/取消三条路径有测试
- [ ] 现有 243+ 单轮命令测试不回归

## 备注

arena 不在 MVP 三条链路内，但 import 失败会让整个包不可用；修复应放在兼容层，不改 priconne 源码。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/19-args-parser` @ `d9c79a3`，合并 commit `f7adbe1`
- `pytest -q` → 268 passed + 21 skipped，**0 xfailed**（arena xfail 已移除并实跑）
- 覆盖：`on_command.args_parser`、`session.get/aget/pause/switch`、会话池续跑优先、`switch` 重分发、过期清理、特权命令不抢会话
- 证据：`plugin_loader.load_modules({'priconne'})` → `FAILED []`；`上传作业` 四步多轮（提供进攻队 → 防守队 → 确认 → 取消）走通
- 偏差：`aget/apause` 不真挂起协程（续跑 handler 从头重跑）；同用户并发消息直接 WARN 丢弃（无 nb1 的 1.5s 等待）
