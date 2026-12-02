"""ticket 09：CommandSession / argv / 状态 / finish / argparse。

测试不联网、不需要真 bot：``FakeBot.send`` 记录消息，``finish`` 的发送任务
由分发器语义（``session.drain()``）等待。
"""

import asyncio
import functools

import pytest

from hoshino.compat.argparse import ArgumentParser
from hoshino.compat.event import CQEvent
from hoshino.compat.exception import FinishedException
from hoshino.compat.message import Message
from hoshino.compat.session import CommandSession, split_command

GROUP_ID = 800001
USER_ID = 700001
SELF_ID = 4011264549


def async_test(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return asyncio.run(func(*args, **kwargs))

    return wrapper


def make_event(message='', *, message_type='group', to_me=False,
               role='member', user_id=USER_ID, group_id=GROUP_ID,
               message_id=1, raw_message_id=None):
    data = {
        'post_type': 'message',
        'time': 1_700_000_000,
        'self_id': SELF_ID,
        'message_type': message_type,
        'sub_type': 'normal' if message_type == 'group' else 'friend',
        'user_id': user_id,
        'message_id': message_id,
        'message': Message(message),
        'raw_message': str(message),
        'to_me': to_me,
        'sender': {'user_id': user_id, 'nickname': '测试员'},
    }
    if role is not None:
        data['sender']['role'] = role
    if message_type == 'group':
        data['group_id'] = group_id
    if raw_message_id is not None:
        data['raw_message_id'] = raw_message_id
    return CQEvent(data)


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send(self, event, message, at_sender=False, **kwargs):
        self.sent.append((event, message, at_sender, kwargs))


# ----------------------------------------------------------------- argv


def test_split_command_uses_longest_command_start_and_keeps_raw_arg():
    # 显式给前缀，避免依赖本机实例配置的 COMMAND_START。
    nb1_starts = ['/', '!', '／', '！']
    assert split_command('/help a b', ['help'], command_starts=nb1_starts) == ('help', 'a b')
    assert split_command('!help', ['help'], command_starts=nb1_starts) == ('help', '')
    assert split_command('／帮助 参数', ['帮助'], command_starts=nb1_starts) == ('帮助', '参数')
    # 非命令 / 未知命令
    assert split_command('help', ['help'], command_starts=nb1_starts) is None
    assert split_command('/unknown', ['help'], command_starts=nb1_starts) is None
    # 无 COMMAND_START 时允许裸命令
    assert split_command('help x', ['help'], command_starts=['']) == ('help', 'x')
    # 裸命令与 / 前缀并存：QQ 机器人菜单发 / 开头，日常发裸命令
    assert split_command('/help x', ['help'], command_starts=['', '/']) == ('help', 'x')
    assert split_command('help x', ['help'], command_starts=['', '/']) == ('help', 'x')


def test_argv_splits_quotes_like_nb1():
    ev = make_event()
    session = CommandSession(None, ev, 'cmd', current_arg='a "b c" d')
    assert session.argv == ['a', 'b c', 'd']

    session = CommandSession(None, ev, 'cmd', current_arg="a 'b c'")
    assert session.argv == ['a', 'b c']

    session = CommandSession(None, ev, 'cmd', current_arg='   ')
    assert session.argv == []


def test_current_arg_text_strips_cq_and_keeps_plain_text():
    ev = make_event()
    session = CommandSession(
        None, ev, 'cmd',
        current_arg='hello 世界 [CQ:image,file=https://example.invalid/x.png]')
    assert session.current_arg_text == 'hello 世界 '
    assert session.current_arg_images == ['https://example.invalid/x.png']


def test_current_arg_can_be_parsed_from_event_when_not_given():
    ev = make_event('/cmd 参数一 "参数 二"')
    session = CommandSession(None, ev, 'cmd')
    assert session.current_arg == '参数一 "参数 二"'
    assert session.argv == ['参数一', '参数 二']


def test_state_is_per_session_and_ctx_is_the_event():
    ev = make_event()
    first = CommandSession(None, ev, 'cmd')
    second = CommandSession(None, ev, 'cmd')

    first.state['key'] = 'value'
    assert first.state == {'key': 'value'}
    assert second.state == {}
    assert first.ctx is ev
    assert first.ctx['group_id'] == GROUP_ID
    assert first.ctx.get('user_id') == USER_ID


# --------------------------------------------------------------- finish


@async_test
async def test_finish_sends_last_message_and_raises_finished():
    bot = FakeBot()
    ev = make_event()
    session = CommandSession(bot, ev, 'cmd')

    with pytest.raises(FinishedException):
        session.finish('done', at_sender=True)

    await session.drain()
    assert len(bot.sent) == 1
    _event, message, at_sender, _kwargs = bot.sent[0]
    assert str(message) == 'done'
    assert at_sender is True


def test_finish_without_message_still_raises():
    session = CommandSession(None, make_event(), 'cmd')
    with pytest.raises(FinishedException):
        session.finish()


# ------------------------------------------------------------- argparse


def test_argument_parser_uses_session_argv_and_help_finishes():
    ev = make_event()
    session = CommandSession(None, ev, 'cmd', current_arg='-a -g 123')
    parser = ArgumentParser(session=session)
    parser.add_argument('-a', '--all', action='store_true')
    parser.add_argument('-g', '--group', type=int, default=0)

    args = parser.parse_args()
    assert args.all is True
    assert args.group == 123

    with pytest.raises(FinishedException):
        parser.parse_args(['--help'])
