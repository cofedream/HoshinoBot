"""ticket 13：botmanage 在 nb2 沙箱下的命令清单（插件文件 0 改动）。

所有用例走 ``hoshino.msghandler`` 的真实分发链 + 真实 :class:`HoshinoBot`
门面（只把 adapter 缝 ``_call_api`` 换成记录器），并用临时 ``IdentityStore``
提供群注册表与 openid↔vuin。每个用例一个子进程，避免全局注册表串味。
"""

import pytest

SANDBOX = r'''
import asyncio
import os
import time

import hoshino
from hoshino.compat.nonebot import install_nonebot_shims

install_nonebot_shims()

from hoshino import config, msghandler
from hoshino.bot_api import install_bot_api_fallbacks
from hoshino.compat.event import CQEvent
from hoshino.compat.identity import IdentityStoreResolver, set_identity_resolver
from hoshino.compat.message import Message
from hoshino.identity import IdentityStore

SELF_ID = 4011264549
SU = 700001
GROUP_VUIN = 800001
GROUP2_VUIN = 800002
UNREGISTERED_VUIN = 800099
SU_OPENID = 'SU_OPENID_0001'
GROUP_OPENID = 'GROUP_OPENID_0001'
GROUP2_OPENID = 'GROUP_OPENID_0002'
UNREGISTERED_OPENID = 'GROUP_OPENID_0099'

config.SUPERUSERS = [SU]
config.SELF_ID = SELF_ID

store = IdentityStore(os.path.join(os.environ['HOME'], 'idmap.sqlite3'))
store.add_identity(SU_OPENID, SU, type='private')
store.add_identity(GROUP_OPENID, GROUP_VUIN, type='group')
store.seed_group(GROUP_OPENID)
store.add_identity(GROUP2_OPENID, GROUP2_VUIN, type='group')
store.seed_group(GROUP2_OPENID)
# 有身份但不在群注册表：ls/broadcast 都不允许发给它。
store.add_identity(UNREGISTERED_OPENID, UNREGISTERED_VUIN, type='group')
set_identity_resolver(IdentityStoreResolver(store))

from hoshino import plugin_loader

load = plugin_loader.load_modules({'botmanage', 'dice'})
assert not load.failed, load.failed

# 帮助体系不应展示没有 help_ 的服务；纯空分类也不该出现在分类索引里。
hoshino.Service('no-help', help_='', visible=True)
hoshino.Service('empty-bundle', help_='', visible=True, bundle='空分类')

install_bot_api_fallbacks()

from hoshino import HoshinoBot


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


def make_event(text, *, private=False, user=SU, role='owner',
               group_id=GROUP_VUIN, raw=True):
    _next_id[0] += 1
    message_id = _next_id[0]
    data = {
        'post_type': 'message',
        'time': time.time(),
        'self_id': SELF_ID,
        'message_type': 'private' if private else 'group',
        'sub_type': 'friend' if private else 'normal',
        'user_id': user,
        'message_id': message_id,
        'message': Message(text),
        'raw_message': text,
        'to_me': False,
        'sender': {'user_id': user, 'role': role},
    }
    if raw:
        data['raw_message_id'] = f'ROBOT1.0_test-{message_id}'
    if not private:
        data['group_id'] = group_id
    return CQEvent(data)


def sent_texts(api_name=None):
    result = []
    for name, params in api.calls:
        if api_name is None:
            if name not in ('send_to_group', 'send_to_c2c'):
                continue
        elif name != api_name:
            continue
        result.append(str(params.get('message', '')))
    return result


def group_sends():
    return [
        (params.get('group_openid'), str(params.get('message', '')))
        for name, params in api.calls
        if name == 'send_to_group'
    ]


def sent_markdowns():
    return [
        seg.data['markdown'].content
        for name, params in api.calls
        if name == 'send_to_group'
        for seg in params.get('message', ())
        if seg.type == 'markdown'
    ]
'''

