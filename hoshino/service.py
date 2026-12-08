"""Service：一组功能的触发器注册 + 分群权限 + 定时任务 + 广播（ticket 08）。

nb2 的 matcher 模型与 nb1 的 ``Service`` 不同。本模块不在导入时创建 matcher，
而是维护注册表，由 :mod:`hoshino.msghandler` 的一个高优先级 matcher 统一分发：

- ``on_command`` 注册到命令表（带 service 权限检查）；
- ``on_prefix`` / ``on_suffix`` / ``on_keyword`` / ``on_rex`` / ``on_fullmatch``
  注册到 :mod:`hoshino.trigger` 的 nb1 同形触发器链；
- ``on_message`` 注册为“每条消息都尝试”的服务级 handler；
- ``on_notice`` / ``on_request`` / ``on_startup`` 注册到对应注册表；
- ``scheduled_job`` 委托 :mod:`hoshino.compat.scheduler`（APScheduler）；
- ``broadcast`` 只发给**群注册表**里的群，发送走 07 的 Bot 代理（被动回复配额
  用完后自动按主动消息闸门处理，未开启则 WARN + 丢弃）。

插件代码保持 nb1 写法：触发器 handler 仍是 ``async def f(bot, event)``，
命令 handler 仍是 ``async def f(session)``。
"""

from __future__ import annotations

import asyncio
import os
import random
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import wraps
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import hoshino
from hoshino import log, priv, trigger
from hoshino.compat.exception import (CanceledException, FinishedException,
                                      PausedException, SwitchException)
from hoshino.compat.permission import has_permission
from hoshino.compat.scheduler import scheduler
from hoshino.compat.session import (CommandSession, NoticeSession,
                                    RequestSession)
from hoshino.typing import CQEvent, Message, MessageSegment

try:
    import ujson as json
except ImportError:
    import json

__all__ = [
    'Command',
    'MessageHandler',
    'NoticeHandler',
    'Service',
    'ServiceFunc',
    'get_commands',
    'get_message_handlers',
    'get_notice_handlers',
    'get_preprocessors',
    'get_request_handlers',
    'get_startup_funcs',
    'message_preprocessor',
    'on_command',
    'on_notice',
    'on_request',
    'on_startup',
    'run_startups',
    'scheduler',
    'sucmd',
]

# service management
_loaded_services: Dict[str, 'Service'] = {}  # {name: service}
_service_bundle: Dict[str, List['Service']] = defaultdict(list)
_re_illegal_char = re.compile(r'[\\/:*?"<>|\.]')
_service_config_dir = os.path.expanduser('~/.hoshino/service_config/')
os.makedirs(_service_config_dir, exist_ok=True)


def _load_service_config(service_name):
    config_file = os.path.join(_service_config_dir, f'{service_name}.json')
    if not os.path.exists(config_file):
        return {}  # config file not found, return default config.
    try:
        with open(config_file, encoding='utf8') as f:
            return json.load(f)
    except Exception as e:
        hoshino.logger.exception(e)
        return {}


def _save_service_config(service):
    config_file = os.path.join(_service_config_dir, f'{service.name}.json')
    with open(config_file, 'w', encoding='utf8') as f:
        json.dump(
            {
                'name': service.name,
                'use_priv': service.use_priv,
                'manage_priv': service.manage_priv,
                'enable_on_default': service.enable_on_default,
                'visible': service.visible,
                'enable_group': list(service.enable_group),
                'disable_group': list(service.disable_group),
            },
            f,
            ensure_ascii=False,
            indent=2)


# ------------------------------------------------------------------ 注册表


def _config_disabled_services() -> set:
    """``hoshino.config.DISABLED_SERVICES`` 里的服务名（配置层硬关闭）。

    与 ``~/.hoshino/service_config/<name>.json`` 的分群开关是两套东西：
    分群开关只决定「哪个群收消息」，且群管理员随时能再打开；这里列出的服务
    **不注册定时任务**，``set_enable`` 也直接拒绝，属于部署方才能解开的锁。
    """
    config_module = getattr(hoshino, 'config', None)
    names = getattr(config_module, 'DISABLED_SERVICES', ()) or ()
    return {str(name) for name in names}


