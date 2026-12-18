"""adapter-qq 的发送/查询编排（原 :class:`hoshino.compat.bot.BotProxy` 的实现侧）。

``BotProxy`` 只保留 OneBot 形状的门面（``send`` / ``finish`` / ``silence`` /
``get_group_info`` …）和 adapter 调用缝 ``_call_api``；真正依赖官方平台语义的
部分全部在这里：

- **身份**：事件里是 vuin，出站前换成 openid（``vuin_to_openid`` 只读）；
- **被动回复**：用台账分配 ``msg_id`` / ``msg_seq``，配额耗尽转主动消息；
- **主动消息**：先过 :class:`~hoshino.compat.qq.limits.ProactiveGate`；
- **消息整形**：reply 反查、at 段目标换 openid 并以 Markdown 真 @（纯文本群消息）、
  ``at_sender`` 真 @（含媒体/私聊时退回昵称前缀）、多图拆条、超长分片；
- **群查询/禁言/撤回**：adapter-qq 的 API 名与返回字段映射。

传输层不自己持有 adapter bot：所有 API 调用都转给
``owner._call_api``。测试替换 ``bot._call_api`` 后仍然生效，因为这里每次
动态取 ``self._owner._call_api``。
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Any, Deque, Dict, Iterable, Optional, Tuple

from hoshino import log
from hoshino.compat.message import Message, MessageSegment

from .api import build_member_mute_state, is_adapter_message
from .limits import (
    ADMIN_PASSIVE_LIMIT,
    DEFAULT_GROUP_ROLE_TTL,
    DEFAULT_MEMBER_INFO_TTL,
    DEFAULT_MEMBER_QPM,
    DEFAULT_PASSIVE_LIMIT,
    PASSIVE_ADMIN_GROUPS_ENV,
    PassiveReplyLedger,
    PassiveSlot,
    ProactiveGate,
    SendTarget,
    env_csv,
    field,
)

#: 文本分片阈值；官方单条约 2000 字符，保守取 1500。
DEFAULT_MAX_TEXT_CHARS = 1500

#: 沿用 ``hoshino.compat.bot`` 的 logger 名：运维/测试按这个名字过滤发送日志。
logger = log.new_logger('hoshino.compat.bot')

__all__ = ['DEFAULT_MAX_TEXT_CHARS', 'QQTransport', 'logger']


class QQTransport:
    """官方平台出站实现；门面由 :class:`hoshino.compat.bot.BotProxy` 暴露。"""

    def __init__(self, owner, *, ledger: Optional[PassiveReplyLedger] = None,
                 proactive: Optional[ProactiveGate] = None,
                 admin_groups: Optional[Iterable[str]] = None,
                 max_text_chars: int = DEFAULT_MAX_TEXT_CHARS,
                 member_qpm: Optional[int] = None,
                 clock=time.monotonic):
        self._owner = owner
        self.ledger = ledger or PassiveReplyLedger(clock=clock)
        self.proactive = proactive or ProactiveGate(
            clock=clock, state_lookup=self._group_bot_state)
        self.max_text_chars = int(max_text_chars)
        self._clock = clock
        groups = admin_groups if admin_groups is not None else env_csv(
            PASSIVE_ADMIN_GROUPS_ENV)
        self._admin_groups = {str(g).strip() for g in groups if str(g).strip()}
        self._group_limits: Dict[str, Tuple[int, float]] = {}
        self._member_qpm = member_qpm
        self._member_cache: Dict[Tuple[str, str], Tuple[Dict[str, Any], float]] = {}
        self._member_calls: Deque[float] = deque()
        self._sleep = asyncio.sleep

    # ------------------------------------------------------------- adapter 缝

    async def _call_api(self, api: str, **params):
        """转给门面的 ``_call_api``；每次动态取，测试 monkeypatch 就能生效。"""
        return await self._owner._call_api(api, **params)

    # ------------------------------------------------------------- 身份

    def _get_store(self):
        store = self._owner._store
        if store is not None:
            return store
        from hoshino.compat.identity import get_identity_resolver

        resolver = get_identity_resolver()
        store = getattr(resolver, 'store', None)
        if store is None:
            raise RuntimeError(
                'BotProxy 需要 IdentityStore 才能把 vuin 换成 openid：'
                '请注入 store，或使用 IdentityStoreResolver 作为身份解析器。'
            )
        # 写回门面属性：``bot._store = store`` 与惰性解析共用同一处状态。
        self._owner._store = store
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

    def _target_from_event(self, event) -> SendTarget:
        message_type = event.get('message_type')
        is_private = message_type == 'private' or (
            message_type is None and event.get('group_id') is None)

        user_vuin = event.get('user_id')
        user_vuin = int(user_vuin) if user_vuin is not None else None

        if is_private:
            if user_vuin is None:
                raise RuntimeError('私聊事件缺少 user_id，无法确定发送目标')
            return SendTarget(
                is_private=True,
                user_vuin=user_vuin,
                user_openid=self._openid_for_vuin(user_vuin),
            )

        group_vuin = event.get('group_id')
        if group_vuin is None:
            raise RuntimeError('群事件缺少 group_id，无法确定发送目标')
        group_vuin = int(group_vuin)
        target = SendTarget(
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

    def _remember_event(self, event, raw: str,
                        target: Optional[SendTarget] = None) -> None:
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
        """发到事件主体；silence 判定在门面做，这里只管平台语义。"""
        target = self._target_from_event(event)
        raw_hint = self._fresh_raw_message_id(event)
        if raw_hint:
            self._remember_event(event, raw_hint, target=target)
        # 先归一化出站段（at 段目标换成 openid，保留为 at 段），再补
        # at_sender 的 at 段。含 at 的群聊纯文本消息在发送前转成 Markdown
        # （msg_type=2，官方群聊仅 Markdown 消息支持 <qqbot-at-user> 真 @）。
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
        target = SendTarget(
            is_private=False,
            group_vuin=self._resolve_param_vuin(group_id),
            group_openid=self._resolve_param_openid(group_id),
        )
        return await self._dispatch(target, message, explicit_msg_id=explicit)

    async def send_private_msg(self, *, user_id, message, **kwargs):
        kwargs.pop('self_id', None)
        explicit = kwargs.pop('msg_id', None)
        target = SendTarget(
            is_private=True,
            user_vuin=self._resolve_param_vuin(user_id),
            user_openid=self._resolve_param_openid(user_id),
        )
        return await self._dispatch(target, message, explicit_msg_id=explicit)

    async def _dispatch(self, target: SendTarget, message,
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
            adapter_message = self._part_to_adapter(part, target)
            if adapter_message is None:
                continue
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

    async def _reserve_slot(self, target: SendTarget,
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

    def _candidate_message_id(self, target: SendTarget,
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
            role = field(state, 'member_role')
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

    async def _call_send(self, target: SendTarget, adapter_message: Any,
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
        if is_adapter_message(message):
            return Message.from_adapter(message)
        if isinstance(message, MessageSegment):
            return Message([message])
        if isinstance(message, (str, list, tuple, dict)):
            return Message(message)
        return Message(str(message))

    def _openid_for_at(self, target: Any) -> Optional[str]:
        """把 at 段目标（vuin 数字串或已是 openid）换成 openid。

        换不到时返回 None 并打 warning：宁可丢掉这次 @，也不要把原生 vuin
        或未知 id 拼成 at 标签发到群里变成死链。
        """
        text = str(target).strip()
        if not text:
            return None
        if not text.isdigit():
            return text
        try:
            return self._openid_for_vuin(int(text))
        except Exception as exc:
            logger.warning(
                f'at 目标 {text} 无法换成 openid，丢弃该 @ 段：{exc}')
            return None

    def _normalize_outbound(self, message: Message) -> Message:
        """出站段整形：``reply`` 反查原始 id；``at`` 目标换成 openid。

        群聊里 @ 指定成员只有 Markdown 消息（``msg_type=2``）支持，格式是
        ``<qqbot-at-user id="member_openid" />``；旧 ``<@openid>`` 协议已被官方
        标记弃用，文本消息里发出去只会原样显示。因此：
        - ``at`` 用户：把 vuin / openid 统一成 openid，保留为 ``at`` 段，
          在 :meth:`_part_to_adapter` 中按整条消息是否为纯文本决定是否转 Markdown；
          目标无法解析时丢弃（避免把原生数字 ID 当 openid 发出）；
        - ``at all``：降级为纯文本 ``@全体成员``。
        """
        normalized = Message()
        for segment in message:
            if segment.type == 'at':
                target = str(segment.data.get('qq', '')).strip()
                if target == 'all':
                    normalized.append(MessageSegment.text('@全体成员 '))
                else:
                    openid = self._openid_for_at(target)
                    if openid:
                        normalized.append(MessageSegment.at(openid))
                continue
            if segment.type == 'reply':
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

    #: 能放进 Markdown 消息的段；图片/语音等媒体不能与 ``msg_type=2`` 同条。
    _MARKDOWN_SEGMENT_TYPES = frozenset({'text', 'at', 'reply'})

    def _can_markdown(self, message: Message) -> bool:
        return bool(message) and all(
            segment.type in self._MARKDOWN_SEGMENT_TYPES for segment in message)

    def _to_markdown(self, message: Message) -> str:
        chunks = []
        for segment in message:
            if segment.type == 'text':
                chunks.append(str(segment.data.get('text', '')))
            elif segment.type == 'at':
                target = str(segment.data.get('qq', '')).strip()
                if target == 'all':
                    chunks.append('<qqbot-at-everyone />')
                elif target:
                    chunks.append(f'<qqbot-at-user id="{target}" />')
        return ''.join(chunks)

    def _part_to_adapter(self, part: Message, target: SendTarget):
        has_at = any(segment.type == 'at' for segment in part)
        if has_at and not target.is_private and self._can_markdown(part):
            converted = Message([MessageSegment(
                type_='markdown', data={'content': self._to_markdown(part)})])
            for segment in part:
                if segment.type == 'reply':
                    converted.append(segment)
            return converted.to_adapter()
        if has_at:
            logger.warning(
                '当前消息无法使用 Markdown 真 @（含图片等媒体段或私聊），已丢弃 at 段')
            stripped = Message([segment for segment in part
                                if segment.type != 'at'])
            if not stripped:
                return None
            return stripped.to_adapter()
        return part.to_adapter()

    def _apply_at_sender(self, message: Message, event,
                         target: SendTarget) -> Message:
        """群聊纯文本消息里在消息前加真正的 at 段 @ 发送者。

        群聊真 @ 需要整条消息走 Markdown（``<qqbot-at-user>``）；
        含图片等媒体段、私聊或身份缺失时退回昵称前缀，避免额外拆条或
        发出无法渲染的文本标签。
        """
        if (not target.is_private and target.user_openid
                and self._can_markdown(message)):
            return Message([MessageSegment.at(target.user_openid),
                            MessageSegment.text(' ')]) + message

        nickname = ''
        sender = event.get('sender') if hasattr(event, 'get') else None
        if sender:
            nickname = sender.get('nickname') or sender.get('card') or ''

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
        member_count = field(info, 'group_member_num') or 0
        return {
            'group_id': self._resolve_param_vuin(group_id),
            'group_name': field(info, 'group_name') or '',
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
        username = field(member, 'username') or ''
        result = {
            'group_id': self._resolve_param_vuin(group_id),
            'user_id': self._resolve_param_vuin(user_id),
            'nickname': username,
            'card': username,
            'role': field(member, 'member_role') or '',
            'bot': bool(field(member, 'bot', False)),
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
        group_openid = self._resolve_param_openid(group_id)
        user_openid = self._resolve_param_openid(user_id)
        member = build_member_mute_state(user_openid, duration)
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