GROUP_COMMANDS = r'''
async def main():
    dispatcher = msghandler.MessageDispatcher(bot=bot)

    assert await dispatcher.dispatch(bot, make_event('帮助')) is True
    out = sent_texts()
    assert out and 'HoshinoBot 帮助' in out[0], out
    assert '当前可用分类：[帮助通用]' in out[0], out
    assert '[帮助空分类]' not in out[0], out
    assert 'pcr会战' not in out[0], out
    assert '基于开源项目 HoshinoBot 修改' in out[0], out
    assert '本仓库：github.com/cofedream/HoshinoBot' in out[0], out

    api.calls.clear()
    assert await dispatcher.dispatch(bot, make_event('帮助通用')) is True
    joined = '\n'.join(sent_texts())
    assert '发送 [帮助服务名]' in joined, sent_texts()
    assert 'dice' in joined, sent_texts()
    assert '_help_' not in joined, sent_texts()
    assert 'no-help' not in joined, sent_texts()
    # 分类帮助只列服务名，不展开每个服务的完整说明。
    assert '[.r] 掷骰子' not in joined, sent_texts()

    api.calls.clear()
    assert await dispatcher.dispatch(bot, make_event('帮助dice')) is True
    assert any('[.r] 掷骰子' in text for text in sent_texts()), sent_texts()

    api.calls.clear()
    assert await dispatcher.dispatch(bot, make_event('帮助空分类')) is True
    assert any('该分类暂无帮助说明' in text for text in sent_texts()), \
        sent_texts()

    api.calls.clear()
    assert await dispatcher.dispatch(bot, make_event('帮助no-help')) is True
    assert any('no-help：暂无详细说明' in text for text in sent_texts()), \
        sent_texts()

    api.calls.clear()
    assert await dispatcher.dispatch(bot, make_event('帮助不存在')) is True
    assert any('未找到帮助：不存在' in text for text in sent_texts()), \
        sent_texts()

    api.calls.clear()
    assert await dispatcher.dispatch(bot, make_event('/服务列表')) is True
    out = sent_texts()
    assert out and out[-1].startswith('群800001服务一览：'), out
    assert 'dice' in out[-1], out

    api.calls.clear()
    assert await dispatcher.dispatch(bot, make_event('/启用 dice')) is True
    markdowns = sent_markdowns()
    assert any('已启用服务：dice' in text and
               f'<qqbot-at-user id="{SU_OPENID}" />' in text
               for text in markdowns), markdowns

    api.calls.clear()
    assert await dispatcher.dispatch(bot, make_event('/禁用 dice')) is True
    markdowns = sent_markdowns()
    assert any('已禁用服务：dice' in text and
               f'<qqbot-at-user id="{SU_OPENID}" />' in text
               for text in markdowns), markdowns

    # 私聊里的 service_manage 分支：vuin 是 int，int(gid) 必须成立。
    api.calls.clear()
    assert await dispatcher.dispatch(
        bot, make_event('/启用 dice 800001', private=True)) is True
    assert any('服务dice已于1个群内启用' in text for text in sent_texts()), \
        sent_texts()

    print('GROUP_COMMANDS_OK')


asyncio.run(main())
'''


