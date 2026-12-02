"""纯 Python 的 bbolt 只读解析（只覆盖导入器需要的部分）。

为什么不直接依赖 bbolt 客户端：nb2 运行环境没有 Go 工具链，导入器必须在冻结窗口内
可重复运行，所以只读一个**快照字节流**。这里不实现写、事务、freelist 或 page 缓存，
只做三件事：选 meta 页、从 root bucket 遍历 B 树、把叶子项按字节返回。

格式事实（bbolt 1.3.x）：

- 文件由固定大小的 page 组成；page 0/1 是 meta，取 `txid` 较大且校验和正确的那个。
- page 头 16 字节：`id:u64, flags:u16, count:u16, overflow:u32`。
- meta 从 page 头之后开始：`magic:u32=0xED0CDAED, version:u32=2, pageSize:u32,
  flags:u32, root{bucket pgid:u64, sequence:u64}, freelist:u64, pgid:u64,
  txid:u64, checksum:u64`；checksum 是前 56 字节的 FNV-1a 64。
- branch 元素 16 字节：`pos:u32, ksize:u32, pgid:u64`；leaf 元素 16 字节：
  `flags:u32, pos:u32, ksize:u32, vsize:u32`，`pos` 相对元素自身。
- 子 bucket 的 value 前 16 字节是 `root pgid:u64, sequence:u64`；`root == 0` 表示
  inline bucket——单张叶子页内嵌在 value 第 16 字节之后。

只读：函数只接受 `bytes`，不做任何文件写入。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Iterator

MAGIC = 0xED0CDAED
VERSION = 2

BRANCH_PAGE_FLAG = 0x01
LEAF_PAGE_FLAG = 0x02
BUCKET_LEAF_FLAG = 0x01

PAGE_HEADER_SIZE = 16
META_OFFSET = PAGE_HEADER_SIZE
META_SIZE = 64
META_CHECKSUM_SIZE = 56  # struct 中 checksum 字段之前的字节数

DEFAULT_PAGE_SIZE = 4096
MIN_PAGE_SIZE = 1024
MAX_PAGE_SIZE = 65536

_FNV_OFFSET = 0xcbf29ce484222325
_FNV_PRIME = 0x100000001b3
_U64_MASK = 0xFFFFFFFFFFFFFFFF


class BboltError(ValueError):
    """快照不是可解析的 bbolt 文件（截断、meta 损坏、页越界等）。"""


@dataclass(frozen=True)
class _Meta:
    page_size: int
    root: int
    txid: int


def _fnv1a64(data: bytes) -> int:
    value = _FNV_OFFSET
    for byte in data:
        value = ((value ^ byte) * _FNV_PRIME) & _U64_MASK
    return value


def _read_meta_at(data: bytes, page_offset: int) -> _Meta | None:
    if page_offset + META_OFFSET + META_SIZE > len(data):
        return None
    magic, version, page_size, _flags = struct.unpack_from(
        '<IIII', data, page_offset + META_OFFSET)
    if magic != MAGIC or version != VERSION:
        return None
    if not MIN_PAGE_SIZE <= page_size <= MAX_PAGE_SIZE or page_size & (page_size - 1):
        return None
    root, _sequence = struct.unpack_from('<QQ', data, page_offset + META_OFFSET + 16)
    txid, = struct.unpack_from('<Q', data, page_offset + META_OFFSET + 48)
    checksum, = struct.unpack_from('<Q', data, page_offset + META_OFFSET + META_CHECKSUM_SIZE)
    expected = _fnv1a64(
        data[page_offset + META_OFFSET:
             page_offset + META_OFFSET + META_CHECKSUM_SIZE])
    if checksum != expected:
        return None
    return _Meta(page_size=page_size, root=root, txid=txid)


def _read_meta(data: bytes) -> _Meta:
    first = _read_meta_at(data, 0)
    page_size = first.page_size if first is not None else DEFAULT_PAGE_SIZE
    second = _read_meta_at(data, page_size)
    metas = [meta for meta in (first, second) if meta is not None]
    if not metas:
        raise BboltError('bbolt meta 页缺失或损坏（magic/checksum 校验失败）')
    return max(metas, key=lambda meta: meta.txid)


class _Reader:
    def __init__(self, data: bytes):
        if not data:
            raise BboltError('快照为空')
        self.data = data
        self.meta = _read_meta(data)
        self.page_size = self.meta.page_size
        self._visited: set[int] = set()

    def _page_header(self, pgid: int) -> tuple[int, int, int]:
        offset = pgid * self.page_size
        if offset < 0 or offset + PAGE_HEADER_SIZE > len(self.data):
            raise BboltError(f'page {pgid} 越界（文件长度 {len(self.data)}）')
        _pid, flags, count, _overflow = struct.unpack_from(
            '<QHHI', self.data, offset)
        return offset, flags, count

    def _leaf_entries_at(self, page_offset: int) -> Iterator[tuple[bytes, bytes, int, int]]:
        _pid, flags, count, _overflow = struct.unpack_from(
            '<QHHI', self.data, page_offset)
        if not flags & LEAF_PAGE_FLAG:
            raise BboltError(f'inline bucket 页不是叶子页（flags=0x{flags:x}）')
        yield from self._leaf_elements(page_offset, count)

    def _leaf_elements(self, page_offset: int,
                       count: int) -> Iterator[tuple[bytes, bytes, int, int]]:
        elements = page_offset + PAGE_HEADER_SIZE
        for index in range(count):
            element = elements + index * 16
            if element + 16 > len(self.data):
                raise BboltError('leaf 元素越界')
            flags, pos, ksize, vsize = struct.unpack_from('<IIII', self.data, element)
            key_offset = element + pos
            value_offset = key_offset + ksize
            end = value_offset + vsize
            if key_offset < 0 or end > len(self.data):
                raise BboltError('leaf key/value 越界')
            key = self.data[key_offset:value_offset]
            value = self.data[value_offset:end]
            yield key, value, flags, value_offset

    def _walk(self, pgid: int) -> Iterator[tuple[bytes, bytes, int, int]]:
        if pgid in self._visited:
            raise BboltError(f'page {pgid} 重复访问，快照可能有环')
        self._visited.add(pgid)
        offset, flags, count = self._page_header(pgid)
        if flags & LEAF_PAGE_FLAG:
            yield from self._leaf_elements(offset, count)
        elif flags & BRANCH_PAGE_FLAG:
            elements = offset + PAGE_HEADER_SIZE
            for index in range(count):
                element = elements + index * 16
                if element + 16 > len(self.data):
                    raise BboltError('branch 元素越界')
                _pos, _ksize, child = struct.unpack_from('<IIQ', self.data, element)
                yield from self._walk(child)
        else:
            raise BboltError(f'page {pgid} 既不是叶子也不是分支页（flags=0x{flags:x}）')

    def bucket_entries(self, root: int) -> dict[bytes, bytes]:
        entries: dict[bytes, bytes] = {}
        for key, value, flags, _offset in self._walk(root):
            if flags & BUCKET_LEAF_FLAG:
                raise BboltError(f'桶内出现嵌套 bucket：{key!r}')
            entries[key] = value
        return entries

    def _sub_bucket(self, value: bytes, value_offset: int) -> dict[bytes, bytes]:
        if len(value) < 16:
            raise BboltError('bucket value 不足 16 字节')
        sub_root, _sequence = struct.unpack_from('<QQ', value, 0)
        if sub_root == 0:
            # inline bucket：单张叶子页嵌在 value 第 16 字节之后。
            entries: dict[bytes, bytes] = {}
            for key, item, flags, _offset in self._leaf_entries_at(value_offset + 16):
                if flags & BUCKET_LEAF_FLAG:
                    raise BboltError(f'inline 桶内出现嵌套 bucket：{key!r}')
                entries[key] = item
            return entries
        return self.bucket_entries(sub_root)


def read_buckets(data: bytes) -> dict[str, dict[bytes, bytes]]:
    """返回全部顶层 bucket：`{bucket 名: {key: value}}`。"""
    reader = _Reader(data)
    entries = reader._walk(reader.meta.root)
    buckets: dict[str, dict[bytes, bytes]] = {}
    for name, value, flags, value_offset in entries:
        if not flags & BUCKET_LEAF_FLAG:
            raise BboltError(f'root bucket 下出现非 bucket 项：{name!r}')
        buckets[name.decode('utf-8')] = reader._sub_bucket(value, value_offset)
    return buckets


def read_bucket(data: bytes, name: str) -> dict[bytes, bytes] | None:
    """只读取指定顶层 bucket；不存在时返回 `None`。"""
    return read_buckets(data).get(name)
