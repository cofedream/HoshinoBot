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
