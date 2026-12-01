"""nb1 同形的类型出口（兼容层）。

插件的旧写法 ``from hoshino.typing import CQEvent, Message, MessageSegment``
必须继续可用；这里把它们指向 nb2 兼容层（``hoshino.compat``），而不是 nb1 的
``aiocqhttp`` / ``nonebot`` 符号。

ticket 09 补齐会话类型；``HoshinoBot`` 由 ticket 08 接到
:class:`hoshino.compat.bot.BotProxy` 上。
"""

from typing import (Any, Callable, Dict, Iterable, List, NamedTuple, Optional,
                    Set, Tuple, Union)

from .compat.event import CQEvent
from .compat.exception import CQHttpError
from .compat.message import Message, MessageSegment
from .compat.session import (CommandSession, NLPSession, NoticeSession,
                             RequestSession)

__all__ = [
    'Any', 'Callable', 'Dict', 'Iterable', 'List', 'NamedTuple', 'Optional',
    'Set', 'Tuple', 'Union',
    'CQEvent', 'Message', 'MessageSegment',
    'CommandSession', 'NLPSession', 'NoticeSession', 'RequestSession',
    'CQHttpError',
]

#: 尚未迁移的 nb1 名字 → 提供它的票据。
_PENDING = {
    'HoshinoBot': 'ticket 08',
}


def __getattr__(name: str):
    pending = _PENDING.get(name)
    if pending is not None:
        raise AttributeError(
            f'hoshino.typing.{name} 尚未迁移（由 {pending} 提供）'
        )
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
