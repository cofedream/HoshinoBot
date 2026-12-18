"""ticket 07：Bot 代理、被动回复台账、发送拆分与主动消息闸门。

所有出站都走 ``BotProxy._call_api`` 这个缝：测试替换掉它就能看到真正要发给
adapter-qq 的 ``(api, params)``，不需要联网、不需要真 bot。身份用合成
openid / vuin，形状照抄 ticket 06 的 CQEvent（``raw_message_id`` 是原始字符串
``ROBOT1.0_…``）。
"""

import asyncio
import functools
import logging
import time
from types import SimpleNamespace

import pytest

from hoshino.compat.bot import BotProxy, PassiveReplyLedger
from hoshino.compat.event import CQEvent
from hoshino.compat.exception import FinishedException
from hoshino.compat.message import Message, MessageSegment


def async_test(func):
    """测试环境没装 pytest-asyncio；用 asyncio.run 跑协程用例。"""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return asyncio.run(func(*args, **kwargs))

    return wrapper

GROUP_VUIN = 800001
GROUP_OPENID = '99990000AAAABBBBCCCCDDDDEEEEFFFF'
OTHER_GROUP_VUIN = 800002
OTHER_GROUP_OPENID = '88880000AAAABBBBCCCCDDDDEEEEFFFF'
USER_VUIN = 700001
USER_OPENID = '11112222333344445555666677778888'
OTHER_VUIN = 700002
OTHER_OPENID = '22223333444455556666777788889999'
SELF_ID = 4011264549

RAW_MESSAGE_ID = 'ROBOT1.0_synthetic-message-id'
OTHER_RAW_MESSAGE_ID = 'ROBOT1.0_synthetic-message-id-2'

IMAGE_URL_1 = 'https://example.invalid/download?fileid=1&rkey=synthetic'
IMAGE_URL_2 = 'https://example.invalid/download?fileid=2&rkey=synthetic'


class FakeStore:
    """只读的 ``vuin_to_openid``；发送路径只依赖这一个查询。"""

    def __init__(self, mapping=None):
        self.mapping = {
            GROUP_VUIN: GROUP_OPENID,
            OTHER_GROUP_VUIN: OTHER_GROUP_OPENID,
            USER_VUIN: USER_OPENID,
            OTHER_VUIN: OTHER_OPENID,
        }
        if mapping:
            self.mapping.update(mapping)

    def vuin_to_openid(self, vuin):
        return self.mapping.get(int(vuin))


def make_event(*, group_id=GROUP_VUIN, user_id=USER_VUIN,
               message_type='group', raw_message_id=RAW_MESSAGE_ID,
               message_id=1, nickname='测试员'):
    data = {
        'post_type': 'message',
        'time': int(time.time()),
        'message_type': message_type,
        'sub_type': 'normal' if message_type == 'group' else 'friend',
        'self_id': SELF_ID,
        'user_id': user_id,
        'message_id': message_id,
        'raw_message_id': raw_message_id,
        'message': Message(''),
        'raw_message': '',
        'to_me': True,
        'sender': {'user_id': user_id, 'nickname': nickname, 'card': nickname},
    }
    if message_type == 'group':
        data['group_id'] = group_id
    return CQEvent(data)


class FakeApi:
    """记录每次 ``_call_api``；``get_group_bot_state`` 返回可配置的 bot 角色。"""

    def __init__(self, role='member', state_error=None, allow_proactive=True):
        self.calls = []
        self.role = role
        self.state_error = state_error
        self.allow_proactive = allow_proactive

    async def __call__(self, api, **params):
        self.calls.append((api, params))
        if api == 'get_group_bot_state':
            if self.state_error is not None:
                raise self.state_error
            return SimpleNamespace(
                member_openid='BOTOPENID',
                member_role=self.role,
                allow_proactive_msg=self.allow_proactive,
            )
        if api == 'get_group_info':
            return SimpleNamespace(
                group_openid=GROUP_OPENID,
                group_name='测试群',
                group_finger_memo='',
                group_class_text='',
                group_tags=[],
                group_member_num=42,
            )
        if api == 'get_group_member':
            return SimpleNamespace(
                member_openid=USER_OPENID,
                username='小明',
                member_role='admin',
                bot=False,
                joined_at=None,
                union_openid=None,
            )
        return {'ok': True}

    def calls_to(self, api):
        return [params for name, params in self.calls if name == api]

    def sends(self):
        return self.calls_to('send_to_group')

    def private_sends(self):
        return self.calls_to('send_to_c2c')


