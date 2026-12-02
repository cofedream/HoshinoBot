"""ticket 13：``hoshino.config.MODULES_ON`` 插件加载器。

加载器要满足四件事（本文件逐条验收）：

1. 按 ``MODULES_ON`` 导入 ``hoshino.modules.<name>`` 下的每个插件文件
   （目录里没有 ``__init__.py`` 的 botmanage 也能加载）；
2. 失败必须带模块名与异常出现在日志里，且不拖垮其它模块；
3. 幂等：重复调用不会重复注册（靠 ``sys.modules`` + 记录已导入）；
4. 顺序稳定：顶层按名字排序，目录内也按文件名排序。

顺序/幂等用临时玩具包验证，不 import 真插件；``hoshino.init()`` 的接线在
子进程里验证（nb2 全局状态不能污染其它用例）。
"""

import importlib
import logging
import sys

import pytest

import hoshino
from hoshino import config, plugin_loader

RECORDER = '_rec'


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf8')


def _toy_package(tmp_path, monkeypatch, package):
    """建一个 ``package`` 包：a/b 两个子包 + 排序用文件 + `_` 私有文件。"""
    root = tmp_path / package
    _write(root / '__init__.py', '')
    _write(root / f'{RECORDER}.py', 'ORDER = []\n')

    def module(path, value):
        _write(path,
               f'from {package} import {RECORDER}\n'
               f"{RECORDER}.ORDER.append({value!r})\n")

    module(root / 'a' / '__init__.py', 'a')
    module(root / 'a' / 'z.py', 'a.z')
    module(root / 'a' / 'b.py', 'a.b')
    module(root / 'a' / '_hidden.py', 'a._hidden')
    module(root / 'b' / '__init__.py', 'b')
    module(root / 'b' / 'x.py', 'b.x')
    monkeypatch.syspath_prepend(str(tmp_path))
    return importlib.import_module(f'{package}.{RECORDER}')


def test_load_modules_imports_files_in_stable_order(tmp_path, monkeypatch):
    package = 'toy_loader_order'
    recorder = _toy_package(tmp_path, monkeypatch, package)

    result = plugin_loader.load_modules({'b', 'a'}, package=package)

    assert result.requested == ('a', 'b')
    assert result.skipped is False
    assert result.failed == []
    assert recorder.ORDER == ['a', 'a.b', 'a.z', 'b', 'b.x']
    assert result.imported == [
        f'{package}.a',
        f'{package}.a.b',
        f'{package}.a.z',
        f'{package}.b',
        f'{package}.b.x',
    ]
    # `_` 开头的文件不是插件（nb1 同形），更不会被执行。
    assert f'{package}.a._hidden' not in sys.modules


def test_load_modules_is_idempotent(tmp_path, monkeypatch):
    package = 'toy_loader_idempotent'
    recorder = _toy_package(tmp_path, monkeypatch, package)

    first = plugin_loader.load_modules({'a'}, package=package)
    assert first.imported
    order = list(recorder.ORDER)

    second = plugin_loader.load_modules({'a'}, package=package)
    assert second.imported == []
    assert second.failed == []
    assert second.loaded == ['a']
    assert recorder.ORDER == order


def test_load_failure_names_module_and_continues(tmp_path, monkeypatch, caplog):
    package = 'toy_loader_failure'
    root = tmp_path / package
    _write(root / '__init__.py', '')
    _write(root / f'{RECORDER}.py', 'ORDER = []\n')
    _write(root / 'broken' / '__init__.py',
           f'from {package} import {RECORDER}\n'
           f"{RECORDER}.ORDER.append('broken-start')\n"
           "raise RuntimeError('boom from broken plugin')\n")
    _write(root / 'good' / '__init__.py',
           f'from {package} import {RECORDER}\n'
           f"{RECORDER}.ORDER.append('good')\n")
    monkeypatch.syspath_prepend(str(tmp_path))

    with caplog.at_level(logging.ERROR):
        result = plugin_loader.load_modules({'broken', 'good'}, package=package)

    assert [failure.name for failure in result.failed] == [f'{package}.broken']
    assert 'RuntimeError' in result.failed[0].error
    assert 'boom from broken plugin' in result.failed[0].error
    # 一个插件炸了不影响后面的插件。
    assert result.loaded == ['good']
    assert f'{package}.good' in sys.modules
    messages = [record.getMessage() for record in caplog.records]
    assert any('broken' in message and 'boom from broken plugin' in message
               for message in messages), messages


