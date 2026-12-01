"""ticket 08：APScheduler 包装（注册 / 触发 / 取消）与 Service.scheduled_job。"""

import asyncio
import functools
from datetime import timedelta

from hoshino import service
from hoshino.compat.scheduler import HoshinoScheduler


def async_test(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return asyncio.run(func(*args, **kwargs))

    return wrapper


@async_test
async def test_one_minute_job_registers_triggers_and_cancels():
    scheduler = HoshinoScheduler()
    scheduler.start()
    hits = []

    @scheduler.scheduled_job('interval', minutes=1)
    async def job():
        hits.append(1)

    jobs = scheduler.get_jobs()
    assert len(jobs) == 1
    assert jobs[0].trigger.interval == timedelta(minutes=1)

    # 不真的等 1 分钟：直接执行 APScheduler 保存的函数，验证包装器可运行。
    await jobs[0].func()
    assert hits == [1]

    jobs[0].remove()
    assert scheduler.get_jobs() == []
    scheduler.shutdown(wait=False)


@async_test
async def test_interval_job_actually_fires_and_cancel_stops_it():
    scheduler = HoshinoScheduler()
    scheduler.start()
    hits = []

    @scheduler.scheduled_job('interval', seconds=0.05)
    async def job():
        hits.append(1)

    await asyncio.sleep(0.18)
    assert len(hits) >= 2

    job = scheduler.get_jobs()[0]
    job.remove()
    after_remove = len(hits)
    await asyncio.sleep(0.12)
    assert len(hits) == after_remove
    scheduler.shutdown(wait=False)


@async_test
async def test_service_scheduled_job_delegates_to_global_scheduler():
    service._loaded_services.clear()
    sv = service.Service('scheduler-service')
    ran = []

    @sv.scheduled_job('interval', minutes=1)
    async def job():
        ran.append(1)

    scheduled = getattr(job, '__scheduler_job__')
    try:
        assert scheduled in service.scheduler.get_jobs()
        await scheduled.func()
        assert ran == [1]
    finally:
        scheduled.remove()
        service._loaded_services.clear()
