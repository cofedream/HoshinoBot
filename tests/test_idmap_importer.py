"""Gensokyo idmap 导入器的规格测试。

fixture 是合成 bbolt（见 `scripts/nb2/fixtures/`），不含真实数据；真实库只在
一次性只读 dry-run 里验证（见 ticket 10 报告），不进单测。
"""

import hashlib
import re
from pathlib import Path

import pytest

PINNED_OPENID = 'A' * 32

from hoshino.identity.algorithm import GensokyoMd5Algorithm
from hoshino.identity.importer import (
    DEFAULT_OVERRIDES,
    ApplyReport,
    ImportPlan,
    Snapshot,
    SnapshotError,
    apply_plan,
    build_plan,
    dump_ids_tsv,
    format_plan,
    parse_snapshot,
    read_snapshot,
)
from hoshino.identity.store import IdentityConflictError, IdentityStore

FIXTURE = Path(__file__).parent / 'fixtures' / 'idmap-synthetic.bolt'

OPENID_A = '11111111111111111111111111111111'      # 180285901
OPENID_B = 'A2B3C4D5E6F708192A3B4C5D6E7F8091'      # 894544982
OPENID_GROUP = 'DEADBEEFDEADBEEFDEADBEEFDEADBEEF'  # 416008900, type=group
OPENID_C2C = 'FACEFEEDFACEFEEDFACEFEEDFACEFEED'    # 145700412, type=group_private
OPENID_PINNED = 'C0FFEE00C0FFEE00C0FFEE00C0FFEE00'  # 算法 674819404，被 pin 到 777777777
OPENID_LEADING_ZERO = '00000000000000000000000000000003'  # 35327958
ORPHAN_1 = '666000111'
ORPHAN_2 = '666000222'


class FakeAlgorithm:
    """按 openid 返回固定候选序列，用于证明 build_plan 只依赖接缝。"""

    def __init__(self, candidates_by_openid):
        self.candidates_by_openid = candidates_by_openid

    def candidates(self, raw_id):
        yield from self.candidates_by_openid.get(raw_id, [])


@pytest.fixture(scope='module')
def snapshot():
    return read_snapshot(FIXTURE)


@pytest.fixture(scope='module')
def plan(snapshot):
    # fixture 里的 pin：C0FFEE… 的算法值 674819404 被锚定到 777777777。
    return build_plan(snapshot, overrides={OPENID_PINNED: 777777777})


@pytest.fixture
def store(tmp_path):
    identity_store = IdentityStore(tmp_path / 'identity.db')
    yield identity_store
    identity_store.close()


def test_snapshot_reads_forward_and_reverse_buckets(snapshot):
    assert snapshot.entries[OPENID_A] == 180285901
    assert snapshot.reverse[180285901] == OPENID_A
    assert snapshot.reverse[35327958] == OPENID_LEADING_ZERO
    assert snapshot.types[416008900] == 'group'
    assert snapshot.types[145700412] == 'group_private'
    assert snapshot.permits == {OPENID_GROUP}


def test_no_default_override_in_public_repo():
    assert DEFAULT_OVERRIDES == {}


def test_plan_counts_match_fixture(plan):
    assert plan.importable_count == 9
    assert plan.dropped_count == 2
    assert plan.override_count == 1
    assert [key for key, _value in plan.dropped] == [ORPHAN_1, ORPHAN_2]


def test_plan_drops_numeric_orphans_and_keeps_openids(plan):
    openids = {item.openid for item in plan.valid}
    assert OPENID_A in openids
    assert OPENID_LEADING_ZERO in openids
    assert ORPHAN_1 not in openids and ORPHAN_2 not in openids
    assert all(re.fullmatch(r'[0-9A-Fa-f]{32}', item.openid) for item in plan.valid)


def test_plan_applies_override_and_keeps_raw_value_for_audit(plan):
    pinned = [item for item in plan.valid if item.openid == OPENID_PINNED][0]
    assert (pinned.vuin, pinned.source, pinned.pinned) == (777777777, 'override', True)
    assert plan.overrides_applied == [(OPENID_PINNED, 674819404, 777777777)]


def test_plan_reads_types_from_config_by_vuin(plan):
    by_openid = {item.openid: item for item in plan.valid}
    assert by_openid[OPENID_GROUP].type == 'group'
    assert by_openid[OPENID_C2C].type == 'group_private'
    assert by_openid[OPENID_A].type is None
    assert plan.type_counts['group'] == 1
    assert plan.type_counts['group_private'] == 1
    assert plan.type_counts['未知'] == 7


def test_plan_reports_config_type_entries_without_identity(plan):
    assert plan.unmatched_types == [(666000111, 'group_private')]


def test_plan_reverse_check_is_clean(plan):
    assert plan.reverse_missing == []
    assert plan.reverse_mismatch == []


def test_plan_recomputes_the_algorithm_for_unpinned_openids(plan):
    # 9 条里 1 条被 pin，其余 8 条必须与快照里的算法值一致。
    assert plan.algorithm_checked == 8
    assert plan.algorithm_mismatch == []
    assert '算法复现: 8/8 条与快照一致' in format_plan(plan)


def test_plan_reports_algorithm_drift_as_a_warning():
    # 快照值不在候选序列内时，导入仍以快照为准，但必须报警。
    snapshot = Snapshot(entries={OPENID_A: 180285901, OPENID_B: 123456789})
    plan = build_plan(snapshot)
    assert plan.algorithm_checked == 2
    assert plan.algorithm_mismatch == [OPENID_B]
    assert '算法漂移告警' in format_plan(plan)


