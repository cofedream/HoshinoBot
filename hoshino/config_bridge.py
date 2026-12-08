"""nb1 → nb2 配置桥。

nb1 的 `nonebot.default_config` 在 nb2 中不存在。这里提供一份 nb1 形状的默认值，
再由实例配置 `hoshino/config/__bot__.py`（从 `config_example` 复制，gitignore）
覆盖；`.env` 只补充 hoshino 自有的 `HOSHINO_SELF_ID`，真实环境变量优先。

`hoshino/config/__init__.py` 与 `hoshino/config_example/__init__.py` 都只是本模块
的薄包装，二者内容一致，部署时复制 config_example 不会丢失逻辑。
"""

from __future__ import annotations

import importlib
import os
from datetime import timedelta
from typing import Any

from dotenv import dotenv_values

SELF_ID_ENV = 'HOSHINO_SELF_ID'

# nb1 `nonebot.default_config` 的等价默认值（保留，供未迁移的插件读取）
DEFAULTS: dict[str, Any] = {
    'API_ROOT': '',
    'ACCESS_TOKEN': '',
    'SECRET': '',
    'HOST': '127.0.0.1',
    'PORT': 8080,
    'DEBUG': True,
    'SUPERUSERS': set(),
    'NICKNAME': '',
    'COMMAND_START': {'/', '!', '／', '！'},
    'COMMAND_SEP': {'/', '.'},
    'SESSION_EXPIRE_TIMEOUT': timedelta(minutes=5),
    'SESSION_RUN_TIMEOUT': None,
    'SESSION_RUNNING_EXPRESSION': '您有命令正在执行，请稍后再试',
    'SHORT_MESSAGE_MAX_LENGTH': 50,
    'DEFAULT_VALIDATION_FAILURE_EXPRESSION': '您的输入不符合要求，请重新输入',
    'MAX_VALIDATION_FAILURES': 3,
    'TOO_MANY_VALIDATION_FAILURES_EXPRESSION':
        '您输入错误太多次啦，如需重试，请重新触发本功能',
    'SESSION_CANCEL_EXPRESSION': '好的',
    'APSCHEDULER_CONFIG': {'apscheduler.timezone': 'Asia/Shanghai'},
    # hoshino 自有键
    'BLACK_LIST': [],
    'WHITE_LIST': [],
    'RES_PROTOCOL': 'file',
    'RES_DIR': './res/',
    'RES_URL': 'http://127.0.0.1:5000/static/',
    'MODULES_ON': set(),
    # 硬关闭的服务名集合：既不注册定时任务，也不响应群内「启用」。
    # 与 Service 的分群开关（service_config/*.json）是两套东西，见 hoshino/service.py。
    'DISABLED_SERVICES': set(),
}


def _fresh_defaults() -> dict[str, Any]:
    return {key: value.copy() if hasattr(value, 'copy') else value
            for key, value in DEFAULTS.items()}


def _import_instance(module_name: str):
    """导入 `<config package>.__bot__`；实例配置不存在时返回 None。"""
    instance_name = f'{module_name}.__bot__'
    try:
        return importlib.import_module(instance_name)
    except ModuleNotFoundError as exc:
        if exc.name == instance_name:
            return None
        raise


def _read_dotenv() -> dict[str, str]:
    # 与 nb2 的 Config 一致：读取当前工作目录的 .env（生产从仓库根目录启动）
    return dict(dotenv_values('.env'))


def resolve_self_id(environ=None, dotenv=None) -> int | None:
    """解析 bot 自身 uin。

    优先级：真实环境变量 > `.env` > None（None 表示由 adapter 上报值兜底）。
    非法值直接报错，不静默失败。
    """
    environ = os.environ if environ is None else environ
    dotenv = _read_dotenv() if dotenv is None else dotenv

    raw = environ.get(SELF_ID_ENV)
    if raw is None or str(raw).strip() == '':
        raw = dotenv.get(SELF_ID_ENV)
    if raw is None or str(raw).strip() == '':
        return None
    try:
        return int(str(raw).strip())
    except ValueError as exc:
        raise ValueError(f'{SELF_ID_ENV} 必须是整数，当前为 {raw!r}') from exc


def load(module_name: str) -> dict[str, Any]:
    """生成配置命名空间的全部键值。"""
    values = _fresh_defaults()
    instance = _import_instance(module_name)
    if instance is not None:
        values.update({key: value for key, value in vars(instance).items()
                       if key.isupper()})
        if len(values['SUPERUSERS']) < 1:
            raise ValueError('SUPERUSERS 不能为空（见 hoshino/config/__bot__.py）')

    values['RES_DIR'] = os.path.expanduser(values['RES_DIR'])
    if values['RES_PROTOCOL'] not in ('http', 'file', 'base64'):
        raise ValueError(
            f"RES_PROTOCOL 只能是 http/file/base64，当前为 {values['RES_PROTOCOL']!r}")

    values['SELF_ID'] = resolve_self_id()
    return values
