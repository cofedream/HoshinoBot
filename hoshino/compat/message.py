"""nb1 同形的消息模型与 CQ 编解码（ticket 05）。

插件的三万余行代码建立在 nb1（aiocqhttp）的 ``Message`` /
``MessageSegment`` 上：``MessageSegment.image()``、
``ev.message.extract_plain_text()``、裸 CQ 码字符串、``R.img().cqcode``。
nb2 的 ``Message`` 语义不同，这里提供一份「同形」实现。

设计约束：

- 对外保持 OneBot v11 形状（见 ADR-0002）；插件代码 0 改动。
- **本模块不 import 任何 adapter**：``to_adapter`` / ``from_adapter`` 延迟
  委托给 :mod:`hoshino.compat.qq.messages`，平台知识集中在
  ``hoshino/compat/qq/``。
- 图片的 ``rkey`` 会过期：入站只做即时转换，不缓存 URL。
"""

import re
from typing import Any, Dict, Iterable, Optional, Tuple, Union

__all__ = ['escape', 'unescape', 'MessageSegment', 'Message']


def escape(s: str, *, escape_comma: bool = True) -> str:
    """对字符串进行 CQ 码转义。

    ``escape_comma`` 控制是否转义逗号（``,``）；纯文本段不转义逗号，
    与 nb1 一致。
    """
    s = s.replace('&', '&amp;') \
        .replace('[', '&#91;') \
        .replace(']', '&#93;')
    if escape_comma:
        s = s.replace(',', '&#44;')
    return s


def unescape(s: str) -> str:
    """对字符串进行 CQ 码去转义。"""
    return s.replace('&#44;', ',') \
        .replace('&#91;', '[') \
        .replace('&#93;', ']') \
        .replace('&amp;', '&')


def _optionally_strfy(x: Optional[Any]) -> Optional[str]:
    if x is not None:
        if isinstance(x, bool):
            x = int(x)  # turn boolean to 0/1
        x = str(x)
    return x


def _remove_optional(d: Dict[str, Optional[str]]) -> Dict[str, str]:
    """改变原参数。"""
    for k in tuple(d.keys()):
        if d[k] is None:
            del d[k]
    return d  # type: ignore


class MessageSegment(dict):
    """消息段，即表示成字典的 CQ 码。

    与 nb1 相同：可判等、可相加、``str()`` 得到 CQ 码字符串。
    """

    def __init__(self,
                 d: Optional[Dict[str, Any]] = None,
                 *,
                 type_: Optional[str] = None,
                 data: Optional[Dict[str, str]] = None):
        super().__init__()
        if isinstance(d, dict) and d.get('type'):
            self.update(d)
        elif type_:
            self.type = type_
            self.data = data
        else:
            raise ValueError('the "type" field cannot be None or empty')

    def __getitem__(self, item):
        if item not in ('type', 'data'):
            raise KeyError(f'the key "{item}" is not allowed')
        return super().__getitem__(item)

    def __setitem__(self, key, value):
        if key not in ('type', 'data'):
            raise KeyError(f'the key "{key}" is not allowed')
        return super().__setitem__(key, value)

    def __delitem__(self, key):
        raise NotImplementedError

    @property
    def type(self) -> str:
        """消息段类型，即 CQ 码功能名。"""
        return self['type']

    @type.setter
    def type(self, type_: str):
        self['type'] = type_

    @property
    def data(self) -> Dict[str, str]:
        """消息段数据（值未经 CQ 码转义）。"""
        return self['data']

    @data.setter
    def data(self, data: Optional[Dict[str, str]]):
        self['data'] = data or {}

    def __str__(self):
        if self.type == 'text':
            return escape(self.data.get('text', ''), escape_comma=False)

        params = ','.join(
            '{}={}'.format(k, escape(str(v))) for k, v in self.data.items())
        if params:
            params = ',' + params
        return '[CQ:{type}{params}]'.format(type=self.type, params=params)

    def __eq__(self, other):
        if not isinstance(other, MessageSegment):
            return False
        return self.type == other.type and self.data == other.data

    def __iadd__(self, other):
        raise NotImplementedError

    def __add__(self, other: Any) -> 'Message':
        return Message(self).__add__(other)

    def __radd__(self, other: Any) -> 'Message':
        return Message(self).__radd__(other)

    def to_adapter(self):
        """nb1 同形消息段 → adapter 消息段（实现见 ``compat/qq/messages.py``）。

        图片 / 语音：``http(s)`` 走 URL 段；``file://``、裸路径与
        ``base64://`` 走 ``file_image`` / ``file_audio``（本地字节上传）。
        ``at`` 走 ``mention_user``（``all`` 走 ``mention_everyone``）。
        官方平台发不出的段（如 ``share``）抛 ``ValueError``，不静默丢弃。
        """
        from .qq.messages import segment_to_adapter

        return segment_to_adapter(self)

    @classmethod
    def from_adapter(cls, segment) -> 'MessageSegment':
        """adapter 消息段 → nb1 同形消息段（实现见 ``compat/qq/messages.py``）。

        入站图片保留带 ``rkey`` 的 URL（rkey 会过期，调用方必须即时处理）。
        未识别的段退化为同名 CQ 段，避免整条事件因未知段崩掉；出站时
        再由 :meth:`to_adapter` 决定是否支持。
        """
        from .qq.messages import segment_from_adapter

        return segment_from_adapter(segment)

    @staticmethod
    def text(text: str) -> 'MessageSegment':
        """纯文本。"""
        return MessageSegment(type_='text', data={'text': text})

    @staticmethod
    def record(file: str,
               magic: Optional[bool] = None,
               cache: Optional[bool] = None,
               proxy: Optional[bool] = None,
               timeout: Optional[int] = None) -> 'MessageSegment':
        """语音。"""
        return MessageSegment(type_='record',
                              data=_remove_optional({
                                  'file': file,
                                  'magic': _optionally_strfy(magic),
                                  'cache': _optionally_strfy(cache),
                                  'proxy': _optionally_strfy(proxy),
                                  'timeout': _optionally_strfy(timeout),
                              }))

    @staticmethod
    def reply(id_: int) -> 'MessageSegment':
        """回复时引用消息。"""
        return MessageSegment(type_='reply', data={'id': str(id_)})

    @staticmethod
    def face(id_: int) -> 'MessageSegment':
        """QQ 表情。"""
        return MessageSegment(type_='face', data={'id': str(id_)})

    @staticmethod
    def at(user_id: Union[int, str]) -> 'MessageSegment':
        """@某人。"""
        return MessageSegment(type_='at', data={'qq': str(user_id)})

    @staticmethod
    def image(file: str,
              destruct: Optional[bool] = None,
              type: Optional[str] = None,
              cache: Optional[bool] = None,
              proxy: Optional[bool] = None,
              timeout: Optional[int] = None) -> 'MessageSegment':
        """图片。"""
        return MessageSegment(type_='image',
                              data=_remove_optional({
                                  'file': file,
                                  'type': _optionally_strfy(type),
                                  'cache': _optionally_strfy(cache),
                                  'proxy': _optionally_strfy(proxy),
                                  'timeout': _optionally_strfy(timeout),
                                  'destruct': _optionally_strfy(destruct),
                              }))


