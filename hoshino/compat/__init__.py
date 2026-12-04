"""nb1 → nb2 兼容层（OneBot v11 形状）。

ticket 05 落地消息模型；ticket 06 落地事件代理与身份注入点；ticket 07 落地
Bot 代理与被动回复台账；ticket 09 落地 CommandSession / argparse / 权限；
ticket 08 落地 Service 与触发器链。

adapter-qq 的平台知识集中在 :mod:`hoshino.compat.qq`（事件/消息转换、被动配额、
主动闸门、API 模型）；本包顶层只保留 OneBot 形状的公共接口，见 ADR-0003。
"""

from .argparse import ArgumentParser
from .bot import BotProxy, PassiveReplyLedger, PassiveSlot, ProactiveGate
from .event import CQEvent, EventDeduper, MessageIdMap, from_adapter_event
from .exception import (CanceledException, CQHttpError, FinishedException,
                        PausedException, SwitchException)
from .identity import (IdentityResolver, get_identity_resolver,
                       set_identity_resolver)
from .message import Message, MessageSegment, escape, unescape
from .permission import check_permission, has_permission, permission_bits
from .scheduler import HoshinoScheduler, scheduler
from .session import (CommandSession, NLPSession, NoticeSession,
                      RequestSession, split_command)

__all__ = [
    'ArgumentParser',
    'BotProxy', 'PassiveReplyLedger', 'PassiveSlot', 'ProactiveGate',
    'CQEvent', 'EventDeduper', 'MessageIdMap', 'from_adapter_event',
    'CanceledException', 'CQHttpError', 'FinishedException', 'PausedException',
    'SwitchException',
    'IdentityResolver', 'get_identity_resolver', 'set_identity_resolver',
    'Message', 'MessageSegment', 'escape', 'unescape',
    'HoshinoScheduler', 'scheduler',
    'check_permission', 'has_permission', 'permission_bits',
    'CommandSession', 'NLPSession', 'NoticeSession', 'RequestSession',
    'split_command',
]
