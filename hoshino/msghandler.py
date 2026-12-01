"""nb2 matcher 分发：preprocessor → triggers → command handler（ticket 08）。

nb1 用 ``message_preprocessor`` + 一条“1 条消息最多 1 个 handler”的语义；nb2 的
matcher 是“多个响应器按优先级依次尝试”。这里用**一个** priority=0 的 matcher
复刻整条链：

1. 每条入站 adapter 事件先经 ticket 06 归一化成 :class:`CQEvent`（去重、
   mention 剥离、openid→vuin）；转换不到的事件（重复 / guild）直接跳过；
2. ``bot.remember_event(ev)`` 登记原始 ``message_id``（07 的 ``delete_msg`` 依赖）；
3. 按注册顺序执行 ``message_preprocessor``；返回非空或抛 ``CanceledException``
   即中止整条消息；
4. ``Service.on_message`` 的服务级 handler；
5. nb1 同形触发器链（prefix / suffix / rex / keyword）；
6. 命令表（``on_command`` / ``Service.on_command`` / ``sucmd``），handler 以
   ``CommandSession`` 调用；
7. 捕获 ``FinishedException`` / ``CanceledException``，保证一个 handler 完成后
   不会继续触发下一个。

notice / request 各用一个同优先级的 matcher；它们不做去重（ticket 06 的
去重只针对 message 事件）。
"""

from __future__ import annotations

import inspect
from typing import Iterable, Optional

from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher

import hoshino
from hoshino import log, trigger
from hoshino.compat.event import CQEvent, EventDeduper, from_adapter_event
from hoshino.compat.exception import (CanceledException, FinishedException,
                                      SwitchException)
from hoshino.compat.permission import has_permission
from hoshino.compat.session import (CommandSession, NoticeSession,
                                    RequestSession)
from hoshino.service import (get_commands, get_message_handlers,
                             get_notice_handlers, get_preprocessors,
                             get_request_handlers)

__all__ = [
    'MessageDispatcher',
    'dispatch',
    'dispatch_notice',
    'dispatch_request',
    'register',
    'reset',
]

logger = log.new_logger('hoshino.msghandler')


class MessageDispatcher:
    """一条消息的完整分发链；可注入独立 deduper / bot 便于测试。"""

    def __init__(self, *, bot=None, deduper: Optional[EventDeduper] = None):
        self.bot = bot
        self.deduper = deduper or EventDeduper()

    def reset(self) -> None:
        self.deduper = EventDeduper()

    def _is_duplicate(self, event: CQEvent) -> bool:
        key = event.get('raw_message_id') or event.get('message_id')
        if key is None:
            return False
        return self.deduper.is_duplicate(str(key))

    async def dispatch(self, bot, event: CQEvent) -> bool:
        """返回是否已处理（preprocessor 中止也算已处理）。"""
        if self._is_duplicate(event):
            logger.info(
                f'duplicate dispatch dropped: message_id={event.get("message_id")}')
            return False

        bot = bot if bot is not None else self.bot
        remember = getattr(bot, 'remember_event', None)
        if callable(remember):
            try:
                remember(event)
            except Exception as exc:
                logger.warning(f'remember_event 失败：{exc!r}')

        # 1) preprocessors：按注册顺序，返回非空 / Canceled 即中止。
        for preprocessor in get_preprocessors():
            try:
                result = _call_preprocessor(preprocessor, bot, event)
                if inspect.isawaitable(result):
                    result = await result
            except (CanceledException, FinishedException) as exc:
                logger.info(
                    f'Message {event.get("message_id")} ignored by '
                    f'preprocessor {getattr(preprocessor, "__name__", preprocessor)}: '
                    f'{exc}')
                return True
            except Exception as exc:
                logger.error(
                    f'{type(exc)} occured in preprocessor '
                    f'{getattr(preprocessor, "__name__", preprocessor)}')
                logger.exception(exc)
                continue
            if result:
                logger.info(
                    f'Message {event.get("message_id")} aborted by '
                    f'preprocessor {getattr(preprocessor, "__name__", preprocessor)}: '
                    f'{result}')
                return True

        # 2) Service.on_message：每条消息都可尝试，不阻止后续命令/触发器。
        for handler in get_message_handlers():
            if not _message_type_matches(handler.event, event):
                continue
            if not handler.sf.sv._check_all(event):
                continue
            try:
                await handler.sf.func(bot, event)
            except (FinishedException, CanceledException):
                return True
            except SwitchException:
                continue
            except Exception as exc:
                _log_handler_error(handler.sf, event, exc, 'on_message')

        # 3) 触发器链（nb1 语义：只处理 group 消息，1 条最多 1 个 handler）。
        if event.detail_type == 'group':
            handled = await _run_trigger_chain(bot, event)
            if handled:
                return True

        # 4) 命令表。
        return await _run_command(bot, event)


