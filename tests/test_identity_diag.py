"""``/me``（身份诊断指令）的测试。

分三层：

1. 状态文本（私聊/群聊两种形状）；
2. handler（权限、身份库不可用、群映射）；
3. 子进程里经 ``hoshino.init`` 注册、走真实分发器的一条龙——并确认
   ``/bind`` **没有**被注册（身份映射是确定性的，不提供运行期改号）。

身份库都是临时目录里的独立 SQLite，不碰真实 ``~/.hoshino``。
"""

import asyncio
import functools

import pytest

from hoshino import config, identity_diag
from hoshino.compat.event import CQEvent
from hoshino.compat.exception import FinishedException
from hoshino.compat.identity import IdentityStoreResolver, set_identity_resolver
from hoshino.compat.message import Message
from hoshino.identity import IdentityStore

OPENID_USER = 'A' * 32
OPENID_GROUP = 'B' * 32
SELF_ID = 4011264549


def async_test(func):
    """测试环境没装 pytest-asyncio；用 asyncio.run 跑协程用例。"""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return asyncio.run(func(*args, **kwargs))

    return wrapper


@pytest.fixture
def store(tmp_path):
    identity_store = IdentityStore(tmp_path / 'identity.sqlite3')
    yield identity_store
    identity_store.close()


@pytest.fixture
def wired(monkeypatch, store):
    """把命令层接到测试库，并把当前用户的算法 vuin 设为唯一超管。"""
    owner_vuin = store.openid_to_vuin(OPENID_USER)
    monkeypatch.setattr(config, 'SUPERUSERS', [owner_vuin])
    monkeypatch.setattr(identity_diag, '_live_store', lambda: store)
    return store


class FakeSession:
    def __init__(self, ctx, arg=''):
        self.ctx = ctx
        self.current_arg_text = arg
        self.messages = []

    def finish(self, message=None, **kwargs):
        self.messages.append(message)
        raise FinishedException('finished')


async def run_handler(handler, session):
    with pytest.raises(FinishedException):
        await handler(session)
    return session


# ------------------------------------------------------------- 状态文本


def test_format_status_private_has_no_group_lines(store):
    vuin = store.openid_to_vuin(OPENID_USER)
    text = identity_diag.format_status(store, user_vuin=vuin)

    assert OPENID_USER in text and str(vuin) in text
    assert '群/频道' not in text
    # 已删除 /bind：帮助文本不再提任何改号指令。
    assert '/bind' not in text


def test_format_status_group_prints_group_mapping(store):
    user_vuin = store.openid_to_vuin(OPENID_USER)
    group_vuin = store.register_group(OPENID_GROUP)
    text = identity_diag.format_status(
        store, user_vuin=user_vuin, group_vuin=group_vuin)

    assert OPENID_GROUP in text and str(group_vuin) in text
    assert '当前虚拟值(群/频道)' in text


def test_format_public_status_only_shows_user_virtual_value(store):
    vuin = store.openid_to_vuin(OPENID_USER)
    text = identity_diag.format_public_status(user_vuin=vuin)

    assert str(vuin) in text
    assert OPENID_USER not in text
    assert '真实值' not in text
    assert '群/频道' not in text


# --------------------------------------------------------------- handler


@async_test
async def test_me_prints_openid_and_vuin(wired):
    vuin = wired.openid_to_vuin(OPENID_USER)
    session = await run_handler(
        identity_diag.handle_me,
        FakeSession({'message_type': 'private', 'user_id': vuin}))

    text = session.messages[-1]
    assert OPENID_USER in text and str(vuin) in text


@async_test
async def test_me_prints_group_mapping_in_group(wired):
    user_vuin = wired.openid_to_vuin(OPENID_USER)
    group_vuin = wired.register_group(OPENID_GROUP)
    session = await run_handler(
        identity_diag.handle_me,
        FakeSession({'message_type': 'group', 'user_id': user_vuin,
                     'group_id': group_vuin}))

    text = session.messages[-1]
    assert OPENID_GROUP in text and str(group_vuin) in text


@async_test
async def test_me_non_superuser_only_sees_user_virtual_value(wired, monkeypatch):
    user_vuin = wired.openid_to_vuin(OPENID_USER)
    group_vuin = wired.register_group(OPENID_GROUP)
    monkeypatch.setattr(config, 'SUPERUSERS', [])
    session = await run_handler(
        identity_diag.handle_me,
        FakeSession({'message_type': 'group', 'user_id': user_vuin,
                     'group_id': group_vuin}))

    text = session.messages[-1]
    assert str(user_vuin) in text
    assert OPENID_USER not in text
    assert OPENID_GROUP not in text
    assert str(group_vuin) not in text
    assert '真实值' not in text
    assert '群/频道' not in text


