"""nb1 ``bot`` 门面（ticket 07）。

插件里的 ``bot.send(ev, msg, at_sender=True)`` / ``bot.finish`` / ``bot.silence``
/ ``bot.get_self_ids`` 以及与 nb1 同名的 API 名全部落在这里。

门面只负责两件事：把 nb1 的调用形状翻译成内部 transport 的入口，以及
``silence`` 这类与平台无关的回复抑制。真正的 adapter-qq 语义在
:mod:`hoshino.compat.qq.transport`：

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

``_call_api`` 是唯一的 adapter 调用缝：门面把它转给 nb2 的 ``bot.call_api``，
transport 再动态调用它，因此测试 monkeypatch ``bot._call_api`` 即可完全离线。
台账只在内存里（进程重启从空开始），符合 ticket 07 备注：6 分钟窗口，不持久化。
"""

from __future__ import annotations

import time
from typing import Any, Iterable, Optional

from .exception import FinishedException
from .qq.limits import (  # noqa: F401  对外重新导出，保持原 import 路径
    ADMIN_PASSIVE_LIMIT,
    DEFAULT_PASSIVE_LIMIT,
    PassiveReplyLedger,
    PassiveSlot,
    ProactiveGate,
)
from .qq.transport import DEFAULT_MAX_TEXT_CHARS, QQTransport, logger

__all__ = [
    'ADMIN_PASSIVE_LIMIT',
    'BotProxy',
    'DEFAULT_PASSIVE_LIMIT',
    'PassiveReplyLedger',
    'PassiveSlot',
    'ProactiveGate',
    'bot',
]


class BotProxy:
    """nb1 形状的 ``bot`` 门面。

    ``store`` 默认从 :func:`hoshino.compat.identity.get_identity_resolver`
    取底层的 ``IdentityStore``（只读使用 ``vuin_to_openid``）；测试或 08 可以
    显式注入。``_call_api`` 是唯一的 adapter 调用缝：默认转给 nb2 的
    ``bot.call_api``，测试 monkeypatch 它即可完全离线。

    平台语义由 :class:`hoshino.compat.qq.transport.QQTransport` 实现；这里
    保留 ``ledger`` / ``proactive`` / ``max_text_chars`` 属性，兼容既有用法。
    """

    def __init__(self, *, store: Any = None,
                 ledger: Optional[PassiveReplyLedger] = None,
                 proactive: Optional[ProactiveGate] = None,
                 admin_groups: Optional[Iterable[str]] = None,
                 max_text_chars: int = DEFAULT_MAX_TEXT_CHARS,
                 member_qpm: Optional[int] = None,
                 clock=time.monotonic):
        self._store = store
        self._clock = clock
        self._silences: dict[tuple[Any, Any], float] = {}
        self._qq = QQTransport(
            self,
            ledger=ledger,
            proactive=proactive,
            admin_groups=admin_groups,
            max_text_chars=max_text_chars,
            member_qpm=member_qpm,
            clock=clock,
        )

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

    @property
    def ledger(self) -> PassiveReplyLedger:
        return self._qq.ledger

    @property
    def max_text_chars(self) -> int:
        return self._qq.max_text_chars

    @max_text_chars.setter
    def max_text_chars(self, value):
        self._qq.max_text_chars = int(value)

    @property
    def proactive(self) -> ProactiveGate:
        return self._qq.proactive

    @property
    def _sleep(self):
        """测试缝：成员查询限速等待。转发到 transport，保持旧属性可用。"""
        return self._qq._sleep

    @_sleep.setter
    def _sleep(self, value):
        self._qq._sleep = value

    def get_self_ids(self) -> list[str]:
        import hoshino

        return list(hoshino.get_self_ids())

    # ------------------------------------------------------------- 发送

    async def send(self, event, message, at_sender: bool = False, **kwargs):
        """nb1 的 ``bot.send``：发到事件主体，可带 ``at_sender``。"""
        if self._is_silenced(event):
            logger.info('当前用户/群处于 silence 窗口，丢弃本条回复')
            return None
        return await self._qq.send(event, message, at_sender=at_sender, **kwargs)

    async def send_group_msg(self, *, group_id, message, **kwargs):
        return await self._qq.send_group_msg(
            group_id=group_id, message=message, **kwargs)

    async def send_private_msg(self, *, user_id, message, **kwargs):
        return await self._qq.send_private_msg(
            user_id=user_id, message=message, **kwargs)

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

    # ------------------------------------------------------------- 其它 API

    def remember_event(self, event) -> None:
        """登记一条入站事件的 message_id，供后续 ``send`` / ``delete_msg`` 用。"""
        self._qq.remember_event(event)

    async def get_group_info(self, *, group_id, self_id=None, **kwargs):
        return await self._qq.get_group_info(
            group_id=group_id, self_id=self_id, **kwargs)

    async def get_group_member_info(self, *, group_id, user_id, self_id=None,
                                    **kwargs):
        return await self._qq.get_group_member_info(
            group_id=group_id, user_id=user_id, self_id=self_id, **kwargs)

    async def set_group_ban(self, *, group_id, user_id, duration,
                            self_id=None, **kwargs):
        return await self._qq.set_group_ban(
            group_id=group_id, user_id=user_id, duration=duration,
            self_id=self_id, **kwargs)

    async def delete_msg(self, *, message_id, self_id=None,
                         group_id=None, user_id=None, **kwargs):
        return await self._qq.delete_msg(
            message_id=message_id, self_id=self_id,
            group_id=group_id, user_id=user_id, **kwargs)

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
