"""adapter-qq 的平台限制：被动回复配额、主动消息闸门、发送目标。

这些规则是官方平台（而不是 OneBot）特有的，原样从
:mod:`hoshino.compat.bot` 搬来：

- 一条入站消息的 ``msg_id`` 默认只能回 5 条（bot 是群主/管理员时 50 条），
  窗口 60 分钟；``msg_seq`` 全局递增；
- 主动消息要过 env 开关 + 群白名单，再逐群确认 ``allow_proactive_msg``；
- 群/私聊目标内部一律用 openid。

``BotProxy`` 仍持有本模块的实例（``ledger`` / ``proactive``）并负责 OneBot
形状的门面；这里只放平台规则本身，便于在不碰插件接口的前提下替换实现。
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, Iterable, Optional, Tuple

from hoshino import log

logger = log.new_logger('hoshino.compat.qq.limits')

__all__ = [
    'ADMIN_PASSIVE_LIMIT',
    'DEFAULT_GROUP_ROLE_TTL',
    'DEFAULT_MEMBER_INFO_TTL',
    'DEFAULT_MEMBER_QPM',
    'DEFAULT_MSG_ID_TTL',
    'DEFAULT_PASSIVE_LIMIT',
    'DEFAULT_PROACTIVE_DAILY_PER_GROUP',
    'DEFAULT_PROACTIVE_QPM',
    'DEFAULT_PROACTIVE_STATE_TTL',
    'DEFAULT_QUOTA_WINDOW',
    'PASSIVE_ADMIN_GROUPS_ENV',
    'PROACTIVE_DAILY_ENV',
    'PROACTIVE_ENABLED_ENV',
    'PROACTIVE_GROUPS_ENV',
    'PROACTIVE_QPM_ENV',
    'PassiveReplyLedger',
    'PassiveSlot',
    'ProactiveGate',
    'SendTarget',
]

#: 普通群（bot 不是管理员）一条入站消息可被动回复的次数。
DEFAULT_PASSIVE_LIMIT = 5
#: bot 是群主/管理员时的被动回复次数。
ADMIN_PASSIVE_LIMIT = 50
#: 真实 message_id 的可用窗口（spec §5.5：6 分钟）。
DEFAULT_MSG_ID_TTL = 360.0
#: 被动回复配额窗口（spec §5.5：60 分钟）。
DEFAULT_QUOTA_WINDOW = 3600.0
#: bot 群内角色缓存时间，避免每条消息都打一次 get_group_bot_state。
DEFAULT_GROUP_ROLE_TTL = 600.0
#: 群 ``allow_proactive_msg`` 缓存时间（主动消息逐群开关也要 10 分钟缓存）。
DEFAULT_PROACTIVE_STATE_TTL = 600.0
#: 主动消息 bot 维度每分钟上限：认证 60 / 未认证 30，默认按保守的 30。
DEFAULT_PROACTIVE_QPM = 30
#: 主动消息单群每天上限。
DEFAULT_PROACTIVE_DAILY_PER_GROUP = 1000
#: ``get_group_member_info`` 缓存时间（群名片/角色变化不频繁）。
DEFAULT_MEMBER_INFO_TTL = 600.0
#: ``get_group_member_info`` 每分钟上限；平台对成员查询有限制，按保守的 30 QPM。
DEFAULT_MEMBER_QPM = 30

PROACTIVE_ENABLED_ENV = 'HOSHINO_PROACTIVE_MSG'
PROACTIVE_GROUPS_ENV = 'HOSHINO_PROACTIVE_GROUPS'
PROACTIVE_QPM_ENV = 'HOSHINO_PROACTIVE_QPM'
PROACTIVE_DAILY_ENV = 'HOSHINO_PROACTIVE_DAILY_PER_GROUP'
PASSIVE_ADMIN_GROUPS_ENV = 'HOSHINO_PASSIVE_ADMIN_GROUPS'

_TRUE_VALUES = {'1', 'true', 'yes', 'on', 'y', 't'}


def env_flag(name: str) -> bool:
    import os

    return os.environ.get(name, '').strip().lower() in _TRUE_VALUES


def env_csv(name: str) -> set[str]:
    import os

    raw = os.environ.get(name, '')
    return {item.strip() for item in raw.split(',') if item.strip()}


def env_int(name: str, default: int) -> int:
    import os

    raw = os.environ.get(name, '').strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning(f'环境变量 {name}={raw!r} 不是整数，使用默认值 {default}')
        return default


def field(obj: Any, name: str, default: Any = None) -> Any:
    """同时兼容 dict 与 pydantic / SimpleNamespace 返回值。"""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


@dataclass
class PassiveSlot:
    """一次已占用的被动回复配额。"""

    message_id: str
    msg_seq: int
    used: int
    limit: int

    @property
    def remaining(self) -> int:
        return max(self.limit - self.used, 0)


@dataclass
class _LedgerEntry:
    used: int = 0
    window_start: float = 0.0
    last_seen: float = 0.0


class PassiveReplyLedger:
    """按 ``msg_id`` 记账的被动回复台账（内存态）。

    - ``remember`` / ``remember_event``：记录入站消息的原始 id，并按
      ``(group_openid, user_openid)``、``group_openid`` 建立 6 分钟索引；
      同时记住进程内 int ``message_id`` → 原始 id / 目标的映射，供
      ``delete_msg`` 与 ``reply`` 段反查。
    - ``reserve``：占用一条配额并分配全局递增的 ``msg_seq``；返回 ``None``
      表示没有可用 msg_id 或配额已耗尽，调用方应转主动消息。
    """

    def __init__(self, *, ttl: float = DEFAULT_MSG_ID_TTL,
                 window: float = DEFAULT_QUOTA_WINDOW,
                 clock=time.monotonic):
        self.ttl = float(ttl)
        self.window = float(window)
        self._clock = clock
        self._entries: Dict[str, _LedgerEntry] = {}
        self._latest: Dict[Tuple[Optional[str], Optional[str]], str] = {}
        self._latest_group: Dict[str, str] = {}
        self._targets: Dict[int, Tuple[Optional[str], Optional[str], str]] = {}
        self._seq = 0

    # ------------------------------------------------------------- 记录

    def remember(self, group_openid: Optional[str], user_openid: Optional[str],
                 raw_message_id: str, *, message_id: Optional[int] = None) -> None:
        """登记一条真实入站 message_id；``message_id`` 是进程内 int id。"""
        if not raw_message_id:
            return
        raw_message_id = str(raw_message_id)
        now = self._clock()
        self._prune(now)

        entry = self._entries.get(raw_message_id)
        if entry is None:
            entry = _LedgerEntry(window_start=now)
            self._entries[raw_message_id] = entry
        entry.last_seen = now

        self._latest[(group_openid, user_openid)] = raw_message_id
        if group_openid is not None:
            self._latest_group[group_openid] = raw_message_id
        if message_id is not None:
            self._targets[int(message_id)] = (
                group_openid, user_openid, raw_message_id)

    # ------------------------------------------------------------- 查询

    def latest_for(self, group_openid: Optional[str],
                   user_openid: Optional[str]) -> Optional[str]:
        now = self._clock()
        self._prune(now)
        raw = self._latest.get((group_openid, user_openid))
        return raw if raw else None

    def latest_for_group(self, group_openid: str) -> Optional[str]:
        now = self._clock()
        self._prune(now)
        return self._latest_group.get(group_openid)

    def raw_for_message_id(self, message_id: int) -> Optional[str]:
        target = self._targets.get(int(message_id))
        return target[2] if target else None

    def target_for_message_id(
            self, message_id: int) -> Optional[Tuple[Optional[str], Optional[str], str]]:
        return self._targets.get(int(message_id))

    # ------------------------------------------------------------- 配额

    def reserve(self, group_openid: Optional[str], user_openid: Optional[str],
                limit: int, *, raw_message_id: Optional[str] = None) -> Optional[PassiveSlot]:
        """占用一条配额；无可用 msg_id / 配额耗尽时返回 ``None``。"""
        now = self._clock()
        self._prune(now)

        raw = str(raw_message_id) if raw_message_id else None
        explicit = raw is not None
        if raw is None:
            raw = self.latest_for(group_openid, user_openid)
            if raw is None and group_openid is not None and user_openid is None:
                raw = self.latest_for_group(group_openid)
        if raw is None:
            return None

        entry = self._entries.get(raw)
        if entry is None:
            if not explicit:
                return None
            entry = _LedgerEntry(window_start=now, last_seen=now)
            self._entries[raw] = entry
        elif explicit and now - entry.last_seen >= self.ttl:
            # 显式传入的 msg_id 已超过 6 分钟窗口，不能再当被动回复用。
            return None

        if now - entry.window_start >= self.window:
            entry.used = 0
            entry.window_start = now
        if entry.used >= limit:
            return None

        entry.used += 1
        entry.last_seen = now
        self._seq += 1
        return PassiveSlot(raw, self._seq, entry.used, limit)

    def next_seq(self) -> int:
        """重试（如 40054005 msg_seq 冲突）时取下一个全局序号。"""
        self._seq += 1
        return self._seq

    # ------------------------------------------------------------- 内部

    def _prune(self, now: float) -> None:
        expired = [
            raw for raw, entry in self._entries.items()
            if now - entry.last_seen >= self.ttl
            and now - entry.window_start >= self.window
        ]
        for raw in expired:
            del self._entries[raw]

        # latest 索引按 6 分钟窗口过期；quota entry 还要留到 60 分钟窗口结束，
        # 因此不能只靠 entry 是否还在来判断。
        stale_latest = [
            key for key, raw in self._latest.items()
            if raw not in self._entries
            or now - self._entries[raw].last_seen >= self.ttl
        ]
        for key in stale_latest:
            del self._latest[key]

        stale_groups = [
            group for group, raw in self._latest_group.items()
            if raw not in self._entries
            or now - self._entries[raw].last_seen >= self.ttl
        ]
        for group in stale_groups:
            del self._latest_group[group]

        stale_targets = [
            message_id for message_id, (_g, _u, raw) in self._targets.items()
            if raw not in self._entries
            or now - self._entries[raw].last_seen >= self.ttl
        ]
        for message_id in stale_targets:
            del self._targets[message_id]


class ProactiveGate:
    """主动消息闸门：开关 + 群白名单 + 限流。

    开关与白名单默认每次检查都读环境变量（测试直接 ``monkeypatch.setenv``）；
    构造参数优先，便于 08 的 ``broadcast`` 注入固定策略。
    """

    def __init__(self, *, enabled: Optional[bool] = None,
                 groups: Optional[Iterable[str]] = None,
                 qpm: Optional[int] = None,
                 daily_per_group: Optional[int] = None,
                 state_lookup=None,
                 state_ttl: float = DEFAULT_PROACTIVE_STATE_TTL,
                 clock=time.monotonic):
        self._enabled = enabled
        self._groups = None if groups is None else {str(g).strip() for g in groups}
        self._qpm = qpm
        self._daily = daily_per_group
        self._state_lookup = state_lookup
        self._state_ttl = state_ttl
        self._clock = clock
        self._minute_window: Deque[float] = deque()
        self._daily_counts: Dict[str, Deque[float]] = {}
        self._group_states: Dict[str, Tuple[Optional[bool], float]] = {}

    def _groups_now(self) -> set[str]:
        return self._groups if self._groups is not None else env_csv(PROACTIVE_GROUPS_ENV)

    def _enabled_now(self) -> bool:
        return self._enabled if self._enabled is not None else env_flag(PROACTIVE_ENABLED_ENV)

    def configured(self, *, group_openid: Optional[str] = None,
                   group_vuin: Optional[int] = None) -> bool:
        if self._enabled_now():
            return True
        groups = self._groups_now()
        if group_openid is not None and group_openid in groups:
            return True
        if group_vuin is not None and str(group_vuin) in groups:
            return True
        return False

    async def _allow_proactive_for_group(
            self, group_openid: str) -> Optional[bool]:
        """查 ``get_group_bot_state(group_id).allow_proactive_msg``（10 分钟缓存）。

        返回 ``None`` 表示“查不到”：API 异常或字段缺失时 WARN 并回退到 env
        判断——不能因为一次 API 失败就把整批主动消息静默丢掉。
        """
        now = self._clock()
        cached = self._group_states.get(group_openid)
        if cached is not None and now < cached[1]:
            return cached[0]
        if self._state_lookup is None:
            return None
        try:
            state = await self._state_lookup(group_openid)
        except Exception as exc:
            logger.warning(
                f'无法获取群 {group_openid} 的 allow_proactive_msg：{exc!r}；'
                f'回退到环境变量判断（{PROACTIVE_ENABLED_ENV} / {PROACTIVE_GROUPS_ENV}）')
            return None
        allowed = field(state, 'allow_proactive_msg', None)
        if allowed is None:
            logger.warning(
                f'群 {group_openid} 的 get_group_bot_state 未返回 '
                f'allow_proactive_msg；回退到环境变量判断')
            return None
        allowed = bool(allowed)
        self._group_states[group_openid] = (allowed, now + self._state_ttl)
        return allowed

    async def check(self, *, group_openid: Optional[str] = None,
                    group_vuin: Optional[int] = None) -> Tuple[bool, str]:
        """返回 ``(是否允许, 原因)``；允许时同时占用一条限流额度。

        env 开关/白名单是第一道闸门；群内 ``allow_proactive_msg`` 是第二道
        （官方平台的两个开关彼此独立）。私聊没有群状态可查，只走 env。
        """
        if not self.configured(group_openid=group_openid, group_vuin=group_vuin):
            return False, '主动消息开关未开启（未设置 HOSHINO_PROACTIVE_MSG / 群白名单）'

        if group_openid is not None:
            allowed = await self._allow_proactive_for_group(group_openid)
            if allowed is False:
                return False, (f'群 {group_openid} 未开启 allow_proactive_msg '
                               f'（get_group_bot_state），主动消息丢弃')

        now = self._clock()
        qpm = self._qpm if self._qpm is not None else env_int(
            PROACTIVE_QPM_ENV, DEFAULT_PROACTIVE_QPM)
        daily = self._daily if self._daily is not None else env_int(
            PROACTIVE_DAILY_ENV, DEFAULT_PROACTIVE_DAILY_PER_GROUP)

        while self._minute_window and now - self._minute_window[0] >= 60.0:
            self._minute_window.popleft()
        if len(self._minute_window) >= qpm:
            return False, f'主动消息限流（bot 维度 {qpm} qpm）'

        group_key = group_openid or '__private__'
        bucket = self._daily_counts.setdefault(group_key, deque())
        while bucket and now - bucket[0] >= 86400.0:
            bucket.popleft()
        if len(bucket) >= daily:
            return False, f'主动消息限流（群 {group_key} 每日 {daily} 条）'

        self._minute_window.append(now)
        bucket.append(now)
        return True, 'ok'


@dataclass
class SendTarget:
    """一次发送的目标（群或私聊），内部一律用 openid。

    原 ``_Target``；跨出本模块后不再是私有名字，但字段仍是 qq 语义
    （openid + vuin 对照），只应由兼容层内部使用。
    """

    is_private: bool
    group_vuin: Optional[int] = None
    group_openid: Optional[str] = None
    user_vuin: Optional[int] = None
    user_openid: Optional[str] = None
