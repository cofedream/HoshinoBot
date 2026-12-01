"""ticket 09：权限矩阵（vuin + sender.role）与 priv 兼容签名。"""

import pytest

from hoshino import config, priv
from hoshino.compat import permission as perm
from hoshino.compat.event import CQEvent


def make_event(*, user_id=700002, message_type='group', role='member',
               sub_type=None, group_id=800001):
    data = {
        'post_type': 'message',
        'self_id': 4011264549,
        'message_type': message_type,
        'user_id': user_id,
        'group_id': group_id,
        'sub_type': sub_type or ('normal' if message_type == 'group' else 'friend'),
        'sender': {'user_id': user_id, 'nickname': '测试员'},
    }
    if role is not None:
        data['sender']['role'] = role
    return CQEvent(data)


@pytest.fixture(autouse=True)
def superusers(monkeypatch):
    monkeypatch.setattr(config, 'SUPERUSERS', {700001})
    monkeypatch.setattr(config, 'BLACK_LIST', [])
    monkeypatch.setattr(config, 'WHITE_LIST', [])


@pytest.mark.parametrize('role,expected', [
    ('owner', priv.OWNER),
    ('admin', priv.ADMIN),
    ('administrator', priv.ADMIN),
    ('member', priv.NORMAL),
    (None, priv.NORMAL),
])
def test_get_user_priv_group_roles(role, expected):
    assert priv.get_user_priv(make_event(role=role)) == expected


def test_get_user_priv_superuser_private_and_block(monkeypatch):
    assert priv.get_user_priv(make_event(user_id=700001)) == priv.SUPERUSER
    assert priv.get_user_priv(make_event(user_id=700002, message_type='private')) == priv.PRIVATE

    monkeypatch.setattr(config, 'BLACK_LIST', [700002])
    assert priv.get_user_priv(make_event(user_id=700002)) == priv.BLACK


def test_check_priv_keeps_nb1_signature():
    assert priv.check_priv(make_event(role='owner'), priv.ADMIN) is True
    assert priv.check_priv(make_event(role='admin'), priv.ADMIN) is True
    assert priv.check_priv(make_event(role='member'), priv.ADMIN) is False
    # 私聊不允许通过 check_priv（nb1 语义）
    assert priv.check_priv(make_event(user_id=700002, message_type='private'), priv.NORMAL) is False
    assert priv.check is priv.check_priv


@pytest.mark.parametrize('role,bits,admin,owner,member', [
    ('member', 0x0100, False, False, True),
    ('admin', 0x0300, True, False, True),
    ('administrator', 0x0300, True, False, True),
    ('owner', 0x0700, True, True, True),
    (None, 0x0100, False, False, True),
])
def test_permission_bits_group(role, bits, admin, owner, member):
    ev = make_event(role=role)
    assert perm.permission_bits(ev) == bits
    assert perm.has_permission(ev, perm.GROUP_ADMIN) is admin
    assert perm.has_permission(ev, perm.GROUP_OWNER) is owner
    assert perm.has_permission(ev, perm.GROUP_MEMBER) is member
    assert perm.has_permission(ev, perm.GROUP) is True


def test_permission_superuser_and_private():
    su = make_event(user_id=700001, role='member')
    assert perm.has_permission(su, perm.SUPERUSER) is True
    assert perm.has_permission(su, perm.GROUP_ADMIN) is True  # nb1: IS_SUPERUSER 覆盖全部位

    private = make_event(user_id=700002, message_type='private', role=None)
    assert perm.has_permission(private, perm.PRIVATE) is True
    assert perm.has_permission(private, perm.GROUP) is False

    assert perm.has_permission(make_event(), perm.EVERYBODY) is True
