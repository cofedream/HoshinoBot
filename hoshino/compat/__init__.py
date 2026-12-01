"""nb1 → nb2 兼容层（OneBot v11 形状）。

ticket 05 落地消息模型；ticket 06 落地事件代理与身份注入点；ticket 07 落地
Bot 代理与被动回复台账；触发器等（08/09）在各自票据中接入。
"""

from .bot import BotProxy, PassiveReplyLedger, PassiveSlot, ProactiveGate
from .event import CQEvent, EventDeduper, MessageIdMap, from_adapter_event
from .exception import FinishedException
from .identity import (IdentityResolver, get_identity_resolver,
                       set_identity_resolver)
from .message import Message, MessageSegment, escape, unescape

__all__ = [
    'BotProxy', 'PassiveReplyLedger', 'PassiveSlot', 'ProactiveGate',
    'CQEvent', 'EventDeduper', 'MessageIdMap', 'from_adapter_event',
    'FinishedException',
    'IdentityResolver', 'get_identity_resolver', 'set_identity_resolver',
    'Message', 'MessageSegment', 'escape', 'unescape',
]
