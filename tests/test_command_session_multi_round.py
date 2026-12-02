"""ticket 19：``on_command.args_parser`` 与多轮 ``CommandSession``。

用例只走公开缝：``Service.on_command`` 注册命令，再用
:class:`hoshino.msghandler.MessageDispatcher` 分发假消息；断言的是用户可见
行为（发了什么、会话是否还吃下一条消息），以及 nb1 的会话状态语义
（prompt / 继续 / 取消 / switch）。每个用例前清空全局注册表。
"""

import asyncio
import functools
from datetime import timedelta

import pytest

from hoshino import config, msghandler, service, trigger
from hoshino.compat.event import CQEvent
from hoshino.compat.exception import PausedException
from hoshino.compat.message import Message
from hoshino.compat.session import CommandSession

GROUP_ID = 800001
USER_ID = 700003
SELF_ID = 4011264549


def async_test(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return asyncio.run(func(*args, **kwargs))

    return wrapper


_current_id = [0]


def make_event(message='', *, user_id=USER_ID, group_id=GROUP_ID,
               message_type='group'):
    _current_id[0] += 1
    i = _current_id[0]
    data = {
        'post_type': 'message',
        'time': 1_700_000_000,
        'self_id': SELF_ID,
        'message_type': message_type,
        'sub_type': 'normal' if message_type == 'group' else 'friend',
        'user_id': user_id,
        'message_id': i,
        'raw_message_id': f'ROBOT1.0_test-{i}',
        'message': Message(message),
        'raw_message': str(message),
        'to_me': True,
        'sender': {'user_id': user_id, 'nickname': '测试员', 'role': 'member'},
    }
    if message_type == 'group':
        data['group_id'] = group_id
    return CQEvent(data)


class FakeBot:
    def __init__(self):
        self.sent = []

    def remember_event(self, event):
        pass

    async def send(self, event, message, at_sender=False, **kwargs):
        self.sent.append(str(message))


@pytest.fixture(autouse=True)
def clean_registries(monkeypatch):
    trigger.clear()
    service._commands.clear()
    service._message_handlers.clear()
    service._notice_handlers.clear()
    service._request_handlers.clear()
    service._preprocessors.clear()
    service._startup_funcs.clear()
    service._loaded_services.clear()
    msghandler.reset()
    monkeypatch.setattr(config, 'SUPERUSERS', set())
    yield
    trigger.clear()
    service._loaded_services.clear()


@pytest.fixture
def bot():
    return FakeBot()


@pytest.fixture
def dispatcher(bot):
    return msghandler.MessageDispatcher(bot=bot)


# ------------------------------------------------------- 命令前缀


@async_test
async def test_command_matches_bare_and_slash_prefixes(bot, dispatcher, monkeypatch):
    """QQ 机器人菜单只发 `/命令`；日常也允许裸命令，两种都要命中。"""
    monkeypatch.setattr(config, 'COMMAND_START', {'', '/'})
    sv = service.Service('dual-prefix')

    @sv.on_command('ping')
    async def _(session: CommandSession):
        await session.send('pong')

    assert await dispatcher.dispatch(bot, make_event('/ping')) is True
    assert await dispatcher.dispatch(bot, make_event('ping')) is True
    assert bot.sent == ['pong', 'pong']


# ------------------------------------------------------- args_parser 起手


@async_test
async def test_args_parser_prompt_then_continue(bot, dispatcher):
    """没给参数时先发 prompt 并暂停；下一条消息续跑 handler。"""
    sv = service.Service('multi-round')

    @sv.on_command('起名')
    async def naming(session: CommandSession):
        name = session.get('name', prompt='请输入名字')
        await session.send(f'你好 {name}')

    @naming.args_parser
    async def _(session: CommandSession):
        arg = session.current_arg_text.strip()
        if arg:
            session.state['name'] = arg

    assert await dispatcher.dispatch(bot, make_event('/起名')) is True
    assert bot.sent == ['请输入名字']

    assert await dispatcher.dispatch(bot, make_event('凯露')) is True
    assert bot.sent == ['请输入名字', '你好 凯露']

    # 会话已结束：再发普通消息不再续跑。
    assert await dispatcher.dispatch(bot, make_event('随便')) is False
    assert bot.sent == ['请输入名字', '你好 凯露']


@async_test
async def test_get_prompts_and_pauses_on_missing_argument(bot):
    session = CommandSession(bot, make_event(), 'cmd')

    with pytest.raises(PausedException):
        session.get('name', prompt='请输入名字')

    assert session.current_key == 'name'
    assert session.state == {}
    await session.drain()
    assert bot.sent == ['请输入名字']


@async_test
async def test_get_returns_state_without_prompting(bot):
    session = CommandSession(bot, make_event(), 'cmd')
    session.state['name'] = '凯露'

    assert session.get('name', prompt='请输入名字') == '凯露'
    await session.drain()
    assert bot.sent == []


# ------------------------------------------------------- pause 重新提问


@async_test
async def test_args_parser_pause_reasks_before_state_is_set(bot, dispatcher):
    """解析器不认输入时 ``pause``：会话不前进，下一条消息重新解析。

    注意 nb1 的解析器在**首次运行**也会跑（此时 ``current_arg`` 为空），
    所以这里用“空参数直接 return”把首次提示留给 handler 的 ``get``。
    """
    sv = service.Service('pause-reask')

    @sv.on_command('要数字')
    async def number(session: CommandSession):
        n = session.get('n', prompt='请输入数字')
        await session.send(f'收到 {n}')

    @number.args_parser
    async def _(session: CommandSession):
        arg = session.current_arg_text.strip()
        if not arg:
            return
        if not arg.isdigit():
            session.pause('只能是数字')
        session.state['n'] = int(arg)

    assert await dispatcher.dispatch(bot, make_event('/要数字')) is True
    assert bot.sent == ['请输入数字']

    assert await dispatcher.dispatch(bot, make_event('abc')) is True
    assert bot.sent == ['请输入数字', '只能是数字']
    assert session_keys_are_empty(dispatcher) is False

    assert await dispatcher.dispatch(bot, make_event('123')) is True
    assert bot.sent == ['请输入数字', '只能是数字', '收到 123']
    assert session_keys_are_empty(dispatcher)


def session_keys_are_empty(dispatcher):
    """会话池对测试可观察（不读内部 dict，只看还有没有挂起会话）。"""
    return not dispatcher.sessions


# ------------------------------------------------------- aget 与兜底


@async_test
async def test_aget_prompts_and_resumes_like_get(bot, dispatcher):
    """``aget`` 与 nb1 一样：缺参数时提示并挂起，续跑时返回参数。"""
    sv = service.Service('aget-round')

    @sv.on_command('异步输入')
    async def handler(session: CommandSession):
        value = await session.aget('value', prompt='请输入内容')
        await session.send(f'收到 {value}')

    assert await dispatcher.dispatch(bot, make_event('/异步输入')) is True
    assert bot.sent == ['请输入内容']

    assert await dispatcher.dispatch(bot, make_event('凯露')) is True
    assert bot.sent == ['请输入内容', '收到 凯露']
    assert session_keys_are_empty(dispatcher)


@async_test
async def test_parser_without_state_falls_back_to_raw_argument(bot, dispatcher):
    """nb1 兜底：解析器没写 state 时，用原始 ``current_arg`` 填 `current_key`。"""
    sv = service.Service('fallback-arg')

    @sv.on_command('原样')
    async def handler(session: CommandSession):
        value = session.get('value', prompt='请输入')
        await session.send(f'原样 {value}')

    @handler.args_parser
    async def _(session: CommandSession):
        return

    assert await dispatcher.dispatch(bot, make_event('/原样')) is True
    assert bot.sent == ['请输入']

    assert await dispatcher.dispatch(bot, make_event('a b')) is True
    assert bot.sent == ['请输入', '原样 a b']


# ------------------------------------------------------- 取消 / 中断


@async_test
async def test_parser_finish_cancels_the_session(bot, dispatcher):
    """arenas 的“算了/取消”：解析器 ``finish`` 后会话立刻结束。"""
    sv = service.Service('cancel-round')

    @sv.on_command('上传')
    async def upload(session: CommandSession):
        value = session.get('value', prompt='请输入内容')
        await session.send(f'已收到 {value}')

    @upload.args_parser
    async def _(session: CommandSession):
        arg = session.current_arg_text.strip()
        if arg in ('取消', '算了'):
            session.finish('已取消')
        if arg:
            session.state['value'] = arg

    assert await dispatcher.dispatch(bot, make_event('/上传')) is True
    assert bot.sent == ['请输入内容']

    assert await dispatcher.dispatch(bot, make_event('取消')) is True
    assert bot.sent == ['请输入内容', '已取消']
    assert session_keys_are_empty(dispatcher)

    # 取消后不再吃后续消息。
    assert await dispatcher.dispatch(bot, make_event('凯露')) is False
    assert bot.sent == ['请输入内容', '已取消']


@async_test
async def test_canceled_exception_drops_the_session(bot, dispatcher):
    from hoshino.compat.exception import CanceledException

    sv = service.Service('canceled-round')

    @sv.on_command('中断')
    async def handler(session: CommandSession):
        raise CanceledException('用户取消')

    assert await dispatcher.dispatch(bot, make_event('/中断')) is True
    assert session_keys_are_empty(dispatcher)
    assert bot.sent == []


# ------------------------------------------------------- switch


@async_test
async def test_switch_reroutes_to_the_new_message(bot, dispatcher):
    """``session.switch`` 把新消息交回分发器，重新按命令匹配。"""
    sv = service.Service('switch-round')

    @sv.on_command('换乘')
    async def switch_cmd(session: CommandSession):
        value = session.get('value', prompt='请输入内容')
        await session.send(f'换乘收到 {value}')

    @switch_cmd.args_parser
    async def _(session: CommandSession):
        arg = session.current_arg_text.strip()
        if arg == '换':
            session.switch('/目标')
        if arg:
            session.state['value'] = arg

    @sv.on_command('目标')
    async def target(session: CommandSession):
        await session.send('目标已执行')

    assert await dispatcher.dispatch(bot, make_event('/换乘')) is True
    assert bot.sent == ['请输入内容']

    assert await dispatcher.dispatch(bot, make_event('换')) is True
    assert bot.sent == ['请输入内容', '目标已执行']
    assert session_keys_are_empty(dispatcher)


@async_test
async def test_switch_on_first_run_does_not_handle_the_message(bot, dispatcher):
    """首次运行就 switch：nb1 视为没处理（返回 False），不留会话。"""
    sv = service.Service('switch-first-run')

    @sv.on_command('首次切')
    async def handler(session: CommandSession):
        session.switch('新消息')

    assert await dispatcher.dispatch(bot, make_event('/首次切')) is False
    assert session_keys_are_empty(dispatcher)
    assert bot.sent == []


# ------------------------------------------------------- 模块级 on_command


@async_test
async def test_module_level_on_command_runs_args_parser(bot, dispatcher):
    """translate 的写法：``from nonebot import on_command``（shim 到
    ``hoshino.service.on_command``）+ ``@handler.args_parser`` 也要能跑解析器。"""
    @service.on_command('模块级', aliases=('module-level',))
    async def handler(session: CommandSession):
        value = session.get('value', prompt='请输入内容')
        await session.send(f'收到 {value}')

    @handler.args_parser
    async def _(session: CommandSession):
        arg = session.current_arg_text.strip()
        if arg:
            session.state['value'] = arg

    assert callable(handler.args_parser)

    assert await dispatcher.dispatch(bot, make_event('/module-level')) is True
    assert bot.sent == ['请输入内容']

    assert await dispatcher.dispatch(bot, make_event('内容')) is True
    assert bot.sent == ['请输入内容', '收到 内容']


# ------------------------------------------------------- 会话过期


@async_test
async def test_expired_session_is_dropped(bot, dispatcher, monkeypatch):
    """超过 ``SESSION_EXPIRE_TIMEOUT`` 的会话不再吃消息（nb1 同形）。"""
    monkeypatch.setattr(config, 'SESSION_EXPIRE_TIMEOUT',
                        timedelta(microseconds=1))

    sv = service.Service('expire-round')

    @sv.on_command('过期')
    async def handler(session: CommandSession):
        value = session.get('value', prompt='请输入内容')
        await session.send(f'收到 {value}')

    assert await dispatcher.dispatch(bot, make_event('/过期')) is True
    assert bot.sent == ['请输入内容']

    assert await dispatcher.dispatch(bot, make_event('内容')) is False
    assert bot.sent == ['请输入内容']
    assert session_keys_are_empty(dispatcher)


# ------------------------------------------------------- translate 的 import


TRANSLATE_IMPORT = r'''
import sys
import types

import hoshino
from hoshino.compat.nonebot import install_nonebot_shims

install_nonebot_shims()

# sogou_tr 未安装（translate 未启用）；用桩证明瓶颈只剩外部依赖，
# 不再是 `@handler.args_parser` 的 AttributeError。
stub = types.ModuleType('sogou_tr')
stub.sogou_tr = lambda *args, **kwargs: None
sys.modules['sogou_tr'] = stub

import hoshino.modules.translate.translate as translate

assert callable(translate.translate.args_parser)
assert callable(translate.translate.args_parser_func)
print('TRANSLATE_OK')
'''


def test_translate_args_parser_import(run_python, tmp_path):
    result = run_python(TRANSLATE_IMPORT, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'TRANSLATE_OK' in result.stdout


# ------------------------------------------------------- 特权命令不抢会话


@async_test
async def test_privileged_command_keeps_the_paused_session(bot, dispatcher,
                                                           monkeypatch):
    """nb1 特权命令 ``disable_interaction``：跑完不影响挂起的多轮会话。"""
    monkeypatch.setattr(config, 'SUPERUSERS', {USER_ID})

    sv = service.Service('priv-round')

    @sv.on_command('问答')
    async def ask(session: CommandSession):
        value = session.get('value', prompt='请输入内容')
        await session.send(f'收到 {value}')

    @service.sucmd('管理', force_private=False)
    async def admin(session: CommandSession):
        await session.send('管理执行')

    assert await dispatcher.dispatch(bot, make_event('/问答')) is True
    assert bot.sent == ['请输入内容']

    assert await dispatcher.dispatch(bot, make_event('/管理')) is True
    assert bot.sent == ['请输入内容', '管理执行']
    assert session_keys_are_empty(dispatcher) is False

    assert await dispatcher.dispatch(bot, make_event('内容')) is True
    assert bot.sent == ['请输入内容', '管理执行', '收到 内容']
    assert session_keys_are_empty(dispatcher)
