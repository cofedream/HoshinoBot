"""nb1 同形的类型出口（兼容层）。

插件的旧写法 ``from hoshino.typing import CQEvent, Message, MessageSegment``
必须继续可用；这里把它们指向 nb2 兼容层（``hoshino.compat``），而不是 nb1 的
``aiocqhttp`` / ``nonebot`` 符号。

尚未迁移的 nb1 名字（``CommandSession`` / ``HoshinoBot`` 等）由 07–09 接入；
现在访问会得到明确的 AttributeError，而不是 import 期就崩溃或静默给个假对象。
"""

from typing import (Any, Callable, Dict, Iterable, List, NamedTuple, Optional,
                    Set, Tuple, Union)

from .compat.event import CQEvent
from .compat.message import Message, MessageSegment

__all__ = [
    'Any', 'Callable', 'Dict', 'Iterable', 'List', 'NamedTuple', 'Optional',
    'Set', 'Tuple', 'Union',
    'CQEvent', 'Message', 'MessageSegment',
]

#: 尚未迁移的 nb1 名字 → 提供它的票据。
_PENDING = {
    'CommandSession': 'ticket 09',
    'NLPSession': 'ticket 09',
    'NoticeSession': 'ticket 09',
    'RequestSession': 'ticket 09',
    'CQHttpError': 'ticket 07',
    'HoshinoBot': 'ticket 07',
}


def __getattr__(name: str):
    pending = _PENDING.get(name)
    if pending is not None:
        raise AttributeError(
            f'hoshino.typing.{name} 尚未迁移（由 {pending} 提供）'
        )
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
