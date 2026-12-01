"""兼容层专用异常（ticket 07）。

nb1 的 ``bot.finish`` 通过抛出异常来中断当前 handler；nb2 里由
:class:`hoshino.compat.bot.BotProxy` 发送完最后一条消息后抛出
:class:`FinishedException`，ticket 08/09 的分发器负责捕获它并结束本次事件。
"""

from __future__ import annotations

__all__ = ['FinishedException']


class FinishedException(Exception):
    """``bot.finish`` / ``session.finish`` 的专用中断信号。"""
