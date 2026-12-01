"""HoshinoBot on NoneBot2 —— 启动骨架（ticket 04）。

本票只负责把 nb2 跑起来：driver、adapter-qq、配置桥、日志、`self_id`。
OneBot 兼容层（事件 / 消息 / Bot 代理 / Service）在 05–09 接入，因此这里
不加载任何插件，也不模拟 nb1 的 `aiocqhttp` 事件对象。
"""

import os
from typing import Iterable

import nonebot

from . import log, config

__all__ = ['init', 'get_bot', 'get_self_ids', 'logger']

logger = log.new_logger('hoshino', config.DEBUG)

_driver = None
_bot = None


def init(*, driver: str | None = None, **kwargs):
    """初始化 nb2 driver 与 adapter-qq，返回 driver。

    离线测试用 `hoshino.init(driver='~httpx+~websockets')`（adapter-qq 要求
    HTTP + WebSocket client 驱动，`~none` 会被拒绝）；生产 driver 由 `.env`
    的 `DRIVER`（或 `HOSHINO_DRIVER` 环境变量）决定。
    """
    global _driver
    if _driver is not None:
        raise RuntimeError('hoshino.init() 只能调用一次')

    if driver is None:
        driver = os.environ.get('HOSHINO_DRIVER')
    if driver is not None:
        kwargs['driver'] = driver

    nonebot.init(**kwargs)
    driver_obj = nonebot.get_driver()

    from nonebot.adapters.qq import Adapter

    driver_obj.register_adapter(Adapter)

    @driver_obj.on_bot_connect
    async def _remember_bot(bot):
        global _bot
        _bot = bot
        logger.info(f'bot connected: self_id={bot.self_id}')

    # Hoshino User Data
    os.makedirs(os.path.expanduser('~/.hoshino'), exist_ok=True)

    _driver = driver_obj
    logger.info(f'nb2 initialized: driver={type(driver_obj).__name__}')
    return driver_obj


def get_bot(self_id=None):
    """返回当前 nb2 bot 引用（05–09 会在这之上包 Bot 代理）。"""
    if self_id is not None:
        bot = nonebot.get_bots().get(str(self_id))
        if bot is None:
            raise ValueError(f'bot {self_id} is not connected')
        return bot
    if _bot is not None:
        return _bot
    bots = nonebot.get_bots()
    if not bots:
        raise ValueError('HoshinoBot has not been initialized (no bot connected)')
    if config.SELF_ID is not None and str(config.SELF_ID) in bots:
        return bots[str(config.SELF_ID)]
    return next(iter(bots.values()))


def get_self_ids() -> Iterable[str]:
    """兼容层上报的 self_id：配置了 `HOSHINO_SELF_ID` 就用它，否则用 adapter 上报值。"""
    if config.SELF_ID is not None:
        return [str(config.SELF_ID)]
    return [str(bot.self_id) for bot in nonebot.get_bots().values()]
