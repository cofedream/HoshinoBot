"""nb2 matcher 分发：preprocessor → triggers → command handler（ticket 08）。

nb1 用 ``message_preprocessor`` + 一条“1 条消息最多 1 个 handler”的语义；nb2 的
matcher 是“多个响应器按优先级依次尝试”。这里用**一个** priority=0 的 matcher
复刻整条链：

1. 每条入站 adapter 事件先经 ticket 06 归一化成 :class:`CQEvent`（去重、
   mention 剥离、openid→vuin）；转换不到的事件（重复 / guild）直接跳过；
2. ``bot.remember_event(ev)`` 登记原始 ``message_id``（07 的 ``delete_msg`` 依赖）；
3. 按注册顺序执行 ``message_preprocessor``；返回非空或抛 ``CanceledException``
   即中止整条消息；
4. 消息 @ 了别人、却没 @ 本 bot（``to_me=False`` 且带 ``at`` 段）时，判定为
   “不是对本 bot 说的”，跳过 5–7；preprocessor 照常执行（成员记录等）；
5. ``Service.on_message`` 的服务级 handler；
6. nb1 同形触发器链（prefix / suffix / rex / keyword）；
7. 命令表（``on_command`` / ``Service.on_command`` / ``sucmd``），handler 以
   ``CommandSession`` 调用；多轮会话（ticket 19）先续跑**会话池**里挂起的
   会话（缺参数时 ``session.get`` 抛 ``PausedException``），再匹配新命令；
   命中命令时按 nb1 ``Command.run`` 的顺序先跑 ``args_parser`` 再跑 handler；
8. 捕获 ``FinishedException`` / ``CanceledException``，保证一个 handler 完成后
   不会继续触发下一个。

notice / request 各用一个同优先级的 matcher；它们不做去重（ticket 06 的
去重只针对 message 事件）。
"""

from __future__ import annotations

import inspect
from typing import Dict, Iterable, Optional

from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher

import hoshino
from hoshino import log, trigger
from hoshino.compat.event import CQEvent, EventDeduper, from_adapter_event
from hoshino.compat.exception import (CanceledException, FinishedException,
                                      PausedException, SwitchException)
from hoshino.compat.message import Message
from hoshino.compat.permission import has_permission
from hoshino.compat.session import (CommandSession, NoticeSession,
                                    RequestSession, context_id)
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
    """一条消息的完整分发链；可注入独立 deduper / bot 便于测试。

    ``sessions`` 是**多轮命令会话池**（ticket 19）：``session.get`` 缺参数时
    抛 ``PausedException``，分发器把会话留在池里；同一个上下文（群+用户）
    的下一条消息先交给它续跑，命中新命令时才换成新会话。
    """

    def __init__(self, *, bot=None, deduper: Optional[EventDeduper] = None):
        self.bot = bot
        self.deduper = deduper or EventDeduper()
        self.sessions: Dict[str, CommandSession] = {}

    def reset(self) -> None:
        self.deduper = EventDeduper()
        self.sessions.clear()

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

        # 1.5) 群消息 @ 了别人、却没 @ 本 bot：不是对本 bot 说的。
        # preprocessor 已经跑过（成员记录等照常），这里只拦后面的响应链。
        if _addressed_elsewhere(event):
            logger.info(
                f'Message {event.get("message_id")} mentions someone else and '
                f'not this bot, response handlers skipped')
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

        # 4) 命令表（先续跑挂起的多轮会话）。
        return await _run_command(bot, event, self.sessions)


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


def _addressed_elsewhere(event: CQEvent) -> bool:
    """这条消息 @ 了别人，却没有 @ 本 bot（``to_me`` 为 False）。

    全量模式下别人 @ 另一个 bot 的消息也会推给本 bot；``at`` 段不计入
    ``extract_plain_text()``，rex / keyword 触发器只看纯文本，不拦就会把消息
    里的命令当成对本 bot 说的。adapter 还可能把别人的 mention 追加到消息
    末尾，所以不能只看首段。prefix / fullmatch / 命令匹配本来就会因首段或
    整串带 ``at`` 而不命中，这里统一成一条规则。

    ``@全体成员``（``at`` 的 ``qq`` 为 ``all``）是广播、包含本 bot，不算
    “@ 了别人”，仍按裸命令语义处理。
    """
    if event.get('to_me'):
        return False
    message = event.get('message')
    if not message:
        return False
    for segment in message:
        if getattr(segment, 'type', None) != 'at':
            continue
        if str(segment.data.get('qq')) == 'all':
            continue
        return True
    return False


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


