"""ticket 05：R.img() 在 file / http / base64 三种 RES_PROTOCOL 下各产出一条可用消息。

nb2 venv 尚未安装 Pillow（插件依赖留给模块票），所以这里用最小 PNG 字节，
并验证 `R.img().open()` 之外的路径不依赖 PIL。
"""

import base64

import pytest

import hoshino.config
from hoshino import R
from hoshino.compat.message import Message, MessageSegment

# 1x1 PNG，避免测试依赖 Pillow。
PNG_BYTES = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8'
    'z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
)


@pytest.fixture
def res_tree(tmp_path, monkeypatch):
    root = tmp_path / 'res'
    (root / 'img').mkdir(parents=True)
    path = root / 'img' / 'pixel.png'
    path.write_bytes(PNG_BYTES)
    monkeypatch.setattr(hoshino.config, 'RES_DIR', str(root))
    return root, path


def _use_protocol(monkeypatch, protocol):
    monkeypatch.setattr(hoshino.config, 'RES_PROTOCOL', protocol)
    monkeypatch.setattr(
        hoshino.config, 'RES_URL', 'http://127.0.0.1:5000/static/')


def test_http_protocol_yields_url_image(res_tree, monkeypatch):
    _use_protocol(monkeypatch, 'http')

    seg = R.img('pixel.png').cqcode

    assert seg.type == 'image'
    assert seg.data['file'] == 'http://127.0.0.1:5000/static/img/pixel.png'


def test_file_protocol_yields_file_uri_and_can_be_sent(res_tree, monkeypatch):
    _, path = res_tree
    _use_protocol(monkeypatch, 'file')

    seg = R.img('pixel.png').cqcode

    # 与 nb1 相同：'file:///' + abspath。
    assert seg.data['file'] == 'file:///' + str(path)
    adapter = Message([seg]).to_adapter()
    assert adapter[0].type == 'file_image'
    assert adapter[0].data['content'] == PNG_BYTES


def test_base64_protocol_embeds_png_bytes_and_can_be_sent(res_tree, monkeypatch):
    _use_protocol(monkeypatch, 'base64')

    seg = R.img('pixel.png').cqcode

    assert seg.type == 'image'
    assert seg.data['file'].startswith('base64://')
    payload = base64.b64decode(seg.data['file'][len('base64://'):])
    assert payload == PNG_BYTES

    adapter = Message([seg]).to_adapter()
    assert adapter[0].type == 'file_image'
    assert adapter[0].data['content'] == PNG_BYTES


def test_base64_protocol_missing_resource_falls_back_to_text(res_tree, monkeypatch):
    _use_protocol(monkeypatch, 'base64')

    seg = R.img('missing.png').cqcode

    # nb1 行为：读图失败时发 '[图片出错]' 文本，而不是抛给调用方。
    assert seg == MessageSegment.text('[图片出错]')
