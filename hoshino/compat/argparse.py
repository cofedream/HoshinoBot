"""nb1 ``nonebot.argparse`` 的兼容实现（ticket 09）。

nb1 的 ``ArgumentParser`` 只是 ``argparse.ArgumentParser`` 的薄包装：不往
stdout 打印，``--help`` / 参数错误时通过 ``session.finish`` 把帮助发回聊天。
插件的写法是::

    parser = ArgumentParser(session=session)
    args = parser.parse_args(session.argv)

因此本模块只保留这两个兼容点，``parse_args`` 省略 ``args`` 时同样使用
``session.argv``。
"""

from __future__ import annotations

from argparse import ArgumentParser as _ArgumentParser

from hoshino.compat.session import CommandSession

__all__ = ['ArgumentParser', 'ParserExit']


class ParserExit(RuntimeError):
    """参数解析退出信号；不向 stderr 打印。"""

    def __init__(self, status: int = 0, message=None):
        self.status = status
        self.message = message
        super().__init__(message)


class ArgumentParser(_ArgumentParser):
    """``argparse.ArgumentParser`` + ``session.finish`` 的 nb1 包装。"""

    def __init__(self, *args, **kwargs):
        self.session = kwargs.pop('session', None)
        super().__init__(*args, **kwargs)

    def _session_finish(self, message) -> None:
        if self.session and isinstance(self.session, CommandSession):
            self.session.finish(message)

    def _print_message(self, message, file=None):  # noqa: D401 - nb1 同形
        # 与 nb1 一致：不往 stdout/stderr 打印。
        pass

    def exit(self, status: int = 0, message=None):
        raise ParserExit(status=status, message=message)

    def parse_args(self, args=None, namespace=None):
        if args is None and self.session is not None:
            args = self.session.argv
        try:
            return super().parse_args(args=args, namespace=namespace)
        except ParserExit as exc:
            if exc.status == 0:
                self._session_finish(self.usage or self.format_help())
            else:
                self._session_finish('参数不足或不正确，请使用 --help 参数查询使用帮助')
            return None
