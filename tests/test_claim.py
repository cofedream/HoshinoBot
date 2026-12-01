"""认领码（ticket 11）：发放、一次性核销、过期与 VOID 限制。

所有用例都在临时目录里建独立 SQLite；不碰真实 ``~/.hoshino``。期望值来自
ticket 11 的规格（认领码默认 7 天过期、只能绑定一次、只对 VOID 开放）。
"""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from hoshino import claim
from hoshino.identity import IdentityStore

TARGET = OWNER_TEST_VUIN                 # 未采集超管的旧 vuin（spec §5.2）
OPENID_VOID = 'BEEF00AA000000000000000000000000'
OPENID_OTHER = 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
OPENID_IMPORTED = 'PINNED_OPENID'
IMPORTED_VUIN = OWNER_HASH_VUIN          # spec §5.2：该 openid 的算法值
PINNED_VUIN = OWNER_QQ           # spec §5.2：同一 openid 的 pin 目标
NOW = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    identity_store = IdentityStore(tmp_path / 'identity.sqlite3')
    yield identity_store
    identity_store.close()


def query(db_path, sql, params=()):
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(sql, params).fetchall()
    finally:
        connection.close()


def test_claim_codes_table_matches_ticket_contract(store):
    columns = [row['name'] for row in query(
        store.path, 'PRAGMA table_info(claim_codes)')]
    assert columns == ['code', 'target_vuin', 'created_at', 'expires_at', 'used_at']


def test_issued_code_is_long_random_and_unique(store):
    first = claim.issue_claim_code(store, TARGET, now=NOW)
    second = claim.issue_claim_code(store, TARGET, now=NOW)

    assert first != second
    assert len(first) == 12
    assert set(first) <= set(claim.CODE_ALPHABET)
    assert not set(first) & set('IO01')  # 人可读：排除易混字符


def test_issued_code_defaults_to_seven_day_expiry(store):
    code = claim.issue_claim_code(store, TARGET, now=NOW)
    row = query(store.path, 'SELECT * FROM claim_codes WHERE code = ?', (code,))[0]

    assert row['target_vuin'] == TARGET
    assert datetime.fromisoformat(row['created_at']) == NOW
    assert datetime.fromisoformat(row['expires_at']) == NOW + timedelta(days=7)
    assert row['used_at'] is None


def test_void_user_can_redeem_and_gets_anchored(store):
    # 事件兼容层会先给新 openid 分配算法 vuin；这就是 VOID 的起点。
    algorithm_vuin = store.openid_to_vuin(OPENID_VOID)
    assert claim.is_void(store, OPENID_VOID) is True
    code = claim.issue_claim_code(store, TARGET, now=NOW)

    assert claim.redeem_claim_code(store, OPENID_VOID, code, now=NOW) == TARGET

    identity = store.get_identity(OPENID_VOID)
    assert (identity.vuin, identity.source) == (TARGET, 'claim')
    assert store.get_override(OPENID_VOID) == TARGET
    assert store.openid_to_vuin(OPENID_VOID, create=False) == TARGET
    assert store.vuin_to_openid(TARGET) == OPENID_VOID
    # 原算法 vuin 不再占用，避免出现一个 openid 两条身份。
    assert store.vuin_to_openid(algorithm_vuin) is None
    assert claim.is_void(store, OPENID_VOID) is False


def test_code_can_be_used_only_once(store):
    store.openid_to_vuin(OPENID_VOID)
    store.openid_to_vuin(OPENID_OTHER)
    code = claim.issue_claim_code(store, TARGET, now=NOW)

    claim.redeem_claim_code(store, OPENID_VOID, code, now=NOW)
    with pytest.raises(claim.ClaimError) as excinfo:
        claim.redeem_claim_code(store, OPENID_OTHER, code, now=NOW)

    assert excinfo.value.reason == 'used'
    assert '使用' in str(excinfo.value)
    row = query(store.path, 'SELECT used_at FROM claim_codes WHERE code = ?', (code,))[0]
    assert row['used_at'] is not None


def test_expired_code_is_rejected_with_its_own_reason(store):
    store.openid_to_vuin(OPENID_VOID)
    code = claim.issue_claim_code(store, TARGET, ttl_days=1, now=NOW)

    with pytest.raises(claim.ClaimError) as excinfo:
        claim.redeem_claim_code(
            store, OPENID_VOID, code, now=NOW + timedelta(days=2))

    assert excinfo.value.reason == 'expired'
    assert '过期' in str(excinfo.value)
    assert store.get_override(OPENID_VOID) is None


