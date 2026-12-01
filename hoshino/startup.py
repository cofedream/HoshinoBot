"""kanna 启动序列与关闭顺序（ticket 17）。

**启动**：插件用 nb1 形状的 ``@nonebot.on_startup``（compat 层映射到
:func:`hoshino.service.on_startup`）注册启动钩子。执行顺序 = 注册顺序 =
kanna 模块的 import 顺序，本模块按这个顺序逐步执行，并给每一步打
``startup [i/n] 模块.函数`` 的 INFO 日志：

- 失败时 ERROR 指向**具体哪一步**，后续步骤不再执行，并抛 :class:`StartupError`
  （宁可启动失败，也不让 bot 带着“命令在、数据不在”的半初始化状态服务）；
- 重复调用是幂等的：第二次只记 INFO，不重复执行钩子（重复执行会多起两个
  ``task_loop`` 与重复的 cron 任务）；
- 全部完成后，如果 kanna 已加载，打一行 ``kanna ready`` 供切流 checklist 判断。

**关闭**：nb2 的 shutdown 钩子按注册的**倒序**执行。``hoshino.init`` 在本模块
注册 ``shutdown`` 时，adapter-qq 的 ``shutdown``（取消 WS 任务）已经先注册，
因此本函数先跑：停 APScheduler → 取消启动期间创建的后台任务 → 释放 kanna 的
SQLite 引擎，之后 adapter 才断 WS。WebUI 在 kanna HEAD（``58a7dfb``）已被移除，
关闭序列里没有 web server 可停。
"""

from __future__ import annotations

import asyncio
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from hoshino import log
from hoshino.compat.scheduler import scheduler

__all__ = [
    'StartupError',
    'StartupReport',
    'StartupStep',
    'list_steps',
    'last_report',
    'run_startups',
    'shutdown',
]

logger = log.new_logger('hoshino.startup')

#: kanna 的包前缀：日志里省掉 ``hoshino.modules.`` 便于和模块文件名对齐。
_PACKAGE_PREFIX = 'hoshino.modules.'
_KANNA_PACKAGE = 'hoshino.modules.kanna_connection_redive_2'


@dataclass(frozen=True)
class StartupStep:
    """一个启动钩子。``index`` 是注册顺序（0 起）。"""

    index: int
    name: str
    func: Callable


@dataclass
class StartupReport:
    """一次 :func:`run_startups` 的结果，供测试与启动日志诊断。"""

    steps: List[str] = field(default_factory=list)
    completed: List[str] = field(default_factory=list)
    failed_step: Optional[str] = None
    error: Optional[str] = None
    skipped: bool = False
    duration: float = 0.0
    background_tasks: int = 0
    kanna_ready: bool = False


class StartupError(RuntimeError):
    """启动在某一具体步骤失败；后续步骤未执行。"""

    def __init__(self, step: StartupStep, total: int, error: str):
        remaining = total - step.index - 1
        self.step = step
        self.remaining = remaining
        super().__init__(
            f'startup [{step.index + 1}/{total}] {step.name} 失败，'
            f'后续 {remaining} 步未执行：{error}')


_last_report: Optional[StartupReport] = None
_startup_tasks: set = set()


def _step_name(func: Callable) -> str:
    module = getattr(func, '__module__', '') or '?'
    if module.startswith(_PACKAGE_PREFIX):
        module = module[len(_PACKAGE_PREFIX):]
    return f'{module}.{getattr(func, "__name__", repr(func))}'


def list_steps() -> List[StartupStep]:
    """按注册顺序返回当前所有启动钩子。"""
    from hoshino import service

    steps = []
    for index, (_service, func) in enumerate(service.get_startup_funcs()):
        steps.append(StartupStep(index=index, name=_step_name(func), func=func))
    return steps


def last_report() -> Optional[StartupReport]:
    """最近一次启动结果（启动后诊断用）。"""
    return _last_report


def _kanna_loaded() -> bool:
    from hoshino import plugin_loader

    result = plugin_loader.last_result()
    if result is not None and any(
            'kanna_connection_redive_2' in name for name in result.loaded):
        return True
    return any(name.startswith(_KANNA_PACKAGE) for name in sys.modules)


