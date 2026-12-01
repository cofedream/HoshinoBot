"""openid → vuin 身份解析的接线点（ticket 06；映射实现来自 ticket 10）。

事件代理只依赖本模块的 :class:`IdentityResolver` 协议，不自己实现映射表。
解析器按以下优先级取得：

1. **显式注入**：``set_identity_resolver(resolver)``。测试用 fake resolver，
   替代实现也走这里；
2. **默认**：用 ticket 10 的 ``IdentityStore`` 包一个
   :class:`IdentityStoreResolver`。SQLite 路径**必须**由环境变量
   ``HOSHINO_IDMAP_DB`` 显式指定（指向导入后的 idmap）；未设置时直接抛
   ``RuntimeError``，不回落到 ``~/.hoshino/nb2-identity.sqlite3`` 自动建空库。
   环境变量指向的库不存在或打不开同样抛 ``RuntimeError``（不会帮忙建库）。

宁可启动/首条事件即失败，也不允许在空库上静默分配 vuin：那会污染身份表，
也会让导入的映射、override 与群注册表全部缺失（那会污染 kanna 的
``account.user_id``）。

ticket 11/18 的接线（设置环境变量或显式注入，任选其一）::

    os.environ['HOSHINO_IDMAP_DB'] = '/path/to/nb2-identity.sqlite3'
    # 或
    set_identity_resolver(IdentityStoreResolver(IdentityStore(path)))
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

__all__ = [
    'IdentityResolver',
    'IdentityStoreResolver',
    'get_identity_resolver',
    'set_identity_resolver',
]

DB_PATH_ENV = 'HOSHINO_IDMAP_DB'


@runtime_checkable
class IdentityResolver(Protocol):
    """事件代理需要的最小身份解析协议。"""

    def openid_to_vuin(self, openid: str, *, create: bool = True) -> int:
        """用户 openid → vuin。``create`` 为真时允许为新 openid 分配 vuin。"""
        ...

    def group_openid_to_vuin(self, group_openid: str, *, create: bool = True) -> int:
        """群 openid → vuin，并把新群登记进群注册表。"""
        ...


class IdentityStoreResolver:
    """ticket 10 的 ``IdentityStore`` → :class:`IdentityResolver` 适配器。

    只做协议转接，不改 ``hoshino/identity/`` 的内部实现：用户走
    ``openid_to_vuin``，群走 ``register_group``（它同时标记 type 并写群注册表）。
    """

    def __init__(self, store: Any):
        self.store = store

    def openid_to_vuin(self, openid: str, *, create: bool = True) -> int:
        vuin = self.store.openid_to_vuin(openid, create=create)
        if vuin is None:
            raise LookupError(f'openid {openid!r} 没有身份，且 create=False')
        return int(vuin)

    def group_openid_to_vuin(self, group_openid: str, *, create: bool = True) -> int:
        vuin = self.store.register_group(group_openid, create=create)
        if vuin is None:
            raise LookupError(f'群 openid {group_openid!r} 没有身份，且 create=False')
        return int(vuin)


_resolver: IdentityResolver | None = None
_default_resolver: IdentityResolver | None = None
_default_key: str | None = None


def set_identity_resolver(resolver: IdentityResolver | None) -> None:
    """注入（或用 ``None`` 清除）身份解析器。

    传入对象必须实现 :class:`IdentityResolver` 的两个方法；不完整就立刻
    ``TypeError``，避免运行到第一条事件才发现接线错了。清除后回落到默认的
    :class:`IdentityStoreResolver`。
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


def _load_default_resolver() -> IdentityResolver:
    """构造并缓存默认的 IdentityStore 解析器；库必须由环境变量显式指定。"""
    global _default_resolver, _default_key

    db_path = os.environ.get(DB_PATH_ENV, '').strip()
    if not db_path:
        raise RuntimeError(
            f'未配置身份解析器：{DB_PATH_ENV} 未设置。请把它指向导入后的 idmap '
            'SQLite 文件，或在启动时调用 '
            'hoshino.compat.identity.set_identity_resolver(...) 注入解析器。'
            '拒绝回落到默认路径自动建空库（会在空身份表上静默分配 vuin）。'
        )

    if _default_resolver is not None and _default_key == db_path:
        return _default_resolver

    path = Path(db_path).expanduser()
    if not path.is_file():
        raise RuntimeError(
            f'默认身份解析器不可用：{DB_PATH_ENV}={db_path} 不存在或不是文件。'
            '请先运行 ticket 10 的 idmap 导入器生成该库，或调用 '
            'hoshino.compat.identity.set_identity_resolver(...) 注入解析器；'
            '不会自动创建空库。'
        )

    try:
        from hoshino.identity import IdentityStore

        store = IdentityStore(path)
    except Exception as exc:  # sqlite 打不开 / ticket 10 缺失 / 文件损坏
        raise RuntimeError(
            f'默认身份解析器不可用：无法打开 IdentityStore（{DB_PATH_ENV}={db_path}）。'
            '请检查路径，或调用 '
            'hoshino.compat.identity.set_identity_resolver(...) 注入解析器。'
        ) from exc

    _default_resolver = IdentityStoreResolver(store)
    _default_key = db_path
    return _default_resolver


def get_identity_resolver() -> IdentityResolver:
    """返回显式注入的解析器；没有注入时返回 IdentityStore 默认解析器。"""
    if _resolver is not None:
        return _resolver
    return _load_default_resolver()
