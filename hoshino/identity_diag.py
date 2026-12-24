"""基座级诊断指令 ``/me``：打印「真实值（openid）↔ 虚拟值（vuin）」。

**身份映射是确定性的持久映射**（``openid`` → md5 数字串 → int64），同一个
openid 永远得到同一个 vuin，因此没有"运行期改号"的需求。和 Gensokyo 不同，
这里**不提供** ``/bind``：需要固定映射时走导入器、配置或认领码
（见 :mod:`hoshino.claim`）；改号会改变以旧 vuin 为键的既有数据（kanna 的
``user_id`` / ``group_id`` 等），属于破坏性运维，不该开在聊天面上。

边界：

- 超级用户（``SUPERUSERS`` 里的 vuin）看到完整映射：用户真实值/虚拟值，
  群聊里还有群/频道真实值/虚拟值。
- 普通成员只看到自己的用户虚拟值（vuin），看不到真实值（openid），
  也看不到群/频道映射。
- 与 :mod:`hoshino.claim` 一样是**基座能力**，注册在 :func:`hoshino.init` 末尾，
  不受插件 ``enable/disable`` 影响。
"""

from __future__ import annotations

__all__ = [
    'NO_IDENTITY_MESSAGE',
    'UNAVAILABLE_MESSAGE',
    'format_public_status',
    'format_status',
    'handle_me',
    'register',
]

from hoshino import log

logger = log.new_logger('hoshino.identity_diag')

UNAVAILABLE_MESSAGE = '身份库不可用（HOSHINO_IDMAP_DB 未配置或打不开），请联系管理员。'
NO_IDENTITY_MESSAGE = '拿不到当前身份：事件里没有 user_id（vuin）。'

_registered = False


# --------------------------------------------------------------------- 接线


def _live_store():
    """与 ``/注册`` 共用同一个身份库接缝；未配置时返回 ``None``。"""
    from .claim import get_store

    return get_store()


def _is_superuser(ctx) -> bool:
    from .compat.permission import SUPERUSER, has_permission

    try:
        return has_permission(ctx, SUPERUSER)
    except Exception as exc:  # 事件形状不对时不放行
        logger.warning(f'/me 权限判断失败：{exc!r}')
        return False


def _vuin(ctx, key: str) -> int | None:
    getter = getattr(ctx, 'get', None)
    raw = getter(key) if getter is not None else None
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------- 展示


def format_public_status(*, user_vuin: int) -> str:
    """普通成员可见的状态文本：只有当前用户的虚拟值，不含真实值与群映射。"""
    return '\n'.join([
        '目前状态:',
        f'当前虚拟值(用户) {user_vuin}',
    ])


def format_status(store, *, user_vuin: int, group_vuin: int | None = None) -> str:
    """Gensokyo ``/me`` 同形的状态文本；群聊里多两行群/频道映射。"""
    lines = [
        '目前状态:',
        f'当前真实值(用户) {_real_value(store, user_vuin)}',
        f'当前虚拟值(用户) {user_vuin}',
    ]
    if group_vuin is not None:
        lines.extend([
            f'当前真实值(群/频道) {_real_value(store, group_vuin)}',
            f'当前虚拟值(群/频道) {group_vuin}',
        ])
    return '\n'.join(lines)


def _real_value(store, vuin: int) -> str:
    return store.vuin_to_openid(vuin) or '（未知）'


# ------------------------------------------------------------------- 命令层


async def handle_me(session) -> None:
    """``/me``：超管看完整映射；普通成员只看自己的用户虚拟值。"""
    user_vuin = _vuin(session.ctx, 'user_id')
    if user_vuin is None:
        session.finish(NO_IDENTITY_MESSAGE)
        return

    if not _is_superuser(session.ctx):
        session.finish(format_public_status(user_vuin=user_vuin))
        return

    store = _live_store()
    if store is None:
        session.finish(UNAVAILABLE_MESSAGE)
        return

    group_vuin = None
    if session.ctx.get('message_type') == 'group':
        group_vuin = _vuin(session.ctx, 'group_id')

    session.finish(format_status(
        store, user_vuin=user_vuin, group_vuin=group_vuin))


def register() -> None:
    """注册 ``/me``；可从 :func:`hoshino.init` 重复调用（幂等）。"""
    global _registered
    if _registered:
        return
    from hoshino import service

    @service.on_command('me', only_to_me=True)
    async def _me_command(session):
        await handle_me(session)

    _registered = True
