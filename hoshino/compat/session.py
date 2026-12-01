"""nb1 ``CommandSession`` 的 nb2 兼容实现（ticket 09）。

插件（botmanage、kanna 等）拿到的会话对象必须保留 nb1 的形状：

- ``session.ctx``：就是那个 OneBot v11 形状的 :class:`~hoshino.compat.event.CQEvent`，
  支持 ``session.ctx['group_id']`` / ``session.ctx.get('group_id')``；
- ``session.bot``：ticket 07 的 :class:`~hoshino.compat.bot.BotProxy`（或测试替身）；
- ``session.send`` / ``session.finish``：分别委托 Bot 代理的 ``send`` / ``finish``；
- ``session.current_arg`` / ``current_arg_text`` / ``argv`` / ``state``；
- ``session.get`` / ``aget`` / ``pause`` / ``switch``：nb1 的多轮会话
  （ticket 19），缺参数时 ``get`` 发 prompt 并抛
  :class:`~hoshino.compat.exception.PausedException`，分发器把会话留在
  会话池里；下一条消息续跑同一个 handler。

``finish`` 必须**同步**抛 :class:`~hoshino.compat.exception.FinishedException`：
nb1 的插件大量写成 ``session.finish('...')``（没有 ``await``），若这里改成协程，
异常会在事件循环里被吞掉，handler 会继续向下执行。最后一条消息通过当前
事件循环上的任务发出，分发器捕获异常后调用 :meth:`CommandSession.drain`
等待这些发送任务完成。

``pause`` 在 nb2 里同样是**同步**抛异常：nb1 的 ``get`` 也是直接
``self.pause(...)``。区别在于 nb1 的 ``apause`` 真的把协程挂在 future 上，
而 nb2 没有“等到下一条消息再恢复同一个协程帧”的机制——分发器保存会话对象，
下一条消息从 handler 开头重跑（``get`` 本来就是这个语义，nb1 插件必须写成
可重入）。``aget`` 因此与 ``get`` 行为等价，只多一个“重启后返回 state”的
收尾。
"""

from __future__ import annotations

import asyncio
import inspect
import shlex
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from hoshino import log
from hoshino.compat.exception import (FinishedException, PausedException,
                                      SwitchException)
from hoshino.compat.message import Message

__all__ = [
    'BaseSession',
    'CommandSession',
    'NLPSession',
    'NoticeSession',
    'RequestSession',
    'context_id',
    'split_command',
]

logger = log.new_logger('hoshino.compat.session')


def context_id(event) -> str:
    """nb1 ``helpers.context_id`` 同形：一个上下文一个会话键。

    ``group`` / ``discuss`` 用 ``/group/{id}``，再拼上用户；私聊只有
    ``/user/{id}``。nb2 没有 discuss 事件，保留同样兜底顺序。
    """
    getter = getattr(event, 'get', None)
    if getter is None:
        return ''
    ctx = ''
    gid = getter('group_id')
    did = getter('discuss_id')
    uid = getter('user_id')
    if gid:
        ctx = f'/group/{gid}'
    elif did:
        ctx = f'/discuss/{did}'
    if uid:
        ctx += f'/user/{uid}'
    return ctx


def _command_starts() -> List[str]:
    from hoshino import config
    raw = getattr(config, 'COMMAND_START', None)
    if raw is None:
        return ['/']
    if isinstance(raw, str):
        return [raw]
    return [str(item) for item in raw]


