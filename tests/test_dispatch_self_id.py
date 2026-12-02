"""review/e2e 修复：adapter-qq 事件没有 ``self_id`` 字段，分发必须从 bot 补。

不补的话，``from_adapter_event`` 会对每条事件抛“无法确定 self_id”，
表现为 bot 在线但所有命令无响应。
"""

import asyncio

import hoshino.msghandler as mh
from hoshino import config


class FakeAdapterBot:
    self_id = '1905723448'


def test_dispatch_adapter_passes_bot_self_id(monkeypatch):
    captured = {}

    def fake_from_adapter_event(event, **kwargs):
        captured.update(kwargs)
        return None

    monkeypatch.setattr(mh, 'from_adapter_event', fake_from_adapter_event)
    monkeypatch.setattr(config, 'SELF_ID', None)

    asyncio.run(mh._dispatch_adapter(FakeAdapterBot(), object(), None))
    assert captured['self_id'] == 1905723448


def test_dispatch_adapter_prefers_configured_self_id(monkeypatch):
    captured = {}

    def fake_from_adapter_event(event, **kwargs):
        captured.update(kwargs)
        return None

    monkeypatch.setattr(mh, 'from_adapter_event', fake_from_adapter_event)
    monkeypatch.setattr(config, 'SELF_ID', 4011264549)

    asyncio.run(mh._dispatch_adapter(FakeAdapterBot(), object(), None))
    assert captured['self_id'] == 4011264549
