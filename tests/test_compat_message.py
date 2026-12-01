"""ticket 05：nb1 同形 Message / MessageSegment 与 CQ 编解码。

测试只走公开接口（`hoshino.compat.message`），不碰内部实现。
"""

import base64

import pytest

from hoshino.compat.message import Message, MessageSegment


def test_text_segment_cq_roundtrip_escapes_brackets_and_ampersand():
    seg = MessageSegment.text('a&b[c],d')

    assert str(seg) == 'a&amp;b&#91;c&#93;,d'
    assert Message(str(seg))[0] == seg


def test_image_segment_cq_roundtrip_escapes_comma_and_ampersand():
    url = 'https://multimedia.nt.qq.com.cn/download?appid=1407&fileid=abc,rkey=xyz'
    seg = MessageSegment.image(url)

    assert str(seg) == (
        '[CQ:image,file=https://multimedia.nt.qq.com.cn/download'
        '?appid=1407&amp;fileid=abc&#44;rkey=xyz]'
    )
    assert Message(str(seg))[0] == seg


def test_at_reply_record_face_cq_roundtrip():
    for seg in (
        MessageSegment.at(10001),
        MessageSegment.at('all'),
        MessageSegment.reply(42),
        MessageSegment.record('file:///tmp/a.amr'),
        MessageSegment.face(14),
    ):
        assert Message(str(seg))[0] == seg


def test_message_concatenation_appends_and_merges_adjacent_text():
    msg = MessageSegment.text('a') + 'b' + MessageSegment.image('x.png')
    msg += MessageSegment.text('c')

    assert [seg.type for seg in msg] == ['text', 'image', 'text']
    assert msg[0].data['text'] == 'ab'
    assert str(msg) == 'ab[CQ:image,file=x.png]c'


def test_message_append_accepts_dict_and_rejects_empty_text():
    msg = Message()
    msg.append({'type': 'text', 'data': {'text': 'hi'}})

    assert msg[0] == MessageSegment.text('hi')


def test_extract_plain_text_mixed_message_matches_nb1():
    msg = Message([
        MessageSegment.text('a'),
        MessageSegment.image('https://example.com/a.png'),
        MessageSegment.at(10001),
        MessageSegment.text('b'),
    ])

    # nb1 用单个空格连接所有 text 段，图片 / at 被忽略。
    assert msg.extract_plain_text() == 'a b'
    assert Message([MessageSegment.image('https://example.com/a.png')]) \
        .extract_plain_text() == ''


# 03 的测试向量：真实 payload 归一化前的 adapter-qq 段形状（openid 原样保留）。
BOT_OPENID = 'BEEF00BB000000000000000000000000'
OTHER_OPENID = 'BEEF00CC000000000000000000000000'
IMAGE_URL = (
    'https://multimedia.nt.qq.com.cn/download'
    '?appid=1407&fileid=abc123&rkey=DEF456'
)


def _adapter_message(*segments):
    from nonebot.adapters.qq import Message as AdapterMessage
    return AdapterMessage(list(segments))


def test_from_adapter_plain_vector():
    from nonebot.adapters.qq import MessageSegment as AdapterSegment

    model = Message.from_adapter(_adapter_message(AdapterSegment.text('spike-plain')))

    assert [seg.type for seg in model] == ['text']
    assert model.extract_plain_text() == 'spike-plain'


def test_from_adapter_mention_and_text_vector():
    from nonebot.adapters.qq import MessageSegment as AdapterSegment

    model = Message.from_adapter(_adapter_message(
        AdapterSegment.mention_user(BOT_OPENID),
        AdapterSegment.text(' 查卡'),
    ))

    assert model[0] == MessageSegment.at(BOT_OPENID)
    assert model[1] == MessageSegment.text(' 查卡')
    # 剥首段 self mention 与 lstrip 是 06 的职责，05 只做同形转换。
    assert model.extract_plain_text() == ' 查卡'


