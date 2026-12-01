"""ticket 06：身份解析必须显式注入，默认不配置时不许静默造假 ID。"""

import pytest

from hoshino.compat import identity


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


def test_unconfigured_resolver_raises_actionable_runtime_error():
    with pytest.raises(RuntimeError, match='set_identity_resolver'):
        identity.get_identity_resolver()


def test_set_identity_resolver_injects_resolver():
    resolver = FakeResolver()

    identity.set_identity_resolver(resolver)

    assert identity.get_identity_resolver() is resolver
    assert identity.get_identity_resolver().openid_to_vuin('openid') == 1001


def test_set_identity_resolver_rejects_incomplete_object():
    with pytest.raises(TypeError, match='group_openid_to_vuin'):
        identity.set_identity_resolver(object())
