"""nb1 → nb2 兼容层（OneBot v11 形状）。

ticket 05 先落地消息模型；事件代理（06）、Bot 代理（07）、触发器等
（08/09）在各自票据中接入。
"""

from .message import Message, MessageSegment, escape, unescape

__all__ = ['Message', 'MessageSegment', 'escape', 'unescape']
