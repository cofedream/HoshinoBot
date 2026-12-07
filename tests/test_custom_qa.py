"""自定义问答：设定权限、按群隔离、回答不拦原功能。

用例走真实插件加载（``plugin_loader`` 扫描 ``hoshino/modules/custom_qa``）与
真实分发器；另注册一个玩具服务模拟「会战监控」的【状态】，验证自定义回答和
原功能会在同一条消息上各回各的。
"""

SANDBOX = r'''
import asyncio
import json
import os
import time

import hoshino
from hoshino.compat.nonebot import install_nonebot_shims

install_nonebot_shims()

from hoshino import config

HOME = os.environ['HOME']
SELF_ID = 4011264549
GROUP_VUIN = 800001
GROUP2_VUIN = 800002
GROUP_OPENID = 'TEST_QA_GROUP_OPENID'
GROUP2_OPENID = 'TEST_QA_GROUP2_OPENID'
ADMIN_VUIN = 700001
OWNER_VUIN = 700002
MEMBER_VUIN = 700003
SUPERUSER = 900001

config.SELF_ID = SELF_ID
config.SUPERUSERS = [SUPERUSER]
config.WHITE_LIST = []
config.BLACK_LIST = []
config.DEBUG = False

from hoshino.compat.identity import IdentityStoreResolver, set_identity_resolver
from hoshino.identity import IdentityStore

store = IdentityStore(os.path.join(HOME, 'idmap.sqlite3'))
for vuin in (ADMIN_VUIN, OWNER_VUIN, MEMBER_VUIN):
    store.add_identity(f'TEST_QA_USER_{vuin}', vuin, type='group')
store.add_identity(GROUP_OPENID, GROUP_VUIN, type='group')
store.add_identity(GROUP2_OPENID, GROUP2_VUIN, type='group')
store.seed_group(GROUP_OPENID)
store.seed_group(GROUP2_OPENID)
set_identity_resolver(IdentityStoreResolver(store))

from hoshino import plugin_loader

load = plugin_loader.load_modules({'custom_qa'})
assert load.loaded == ['custom_qa'], load
assert load.failed == [], [(f.name, f.error) for f in load.failed]

from hoshino import HoshinoBot, Service, msghandler
from hoshino.compat.event import CQEvent
from hoshino.compat.message import Message

monitor = Service('qa-test-monitor')


@monitor.on_fullmatch('状态')
async def _state(bot, ev):
    await bot.send(ev, '当前排名：123')


@monitor.on_keyword('有人问')
async def _leak(bot, ev):
    await bot.send(ev, 'LEAK')


class Api:
    def __init__(self):
        self.calls = []

    async def __call__(self, api, **params):
        self.calls.append((api, params))
        return {'ok': True}


api = Api()
bot = HoshinoBot(store=store)
bot._call_api = api
hoshino.get_bot = lambda *args, **kwargs: bot
dispatcher = msghandler.MessageDispatcher(bot=bot)
_next_id = [0]


def make_event(text, *, role='member', user=MEMBER_VUIN, group=GROUP_VUIN):
    _next_id[0] += 1
    message_id = _next_id[0]
    return CQEvent({
        'post_type': 'message',
        'time': time.time(),
        'self_id': SELF_ID,
        'message_type': 'group',
        'sub_type': 'normal',
        'user_id': user,
        'group_id': group,
        'message_id': message_id,
        'raw_message_id': f'ROBOT1.0_qa-{message_id}',
        'message': Message(text),
        'raw_message': text,
        'to_me': False,
        'sender': {'user_id': user, 'role': role},
    })


def texts():
    out = []
    for name, params in api.calls:
        if name != 'send_to_group':
            continue
        out.append(''.join(
            segment.data.get('text', '')
            for segment in params['message']
            if segment.type == 'text'))
    return out


async def run(text, *, role='member', user=MEMBER_VUIN, group=GROUP_VUIN):
    api.calls.clear()
    handled = await dispatcher.dispatch(
        bot, make_event(text, role=role, user=user, group=group))
    return handled, texts()


DATA_PATH = os.path.join(HOME, '.hoshino', 'custom_qa.json')


def load_data():
    with open(DATA_PATH, encoding='utf-8') as f:
        return json.load(f)


async def main():
    # 管理员设定
    handled, sent = await run(
        '有人问状态你答本期大家多打4、5王', role='admin', user=ADMIN_VUIN)
    assert handled is True
    assert sent == ['已设定'], sent
    assert load_data()[str(GROUP_VUIN)]['状态'] == '本期大家多打4、5王'

    # 回答：自定义答案在前，会战监控的【状态】照常返回
    handled, sent = await run('状态')
    assert handled is True, handled
    assert sent == ['本期大家多打4、5王', '当前排名：123'], sent

    # 精确匹配，多一个字不算
    handled, sent = await run('状态啊')
    assert sent == [], sent

    # 普通群员不能设定，也不会写盘
    handled, sent = await run('有人问今晚打什么你答打5王')
    assert sent == ['权限不足：只有群主或管理员才能设定问答'], sent
    assert '今晚打什么' not in load_data()[str(GROUP_VUIN)]

    # 群主可设定，管理员可覆盖
    handled, sent = await run(
        '有人问今晚打什么你答打5王', role='owner', user=OWNER_VUIN)
    assert sent == ['已设定'], sent
    handled, sent = await run(
        '有人问今晚打什么你答打4王', role='admin', user=ADMIN_VUIN)
    assert sent == ['已设定'], sent
    handled, sent = await run('今晚打什么')
    assert sent == ['打4王'], sent

    # 问答按群隔离
    handled, sent = await run('今晚打什么', group=GROUP2_VUIN)
    assert sent == [], sent

    # 只写「有人问」不是设定指令：交回触发器链
    handled, sent = await run('有人问今天谁值班')
    assert sent == ['LEAK'], sent

    # 设定指令本身不透传：只回「已设定」，不会再触发 keyword
    handled, sent = await run('有人问测试你答好的', role='admin', user=ADMIN_VUIN)
    assert sent == ['已设定'], sent

    # 列表：群主/管理员可见，带序号和答案
    handled, sent = await run('问答列表', role='admin', user=ADMIN_VUIN)
    assert handled is True
    assert len(sent) == 1, sent
    listing = sent[0]
    assert '本群已设定 3 条问答' in listing, listing
    assert '1. 状态' in listing and '答：本期大家多打4、5王' in listing, listing
    assert '2. 今晚打什么' in listing and '答：打4王' in listing, listing
    assert '3. 测试' in listing and '答：好的' in listing, listing

    handled, sent = await run('问答列表', role='member')
    assert sent == ['权限不足：只有群主或管理员才能管理问答'], sent

    # 按列表序号删除；删掉后原问题只剩会战监控
    handled, sent = await run('删除问答1', role='admin', user=ADMIN_VUIN)
    assert sent == ['已删除问答「状态」'], sent
    assert '状态' not in load_data()[str(GROUP_VUIN)]
    handled, sent = await run('状态')
    assert sent == ['当前排名：123'], sent

    # 按问题原文删除
    handled, sent = await run(
        '删除问答今晚打什么', role='admin', user=ADMIN_VUIN)
    assert sent == ['已删除问答「今晚打什么」'], sent

    # 删除不存在的问答
    handled, sent = await run('删除问答不存在', role='admin', user=ADMIN_VUIN)
    assert sent == ['没有找到问答「不存在」，发【问答列表】查看已设定的问题'], sent

    # 普通群员不能删除
    handled, sent = await run('删除问答测试', role='member')
    assert sent == ['权限不足：只有群主或管理员才能管理问答'], sent
    assert '测试' in load_data()[str(GROUP_VUIN)]

    # 缺参数给格式提示
    handled, sent = await run('删除问答', role='admin', user=ADMIN_VUIN)
    assert sent == [
        '格式：【删除问答xxx】或【删除问答1】（序号来自【问答列表】）'], sent

    # 删空后给出提示
    handled, sent = await run('删除问答测试', role='admin', user=ADMIN_VUIN)
    assert sent == ['已删除问答「测试」'], sent
    handled, sent = await run('问答列表', role='admin', user=ADMIN_VUIN)
    assert sent == [
        '本群还没有设定问答，可以让群主或管理员发【有人问xxx你答xxx】来添加'], sent

    print('QA_OK')


asyncio.run(main())
'''


def test_custom_qa(run_python, tmp_path):
    result = run_python(SANDBOX, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'QA_OK' in result.stdout
