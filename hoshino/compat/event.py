"""adapter-qq 事件 → OneBot v11 形状的 ``CQEvent``（ticket 06）。

插件看到的事件必须仍是 nb1 / OneBot v11 的形状：``ev['group_id']``、
``ev['user_id']``、``ev['message_id']``、``ev['to_me']``、``ev.sender.role``、
``ev['raw_message']``、``ev.message``。adapter-qq 的事件字段与语义都不同，
这里负责抹平，并处理三个 P0：

- **AT 与全量双推**：按原始 ``message_id`` 做 120 秒去重；同一 id 只产出一个
  事件，后到的 AT 事件记 WARN（全量模式下实测不双推，这是未开全量的群兜底）。
- **mention 首段**：用 ``mentions[].is_you``（不能比较 ``self_id``）剥掉首段
  self mention，对紧随的 text ``lstrip()``，**text 为空则删除该段**——否则
  ``on_fullmatch`` 的 ``len(message) == 1`` 会被空段破坏。
- **to_me**：有 ``mentions`` 时按 ``is_you`` 重算（全量 @bot 时 adapter 给的是
  false）；没有 mentions（AT / C2C 事件）才回退 adapter 的声明值。``@全体成员``
  的 ``GroupMentionEveryone`` 没有 id、``is_you`` 恒为 True，不算 @ 本 bot。

身份一律经 :mod:`hoshino.compat.identity` 的解析器换成 **vuin**；解析器默认由
ticket 10 的 ``IdentityStore`` 构造，SQLite 路径**必须**由 ``HOSHINO_IDMAP_DB``
显式指向已导入的 idmap（未设置或库不存在都抛 ``RuntimeError``，不会自动建空库，
也不会用假 ID 静默降级）。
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

from .identity import IdentityResolver, get_identity_resolver
from .message import Message, MessageSegment

__all__ = [
    'CQEvent',
    'EventDeduper',
    'MessageIdMap',
    'from_adapter_event',
]

logger = log.new_logger('hoshino.compat.event')

#: 同一条消息的 AT / 全量事件在 120 秒内只算一次（spike 01：TTL 可缩到 2 分钟）。
DEFAULT_DEDUP_TTL = 120.0
#: 字符串 message_id ↔ 进程内 int 的映射保留 6 分钟（spec §5.5）。
DEFAULT_MESSAGE_ID_TTL = 360.0


class Sender(dict):
    """OneBot 形状的 ``sender``：既能 ``sender['role']`` 也能 ``sender.role``。"""

    def __getattr__(self, item):
        return self.get(item)


class CQEvent(dict):
    """OneBot v11 形状的事件对象。

    与 nb1 的 ``aiocqhttp.Event`` 一样是 ``dict``：``__getattr__`` 读字段，
    ``__setattr__`` 写字段，因此触发器可以直接做 ``event["prefix"] = ...``、
    ``event.message = oldmsg`` 这类 overlay。
    """

    @property
    def type(self) -> Optional[str]:
        return self.get('post_type')

    @property
    def detail_type(self) -> Optional[str]:
        return self.get(f'{self.type}_type') if self.type else None

    @property
    def sub_type(self) -> Optional[str]:
        return self.get('sub_type')

    @property
    def name(self) -> Optional[str]:
        name = f'{self.type}.{self.detail_type}'
        if self.sub_type:
            name += f'.{self.sub_type}'
        return name

    def __getattr__(self, key) -> Any:
        # 与 nb1 一致：缺失字段返回 None，插件里的 `if ev.anonymous:` 才能工作。
        return self.get(key)

    def __setattr__(self, key, value) -> None:
        self[key] = value

    def __repr__(self) -> str:
        return f'<CQEvent, {super().__repr__()}>'


class EventDeduper:
    """按原始 ``message_id`` 去重，TTL 默认 120 秒。

    时钟可注入，测试不需要 sleep；``is_duplicate`` 返回 True 表示这条消息
    已经产出过事件，调用方应直接丢弃。
    """

    def __init__(self, ttl: float = DEFAULT_DEDUP_TTL, *, clock=time.monotonic):
        self.ttl = float(ttl)
        self._clock = clock
        self._seen_at: dict[str, float] = {}

    def is_duplicate(self, raw_message_id: str) -> bool:
        now = self._clock()
        expired = [
            key for key, seen_at in self._seen_at.items()
            if now - seen_at >= self.ttl
        ]
        for key in expired:
            del self._seen_at[key]

        if raw_message_id in self._seen_at:
            return True
        self._seen_at[raw_message_id] = now
        return False


class MessageIdMap:
    """字符串 ``message_id`` → 进程内 int，并可反向查回（spec §5.5）。"""

    def __init__(self, ttl: float = DEFAULT_MESSAGE_ID_TTL, *,
                 clock=time.monotonic, first: int = 1):
        self.ttl = float(ttl)
        self._clock = clock
        self._next = int(first)
        self._to_int: dict[str, int] = {}
        self._to_raw: dict[int, str] = {}
        self._seen_at: dict[str, float] = {}

    def _prune(self) -> None:
        now = self._clock()
        expired = [
            key for key, seen_at in self._seen_at.items()
            if now - seen_at >= self.ttl
        ]
        for key in expired:
            message_id = self._to_int.pop(key)
            self._to_raw.pop(message_id, None)
            del self._seen_at[key]

    def to_int(self, raw_message_id: str) -> int:
        self._prune()
        message_id = self._to_int.get(raw_message_id)
        if message_id is None:
            message_id = self._next
            self._next += 1
            self._to_int[raw_message_id] = message_id
            self._to_raw[message_id] = raw_message_id
            self._seen_at[raw_message_id] = self._clock()
        return message_id

    def to_raw(self, message_id: int) -> Optional[str]:
        self._prune()
        return self._to_raw.get(int(message_id))


_DEDUPER = EventDeduper()
_MESSAGE_IDS = MessageIdMap()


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


def from_adapter_event(
    event: AdapterEvent,
    *,
    resolver: Optional[IdentityResolver] = None,
    deduper: Optional[EventDeduper] = None,
    message_ids: Optional[MessageIdMap] = None,
    self_id: Optional[int] = None,
) -> Optional[CQEvent]:
    """把一个 adapter-qq 事件包成 OneBot 形状的 :class:`CQEvent`。

    返回 ``None`` 表示该事件被去重丢弃，或本兼容层不承诺的 adapter 事件
    （guild 等）；调用方（ticket 08 的分发器）据此跳过。

    参数都可注入：``resolver`` 默认取 :func:`hoshino.compat.identity.get_identity_resolver`，
    ``deduper`` / ``message_ids`` 默认用进程内单例，``self_id`` 默认取
    ``HOSHINO_SELF_ID``。测试应显式注入前三个，避免全局状态互相影响。
    """
    resolved_self_id = _resolve_self_id(event, self_id)

    if isinstance(event, (GroupMessageCreateEvent, C2CMessageCreateEvent)):
        return _message_event(
            event,
            resolver=resolver or get_identity_resolver(),
            deduper=deduper or _DEDUPER,
            message_ids=message_ids or _MESSAGE_IDS,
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
