"""兼容层专用异常（ticket 07 / 09）。

nb1 的 ``bot.finish`` / ``session.finish`` 通过抛异常来中断当前 handler；
nb2 里由 :class:`hoshino.compat.bot.BotProxy` 或
:class:`hoshino.compat.session.CommandSession` 在发送完最后一条消息后抛出
:class:`FinishedException`，ticket 08 的分发器负责捕获它并结束本次事件。

``CanceledException`` 与 ``SwitchException`` 保留 nb1 的语义：

- ``CanceledException``：preprocessor 明确要求丢弃整条消息（kanna 依赖）；
- ``SwitchException``：当前 handler 不处理这条消息，交给下一个触发器
  （``on_fullmatch`` 的“整段匹配”判断就是用它实现的）。
"""

from __future__ import annotations

__all__ = [
    'CanceledException',
    'CQHttpError',
    'FinishedException',
    'SwitchException',
]


class FinishedException(Exception):
    """``bot.finish`` / ``session.finish`` 的专用中断信号。"""


class CanceledException(Exception):
    """消息被 preprocessor / handler 主动丢弃。"""

    def __init__(self, reason: str = ''):
        super().__init__(reason)
        self.reason = reason


class SwitchException(Exception):
    """当前 handler 不处理，继续尝试下一个触发器。"""

    def __init__(self, new_message=None):
        super().__init__('switch to another handler')
        self.new_message = new_message


class CQHttpError(Exception):
    """nb1 的 ``nonebot.CQHttpError`` 同形异常。

    nb2 的 adapter 抛的是自己的 ``ActionFailed`` / ``ApiNotAvailable`` 等；
    兼容层只在“插件 ``except CQHttpError`` 仍能捕获”这一层面上提供这个类型。
    07 的 Bot 代理不包装 adapter 异常，因此这里不承诺能捕获所有发送错误。
    """