def test_plan_accepts_a_longer_retry_candidate():
    # 9 位候选被占用时 Gensokyo 会存 10 位值；它仍在候选序列内，不算漂移。
    candidates = list(GensokyoMd5Algorithm().candidates(OPENID_B))
    plan = build_plan(Snapshot(entries={OPENID_B: candidates[1]}))
    assert plan.algorithm_mismatch == []


def test_plan_uses_an_injected_algorithm_for_the_drift_check():
    plan = build_plan(
        Snapshot(entries={OPENID_B: 123456789}),
        algorithm=FakeAlgorithm({OPENID_B: [123456789]}),
    )
    assert plan.algorithm_checked == 1
    assert plan.algorithm_mismatch == []


def test_plan_flags_a_value_outside_an_injected_algorithms_candidates():
    plan = build_plan(
        Snapshot(entries={OPENID_A: 180285901}),
        algorithm=FakeAlgorithm({OPENID_A: [987654321]}),
    )
    assert plan.algorithm_mismatch == [OPENID_A]


def test_plan_rejects_an_algorithm_without_candidates():
    with pytest.raises(TypeError):
        build_plan(Snapshot(entries={}), algorithm=object())


def test_format_plan_prints_the_ticket_counts(plan):
    text = format_plan(plan)
    assert re.search(r'将导入 9 条、丢弃 2 条、override 1 条', text)
    assert '群注册表种子 1 条' in text


def test_format_plan_lists_unmatched_type_by_vuin_not_openid(plan):
    # 报告里只出现 vuin，不出现 openid。
    text = format_plan(plan)
    assert '666000111' in text
    assert OPENID_A not in text


def test_apply_writes_identities_reverse_and_group_seed(store, plan):
    report = apply_plan(store, plan)
    assert report.inserted == 9
    assert report.unchanged == 0
    assert report.groups_seeded == 1
    assert store.vuin_to_openid(180285901) == OPENID_A
    assert store.vuin_to_openid(777777777) == OPENID_PINNED
    assert store.vuin_to_openid(674819404) is None
    assert store.openid_to_vuin(OPENID_GROUP) == 416008900
    assert store.is_group(416008900) is True
    assert store.is_group(145700412) is False
    assert store.group_openids() == [OPENID_GROUP]
    assert store.vuin_to_openid(999000111) is None  # 孤儿没有进库
    assert store.get_identity(ORPHAN_1) is None


def test_apply_writes_default_override_row(store, plan):
    apply_plan(store, plan)
    assert store.get_override(OPENID_PINNED) == 777777777
    assert store.get_override(PINNED_OPENID) is None


def test_apply_is_idempotent(store, plan):
    first = apply_plan(store, plan)
    second = apply_plan(store, plan)
    assert first.inserted == 9
    assert second.inserted == 0
    assert second.unchanged == 9
    assert second.groups_seeded == 0


def test_apply_writes_override_rows_even_for_absent_openid(store):
    # ticket 11 会先采集 openid 再写 override；导入器必须把 override 表持久化。
    plan = build_plan(
        Snapshot(entries={}, reverse={}),
        overrides={'ABCDEF0123456789ABCDEF0123456789': 123456789},
    )
    report = apply_plan(store, plan)
    assert report.overrides_written == 1  # 只有本次新增（公开仓库不硬编码默认 pin）
    assert store.get_override('ABCDEF0123456789ABCDEF0123456789') == 123456789
    assert report.inserted == 0


def test_apply_refuses_plan_with_conflicts(store):
    entries = {OPENID_A: 180285901, OPENID_B: 894544982}
    plan = build_plan(Snapshot(entries=entries), overrides={OPENID_A: 894544982})
    assert plan.conflicts
    with pytest.raises(IdentityConflictError):
        apply_plan(store, plan)


def test_build_plan_rejects_unknown_key_shape():
    data = FIXTURE.read_bytes()
    # 正常 fixture 能解析；把 ids 的某个 key 换成 isolation 形状不在单测里伪造字节，
    # 这里直接测 build_plan 对未知 key 的拒绝。
    snapshot = parse_snapshot(data)
    snapshot = Snapshot(entries={**snapshot.entries, '4011264549:ABCDEF':
                                123})  # type: ignore[arg-type]
    with pytest.raises(SnapshotError):
        build_plan(snapshot)


def test_read_snapshot_does_not_touch_source(tmp_path):
    source = tmp_path / 'source.db'
    source.write_bytes(FIXTURE.read_bytes())
    before = source.read_bytes()
    before_stat = source.stat()

    read_snapshot(source)

    assert source.read_bytes() == before
    after_stat = source.stat()
    assert (after_stat.st_size, after_stat.st_mtime_ns) == (
        before_stat.st_size, before_stat.st_mtime_ns)


def test_snapshot_records_sha256(snapshot):
    assert snapshot.sha256 == hashlib.sha256(FIXTURE.read_bytes()).hexdigest()


def test_dump_ids_tsv_matches_go_dump_shape(snapshot):
    lines = dump_ids_tsv(snapshot).splitlines()
    assert len(lines) == 22
    assert f'{OPENID_A}\tI:180285901' in lines
    assert f'row-35327958\tS:{OPENID_LEADING_ZERO}' in lines
    assert lines == sorted(lines)


def test_read_snapshot_rejects_missing_file(tmp_path):
    with pytest.raises(SnapshotError):
        read_snapshot(tmp_path / 'nope.db')