@pytest.fixture
def store():
    return FakeStore()


@pytest.fixture
def ledger():
    return PassiveReplyLedger()


@pytest.fixture
def api():
    return FakeApi()


@pytest.fixture
def proxy(store, ledger, api):
    bot = BotProxy(store=store, ledger=ledger)
    bot._call_api = api
    return bot


@pytest.fixture(autouse=True)
def clear_proactive_env(monkeypatch):
    for name in (
        'HOSHINO_PROACTIVE_MSG',
        'HOSHINO_PROACTIVE_GROUPS',
        'HOSHINO_PROACTIVE_QPM',
        'HOSHINO_PROACTIVE_DAILY_PER_GROUP',
        'HOSHINO_PASSIVE_ADMIN_GROUPS',
    ):
        monkeypatch.delenv(name, raising=False)


# --------------------------------------------------------------------- 台账


def test_ledger_expires_latest_message_id_after_six_minutes():
    now = [0.0]
    ledger = PassiveReplyLedger(ttl=360, clock=lambda: now[0])
    ledger.remember(GROUP_OPENID, USER_OPENID, RAW_MESSAGE_ID)

    assert ledger.latest_for(GROUP_OPENID, USER_OPENID) == RAW_MESSAGE_ID
    now[0] = 360.0
    assert ledger.latest_for(GROUP_OPENID, USER_OPENID) is None
    assert ledger.reserve(GROUP_OPENID, USER_OPENID, 5) is None


def test_ledger_reserve_counts_per_message_id():
    ledger = PassiveReplyLedger()
    ledger.remember(GROUP_OPENID, USER_OPENID, RAW_MESSAGE_ID)

    slots = [ledger.reserve(GROUP_OPENID, USER_OPENID, 5) for _ in range(6)]

    assert [slot.msg_seq for slot in slots[:5]] == [1, 2, 3, 4, 5]
    assert [slot.used for slot in slots[:5]] == [1, 2, 3, 4, 5]
    assert slots[5] is None
    # 50 档：同一个 msg_id 还能继续用。
    assert ledger.reserve(GROUP_OPENID, USER_OPENID, 50).msg_seq == 6


@async_test
async def test_send_is_passive_and_increments_msg_seq(proxy, api):
    ev = make_event()

    await proxy.send(ev, 'hello')
    await proxy.send(ev, 'again')

    sends = api.sends()
    assert len(sends) == 2
    assert [p['msg_id'] for p in sends] == [RAW_MESSAGE_ID, RAW_MESSAGE_ID]
    assert [p['msg_seq'] for p in sends] == [1, 2]
    assert [p['group_openid'] for p in sends] == [GROUP_OPENID, GROUP_OPENID]


@async_test
async def test_passive_quota_defaults_to_five(proxy, api, caplog):
    ev = make_event()
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')

    for i in range(6):
        await proxy.send(ev, f'message {i}')

    assert len(api.sends()) == 5
    assert [p['msg_seq'] for p in api.sends()] == [1, 2, 3, 4, 5]
    assert any('主动消息' in rec.message or 'proactive' in rec.message.lower()
               for rec in caplog.records)


@async_test
async def test_admin_tier_allows_six_passive_replies(store, ledger):
    api = FakeApi(role='owner')
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api
    ev = make_event()

    for i in range(6):
        await proxy.send(ev, f'message {i}')

    assert len(api.sends()) == 6
    assert [p['msg_seq'] for p in api.sends()] == [1, 2, 3, 4, 5, 6]


@async_test
async def test_admin_group_whitelist_forces_fifty(store, ledger, monkeypatch):
    monkeypatch.setenv('HOSHINO_PASSIVE_ADMIN_GROUPS', str(GROUP_VUIN))
    api = FakeApi(role='member')
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api
    ev = make_event()

    for i in range(6):
        await proxy.send(ev, f'message {i}')

    assert len(api.sends()) == 6
    # 显式白名单不需要再问 bot 角色
    assert api.calls_to('get_group_bot_state') == []


