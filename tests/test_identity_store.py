"""身份映射表与 vuin 分配的规格测试。

所有 openid 都是合成 32 位 hex；期望 vuin 是独立手算的字面量。
数据库 schema 是给 06/11 等后续票的公开契约，所以这里用独立 sqlite 连接断言列名。
"""

import sqlite3

import pytest

from hoshino.identity.store import (
    DEFAULT_DB_PATH,
    IdentityConflictError,
    IdentityStore,
)

OPENID_A = '11111111111111111111111111111111'      # 算法值 180285901
OPENID_B = 'A2B3C4D5E6F708192A3B4C5D6E7F8091'      # 算法值 894544982
OPENID_GROUP = 'DEADBEEFDEADBEEFDEADBEEFDEADBEEF'  # 算法值 416008900
OPENID_C2C = 'FACEFEEDFACEFEEDFACEFEEDFACEFEED'    # 算法值 145700412
OPENID_COLLIDE = '99999999999999999999999999999999'
# md5(OPENID_COLLIDE) 的数字串 = 60712166822652817642；9..18 位候选如下。
COLLIDE_CANDIDATES = [
    607121668,            # 9
    6071216682,           # 10
    60712166822,          # 11
    607121668226,         # 12
    6071216682265,        # 13
    60712166822652,       # 14
    607121668226528,      # 15
    6071216682265281,     # 16
    60712166822652817,    # 17
    607121668226528176,   # 18
]
COLLIDE_9 = COLLIDE_CANDIDATES[0]
COLLIDE_10 = COLLIDE_CANDIDATES[1]


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / 'identity.db'


@pytest.fixture
def store(db_path):
    identity_store = IdentityStore(db_path)
    yield identity_store
    identity_store.close()


def query(db_path, sql, params=()):
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(sql, params).fetchall()
    finally:
        connection.close()


def test_schema_matches_ticket_contract(store, db_path):
    assert [row['name'] for row in query(db_path, 'PRAGMA table_info(identities)')] == [
        'openid', 'vuin', 'type', 'source']
    assert [row['name'] for row in query(db_path, 'PRAGMA table_info(overrides)')] == [
        'openid', 'vuin', 'note']
    tables = {row['name'] for row in query(
        db_path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert 'group_registry' in tables


def test_default_db_path_lives_under_hoshino_home():
    assert DEFAULT_DB_PATH.name.endswith('.sqlite3')
    assert DEFAULT_DB_PATH.parent.name == '.hoshino'


def test_new_openid_gets_documented_algorithm_value(store):
    assert store.openid_to_vuin(OPENID_A) == 180285901
    identity = store.get_identity(OPENID_A)
    assert (identity.vuin, identity.type, identity.source) == (180285901, None, 'algorithm')


def test_same_openid_is_idempotent(store, db_path):
    assert store.openid_to_vuin(OPENID_A) == 180285901
    assert store.openid_to_vuin(OPENID_A) == 180285901
    assert query(db_path, 'SELECT COUNT(*) AS n FROM identities')[0]['n'] == 1


def test_create_false_does_not_allocate(store):
    assert store.openid_to_vuin(OPENID_A, create=False) is None
    assert store.get_identity(OPENID_A) is None


def test_reverse_lookup(store):
    vuin = store.openid_to_vuin(OPENID_A)
    assert store.vuin_to_openid(vuin) == OPENID_A
    assert store.vuin_to_openid(123456789) is None


def test_override_pins_unknown_openid_without_waiting_for_first_message(store, db_path):
    store.set_override(OPENID_A, 777777777, note='超管 pin')
    assert store.openid_to_vuin(OPENID_A, create=False) == 777777777
    assert store.openid_to_vuin(OPENID_A) == 777777777
    identity = store.get_identity(OPENID_A)
    assert (identity.vuin, identity.source) == (777777777, 'override')
    row = query(db_path, 'SELECT vuin, note FROM overrides WHERE openid = ?',
                (OPENID_A,))[0]
    assert (row['vuin'], row['note']) == (777777777, '超管 pin')


def test_override_cannot_steal_a_taken_vuin(store):
    store.openid_to_vuin(OPENID_A)
    store.set_override(OPENID_B, 180285901)
    with pytest.raises(IdentityConflictError):
        store.openid_to_vuin(OPENID_B)


def test_collision_retries_with_a_longer_digit_prefix(store):
    # 用 pin 把 OPENID_COLLIDE 的 9 位候选先占住，再分配时必须退到 10 位。
    store.set_override(OPENID_B, COLLIDE_9)
    assert store.openid_to_vuin(OPENID_B) == COLLIDE_9
    assert store.openid_to_vuin(OPENID_COLLIDE) == COLLIDE_10


def test_collision_exhausts_at_eighteen_digits(store):
    for index, candidate in enumerate(COLLIDE_CANDIDATES):
        squatter = f'{index + 100:032X}'
        store.set_override(squatter, candidate)
        assert store.openid_to_vuin(squatter) == candidate
    with pytest.raises(IdentityConflictError):
        store.openid_to_vuin(OPENID_COLLIDE)


def test_group_registration_marks_group_and_seeds_registry(store):
    vuin = store.register_group(OPENID_GROUP)
    assert vuin == 416008900
    assert store.is_group(vuin) is True
    assert store.group_openids() == [OPENID_GROUP]
    assert store.is_known_group(OPENID_GROUP) is True
    # 幂等
    assert store.register_group(OPENID_GROUP) == vuin
    assert store.group_openids() == [OPENID_GROUP]


def test_group_private_is_not_a_group(store):
    store.add_identity(OPENID_C2C, 145700412, type='group_private', source='gensokyo')
    assert store.is_group(145700412) is False
    assert store.is_known_group(OPENID_C2C) is False


def test_is_group_is_false_for_unknown_vuin(store):
    assert store.is_group(999999999) is False


def test_add_identity_is_idempotent_and_preserves_source(store):
    assert store.add_identity(OPENID_A, 180285901, source='gensokyo') is True
    assert store.add_identity(OPENID_A, 180285901, source='gensokyo') is False
    assert store.get_identity(OPENID_A).source == 'gensokyo'


def test_add_identity_rejects_a_different_vuin_for_a_known_openid(store):
    store.add_identity(OPENID_A, 180285901, source='gensokyo')
    with pytest.raises(IdentityConflictError):
        store.add_identity(OPENID_A, 123456789, source='gensokyo')


def test_add_identity_rejects_a_vuin_owned_by_another_openid(store):
    store.add_identity(OPENID_A, 180285901, source='gensokyo')
    with pytest.raises(IdentityConflictError):
        store.add_identity(OPENID_B, 180285901, source='gensokyo')


def test_vuin_column_is_unique(store, db_path):
    store.add_identity(OPENID_A, 180285901, source='gensokyo')
    connection = sqlite3.connect(db_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO identities (openid, vuin, type, source) VALUES (?, ?, NULL, 'x')",
                (OPENID_B, 180285901))
            connection.commit()
    finally:
        connection.close()


def test_group_registry_seed_is_idempotent(store):
    store.add_identity(OPENID_GROUP, 416008900, type='group', source='gensokyo')
    assert store.seed_group(OPENID_GROUP, source='gensokyo') is True
    assert store.seed_group(OPENID_GROUP, source='gensokyo') is False
    assert store.group_openids() == [OPENID_GROUP]


def test_mappings_survive_reopen(db_path):
    first = IdentityStore(db_path)
    first.openid_to_vuin(OPENID_A)
    first.close()

    second = IdentityStore(db_path)
    try:
        assert second.vuin_to_openid(180285901) == OPENID_A
    finally:
        second.close()