def split_command(raw: str, names: Iterable[str], *,
                  command_starts: Optional[Iterable[str]] = None
                  ) -> Optional[Tuple[str, str]]:
    """从一条原始消息文本里切出 ``(命令名, 命令后原始参数)``。

    规则与 nb1 的 ``CommandManager.parse_command`` 一致：先匹配最长的
    ``COMMAND_START``（``/``、``!``、``／``、``！``…），命令名取第一个空白前
    的 token，剩下的原样作为 ``current_arg``（保留 CQ 码与引号）。
    匹配不到返回 ``None``。
    """
    text = str(raw).lstrip()
    if not text:
        return None

    starts = list(command_starts) if command_starts is not None else _command_starts()
    # 最长前缀优先；空串表示允许裸命令。
    matched_start: Optional[str] = None
    for start in starts:
        if not text.startswith(start):
            continue
        if matched_start is None or len(start) > len(matched_start):
            matched_start = start
    if matched_start is None:
        return None

    body = text[len(matched_start):].lstrip()
    if not body:
        return None
    parts = body.split(maxsplit=1)
    name = parts[0]
    current_arg = parts[1] if len(parts) > 1 else ''
    if name not in set(names):
        return None
    return name, current_arg


class BaseSession:
    """nb1 会话的公共部分（``bot`` / ``event`` / ``ctx`` / ``send``）。"""

    def __init__(self, bot, event):
        self.bot = bot
        self.event = event
        self.ctx = event
        self._pending: List[asyncio.Future] = []

    @property
    def state(self) -> Dict[str, Any]:
        return getattr(self, '_state', {})

    async def send(self, message, at_sender: bool = False, **kwargs):
        return await self.bot.send(self.event, message, at_sender=at_sender,
                                   **kwargs)

    def _schedule_send(self, message, at_sender: bool = False, **kwargs) -> None:
        """给同步 API（``finish``）排一个发送任务，由分发器统一等待。"""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.warning(
                'session.finish 在没有运行中的事件循环时被调用，'
                '最后一条消息未发送（只抛出 FinishedException）')
            return
        task = loop.create_task(
            self.send(message, at_sender=at_sender, **kwargs))
        self._pending.append(task)

    async def drain(self) -> None:
        """等待 ``finish`` 排队的发送任务；异常只记日志，不影响事件分发。"""
        pending, self._pending = self._pending, []
        for task in pending:
            try:
                await task
            except Exception as exc:  # 发送失败不应把分发器打挂
                logger.error(f'session.finish 的发送任务失败：{exc!r}')
                logger.exception(exc)


