"""adapter-qq 的平台知识（**只有这里可以 import ``nonebot.adapters.qq``**）。

兼容层对外是 OneBot v11 形状（见 ADR-0002），本包负责把 adapter-qq 的差异
翻译成那个形状。分层约定：

- ``events``：adapter-qq 事件 → :class:`hoshino.compat.event.CQEvent`；
- ``messages``：adapter-qq 消息段 ↔ :class:`hoshino.compat.message.Message`；
- ``limits``：官方平台的被动回复配额 / 主动消息闸门 / openid 发送目标；
- ``transport``：``BotProxy`` 背后的发送/查询编排（身份、配额、拆条、撤回）；
- ``api``：``BotProxy`` 用到的 adapter-qq 模型与类型判断。

``hoshino/compat/event.py``、``message.py``、``bot.py`` 只保留 OneBot 形状的
公共接口，通过函数内延迟 import 调到这里，避免顶层循环依赖。

**不做 adapter 抽象**：目前只有一个 adapter，抽 ``AdapterProfile`` 之类的接口
是假 seam（接口会跟着唯一实现长，把 openid / 配额概念泄漏给调用方）。等第二个
adapter 真的出现时再抽。
"""

from __future__ import annotations

__all__: list[str] = []
