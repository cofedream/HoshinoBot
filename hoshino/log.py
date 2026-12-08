import logging
import os
import sys

from loguru import logger as _loguru_logger

os.makedirs('./log', exist_ok=True)
_error_log_file = os.path.expanduser('./log/error.log')
_critical_log_file = os.path.expanduser('./log/critical.log')

formatter = logging.Formatter('[%(asctime)s %(name)s] %(levelname)s: %(message)s')
default_handler = logging.StreamHandler(sys.stdout)
default_handler.setFormatter(formatter)
error_handler = logging.FileHandler(_error_log_file, encoding='utf8')
error_handler.setLevel(logging.ERROR)
error_handler.setFormatter(formatter)
critical_handler = logging.FileHandler(_critical_log_file, encoding='utf8')
critical_handler.setLevel(logging.CRITICAL)
critical_handler.setFormatter(formatter)


#: 所有 hoshino logger 共用的 handler 单例。
_HANDLERS = (default_handler, error_handler, critical_handler)


def _ancestor_owns_handlers(logger) -> bool:
    '''祖先 logger（不含 root）是否已经挂着本模块的 handler 单例。'''
    root = logging.getLogger()
    node = logger.parent
    while node is not None and node is not root:
        if any(handler in node.handlers for handler in _HANDLERS):
            return True
        node = node.parent
    return False


def new_logger(name, debug=True):
    '''取（或建）一个 ``hoshino`` 风格 logger：stdout + error/critical 文件。

    这里要避开一个“同一条 record 被打两遍”的坑：handler 是模块级单例，而
    ``logging`` 默认 ``propagate=True``，record 会沿 logger 层级向上冒泡。
    ``hoshino``（``hoshino/__init__.py``）和它的子 logger 如
    ``hoshino.startup`` 若各自都挂同一批 handler，子 logger 打一次、冒泡到父
    logger 再打一次——两条日志时间戳完全相同，很容易被误判成“启动跑了两次”。

    做法：handler 只挂在层级里第一个需要它的 logger 上，子 logger 靠冒泡复用；
    ``propagate`` 保持默认的 True，root 上的捕获（pytest 的 caplog 等）依然有效。
    挂载同时是幂等的：同名 logger 被调用两次（reload、重复 import）不会叠加。
    '''
    logger = logging.getLogger(name)
    if not _ancestor_owns_handlers(logger):
        for handler in _HANDLERS:
            if handler not in logger.handlers:
                logger.addHandler(handler)
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    return logger


def log_identity(openid: str, vuin: int, message: str = '') -> str:
    '''按 openid → vuin 记录一条结构化日志。

    nb2 的日志管线是 loguru；这里把两个身份键写进消息正文，并用 bind 附带
    结构化字段，便于在日志里直接检索“谁被映射成了哪个 vuin”。
    '''
    text = f'openid={openid} vuin={vuin}'
    if message:
        text = f'{text} {message}'
    _loguru_logger.bind(openid=str(openid), vuin=str(vuin)).info(text)
    return text