def _call_preprocessor(preprocessor, bot, event):
    """nb1 preprocessor 是 ``(bot, event, plugin_manager)``；也接受两参写法。"""
    try:
        params = inspect.signature(preprocessor).parameters
    except (TypeError, ValueError):
        params = {}
    positional = [
        p for p in params.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                      inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if len(positional) >= 3:
        return preprocessor(bot, event, None)
    return preprocessor(bot, event)


def _message_type_matches(registered: str, event: CQEvent) -> bool:
    if registered in ('*', ''):
        return True
    return registered == event.get('message_type')


def _log_handler_error(sf, event, exc: Exception, kind: str) -> None:
    logger.error(
        f'{type(exc)} occured when {sf.__name__} handling {kind} '
        f'{event.get("message_id")}.')
    logger.exception(exc)


async def _run_trigger_chain(bot, event: CQEvent) -> bool:
    for t in trigger.chain:
        for sf in t.find_handler(event) or ():
            if sf.only_to_me and not event.get('to_me'):
                continue
            if not sf.sv._check_all(event):
                continue

            sf.sv.logger.info(
                f'Message {event.message_id} triggered {sf.__name__}.')
            try:
                await sf.func(bot, event)
            except SwitchException:
                continue
            except (FinishedException, CanceledException) as exc:
                logger.info(
                    f'Message {event.message_id} finished by {sf.__name__}: {exc}')
                return True
            except Exception as exc:
                _log_handler_error(sf, event, exc, 'trigger')
            # 与 nb1 一致：handler 正常完成即“1 条消息 1 个 handler”，停止触发。
            return True
    return False


def _command_starts() -> list[str]:
    from hoshino import config

    raw = getattr(config, 'COMMAND_START', None)
    if raw is None:
        return ['/']
    if isinstance(raw, str):
        return [raw]
    return [str(item) for item in raw]


def match_command(event: CQEvent):
    """返回 ``(Command, current_arg)`` 或 ``None``。"""
    raw = str(event.get('message', '')).lstrip()
    if not raw:
        return None

    starts = _command_starts()
    matched_start = None
    for start in starts:
        if not raw.startswith(start):
            continue
        if matched_start is None or len(start) > len(matched_start):
            matched_start = start
    if matched_start is None:
        return None

    body = raw[len(matched_start):].lstrip()
    if not body:
        return None
    parts = body.split(maxsplit=1)
    command_name = parts[0]
    current_arg = parts[1] if len(parts) > 1 else ''

    for command in get_commands():
        if command_name in command.all_names:
            return command, current_arg
    return None


async def _run_command(bot, event: CQEvent) -> bool:
    matched = match_command(event)
    if matched is None:
        return False
    command, current_arg = matched

    if command.only_to_me and not event.get('to_me'):
        return True
    if (not command.privileged and command.permission is not None
            and not has_permission(event, command.permission)):
        logger.info(
            f'Message {event.get("message_id")} command {command.name} '
            f'denied by permission={command.permission}')
        return True

    session = CommandSession(bot, event, command.name,
                             current_arg=current_arg)
    try:
        await command.func(session)
    except (FinishedException, CanceledException):
        pass
    except SwitchException:
        pass
    except Exception as exc:
        logger.error(
            f'{type(exc)} occured when command {command.name} handling '
            f'message {event.get("message_id")}.')
        logger.exception(exc)
    finally:
        await session.drain()
    return True


# --------------------------------------------------------------- notice/request


def _event_name_matches(registered: str, event: CQEvent) -> bool:
    actual = event.name or ''
    if registered == actual:
        return True
    prefix, _, body = actual.partition('.')
    if prefix in ('notice', 'request', 'message'):
        if registered == body:
            return True
        return body.startswith(registered + '.')
    return actual.startswith(registered + '.')


async def dispatch_notice(bot, event: CQEvent) -> None:
    _remember_event(bot, event)
    session = NoticeSession(bot, event)
    for handler in get_notice_handlers():
        if not _event_name_matches_any(handler.events, event):
            continue
        try:
            await handler.func(session)
        except (FinishedException, CanceledException):
            return
        except Exception as exc:
            if handler.service is not None:
                handler.service.logger.exception(exc)
            else:
                logger.exception(exc)


async def dispatch_request(bot, event: CQEvent) -> None:
    _remember_event(bot, event)
    session = RequestSession(bot, event)
    for handler in get_request_handlers():
        if not _event_name_matches_any(handler.events, event):
            continue
        try:
            await handler.func(session)
        except (FinishedException, CanceledException):
            return
        except Exception as exc:
            if handler.service is not None:
                handler.service.logger.exception(exc)
            else:
                logger.exception(exc)


def _remember_event(bot, event: CQEvent) -> None:
    remember = getattr(bot, 'remember_event', None)
    if callable(remember):
        try:
            remember(event)
        except Exception as exc:
            logger.warning(f'remember_event 失败：{exc!r}')


def _event_name_matches_any(registered: Iterable[str], event: CQEvent) -> bool:
    if not registered:
        return True
    return any(_event_name_matches(item, event) for item in registered)


# ------------------------------------------------------------------ matcher


dispatcher = MessageDispatcher()
_registered = False


async def dispatch(bot, event: CQEvent) -> bool:
    """进程级分发入口（测试/运维脚本可直接调用）。"""
    return await dispatcher.dispatch(bot, event)


def reset() -> None:
    """测试隔离：清掉进程级去重表。"""
    dispatcher.reset()


def register() -> None:
    """注册 nb2 matcher；可重复调用。"""
    global _registered
    if _registered:
        return

    message_matcher = Matcher.new(type_='message', priority=0, block=True)

    @message_matcher.handle()
    async def _handle_message(bot: Bot, event: Event):
        await _dispatch_adapter(bot, event, dispatch)

    notice_matcher = Matcher.new(type_='notice', priority=0, block=True)

    @notice_matcher.handle()
    async def _handle_notice(bot: Bot, event: Event):
        await _dispatch_adapter(bot, event, dispatch_notice)

    request_matcher = Matcher.new(type_='request', priority=0, block=True)

    @request_matcher.handle()
    async def _handle_request(bot: Bot, event: Event):
        await _dispatch_adapter(bot, event, dispatch_request)

    _registered = True
    logger.info('hoshino message matcher registered')


async def _dispatch_adapter(adapter_bot, adapter_event, handler) -> None:
    try:
        event = from_adapter_event(adapter_event)
    except Exception as exc:
        logger.error(f'事件归一化失败：{exc!r}')
        logger.exception(exc)
        return
    if event is None:
        return

    try:
        bot = hoshino.get_bot()
    except Exception:
        bot = None
    if bot is None:
        logger.warning('没有可用的 HoshinoBot 代理，跳过本条事件')
        return

    try:
        await handler(bot, event)
    except Exception as exc:
        logger.error(f'事件分发失败：{exc!r}')
        logger.exception(exc)
