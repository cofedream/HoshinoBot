"""nb1 触发器链（ticket 08；输入改为 06 的 CQEvent）。

语义按 nb1 原样保留：

- ``prefix``：取第一段 text，``lstrip`` 后做最长前缀匹配；匹配到的前缀写回
  ``event['prefix']``，并把前缀从消息里剥掉（空 text 段删除）；
- ``suffix``：反向 trie 做最长后缀匹配，写回 ``event['suffix']``；
- ``fullmatch``：由 :meth:`hoshino.service.Service.on_fullmatch` 包装成
  “剥掉词后消息只剩一段”的判断（nb1 同形）；
- ``keyword`` / ``rex``：对 ``plain_text`` / ``norm_text`` 匹配；
- 触发器按 ``chain`` 的顺序执行，同一个 handler 完成一条消息后分发器停止，
  ``SwitchException`` 表示继续下一个。

本模块不 import ``hoshino.util``：后者在 nb2 venv 里仍会拉起
``aiocqhttp`` / matplotlib（ticket 13/14 处理）。这里只复制
``normalize_str`` 的三步（NFKC、lower、zh-hans），行为一致且没有重依赖。
"""

from __future__ import annotations

import copy
import re
import unicodedata
from collections import defaultdict
from typing import TYPE_CHECKING, Iterable, List

import pygtrie
import zhconv

import hoshino
from hoshino.typing import CQEvent

if TYPE_CHECKING:
    from hoshino.service import ServiceFunc


def normalize_str(string: str) -> str:
    """与 ``hoshino.util.normalize_str`` 一致：NFKC + 小写 + 简体。"""
    string = unicodedata.normalize('NFKC', string)
    string = string.lower()
    return zhconv.convert(string, 'zh-hans')


def _copy_message(message):
    return copy.deepcopy(message)


class BaseTrigger:
    def add(self, x, sf: "ServiceFunc"):
        raise NotImplementedError

    def find_handler(self, event: CQEvent) -> Iterable["ServiceFunc"]:
        raise NotImplementedError


class PrefixTrigger(BaseTrigger):
    def __init__(self):
        super().__init__()
        self.trie = pygtrie.CharTrie()

    def add(self, prefix: str, sf: "ServiceFunc"):
        prefix_cht = zhconv.convert(prefix, "zh-hant")
        if prefix in self.trie:
            self.trie[prefix].append(sf)
            if prefix_cht != prefix:
                self.trie[prefix_cht].append(sf)
            hoshino.logger.warning(
                f"Prefix trigger `{prefix}` added multiple handlers: "
                f"{sf.__name__}@{sf.sv.name}")
        else:
            self.trie[prefix] = [sf]
            if prefix_cht != prefix:
                self.trie[prefix_cht] = [sf]
            hoshino.logger.debug(f"Succeed to add prefix trigger `{prefix}`")

    def find_handler(self, event: CQEvent) -> Iterable["ServiceFunc"]:
        if not event.message:
            return
        first_msg_seg = event.message[0]
        if first_msg_seg.type != "text":
            return
        first_text = first_msg_seg.data["text"].lstrip()
        item = self.trie.longest_prefix(first_text)
        if not item:
            return

        oldmsg = _copy_message(event.message)
        event["prefix"] = item.key
        first_text = first_text[len(item.key):].lstrip()
        if not first_text and len(event.message) > 1:
            del event.message[0]
        else:
            first_msg_seg.data["text"] = first_text

        for sf in item.value:
            yield sf

        event.message = oldmsg