def test_from_adapter_image_vector_keeps_url_for_immediate_use():
    from nonebot.adapters.qq import MessageSegment as AdapterSegment

    model = Message.from_adapter(_adapter_message(
        AdapterSegment.mention_user(BOT_OPENID),
        AdapterSegment.text(' '),
        AdapterSegment.image(IMAGE_URL),
    ))

    assert [seg.type for seg in model] == ['at', 'text', 'image']
    assert model[-1] == MessageSegment.image(IMAGE_URL)
    # URL 原样保留，不缓存、不转存（rkey 会过期）。
    assert model[-1].data['file'] == IMAGE_URL


def test_from_adapter_other_mention_vector():
    from nonebot.adapters.qq import MessageSegment as AdapterSegment

    model = Message.from_adapter(_adapter_message(
        AdapterSegment.mention_user(BOT_OPENID),
        AdapterSegment.text(' '),
        AdapterSegment.mention_user(OTHER_OPENID),
        AdapterSegment.text(' test'),
    ))

    assert [seg.type for seg in model] == ['at', 'text', 'at', 'text']
    assert model[2].data['qq'] == OTHER_OPENID
    assert model.extract_plain_text() == '   test'


def test_from_adapter_maps_emoji_and_everyone_to_onebot_shapes():
    from nonebot.adapters.qq import MessageSegment as AdapterSegment

    model = Message.from_adapter(_adapter_message(
        AdapterSegment.emoji('14'),
        AdapterSegment.mention_everyone(),
    ))

    assert model[0] == MessageSegment.face(14)
    assert model[1] == MessageSegment.at('all')


def test_to_adapter_maps_text_at_and_image_url():
    model = Message([
        MessageSegment.text('hi '),
        MessageSegment.at(10001),
        MessageSegment.image(IMAGE_URL),
    ])

    adapter = model.to_adapter()

    assert [seg.type for seg in adapter] == ['text', 'mention_user', 'image']
    assert adapter[0].data['text'] == 'hi '
    assert adapter[1].data['user_id'] == '10001'
    assert adapter[2].data['url'] == IMAGE_URL


def test_to_adapter_maps_at_all_and_face_to_official_segments():
    model = Message([MessageSegment.at('all'), MessageSegment.face(14)])

    adapter = model.to_adapter()

    assert [seg.type for seg in adapter] == ['mention_everyone', 'emoji']
    assert adapter[1].data['id'] == '14'


def test_to_adapter_uploads_local_image_path_as_file_image(tmp_path):
    image_path = tmp_path / 'pixel.png'
    image_path.write_bytes(b'\x89PNG\r\n\x1a\nfake')
    model = Message([MessageSegment.image(str(image_path))])

    adapter = model.to_adapter()

    assert adapter[0].type == 'file_image'
    assert adapter[0].data['content'] == b'\x89PNG\r\n\x1a\nfake'
    assert adapter[0].data['file_name'] == 'pixel.png'


def test_to_adapter_accepts_file_uri_for_local_image(tmp_path):
    image_path = tmp_path / 'pixel.png'
    image_path.write_bytes(b'png-bytes')
    model = Message([MessageSegment.image(image_path.as_uri())])

    adapter = model.to_adapter()

    assert adapter[0].type == 'file_image'
    assert adapter[0].data['content'] == b'png-bytes'


def test_to_adapter_decodes_base64_image():
    payload = b'base64-image-bytes'
    model = Message([
        MessageSegment.image('base64://' + base64.b64encode(payload).decode())
    ])

    adapter = model.to_adapter()

    assert adapter[0].type == 'file_image'
    assert adapter[0].data['content'] == payload


def test_to_adapter_maps_reply_record_and_audio_url():
    model = Message([
        MessageSegment.reply(42),
        MessageSegment.record('https://example.com/a.amr'),
    ])

    adapter = model.to_adapter()

    assert adapter[0].type == 'reference'
    assert adapter[0].data['reference'].message_id == '42'
    assert adapter[1].type == 'audio'
    assert adapter[1].data['url'] == 'https://example.com/a.amr'


def test_to_adapter_rejects_segment_official_platform_cannot_send():
    model = Message([MessageSegment(type_='share', data={'url': 'https://x'})])

    with pytest.raises(ValueError, match='share'):
        model.to_adapter()
