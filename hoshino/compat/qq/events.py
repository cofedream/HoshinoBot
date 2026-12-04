"""adapter-qq 事件 → OneBot v11 形状的 ``CQEvent``（原 ticket 06）。

本模块是 :func:`hoshino.compat.event.from_adapter_event` 的实现侧，只有这里
可以 import ``nonebot.adapters.qq`` 的事件类。插件看到的仍是 nb1 / OneBot v11
形状：``ev['group_id']``、``ev['user_id']``、``ev['message_id']``、
``ev['to_me']``、``ev.sender.role``、``ev['raw_message']``、``ev.message``。

三个 P0 仍在这里处理：

- **AT 与全量双推**：按原始 ``message_id`` 做 120 秒去重（单例在
  :mod:`hoshino.compat.event`，由调用方注入）；
- **mention 首段**：用 ``mentions[].is_you``（不能比较 ``self_id``）剥掉首段
  self mention，对紧随的 text ``lstrip()``，**text 为空则删除该段**；
- **to_me**：有 ``mentions`` 时按 ``is_you`` 重算；没有 mentions 才回退
  adapter 的声明值。``@全体成员`` 不算 @ 本 bot。

身份一律经 :mod:`hoshino.compat.identity` 的解析器换成 **vuin**；解析器默认由
ticket 10 的 ``IdentityStore`` 构造，SQLite 路径**必须**由 ``HOSHINO_IDMAP_DB``
显式指向已导入的 idmap（未设置或库不存在都抛 ``RuntimeError``，不会自动建空库）。
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Optional

from nonebot.adapters import Event as AdapterEvent
from nonebot.adapters.qq.event import (
    C2CMessageCreateEvent,
    C2CMsgReceiveEvent,
    C2CMsgRejectEvent,
    FriendAddEvent,
    FriendDelEvent,
    GroupAddRobotEvent,
    GroupAtMessageCreateEvent,
    GroupDelRobotEvent,
    GroupMemberAddEvent,
    GroupMemberRemoveEvent,
    GroupMessageCreateEvent,
    GroupMsgReceiveEvent,
    GroupMsgRejectEvent,
)

from hoshino import log
from hoshino.compat.event import CQEvent, EventDeduper, MessageIdMap, Sender
from hoshino.compat.identity import IdentityResolver, get_identity_resolver
from hoshino.compat.message import Message, MessageSegment

logger = log.new_logger('hoshino.compat.event')

__all__ = ['normalize_event']


def _resolve_self_id(event: AdapterEvent, self_id: Optional[int]) -> int:
    """兼容层统一上报 ``HOSHINO_SELF_ID``；没有就报错，不静默用 0。"""
    if self_id is not None:
        return int(self_id)

    from hoshino import config
    if config.SELF_ID is not None:
        return int(config.SELF_ID)

    raw = getattr(event, 'self_id', None)
    if raw is not None and str(raw).lstrip('-').isdigit():
        return int(raw)

    raise RuntimeError(
        '无法确定 self_id：请设置 HOSHINO_SELF_ID，或调用 '
        'from_adapter_event(..., self_id=<bot uin>)'
    )


def _event_time(event: AdapterEvent) -> int:
    timestamp = getattr(event, 'timestamp', None)
    if isinstance(timestamp, datetime):
        return int(timestamp.timestamp())
    if isinstance(timestamp, str):
        try:
            return int(datetime.fromisoformat(timestamp).timestamp())
        except ValueError:
            pass
    return int(time.time())


def _is_self_mention(mention) -> bool:
    """是否是 @ 本 bot 的具体用户 mention（排除 ``@全体成员``）。

    ``GroupMentionEveryone`` 的 ``is_you`` 恒为 True、``scope`` 为 ``all``，
    且没有 ``id``；它既不是 self mention，也不该把 ``to_me`` 置 true。
    """
    if not getattr(mention, 'is_you', False):
        return False
    if getattr(mention, 'scope', 'single') == 'all':
        return False
    return getattr(mention, 'id', None) is not None


def _self_mention_ids(mentions) -> set[str]:
    """收集指向本 bot 的 mention id（``@全体成员`` 不算）。"""
    return {
        str(mention.id)
        for mention in (mentions or ())
        if _is_self_mention(mention)
    }


def _mentions_to_me(mentions, fallback: bool) -> bool:
    """有 mentions 时只信 ``is_you``；没有时才回退 adapter 的声明值。

    ``@全体成员`` 是广播而不是 @ 本 bot，只有带 ``id`` 的 self mention
    （``GroupMentionUser``）才算，与 nb1 的 ``is_tome()`` 一致。
    """
    if mentions:
        return any(_is_self_mention(mention) for mention in mentions)
    return bool(fallback)


def _convert_segment(segment, self_mention_ids: set[str], self_id: int,
                     resolver: IdentityResolver) -> MessageSegment:
    if segment.type == 'mention_user':
        openid = str(segment.data.get('user_id', ''))
        if openid in self_mention_ids:
            # 非首段的 self mention（AT 事件可能保留）映射成 bot 自己，绝不查表。
            return MessageSegment.at(self_id)
        return MessageSegment.at(resolver.openid_to_vuin(openid))
    if segment.type == 'mention_everyone':
        return MessageSegment.at('all')
    return MessageSegment.from_adapter(segment)


def _normalize_message(event, self_id: int, resolver: IdentityResolver):
    """按 spike 03 的固定规则归一化；返回 ``(Message, to_me)``。"""
    adapter_message = event.get_message()
    mentions = getattr(event, 'mentions', None) or []
    self_mention_ids = _self_mention_ids(mentions)
    to_me = _mentions_to_me(mentions, getattr(event, 'to_me', False))

    segments = list(adapter_message)
    first_is_mention = bool(
        segments and segments[0].type == 'mention_user'
    )
    first_is_self_mention = bool(
        first_is_mention
        and str(segments[0].data.get('user_id', '')) in self_mention_ids
    )
    # AT 事件偶发没有 mentions 字段（平台只保证“这条消息 @ 了 bot”）。此时无法
    # 用 is_you 判定，但首段 @ 就是触发本事件的那次 @，按 self mention 处理。
    at_event_without_mentions = (
        first_is_mention and not mentions
        and isinstance(event, GroupAtMessageCreateEvent)
    )
    strip_first = first_is_self_mention or at_event_without_mentions

    message = Message()
    pending_lstrip = strip_first
    for index, segment in enumerate(segments):
        if strip_first and index == 0:
            continue
        if pending_lstrip:
            pending_lstrip = False
            if segment.type == 'text':
                text = str(segment.data.get('text', '')).lstrip()
                if not text:
                    # 空 text 段必须删除，否则 on_fullmatch 的 len==1 判断失效。
                    continue
                message.append(MessageSegment.text(text))
                continue
        message.append(_convert_segment(
            segment, self_mention_ids, self_id, resolver))

    if not message:
        # 整条消息只有 self mention（如单独一个 @bot）：保留一个空 text 段，
        # 避免触发器的 `event.message[0]` 越界。单段空 text 不影响 len==1 判断。
        message.append(MessageSegment.text(''))

    return message, to_me


def _sender(event, user_vuin: int) -> Sender:
    author = getattr(event, 'author', None)
    nickname = getattr(author, 'username', None) or ''
    sender = Sender({
        'user_id': user_vuin,
        'nickname': nickname,
        'card': nickname,
    })
    if isinstance(event, C2CMessageCreateEvent):
        return sender
    role = getattr(author, 'member_role', None)
    if role:
        sender['role'] = role
    return sender


def _message_event(event, *, resolver: IdentityResolver, deduper: EventDeduper,
                   message_ids: MessageIdMap, self_id: int) -> Optional[CQEvent]:
    raw_message_id = str(event.id)
    is_at_event = isinstance(event, GroupAtMessageCreateEvent)

    if deduper.is_duplicate(raw_message_id):
        if is_at_event:
            logger.warning(
                f'duplicate AT event dropped: message_id={raw_message_id} '
                f'（全量事件已先产出，未重复触发）'
            )
        else:
            logger.info(
                f'duplicate message event dropped: message_id={raw_message_id}'
            )
        return None

    user_openid = str(event.get_user_id())
    user_vuin = int(resolver.openid_to_vuin(user_openid))
    log.log_identity(user_openid, user_vuin,
                     f'event {type(event).__name__} message_id={raw_message_id}')
    logger.info(
        f'{type(event).__name__} {raw_message_id}: '
        f'{user_openid} → {user_vuin}'
    )

    message, to_me = _normalize_message(event, self_id, resolver)

    data: dict[str, Any] = {
        'post_type': 'message',
        'time': _event_time(event),
        'self_id': self_id,
        'message_type': 'group',
        'sub_type': 'normal',
        'user_id': user_vuin,
        'message_id': message_ids.to_int(raw_message_id),
        'raw_message_id': raw_message_id,
        'message': message,
        'raw_message': str(message),
        'to_me': to_me,
        'sender': _sender(event, user_vuin),
        'font': 0,
    }

    if isinstance(event, C2CMessageCreateEvent):
        data['message_type'] = 'private'
        data['sub_type'] = 'friend'
    else:
        group_openid = str(event.group_openid)
        group_vuin = int(resolver.group_openid_to_vuin(group_openid))
        log.log_identity(group_openid, group_vuin,
                         f'group event message_id={raw_message_id}')
        logger.info(
            f'{type(event).__name__} {raw_message_id}: '
            f'{group_openid} → {group_vuin}'
        )
        data['group_id'] = group_vuin

    return CQEvent(data)


_GROUP_NOTICES = (
    # (adapter 事件类型, notice_type, sub_type)
    (GroupAddRobotEvent, 'group_increase', 'invite'),
    (GroupDelRobotEvent, 'group_decrease', 'kick_me'),
    (GroupMsgRejectEvent, 'group_msg_reject', None),
    (GroupMsgReceiveEvent, 'group_msg_receive', None),
    (GroupMemberAddEvent, 'group_increase', 'approve'),
    (GroupMemberRemoveEvent, 'group_decrease', 'leave'),
)

_FRIEND_NOTICES = (
    (FriendAddEvent, 'friend_add'),
    (FriendDelEvent, 'friend_del'),
    (C2CMsgRejectEvent, 'c2c_msg_reject'),
    (C2CMsgReceiveEvent, 'c2c_msg_receive'),
)


def _notice_event(event, *, resolver: IdentityResolver,
                  self_id: int) -> Optional[CQEvent]:
    for event_cls, notice_type, sub_type in _GROUP_NOTICES:
        if isinstance(event, event_cls):
            group_openid = str(event.group_openid)
            group_vuin = int(resolver.group_openid_to_vuin(group_openid))
            user_openid = str(event.get_user_id())
            user_vuin = int(resolver.openid_to_vuin(user_openid))
            log.log_identity(user_openid, user_vuin,
                             f'event {type(event).__name__}')
            logger.info(
                f'{type(event).__name__}: {user_openid} → {user_vuin}, '
                f'{group_openid} → {group_vuin}'
            )
            data = {
                'post_type': 'notice',
                'time': _event_time(event),
                'self_id': self_id,
                'notice_type': notice_type,
                'group_id': group_vuin,
                'user_id': user_vuin,
                'operator_id': user_vuin,
            }
            if sub_type:
                data['sub_type'] = sub_type
            return CQEvent(data)

    for event_cls, notice_type in _FRIEND_NOTICES:
        if isinstance(event, event_cls):
            user_openid = str(event.get_user_id())
            user_vuin = int(resolver.openid_to_vuin(user_openid))
            log.log_identity(user_openid, user_vuin,
                             f'event {type(event).__name__}')
            logger.info(
                f'{type(event).__name__}: {user_openid} → {user_vuin}'
            )
            return CQEvent({
                'post_type': 'notice',
                'time': _event_time(event),
                'self_id': self_id,
                'notice_type': notice_type,
                'user_id': user_vuin,
            })

    return None


def normalize_event(
    event: AdapterEvent,
    *,
    deduper: EventDeduper,
    message_ids: MessageIdMap,
    resolver: Optional[IdentityResolver] = None,
    self_id: Optional[int] = None,
) -> Optional[CQEvent]:
    """把一个 adapter-qq 事件包成 OneBot 形状的 :class:`CQEvent`。

    返回 ``None`` 表示该事件被去重丢弃，或本兼容层不承诺的 adapter 事件
    （guild 等）；调用方据此跳过。

    ``deduper`` / ``message_ids`` 由 :func:`hoshino.compat.event.from_adapter_event`
    传入进程内单例；``resolver`` 默认取 :func:`hoshino.compat.identity.get_identity_resolver`；
    ``self_id`` 默认取 ``HOSHINO_SELF_ID``。
    """
    resolved_self_id = _resolve_self_id(event, self_id)

    if isinstance(event, (GroupMessageCreateEvent, C2CMessageCreateEvent)):
        return _message_event(
            event,
            resolver=resolver or get_identity_resolver(),
            deduper=deduper,
            message_ids=message_ids,
            self_id=resolved_self_id,
        )

    if isinstance(event, (GroupAddRobotEvent, GroupDelRobotEvent,
                          GroupMsgRejectEvent, GroupMsgReceiveEvent,
                          GroupMemberAddEvent, GroupMemberRemoveEvent,
                          FriendAddEvent, FriendDelEvent,
                          C2CMsgRejectEvent, C2CMsgReceiveEvent)):
        return _notice_event(
            event,
            resolver=resolver or get_identity_resolver(),
            self_id=resolved_self_id,
        )

    logger.debug(f'unsupported adapter event ignored: {type(event).__name__}')
    return None
