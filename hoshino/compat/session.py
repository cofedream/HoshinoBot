"""nb1 ``CommandSession`` 的 nb2 兼容实现（ticket 09）。

插件（botmanage、kanna 等）拿到的会话对象必须保留 nb1 的形状：

- ``session.ctx``：就是那个 OneBot v11 形状的 :class:`~hoshino.compat.event.CQEvent`，
  支持 ``session.ctx['group_id']`` / ``session.ctx.get('group_id')``；
- ``session.bot``：ticket 07 的 :class:`~hoshino.compat.bot.BotProxy`（或测试替身）；
- ``session.send`` / ``session.finish``：分别委托 Bot 代理的 ``send`` / ``finish``；
- ``session.current_arg`` / ``current_arg_text`` / ``argv`` / ``state``。

``finish`` 必须**同步**抛 :class:`~hoshino.compat.exception.FinishedException`：
nb1 的插件大量写成 ``session.finish('...')``（没有 ``await``），若这里改成协程，
异常会在事件循环里被吞掉，handler 会继续向下执行。最后一条消息通过当前
事件循环上的任务发出，分发器捕获异常后调用 :meth:`CommandSession.drain`
等待这些发送任务完成。
"""

from __future__ import annotations

import asyncio
import shlex
from typing import Any, Dict, Iterable, List, Optional, Tuple

from hoshino import log
from hoshino.compat.exception import FinishedException
from hoshino.compat.message import Message

__all__ = [
    'BaseSession',
    'CommandSession',
    'NLPSession',
    'NoticeSession',
    'RequestSession',
    'split_command',
]

logger = log.new_logger('hoshino.compat.session')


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
    传入 ``current_arg``）。``state`` 是本次命令独占的 dict，命令结束即丢弃。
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

    def get(self, key: str, *, prompt=None, arg_filters=None, **kwargs):
        """nb1 的交互式 ``session.get``；nb2 兼容层暂不实现多轮会话。

        当前启用模块没有使用多轮 ``session.get``；kanna 的命令在 ticket 16
        评估。这里显式失败，避免静默返回错误值。
        """
        raise NotImplementedError(
            'CommandSession.get 多轮交互尚未迁移（ticket 16 评估）；'
            '请改用单轮命令参数'
        )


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