class Message(list):
    """消息，即消息段列表。"""

    def __init__(self, msg: Any = None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if isinstance(msg, (list, str)):
            self.extend(msg)
        elif isinstance(msg, dict):
            self.append(msg)
        elif msg is not None:
            raise ValueError('the msg argument is not recognized')

    @classmethod
    def from_adapter(cls, message: Any) -> 'Message':
        """adapter 消息 → nb1 同形消息（实现见 ``compat/qq/messages.py``）。"""
        from .qq.messages import message_from_adapter

        return message_from_adapter(message)

    def to_adapter(self):
        """nb1 同形消息 → adapter 消息（实现见 ``compat/qq/messages.py``）。"""
        from .qq.messages import message_to_adapter

        return message_to_adapter(self)

    @staticmethod
    def _split_iter(msg_str: str) -> Iterable[MessageSegment]:
        def iter_function_name_and_extra() -> Iterable[Tuple[str, str]]:
            text_begin = 0
            for cqcode in re.finditer(
                    r'\[CQ:(?P<type>[a-zA-Z0-9-_.]+)'
                    r'(?P<params>'
                    r'(?:,[a-zA-Z0-9-_.]+=[^,\]]*)*'
                    r'),?\]',
                    msg_str,
            ):
                yield 'text', msg_str[text_begin:cqcode.pos + cqcode.start()]
                text_begin = cqcode.pos + cqcode.end()
                yield cqcode.group('type'), cqcode.group('params').lstrip(',')
            yield 'text', msg_str[text_begin:]

        for function_name, extra in iter_function_name_and_extra():
            if function_name == 'text':
                if extra:
                    # only yield non-empty text segment
                    yield MessageSegment(type_=function_name,
                                         data={'text': unescape(extra)})
            else:
                data = {
                    k: unescape(v) for k, v in map(
                        lambda x: x.split('=', maxsplit=1),
                        filter(lambda x: x, (
                            x.lstrip() for x in extra.split(','))),
                    )
                }
                yield MessageSegment(type_=function_name, data=data)

    def __str__(self):
        return ''.join(str(seg) for seg in self)

    def __iadd__(self, other: Any) -> 'Message':
        if isinstance(other, Message):
            self.extend(other)
        elif isinstance(other, MessageSegment):
            self.append(other)
        elif isinstance(other, list):
            self.extend(map(MessageSegment, other))
        elif isinstance(other, dict):
            self.append(MessageSegment(other))
        elif isinstance(other, str):
            self.extend(Message._split_iter(other))
        else:
            raise ValueError('the addend is not a message')
        return self

    def __add__(self, other: Any) -> 'Message':
        result = Message(self)
        result.__iadd__(other)
        return result

    def __radd__(self, other: Any) -> 'Message':
        try:
            result = Message(other)
            return result.__add__(self)
        except ValueError:
            raise ValueError('the left addend is not a message')

    def append(self, obj: Any) -> 'Message':
        if isinstance(obj, MessageSegment):
            if self and self[-1].type == 'text' and obj.type == 'text':
                self[-1].data['text'] += obj.data['text']
            elif obj.type != 'text' or obj.data['text'] or not self:
                super().append(obj)
            else:
                raise ValueError('the object is not a proper message segment')
        else:
            self.append(MessageSegment(obj))
        return self

    def extend(self, msg: Iterable[Any]) -> 'Message':
        if isinstance(msg, str):
            msg = self._split_iter(msg)
        for seg in msg:
            self.append(seg)
        return self

    def reduce(self) -> None:
        """化简消息：合并相邻纯文本消息段。"""
        idx = 0
        while idx < len(self):
            if idx > 0 and \
                    self[idx - 1].type == 'text' and self[idx].type == 'text':
                self[idx - 1].data['text'] += self[idx].data['text']
                del self[idx]
            else:
                idx += 1

    def extract_plain_text(self, reduce: bool = False) -> str:
        """提取所有纯文本段，按 nb1 语义用单个空格连接。"""
        if reduce:
            self.reduce()

        result = ''
        for seg in self:
            if seg.type == 'text':
                result += ' ' + seg.data['text']
        if result:
            result = result[1:]
        return result
