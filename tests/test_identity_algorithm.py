"""`IdAlgorithm` 接缝与 `IdentityStore` 注入的规格测试（ticket 20）。

用 FakeAlgorithm 证明存储层只依赖“候选序列”，判重仍由反向表 / override 负责；
默认实现必须与 `derive_vuin` 逐位一致。所有 openid 都是合成 32 位 hex。
"""

import pytest

from hoshino.identity.algorithm import GensokyoMd5Algorithm
from hoshino.identity.store import IdentityConflictError, IdentityStore
from hoshino.identity.vuin import derive_vuin

OPENID = '11111111111111111111111111111111'
SQUATTER = 'A2B3C4D5E6F708192A3B4C5D6E7F8091'


class FakeAlgorithm:
    """按固定顺序产出候选，并记录收到的 raw_id。"""

    def __init__(self, candidates):
        self._candidates = list(candidates)
        self.calls = []

    def candidates(self, raw_id):
        self.calls.append(raw_id)
        yield from self._candidates


@pytest.fixture
def make_store(tmp_path):
    created = []

    def _make(algorithm=None):
        store = IdentityStore(tmp_path / 'identity.db', algorithm=algorithm)
        created.append(store)
        return store

    yield _make
    for store in created:
        store.close()


def test_default_algorithm_yields_every_gensokyo_candidate():
    expected = [derive_vuin(OPENID, length) for length in range(9, 19)]
    assert list(GensokyoMd5Algorithm().candidates(OPENID)) == expected


def test_store_uses_injected_algorithm_for_allocation(make_store):
    algorithm = FakeAlgorithm([111111111, 222222222])
    store = make_store(algorithm)

    assert store.openid_to_vuin(OPENID) == 111111111
    assert algorithm.calls == [OPENID]
    identity = store.get_identity(OPENID)
    assert (identity.vuin, identity.source) == (111111111, 'algorithm')


def test_store_skips_candidates_owned_by_an_identity(make_store):
    algorithm = FakeAlgorithm([111111111, 222222222])
    store = make_store(algorithm)
    store.add_identity(SQUATTER, 111111111, source='gensokyo')

    assert store.openid_to_vuin(OPENID) == 222222222
    assert store.vuin_to_openid(111111111) == SQUATTER
    assert store.vuin_to_openid(222222222) == OPENID


def test_store_skips_candidates_reserved_by_an_override(make_store):
    algorithm = FakeAlgorithm([111111111, 222222222])
    store = make_store(algorithm)
    store.set_override(SQUATTER, 111111111, note='pin')

    assert store.openid_to_vuin(OPENID) == 222222222


def test_store_raises_when_every_candidate_is_taken(make_store):
    algorithm = FakeAlgorithm([111111111, 222222222])
    store = make_store(algorithm)
    store.add_identity(SQUATTER, 111111111)
    store.set_override('FACEFEEDFACEFEEDFACEFEEDFACEFEED', 222222222, note='pin')

    with pytest.raises(IdentityConflictError):
        store.openid_to_vuin(OPENID)


def test_store_rejects_an_algorithm_without_candidates(tmp_path):
    with pytest.raises(TypeError):
        IdentityStore(tmp_path / 'identity.db', algorithm=object())


def test_store_rejects_an_algorithm_class_instead_of_an_instance(tmp_path):
    with pytest.raises(TypeError):
        IdentityStore(tmp_path / 'identity.db',
                      algorithm=GensokyoMd5Algorithm)


def test_default_store_still_matches_the_documented_algorithm(make_store):
    store = make_store()

    assert isinstance(store.algorithm, GensokyoMd5Algorithm)
    assert store.openid_to_vuin(OPENID) == derive_vuin(OPENID)
