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


def new_logger(name, debug=True):
    logger = logging.getLogger(name)
    logger.addHandler(default_handler)
    logger.addHandler(error_handler)
    logger.addHandler(critical_handler)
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