@async_test
async def test_role_lookup_failure_falls_back_to_five(store, ledger, caplog):
    api = FakeApi(state_error=RuntimeError('get_group_bot_state unavailable'))
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')
    ev = make_event()

    for i in range(6):
        await proxy.send(ev, f'message {i}')

    assert len(api.sends()) == 5
    assert any('5' in rec.message and '降级' in rec.message
               for rec in caplog.records)


# --------------------------------------------------------------- 主动消息闸门


@async_test
async def test_proactive_disabled_warns_and_drops(proxy, api, caplog):
    ev = make_event()
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')

    for i in range(6):
        await proxy.send(ev, f'message {i}')

    assert len(api.sends()) == 5
    assert any('proactive' in rec.message.lower() or '主动消息' in rec.message
               for rec in caplog.records)


@async_test
async def test_proactive_enabled_sends_without_msg_id(store, ledger, monkeypatch):
    monkeypatch.setenv('HOSHINO_PROACTIVE_MSG', '1')
    api = FakeApi(role='member')
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api
    ev = make_event()

    for i in range(6):
        await proxy.send(ev, f'message {i}')

    sends = api.sends()
    assert len(sends) == 6
    last = sends[-1]
    assert last.get('msg_id') is None
    assert last.get('msg_seq') is None


@async_test
async def test_proactive_group_whitelist_allows_active_message(
        store, ledger, monkeypatch):
    monkeypatch.setenv('HOSHINO_PROACTIVE_GROUPS', GROUP_OPENID)
    api = FakeApi(role='member')
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api
    ev = make_event()

    for i in range(6):
        await proxy.send(ev, f'message {i}')

    assert len(api.sends()) == 6
    assert api.sends()[-1].get('msg_id') is None


@async_test
async def test_proactive_rate_limit_drops_excess(store, ledger, monkeypatch, caplog):
    monkeypatch.setenv('HOSHINO_PROACTIVE_MSG', '1')
    monkeypatch.setenv('HOSHINO_PROACTIVE_QPM', '1')
    api = FakeApi(role='member')
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')
    ev = make_event()

    for i in range(7):
        await proxy.send(ev, f'message {i}')

    # 5 条被动 + 1 条主动（qpm=1），第 7 条被限流丢弃
    assert len(api.sends()) == 6
    assert any('限流' in rec.message or 'rate' in rec.message.lower()
               for rec in caplog.records)


@async_test
async def test_proactive_send_checks_group_allow_switch(store, ledger, monkeypatch):
    monkeypatch.setenv('HOSHINO_PROACTIVE_MSG', '1')
    api = FakeApi(role='member', allow_proactive=True)
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api

    await proxy.send_group_msg(group_id=GROUP_VUIN, message='广播')

    # 主动消息必须逐群确认 allow_proactive_msg（不再只看 env）。
    assert len(api.calls_to('get_group_bot_state')) == 1
    assert len(api.sends()) == 1
    assert api.sends()[0].get('msg_id') is None


@async_test
async def test_proactive_group_switch_false_drops(store, ledger, monkeypatch, caplog):
    monkeypatch.setenv('HOSHINO_PROACTIVE_MSG', '1')
    api = FakeApi(allow_proactive=False)
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')

    await proxy.send_group_msg(group_id=GROUP_VUIN, message='广播')

    assert api.sends() == []
    assert any('allow_proactive_msg' in rec.message for rec in caplog.records)


@async_test
async def test_proactive_state_api_failure_falls_back_to_env(
        store, ledger, monkeypatch, caplog):
    monkeypatch.setenv('HOSHINO_PROACTIVE_MSG', '1')
    api = FakeApi(state_error=RuntimeError('get_group_bot_state unavailable'))
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')

    await proxy.send_group_msg(group_id=GROUP_VUIN, message='广播')

    # API 失败不能静默全丢：WARN + 按 env 放行。
    assert len(api.sends()) == 1
    assert any('回退' in rec.message and 'allow_proactive_msg' in rec.message
               for rec in caplog.records)


