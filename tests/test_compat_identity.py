"""ticket 06：身份解析必须经注入点；默认接 ticket 10 的 IdentityStore。"""

import pytest

from hoshino.compat import identity

USER_OPENID = '11112222333344445555666677778888'
GROUP_OPENID = '99990000AAAABBBBCCCCDDDDEEEEFFFF'


class FakeResolver:
    def openid_to_vuin(self, openid, *, create=True):
        return 1001

    def group_openid_to_vuin(self, group_openid, *, create=True):
        return 2002


@pytest.fixture(autouse=True)
def reset_resolver():
    identity.set_identity_resolver(None)
    yield
    identity.set_identity_resolver(None)


def test_default_resolver_uses_identity_store_from_env(tmp_path, monkeypatch):
    from hoshino.identity import IdentityStore, derive_vuin

    db_path = tmp_path / 'idmap.sqlite3'
    monkeypatch.setenv('HOSHINO_IDMAP_DB', str(db_path))

    resolver = identity.get_identity_resolver()

    user_vuin = resolver.openid_to_vuin(USER_OPENID)
    assert isinstance(user_vuin, int)
    assert user_vuin == derive_vuin(USER_OPENID)

    group_vuin = resolver.group_openid_to_vuin(GROUP_OPENID)
    assert isinstance(group_vuin, int)

    store = IdentityStore(db_path)
    assert store.is_known_group(GROUP_OPENID)
    assert store.is_group(group_vuin)


def test_default_resolver_wraps_unusable_store_in_runtime_error(
        tmp_path, monkeypatch):
    blocker = tmp_path / 'blocker'
    blocker.write_text('not a directory', encoding='utf-8')
    monkeypatch.setenv('HOSHINO_IDMAP_DB', str(blocker / 'idmap.sqlite3'))

    with pytest.raises(RuntimeError, match='HOSHINO_IDMAP_DB'):
        identity.get_identity_resolver()


def test_set_identity_resolver_injects_resolver():
    resolver = FakeResolver()

    identity.set_identity_resolver(resolver)

    assert identity.get_identity_resolver() is resolver
    assert identity.get_identity_resolver().openid_to_vuin('openid') == 1001


def test_set_identity_resolver_rejects_incomplete_object():
    with pytest.raises(TypeError, match='group_openid_to_vuin'):
        identity.set_identity_resolver(object())
