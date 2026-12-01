"""把 nb1 的 ``nonebot.*`` 名字装到 nb2 的 ``nonebot`` 包上（ticket 08/09）。

启用模块里有这样的 import（这些插件文件**不允许改**）::

    from nonebot import CommandSession, on_command
    from nonebot import permission as perm
    from nonebot.argparse import ArgumentParser
    from nonebot import on_notice, NoticeSession
    from nonebot import RequestSession, on_request
    from nonebot import message_preprocessor

nb2 的 ``nonebot`` 包没有这些名字/子模块。本模块在 ``hoshino.init()`` 里、
加载插件之前安装一层 shim。只覆盖 nb1 插件会访问的入口：

- 会话与命令：`CommandSession` / `NoticeSession` / `RequestSession` / `on_command`；
- 全局 preprocessor / startup / scheduler；
- `permission` 包属性（**不替换** ``sys.modules['nonebot.permission']``：真实 nb2
  模块保持可导入，adapter-qq 等 nb2 原生代码的
  ``from nonebot.permission import Permission`` 不受影响；插件侧只改走
  ``from nonebot import permission as perm`` 这个入口）；
- `argparse` 子模块（nb2 没有该模块，同时写 ``sys.modules``，保证
  ``from nonebot.argparse import ...`` 可用）；
- ``get_bot`` 返回 ticket 07/08 的 Bot 代理（插件看到的 nb1 形状）。

同时把 ``nonebot.Message`` / ``MessageSegment`` 换成 nb1 同形的兼容实现：
个别插件写 ``from nonebot import Message``；nb2 内部模块都直接 import 具体类，
不读包属性，因此在 init 之后替换是安全的。
"""

from __future__ import annotations

import sys

import nonebot

import hoshino
from hoshino import service

from . import argparse as compat_argparse
from . import message as compat_message
from . import permission as compat_permission
from . import session as compat_session
from .exception import CQHttpError

__all__ = ['install_nonebot_shims']

_SHIM_FLAG = '_hoshino_nb1_shims_installed'


def install_nonebot_shims() -> None:
    """幂等地安装 nb1 兼容名。"""
    if getattr(nonebot, _SHIM_FLAG, False):
        return

    # 会话类型
    nonebot.CommandSession = compat_session.CommandSession
    nonebot.NLPSession = compat_session.NLPSession
    nonebot.NoticeSession = compat_session.NoticeSession
    nonebot.RequestSession = compat_session.RequestSession
    nonebot.CQHttpError = CQHttpError

    # 装饰器 / 全局注册表
    nonebot.on_command = service.on_command
    nonebot.on_notice = service.on_notice
    nonebot.on_request = service.on_request
    nonebot.on_startup = service.on_startup
    nonebot.message_preprocessor = service.message_preprocessor
    nonebot.scheduler = service.scheduler

    # 子模块：插件只走 ``from nonebot import permission as perm``（包属性）；
    # 真实 ``nonebot.permission`` 模块保留在 sys.modules 里，adapter-qq 等
    # nb2 原生代码的 ``from nonebot.permission import Permission`` 仍可用。
    nonebot.permission = compat_permission
    nonebot.argparse = compat_argparse
    sys.modules['nonebot.argparse'] = compat_argparse

    # Bot / self_id 门面
    nonebot.get_bot = hoshino.get_bot
    nonebot.get_self_ids = hoshino.get_self_ids

    # 插件可能 ``from nonebot import Message``；换成 nb1 同形实现。
    nonebot.Message = compat_message.Message  # type: ignore[attr-defined]
    nonebot.MessageSegment = compat_message.MessageSegment  # type: ignore[attr-defined]

    setattr(nonebot, _SHIM_FLAG, True)


def uninstall_nonebot_shims() -> None:
    """测试用：撤销包属性（``sys.modules['nonebot.argparse']`` 注入不自动回滚）。"""
    if not getattr(nonebot, _SHIM_FLAG, False):
        return
    for name in ('CommandSession', 'NLPSession', 'NoticeSession',
                 'RequestSession', 'CQHttpError', 'on_command', 'on_notice',
                 'on_request', 'on_startup', 'message_preprocessor',
                 'scheduler', 'permission', 'argparse', 'get_bot',
                 'get_self_ids', 'Message', 'MessageSegment'):
        try:
            delattr(nonebot, name)
        except AttributeError:
            pass
    delattr(nonebot, _SHIM_FLAG)