def test_unknown_code_is_invalid_not_used_or_expired(store):
    store.openid_to_vuin(OPENID_VOID)
    with pytest.raises(claim.ClaimError) as excinfo:
        claim.redeem_claim_code(store, OPENID_VOID, 'ZZZZZZZZZZZZ', now=NOW)

    assert excinfo.value.reason == 'invalid'
    assert '无效' in str(excinfo.value)


def test_imported_identity_cannot_claim_a_code(store):
    store.add_identity(OPENID_IMPORTED, IMPORTED_VUIN, type='group_private',
                       source='gensokyo')
    code = claim.issue_claim_code(store, TARGET, now=NOW)

    with pytest.raises(claim.ClaimError) as excinfo:
        claim.redeem_claim_code(store, OPENID_IMPORTED, code, now=NOW)

    assert excinfo.value.reason == 'bound'
    assert store.get_override(OPENID_IMPORTED) is None


def test_pinned_identity_cannot_claim_a_code(store):
    store.set_override(OPENID_IMPORTED, PINNED_VUIN, note='ticket 11 采集')
    store.openid_to_vuin(OPENID_IMPORTED)
    code = claim.issue_claim_code(store, TARGET, now=NOW)

    with pytest.raises(claim.ClaimError) as excinfo:
        claim.redeem_claim_code(store, OPENID_IMPORTED, code, now=NOW)

    assert excinfo.value.reason == 'bound'
    assert store.get_override(OPENID_IMPORTED) == PINNED_VUIN


def test_code_target_already_owned_by_another_openid_is_rejected(store):
    store.set_override(OPENID_OTHER, TARGET, note='ticket 11 采集')
    store.openid_to_vuin(OPENID_OTHER)
    store.openid_to_vuin(OPENID_VOID)
    code = claim.issue_claim_code(store, TARGET, now=NOW)

    with pytest.raises(claim.ClaimError) as excinfo:
        claim.redeem_claim_code(store, OPENID_VOID, code, now=NOW)

    assert excinfo.value.reason == 'taken'
    assert store.get_override(OPENID_VOID) is None


def test_codes_are_normalized_case_and_separators(store):
    store.openid_to_vuin(OPENID_VOID)
    code = claim.issue_claim_code(store, TARGET, now=NOW)
    pretty = claim.format_code(code)

    assert claim.redeem_claim_code(store, OPENID_VOID, pretty.lower(), now=NOW) == TARGET


def test_redeemed_superuser_passes_permission_check(store, monkeypatch):
    """认领后权限立即生效：事件里的 vuin 命中 config.SUPERUSERS。"""
    from hoshino import config
    from hoshino.compat.event import CQEvent
    from hoshino.compat.permission import SUPERUSER, has_permission

    monkeypatch.setattr(config, 'SUPERUSERS', {TARGET})
    algorithm_vuin = store.openid_to_vuin(OPENID_VOID)
    before = CQEvent({'user_id': algorithm_vuin, 'message_type': 'private'})
    assert has_permission(before, SUPERUSER) is False

    code = claim.issue_claim_code(store, TARGET, now=NOW)
    claim.redeem_claim_code(store, OPENID_VOID, code, now=NOW)

    after = CQEvent({'user_id': TARGET, 'message_type': 'private'})
    assert has_permission(after, SUPERUSER) is True


def test_issue_returns_codes_that_do_not_collide(store):
    codes = {claim.issue_claim_code(store, TARGET) for _ in range(20)}
    assert len(codes) == 20