@async_test
async def test_proactive_group_switch_cache_avoids_repeated_api(
        store, ledger, monkeypatch):
    monkeypatch.setenv('HOSHINO_PROACTIVE_MSG', '1')
    api = FakeApi(allow_proactive=True)
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api

    await proxy.send_group_msg(group_id=GROUP_VUIN, message='广播 1')
    await proxy.send_group_msg(group_id=GROUP_VUIN, message='广播 2')

    assert len(api.sends()) == 2
    assert len(api.calls_to('get_group_bot_state')) == 1


@async_test
async def test_proactive_group_switch_cache_expires_after_ten_minutes():
    from hoshino.compat.bot import ProactiveGate

    now = [0.0]
    calls = []

    async def lookup(group_openid):
        calls.append(group_openid)
        return SimpleNamespace(allow_proactive_msg=True)

    gate = ProactiveGate(enabled=True, clock=lambda: now[0],
                         state_lookup=lookup)

    assert (await gate.check(group_openid=GROUP_OPENID))[0] is True
    now[0] = 599.0
    assert (await gate.check(group_openid=GROUP_OPENID))[0] is True
    assert len(calls) == 1

    now[0] = 601.0
    assert (await gate.check(group_openid=GROUP_OPENID))[0] is True
    assert len(calls) == 2


@async_test
async def test_stale_event_message_id_is_not_used_passively(store, ledger, api, caplog):
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')
    ev = make_event()
    ev['time'] = int(time.time()) - 400  # 6 分钟窗口之外

    await proxy.send(ev, '迟到的回复')

    assert api.sends() == []
    assert any('窗口' in rec.message for rec in caplog.records)


# ------------------------------------------------------------------ 消息拆分


@async_test
async def test_multiple_images_are_split_into_separate_messages(proxy, api):
    ev = make_event()
    message = Message([
        MessageSegment.image(IMAGE_URL_1),
        MessageSegment.image(IMAGE_URL_2),
    ])

    await proxy.send(ev, message)

    sends = api.sends()
    assert len(sends) == 2
    first_images = sends[0]['message']['image']
    second_images = sends[1]['message']['image']
    assert len(first_images) == 1 and len(second_images) == 1
    assert first_images[0].data['url'] == IMAGE_URL_1
    assert second_images[0].data['url'] == IMAGE_URL_2
    assert [p['msg_seq'] for p in sends] == [1, 2]


@async_test
async def test_text_and_image_stay_in_one_message(proxy, api):
    ev = make_event()
    message = Message([MessageSegment.text('看图'), MessageSegment.image(IMAGE_URL_1)])

    await proxy.send(ev, message)

    sends = api.sends()
    assert len(sends) == 1
    adapter_message = sends[0]['message']
    assert len(adapter_message['image']) == 1
    assert '看图' in str(adapter_message)


@async_test
async def test_two_images_with_text_becomes_two_messages(proxy, api):
    ev = make_event()
    message = Message([
        MessageSegment.text('两张图'),
        MessageSegment.image(IMAGE_URL_1),
        MessageSegment.image(IMAGE_URL_2),
    ])

    await proxy.send(ev, message)

    sends = api.sends()
    assert len(sends) == 2
    first = sends[0]['message']
    second = sends[1]['message']
    assert '两张图' in str(first) and len(first['image']) == 1
    assert len(second['image']) == 1
    assert not second['text']


@async_test
async def test_long_text_is_chunked(proxy, api):
    ev = make_event()
    text = '字' * 3000

    await proxy.send(ev, text)

    sends = api.sends()
    assert len(sends) >= 2
    chunk_texts = [str(p['message']) for p in sends]
    assert all(len(chunk) <= 1500 for chunk in chunk_texts)
    assert ''.join(chunk_texts) == text


@async_test
async def test_long_text_chunks_count_against_quota(proxy, api, caplog):
    ev = make_event()
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')

    # 5 条配额：4 片发完后只剩 1 条，剩下的分片应转主动/丢弃
    await proxy.send(ev, '字' * 9000)

    assert len(api.sends()) == 5


