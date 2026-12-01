"""ticket 06：插件的老写法 `from hoshino.typing import CQEvent, Message,
MessageSegment` 必须继续可用，且不再依赖 nb1 的 aiocqhttp / nonebot 符号。
"""

import sys


def test_typing_exports_compat_event_and_message_classes():
    from hoshino.compat.event import CQEvent as CompatEvent
    from hoshino.compat.message import Message as CompatMessage
    from hoshino.compat.message import MessageSegment as CompatSegment

    from hoshino.typing import CQEvent, Message, MessageSegment

    assert CQEvent is CompatEvent
    assert Message is CompatMessage
    assert MessageSegment is CompatSegment


def test_typing_does_not_import_nb1_aiocqhttp():
    assert 'aiocqhttp' not in sys.modules

    import hoshino.typing  # noqa: F401

    assert 'aiocqhttp' not in sys.modules


def test_typing_star_import_keeps_typing_aliases():
    namespace = {}
    exec('from hoshino.typing import *', namespace)

    assert 'CQEvent' in namespace
    assert 'Message' in namespace
    assert 'MessageSegment' in namespace
    assert 'List' in namespace
    assert 'Union' in namespace
