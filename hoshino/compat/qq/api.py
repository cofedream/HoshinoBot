"""``BotProxy`` 用到的 adapter-qq 模型与类型判断。

``compat/bot.py`` 是 OneBot 形状的门面，不直接 import
``nonebot.adapters.qq``；它需要的两个平台对象（入站消息类型判断、禁言模型）
通过本模块取得。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from nonebot.adapters.qq import Message as AdapterMessage

__all__ = ['build_member_mute_state', 'is_adapter_message']


def is_adapter_message(message: Any) -> bool:
    """是否是 adapter-qq 的 ``Message``（``_to_message`` 的分支判断）。"""
    return isinstance(message, AdapterMessage)


def build_member_mute_state(user_openid: str, duration: int):
    """构造 ``set_group_members_mute`` 的成员状态；``duration<=0`` 表示解除。

    模型在函数内延迟 import：``hoshino.compat.bot`` 在启动时就加载，
    禁言模型缺失只应在真正调用 ``set_group_ban`` 时暴露（保持原有失败时机）。
    """
    from nonebot.adapters.qq.models import SetMemberMuteState

    duration = int(duration)
    if duration > 0:
        return SetMemberMuteState(
            op='add', member_openid=user_openid,
            mute_expire_at=timedelta(seconds=duration))
    return SetMemberMuteState(op='del', member_openid=user_openid)
