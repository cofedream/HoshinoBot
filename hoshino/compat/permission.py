"""nb1 ``nonebot.permission`` 的兼容实现（ticket 09）。

插件把 ``nonebot.permission`` 当**位掩码常量**用（不是 nb2 的 ``Permission``
可调用对象）::

    from nonebot import permission as perm
    @on_command(..., permission=perm.GROUP_ADMIN)

因此这里保留 nb1 的常量值与 ``check_permission`` 签名，但判定数据源换成
**vuin + ``sender.role``**：

- ``SUPERUSER``：``event.user_id``（vuin）在 ``config.SUPERUSERS``；
- ``PRIVATE``：``message_type == 'private'``（C2C）；
- ``GROUP`` / ``GROUP_MEMBER``：``message_type == 'group'``；
- ``GROUP_ADMIN`` / ``GROUP_OWNER``：``sender.role`` 为 ``admin`` / ``administrator``
  / ``owner``；角色缺失时降级为普通群员（记 DEBUG），绝不因缺字段放行管理员权限。

shim 只把本模块挂到 ``nonebot.permission`` **包属性**上，不再替换
``sys.modules['nonebot.permission']``，真实 nb2 模块因此仍可被
``from nonebot.permission import Permission`` 使用。为让经包属性访问的
nb2 类型也不炸，这里再导出两个别名（``PermissionChecker`` 在 nb2 2.5 里
是 ``nonebot.typing.T_PermissionChecker``）。
"""

from __future__ import annotations

from typing import Any, Optional

from nonebot.permission import Permission as Permission
from nonebot.typing import T_PermissionChecker as PermissionChecker

from hoshino import log

__all__ = [
    'DISCUSS',
    'EVERYBODY',
    'GROUP',
    'GROUP_ADMIN',
    'GROUP_MEMBER',
    'GROUP_OWNER',
    'IS_DISCUSS',
    'IS_GROUP',
    'IS_GROUP_ADMIN',
    'IS_GROUP_MEMBER',
    'IS_GROUP_OWNER',
    'IS_NOBODY',
    'IS_PRIVATE',
    'IS_PRIVATE_DISCUSS',
    'IS_PRIVATE_FRIEND',
    'IS_PRIVATE_GROUP',
    'IS_PRIVATE_OTHER',
    'IS_SUPERUSER',
    'PRIVATE',
    'PRIVATE_DISCUSS',
    'PRIVATE_FRIEND',
    'PRIVATE_GROUP',
    'PRIVATE_OTHER',
    'Permission',
    'PermissionChecker',
    'SUPERUSER',
    'check_permission',
    'has_permission',
    'permission_bits',
]

logger = log.new_logger('hoshino.compat.permission')

PRIVATE_FRIEND = 0x0001
PRIVATE_GROUP = 0x0002
PRIVATE_DISCUSS = 0x0004
PRIVATE_OTHER = 0x0008
PRIVATE = 0x000F
DISCUSS = 0x00F0
GROUP_MEMBER = 0x0100
GROUP_ADMIN = 0x0200
GROUP_OWNER = 0x0400
GROUP = 0x0F00
SUPERUSER = 0xF000
EVERYBODY = 0xFFFF

IS_NOBODY = 0x0000
IS_PRIVATE_FRIEND = PRIVATE_FRIEND
IS_PRIVATE_GROUP = PRIVATE_GROUP
IS_PRIVATE_DISCUSS = PRIVATE_DISCUSS
IS_PRIVATE_OTHER = PRIVATE_OTHER
IS_PRIVATE = PRIVATE
IS_DISCUSS = DISCUSS
IS_GROUP_MEMBER = GROUP_MEMBER
IS_GROUP_ADMIN = GROUP_MEMBER | GROUP_ADMIN
IS_GROUP_OWNER = GROUP_ADMIN | GROUP_OWNER
IS_GROUP = GROUP
IS_SUPERUSER = 0xFFFF

_ADMIN_ROLES = {'admin', 'administrator'}
_OWNER_ROLES = {'owner'}
_GROUP_ROLES = _ADMIN_ROLES | _OWNER_ROLES


def _superusers() -> set[int]:
    from hoshino import config

    result = set()
    for raw in getattr(config, 'SUPERUSERS', ()) or ():
        try:
            result.add(int(raw))
        except (TypeError, ValueError):
            continue
    return result


def _sender_role(event: Any) -> Optional[str]:
    sender = event.get('sender') if hasattr(event, 'get') else None
    if sender is None:
        sender = getattr(event, 'sender', None)
    if sender is None:
        return None
    if hasattr(sender, 'get'):
        role = sender.get('role')
    else:
        role = getattr(sender, 'role', None)
    return str(role).lower() if role else None


def permission_bits(event: Any) -> int:
    """把一条 CQEvent 折算成 nb1 的权限位；测试可直接断言。"""
    bits = 0
    user_id = event.get('user_id') if hasattr(event, 'get') else None
    if user_id is not None:
        try:
            if int(user_id) in _superusers():
                bits |= IS_SUPERUSER
        except (TypeError, ValueError):
            pass

    message_type = event.get('message_type') if hasattr(event, 'get') else None
    if message_type == 'private':
        sub_type = event.get('sub_type') if hasattr(event, 'get') else None
        if sub_type == 'group':
            bits |= IS_PRIVATE_GROUP
        elif sub_type == 'discuss':
            bits |= IS_PRIVATE_DISCUSS
        elif sub_type == 'other':
            bits |= IS_PRIVATE_OTHER
        else:
            # C2C / friend 都按私聊好友处理；spike 01 的 C2C 没有 sub_type。
            bits |= IS_PRIVATE_FRIEND
    elif message_type == 'group':
        bits |= IS_GROUP_MEMBER
        role = _sender_role(event)
        if role in _OWNER_ROLES:
            bits |= IS_GROUP_OWNER
        elif role in _ADMIN_ROLES:
            bits |= IS_GROUP_ADMIN
        elif role is None:
            logger.debug(
                'sender.role 缺失，按普通群员处理（管理员权限不放行）')
    elif message_type == 'discuss':
        bits |= IS_DISCUSS
    return bits


def has_permission(event: Any, permission_required: int) -> bool:
    """同步权限判断；``event`` 是 06 的 CQEvent。"""
    required = int(permission_required)
    if required == IS_NOBODY:
        return False
    return bool(permission_bits(event) & required)


async def check_permission(bot, event: Any, permission_required: int) -> bool:
    """nb1 同形异步 API（nb1 也要 ``bot`` 参数，这里不查群成员 API）。"""
    return has_permission(event, permission_required)
