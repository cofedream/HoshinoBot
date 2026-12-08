"""``DISABLED_SERVICES``：配置层硬关闭服务。

与分群开关的区别是本文件的核心断言：
- job 根本不注册（不是靠 ``broadcast`` 空转）；
- ``check_enabled`` 恒 False，消息/命令不会触发；
- ``set_enable`` 被拒绝且**不落盘** ``~/.hoshino/service_config/``；
- 未列出的服务行为完全不变（开关是 opt-in，不影响现有部署）。
"""

import asyncio
import functools

import pytest

import hoshino
from hoshino import service
from hoshino.compat.scheduler import scheduler

GROUP_VUIN = 800001


def async_test(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return asyncio.run(func(*args, **kwargs))

    return wrapper


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    """清服务注册表与本文件造的 job，避免与其它用例互相污染。"""
    service._loaded_services.clear()
    yield
    for job in list(scheduler.get_jobs()):
        if job.func.__name__.startswith('probe_'):
            scheduler.remove_job(job.id)
    service._loaded_services.clear()


def _job_names():
    return {job.func.__name__ for job in scheduler.get_jobs()}


def test_disabled_service_skips_job_and_rejects_enable(monkeypatch,
                                                       tmp_path):
    monkeypatch.setattr(hoshino.config, 'DISABLED_SERVICES',
                        {'probe-disabled'}, raising=False)
    monkeypatch.setattr(service, '_service_config_dir',
                        str(tmp_path / 'service_config') + '/')
    sv = service.Service('probe-disabled')

    @sv.scheduled_job('cron', hour='4')
    async def probe_disabled_job():
        raise AssertionError('硬关闭的服务不该被调度')

    assert sv.disabled_by_config is True
    assert 'probe_disabled_job' not in _job_names()
    assert sv.check_enabled(GROUP_VUIN) is False
    # 群管理员「启用」被拒，且没有写配置文件（否则下次启动会被 json 覆盖）
    assert sv.set_enable(GROUP_VUIN) is False
    assert not (tmp_path / 'service_config' / 'probe-disabled.json').exists()
    # 帮助面板/服务列表里也看不到
    assert sv.visible is False


def test_undeclared_service_keeps_normal_behaviour(monkeypatch, tmp_path):
    monkeypatch.setattr(hoshino.config, 'DISABLED_SERVICES', set(),
                        raising=False)
    config_dir = tmp_path / 'service_config'
    config_dir.mkdir()
    monkeypatch.setattr(service, '_service_config_dir', str(config_dir) + '/')
    sv = service.Service('probe-normal')

    @sv.scheduled_job('cron', hour='4')
    async def probe_normal_job():
        return None

    assert sv.disabled_by_config is False
    assert 'probe_normal_job' in _job_names()
    assert sv.set_enable(GROUP_VUIN) is True
    assert sv.check_enabled(GROUP_VUIN) is True


def test_config_default_is_empty_set():
    """``config_bridge.DEFAULTS`` 提供空集合，旧实例配置不写这个键也能启动。"""
    from hoshino import config_bridge

    assert config_bridge.DEFAULTS['DISABLED_SERVICES'] == set()
