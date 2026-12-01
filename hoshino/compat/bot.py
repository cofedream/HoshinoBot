"""nb1 ``bot`` 门面与被动回复台账（ticket 07）。

插件里的 ``bot.send(ev, msg, at_sender=True)`` / ``bot.finish`` / ``bot.silence``
/ ``bot.get_self_ids`` 以及与 nb1 同名的 API 名全部落在这里。官方平台出站的三条
硬约束由本模块兜住：

- **被动回复配额**：一条入站消息的 ``msg_id`` 默认只能回 5 条（bot 是群主/管理员
  时 50 条），窗口 60 分钟；``msg_seq`` 全局递增。配额耗尽或拿不到可用
  ``msg_id`` 时改走主动消息，但主动消息必须先过闸门（环境变量或群白名单），
  未开启就 WARN + 丢弃，绝不抛出未捕获异常。
- **一条消息只能一种 ``msg_type``**：多图必须拆条（adapter 1.7.4 只上传
  ``image[-1]``，spike 02）；文本+单图可同条（spike 02 实测 API 接受）；超长文本按
  保守阈值分片（官方约 2000 字符上限，这里用 1500 留余量）。所有分片/多条都计入
  同一 ``msg_id`` 的配额。
- **身份**：事件里是 vuin，出站必须换成 openid。``at`` / ``reply`` 段在发送前
  转换；``vuin_to_openid`` 走 ticket 10 的 ``IdentityStore`` **只读查询**。

台账只在内存里（进程重启从空开始），符合 ticket 07 备注：6 分钟窗口，不持久化，
避免脏数据。

主动消息开关（``.env`` / 环境变量）::

    HOSHINO_PROACTIVE_MSG=true          # 全局允许主动消息
    HOSHINO_PROACTIVE_GROUPS=<openid>,<vuin>   # 群白名单（逗号分隔）
    HOSHINO_PROACTIVE_QPM=30            # bot 维度每分钟上限（认证 60 / 未认证 30）
    HOSHINO_PROACTIVE_DAILY_PER_GROUP=1000

主动消息除 env 外还要逐群确认 ``get_group_bot_state(group_id)`` 的
``allow_proactive_msg``（10 分钟缓存；API 失败时 WARN 并回退到 env 判断）。

被动回复档位：默认 5；若 ``get_group_bot_state`` 报告 bot 在该群的
``member_role`` 是 ``owner`` / ``admin``，按 50 处理。拿不到状态时降级为 5 并
WARN。可用 ``HOSHINO_PASSIVE_ADMIN_GROUPS`` 显式把群标成 50 档（openid 或 vuin），
用于 API 不可用或沙箱复核前兜底。
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import deque
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Deque, Dict, Iterable, Optional, Tuple

from nonebot.adapters.qq import Message as AdapterMessage

from hoshino import log

from .exception import FinishedException
from .message import Message, MessageSegment

__all__ = [
    'ADMIN_PASSIVE_LIMIT',
    'BotProxy',
    'DEFAULT_PASSIVE_LIMIT',
    'PassiveReplyLedger',
    'PassiveSlot',
    'ProactiveGate',
    'bot',
]

logger = log.new_logger('hoshino.compat.bot')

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
#: 文本分片阈值；官方单条约 2000 字符，保守取 1500。
DEFAULT_MAX_TEXT_CHARS = 1500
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


def _env_flag(name: str) -> bool:
    return os.environ.get(name, '').strip().lower() in _TRUE_VALUES


def _env_csv(name: str) -> set[str]:
    raw = os.environ.get(name, '')
    return {item.strip() for item in raw.split(',') if item.strip()}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, '').strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning(f'环境变量 {name}={raw!r} 不是整数，使用默认值 {default}')
        return default


def _field(obj: Any, name: str, default: Any = None) -> Any:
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
        return self._groups if self._groups is not None else _env_csv(PROACTIVE_GROUPS_ENV)

    def _enabled_now(self) -> bool:
        return self._enabled if self._enabled is not None else _env_flag(PROACTIVE_ENABLED_ENV)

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
        allowed = _field(state, 'allow_proactive_msg', None)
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
        qpm = self._qpm if self._qpm is not None else _env_int(
            PROACTIVE_QPM_ENV, DEFAULT_PROACTIVE_QPM)
        daily = self._daily if self._daily is not None else _env_int(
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
class _Target:
    """一次发送的目标（群或私聊），内部一律用 openid。"""

    is_private: bool
    group_vuin: Optional[int] = None
    group_openid: Optional[str] = None
    user_vuin: Optional[int] = None
    user_openid: Optional[str] = None


class BotProxy:
    """nb1 形状的 ``bot`` 门面。

    ``store`` 默认从 :func:`hoshino.compat.identity.get_identity_resolver`
    取底层的 ``IdentityStore``（只读使用 ``vuin_to_openid``）；测试或 08 可以
    显式注入。``_call_api`` 是唯一的 adapter 调用缝：默认转给 nb2 的
    ``bot.call_api``，测试 monkeypatch 它即可完全离线。
    """

    def __init__(self, *, store: Any = None,
                 ledger: Optional[PassiveReplyLedger] = None,
                 proactive: Optional[ProactiveGate] = None,
                 admin_groups: Optional[Iterable[str]] = None,
                 max_text_chars: int = DEFAULT_MAX_TEXT_CHARS,
                 member_qpm: Optional[int] = None,
                 clock=time.monotonic):
        self._store = store
        self.ledger = ledger or PassiveReplyLedger(clock=clock)
        self.proactive = proactive or ProactiveGate(
            clock=clock, state_lookup=self._group_bot_state)
        self.max_text_chars = int(max_text_chars)
        self._clock = clock
        groups = admin_groups if admin_groups is not None else _env_csv(
            PASSIVE_ADMIN_GROUPS_ENV)
        self._admin_groups = {str(g).strip() for g in groups if str(g).strip()}
        self._group_limits: Dict[str, Tuple[int, float]] = {}
        self._silences: Dict[Tuple[Any, Any], float] = {}
        self._member_qpm = member_qpm
        self._member_cache: Dict[Tuple[str, str], Tuple[dict, float]] = {}
        self._member_calls: Deque[float] = deque()
        self._sleep = asyncio.sleep

    # ------------------------------------------------------------- 兼容属性

    @property
    def config(self):
        """nb1 插件会读 ``bot.config.SUPERUSERS`` 等。"""
        from hoshino import config

        return config

    @property
    def self_id(self):
        from hoshino import config

        return config.SELF_ID if config.SELF_ID is not None else ''

    def get_self_ids(self) -> list[str]:
        import hoshino

        return list(hoshino.get_self_ids())

    # ------------------------------------------------------------- 身份

    def _get_store(self):
        if self._store is not None:
            return self._store
        from .identity import get_identity_resolver

        resolver = get_identity_resolver()
        store = getattr(resolver, 'store', None)
        if store is None:
            raise RuntimeError(
                'BotProxy 需要 IdentityStore 才能把 vuin 换成 openid：'
                '请注入 store，或使用 IdentityStoreResolver 作为身份解析器。'
            )
        self._store = store
        return store

    def _openid_for_vuin(self, vuin: int) -> str:
        openid = self._get_store().vuin_to_openid(int(vuin))
        if not openid:
            raise LookupError(f'vuin {vuin} 没有对应的 openid')
        return str(openid)

    def _vuin_for_openid(self, openid: str) -> Optional[int]:
        store = self._get_store()
        lookup = getattr(store, 'openid_to_vuin', None)
        if lookup is None:
            return None
        try:
            vuin = lookup(openid, create=False)
        except TypeError:
            vuin = lookup(openid)
        return int(vuin) if vuin is not None else None

    def _resolve_param_openid(self, value: Any) -> str:
        """API 参数既接受 vuin（int/数字串）也接受已经是 openid 的字符串。"""
        text = str(value).strip()
        if text.isdigit():
            return self._openid_for_vuin(int(text))
        return text

    def _resolve_param_vuin(self, value: Any) -> Optional[int]:
        text = str(value).strip()
        if text.isdigit():
            return int(text)
        return self._vuin_for_openid(text)

    # ------------------------------------------------------------- 事件目标

    def _target_from_event(self, event) -> _Target:
        message_type = event.get('message_type')
        is_private = message_type == 'private' or (
            message_type is None and event.get('group_id') is None)

        user_vuin = event.get('user_id')
        user_vuin = int(user_vuin) if user_vuin is not None else None

        if is_private:
            if user_vuin is None:
                raise RuntimeError('私聊事件缺少 user_id，无法确定发送目标')
            return _Target(
                is_private=True,
                user_vuin=user_vuin,
                user_openid=self._openid_for_vuin(user_vuin),
            )

        group_vuin = event.get('group_id')
        if group_vuin is None:
            raise RuntimeError('群事件缺少 group_id，无法确定发送目标')
        group_vuin = int(group_vuin)
        target = _Target(
            is_private=False,
            group_vuin=group_vuin,
            group_openid=self._openid_for_vuin(group_vuin),
            user_vuin=user_vuin,
        )
        if user_vuin is not None:
            try:
                target.user_openid = self._openid_for_vuin(user_vuin)
            except LookupError as exc:
                # 用户身份缺失不应拦住群消息；at_sender 会退化为昵称前缀。
                logger.warning(
                    f'无法把用户 vuin={user_vuin} 换成 openid，'
                    f'at_sender 将退化为昵称前缀：{exc}')
        return target

    def remember_event(self, event) -> None:
        """登记一条入站事件的 message_id，供后续 ``send`` / ``delete_msg`` 用。"""
        raw = self._fresh_raw_message_id(event)
        if not raw:
            return
        self._remember_event(event, raw)

    def _remember_event(self, event, raw: str, target: Optional[_Target] = None) -> None:
        try:
            target = target or self._target_from_event(event)
        except Exception as exc:
            logger.warning(f'登记事件 message_id 失败：{exc!r}')
            return
        self.ledger.remember(
            target.group_openid if not target.is_private else None,
            target.user_openid,
            str(raw),
            message_id=event.get('message_id'),
        )

    def _fresh_raw_message_id(self, event) -> Optional[str]:
        """返回仍在 6 分钟窗口内的原始 message_id；过期返回 ``None``。

        Event 的 ``time`` 是秒级 epoch；handler 里 await 很久才回复时，平台已经
        不接受这个 msg_id 了，必须转主动消息而不是硬发回去撞 40054xxx。
        """
        raw = event.get('raw_message_id') if hasattr(event, 'get') else None
        if not raw:
            return None
        stamp = event.get('time') if hasattr(event, 'get') else None
        if stamp is None:
            return str(raw)
        try:
            age = time.time() - float(stamp)
        except (TypeError, ValueError):
            return str(raw)
        if age >= self.ledger.ttl:
            logger.warning(
                f'入站 message_id={raw} 已超过 {self.ledger.ttl:.0f} 秒窗口'
                f'（age={age:.0f}s），不再作为被动回复使用')
            return None
        return str(raw)

    # ------------------------------------------------------------- 发送

    async def send(self, event, message, at_sender: bool = False, **kwargs):
        """nb1 的 ``bot.send``：发到事件主体，可带 ``at_sender``。"""
        if self._is_silenced(event):
            logger.info('当前用户/群处于 silence 窗口，丢弃本条回复')
            return None

        target = self._target_from_event(event)
        raw_hint = self._fresh_raw_message_id(event)
        if raw_hint:
            self._remember_event(event, raw_hint, target=target)
        # 先做 vuin→openid 归一化，再插入 at_sender 的 mention：at_sender 用的是
        # openid，若再归一化一次会被误判成 vuin（openid 也可能全为数字）。
        msg = self._normalize_outbound(self._to_message(message))
        if at_sender:
            msg = self._apply_at_sender(msg, event, target)
        explicit = kwargs.pop('msg_id', None)
        if explicit is None:
            explicit = raw_hint
        return await self._dispatch(target, msg, explicit_msg_id=explicit,
                                    normalized=True)

    async def send_group_msg(self, *, group_id, message, **kwargs):
        kwargs.pop('self_id', None)  # 单进程单 bot；显式 self_id 只做兼容忽略
        explicit = kwargs.pop('msg_id', None)
        target = _Target(
            is_private=False,
            group_vuin=self._resolve_param_vuin(group_id),
            group_openid=self._resolve_param_openid(group_id),
        )
        return await self._dispatch(target, message, explicit_msg_id=explicit)

    async def send_private_msg(self, *, user_id, message, **kwargs):
        kwargs.pop('self_id', None)
        explicit = kwargs.pop('msg_id', None)
        target = _Target(
            is_private=True,
            user_vuin=self._resolve_param_vuin(user_id),
            user_openid=self._resolve_param_openid(user_id),
        )
        return await self._dispatch(target, message, explicit_msg_id=explicit)

    async def send_msg(self, *, message_type=None, group_id=None, user_id=None,
                       message, **kwargs):
        if message_type == 'private':
            if user_id is None:
                raise ValueError('send_msg(message_type=private) 需要 user_id')
            return await self.send_private_msg(user_id=user_id, message=message,
                                               **kwargs)
        if group_id is not None:
            return await self.send_group_msg(group_id=group_id, message=message,
                                             **kwargs)
        if user_id is not None:
            return await self.send_private_msg(user_id=user_id, message=message,
                                               **kwargs)
        raise ValueError('send_msg 需要 group_id 或 user_id')

    async def finish(self, event, message=None, **kwargs):
        """nb1 的 ``bot.finish``：发完最后一条后抛出 :class:`FinishedException`。"""
        if message:
            await self.send(event, message, **kwargs)
        raise FinishedException('bot.finish')

    async def silence(self, event, ban_time, skip_su: bool = True):
        """nb1 的 ``bot.silence`` 的回复侧语义。

        官方平台没有 OneBot 的禁言动作语义（``set_group_ban`` 另有映射），这里
        按 ticket 07 的约定实现为「当前群/当前用户在该时长内不再回复」：命中
        窗口的 ``send`` 直接丢弃并记 INFO，其它群/用户不受影响。``skip_su``
        与 nb1 一致：超管不进入窗口。
        """
        user_id = event.get('user_id')
        if skip_su and user_id is not None:
            from hoshino import config

            superusers = {int(x) for x in config.SUPERUSERS}
            if int(user_id) in superusers:
                return
        key = (event.get('group_id'), user_id)
        self._silences[key] = self._clock() + float(ban_time)
        logger.info(
            f'silence: group={event.get("group_id")} user={user_id} '
            f'持续 {ban_time} 秒（仅抑制本群本用户的后续回复）')

    def _is_silenced(self, event) -> bool:
        key = (event.get('group_id'), event.get('user_id'))
        until = self._silences.get(key)
        if until is None:
            return False
        if self._clock() >= until:
            del self._silences[key]
            return False
        return True

    # ------------------------------------------------------------- 发送实现

    async def _dispatch(self, target: _Target, message,
                        *, explicit_msg_id: Optional[Any] = None,
                        normalized: bool = False):
        if normalized:
            msg = message if isinstance(message, Message) else self._to_message(message)
        else:
            msg = self._normalize_outbound(self._to_message(message))
        parts = self._split_message(msg)
        if not parts:
            return None

        results = []
        for part in parts:
            adapter_message = part.to_adapter()
            slot = await self._reserve_slot(target, explicit_msg_id)
            if slot is not None:
                params = {'msg_id': slot.message_id, 'msg_seq': slot.msg_seq}
            else:
                allowed, reason = await self.proactive.check(
                    group_openid=target.group_openid,
                    group_vuin=target.group_vuin,
                )
                if not allowed:
                    logger.warning(
                        f'被动回复配额已用尽/无可用 msg_id，且{reason}；'
                        f'丢弃消息：{"private" if target.is_private else target.group_openid}')
                    continue
                params = {}

            results.append(await self._call_send(
                target, adapter_message, params))
        return results[-1] if results else None

    async def _reserve_slot(self, target: _Target,
                            explicit_msg_id: Optional[Any]) -> Optional[PassiveSlot]:
        raw = self._candidate_message_id(target, explicit_msg_id)
        if raw is None:
            return None

        if target.is_private:
            limit = DEFAULT_PASSIVE_LIMIT
        else:
            limit = await self._passive_limit(target.group_openid,
                                              target.group_vuin)
        return self.ledger.reserve(
            target.group_openid if not target.is_private else None,
            target.user_openid,
            limit,
            raw_message_id=raw,
        )

    def _candidate_message_id(self, target: _Target,
                              explicit_msg_id: Optional[Any]) -> Optional[str]:
        """先找可用 msg_id；找不到就不该再去问 bot 群角色（主动消息路径）。"""
        raw: Optional[str] = None
        if explicit_msg_id is not None:
            if isinstance(explicit_msg_id, int) or str(explicit_msg_id).isdigit():
                raw = self.ledger.raw_for_message_id(int(explicit_msg_id))
                if raw is None:
                    logger.warning(
                        f'显式 message_id={explicit_msg_id} 无法反查原始 id，'
                        f'回退到台账中的最近一条')
            else:
                raw = str(explicit_msg_id)

        if raw is None:
            if target.is_private:
                raw = self.ledger.latest_for(None, target.user_openid)
            elif target.user_openid is not None:
                raw = self.ledger.latest_for(
                    target.group_openid, target.user_openid)
            else:
                raw = self.ledger.latest_for_group(target.group_openid)
        return raw

    async def _passive_limit(self, group_openid: Optional[str],
                             group_vuin: Optional[int]) -> int:
        keys = {key for key in (
            group_openid, str(group_vuin) if group_vuin is not None else None,
        ) if key}
        if keys & self._admin_groups:
            return ADMIN_PASSIVE_LIMIT

        now = self._clock()
        cached = self._group_limits.get(group_openid)
        if cached is not None and now < cached[1]:
            return cached[0]

        try:
            state = await self._call_api('get_group_bot_state',
                                         group_id=group_openid)
            role = _field(state, 'member_role')
            limit = (ADMIN_PASSIVE_LIMIT if role in ('owner', 'admin')
                     else DEFAULT_PASSIVE_LIMIT)
        except Exception as exc:
            logger.warning(
                f'无法获取群 {group_openid} 的 bot 状态，被动回复配额降级为 '
                f'{DEFAULT_PASSIVE_LIMIT} 次（需要 50 档请用 '
                f'{PASSIVE_ADMIN_GROUPS_ENV} 显式指定）：{exc!r}')
            limit = DEFAULT_PASSIVE_LIMIT

        self._group_limits[group_openid] = (limit, now + DEFAULT_GROUP_ROLE_TTL)
        return limit

    async def _group_bot_state(self, group_openid: str):
        """主动消息闸门的 API 缝：查群状态（测试 monkeypatch ``_call_api``）。"""
        return await self._call_api('get_group_bot_state', group_id=group_openid)

    async def _call_send(self, target: _Target, adapter_message: AdapterMessage,
                         params: Dict[str, Any]):
        api = 'send_to_c2c' if target.is_private else 'send_to_group'
        id_kwargs = (
            {'openid': target.user_openid} if target.is_private
            else {'group_openid': target.group_openid})
        try:
            return await self._call_api(
                api, message=adapter_message, **id_kwargs, **params)
        except Exception as exc:
            if params.get('msg_id') and '40054005' in str(exc):
                # msg_seq 与已用序号冲突：换下一个全局序号重试一次。
                new_seq = self.ledger.next_seq()
                logger.warning(
                    f'{api} 撞到 40054005（msg_seq 冲突），用 msg_seq={new_seq} 重试')
                retry_params = dict(params, msg_seq=new_seq)
                return await self._call_api(
                    api, message=adapter_message, **id_kwargs, **retry_params)
            raise

    # ------------------------------------------------------------- 消息整形

    def _to_message(self, message) -> Message:
        if isinstance(message, Message):
            return Message(message)
        if isinstance(message, AdapterMessage):
            return Message.from_adapter(message)
        if isinstance(message, MessageSegment):
            return Message([message])
        if isinstance(message, (str, list, tuple, dict)):
            return Message(message)
        return Message(str(message))

    def _normalize_outbound(self, message: Message) -> Message:
        """把出站消息里的 vuin（at）换成 openid，reply 的 int id 换成原始 id。"""
        normalized = Message()
        for segment in message:
            if segment.type == 'at':
                target = str(segment.data.get('qq', '')).strip()
                if target == 'all' or not target.isdigit():
                    normalized.append(segment)
                    continue
                try:
                    openid = self._openid_for_vuin(int(target))
                except LookupError as exc:
                    logger.warning(
                        f'出站 at 段无法把 vuin={target} 换成 openid，'
                        f'退化为纯文本：{exc}')
                    normalized.append(MessageSegment.text(f'@{target} '))
                    continue
                normalized.append(
                    MessageSegment(type_='at', data={'qq': openid}))
            elif segment.type == 'reply':
                reply_id = segment.data.get('id')
                raw = None
                if reply_id is not None and str(reply_id).isdigit():
                    raw = self.ledger.raw_for_message_id(int(reply_id))
                elif reply_id:
                    raw = str(reply_id)
                if raw is None:
                    logger.warning(
                        f'出站 reply 段的 message_id={reply_id} 无法反查原始 id，'
                        f'丢弃该段（平台本来也会丢弃 reference）')
                    continue
                normalized.append(
                    MessageSegment(type_='reply', data={'id': raw}))
            else:
                normalized.append(segment)
        return normalized

    def _apply_at_sender(self, message: Message, event, target: _Target) -> Message:
        nickname = ''
        sender = event.get('sender') if hasattr(event, 'get') else None
        if sender:
            nickname = sender.get('nickname') or sender.get('card') or ''

        if not target.is_private and target.user_openid:
            try:
                mention = MessageSegment(
                    type_='at', data={'qq': target.user_openid})
                return Message([mention, MessageSegment.text(' ')]) + message
            except Exception as exc:  # 渲染失败不能静默吞掉
                logger.warning(
                    f'at_sender 渲染失败，退化为昵称前缀：{exc!r}')

        if not nickname:
            logger.warning('at_sender 退化为昵称前缀失败：事件没有 nickname')
            return message
        return Message(f'{nickname} ') + message

    def _split_message(self, message: Message) -> list[Message]:
        """一条消息只能一种 msg_type：多图拆条，超长文本分片。

        文本+单图保持同一条（spike 02 实测 API 接受）；第二张图开始另起一条。
        超长文本优先按换行切，找不到换行再硬切。
        """
        parts: list[Message] = []
        current = Message()
        image_count = 0
        for segment in message:
            if segment.type == 'image':
                if image_count >= 1:
                    parts.append(current)
                    current = Message()
                    image_count = 0
                current.append(segment)
                image_count += 1
            else:
                current.append(segment)
        if current:
            parts.append(current)

        result: list[Message] = []
        for part in parts:
            result.extend(self._split_long_text(part))
        return [part for part in result if part]

    def _split_long_text(self, part: Message) -> list[Message]:
        if self.max_text_chars <= 0:
            return [part]
        if not any(segment.type == 'text'
                   and len(str(segment.data.get('text', ''))) > self.max_text_chars
                   for segment in part):
            return [part]

        result: list[Message] = []
        current = Message()
        for segment in part:
            if segment.type != 'text':
                current.append(segment)
                continue
            text = str(segment.data.get('text', ''))
            chunks = self._chunk_text(text)
            for chunk in chunks[:-1]:
                current.append(MessageSegment.text(chunk))
                result.append(current)
                current = Message()
            if chunks:
                current.append(MessageSegment.text(chunks[-1]))
        if current:
            result.append(current)
        return result

    def _chunk_text(self, text: str) -> list[str]:
        limit = self.max_text_chars
        chunks: list[str] = []
        remaining = text
        while len(remaining) > limit:
            cut = remaining.rfind('\n', 0, limit)
            if cut <= 0:
                cut = limit
            else:
                cut += 1  # 保留换行在分片末尾
            chunks.append(remaining[:cut])
            remaining = remaining[cut:]
        if remaining:
            chunks.append(remaining)
        return chunks

    # ------------------------------------------------------------- 其它 API

    async def get_group_info(self, *, group_id, self_id=None, **kwargs):
        group_openid = self._resolve_param_openid(group_id)
        info = await self._call_api('get_group_info', group_id=group_openid)
        member_count = _field(info, 'group_member_num') or 0
        return {
            'group_id': self._resolve_param_vuin(group_id),
            'group_name': _field(info, 'group_name') or '',
            'member_count': int(member_count),
            'max_member_count': int(member_count),
        }

    async def get_group_member_info(self, *, group_id, user_id, self_id=None,
                                    **kwargs):
        group_openid = self._resolve_param_openid(group_id)
        user_openid = self._resolve_param_openid(user_id)
        key = (str(group_openid), str(user_openid))

        now = self._clock()
        cached = self._member_cache.get(key)
        if cached is not None and now < cached[1]:
            return dict(cached[0])

        await self._member_rate_limit()
        member = await self._call_api(
            'get_group_member',
            group_openid=group_openid, member_openid=user_openid)
        username = _field(member, 'username') or ''
        result = {
            'group_id': self._resolve_param_vuin(group_id),
            'user_id': self._resolve_param_vuin(user_id),
            'nickname': username,
            'card': username,
            'role': _field(member, 'member_role') or '',
            'bot': bool(_field(member, 'bot', False)),
        }
        self._member_cache[key] = (result, self._clock() + DEFAULT_MEMBER_INFO_TTL)
        return dict(result)

    async def _member_rate_limit(self) -> None:
        """``get_group_member_info`` 的最小限速：60 秒窗口最多 30 次。

        pcrclanbattle 的批量查人会瞬间打满成员查询；超限时等窗口滑出再发，
        不丢请求、也不无限并发。``self._sleep`` 是测试缝。
        """
        qpm = self._member_qpm if self._member_qpm is not None else DEFAULT_MEMBER_QPM
        now = self._clock()
        while self._member_calls and now - self._member_calls[0] >= 60.0:
            self._member_calls.popleft()
        if len(self._member_calls) >= qpm:
            wait = 60.0 - (now - self._member_calls[0])
            if wait > 0:
                logger.info(f'get_group_member_info 触发 {qpm} qpm 限速，等待 {wait:.1f}s')
                await self._sleep(wait)
                now = self._clock()
                while self._member_calls and now - self._member_calls[0] >= 60.0:
                    self._member_calls.popleft()
        self._member_calls.append(now)

    async def set_group_ban(self, *, group_id, user_id, duration,
                            self_id=None, **kwargs):
        from nonebot.adapters.qq.models import SetMemberMuteState

        group_openid = self._resolve_param_openid(group_id)
        user_openid = self._resolve_param_openid(user_id)
        duration = int(duration)
        if duration > 0:
            member = SetMemberMuteState(
                op='add', member_openid=user_openid,
                mute_expire_at=timedelta(seconds=duration))
        else:
            member = SetMemberMuteState(op='del', member_openid=user_openid)
        return await self._call_api(
            'set_group_members_mute', group_id=group_openid, members=[member])

    async def delete_msg(self, *, message_id, self_id=None,
                         group_id=None, user_id=None, **kwargs):
        # 进程内 int id 必须先反查原始 ROBOT1.0_…；直接拿 int 调平台一定失败。
        mapped = None
        text_id = str(message_id)
        if isinstance(message_id, int) or text_id.isdigit():
            mapped = self.ledger.target_for_message_id(int(message_id))
            resolved_raw = mapped[2] if mapped is not None else None
        else:
            resolved_raw = text_id

        if group_id is not None or user_id is not None:
            target = (
                self._resolve_param_openid(group_id) if group_id is not None else None,
                self._resolve_param_openid(user_id) if user_id is not None else None,
                resolved_raw,
            )
        elif mapped is not None:
            target = mapped
        else:
            target = None

        if target is None or target[2] is None:
            logger.warning(
                f'delete_msg: 无法确定 message_id={message_id} 的原始 id/目标，'
                f'放弃撤回（请显式传 group_id/user_id，或先 remember_event）')
            return None

        group_openid, user_openid, raw = target
        if group_openid:
            return await self._call_api(
                'delete_group_message', group_openid=group_openid,
                message_id=raw)
        if user_openid:
            return await self._call_api(
                'delete_c2c_message', openid=user_openid, message_id=raw)
        logger.warning(f'delete_msg: message_id={message_id} 没有可用目标，放弃撤回')
        return None

    # ------------------------------------------------------------- adapter 缝

    async def _call_api(self, api: str, **params):
        """唯一的 adapter 调用缝；测试 monkeypatch 它。"""
        bot = self._adapter_bot(params.pop('self_id', None))
        return await bot.call_api(api, **params)

    def _adapter_bot(self, self_id=None):
        import hoshino

        return hoshino.get_bot(self_id)


#: 进程级门面；ticket 08 会把 ``hoshino.get_bot()`` 接到它上面。
bot = BotProxy()
