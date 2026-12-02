"""nb1 Bot API 中官方平台没有对应能力的那几个（ticket 13）。

``botmanage`` 插件（**不可改**）直接调用三个 nb1 Bot API：

- ``get_group_list``：官方平台没有群列表接口；这里改读 ticket 10 的**群注册表**
  （``IdentityStore.group_openids`` → vuin），不联网、不返回未注册的群；
- ``get_friend_list``：官方平台没有好友列表接口（spec §6：``ls -f`` 作废）；
  返回一个可见的“不可用”占位，而不是空列表或异常——插件没有 try/except，
  异常只会进日志，用户在聊天里什么都看不到；
- ``set_group_leave``：官方平台没有退群 API；这里不调用 adapter，先向群发一条
  “请管理员手动将 bot 移出群”的提示（提示发送失败只记日志），再抛
  ``CQHttpError``，让插件的“失败群”清单如实反映操作失败，而不是伪造成功。
- ``call_action``：kanna 的 ``导出原始box`` / 一键规划等命令直接调
  ``bot.call_action(action='upload_group_file')``；官方平台没有群文件上传
  （spec §6），这里给出用户可见的“不可用”提示，然后抛 ``FinishedException``
  中断当前 handler——否则 handler 会继续发“文件已上传至群文件”，谎报成功。

这些方法补在插件实际拿到的门面 :class:`hoshino.HoshinoBot` 上；已在门面/父类
上存在同名方法时保持原实现，避免覆盖后续票据说要补的真实实现。
"""

from __future__ import annotations

from typing import Any

from hoshino import log

__all__ = ['install_bot_api_fallbacks']

logger = log.new_logger('hoshino.bot_api')

_INSTALLED_FLAG = '_hoshino_nb1_bot_api_installed'

_UNAVAILABLE_FRIEND = {
    'user_id': '不可用',
    'nickname': ('官方平台没有好友列表 API（spec §6）；'
                 'ls -f 已作废，请用 ls -g 查看群注册表'),
}


class _UnavailableList(list):
    """只用于 ``get_friend_list``：迭代出提示行，但长度为 0。

    插件把返回值同时用于 ``len()``（“共 N 个好友”）和逐行格式化；这样输出
    既不会谎称有好友，又能把“不可用”提示发到聊天里。
    """

    def __len__(self) -> int:
        return 0


def _identity_store(bot: Any) -> Any:
    """取身份解析器底层的 store（与 ``service._registered_group_ids`` 同一来源）。"""
    from .compat.identity import get_identity_resolver

    resolver = get_identity_resolver()
    store = getattr(resolver, 'store', resolver)
    if not hasattr(store, 'group_openids'):
        raise RuntimeError(
            '群注册表不可用：身份解析器没有 group_openids()；'
            'get_group_list 只允许返回群注册表内的群（spec §5.1）')
    return store


def _openid_to_vuin(store: Any, openid: str) -> Any:
    lookup = getattr(store, 'openid_to_vuin', None)
    if lookup is None:
        return None
    try:
        return lookup(openid, create=False)
    except TypeError:  # 兼容只接受一个参数的 fake store
        return lookup(openid)


async def _get_group_list(self, self_id=None, **kwargs):
    store = _identity_store(self)
    groups = []
    for openid in store.group_openids():
        vuin = _openid_to_vuin(store, openid)
        if vuin is None:
            logger.warning(f'群注册表里的 {openid} 没有 vuin，已跳过')
            continue
        groups.append({'group_id': int(vuin), 'group_name': ''})
    groups.sort(key=lambda item: item['group_id'])
    logger.info(f'get_group_list：从群注册表读到 {len(groups)} 个群')
    return groups


async def _get_friend_list(self, self_id=None, **kwargs):
    logger.warning(
        '官方平台不提供好友列表 API（get_friend_list）；'
        'ls -f 降级为“不可用”提示')
    return _UnavailableList([dict(_UNAVAILABLE_FRIEND)])


async def _set_group_leave(self, *, group_id, self_id=None, **kwargs):
    from .compat.exception import CQHttpError

    logger.warning(
        f'官方平台不提供退群 API（set_group_leave）：group_id={group_id}；'
        '未调用 adapter，请群管理员手动将本 bot 移出群')
    message = ('本 bot 无法主动退群：官方平台不提供退群 API（set_group_leave）。'
               '请群管理员手动将本 bot 移出本群。')
    try:
        # 提示本身也是主动消息，可能被群开关/配额拦下；失败只记日志，
        # 不能掩盖“退群失败”这个事实。
        await self.send_group_msg(group_id=group_id, message=message)
    except Exception as exc:
        logger.warning(f'退群提示发送失败（group_id={group_id}）：{exc!r}')
    raise CQHttpError(
        '官方平台不支持 bot 主动退群（set_group_leave 不可用）；'
        '请群管理员手动移除本 bot')


#: 官方平台没有、但插件会直接 ``bot.call_action`` 的 action。
UNAVAILABLE_ACTIONS = {
    'upload_group_file': '官方平台不支持上传群文件（upload_group_file，不可用）',
}


async def _call_action(self, action, **params):
    """nb1 ``bot.call_action``：不可用 action 给提示后中断 handler。

    kanna 的群文件命令没有 try/except，抛 ``CQHttpError`` 只会进日志、用户
    看不到任何东西；这里先发一条用户可见的提示，再用 ``FinishedException``
    中断，确保后续“文件已上传”的假成功提示不会发出。
    """
    unavailable = UNAVAILABLE_ACTIONS.get(action)
    if unavailable is None:
        return await self.call_api(action, **params)

    from .compat.exception import FinishedException

    group_id = params.get('group_id')
    name = params.get('name') or params.get('file') or ''
    logger.warning(
        f'{unavailable}：action={action} group_id={group_id} name={name}；'
        '未调用 adapter，改为发送不可用提示')
    message = (f'{unavailable}，本次操作未执行。'
               f'请改用文本/图片输出，或让管理员手动导出。')
    if group_id is not None:
        try:
            await self.send_group_msg(group_id=group_id, message=message)
        except Exception as exc:  # 提示本身失败也不能把 handler 带崩
            logger.warning(f'发送 upload_group_file 不可用提示失败：{exc!r}')
    raise FinishedException(action)


_METHODS = {
    'get_group_list': _get_group_list,
    'get_friend_list': _get_friend_list,
    'set_group_leave': _set_group_leave,
    'call_action': _call_action,
}


def install_bot_api_fallbacks(cls=None) -> None:
    """把降级 API 挂到 :class:`hoshino.HoshinoBot`（幂等）。"""
    if cls is None:
        import hoshino

        cls = hoshino.HoshinoBot
    if getattr(cls, _INSTALLED_FLAG, False):
        return

    for name, func in _METHODS.items():
        if not hasattr(cls, name):
            setattr(cls, name, func)
    setattr(cls, _INSTALLED_FLAG, True)
