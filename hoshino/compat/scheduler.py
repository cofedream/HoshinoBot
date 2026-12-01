"""APScheduler 包装（ticket 08）。

nb1 的 ``nonebot.scheduler`` 是 APScheduler，插件通过
``@sv.scheduled_job('cron', hour=5, jitter=300)`` 注册任务。nb2 的
``nonebot-plugin-apscheduler`` 没有安装/启用，因此这里直接用 APScheduler 的
``AsyncIOScheduler`` 实现同形 API：

- ``scheduled_job(*trigger_args, **trigger_kwargs)`` 装饰器；
- ``add_job`` / ``get_jobs`` / ``get_job`` / ``remove_job``；
- ``start`` / ``shutdown``。

调度器在首次访问时才创建，并在 nb2 driver 的 startup 钩子里于**运行中的
事件循环**内 ``start()``（``hoshino.init`` 注册），避免绑定到错误的 loop。
"""

from __future__ import annotations

import functools
from typing import Any, Optional

import pytz

from hoshino import log

__all__ = ['HoshinoScheduler', 'scheduler']

logger = log.new_logger('hoshino.scheduler')

DEFAULT_TIMEZONE = pytz.timezone('Asia/Shanghai')


class HoshinoScheduler:
    """nb1 ``nonebot.scheduler`` 的同形门面。"""

    def __init__(self, scheduler: Optional[Any] = None):
        self._scheduler = scheduler
        self._started = False

    # ------------------------------------------------------------ 生命周期

    @property
    def scheduler(self):
        if self._scheduler is None:
            from apscheduler.schedulers.asyncio import AsyncIOScheduler

            self._scheduler = AsyncIOScheduler(
                timezone=DEFAULT_TIMEZONE,
                job_defaults={'coalesce': True, 'misfire_grace_time': 60},
            )
        return self._scheduler

    @property
    def running(self) -> bool:
        try:
            return bool(self.scheduler.running)
        except Exception:
            return False

    def start(self):
        """在运行中的事件循环里启动调度器（可重复调用）。"""
        if self._started or self.running:
            self._started = True
            return self.scheduler
        self.scheduler.start()
        self._started = True
        logger.info('scheduler started')
        return self.scheduler

    def shutdown(self, wait: bool = True):
        if self.running:
            self.scheduler.shutdown(wait=wait)
            logger.info('scheduler shutdown')
        self._started = False

    # ------------------------------------------------------------ 注册任务

    def scheduled_job(self, *args, **kwargs):
        """同 nb1 ``nonebot.scheduler.scheduled_job`` 的装饰器。"""
        kwargs.setdefault('timezone', DEFAULT_TIMEZONE)
        kwargs.setdefault('misfire_grace_time', 60)
        kwargs.setdefault('coalesce', True)

        def deco(func):
            @functools.wraps(func)
            async def wrapper():
                logger.info(f'Scheduled job {func.__name__} start.')
                try:
                    ret = await func()
                except Exception as exc:
                    logger.error(
                        f'{type(exc)} occured when doing scheduled job '
                        f'{func.__name__}.')
                    logger.exception(exc)
                    return None
                logger.info(f'Scheduled job {func.__name__} completed.')
                return ret

            job = self.scheduler.add_job(wrapper, *args, **kwargs)
            logger.debug(
                f'Scheduled job {func.__name__} registered: id={job.id}')
            wrapper.__scheduler_job__ = job  # type: ignore[attr-defined]
            return wrapper

        return deco

    # ------------------------------------------------------------ 查询/取消

    def add_job(self, func, *args, **kwargs):
        return self.scheduler.add_job(func, *args, **kwargs)

    def get_jobs(self, *args, **kwargs):
        return self.scheduler.get_jobs(*args, **kwargs)

    def get_job(self, job_id, jobstore=None):
        return self.scheduler.get_job(job_id, jobstore=jobstore)

    def remove_job(self, job_id, jobstore=None):
        return self.scheduler.remove_job(job_id, jobstore=jobstore)

    def __getattr__(self, item):
        # 少量插件会直接用 ``nonebot.scheduler`` 的其它 APScheduler API。
        if item.startswith('_'):
            raise AttributeError(item)
        return getattr(self.scheduler, item)


#: 进程级调度器；由 ``hoshino.init`` 在 driver startup 时启动。
scheduler = HoshinoScheduler()
