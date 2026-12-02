"""日志：openid → vuin 结构化字段。"""

import io

from loguru import logger


def test_identity_log_records_openid_and_vuin():
    from hoshino import log

    openid = 'BEEF001D000000000000000000000000'
    sink = io.StringIO()
    sink_id = logger.add(sink, format='{message}', level='DEBUG')
    try:
        log.log_identity(openid, 111111111, 'group message')
    finally:
        logger.remove(sink_id)

    text = sink.getvalue()
    assert f'openid={openid}' in text
    assert 'vuin=111111111' in text
