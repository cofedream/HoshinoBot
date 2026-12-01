"""openid → vuin 身份解析的注入点（ticket 06，接线在 10/11）。

事件代理只依赖本模块声明的协议，**不实现映射表**。默认没有配置解析器时，
任何解析请求都会抛 ``RuntimeError``：宁可启动即失败，也不允许用 hash 之类
的假 ID 静默写进插件配置或数据库（那会污染 kanna 的 ``account.user_id``）。

ticket 10 提供 idmap 实现后，接线只需要一行（在 ``run.py`` 初始化段、事件
分发之前调用一次即可）::

    from hoshino.compat.identity import set_identity_resolver
    set_identity_resolver(idmap_resolver)   # ticket 10 提供的 IdentityResolver

其中 ``idmap_resolver`` 只要实现下面两个方法；ticket 10 的
``openid_to_vuin(openid, *, create=True)`` 可以直接包一层：

- ``openid_to_vuin(openid, *, create=True) -> int``：用户 openid → vuin；
- ``group_openid_to_vuin(group_openid, *, create=True) -> int``：群 openid →
  vuin，并登记群注册表（新群必须落库，广播与定时任务依赖它）。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

__all__ = ['IdentityResolver', 'get_identity_resolver', 'set_identity_resolver']


@runtime_checkable
class IdentityResolver(Protocol):
    """事件代理需要的最小身份解析协议。"""

    def openid_to_vuin(self, openid: str, *, create: bool = True) -> int:
        """用户 openid → vuin。``create`` 为真时允许为新 openid 分配 vuin。"""
        ...

    def group_openid_to_vuin(self, group_openid: str, *, create: bool = True) -> int:
        """群 openid → vuin，并把新群登记进群注册表。"""
        ...


_resolver: IdentityResolver | None = None


def set_identity_resolver(resolver: IdentityResolver | None) -> None:
    """注入（或用 ``None`` 清除）身份解析器。

    传入对象必须实现 :class:`IdentityResolver` 的两个方法；不完整就立刻
    ``TypeError``，避免运行到第一条事件才发现接线错了。
    """
    if resolver is not None:
        missing = [
            name for name in ('openid_to_vuin', 'group_openid_to_vuin')
            if not callable(getattr(resolver, name, None))
        ]
        if missing:
            raise TypeError(
                'IdentityResolver 缺少方法: ' + ', '.join(missing)
                + '（见 hoshino/compat/identity.py 的协议）'
            )
    global _resolver
    _resolver = resolver


def get_identity_resolver() -> IdentityResolver:
    """返回已注入的解析器；未配置时抛 ``RuntimeError``。"""
    if _resolver is None:
        raise RuntimeError(
            '身份解析器未配置：openid 不能映射为 vuin。请在启动时调用 '
            'hoshino.compat.identity.set_identity_resolver(...)'
            '（ticket 10 提供 idmap 实现，ticket 11 完成接线）。'
        )
    return _resolver