def _name_tuple(value) -> Tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(item) for item in value)


@dataclass
class Command:
    names: Tuple[str, ...]
    func: Callable
    aliases: Tuple[str, ...] = ()
    permission: Optional[int] = None
    only_to_me: bool = True
    shell_like: bool = False
    privileged: bool = False
    service: Optional['Service'] = None
    deny_tip: Optional[str] = None

    @property
    def name(self) -> str:
        return self.names[0]

    @property
    def all_names(self) -> Tuple[str, ...]:
        return self.names + self.aliases


@dataclass
class ServiceFunc:
    sv: 'Service'
    func: Callable
    only_to_me: bool = False
    normalize_text: bool = False

    @property
    def __name__(self) -> str:  # nb1 的日志/警告用 func.__name__
        return getattr(self.func, '__name__', repr(self.func))

    def __call__(self, *args, **kwargs):
        return self.func(*args, **kwargs)


@dataclass
class MessageHandler:
    event: str
    sf: ServiceFunc


@dataclass
class NoticeHandler:
    events: Tuple[str, ...]
    func: Callable
    service: Optional['Service'] = None


_commands: List[Command] = []
_message_handlers: List[MessageHandler] = []
_notice_handlers: List[NoticeHandler] = []
_request_handlers: List[NoticeHandler] = []
_preprocessors: List[Callable] = []
_startup_funcs: List[Tuple[Optional['Service'], Callable]] = []


def get_commands() -> List[Command]:
    return list(_commands)


def get_message_handlers() -> List[MessageHandler]:
    return list(_message_handlers)


def get_notice_handlers() -> List[NoticeHandler]:
    return list(_notice_handlers)


def get_request_handlers() -> List[NoticeHandler]:
    return list(_request_handlers)


def get_preprocessors() -> List[Callable]:
    return list(_preprocessors)


def get_startup_funcs() -> List[Tuple[Optional['Service'], Callable]]:
    """按注册顺序返回启动钩子（ticket 17 的启动序列消费）。"""
    return list(_startup_funcs)


def message_preprocessor(func: Callable) -> Callable:
    """nb1 ``message_preprocessor`` 同形；按注册顺序在匹配前执行。"""
    _preprocessors.append(func)
    return func


def on_command(name, *, aliases=(), permission=None, only_to_me=True,
               shell_like=False, privileged=False, service=None,
               deny_tip=None, **kwargs) -> Callable:
    """注册一个 nb1 形状的命令；handler 收到 :class:`CommandSession`。

    返回的 handler 上带 nb1 的 ``.args_parser`` 装饰器（ticket 19）::

        @sv.on_command('上传作业')
        async def upload(session): ...

        @upload.args_parser
        async def _(session): ...

    解析函数挂在 handler 的 ``args_parser_func`` 上，命令触发时由分发器在
    handler 之前调用（nb1 ``Command.run`` 的顺序：args_parser → Service 包装
    → 插件 handler）。因此对 ``Service.on_command`` 与模块级
    ``on_command`` 都生效。
    """
    if kwargs:
        # nb1 的 on_command 还有一些未用到的关键字（如 force_whitespace）；
        # 不静默忽略，记 DEBUG 便于排查。
        hoshino.logger.debug(
            f'on_command({name}) 忽略未支持的参数: {sorted(kwargs)}')

    def deco(func):
        def args_parser(parser_func: Callable) -> Callable:
            """nb1 的 ``Command.args_parser``：登记参数解析函数。"""
            func.args_parser_func = parser_func
            return parser_func

        func.args_parser = args_parser
        func.args_parser_func = getattr(func, 'args_parser_func', None)

        _commands.append(Command(
            names=_name_tuple(name),
            func=func,
            aliases=_name_tuple(aliases),
            permission=permission,
            only_to_me=only_to_me,
            shell_like=shell_like,
            privileged=privileged,
            service=service,
            deny_tip=deny_tip,
        ))
        return func

    return deco


def on_notice(*events) -> Callable:
    """nb1 ``on_notice`` 同形；handler 收到 ``NoticeSession``。"""
    def deco(func):
        _notice_handlers.append(NoticeHandler(tuple(events), func))
        return func

    return deco


