"""adapter 边界守卫：adapter-qq 的知识只允许待在 ``hoshino/compat/qq/``。

兼容层对外是 OneBot v11 形状（ADR-0002）。为了不让 adapter-qq 的概念重新
漏回通用模块（事件模型、消息模型、Bot 门面），本测试扫描 ``hoshino/`` 的
全部 Python 源码，检查 ``nonebot.adapters.qq`` 的 import 只出现在两个地方：

- ``hoshino/compat/qq/``：平台知识的唯一实现处；
- ``hoshino/__init__.py``：启动时注册 adapter，必须 import ``Adapter``。

新增 adapter 时（真的出现第二个平台），在这里加一行白名单，再抽接口；
在那之前不预设抽象。
"""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1] / 'hoshino'
ADAPTER_MODULE = 'nonebot.adapters.qq'


def _iter_python_files():
    return sorted(PACKAGE_ROOT.rglob('*.py'))


def _is_allowed(relative_path: Path) -> bool:
    if relative_path == Path('__init__.py'):
        return True
    return Path('compat/qq') in relative_path.parents


def _adapter_imports(tree: ast.AST):
    """产出 ``(行号, 模块名)``：所有 import adapter-qq 的位置。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == ADAPTER_MODULE or alias.name.startswith(
                        ADAPTER_MODULE + '.'):
                    yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ''
            if module == ADAPTER_MODULE or module.startswith(ADAPTER_MODULE + '.'):
                yield node.lineno, module


def test_adapter_qq_imports_are_confined_to_compat_qq():
    violations = []
    for path in _iter_python_files():
        relative = path.relative_to(PACKAGE_ROOT)
        if _is_allowed(relative):
            continue
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        for lineno, module in _adapter_imports(tree):
            violations.append(f'{relative}:{lineno} imports {module}')

    assert not violations, (
        'adapter-qq 的 import 只允许出现在 hoshino/compat/qq/ 与 hoshino/__init__.py；'
        '请把平台知识搬进 hoshino/compat/qq/，通用模块通过延迟委托调用：\n'
        + '\n'.join(violations)
    )


def test_compat_qq_package_actually_owns_the_adapter_imports():
    """反向检查：防止把 qq 实现误删成空壳后守卫仍然通过。"""
    files = list((PACKAGE_ROOT / 'compat' / 'qq').glob('*.py'))
    assert files, 'hoshino/compat/qq/ 不存在'

    found = []
    for path in files:
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        found.extend(_adapter_imports(tree))

    assert found, 'hoshino/compat/qq/ 里没有任何 adapter-qq import，边界实现可能丢了'
