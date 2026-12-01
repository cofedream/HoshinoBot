"""用户权限等级（nb1 同形；ticket 09 改为 vuin + sender.role）。

`0` 是默认/未设置；其余数字与 nb1 一致。事件来自 06 的兼容层，``user_id``
已经是 **vuin**，``sender.role`` 由 adapter 的 ``member_role`` 映射而来；
``SUPERUSERS`` / ``BLACK_LIST`` / ``WHITE_LIST`` 也应只写 vuin（spec §5.2）。
"""

from datetime import datetime

import hoshino
from hoshino import config
from hoshino.typing import CQEvent

BLACK = -999
DEFAULT = 0
NORMAL = 1
PRIVATE = 10
ADMIN = 21
OWNER = 22
WHITE = 51
SUPERUSER = 999
SU = SUPERUSER

#===================== block list =======================#
_black_group = {}  # Dict[group_id, expr_time]
_black_user = {}  # Dict[user_id, expr_time]


def _int_set(values) -> set:
    result = set()
    for raw in values or ():
        try:
            result.add(int(raw))
        except (TypeError, ValueError):
            continue
    return result


def _superusers() -> set:
    return _int_set(getattr(config, 'SUPERUSERS', ()))


def set_block_group(group_id, time):
    _black_group[group_id] = datetime.now() + time


def set_block_user(user_id, time):
    if user_id not in _superusers():
        _black_user[user_id] = datetime.now() + time


def check_block_group(group_id):
    if group_id in _black_group and datetime.now() > _black_group[group_id]:
        del _black_group[group_id]  # 拉黑时间过期
        return False
    return bool(group_id in _black_group)


def check_block_user(user_id):
    if user_id in _int_set(getattr(config, 'BLACK_LIST', ())):
        return True
    if user_id in _black_user and datetime.now() > _black_user[user_id]:
        del _black_user[user_id]  # 拉黑时间过期
        return False
    return bool(user_id in _black_user)


#========================================================#


def _sender_role(ev: CQEvent):
    sender = ev.get('sender') if hasattr(ev, 'get') else None
    if sender is None:
        return None
    if hasattr(sender, 'get'):
        role = sender.get('role')
    else:
        role = getattr(sender, 'role', None)
    return str(role).lower() if role else None


def get_user_priv(ev: CQEvent):
    uid = ev.user_id
    if uid in _superusers():
        return SUPERUSER
    if check_block_user(uid):
        return BLACK
    if uid in _int_set(getattr(config, 'WHITE_LIST', ())):
        return WHITE
    if ev['message_type'] == 'group':
        if not ev.anonymous:
            role = _sender_role(ev)
            if role == 'member':
                return NORMAL
            elif role in ('admin', 'administrator'):
                return ADMIN
            elif role == 'owner':
                return OWNER
        # sender.role 缺失时降级为普通群员（ticket 09 验收）。
        return NORMAL
    if ev['message_type'] == 'private':
        return PRIVATE
    return NORMAL


def check_priv(ev: CQEvent, require: int) -> bool:
    if ev['message_type'] == 'group':
        return bool(get_user_priv(ev) >= require)
    else:
        return False  # 不允许私聊


# nb1 里没有这个短名，但部分插件/旧脚本按 `priv.check` 写过；保留为别名。
check = check_priv