@async_test
async def test_multiple_images_count_against_quota(proxy, api, caplog):
    ev = make_event()
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')

    images = [MessageSegment.image(f'https://example.invalid/{i}.png')
              for i in range(6)]
    await proxy.send(ev, Message(images))

    assert len(api.sends()) == 5


# ------------------------------------------------------------------ at_sender


def markdown_text(params):
    segments = params['message']['markdown']
    assert len(segments) == 1, segments
    return segments[0].data['markdown'].content


@async_test
async def test_at_sender_uses_real_markdown_mention_in_group(proxy, api):
    ev = make_event(nickname='测试员')

    await proxy.send(ev, '查卡', at_sender=True)

    params = api.sends()[0]
    assert not params['message']['mention_user'], (
        '旧 <@openid> 文本协议已弃用，必须走 Markdown 的 qqbot-at-user')
    assert markdown_text(params) == f'<qqbot-at-user id="{USER_OPENID}" /> 查卡'


@async_test
async def test_at_sender_with_image_falls_back_to_nickname(proxy, api):
    ev = make_event(nickname='测试员')
    message = Message([MessageSegment.text('结果'),
                       MessageSegment.image(IMAGE_URL_1)])

    await proxy.send(ev, message, at_sender=True)

    params = api.sends()[0]
    assert not params['message']['markdown']
    assert not params['message']['mention_user']
    assert str(params['message']).startswith('测试员 结果')


@async_test
async def test_at_sender_in_private_falls_back_to_nickname(proxy, api):
    ev = make_event(message_type='private', nickname='小明')

    await proxy.send(ev, '查卡', at_sender=True)

    sends = api.private_sends()
    assert len(sends) == 1
    adapter_message = sends[0]['message']
    assert not adapter_message['mention_user']
    assert not adapter_message['markdown']
    assert str(adapter_message).startswith('小明')


@async_test
async def test_at_sender_without_openid_falls_back_to_nickname(ledger, api, caplog):
    store = FakeStore(mapping={USER_VUIN: None})
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')
    ev = make_event(nickname='测试员')

    await proxy.send(ev, '查卡', at_sender=True)

    adapter_message = api.sends()[0]['message']
    assert not adapter_message['mention_user']
    assert str(adapter_message) == '测试员 查卡'
    assert USER_OPENID not in str(adapter_message)


@async_test
async def test_at_sender_without_openid_or_nickname_sends_plain_text(
        ledger, api, caplog):
    store = FakeStore(mapping={USER_VUIN: None})
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')
    ev = make_event(nickname='')

    await proxy.send(ev, '查卡', at_sender=True)

    adapter_message = api.sends()[0]['message']
    assert not adapter_message['mention_user']
    assert str(adapter_message) == '查卡'
    assert caplog.records


@async_test
async def test_outbound_at_segment_becomes_markdown_mention(proxy, api):
    ev = make_event()
    message = Message([MessageSegment.at(OTHER_VUIN), MessageSegment.text(' 你好')])

    await proxy.send(ev, message)

    params = api.sends()[0]
    assert not params['message']['mention_user']
    assert markdown_text(params) == \
        f'<qqbot-at-user id="{OTHER_OPENID}" /> 你好'


@async_test
async def test_outbound_at_with_image_is_dropped_with_warning(proxy, api, caplog):
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')
    ev = make_event()
    message = Message([MessageSegment.at(OTHER_VUIN),
                       MessageSegment.text('看图'),
                       MessageSegment.image(IMAGE_URL_1)])

    await proxy.send(ev, message)

    params = api.sends()[0]
    assert not params['message']['markdown']
    assert not params['message']['mention_user']
    assert OTHER_OPENID not in str(params['message'])
    assert any('at 段' in rec.message for rec in caplog.records)


@async_test
async def test_outbound_at_unknown_vuin_is_dropped(proxy, api, caplog):
    caplog.set_level(logging.WARNING, logger='hoshino.compat.bot')
    ev = make_event()
    message = Message([MessageSegment.at(999999), MessageSegment.text(' 你好')])

    await proxy.send(ev, message)

    adapter_message = api.sends()[0]['message']
    assert not adapter_message['mention_user']
    assert not adapter_message['markdown']
    assert str(adapter_message) == ' 你好'
    assert any('999999' in rec.message for rec in caplog.records)