def on_request(*events) -> Callable:
    """nb1 ``on_request`` 同形；handler 收到 ``RequestSession``。"""
    def deco(func):
        _request_handlers.append(NoticeHandler(tuple(events), func))
        return func

    return deco


def on_startup(func: Optional[Callable] = None) -> Callable:
    """nb1 ``on_startup`` 同形；启动顺序 = 注册顺序（ticket 17 细化）。"""
    def deco(f):
        _startup_funcs.append((None, f))
        return f

    return deco(func) if func is not None else deco


async def run_startups(bot=None) -> None:
    for service, func in _startup_funcs:
        logger = service.logger if service is not None else hoshino.logger
        logger.info(f'startup: {getattr(func, "__name__", func)}')
        await func()


# ------------------------------------------------------------------ Service


class Service:
    """将一组功能包装为服务, 提供增强的触发条件与分群权限管理.

    支持的触发条件:
    `on_message`,
    `on_prefix`, `on_fullmatch`, `on_suffix`,
    `on_keyword`, `on_rex`,
    `on_command`, `on_natural_language`

    提供接口：
    `scheduled_job`, `broadcast`

    服务的配置文件格式为：
    {
        "name": "ServiceName",
        "use_priv": priv.NORMAL,
        "manage_priv": priv.ADMIN,
        "enable_on_default": true/false,
        "visible": true/false,
        "enable_group": [],
        "disable_group": []
    }

    储存位置：
    `~/.hoshino/service_config/{ServiceName}.json`
    """

    def __init__(self, name, use_priv=None, manage_priv=None,
                 enable_on_default=None, visible=None, help_=None, bundle=None):
        assert not _re_illegal_char.search(name), \
            r'Service name cannot contain character in `\/:*?"<>|.`'

        config = _load_service_config(name)
        self.name = name
        self.use_priv = config.get('use_priv') or use_priv or priv.NORMAL
        self.manage_priv = config.get(
            'manage_priv') or manage_priv or priv.ADMIN
        self.enable_on_default = config.get('enable_on_default')
        if self.enable_on_default is None:
            self.enable_on_default = enable_on_default
        if self.enable_on_default is None:
            self.enable_on_default = True
        self.visible = config.get('visible')
        if self.visible is None:
            self.visible = visible
        if self.visible is None:
            self.visible = True
        self.help = help_
        self.enable_group = set(config.get('enable_group', []))
        self.disable_group = set(config.get('disable_group', []))

        self.logger = log.new_logger(name, hoshino.config.DEBUG)

        # 配置层硬关闭：job 不注册、群内启用被拒（见 _config_disabled_services）
        self.disabled_by_config = self.name in _config_disabled_services()
        if self.disabled_by_config:
            # 不出现在帮助面板/服务列表，避免「看得见却开不了」
            self.visible = False
            self.logger.warning(
                f'Service {self.name} 命中 DISABLED_SERVICES：不注册定时任务，'
                f'群内启用请求会被拒绝')

        assert self.name not in _loaded_services, \
            f'Service name "{self.name}" already exist!'
        _loaded_services[self.name] = self
        _service_bundle[bundle or '通用'].append(self)

    @property
    def bot(self):
        return hoshino.get_bot()

    @staticmethod
    def get_loaded_services() -> Dict[str, 'Service']:
        return _loaded_services

    @staticmethod
    def get_bundles():
        return _service_bundle

    def set_enable(self, group_id):
        if self.disabled_by_config:
            self.logger.warning(
                f'Service {self.name} 已在 DISABLED_SERVICES 中硬关闭，'
                f'忽略群 {group_id} 的启用请求')
            return False
        self.enable_group.add(group_id)
        self.disable_group.discard(group_id)
        _save_service_config(self)
        self.logger.info(f'Service {self.name} is enabled at group {group_id}')
        return True

    def set_disable(self, group_id):
        self.enable_group.discard(group_id)
        self.disable_group.add(group_id)
        _save_service_config(self)
        self.logger.info(
            f'Service {self.name} is disabled at group {group_id}')
        return True

    def check_enabled(self, group_id):
        if self.disabled_by_config:
            return False
        return bool((group_id in self.enable_group)
                    or (self.enable_on_default
                        and group_id not in self.disable_group))

    def _check_all(self, ev: CQEvent):
        gid = ev.group_id
        return (self.check_enabled(gid) and not priv.check_block_group(gid)
                and priv.check_priv(ev, self.use_priv))

    # -------------------------------------------------------------- 触发条件

    def on_message(self, event='group') -> Callable:
        def deco(func) -> Callable:
            _message_handlers.append(
                MessageHandler(event, ServiceFunc(self, func, only_to_me=False)))
            return func

        return deco

    def on_prefix(self, *prefix, only_to_me=False) -> Callable:
        if len(prefix) == 1 and not isinstance(prefix[0], str):
            prefix = prefix[0]

        def deco(func) -> Callable:
            sf = ServiceFunc(self, func, only_to_me)
            for p in prefix:
                if isinstance(p, str):
                    trigger.prefix.add(p, sf)
                else:
                    self.logger.error(
                        f'Failed to add prefix trigger `{p}`, expecting `str` '
                        f'but `{type(p)}` given!')
            return func

        return deco

    def on_fullmatch(self, *word, only_to_me=False) -> Callable:
        if len(word) == 1 and not isinstance(word[0], str):
            word = word[0]

        def deco(func) -> Callable:
            @wraps(func)
            async def wrapper(bot, event: CQEvent):
                # nb1 同形：前缀剥掉后必须只剩一段；有额外 text/图片参数就
                # 交给下一个触发器。
                if len(event.message) != 1 or event.message[0].data.get('text'):
                    self.logger.info(
                        f'Message {event.message_id} is ignored by '
                        f'fullmatch condition.')
                    raise SwitchException(Message(event.raw_message))
                return await func(bot, event)

            sf = ServiceFunc(self, wrapper, only_to_me)
            for w in word:
                if isinstance(w, str):
                    trigger.prefix.add(w, sf)
                else:
                    self.logger.error(
                        f'Failed to add fullmatch trigger `{w}`, expecting '
                        f'`str` but `{type(w)}` given!')
            return func

        return deco

    def on_suffix(self, *suffix, only_to_me=False) -> Callable:
        if len(suffix) == 1 and not isinstance(suffix[0], str):
            suffix = suffix[0]

        def deco(func) -> Callable:
            sf = ServiceFunc(self, func, only_to_me)
            for s in suffix:
                if isinstance(s, str):
                    trigger.suffix.add(s, sf)
                else:
                    self.logger.error(
                        f'Failed to add suffix trigger `{s}`, expecting `str` '
                        f'but `{type(s)}` given!')
            return func

        return deco

    def on_keyword(self, *keywords, only_to_me=False, normalize=True) -> Callable:
        if len(keywords) == 1 and not isinstance(keywords[0], str):
            keywords = keywords[0]

        def deco(func) -> Callable:
            sf = ServiceFunc(self, func, only_to_me, normalize)
            for kw in keywords:
                if isinstance(kw, str):
                    trigger.keyword.add(kw, sf)
                else:
                    self.logger.error(
                        f'Failed to add keyword trigger `{kw}`, expecting `str` '
                        f'but `{type(kw)}` given!')
            return func

        return deco

    def on_rex(self, rex, only_to_me=False, normalize=True) -> Callable:
        if isinstance(rex, str):
            rex = re.compile(rex)

        def deco(func) -> Callable:
            sf = ServiceFunc(self, func, only_to_me, normalize)
            if isinstance(rex, re.Pattern):
                trigger.rex.add(rex, sf)
            else:
                self.logger.error(
                    f'Failed to add rex trigger `{rex}`, expecting `str` or '
                    f'`re.Pattern` but `{type(rex)}` given!')
            return func

        return deco

    def on_command(self, name, *, only_to_me=False, deny_tip=None,
                   **kwargs) -> Callable:
        aliases = kwargs.pop('aliases', ())
        permission = kwargs.pop('permission', None)
        shell_like = kwargs.pop('shell_like', False)

        def deco(func) -> Callable:
            @wraps(func)
            async def wrapper(session: CommandSession):
                if session.ctx.get('message_type') != 'group':
                    return
                if not self.check_enabled(session.ctx.get('group_id')):
                    self.logger.debug(
                        f'Message {session.ctx.get("message_id")} is command '
                        f'of a disabled service, ignored.'
                    )
                    if deny_tip:
                        session.finish(deny_tip, at_sender=True)
                    return
                if self._check_all(session.ctx):
                    try:
                        ret = await func(session)
                        self.logger.info(
                            f'Message {session.ctx.get("message_id")} is '
                            f'handled as command by {func.__name__}.')
                        return ret
                    except (FinishedException, CanceledException,
                            PausedException, SwitchException):
                        raise
                    except Exception as e:
                        self.logger.error(
                            f'{type(e)} occured when {func.__name__} handling '
                            f'message {session.ctx.get("message_id")}.')
                        self.logger.exception(e)

            return on_command(
                name, aliases=aliases, permission=permission,
                only_to_me=only_to_me, shell_like=shell_like,
                privileged=False, service=self, deny_tip=deny_tip)(wrapper)

        return deco

    def on_natural_language(self, keywords=None, **kwargs) -> Callable:
        """占位：nb1 的 NLP 会话未随本批迁移。

        ticket 08 的验收只覆盖命令/前缀/后缀/关键字/全匹配。启用模块里没有
        ``on_natural_language``；这里显式告警而不是静默注册一个永不触发的
        handler，方便后续票据补齐。
        """
        self.logger.warning(
            'on_natural_language 尚未迁移（nb2 兼容层暂不匹配 NLP），'
            '该 handler 不会触发')

        def deco(func) -> Callable:
            return func

        return deco

    # -------------------------------------------------------------- 通知/启动

    def on_notice(self, *events) -> Callable:
        def deco(func) -> Callable:
            @wraps(func)
            async def wrapper(session: NoticeSession):
                gid = session.event.get('group_id')
                if gid is not None and not self.check_enabled(gid):
                    return
                try:
                    return await func(session)
                except (FinishedException, CanceledException,
                        PausedException, SwitchException):
                    raise
                except Exception as e:
                    self.logger.error(
                        f'{type(e)} occured when {func.__name__} handling '
                        f'notice {session.event.get("notice_type")}.')
                    self.logger.exception(e)

            _notice_handlers.append(NoticeHandler(tuple(events), wrapper, self))
            return func

        return deco

    def on_request(self, *events) -> Callable:
        def deco(func) -> Callable:
            @wraps(func)
            async def wrapper(session: RequestSession):
                gid = session.event.get('group_id')
                if gid is not None and not self.check_enabled(gid):
                    return
                try:
                    return await func(session)
                except (FinishedException, CanceledException,
                        PausedException, SwitchException):
                    raise
                except Exception as e:
                    self.logger.error(
                        f'{type(e)} occured when {func.__name__} handling '
                        f'request {session.event.get("request_type")}.')
                    self.logger.exception(e)

            _request_handlers.append(NoticeHandler(tuple(events), wrapper, self))
            return func

        return deco

    def on_startup(self, func: Optional[Callable] = None) -> Callable:
        def deco(f):
            _startup_funcs.append((self, f))
            return f

        return deco(func) if func is not None else deco

    # -------------------------------------------------------------- 定时任务

    def scheduled_job(self, *args, **kwargs) -> Callable:
        def deco(func: Callable) -> Callable:
            if self.disabled_by_config:
                # 不注册 = 调度器里根本没有这条 job，不是靠 broadcast 空转
                self.logger.info(
                    f'Service {self.name} 硬关闭，跳过注册定时任务 '
                    f'{func.__name__}')
                return func

            @wraps(func)
            async def wrapper():
                try:
                    self.logger.info(f'Scheduled job {func.__name__} start.')
                    ret = await func()
                    self.logger.info(
                        f'Scheduled job {func.__name__} completed.')
                    return ret
                except Exception as e:
                    self.logger.error(
                        f'{type(e)} occured when doing scheduled job '
                        f'{func.__name__}.')
                    self.logger.exception(e)

            return scheduler.scheduled_job(*args, **kwargs)(wrapper)

        return deco

    # -------------------------------------------------------------- 群与广播

    async def get_enable_groups(self, group_ids: Optional[Iterable[int]] = None) -> dict:
        """获取所有启用本服务的群。

        官方平台没有 ``get_group_list``，群列表来自 ticket 10 的**群注册表**
        （``IdentityStore.group_openids`` → vuin）。测试可通过 ``group_ids``
        注入，或 monkeypatch 本方法。

        @return { group_id: [self_id1, self_id2] }
        """
        if group_ids is None:
            group_ids = _registered_group_ids()
        self_ids = list(hoshino.get_self_ids())
        gl = defaultdict(list)
        for gid in group_ids:
            if self.check_enabled(gid):
                gl[int(gid)] = list(self_ids)
        return dict(gl)

    async def broadcast(self, msgs, TAG='', interval_time=0.5,
                        randomizer=None):
        """向群注册表里启用了本服务的群广播；主动消息闸门由 07 的 Bot 代理执行。"""
        if isinstance(msgs, (str, MessageSegment, Message)):
            msgs = (msgs, )

        groups = await self.get_enable_groups()
        if not groups:
            self.logger.info(f'广播{TAG}：群注册表中没有启用本服务的群，已跳过')
            return

        bot = self.bot

        for gid, selfids in groups.items():
            selfid = random.choice(selfids) if selfids else None
            delivered = 0
            try:
                for msg in msgs:
                    await asyncio.sleep(interval_time)
                    msg = randomizer(msg) if randomizer else msg
                    result = await bot.send_group_msg(
                        self_id=selfid, group_id=gid, message=msg)
                    if result is not None:
                        delivered += 1
                if delivered:
                    self.logger.info(
                        f'群{gid} 投递{TAG}成功 共{delivered}条消息')
                else:
                    self.logger.warning(
                        f'群{gid} 投递{TAG}被跳过（主动消息闸门未开启或配额耗尽）')
            except Exception as e:
                self.logger.error(f'群{gid} 投递{TAG}失败：{type(e)}')
                self.logger.exception(e)


