"""ticket 08：broadcast 只发群注册表 + 07 主动消息闸门。"""

import asyncio
import functools
from types import SimpleNamespace

import pytest

import hoshino
from hoshino import service
from hoshino.compat.bot import BotProxy

GROUP_VUIN = 800001
GROUP_OPENID = '99990000AAAABBBBCCCCDDDDEEEEFFFF'
USER_VUIN = 700002


def async_test(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return asyncio.run(func(*args, **kwargs))

    return wrapper


class FakeStore:
    def vuin_to_openid(self, vuin):
        return {GROUP_VUIN: GROUP_OPENID}.get(int(vuin))


class FakeApi:
    def __init__(self):
        self.calls = []

    async def __call__(self, api, **params):
        self.calls.append((api, params))
        return {'ok': True}

    def sends(self):
        return [params for api, params in self.calls if api == 'send_to_group']


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    service._loaded_services.clear()
    for name in ('HOSHINO_PROACTIVE_MSG', 'HOSHINO_PROACTIVE_GROUPS',
                 'HOSHINO_PROACTIVE_QPM',
                 'HOSHINO_PROACTIVE_DAILY_PER_GROUP',
                 'HOSHINO_PASSIVE_ADMIN_GROUPS'):
        monkeypatch.delenv(name, raising=False)
    yield
    service._loaded_services.clear()


@async_test
async def test_get_enable_groups_only_reads_registry(monkeypatch):
    sv = service.Service('broadcast-registry')
    monkeypatch.setattr(service, '_registered_group_ids', lambda: [GROUP_VUIN])
    monkeypatch.setattr(hoshino, 'get_self_ids', lambda *a, **k: [])

    assert await sv.get_enable_groups() == {GROUP_VUIN: []}


@async_test
async def test_broadcast_skips_unregistered_group(monkeypatch):
    sv = service.Service('broadcast-skip')
    api = FakeApi()
    proxy = BotProxy(store=FakeStore())
    proxy._call_api = api
    monkeypatch.setattr(service, '_registered_group_ids', lambda: [GROUP_VUIN])
    monkeypatch.setattr(hoshino, 'get_bot', lambda *a, **k: proxy)

    await sv.broadcast('hello', 'T', interval_time=0)
    assert api.sends() == []  # 主动消息闸门未开启，07 丢弃并记 WARN

    monkeypatch.setenv('HOSHINO_PROACTIVE_MSG', 'true')
    await sv.broadcast('hello', 'T', interval_time=0)
    sends = api.sends()
    assert len(sends) == 1
    assert sends[0]['group_openid'] == GROUP_OPENID
    assert str(sends[0]['message']) == 'hello'


@async_test
async def test_broadcast_sends_to_each_registered_group_once(monkeypatch):
    sv = service.Service('broadcast-count')
    api = FakeApi()
    proxy = BotProxy(store=FakeStore())
    proxy._call_api = api
    monkeypatch.setattr(service, '_registered_group_ids', lambda: [GROUP_VUIN])
    monkeypatch.setattr(hoshino, 'get_bot', lambda *a, **k: proxy)
    monkeypatch.setenv('HOSHINO_PROACTIVE_MSG', 'true')

    await sv.broadcast(('a', 'b'), 'T', interval_time=0)
    assert len(api.sends()) == 2


@async_test
async def test_broadcast_without_registry_logs_and_returns(monkeypatch):
    sv = service.Service('broadcast-empty')
    monkeypatch.setattr(service, '_registered_group_ids', lambda: [])
    called = []
    monkeypatch.setattr(
        hoshino, 'get_bot',
        lambda *a, **k: called.append(1) or SimpleNamespace())
    await sv.broadcast('hello', 'T', interval_time=0)
    assert called == []