@async_test
async def test_outbound_at_all_degrades_to_plain_text(proxy, api):
    ev = make_event()
    message = Message([MessageSegment.at('all'), MessageSegment.text(' 通知')])

    await proxy.send(ev, message)

    adapter_message = api.sends()[0]['message']
    assert not adapter_message['mention_everyone']
    assert str(adapter_message) == '@全体成员  通知'


@async_test
async def test_outbound_reply_id_is_mapped_to_raw_message_id(proxy, api):
    ev = make_event()
    message = Message([MessageSegment.reply(ev['message_id']), MessageSegment.text('hi')])

    await proxy.send(ev, message)

    adapter_message = api.sends()[0]['message']
    reference = adapter_message['reference'][0].data['reference']
    assert reference.message_id == RAW_MESSAGE_ID


# ---------------------------------------------------------- finish / silence


@async_test
async def test_finish_sends_then_raises_finished_exception(proxy, api):
    ev = make_event()

    with pytest.raises(FinishedException):
        await proxy.finish(ev, '到此为止', at_sender=True)

    assert len(api.sends()) == 1


@async_test
async def test_finish_without_message_does_not_send(proxy, api):
    ev = make_event()

    with pytest.raises(FinishedException):
        await proxy.finish(ev)

    assert api.sends() == []


@async_test
async def test_silence_suppresses_only_current_group(proxy, api, caplog):
    ev_a = make_event(group_id=GROUP_VUIN, raw_message_id=RAW_MESSAGE_ID)
    ev_b = make_event(group_id=OTHER_GROUP_VUIN, raw_message_id=OTHER_RAW_MESSAGE_ID)
    caplog.set_level(logging.INFO, logger='hoshino.compat.bot')

    await proxy.silence(ev_a, 60)
    await proxy.send(ev_a, '不该发出去')
    await proxy.send(ev_b, '别的群照常')

    sends = api.sends()
    assert len(sends) == 1
    assert sends[0]['group_openid'] == OTHER_GROUP_OPENID


@async_test
async def test_silence_skips_superuser(store, ledger, api, monkeypatch):
    import hoshino

    monkeypatch.setattr(hoshino.config, 'SUPERUSERS', {USER_VUIN})
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api
    ev = make_event()

    await proxy.silence(ev, 60)
    await proxy.send(ev, '超管照常')

    assert len(api.sends()) == 1


# --------------------------------------------------------------- 其余 API 名


@async_test
async def test_send_group_msg_uses_ledger_and_resolves_group_openid(proxy, api):
    ev = make_event()
    proxy.remember_event(ev)

    await proxy.send_group_msg(group_id=GROUP_VUIN, message='广播', self_id=SELF_ID)

    sends = api.sends()
    assert len(sends) == 1
    assert sends[0]['group_openid'] == GROUP_OPENID
    assert sends[0]['msg_id'] == RAW_MESSAGE_ID


@async_test
async def test_send_private_msg_resolves_user_openid(proxy, api):
    ev = make_event(message_type='private', raw_message_id=OTHER_RAW_MESSAGE_ID)
    proxy.remember_event(ev)

    await proxy.send_private_msg(user_id=USER_VUIN, message='私聊', self_id=SELF_ID)

    sends = api.private_sends()
    assert len(sends) == 1
    assert sends[0]['openid'] == USER_OPENID
    assert sends[0]['msg_id'] == OTHER_RAW_MESSAGE_ID


@async_test
async def test_send_msg_prefers_group_when_both_ids_given(proxy, api):
    ev = make_event()
    proxy.remember_event(ev)

    await proxy.send_msg(group_id=GROUP_VUIN, user_id=USER_VUIN, message='群发')

    assert len(api.sends()) == 1
    assert api.private_sends() == []


@async_test
async def test_get_group_info_returns_nb1_shape(proxy, api):
    info = await proxy.get_group_info(group_id=GROUP_VUIN, self_id=SELF_ID)

    assert info == {
        'group_id': GROUP_VUIN,
        'group_name': '测试群',
        'member_count': 42,
        'max_member_count': 42,
    }
    assert api.calls_to('get_group_info')[0]['group_id'] == GROUP_OPENID


