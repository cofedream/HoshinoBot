"""nb1 ``nonebot.load_plugins`` 的 nb2 等价实现（ticket 13）。

nb1 的加载单位是**目录**：``nonebot.load_plugins(dir, 'hoshino.modules.<name>')``
把目录里的每个 ``.py`` 当成插件导入（目录本身不需要 ``__init__.py``）。
``hoshino.modules.botmanage`` 就是这种形状：目录里 11 个 py，没有
``__init__.py``；只 ``import hoshino.modules.botmanage`` 不会执行任何插件。

因此本模块按 ``MODULES_ON`` 做两段加载：

1. ``importlib.import_module('hoshino.modules.<name>')``（包本身，若存在）；
2. 扫描该模块目录，按文件名排序逐个导入：``_`` 开头的文件跳过、目录必须含
   ``__init__.py`` 才算插件包（与 nb1 ``load_plugins`` 的规则一致，递归交给
   包自己的 ``__init__``，不越权下钻）。

约束：

- **幂等**：已在 ``sys.modules`` 的模块不再执行；重复调用只补齐缺失的子模块，
  ``LoadResult.imported`` 为空。
- **失败可见**：单个插件失败只记录 ``ERROR`` + traceback 并继续加载其它插件；
  ``LoadResult.failed`` 带完整模块名与异常，绝不静默跳过。
- **顺序稳定**：顶层 ``MODULES_ON`` 与目录内文件都按名字排序。
- **离线测试**：``HOSHINO_SKIP_PLUGINS=1`` 时整体跳过（仍返回结果并记 INFO）。
"""

from __future__ import annotations

import importlib
import os
import sys
from dataclasses import dataclass, field
from typing import Iterable, Optional

from hoshino import config, log

__all__ = [
    'BASE_PACKAGE',
    'SKIP_ENV',
    'LoadFailure',
    'LoadResult',
    'last_result',
    'load_modules',
]

logger = log.new_logger('hoshino.plugin_loader')

BASE_PACKAGE = 'hoshino.modules'
SKIP_ENV = 'HOSHINO_SKIP_PLUGINS'
_TRUTHY = {'1', 'true', 'yes', 'on'}

_last_result: Optional['LoadResult'] = None


@dataclass(frozen=True)
class LoadFailure:
    """一个插件（或包）的加载失败。``name`` 是完整模块名。"""

    name: str
    error: str


@dataclass
class LoadResult:
    """一次 :func:`load_modules` 的结果，供启动日志与测试断言。"""

    requested: tuple[str, ...] = ()
    loaded: list[str] = field(default_factory=list)
    imported: list[str] = field(default_factory=list)
    failed: list[LoadFailure] = field(default_factory=list)
    skipped: bool = False


def _skip_requested() -> bool:
    return os.environ.get(SKIP_ENV, '').strip().lower() in _TRUTHY


def _import_module(full_name: str, result: LoadResult):
    """导入 ``full_name``（若尚未导入）并登记到 ``result.imported``。"""
    module = sys.modules.get(full_name)
    if module is not None:
        return module
    module = importlib.import_module(full_name)
    result.imported.append(full_name)
    return module


def _record_failure(result: LoadResult, name: str, exc: Exception) -> None:
    error = f'{type(exc).__name__}: {exc}'
    result.failed.append(LoadFailure(name=name, error=error))
    logger.error(f'插件加载失败：{name}（{error}）')
    logger.exception(exc)


def _scan_plugin_dir(module, result: LoadResult) -> None:
    """把模块目录里的插件按 nb1 规则逐个导入。

    ``module`` 可以是普通包或有 ``__path__`` 的 namespace package（botmanage）。
    """
    package_name = module.__name__
    paths = list(getattr(module, '__path__', ()) or ())
    for directory in paths:
        try:
            entries = sorted(os.listdir(directory))
        except OSError as exc:
            _record_failure(result, package_name, exc)
            continue
        for entry in entries:
            if entry.startswith('_'):
                # nb1 同样跳过 `_` 前缀：`__init__`/`__pycache__`/私有模块。
                continue
            path = os.path.join(directory, entry)
            if os.path.isfile(path):
                if not entry.endswith('.py'):
                    continue
                child = entry[:-3]
            elif os.path.isdir(path):
                if not os.path.isfile(os.path.join(path, '__init__.py')):
                    continue
                child = entry
            else:
                continue

            full_name = f'{package_name}.{child}'
            try:
                _import_module(full_name, result)
            except Exception as exc:  # 单个插件失败不影响其它插件
                _record_failure(result, full_name, exc)


def _load_one(name: str, package: str, result: LoadResult) -> None:
    full_name = f'{package}.{name}'
    try:
        module = _import_module(full_name, result)
    except Exception as exc:
        _record_failure(result, full_name, exc)
        return
    _scan_plugin_dir(module, result)
    result.loaded.append(name)


def load_modules(modules: Optional[Iterable[str]] = None, *,
                 package: str = BASE_PACKAGE) -> LoadResult:
    """按 ``modules``（默认 ``hoshino.config.MODULES_ON``）加载插件。

    ``package`` 只为测试注入玩具包；生产固定 ``hoshino.modules``。
    """
    global _last_result

    if modules is None:
        modules = getattr(config, 'MODULES_ON', ()) or ()
    requested = tuple(sorted({str(name).strip() for name in modules
                              if str(name).strip()}))

    if _skip_requested():
        result = LoadResult(requested=requested, skipped=True)
        logger.info(
            f'{SKIP_ENV} 已设置，跳过插件加载：{list(requested)}')
        _last_result = result
        return result

    result = LoadResult(requested=requested)
    for name in requested:
        _load_one(name, package, result)
    _last_result = result

    if result.failed:
        logger.warning(
            f'插件加载完成：成功 {len(result.loaded)} 个，'
            f'失败 {len(result.failed)} 个：'
            + ', '.join(failure.name for failure in result.failed))
    else:
        logger.info(f'插件加载完成：{list(result.loaded)}')
    return result


def last_result() -> Optional[LoadResult]:
    """最近一次 :func:`load_modules` 的结果（启动后诊断用）。"""
    return _last_result
