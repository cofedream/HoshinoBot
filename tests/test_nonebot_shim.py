"""ticket 08/09：nb1 ``nonebot`` 名字 shim 与 ``hoshino.typing`` 导出。

shim 会改写全局 nb2 包的属性，放子进程里验证，避免污染其它用例。
"""

import sys


def test_typing_exports_session_permission_and_hoshinobot():
    from hoshino.compat.exception import CQHttpError
    from hoshino.compat.session import CommandSession, NoticeSession, RequestSession
    from hoshino.typing import (CQHttpError as TypingCQHttpError,
                                CommandSession as TypingCommandSession,
                                HoshinoBot, NoticeSession as TypingNoticeSession,
                                RequestSession as TypingRequestSession)

    assert TypingCommandSession is CommandSession
    assert TypingNoticeSession is NoticeSession
    assert TypingRequestSession is RequestSession
    assert TypingCQHttpError is CQHttpError
    assert isinstance(HoshinoBot, type)


def test_nonebot_shim_provides_nb1_names(run_python):
    code = r'''
import hoshino
from hoshino.compat.nonebot import install_nonebot_shims
install_nonebot_shims()

import nonebot
from nonebot import (CommandSession, NoticeSession, RequestSession,
                     on_command, on_notice, on_request, message_preprocessor)
from nonebot.argparse import ArgumentParser
from nonebot import permission as perm

assert CommandSession is not None
assert NoticeSession is not None
assert RequestSession is not None
assert callable(on_command)
assert callable(on_notice)
assert callable(on_request)
assert callable(message_preprocessor)
assert ArgumentParser.__name__ == 'ArgumentParser'
assert perm.GROUP_ADMIN == 0x0200
assert perm.GROUP == 0x0F00
assert perm.SUPERUSER == 0xF000
assert nonebot.get_bot is hoshino.get_bot
assert nonebot.scheduler is hoshino.scheduler
print('SHIM_OK')
'''
    result = run_python(code)
    assert result.returncode == 0, result.stderr
    assert 'SHIM_OK' in result.stdout


def test_hoshino_init_registers_one_dispatcher_matcher_per_event_type(run_python):
    code = r'''
import hoshino
hoshino.init(driver='~httpx+~websockets')

import nonebot
from nonebot.matcher import matchers

registered = sorted(matcher.type for matcher in matchers[0])
assert registered == ['message', 'notice', 'request'], registered
assert all(matcher.priority == 0 for matcher in matchers[0])
print('MATCHERS_OK')
'''
    result = run_python(code)
    assert result.returncode == 0, result.stderr
    assert 'MATCHERS_OK' in result.stdout


def test_init_keeps_real_nonebot_permission_module(run_python):
    """shim 只改 ``nonebot.permission`` 包属性，不顶替真实 nb2 子模块。

    回归 ticket 08/09 合并评审的第 1 项风险：adapter-qq 与后续 nb2 原生代码
    会在 import 期 ``from nonebot.permission import Permission``；若用 compat
    模块替换 ``sys.modules['nonebot.permission']``，这类 import 会 ImportError。
    """
    code = r'''
import sys

import nonebot
import hoshino

real_permission = sys.modules['nonebot.permission']
assert real_permission.__name__ == 'nonebot.permission', real_permission
assert real_permission.__file__.endswith('nonebot/permission.py'), real_permission.__file__

hoshino.init(driver='~httpx+~websockets')

# 1) 真实 nb2 模块仍在 sys.modules，``from ... import`` 可用
import importlib
assert importlib.import_module('nonebot.permission') is real_permission
from nonebot.permission import Permission
assert Permission is real_permission.Permission
assert isinstance(Permission, type)

# 2) 包属性仍是 compat 模块，nb1 常量照旧
from nonebot import permission as perm
assert nonebot.permission is perm
assert perm is not real_permission
assert perm.PRIVATE == 0x000F
assert perm.GROUP == 0x0F00
assert perm.GROUP_ADMIN == 0x0200
assert perm.GROUP_MEMBER == 0x0100
assert perm.SUPERUSER == 0xF000
# 经包属性访问 nb2 类型也不炸（别名指向真实类 / typing 别名）
assert perm.Permission is Permission
assert perm.PermissionChecker is not None

# 3) argparse 仍通过 sys.modules 注入（nb2 无此子模块）
from nonebot.argparse import ArgumentParser
assert ArgumentParser.__name__ == 'ArgumentParser'
assert sys.modules['nonebot.argparse'].ArgumentParser is ArgumentParser

# 4) shim 之后迟到首导 nb2 原生 permission 子模块不再 ImportError
sys.modules.pop('nonebot.adapters.qq.permission', None)
qq_permission = importlib.import_module('nonebot.adapters.qq.permission')
assert qq_permission.__name__ == 'nonebot.adapters.qq.permission'
assert 'nonebot.adapters.qq.permission' in sys.modules
print('PERMISSION_SHIM_OK')
'''
    result = run_python(code)
    assert result.returncode == 0, result.stderr
    assert 'PERMISSION_SHIM_OK' in result.stdout

def test_uninstall_nonebot_shims_removes_get_bot(run_python):
    """review 修复：uninstall 漏删 ``get_bot``，测试间会残留已绑定的门面。"""
    code = r'''
import nonebot
from hoshino.compat.nonebot import install_nonebot_shims, uninstall_nonebot_shims

install_nonebot_shims()
assert nonebot.get_bot is not None
assert nonebot.get_self_ids is not None

uninstall_nonebot_shims()
missing = [name for name in ('get_bot', 'get_self_ids')
           if hasattr(nonebot, name)]
assert missing == [], missing
print('UNINSTALL_OK')
'''
    result = run_python(code)
    assert result.returncode == 0, result.stderr
    assert 'UNINSTALL_OK' in result.stdout
