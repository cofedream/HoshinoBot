# adapter-qq 知识只归拢、不抽象

> **状态（2026-12-03）**：已落地；`hoshino/compat/qq/` 承接 adapter-qq 的平台知识，
> 通用兼容层不再 import `nonebot.adapters.qq`。

插件面向的接口保持 **OneBot v11 形状**（ADR-0002），所以 adapter 的差异天然集中在
兼容层。此前这些差异散在 `compat/event.py`、`compat/message.py`、`compat/bot.py` 三个
文件里；整理目标是**归拢**（locality），不是**抽象**（leverage）。

## 决策

**不做 `AdapterProfile` / `AdapterNormalizer` 接口。** 目前只有一个 adapter，抽出的接口
会跟着唯一实现长——openid、被动回复 5/50、`get_group_bot_state` 这些平台概念会漏进
接口参数，变成“接口和实现一样复杂”的浅模块。等第二个 adapter 真的出现时再抽 seam，
届时 `hoshino/compat/qq/` 里的实现就是现成的参考。

现在只做两件事：

1. **搬家**：adapter-qq 的事件翻译、消息段转换、被动配额/主动闸门、API 模型、发送
   编排收进 `hoshino/compat/qq/`（`events` / `messages` / `limits` / `transport` /
   `api`）；通用模块保留原公共名字，通过函数内延迟 import 委托，避免顶层循环依赖。
2. **守卫**：`tests/test_qq_boundary.py` 扫描 `hoshino/` 全部源码，`nonebot.adapters.qq`
   的 import 只允许出现在 `hoshino/compat/qq/` 与启动注册的 `hoshino/__init__.py`。
   新增 adapter 时先改白名单，再抽接口。

## Considered Options

- **抽 `AdapterProfile` 接口**：未来换 adapter 时“少改代码”，但当前没有第二个实现，
  接口必然泄漏 qq 细节；测试也只能测一个实现，收益为零。
- **维持散落**：改动最小，但 qq 知识继续在三个通用文件里扩散，换 adapter 时无法判断
  哪些是平台规则、哪些是插件契约。
- **只归拢不抽象**（选中）：通用模块变成纯 OneBot 形状，qq 知识有唯一入口；换 adapter
  时是一次局部新增，而不是在三个文件里找分支。

## Consequences

- `compat/event.py` / `message.py` / `bot.py` 的公共 API 不变：`from_adapter_event`、
  `Message.to_adapter()`、`PassiveReplyLedger`、`BotProxy` 等名字与行为保持原样。
- `BotProxy` 现在只剩 OneBot 形状的门面：`send` / `finish` / `silence` /
  `get_group_info` / `get_group_member_info` / `set_group_ban` / `delete_msg` 都委托给
  `hoshino.compat.qq.transport.QQTransport`；openid 解析、配额、拆条、撤回反查全部
  在 transport 内。`_call_api` 仍是唯一的 adapter 缝，测试 monkeypatch 它仍然生效。
- 新增 adapter 时：新建 `hoshino/compat/<adapter>/`，在 `compat/qq/__init__.py` 同层加
  白名单，再决定是否抽 `normalize_event` / `segment_to_adapter` 这类函数级 seam。