@async_test
async def test_me_reports_unavailable_store(monkeypatch):
    monkeypatch.setattr(config, 'SUPERUSERS', [111111111])
    monkeypatch.setattr(identity_diag, '_live_store', lambda: None)
    session = await run_handler(
        identity_diag.handle_me,
        FakeSession({'message_type': 'private', 'user_id': 111111111}))

    assert '身份库不可用' in session.messages[-1]


# ------------------------------------------------- 一条龙：init + 分发器

SANDBOX = r'''
import asyncio
import os
import time

from hoshino import HoshinoBot, claim, config, identity_diag, msghandler
from hoshino.compat.event import CQEvent
from hoshino.compat.identity import IdentityStoreResolver, set_identity_resolver
from hoshino.compat.message import Message
from hoshino.identity import IdentityStore

SELF_ID = 4011264549
USER_OPENID = 'A' * 32
GROUP_OPENID = 'B' * 32

config.SELF_ID = SELF_ID

store = IdentityStore(os.path.join(os.environ['HOME'], 'idmap.sqlite3'))
set_identity_resolver(IdentityStoreResolver(store))
claim.set_store(store)
identity_diag.register()
identity_diag.register()  # 幂等

owner_vuin = store.openid_to_vuin(USER_OPENID)
group_vuin = store.register_group(GROUP_OPENID)
config.SUPERUSERS = [owner_vuin]


class Api:
    def __init__(self):
        self.calls = []

    async def __call__(self, api, **params):
        self.calls.append((api, params))
        return {'ok': True}


api = Api()
bot = HoshinoBot(store=store)
bot._call_api = api
_next_id = [0]


def make_event(text, *, user, group=None):
    _next_id[0] += 1
    message_id = _next_id[0]
    data = {
        'post_type': 'message',
        'time': time.time(),
        'self_id': SELF_ID,
        'message_type': 'group' if group is not None else 'private',
        'user_id': user,
        'message_id': message_id,
        'message': Message(text),
        'raw_message': text,
        'to_me': True,
        'sender': {'user_id': user},
        'raw_message_id': f'ROBOT1.0_admin-{message_id}',
    }
    if group is not None:
        data['group_id'] = group
        data['sub_type'] = 'normal'
    else:
        data['sub_type'] = 'friend'
    return CQEvent(data)


async def dispatch(text, user, group=None):
    api.calls.clear()
    dispatcher = msghandler.MessageDispatcher(bot=bot)
    handled = await dispatcher.dispatch(bot, make_event(text, user=user, group=group))
    messages = [str(params.get('message', '')) for name, params in api.calls
                if name in ('send_to_c2c', 'send_to_group')]
    return handled, messages


async def main():
    # 1) 私聊 /me：真实值是 openid，虚拟值是 vuin。
    handled, out = await dispatch('/me', owner_vuin)
    assert handled is True, out
    assert out and USER_OPENID in out[-1] and str(owner_vuin) in out[-1], out
    assert '群/频道' not in out[-1], out

    # 2) 群聊 /me：多两行群映射。
    handled, out = await dispatch('/me', owner_vuin, group=group_vuin)
    assert handled is True, out
    assert out and GROUP_OPENID in out[-1] and str(group_vuin) in out[-1], out

    # 3) 非超管：只看到自己的用户虚拟值，不含 openid 与群映射。
    outsider = store.openid_to_vuin('D' * 32)
    handled, out = await dispatch('/me', outsider, group=group_vuin)
    assert handled is True, out
    assert out and str(outsider) in out[-1], out
    assert 'D' * 32 not in out[-1], out
    assert GROUP_OPENID not in out[-1] and str(group_vuin) not in out[-1], out
    assert '群/频道' not in out[-1] and '真实值' not in out[-1], out

    # 4) /bind 不再是命令：分发器不接管，身份库不变。
    handled, out = await dispatch('/bind ' + str(owner_vuin) + ' 444444444', owner_vuin)
    assert handled is False, (handled, out)
    assert store.vuin_to_openid(owner_vuin) == USER_OPENID
    assert store.vuin_to_openid(444444444) is None

    print('IDENTITY_DIAG_OK')


asyncio.run(main())
'''


def test_commands_end_to_end(run_python, tmp_path):
    result = run_python(SANDBOX, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'IDENTITY_DIAG_OK' in result.stdout


INIT_WIRING = r'''
import hoshino

hoshino.init(driver='~httpx+~websockets')
from hoshino.service import get_commands

names = {name for command in get_commands() for name in command.names}
assert 'me' in names, sorted(names)
assert 'bind' not in names, sorted(names)
print('IDENTITY_DIAG_REGISTERED')
'''


def test_init_registers_me_and_not_bind(run_python, tmp_path):
    result = run_python(INIT_WIRING, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'IDENTITY_DIAG_REGISTERED' in result.stdout