@async_test
async def test_get_group_member_info_returns_nb1_shape(proxy, api):
    member = await proxy.get_group_member_info(
        group_id=GROUP_VUIN, user_id=USER_VUIN, self_id=SELF_ID)

    assert member['group_id'] == GROUP_VUIN
    assert member['user_id'] == USER_VUIN
    assert member['nickname'] == '小明'
    assert member['card'] == '小明'
    assert member['role'] == 'admin'
    assert api.calls_to('get_group_member')[0] == {
        'group_openid': GROUP_OPENID, 'member_openid': USER_OPENID}


@async_test
async def test_get_group_member_info_is_cached(store, ledger, api):
    proxy = BotProxy(store=store, ledger=ledger)
    proxy._call_api = api

    first = await proxy.get_group_member_info(
        group_id=GROUP_VUIN, user_id=USER_VUIN)
    second = await proxy.get_group_member_info(
        group_id=GROUP_VUIN, user_id=USER_VUIN)

    assert second == first
    assert len(api.calls_to('get_group_member')) == 1


@async_test
async def test_get_group_member_info_cache_expires_after_ten_minutes(
        store, ledger, api):
    now = [0.0]
    proxy = BotProxy(store=store, ledger=ledger, clock=lambda: now[0])
    proxy._call_api = api

    await proxy.get_group_member_info(group_id=GROUP_VUIN, user_id=USER_VUIN)
    now[0] = 599.0
    await proxy.get_group_member_info(group_id=GROUP_VUIN, user_id=USER_VUIN)
    assert len(api.calls_to('get_group_member')) == 1

    now[0] = 601.0
    await proxy.get_group_member_info(group_id=GROUP_VUIN, user_id=USER_VUIN)
    assert len(api.calls_to('get_group_member')) == 2


@async_test
async def test_get_group_member_info_is_rate_limited(store, ledger, api):
    now = [0.0]
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    proxy = BotProxy(store=store, ledger=ledger, member_qpm=2,
                     clock=lambda: now[0])
    proxy._sleep = fake_sleep
    proxy._call_api = api

    await proxy.get_group_member_info(group_id=GROUP_VUIN, user_id=USER_VUIN)
    await proxy.get_group_member_info(group_id=GROUP_VUIN, user_id=OTHER_VUIN)
    await proxy.get_group_member_info(
        group_id=GROUP_VUIN, user_id='aaaabbbbccccddddeeeeffff00001111')

    # 第 3 个不同成员触发 2 qpm 限速：等满 60 秒窗口，而不是直接丢弃/报错。
    assert waits == [60.0]
    assert len(api.calls_to('get_group_member')) == 3


@async_test
async def test_delete_msg_resolves_target_from_ledger(proxy, api):
    ev = make_event()
    await proxy.send(ev, '先发一条')

    await proxy.delete_msg(message_id=ev['message_id'], self_id=SELF_ID)

    calls = api.calls_to('delete_group_message')
    assert len(calls) == 1
    assert calls[0] == {'group_openid': GROUP_OPENID,
                        'message_id': RAW_MESSAGE_ID}


@async_test
async def test_get_self_ids_delegates(proxy, monkeypatch):
    import hoshino

    monkeypatch.setattr(hoshino, 'get_self_ids', lambda: ['4011264549'])
    assert proxy.get_self_ids() == ['4011264549']


@async_test
async def test_set_group_ban_maps_to_openid_and_mute(proxy, api):
    await proxy.set_group_ban(
        group_id=GROUP_VUIN, user_id=USER_VUIN, duration=60, self_id=SELF_ID)

    calls = api.calls_to('set_group_members_mute')
    assert len(calls) == 1
    assert calls[0]['group_id'] == GROUP_OPENID
    member = calls[0]['members'][0]
    assert member.member_openid == USER_OPENID
    assert member.op == 'add'
    assert member.mute_expire_at is not None


@async_test
async def test_set_group_ban_with_zero_duration_unmutes(proxy, api):
    await proxy.set_group_ban(
        group_id=GROUP_VUIN, user_id=USER_VUIN, duration=0)

    member = api.calls_to('set_group_members_mute')[0]['members'][0]
    assert member.op == 'del'