async def run_startups() -> StartupReport:
    """按注册顺序执行全部启动钩子；幂等。"""
    global _last_report

    if _last_report is not None:
        logger.info(
            f'startup 已执行过（{len(_last_report.completed)}/{len(_last_report.steps)} 步），'
            '跳过重复执行')
        report = StartupReport(
            steps=list(_last_report.steps),
            completed=list(_last_report.completed),
            failed_step=_last_report.failed_step,
            error=_last_report.error,
            skipped=True,
            duration=_last_report.duration,
            background_tasks=_last_report.background_tasks,
            kanna_ready=_last_report.kanna_ready,
        )
        return report

    steps = list_steps()
    report = StartupReport(steps=[step.name for step in steps])
    total = len(steps)
    started_at = time.monotonic()
    if not steps:
        logger.info('startup: 没有注册启动钩子')
    else:
        logger.info(
            f'startup: 共 {total} 步（按注册顺序）：'
            + ' -> '.join(f'{i + 1}) {step.name}'
                          for i, step in enumerate(steps)))

    before = asyncio.all_tasks()
    current = asyncio.current_task()
    try:
        for step in steps:
            logger.info(f'startup [{step.index + 1}/{total}] {step.name} ...')
            step_started_at = time.monotonic()
            try:
                await step.func()
            except Exception as exc:
                error = f'{type(exc).__name__}: {exc}'
                report.failed_step = step.name
                report.error = error
                report.duration = time.monotonic() - started_at
                logger.error(
                    f'startup [{step.index + 1}/{total}] {step.name} 失败，'
                    f'后续 {total - step.index - 1} 步未执行：{error}')
                logger.exception(exc)
                _last_report = report
                raise StartupError(step, total, error) from exc
            report.completed.append(step.name)
            logger.info(
                f'startup [{step.index + 1}/{total}] {step.name} 完成 '
                f'({time.monotonic() - step_started_at:.3f}s)')
    finally:
        # 失败时也要登记已经起好的后台任务，shutdown 才收得干净。
        for task in asyncio.all_tasks() - before - {current}:
            if not task.done():
                _startup_tasks.add(task)
                task.add_done_callback(_startup_tasks.discard)
        report.background_tasks = len(_startup_tasks)

    report.duration = time.monotonic() - started_at
    report.kanna_ready = _kanna_loaded()
    _last_report = report

    if report.kanna_ready:
        logger.info(
            f'kanna ready: startup {len(report.completed)}/{total} 步完成，'
            f'后台任务 {report.background_tasks} 个，{report.duration:.3f}s')
    else:
        logger.info(
            f'startup ready: {len(report.completed)}/{total} 步完成，'
            f'{report.duration:.3f}s')
    return report


async def shutdown() -> None:
    """关闭序列：先停定时任务与后台任务，再释放 DB；WS 由 adapter 之后断开。"""
    logger.info('shutdown: 停止定时任务与启动期间的后台任务（先于 WS 断开）')

    # 1. 定时任务：先停，避免关闭过程中再触发 cron。
    try:
        scheduler.shutdown(wait=False)
    except Exception as exc:
        logger.error(f'shutdown: 停止调度器失败：{type(exc).__name__}: {exc}')
        logger.exception(exc)

    # 2. kanna 启动时 create_task 出来的后台循环（两个 pool 的 task_loop、
    #    重启补播、apiclient 的统计重置）。
    tasks = [task for task in _startup_tasks if not task.done()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _startup_tasks.clear()
    logger.info(f'shutdown: 已取消 {len(tasks)} 个后台任务')

    # 3. 释放 SQLite 连接，避免同进程/快速重启残留文件锁。
    if _kanna_loaded():
        try:
            from hoshino.modules.kanna_connection_redive_2.database import dal as kdal

            await kdal.pcr_sqla.engine.dispose()
            logger.info('shutdown: kanna SQLite 连接已释放')
        except Exception as exc:
            logger.error(
                f'shutdown: 释放 kanna SQLite 连接失败：'
                f'{type(exc).__name__}: {exc}')
            logger.exception(exc)

    logger.info('shutdown 完成')