def _registered_group_ids() -> List[int]:
    """从 ticket 10 的群注册表读群 vuin。

    只读：``IdentityStore.group_openids()`` 拿 openid，再 ``openid_to_vuin``
    反查 vuin（群在导入时已登记）。身份解析器不可用时抛 RuntimeError，
    不返回空列表——那会让 broadcast 静默变成 no-op。
    """
    from hoshino.compat.identity import get_identity_resolver

    resolver = get_identity_resolver()
    store = getattr(resolver, 'store', resolver)
    if not hasattr(store, 'group_openids'):
        raise RuntimeError(
            '群注册表不可用：IdentityStore 没有 group_openids()；'
            'broadcast 只允许发给注册表内的群（spec §5.1）')

    result: List[int] = []
    for openid in store.group_openids():
        try:
            vuin = store.openid_to_vuin(openid, create=False)
        except TypeError:
            vuin = store.openid_to_vuin(openid)
        if vuin is not None:
            result.append(int(vuin))
    return result


# ------------------------------------------------------------------ sucmd


sulogger = log.new_logger('sucmd', hoshino.config.DEBUG)


def sucmd(name, force_private=True, **kwargs) -> Callable:
    """nb1 的超级用户命令：``privileged`` + 默认只允许私聊。"""
    kwargs['privileged'] = True
    kwargs['only_to_me'] = False

    def deco(func) -> Callable:
        @wraps(func)
        async def wrapper(session: CommandSession):
            superusers = priv._superusers()
            if session.event.user_id not in superusers:
                return
            if force_private and session.event.detail_type != 'private':
                await session.send(
                    '> This command should only be used in private session.')
                return
            try:
                return await func(session)
            except (FinishedException, CanceledException,
                    PausedException, SwitchException):
                raise
            except Exception as e:
                sulogger.error(
                    f'{type(e)} occured when {func.__name__} handling '
                    f'message {session.event.message_id}.')
                sulogger.exception(e)

        return on_command(name, **kwargs)(wrapper)

    return deco