def test_skip_env_turns_loader_into_noop(tmp_path, monkeypatch):
    package = 'toy_loader_skip'
    _toy_package(tmp_path, monkeypatch, package)
    monkeypatch.setenv(plugin_loader.SKIP_ENV, '1')

    result = plugin_loader.load_modules({'a'}, package=package)

    assert result.skipped is True
    assert result.requested == ('a',)
    assert result.loaded == []
    assert result.imported == []
    assert f'{package}.a' not in sys.modules


def test_modules_on_is_the_default_source(monkeypatch):
    monkeypatch.setattr(config, 'MODULES_ON', {'b', 'a'})

    result = plugin_loader.load_modules(package='toy_never_imported')

    assert result.requested == ('a', 'b')
    # 找不到的包逐个报错，不抛异常。
    assert {failure.name for failure in result.failed} == {
        'toy_never_imported.a', 'toy_never_imported.b'}


INIT_LOAD_CODE = r'''
import sys

import hoshino
import hoshino.config as config

config.MODULES_ON = {'dice'}
hoshino.init(driver='~httpx+~websockets')

from hoshino import plugin_loader, service

result = plugin_loader.last_result()
assert result is not None, 'loader 没有留下结果'
assert result.requested == ('dice',), result.requested
assert result.skipped is False
assert result.failed == [], result.failed
assert 'hoshino.modules.dice.dice' in sys.modules
assert 'dice' in service.Service.get_loaded_services()
print('INIT_LOAD_OK')
'''


def test_init_loads_modules_on(run_python, tmp_path):
    result = run_python(INIT_LOAD_CODE, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'INIT_LOAD_OK' in result.stdout


INIT_FAILURE_CODE = r'''
import hoshino
import hoshino.config as config

config.MODULES_ON = {'missing_plugin_zzz'}
hoshino.init(driver='~httpx+~websockets')

from hoshino import plugin_loader

result = plugin_loader.last_result()
assert result is not None
assert [failure.name for failure in result.failed] == [
    'hoshino.modules.missing_plugin_zzz'], result.failed
print('INIT_FAILURE_OK')
'''


def test_init_reports_failure_with_module_name(run_python, tmp_path):
    result = run_python(INIT_FAILURE_CODE, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'INIT_FAILURE_OK' in result.stdout
    assert '插件加载失败' in result.stdout
    assert 'hoshino.modules.missing_plugin_zzz' in result.stdout


INIT_SKIP_CODE = r'''
import sys

import hoshino
import hoshino.config as config

config.MODULES_ON = {'dice'}
hoshino.init(driver='~httpx+~websockets')

from hoshino import plugin_loader

result = plugin_loader.last_result()
assert result is not None
assert result.skipped is True
assert 'hoshino.modules.dice.dice' not in sys.modules
print('INIT_SKIP_OK')
'''


def test_skip_env_is_honoured_by_init(run_python, tmp_path):
    result = run_python(
        INIT_SKIP_CODE,
        env={'HOME': str(tmp_path), plugin_loader.SKIP_ENV: '1'})
    assert result.returncode == 0, result.stderr
    assert 'INIT_SKIP_OK' in result.stdout


def test_init_keeps_previous_loader_behaviour_with_empty_modules(hoshino_module):
    # 本仓库默认没有实例配置：MODULES_ON 为空时 init 前后的行为不变。
    # 本机若有实例配置（`hoshino/config/__bot__.py`），该前提不成立。
    if getattr(hoshino_module.config, 'MODULES_ON', None):
        pytest.skip('本机存在启用模块的实例配置，默认空配置用例不适用')
    assert getattr(hoshino_module.config, 'MODULES_ON', None) == set()