class CommandSession(BaseSession):
    """一次命令调用的会话。

    参数 ``cmd_name`` 只用于从 ``event`` 推导 ``current_arg``（分发器通常显式
    传入 ``current_arg``）。``state`` 是本次命令独占的 dict；多轮会话期间它
    跟着会话对象一起被分发器保存在会话池里，命令结束后丢弃。

    nb1 的多轮状态字段全部保留：``current_key`` 是正在索取的参数名，
    ``is_first_run`` 为真表示这个会话还没跑完过一轮（arena 的 args_parser
    用它决定是否发开场白），``running`` 在 True→False 时记录
    ``_last_interaction``（会话过期判断的基准）。
    """

    def __init__(self, bot, event, cmd_name: Optional[str] = None, *,
                 current_arg: Optional[str] = None, args: Optional[Dict[str, Any]] = None):
        super().__init__(bot, event)
        # nb1 的第三个参数是 Command 对象；这里只取名字，保留 ``session.cmd``。
        self.cmd = cmd_name
        self.cmd_name = getattr(cmd_name, 'name', cmd_name)
        self._state: Dict[str, Any] = dict(args or {})
        self._current_arg_text: Optional[str] = None
        self._current_arg_images: Optional[List[str]] = None
        # 多轮会话状态（nb1 字段名保持一致）
        self.current_key: Optional[str] = None
        self.current_arg_filters: Optional[List[Any]] = None
        self._current_send_kwargs: Dict[str, Any] = {}
        self._last_interaction: Optional[datetime] = None
        self._running = False
        #: 分发器登记的命令对象（续跑时用它取 args_parser / handler）；
        #: nb1 里同义字段叫 ``session.cmd``，兼容层仍把 ``cmd`` 留作命令名。
        self.command = None

        if current_arg is None:
            current_arg = ''
            if self.cmd_name:
                matched = split_command(
                    str(event.get('message', '')), [self.cmd_name])
                if matched is not None:
                    current_arg = matched[1]
        elif isinstance(current_arg, Message):
            current_arg = str(current_arg)
        self.current_arg = str(current_arg)

    # ------------------------------------------------------------ nb1 属性

    @property
    def args(self) -> Dict[str, Any]:
        """nb1 的 deprecated 别名。"""
        return self._state

    @property
    def running(self) -> bool:
        return self._running

    @running.setter
    def running(self, value: bool) -> None:
        if self._running and not value:
            # True→False 记录最后一次交互时间（nb1 同形）
            self._last_interaction = datetime.now()
        self._running = bool(value)

    @property
    def is_first_run(self) -> bool:
        """会话是否还没跑完过一轮（nb1：``_last_interaction is None``）。"""
        return self._last_interaction is None

    @property
    def is_valid(self) -> bool:
        """会话是否还没过期（``config.SESSION_EXPIRE_TIMEOUT``）。"""
        from hoshino import config

        timeout = getattr(config, 'SESSION_EXPIRE_TIMEOUT', None)
        if timeout and self._last_interaction is not None:
            return datetime.now() - self._last_interaction <= timeout
        return True

    @property
    def current_arg_text(self) -> str:
        """当前参数里的纯文本（不含 CQ 码）。"""
        if self._current_arg_text is None:
            self._current_arg_text = Message(self.current_arg).extract_plain_text()
        return self._current_arg_text

    @property
    def current_arg_images(self) -> List[str]:
        if self._current_arg_images is None:
            images = []
            for segment in Message(self.current_arg):
                if segment.type != 'image':
                    continue
                # aiocqhttp 的入站 image 段用 url；CQ 串解析出来的是 file。
                url = segment.data.get('url') or segment.data.get('file')
                if url:
                    images.append(url)
            self._current_arg_images = images
        return self._current_arg_images

    @property
    def argv(self) -> List[str]:
        """shell-like 参数表；规则与 nb1 相同（``shlex.split(current_arg)``）。"""
        if not self.current_arg:
            return []
        return shlex.split(self.current_arg)

    # ------------------------------------------------------------ 结束会话

    def finish(self, message=None, **kwargs) -> None:
        """发送最后一条消息并中断 handler（同步 API，nb1 同形）。"""
        if message:
            self._schedule_send(message, **kwargs)
        raise FinishedException('session.finish')

    def refresh(self, event, *, current_arg: str = '') -> None:
        self.event = event
        self.ctx = event
        self.current_arg = str(current_arg)
        self._current_arg_text = None
        self._current_arg_images = None

    def get_optional(self, key: str, default: Any = None) -> Any:
        return self._state.get(key, default)

    # ------------------------------------------------------------ 多轮会话

    def get(self, key: str, *, prompt=None, arg_filters=None, **kwargs):
        """nb1 的交互式 ``session.get``。

        参数已在 ``state`` 里就直接返回；否则记下 ``current_key`` / prompt，
        发提示并抛 :class:`PausedException`，由分发器把会话留在会话池里，
        等下一条消息续跑。
        """
        if key in self._state:
            return self._state[key]

        self.current_key = key
        self.current_arg_filters = arg_filters
        self._current_send_kwargs = kwargs
        self.pause(prompt, **kwargs)

    async def aget(self, key: str = ..., *, prompt=None, arg_filters=None,
                   force_update: bool = ..., **kwargs) -> Any:
        """nb1 的 ``session.aget``。

        nb2 没有挂起协程帧的能力（见模块 docstring），这里等价于 ``get``：
        参数缺失时抛 ``PausedException``，续跑时 handler 从开头重跑，
        所以调用点写 ``value = await session.aget('key', prompt=...)`` 与 nb1
        的可重入写法效果相同。
        """
        if key is ...:
            key = '__default_argument'
            force_update = True
        if key in self._state:
            if force_update is True:
                del self._state[key]
            else:
                return self._state[key]

        self.current_key = key
        self.current_arg_filters = arg_filters
        self._current_send_kwargs = kwargs
        await self.apause(prompt, **kwargs)
        return self._state.get(key, self.current_arg)

    def pause(self, message=None, **kwargs) -> None:
        """发送提示（可选）并挂起会话，等用户的下一条消息。"""
        if message:
            self._schedule_send(message, **kwargs)
        raise PausedException('session.pause')

    async def apause(self, message=None, **kwargs) -> None:
        """``pause`` 的协程版本（nb1 同形）；同样抛 ``PausedException``。"""
        self.pause(message, **kwargs)

    def switch(self, new_message) -> None:
        """结束当前会话，把 ``new_message`` 交回分发器重新当命令处理。

        首次运行时（还没暂停过）nb1 认为这条命令没被处理，直接结束会话并
        返回 False；之后才真正抛出带新消息的 ``SwitchException``。
        """
        if self.is_first_run:
            raise FinishedException('session.switch on first run', result=False)
        if not isinstance(new_message, Message):
            new_message = Message(new_message)
        raise SwitchException(new_message)

    async def run_args_parser(self, parser_func=None) -> None:
        """执行 nb1 ``Command.run`` 的 args_parser 分支。

        有 ``arg_filters`` 时过滤当前参数并直接写回 ``state``；否则跑命令的
        args_parser。最后补上 nb1 的兜底：解析器没有设置 ``current_key`` 对应
        的 state 时，用原始 ``current_arg`` 填入。
        """
        if self.current_arg_filters is not None and self.current_key is not None:
            value: Any = self.current_arg
            for arg_filter in self.current_arg_filters:
                try:
                    value = arg_filter(value)
                    if inspect.isawaitable(value):
                        value = await value
                except Exception as exc:  # nb1 的 ValidateError 同义：重新提问
                    self.pause(str(exc) or '输入不符合要求，请重新输入',
                               **self._current_send_kwargs)
            self._state[self.current_key] = value
            return

        if parser_func is not None:
            await parser_func(self)
        if (self.current_key is not None
                and self.current_key not in self._state):
            self._state[self.current_key] = self.current_arg


