"""openid ↔ vuin 身份映射（ticket 10）。

事实来源与算法见 `docs/nb2-idmap-gensokyo.md`；本包只做映射与持久化，不依赖
兼容层，可被事件代理、bot 代理与运维脚本共用。

- `vuin`：Gensokyo 的 md5 → 数字算法
- `algorithm`：可注入的候选序列接缝（默认就是 `vuin` 的 9..18 位重试）
- `bbolt`：只读解析 `idmap-identity.db` 快照
- `store`：SQLite 身份表 / override（身份锚定）/ 群注册表
- `importer`：Gensokyo 快照 → 身份表的导入计划与应用
"""

from __future__ import annotations

import importlib

_LAZY = {
    'md5_digits': ('.vuin', 'md5_digits'),
    'derive_vuin': ('.vuin', 'derive_vuin'),
    'vuin_from_digits': ('.vuin', 'vuin_from_digits'),
    'IdAlgorithm': ('.algorithm', 'IdAlgorithm'),
    'GensokyoMd5Algorithm': ('.algorithm', 'GensokyoMd5Algorithm'),
    'ensure_algorithm': ('.algorithm', 'ensure_algorithm'),
    'IdentityStore': ('.store', 'IdentityStore'),
    'Identity': ('.store', 'Identity'),
    'IdentityConflictError': ('.store', 'IdentityConflictError'),
    'DEFAULT_DB_PATH': ('.store', 'DEFAULT_DB_PATH'),
    'read_snapshot': ('.importer', 'read_snapshot'),
    'build_plan': ('.importer', 'build_plan'),
    'apply_plan': ('.importer', 'apply_plan'),
}

__all__ = sorted(_LAZY)


def __getattr__(name):
    # 懒加载：只 import `hoshino.identity` 时不会拉起 sqlite3 / importer。
    try:
        module_name, attribute = _LAZY[name]
    except KeyError:
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}') from None
    module = importlib.import_module(module_name, __name__)
    return getattr(module, attribute)
