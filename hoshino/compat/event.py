"""OneBot v11 形状的事件模型与 adapter 入口（原 ticket 06 的通用侧）。

插件看到的事件必须仍是 nb1 / OneBot v11 的形状：``ev['group_id']``、
``ev['user_id']``、``ev['message_id']``、``ev['to_me']``、``ev.sender.role``、
``ev['raw_message']``、``ev.message``。本模块只保留与平台无关的部分：

- :class:`Sender` / :class:`CQEvent`：OneBot 形状的事件对象；
- :class:`EventDeduper`：按原始 ``message_id`` 去重（进程内单例）；
- :class:`MessageIdMap`：字符串 ``message_id`` ↔ 进程内 int；
- :func:`from_adapter_event`：公共入口，延迟委托给
  :mod:`hoshino.compat.qq.events`。

adapter-qq 的事件类、字段映射、mention 归一化都在
``hoshino/compat/qq/events.py``；本模块顶层不 import 任何 adapter。
"""

from __future__ import annotations

import time
from typing import Any, Optional

from nonebot.adapters import Event as AdapterEvent

__all__ = [
    'CQEvent',
    'EventDeduper',
    'MessageIdMap',
    'from_adapter_event',
]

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
    def name(self) -> str:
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


def from_adapter_event(
    event: AdapterEvent,
    *,
    resolver=None,
    deduper: Optional[EventDeduper] = None,
    message_ids: Optional[MessageIdMap] = None,
    self_id: Optional[int] = None,
) -> Optional[CQEvent]:
    """把 adapter 事件包成 OneBot 形状的 :class:`CQEvent`。

    返回 ``None`` 表示该事件被去重丢弃，或本兼容层不承诺的 adapter 事件
    （guild 等）；调用方（分发器）据此跳过。

    参数都可注入：``resolver`` 默认由 :mod:`hoshino.compat.identity` 提供，
    ``deduper`` / ``message_ids`` 默认用进程内单例，``self_id`` 默认取
    ``HOSHINO_SELF_ID``。测试应显式注入前三个，避免全局状态互相影响。

    目前只有 adapter-qq 一个实现，翻译在
    :func:`hoshino.compat.qq.events.normalize_event`；延迟 import 是为了
    避免 ``compat/event.py`` 与 ``compat/qq/events.py`` 的循环依赖。
    """
    from .qq.events import normalize_event

    return normalize_event(
        event,
        deduper=deduper or _DEDUPER,
        message_ids=message_ids or _MESSAGE_IDS,
        resolver=resolver,
        self_id=self_id,
    )
