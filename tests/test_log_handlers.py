"""日志 handler 只挂一次：同一条 record 不能被打两遍。

历史 bug：``hoshino`` 与子 logger（如 ``hoshino.startup``）各自挂了同一批
handler 单例，配合 ``propagate=True`` 让每条日志输出两份、时间戳完全相同，
现场表现为“startup 好像跑了两次”。
"""

import logging

from hoshino import log


def _stdout_hits(logger) -> int:
    """这条 record 从该 logger 出发会被写进 stdout 几次（遵守 propagate）。"""
    hits = 0
    node = logger
    while node is not None:
        hits += sum(1 for h in node.handlers if h is log.default_handler)
        if not node.propagate:
            break
        node = node.parent
    return hits


def test_child_logger_does_not_duplicate_parent_handlers():
    log.new_logger('hoshino')  # hoshino/__init__.py 里的根 logger
    child = log.new_logger('hoshino.startup')

    assert _stdout_hits(child) == 1
    # 子 logger 自己不挂 handler；否则冒泡到 hoshino 就会重复。
    assert not [h for h in child.handlers if h in log._HANDLERS]


def test_same_logger_created_twice_is_idempotent():
    first = log.new_logger('hoshino.plugin_loader')
    second = log.new_logger('hoshino.plugin_loader')

    assert first is second
    assert _stdout_hits(first) == 1


def test_standalone_logger_still_prints_once():
    # 没有 ``hoshino`` 祖先的 logger（service 的 sv.* / config / sucmd）自挂一套。
    standalone = log.new_logger('sv.pcr')

    assert _stdout_hits(standalone) == 1