SANDBOX = r'''
import asyncio
import os
import time
from datetime import datetime, timedelta, timezone

import hoshino
from hoshino.compat.nonebot import install_nonebot_shims

install_nonebot_shims()

from hoshino import HoshinoBot, claim, config, msghandler
from hoshino.compat.event import CQEvent
from hoshino.compat.identity import IdentityStoreResolver, set_identity_resolver
from hoshino.compat.message import Message
from hoshino.compat.permission import SUPERUSER, has_permission
from hoshino.identity import IdentityStore

SELF_ID = 4011264549
TARGET = OWNER_TEST_VUIN
TARGET_EXPIRED = 389797567
TARGET_BOUND = 389797568
VOID_OPENID = 'BEEF00AA000000000000000000000000'
OTHER_OPENID = 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
IMPORTED_OPENID = 'PINNED_OPENID'
IMPORTED_VUIN = OWNER_HASH_VUIN
NOW = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)

config.SUPERUSERS = [TARGET]
config.SELF_ID = SELF_ID

store = IdentityStore(os.path.join(os.environ['HOME'], 'idmap.sqlite3'))
set_identity_resolver(IdentityStoreResolver(store))
claim.set_store(store)
claim.register()

store.add_identity(IMPORTED_OPENID, IMPORTED_VUIN, type='group_private',
                   source='gensokyo')


class Api:
    def __init__(self):
        self.calls = []

    async def __call__(self, api, **params):
        self.calls.append((api, params))
        return {'ok': True}


api = Api()
bot = HoshinoBot(store=store)
bot._call_api = api
_next_id = [0]


def make_event(text, *, user):
    _next_id[0] += 1
    message_id = _next_id[0]
    return CQEvent({
        'post_type': 'message',
        'time': time.time(),
        'self_id': SELF_ID,
        'message_type': 'private',
        'sub_type': 'friend',
        'user_id': user,
        'message_id': message_id,
        'message': Message(text),
        'raw_message': text,
        'to_me': True,
        'sender': {'user_id': user},
        'raw_message_id': f'ROBOT1.0_claim-{message_id}',
    })


async def dispatch(text, user):
    api.calls.clear()
    dispatcher = msghandler.MessageDispatcher(bot=bot)
    handled = await dispatcher.dispatch(bot, make_event(text, user=user))
    assert handled is True
    return [str(params.get('message', '')) for name, params in api.calls
            if name in ('send_to_c2c', 'send_to_group')]


async def main():
    void_vuin = store.openid_to_vuin(VOID_OPENID)
    other_vuin = store.openid_to_vuin(OTHER_OPENID)

    # 1) 没有参数：用法提示。
    out = await dispatch('/注册', void_vuin)
    assert out and '/注册' in out[-1], out

    # 2) 表为空：明确提示，不崩。
    out = await dispatch('/注册 ABCDEFGHJKLM', void_vuin)
    assert out and '还没有发放' in out[-1], out

    # 3) 正常认领（默认 7 天有效）。
    code = claim.issue_claim_code(store, TARGET, now=NOW)
    out = await dispatch('/注册 ' + claim.format_code(code), void_vuin)
    assert out and '认领成功' in out[-1] and str(TARGET) in out[-1], out
    assert store.get_override(VOID_OPENID) == TARGET
    identity = store.get_identity(VOID_OPENID)
    assert (identity.vuin, identity.source) == (TARGET, 'claim')
    assert store.get_claim_code(code).used_at is not None

    # 4) 权限立即生效（config.SUPERUSERS 里是 vuin）。
    after = CQEvent({'user_id': TARGET, 'message_type': 'private'})
    assert has_permission(after, SUPERUSER) is True
    before = CQEvent({'user_id': void_vuin, 'message_type': 'private'})
    assert has_permission(before, SUPERUSER) is False

    # 5) 同一张码第二次使用：已用。
    out = await dispatch('/注册 ' + code, other_vuin)
    assert out and '已经被使用' in out[-1], out
    assert store.get_override(OTHER_OPENID) is None

    # 6) 无效码。
    out = await dispatch('/注册 ZZZZZZZZZZZZ', other_vuin)
    assert out and '无效' in out[-1], out

    # 7) 过期码。
    expired = claim.issue_claim_code(
        store, TARGET_EXPIRED, ttl_days=1, now=NOW - timedelta(days=2))
    out = await dispatch('/注册 ' + expired, other_vuin)
    assert out and '过期' in out[-1], out

    # 8) 已有导入身份的用户不能认领。
    bound = claim.issue_claim_code(store, TARGET_BOUND, now=NOW)
    out = await dispatch('/注册 ' + bound, IMPORTED_VUIN)
    assert out and '已经有身份' in out[-1], out
    assert store.get_override(IMPORTED_OPENID) is None

    # 9) 功能开关关闭：明确提示。
    os.environ[claim.DISABLED_ENV] = '1'
    try:
        out = await dispatch('/注册 ' + bound, other_vuin)
        assert out and '未启用' in out[-1], out
    finally:
        os.environ.pop(claim.DISABLED_ENV, None)

    print('CLAIM_COMMAND_OK')


asyncio.run(main())
'''


def test_register_command_end_to_end(run_python, tmp_path):
    result = run_python(SANDBOX, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'CLAIM_COMMAND_OK' in result.stdout


INIT_WIRING = r'''
import hoshino

hoshino.init(driver='~httpx+~websockets')
from hoshino.service import get_commands

names = {name for command in get_commands() for name in command.names}
assert '注册' in names, sorted(names)
print('CLAIM_REGISTERED')
'''


def test_init_registers_the_register_command(run_python, tmp_path):
    result = run_python(INIT_WIRING, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'CLAIM_REGISTERED' in result.stdout
