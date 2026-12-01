"""Hoshino 实例配置入口（nb2）。

本文件是代码，不属于本地实例配置：`__bot__.py` 才是（从 config_example 复制，
已被 .gitignore 忽略）。默认值与 nb1 的 `nonebot.default_config` 等价，见
`hoshino/config_bridge.py`；`.env` 的 `HOSHINO_SELF_ID` 也在那里汇入。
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