class NLPSession(CommandSession):
    """nb1 的 ``NLPSession`` 占位。

    ``on_natural_language`` 的匹配与 nb1 不同（见 ticket 08 报告），这里只
    保证类型与 ``ctx`` / ``state`` 可用，不承诺关键字匹配。
    """

    def __init__(self, bot, event, cmd_name: Optional[str] = None, *,
                 current_arg: Optional[str] = None, keywords=None):
        super().__init__(bot, event, cmd_name, current_arg=current_arg)
        self.keywords = list(keywords or ())


class NoticeSession(BaseSession):
    """nb1 ``NoticeSession``：``session.event`` / ``session.ctx`` 可用。"""

    def __init__(self, bot, event):
        super().__init__(bot, event)
        self._state = {}


class RequestSession(BaseSession):
    """nb1 ``RequestSession``。

    官方平台没有 OneBot 的“加群请求”语义（ticket 06 把入群事件映射成
    notice），因此 ``approve`` / ``reject`` 在 adapter-qq 下没有对应 API。
    这里显式报错，避免静默假成功。
    """

    def __init__(self, bot, event):
        super().__init__(bot, event)
        self._state = {}

    async def approve(self, **kwargs):
        raise NotImplementedError(
            'adapter-qq 没有 OneBot 的 set_group_add_request 语义；'
            '入群事件在 ticket 06 中被映射为 notice.group_increase'
        )

    async def reject(self, reason: str = '', **kwargs):
        raise NotImplementedError(
            'adapter-qq 没有 OneBot 的 set_group_add_request 语义；'
            '入群事件在 ticket 06 中被映射为 notice.group_increase'
        )
