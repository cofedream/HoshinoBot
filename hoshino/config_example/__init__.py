"""Hoshino 实例配置模板（nb2）。

部署时把本目录复制为 `hoshino/config/`，再按需改 `__bot__.py`。
本文件只负责加载默认值与实例配置，真正的逻辑在 `hoshino/config_bridge.py`。
"""

import importlib

from hoshino import log
from hoshino.config_bridge import load

globals().update(load(__name__))

logger = log.new_logger('config', DEBUG)

for module in MODULES_ON:
    try:
        importlib.import_module(f'{__name__}.{module}')
        logger.info(f'Succeeded to load config of "{module}"')
    except ModuleNotFoundError as exc:
        if exc.name == f'{__name__}.{module}':
            logger.warning(f'Not found config of "{module}"')
        else:
            raise
