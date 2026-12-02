"""只读 bbolt 解析的规格测试。

fixture 由 bbolt 官方库写出（见 `scripts/nb2/fixtures/README.md`），不是手写字节：
`ids` 是磁盘叶子页、`config` 是 inline bucket、`bulk` 是多叶子分支页，三条路径都要覆盖。
"""

from pathlib import Path

import pytest

from hoshino.identity.bbolt import BboltError, read_bucket, read_buckets

FIXTURE = Path(__file__).parent / 'fixtures' / 'idmap-synthetic.bolt'

OPENID_GROUP = b'DEADBEEFDEADBEEFDEADBEEFDEADBEEF'
OPENID_C2C = b'FACEFEEDFACEFEEDFACEFEEDFACEFEED'


@pytest.fixture(scope='module')
def snapshot():
    return FIXTURE.read_bytes()


@pytest.fixture(scope='module')
def buckets(snapshot):
    return read_buckets(snapshot)


def test_reads_top_level_bucket_names(buckets):
    assert set(buckets) == {'ids', 'config', 'UserInfo', 'bulk'}


def test_reads_non_inline_leaf_bucket(buckets):
    ids = buckets['ids']
    assert len(ids) == 22
    assert ids[b'11111111111111111111111111111111'] == (180285901).to_bytes(8, 'big')
    assert ids[b'00000000000000000000000000000003'] == (35327958).to_bytes(8, 'big')
    assert ids[b'22222222222222222222222222222222'] == (55711461).to_bytes(8, 'big')


def test_reads_reverse_rows_as_raw_strings(buckets):
    assert buckets['ids'][b'row-180285901'] == b'11111111111111111111111111111111'
    assert buckets['ids'][b'row-35327958'] == b'00000000000000000000000000000003'


def test_reads_inline_bucket(buckets):
    config = buckets['config']
    assert config[b'416008900:type'] == b'group'
    assert config[b'145700412:type'] == b'group_private'
    assert config[b'666000111:type'] == b'group_private'
    assert config[b'DEADBEEFDEADBEEFDEADBEEFDEADBEEF:permit_receive_all_qq_group_messages'] == b'1'


def test_reads_multi_page_branch_bucket(buckets):
    bulk = buckets['bulk']
    assert len(bulk) == 100
    assert bulk[b'bulk-000'] == (0).to_bytes(8, 'big')
    assert bulk[b'bulk-042'] == (42).to_bytes(8, 'big')
    assert bulk[b'bulk-099'] == (99).to_bytes(8, 'big')


def test_reads_userinfo_bucket(buckets):
    userinfo = buckets['UserInfo']
    assert len(userinfo) == 1
    assert b'"nickname":"fixture"' in userinfo[b'11111111111111111111111111111111:180285901']


def test_read_bucket_returns_none_for_unknown_bucket(snapshot):
    assert read_bucket(snapshot, 'nope') is None


def test_read_bucket_matches_read_buckets(snapshot):
    assert read_bucket(snapshot, 'config') == read_buckets(snapshot)['config']


def test_rejects_truncated_file(snapshot):
    with pytest.raises(BboltError):
        read_buckets(snapshot[:1024])


def test_rejects_garbage_meta(snapshot):
    broken = bytearray(snapshot)
    # 两个 meta 页都改坏：只坏一个时 bbolt 本来就应该回退到另一个。
    for offset in (16, 4096 + 16):
        broken[offset:offset + 4] = b'\x00\x00\x00\x00'
    with pytest.raises(BboltError):
        read_buckets(bytes(broken))


def test_reading_does_not_mutate_input(snapshot):
    before = bytes(snapshot)
    read_buckets(snapshot)
    assert snapshot == before
