"""HoshinoBot on NoneBot2 —— 入口与 nb1 门面（ticket 04 / 07 / 08）。

ticket 04 负责把 nb2 跑起来（driver、adapter-qq、配置桥、日志、``self_id``）；
ticket 07 增加 Bot 代理；ticket 08 把 ``hoshino.get_bot()`` 接到 Bot 代理上，
并导出插件使用的 ``Service`` / ``sucmd`` / ``message_preprocessor`` /
``HoshinoBot`` / ``CanceledException``。

``get_bot()`` 返回 :class:`HoshinoBot`（``BotProxy`` 的子类）。Bot 代理内部需要
真实 adapter bot 时调用 ``get_adapter_bot()``；``HoshinoBot.call_api`` 覆盖了
``_adapter_bot -> hoshino.get_bot -> proxy`` 的递归点，仍把 API 调用落到 adapter。
"""

import os
from typing import Iterable

import nonebot

from . import log, config

__all__ = [
    'CanceledException',
    'FinishedException',
    'HoshinoBot',
    'Service',
    'get_adapter_bot',
    'get_bot',
    'get_self_ids',
    'init',
    'logger',
    'message_preprocessor',
    'scheduler',
    'sucmd',
]

logger = log.new_logger('hoshino', config.DEBUG)

_driver = None
_bot = None
_bot_proxy = None

from .compat.bot import BotProxy


class HoshinoBot(BotProxy):
    """对插件暴露的 nb1 形状 bot；实际 API 调用落到 adapter-qq 的 bot。"""

    async def call_api(self, api: str, **params):
        adapter_bot = get_adapter_bot(params.pop('self_id', None))
        return await adapter_bot.call_api(api, **params)


def get_adapter_bot(self_id=None):
    """返回 nb2 adapter 的真实 bot 实例（Bot 代理的 ``_adapter_bot`` 用到）。"""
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


def get_bot(self_id=None):
    """返回 nb1 形状的 :class:`HoshinoBot`。

    未连接任何 bot 时抛 ``ValueError``（与 ticket 04 的行为一致），避免插件
    在启动阶段拿到一个永远发不出消息的假 bot。
    """
    get_adapter_bot(self_id)  # 校验连接状态；失败时 ValueError
    global _bot_proxy
    if _bot_proxy is None:
        _bot_proxy = HoshinoBot()
    return _bot_proxy


def get_self_ids() -> Iterable[str]:
    """兼容层上报的 self_id：配置了 ``HOSHINO_SELF_ID`` 就用它，否则用 adapter 上报值。"""
    if config.SELF_ID is not None:
        return [str(config.SELF_ID)]
    try:
        bots = nonebot.get_bots()
    except ValueError:
        # nonebot 尚未 init（单测/运维脚本）；没连接就没有 self_id。
        return []
    return [str(bot.self_id) for bot in bots.values()]


def init(*, driver: str | None = None, **kwargs):
    """初始化 nb2 driver 与 adapter-qq，返回 driver。

    离线测试用 `hoshino.init(driver='~httpx+~websockets')`（adapter-qq 要求
    HTTP + WebSocket client 驱动，`~none` 会被拒绝）；生产 driver 由 `.env`
    的 `DRIVER`（或 `HOSHINO_DRIVER` 环境变量）决定。
    """
    global _driver
    if _driver is not None:
        raise RuntimeError('hoshino.init() 只能调用一次')

    # nb2 的 Config 只把 `.env` 读进它自己的 settings，不会写 os.environ；
    # 而 hoshino 的自检、脚本与运维命令读 os.environ。这里显式加载一次，
    # 真实环境变量优先（override=False）。
    try:
        from dotenv import load_dotenv

        load_dotenv('.env', override=False)
    except Exception:
        pass

    if driver is None:
        driver = os.environ.get('HOSHINO_DRIVER')
    if driver is not None:
        kwargs['driver'] = driver

    nonebot.init(**kwargs)
    driver_obj = nonebot.get_driver()

    # ticket 10/18 接线：生产启动必须能用身份解析器；否则第一条事件才炸，
    # 现场表现为“bot 活着但所有群命令无响应”。HOSHINO_INIT_ONLY=1 是离线冒烟
    # 开关（run.py 不进入事件循环），保持不要求身份库。
    # 放在 nonebot.init 之后；`.env` 已在本函数开头显式加载进 os.environ。
    if not os.environ.get('HOSHINO_INIT_ONLY'):
        from .compat.identity import get_identity_resolver

        try:
            get_identity_resolver()
        except Exception as exc:
            raise RuntimeError(
                'hoshino.init() 身份解析器自检失败：HOSHINO_IDMAP_DB 未设置、'
                '文件不存在或无法打开。请先运行 scripts/nb2/import_idmap.py '
                '生成身份库，并在 .env 设置 '
                'HOSHINO_IDMAP_DB=~/.hoshino/nb2-identity.sqlite3。'
                f'（底层错误：{exc}）'
            ) from exc

    from nonebot.adapters.qq import Adapter

    driver_obj.register_adapter(Adapter)

    @driver_obj.on_bot_connect
    async def _remember_bot(bot):
        global _bot
        _bot = bot
        logger.info(f'bot connected: self_id={bot.self_id}')

    @driver_obj.on_startup
    async def _hoshino_startup():
        from . import service, startup

        # ticket 17：按注册顺序执行插件 startup，逐步打日志、失败即阻断；
        # 调度器必须等 startup 完成后才启动。
        await startup.run_startups()
        service.scheduler.start()

    @driver_obj.on_shutdown
    async def _hoshino_shutdown():
        # ticket 17：先停定时任务与后台任务、释放 DB，再由 adapter 断开 WS
        # （nb2 的 shutdown 钩子倒序执行，本函数注册在 adapter 之后，所以先跑）。
        from . import startup

        await startup.shutdown()

    # nb1 插件在 import 阶段就写 ``from nonebot import CommandSession`` 等；
    # 必须在加载插件前把兼容名装到 nb2 的 nonebot 包上。
    from .compat.nonebot import install_nonebot_shims

    install_nonebot_shims()

    # 分发器 matcher 必须在 nonebot.init 之后、事件循环启动之前注册。
    from . import msghandler
    msghandler.register()

    # Hoshino User Data
    os.makedirs(os.path.expanduser('~/.hoshino'), exist_ok=True)

    _driver = driver_obj
    logger.info(f'nb2 initialized: driver={type(driver_obj).__name__}')

    # ticket 13：官方平台缺失的 nb1 Bot API 走降级实现；随后按 MODULES_ON
    # 扫描目录加载插件（botmanage 这类目录没有 __init__.py，必须逐个 py 导入）。
    from .bot_api import install_bot_api_fallbacks

    install_bot_api_fallbacks()

    from . import plugin_loader

    plugin_loader.load_modules()

    # ticket 11：认领码 `/注册` 是基座能力（不在 MODULES_ON 里），放在插件加载
    # 之后注册，保证始终可用；`claim.register()` 自身幂等。
    from . import claim

    claim.register()

    # 身份诊断指令 `/me` 同理：基座能力，不随插件开关消失。
    from . import identity_diag

    identity_diag.register()

    return driver_obj


from .compat.exception import CanceledException, FinishedException
from .compat.scheduler import scheduler
from .service import Service, message_preprocessor, sucmd
