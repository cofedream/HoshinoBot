"""adapter-qq 消息段 ↔ OneBot 同形消息（原 ticket 05 的转换侧）。

实现侧集中在这里，:mod:`hoshino.compat.message` 的 ``to_adapter`` /
``from_adapter`` 只做延迟委托，因此通用消息模型不再 import
``nonebot.adapters.qq``。

转换约定（来自 spike 02）：

- 图片 / 语音：``http(s)`` 走 URL 段；``file://``、裸路径与 ``base64://``
  走 ``file_image`` / ``file_audio``（本地字节上传）；
- ``at`` 走 ``mention_user``（``all`` 走 ``mention_everyone``）；
- ``markdown`` 走 adapter 的 Markdown 段（官方群聊 ``msg_type=2``，用于真 @）；
- 官方平台发不出的段（如 ``share``）抛 ``ValueError``，不静默丢弃；
- 入站图片保留带 ``rkey`` 的 URL（rkey 会过期，调用方必须即时处理）；
- 未识别的入站段退化为同名 CQ 段，避免整条事件因未知段崩掉。
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

from nonebot.adapters.qq import Message as AdapterMessage
from nonebot.adapters.qq import MessageSegment as AdapterMessageSegment

from hoshino.compat.message import Message, MessageSegment

__all__ = [
    'message_from_adapter',
    'message_to_adapter',
    'segment_from_adapter',
    'segment_to_adapter',
]


def segment_to_adapter(segment: MessageSegment) -> AdapterMessageSegment:
    """nb1 同形消息段 → adapter-qq 消息段。"""
    type_ = segment.type
    data = segment.data

    if type_ == 'text':
        return AdapterMessageSegment.text(str(data.get('text', '')))
    if type_ == 'at':
        target = str(data['qq'])
        if target == 'all':
            return AdapterMessageSegment.mention_everyone()
        return AdapterMessageSegment.mention_user(target)
    if type_ == 'face':
        return AdapterMessageSegment.emoji(str(data['id']))
    if type_ == 'markdown':
        return AdapterMessageSegment.markdown(str(data.get('content', '')))
    if type_ == 'image':
        return _attachment_to_adapter('image', str(data['file']))
    if type_ == 'record':
        return _attachment_to_adapter('record', str(data['file']))
    if type_ == 'reply':
        return AdapterMessageSegment.reference(str(data['id']))

    raise ValueError(f'unsupported message segment type: {type_}')


def segment_from_adapter(segment: AdapterMessageSegment) -> MessageSegment:
    """adapter-qq 消息段 → nb1 同形消息段。"""
    type_ = segment.type
    data = segment.data

    if type_ == 'text':
        return MessageSegment.text(str(data.get('text', '')))
    if type_ == 'mention_user':
        return MessageSegment.at(str(data['user_id']))
    if type_ == 'mention_everyone':
        return MessageSegment.at('all')
    if type_ == 'emoji':
        emoji_id = str(data.get('id', ''))
        if emoji_id.isdigit():
            return MessageSegment.face(int(emoji_id))
    if type_ == 'image':
        return MessageSegment.image(str(data['url']))
    if type_ in _ADAPTER_ATTACHMENT_TO_CQ:
        return MessageSegment(type_=_ADAPTER_ATTACHMENT_TO_CQ[type_],
                              data={'file': str(data['url'])})
    if type_ in _ADAPTER_LOCAL_ATTACHMENT_TO_CQ:
        content = bytes(data.get('content') or b'')
        encoded = base64.b64encode(content).decode()
        return MessageSegment(type_=_ADAPTER_LOCAL_ATTACHMENT_TO_CQ[type_],
                              data={'file': 'base64://' + encoded})
    if type_ == 'reference':
        reference = data.get('reference')
        message_id = getattr(reference, 'message_id', reference)
        return MessageSegment.reply(message_id)

    return MessageSegment(type_=type_, data={
        key: _cq_value(value) for key, value in data.items()})


def message_to_adapter(message: Message) -> AdapterMessage:
    """nb1 同形消息 → adapter-qq 消息。"""
    result = AdapterMessage()
    for segment in message:
        result.append(segment_to_adapter(segment))
    return result


def message_from_adapter(message: Any) -> Message:
    """adapter-qq 消息 → nb1 同形消息。"""
    if isinstance(message, str):
        return Message(message)

    result = Message()
    for segment in message:
        result.append(segment_from_adapter(segment))
    return result


def _attachment_to_adapter(segment_type: str, file: str) -> AdapterMessageSegment:
    """图片 / 语音的 URL 或本地字节 → adapter-qq 附件段。"""
    is_image = segment_type == 'image'

    if file.startswith('base64://'):
        content = base64.b64decode(file[len('base64://'):])
        factory = (AdapterMessageSegment.file_image if is_image
                   else AdapterMessageSegment.file_audio)
        return factory(content)

    if file.startswith(('http://', 'https://')):
        factory = (AdapterMessageSegment.image if is_image
                   else AdapterMessageSegment.audio)
        return factory(file)

    if file.startswith('file://'):
        file = url2pathname(urlparse(file).path)

    factory = (AdapterMessageSegment.file_image if is_image
               else AdapterMessageSegment.file_audio)
    return factory(Path(file))


_ADAPTER_ATTACHMENT_TO_CQ = {
    'audio': 'record',
    'video': 'video',
    'file': 'file',
}

_ADAPTER_LOCAL_ATTACHMENT_TO_CQ = {
    'file_image': 'image',
    'file_audio': 'record',
    'file_video': 'video',
    'file_file': 'file',
}


def _cq_value(value: Any) -> str:
    if isinstance(value, bytes):
        return base64.b64encode(value).decode()
    return str(value)