def test_help_service_list_and_switch_commands(run_python, tmp_path):
    result = run_python(SANDBOX + GROUP_COMMANDS, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'GROUP_COMMANDS_OK' in result.stdout


LS_COMMANDS = r'''
async def main():
    dispatcher = msghandler.MessageDispatcher(bot=bot)

    api.calls.clear()
    assert await dispatcher.dispatch(
        bot, make_event('/ls -g', private=True)) is True
    out = sent_texts('send_to_c2c')
    assert out, api.calls
    joined = '\n'.join(out)
    assert '共2个群' in joined, out
    assert str(GROUP_VUIN) in joined and str(GROUP2_VUIN) in joined, out
    assert str(UNREGISTERED_VUIN) not in joined, out

    api.calls.clear()
    assert await dispatcher.dispatch(
        bot, make_event('/ls -f', private=True)) is True
    out = sent_texts('send_to_c2c')
    assert out, api.calls
    joined = '\n'.join(out)
    assert '共0个好友' in joined, out
    assert '不可用' in joined and '好友' in joined, out

    print('LS_OK')


asyncio.run(main())
'''


def test_ls_uses_group_registry_and_marks_friends_unavailable(run_python,
                                                              tmp_path):
    result = run_python(SANDBOX + LS_COMMANDS, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'LS_OK' in result.stdout


BROADCAST_COMMANDS = r'''
async def main():
    dispatcher = msghandler.MessageDispatcher(bot=bot)

    # 没有原始 msg_id 时，被动回复台账为空：只有主动消息闸门能放行。
    ev = make_event('/广播 hello', raw=False)
    assert await dispatcher.dispatch(bot, ev) is True
    assert group_sends() == [], group_sends()

    os.environ['HOSHINO_PROACTIVE_MSG'] = 'true'
    api.calls.clear()
    ev = make_event('/广播 hello2', raw=False)
    assert await dispatcher.dispatch(bot, ev) is True
    sends = group_sends()
    assert len(sends) == 2, sends
    assert {openid for openid, _ in sends} == {GROUP_OPENID, GROUP2_OPENID}
    assert {text for _, text in sends} == {'hello2'}
    print('BROADCAST_OK')


asyncio.run(main())
'''


def test_broadcast_only_registered_groups_behind_proactive_gate(run_python,
                                                                tmp_path):
    result = run_python(SANDBOX + BROADCAST_COMMANDS,
                        env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'BROADCAST_OK' in result.stdout
    # 闸门关闭时的跳过日志必须可见（不是静默 no-op）。
    assert '丢弃消息' in result.stdout


QUIT_ALERT_COMMANDS = r'''
async def main():
    dispatcher = msghandler.MessageDispatcher(bot=bot)
    leave_calls = []
    original = bot.set_group_leave

    async def spy(*, group_id, **kwargs):
        leave_calls.append(group_id)
        return await original(group_id=group_id, **kwargs)

    bot.set_group_leave = spy

    # 退群提示是主动消息：打开 env 闸门，验证提示真的发到群里。
    os.environ['HOSHINO_PROACTIVE_MSG'] = 'true'
    api.calls.clear()
    assert await dispatcher.dispatch(
        bot, make_event('/quit 800001', private=True)) is True
    # 数字 vuin 通过 group_leave.py 的 `^\d+$`，随后落到降级 API。
    # 插件把命令行里的数字串原样传进来（不是 int）；vuin 本身是整数。
    assert leave_calls == [str(GROUP_VUIN)], leave_calls
    assert int(leave_calls[0]) == GROUP_VUIN
    joined = '\n'.join(sent_texts('send_to_c2c'))
    assert '已尝试退出0个群' in joined, joined
    assert '失败1个群' in joined, joined
    assert all(name != 'set_group_leave' for name, _ in api.calls), api.calls

    texts = [text for _, text in group_sends()]
    assert any('管理员' in text and '移出' in text for text in texts), texts

    # 提示发出去了，但退群本身仍然失败（不伪造成功）。
    from hoshino.compat.exception import CQHttpError
    failed = None
    try:
        await bot.set_group_leave(group_id=GROUP_VUIN)
    except CQHttpError as exc:
        failed = str(exc)
    assert failed is not None, failed

    api.calls.clear()
    notice = CQEvent({
        'post_type': 'notice',
        'notice_type': 'group_decrease',
        'sub_type': 'kick_me',
        'self_id': SELF_ID,
        'group_id': GROUP_VUIN,
        'operator_id': 666,
        'user_id': SELF_ID,
        'sender': {'user_id': 666},
    })
    await msghandler.dispatch_notice(bot, notice)
    out = sent_texts('send_to_c2c')
    assert any('被Q666踢出群800001' in text for text in out), out

    print('QUIT_ALERT_OK')


asyncio.run(main())
'''


def test_quit_does_not_call_missing_api_and_alert_fires(run_python, tmp_path):
    result = run_python(SANDBOX + QUIT_ALERT_COMMANDS,
                        env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'QUIT_ALERT_OK' in result.stdout
    assert '官方平台不提供退群 API' in result.stdout