async def _run_command(bot, event: CQEvent,
                       sessions: Dict[str, CommandSession]) -> bool:
    """匹配命令 / 续跑多轮会话；返回是否已处理这条消息。

    与 nb1 ``handle_command`` 一致：

    - 已有挂起的会话时（特权命令除外），新消息**不看命令名**，直接交给
      会话续跑（``current_arg`` 是整条消息）；
    - 没有会话才匹配命令；命令命中后由 :func:`_run_session` 跑
      ``args_parser`` → handler；
    - ``session.switch`` 抛出的 ``SwitchException`` 带着新消息回到这里重新
      匹配（等价于 nb1 ``handle_command`` 的 ``while True`` 循环）。
    """
    matched = match_command(event)
    command, current_arg = matched if matched is not None else (None, '')
    key = context_id(event)

    # 1) 已有挂起的多轮会话：除特权命令外，新消息先交给它（nb1 check_perm=False）。
    session = None
    if command is None or not command.privileged:
        session = sessions.get(key)
        if session is not None and not session.is_valid:
            logger.info(
                f'command session {session.cmd_name} of {key} expired, dropped')
            sessions.pop(key, None)
            session = None
    if session is not None:
        if session.running:
            logger.warning(
                f'command session {session.cmd_name} of {key} is running, '
                f'message {event.get("message_id")} ignored')
            return True
        # nb1：续跑时用户一定在跟 bot 说话，且整条消息都算参数。
        event['to_me'] = True
        session.refresh(event, current_arg=str(event.get('message', '')))
        return await _run_session(bot, event, session, sessions)

    if command is None:
        return False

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
    session.command = command
    # nb1：特权命令 disable_interaction=True，不写也不清会话池。
    return await _run_session(bot, event, session, sessions,
                              track=not command.privileged)


async def _run_session(bot, event: CQEvent, session: CommandSession,
                       sessions: Dict[str, CommandSession],
                       *, track: bool = True) -> bool:
    """跑一轮会话：args_parser → handler，并维护会话池。

    ``track=False`` 对应 nb1 的 ``disable_interaction``：特权命令不占用会话
    池，也不影响别的上下文里挂起的会话；它在需要多轮时直接算失败。
    """
    key = context_id(event)
    command = session.command
    keep = False
    switched_event = None
    session.running = True
    try:
        await session.run_args_parser(
            getattr(command.func, 'args_parser_func', None))
        await command.func(session)
    except PausedException:
        if not track:
            return False
        keep = True
        logger.info(
            f'command {session.cmd_name} paused for {key}, '
            f'waiting for the next message')
    except FinishedException as exc:
        return bool(getattr(exc, 'result', True))
    except CanceledException:
        pass
    except SwitchException as exc:
        new_message = getattr(exc, 'new_message', None)
        if new_message is not None:
            switched_event = _replace_message(event, new_message)
    except Exception as exc:
        logger.error(
            f'{type(exc)} occured when command {session.cmd_name} handling '
            f'message {event.get("message_id")}.')
        logger.exception(exc)
    finally:
        session.running = False
        if track:
            if keep:
                sessions[key] = session
            else:
                sessions.pop(key, None)
        await session.drain()

    if switched_event is not None:
        return await _run_command(bot, switched_event, sessions)
    return True


def _replace_message(event: CQEvent, message) -> CQEvent:
    """``session.switch``：复制事件并换掉消息（nb1 改 ``event['message']``）。"""
    switched = CQEvent(dict(event))
    message = message if isinstance(message, Message) else Message(message)
    switched['message'] = message
    switched['raw_message'] = str(message)
    switched['to_me'] = True
    return switched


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
    # adapter-qq 的事件没有 self_id 字段；不把 bot 的 self_id 传进去，
    # 所有事件都会在归一化时抛“无法确定 self_id”。配置优先，其次 adapter 上报值。
    self_id = None
    try:
        from hoshino import config as hoshino_config

        if hoshino_config.SELF_ID is not None:
            self_id = int(hoshino_config.SELF_ID)
        else:
            raw_self_id = getattr(adapter_bot, 'self_id', None)
            if raw_self_id is not None and str(raw_self_id).lstrip('-').isdigit():
                self_id = int(raw_self_id)
    except Exception:
        self_id = None

    try:
        event = from_adapter_event(adapter_event, self_id=self_id)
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