class SuffixTrigger(BaseTrigger):
    def __init__(self):
        super().__init__()
        self.trie = pygtrie.CharTrie()

    def add(self, suffix: str, sf: "ServiceFunc"):
        suffix_r = suffix[::-1]
        suffix_r_cht = zhconv.convert(suffix_r, "zh-hant")
        if suffix_r in self.trie:
            self.trie[suffix_r].append(sf)
            if suffix_r_cht != suffix_r:
                self.trie[suffix_r_cht].append(sf)
            hoshino.logger.warning(
                f"Suffix trigger `{suffix}` added multi handler: "
                f"`{sf.__name__}`")
        else:
            self.trie[suffix_r] = [sf]
            if suffix_r_cht != suffix_r:
                self.trie[suffix_r_cht] = [sf]
            hoshino.logger.debug(f"Succeed to add suffix trigger `{suffix}`")

    def find_handler(self, event: CQEvent) -> Iterable["ServiceFunc"]:
        if not event.message:
            return
        last_msg_seg = event.message[-1]
        if last_msg_seg.type != "text":
            return
        last_text = last_msg_seg.data["text"].rstrip()
        item = self.trie.longest_prefix(last_text[::-1])
        if not item:
            return

        oldmsg = _copy_message(event.message)
        event["suffix"] = item.key[::-1]
        last_text = last_text[: -len(item.key)].rstrip()
        if not last_text and len(event.message) > 1:
            del event.message[-1]
        else:
            last_msg_seg.data["text"] = last_text

        for sf in item.value:
            yield sf

        event.message = oldmsg


class KeywordTrigger(BaseTrigger):
    def __init__(self):
        super().__init__()
        self.allkw = {}

    def add(self, keyword: str, sf: "ServiceFunc"):
        if sf.normalize_text:
            keyword = normalize_str(keyword)
        if keyword in self.allkw:
            self.allkw[keyword].append(sf)
            hoshino.logger.warning(
                f"Keyword trigger `{keyword}` added multi handler: "
                f"`{sf.__name__}`")
        else:
            self.allkw[keyword] = [sf]
            hoshino.logger.debug(f"Succeed to add keyword trigger `{keyword}`")

    def find_handler(self, event: CQEvent) -> Iterable["ServiceFunc"]:
        for kw, sfs in self.allkw.items():
            for sf in sfs:
                text = _event_text(event, sf.normalize_text)
                if kw in text:
                    yield sf


class RexTrigger(BaseTrigger):
    def __init__(self):
        super().__init__()
        self.allrex = defaultdict(list)

    def add(self, rex: re.Pattern, sf: "ServiceFunc"):
        self.allrex[rex].append(sf)
        hoshino.logger.debug(f"Succeed to add rex trigger `{rex.pattern}`")

    def find_handler(self, event: CQEvent) -> Iterable["ServiceFunc"]:
        for rex, sfs in self.allrex.items():
            for sf in sfs:
                text = _event_text(event, sf.normalize_text)
                match = rex.search(text)
                if match:
                    event["match"] = match
                    yield sf


def _event_text(event: CQEvent, normalize: bool) -> str:
    if normalize:
        text = event.get('norm_text')
        if text is None:
            text = normalize_str(event.get('plain_text') or
                                 event.message.extract_plain_text())
            event['norm_text'] = text
        return text
    text = event.get('plain_text')
    if text is None:
        text = event.message.extract_plain_text()
        event['plain_text'] = text
    return text


class _PlainTextExtractor(BaseTrigger):
    def find_handler(self, event: CQEvent):
        event.plain_text = event.message.extract_plain_text().strip()
        return []


class _TextNormalizer(_PlainTextExtractor):
    def find_handler(self, event: CQEvent):
        super().find_handler(event)
        event.norm_text = normalize_str(event.plain_text)
        return []


prefix = PrefixTrigger()
suffix = SuffixTrigger()
keyword = KeywordTrigger()
rex = RexTrigger()

chain: List[BaseTrigger] = [
    prefix,
    suffix,
    _TextNormalizer(),
    rex,
    keyword,
]


def clear() -> None:
    """清空全部触发器（测试隔离用；生产不在运行时调用）。"""
    prefix.trie.clear()
    suffix.trie.clear()
    keyword.allkw.clear()
    rex.allrex.clear()
