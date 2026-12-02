"""ticket 16：kanna 命令、SQL 与 preprocessor 在 nb2 兼容层下的离线验收。

kanna 是外部仓库（15k 行 / 46 py），不能改源码，也不能联网、不能写真实
`resource/data/data.db`。因此所有用例都在**子进程**里跑：

1. 安装 nb1 shim（ticket 08/09）；
2. 注入两个 kanna 依赖、但本仓库没有 vendored 的兄弟模块
   （`multicq_send` / `convert2img`，见文件末尾“缺口”）；
3. 用 ticket 13 的 `plugin_loader` 加载 kanna（等价于 `MODULES_ON` 路径）；
4. 把 `pcr_sqla` 指到临时 SQLite，用 fake bot / adapter event 分发命令。

kanna 本地验证前需要在 worktree 里建软链（**不要提交**）::

    ln -s /path/to/kanna_connection_redive_2 \
          hoshino/modules/kanna_connection_redive_2

缺软链时整个文件 skip，避免 CI 在没克隆 kanna 的环境里误报。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
KANNA_MODULE = REPO_ROOT / 'hoshino' / 'modules' / 'kanna_connection_redive_2'
KANNA_REAL_DB = Path(
    os.environ.get(
        'KANNA_REPO',
        '/home/coffee/Projects/github/kanna_connection_redive_2',
    )
) / 'resource' / 'data' / 'data.db'

pytestmark = pytest.mark.skipif(
    not (KANNA_MODULE / 'database' / 'dal.py').is_file(),
    reason='未安装 kanna：请在 hoshino/modules/ 下建本地软链（不要提交）',
)

SELF_ID = 4011264549

#: 合成 openid（形状真实、内容假）；事件出门必须已是 vuin。
BOT_OPENID = 'AAAABBBBCCCCDDDDEEEEFFFF00001111'
USER_OPENID = '11112222333344445555666677778888'
GROUP_OPENID = '99990000AAAABBBBCCCCDDDDEEEEFFFF'

PRELUDE = r'''
import asyncio, json, logging, os, sys, tempfile, types
from datetime import datetime, timezone
from pathlib import Path

# --- nb1 shim（ticket 08/09）------------------------------------------------
import hoshino
from hoshino.compat.nonebot import install_nonebot_shims

# 生产实例配置 `COMMAND_START = {'', '/'}`（config_example/__bot__.py）：裸命令与 / 前缀都可触发。
hoshino.config.COMMAND_START = {'', '/'}
install_nonebot_shims()


# --- kanna 依赖、但本仓库没有的两个兄弟模块 ---------------------------------
# kanna 源码不能改；生产加载缺口见 docs/nb2-kanna-core.md。
def _install_missing_sibling_stubs():
    multicq = types.ModuleType('hoshino.modules.multicq_send')

    async def _send(*args, **kwargs):
        return True

    multicq.group_send = _send
    multicq.private_send = _send
    sys.modules['hoshino.modules.multicq_send'] = multicq

    package = types.ModuleType('hoshino.modules.convert2img')
    implementation = types.ModuleType('hoshino.modules.convert2img.convert2img')
    implementation.grid2imgb64 = lambda *args, **kwargs: '[CQ:image,file=base64://stub]'
    package.convert2img = implementation
    sys.modules['hoshino.modules.convert2img'] = package
    sys.modules['hoshino.modules.convert2img.convert2img'] = implementation


_install_missing_sibling_stubs()

# --- 走 ticket 13 的插件加载器（与 MODULES_ON 同一条路径）------------------
from hoshino import plugin_loader

LOAD_RESULT = plugin_loader.load_modules({'kanna_connection_redive_2'})
assert not LOAD_RESULT.failed, [(f.name, f.error) for f in LOAD_RESULT.failed]

from hoshino import msghandler
from hoshino.compat.bot import BotProxy
from hoshino.compat.event import (
    CQEvent,
    EventDeduper,
    MessageIdMap,
    from_adapter_event,
)
from hoshino.compat.exception import CQHttpError, FinishedException
from hoshino.compat.message import Message
from hoshino.modules.kanna_connection_redive_2 import clanbattle, login, member
from hoshino.modules.kanna_connection_redive_2.basedata import NoticeType
from hoshino.modules.kanna_connection_redive_2.database import dal as kdal
from hoshino.modules.kanna_connection_redive_2.database.models import (
    Account,
    NoticeCache,
)

SELF_ID = 4011264549
BOT_OPENID = 'AAAABBBBCCCCDDDDEEEEFFFF00001111'
USER_OPENID = '11112222333344445555666677778888'
GROUP_OPENID = '99990000AAAABBBBCCCCDDDDEEEEFFFF'


def text_of(adapter_message):
    extract = getattr(adapter_message, 'extract_plain_text', None)
    return extract() if callable(extract) else str(adapter_message)


class FakeStore:
    """最小身份存储：vuin <-> openid（BotProxy 只读这两项）。"""

    def __init__(self, pairs):
        self._v2o = {int(vuin): openid for vuin, openid in pairs.items()}
        self._o2v = {openid: int(vuin) for vuin, openid in pairs.items()}

    def vuin_to_openid(self, vuin):
        return self._v2o.get(int(vuin))

    def openid_to_vuin(self, openid, *, create=True):
        return self._o2v.get(openid)

    def register_group(self, openid, *, create=True):
        return self.openid_to_vuin(openid, create=create)


class FakeResolver:
    """from_adapter_event 的最小 resolver（合成 openid → 固定 vuin）。"""

    def __init__(self, users, groups):
        self.users = dict(users)
        self.groups = dict(groups)

    def openid_to_vuin(self, openid, *, create=True):
        return self.users[openid]

    def group_openid_to_vuin(self, group_openid, *, create=True):
        return self.groups[group_openid]


def make_bot(store, *, role='member', admin_groups=None):
    bot = BotProxy(store=store, admin_groups=admin_groups)
    bot.sent = []

    async def call_api(api, **params):
        if api == 'get_group_bot_state':
            return {'member_role': role}
        if api == 'get_group_member':
            return {'username': '群成员', 'card': '群成员', 'nickname': '群成员'}
        if api == 'get_group_info':
            return {'group_name': '测试群', 'group_member_num': 3}
        bot.sent.append((api, params))
        return {'ok': True}

    bot._call_api = call_api
    return bot


def make_event(text, message_id, *, user_id=700001, group_id=800001,
               to_me=False, role='member'):
    return CQEvent({
        'post_type': 'message',
        'message_type': 'group',
        'self_id': SELF_ID,
        'user_id': user_id,
        'group_id': group_id,
        'message_id': message_id,
        'raw_message_id': f'ROBOT1.0_{message_id}',
        'message': Message(text),
        'raw_message': str(text),
        'to_me': to_me,
        'sender': {'user_id': user_id, 'role': role, 'nickname': '测试员'},
    })


def make_adapter_event(content, message_id, *, role='member', mentions=None):
    from nonebot.adapters.qq.event import GroupMessageCreateEvent

    payload = {
        'author': {
            'id': USER_OPENID,
            'bot': False,
            'member_nickname': '测试员',
            'member_openid': USER_OPENID,
            'member_role': role,
            'union_openid': '',
            'username': '测试员',
        },
        'content': content,
        'group_id': GROUP_OPENID,
        'group_openid': GROUP_OPENID,
        'id': message_id,
        'message_scene': {'ext': [], 'source': 'default'},
        'message_type': 0,
        'timestamp': datetime.now(timezone.utc).isoformat(),
    }
    if mentions is not None:
        payload['mentions'] = mentions
    return GroupMessageCreateEvent.model_validate(payload)


def make_self_mention():
    return [{
        'bot': True,
        'id': BOT_OPENID,
        'is_you': True,
        'member_nickname': '机器人',
        'member_openid': BOT_OPENID,
        'member_role': 'admin',
        'scope': 'single',
        'username': '机器人',
    }]


async def use_temp_db(tmpdir):
    """把模块级 pcr_sqla 单例重定向到临时库；绝不触碰真实 data.db。"""
    fresh = kdal.SQALA(str(Path(tmpdir) / 'data.db'))
    kdal.pcr_sqla.engine = fresh.engine
    kdal.pcr_sqla.async_session = fresh.async_session
    kdal.pcr_sqla.url = fresh.url
    await kdal.pcr_sqla.create_all()
    assert str(fresh.url) in kdal.pcr_sqla.url
    return kdal.pcr_sqla


async def seed_account(user_id, *, viewer_id=12345, name='测试员'):
    await kdal.pcr_sqla.add_account(user_id, {
        'user_id': user_id,
        'platform': 0,
        'viewer_id': viewer_id,
        'name': name,
        'is_default': 1,
    })


def collect_logs(logger_name):
    records = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    logging.getLogger(logger_name).addHandler(Capture())
    return records
'''


def _clean_env() -> dict:
    """离线子进程环境：去掉会让 httpx 解析失败的代理变量。

    本机 shell 的 ``no_proxy`` 里含 ``[::1]``，httpx 1.x 会把它当 URL pattern
    解析并抛 ``InvalidURL: Invalid port: ':1]'``（kanna 的 client 模块在 import
    时构造 ``httpx.AsyncClient``）。代理与 kanna 无关，测试不继承。
    """
    env = {
        key: value for key, value in os.environ.items()
        if key.lower() not in {
            'http_proxy', 'https_proxy', 'all_proxy', 'no_proxy',
            'node_use_env_proxy',
        }
    }
    env['HOSHINO_SELF_ID'] = str(SELF_ID)
    env['PYTHONPATH'] = str(REPO_ROOT)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env.setdefault('HOSHINO_DRIVER', '~httpx+~websockets')
    return env


@pytest.fixture
def run_kanna():
    def _run(code: str, *, env=None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, '-c', PRELUDE + '\n' + code],
            cwd=str(REPO_ROOT),
            env={**_clean_env(), **(env or {})},
            capture_output=True,
            text=True,
            timeout=180,
        )

    return _run


def _marker(stdout: str, name: str):
    """取出脚本最后打印的 ``NAME=<json>``。"""
    for line in reversed(stdout.splitlines()):
        if line.startswith(name + '='):
            return json.loads(line[len(name) + 1:])
    raise AssertionError(f'{name} 未出现在 stdout：\n{stdout}')


# ---------------------------------------------------------------- 加载 / 注册


def test_kanna_loads_through_plugin_loader_and_registers_entries(run_kanna):
    code = r'''
from hoshino import trigger
from hoshino.service import get_commands, get_preprocessors

command_names = sorted({name for command in get_commands()
                        for name in command.all_names})
prefixes = sorted(trigger.prefix.trie.keys())
result = {
    'loaded': LOAD_RESULT.loaded,
    'failed': [(failure.name, failure.error) for failure in LOAD_RESULT.failed],
    'commands': command_names,
    'prefixes': prefixes,
    'rexes': [pattern.pattern for pattern in trigger.rex.allrex],
    'preprocessors': len(get_preprocessors()),
}
print('LOAD=' + json.dumps(result, ensure_ascii=False))
'''
    result = run_kanna(code)
    assert result.returncode == 0, result.stderr
    data = _marker(result.stdout, 'LOAD')

    assert data['loaded'] == ['kanna_connection_redive_2']
    assert data['failed'] == []
    # login.py 的 CommandSession 命令
    for name in ('绑定账号', 'B绑定账号', '渠绑定账号', '台绑定账号',
                 '查看绑定账号', '解绑账号', '切换默认账号'):
        assert name in data['commands']
    # Service 触发器：prefix/fullmatch 进 trie；预约/挂树 是 on_rex。
    for prefix in ('合刀', '查树', '成员管理帮助', '出刀监控', '状态', '预约表'):
        assert prefix in data['prefixes']
    for pattern in ('预约', '(上|挂)树'):
        assert any(pattern in rex for rex in data['rexes']), pattern
    assert data['preprocessors'] >= 1


# ---------------------------------------------------------------- 命令矩阵


def test_kanna_command_matrix_runs_offline(run_kanna):
    code = r'''
async def main():
    await use_temp_db(tempfile.mkdtemp())
    await seed_account(700001, viewer_id=12345, name='测试员')
    bot = make_bot(FakeStore({700001: 'USER', 800001: 'GROUP'}))
    dispatcher = msghandler.MessageDispatcher(bot=bot)
    results = {}

    async def run(text, message_id, *, label=None, **kwargs):
        bot.sent.clear()
        ok = await dispatcher.dispatch(bot, make_event(text, message_id, **kwargs))
        replies = [text_of(params['message'])
                   for api, params in bot.sent
                   if api in ('send_to_group', 'send_to_c2c')]
        results[label or text] = {'ok': ok, 'replies': replies}
        return results[label or text]

    await run('合刀 40000', 1)
    await run('合刀 40955w 27808w', 2)
    await run('合刀 46700 36900 40000', 3)
    await run('合刀', 4)
    await run('预约 1 2 留言', 5)
    await run('预约表', 6)
    await run('挂树 3', 7)
    await run('查树', 8, label='查树（挂树后）')
    await run('下树', 9)
    await run('查树', 10, label='查树（下树后）')
    await run('查看绑定账号', 11, label='查看绑定账号（绑定前）')
    await run('绑定账号帮助', 12)
    await run('成员管理帮助', 13)
    await run('绑定本群公会', 14)
    await run('账号权限变更 1', 15)
    await run('退出公会 800001', 16)
    await run('状态', 17)

    # 出刀监控：不登录游戏，只验证命令链与消息。
    async def fake_query(account, is_force=False):
        return object()

    async def fake_init(self, client, user_id, bot_id):
        self.loop_num += 1
        self.user_id = user_id
        self.bot_id = bot_id
        self.account_name = '测试员'

    async def fake_add_task(item):
        return None

    clanbattle.query = fake_query
    clanbattle.ClanBattle.init = fake_init
    clanbattle.clanbattle_pool.add_task = fake_add_task
    await run('出刀监控', 18)
    clanbattle.clanbattle_info.pop(800001, None)
    await run('取消出刀监控', 19)

    # 绑定账号：B 站帐密路径，get_access_key / query / check_client 全部打桩。
    class FakeLoadIndex:
        class user_info:
            viewer_id = 67890
            user_name = '新号'

    async def fake_get_access_key(account, password, qq_id):
        return ('bili_uid', 'bili_access_key')

    async def fake_query_account(account, is_force=False):
        return object()

    async def fake_check_client(client):
        return FakeLoadIndex()

    login.get_access_key = fake_get_access_key
    login.query = fake_query_account
    login.check_client = fake_check_client
    await run('绑定账号 bili_user bili_pass', 20, to_me=True)
    await run('查看绑定账号', 21, label='查看绑定账号（绑定后）')

    print('MATRIX=' + json.dumps(results, ensure_ascii=False))


asyncio.run(main())
'''
    result = run_kanna(code)
    assert result.returncode == 0, result.stderr
    data = _marker(result.stdout, 'MATRIX')

    def joined(text):
        return '\n'.join(data[text]['replies'])

    for text in ('合刀 40000', '合刀 40955w 27808w', '合刀 46700 36900 40000'):
        assert data[text]['ok'] is True
        assert 'boss血量' in joined(text)
    assert '请输入' in joined('合刀')
    assert '预约成功' in joined('预约 1 2 留言')
    assert '留言' in joined('预约表')
    assert '上树成功' in joined('挂树 3')
    assert '3王树上目前有1人' in joined('查树（挂树后）')
    assert '下树成功' in joined('下树')
    assert '目前树上空空如也' in joined('查树（下树后）')
    assert '测试员' in joined('查看绑定账号（绑定前）')
    assert '绑定账号' in joined('绑定账号帮助')
    assert '绑定本群公会' in joined('成员管理帮助')
    assert '绑定本群公会成功' in joined('绑定本群公会')
    assert '修改成功' in joined('账号权限变更 1')
    assert '退出公会成功' in joined('退出公会 800001')
    assert '未查询到本群当前进度' in joined('状态')
    assert '开始监控中' in joined('出刀监控')
    assert '本群未曾开过出刀监控' in joined('取消出刀监控')
    assert '绑定成功' in joined('绑定账号 bili_user bili_pass')
    assert '新号' in joined('查看绑定账号（绑定后）')

    # 关键命令的 ok 都是 True：没有任何命令把异常抛到分发器之外。
    for text, entry in data.items():
        assert entry['ok'] is True, text


# ------------------------------------------------------- SQL / 身份键


def test_kanna_sql_rows_use_idmap_vuin_integer_keys(run_kanna):
    if not KANNA_REAL_DB.is_file():
        pytest.skip('真实 kanna data.db 不存在')

    before = hashlib.sha256(KANNA_REAL_DB.read_bytes()).hexdigest()

    code = r'''
from hoshino.identity import IdentityStore
from hoshino.compat.identity import IdentityStoreResolver

USER_OPENID = '11112222333344445555666677778888'
GROUP_OPENID = '99990000AAAABBBBCCCCDDDDEEEEFFFF'


async def main():
    tmp = tempfile.mkdtemp()
    await use_temp_db(tmp)

    # 真实的 ticket 10 身份库（临时文件）：openid → vuin。
    store = IdentityStore(Path(tmp) / 'idmap.sqlite3')
    user_vuin = store.openid_to_vuin(USER_OPENID)
    group_vuin = store.register_group(GROUP_OPENID)
    resolver = IdentityStoreResolver(store)

    await seed_account(user_vuin, viewer_id=55555, name='身份测试')
    bot = make_bot(store)
    dispatcher = msghandler.MessageDispatcher(bot=bot)

    def adapt(content, message_id):
        return from_adapter_event(
            make_adapter_event(content, message_id),
            resolver=resolver,
            deduper=EventDeduper(),
            message_ids=MessageIdMap(),
            self_id=SELF_ID,
        )

    # 1) 查看绑定账号：kanna 用 ev.user_id 查 account.user_id。
    event = adapt('查看绑定账号', 'ROBOT1.0_sql_1')
    assert event['user_id'] == user_vuin
    assert event['group_id'] == group_vuin
    assert isinstance(event['user_id'], int)
    assert isinstance(event['group_id'], int)
    assert int(event['user_id']) == user_vuin
    assert int(event['group_id']) == group_vuin
    bot.sent.clear()
    assert await dispatcher.dispatch(bot, event) is True
    replies = [text_of(params['message']) for api, params in bot.sent
               if api == 'send_to_group']
    assert '身份测试' in replies[0]

    # 2) 预约：写 NoticeCache，user_id / group_id 必须仍是 int vuin。
    event = adapt('预约 2 3 留言', 'ROBOT1.0_sql_2')
    assert await dispatcher.dispatch(bot, event) is True
    rows = await kdal.pcr_sqla.get_notice(
        NoticeType.subscribe.value, group_vuin, 2)
    assert len(rows) == 1
    row = rows[0]
    assert row.user_id == user_vuin
    assert row.group_id == group_vuin
    assert type(row.user_id) is int
    assert type(row.group_id) is int
    assert int(row.user_id) == user_vuin
    assert int(row.group_id) == group_vuin

    # 3) account.user_id 与 idmap 一致，且能反查 openid。
    accounts = await kdal.pcr_sqla.query_account(user_vuin)
    assert len(accounts) == 1
    assert accounts[0].user_id == user_vuin
    assert store.vuin_to_openid(user_vuin) == USER_OPENID
    assert store.vuin_to_openid(group_vuin) == GROUP_OPENID

    # 4) 真实库只读：pcr_sqla 指向临时文件。
    real_db = Path(kdal.FilePath.data.value) / 'data.db'
    print('SQL=' + json.dumps({
        'real_db': str(real_db),
        'active_db': kdal.pcr_sqla.url,
        'user_vuin': user_vuin,
        'group_vuin': group_vuin,
        'row_user_id': row.user_id,
        'row_group_id': row.group_id,
        'account_user_id': accounts[0].user_id,
    }, ensure_ascii=False))


asyncio.run(main())
'''
    result = run_kanna(code)
    assert result.returncode == 0, result.stderr
    data = _marker(result.stdout, 'SQL')

    assert data['active_db'].startswith('sqlite+aiosqlite:///')
    assert data['real_db'] not in data['active_db']
    assert data['real_db'].endswith('resource/data/data.db')
    assert data['user_vuin'] == data['row_user_id'] == data['account_user_id']
    assert data['group_vuin'] == data['row_group_id']
    assert isinstance(data['user_vuin'], int)

    after = hashlib.sha256(KANNA_REAL_DB.read_bytes()).hexdigest()
    assert after == before, '真实 kanna data.db 被写入了'


# --------------------------------------------------- message_preprocessor


def test_message_preprocessor_runs_exactly_once_per_message(run_kanna):
    code = r'''
async def main():
    await use_temp_db(tempfile.mkdtemp())
    await seed_account(700001)

    calls = []
    original = clanbattle.remember_member_name

    def counting(ev):
        calls.append(ev.get('message_id'))
        return original(ev)

    clanbattle.remember_member_name = counting

    bot = make_bot(FakeStore({700001: 'USER', 800001: 'GROUP'}))
    dispatcher = msghandler.MessageDispatcher(bot=bot)

    event = make_event('闲聊', 501)
    first = await dispatcher.dispatch(bot, event)
    second = await dispatcher.dispatch(bot, event)  # 同一 message_id 再来一次
    third = await dispatcher.dispatch(bot, make_event('再来一条', 502))

    # 06 的 adapter 层：同一原始 id 的 AT / 全量双推只产出一个 CQEvent。
    resolver = FakeResolver(
        users={'11112222333344445555666677778888': 700001},
        groups={'99990000AAAABBBBCCCCDDDDEEEEFFFF': 800001},
    )
    deduper = EventDeduper()
    message_ids = MessageIdMap()
    adapter_event = make_adapter_event('全量消息', 'ROBOT1.0_dedup')
    adapted_first = from_adapter_event(
        adapter_event, resolver=resolver, deduper=deduper,
        message_ids=message_ids, self_id=SELF_ID)
    adapted_second = from_adapter_event(
        adapter_event, resolver=resolver, deduper=deduper,
        message_ids=message_ids, self_id=SELF_ID)
    await dispatcher.dispatch(bot, adapted_first)

    print('DEDUP=' + json.dumps({
        'first': first,
        'second': second,
        'third': third,
        'adapted_first': adapted_first is not None,
        'adapted_second_duplicate': adapted_second is None,
        'preprocessor_calls': len(calls),
        'message_ids_seen': calls,
        'preprocessors': len(__import__('hoshino.service', fromlist=['get_preprocessors']).get_preprocessors()),
    }, ensure_ascii=False))


asyncio.run(main())
'''
    result = run_kanna(code)
    assert result.returncode == 0, result.stderr
    data = _marker(result.stdout, 'DEDUP')

    # 同一条消息只进 preprocessor 一次；非命令消息也会进（全量消息语义）。
    assert data['first'] is False
    assert data['second'] is False
    assert data['third'] is False
    assert data['adapted_first'] is True
    assert data['adapted_second_duplicate'] is True
    assert data['preprocessor_calls'] == 3  # 501 + 502 + adapter 全量消息
    assert data['preprocessors'] >= 1


# ------------------------------------------------------------- 长输出 / 5/50


def test_kanna_long_output_shards_and_respects_passive_quota(run_kanna):
    code = r'''
async def main():
    await use_temp_db(tempfile.mkdtemp())
    await seed_account(700001)

    name = '很长的名字' * 20
    for index in range(200):
        await kdal.pcr_sqla.add_notice(NoticeCache(
            group_id=800001,
            notice_type=NoticeType.tree.value,
            user_id=700000 + index,
            boss=(index % 5) + 1,
            text=name,
            time=0,
        ))

    warnings = collect_logs('hoshino.compat.bot')
    store = FakeStore({700001: 'USER', 800001: 'GROUP'})
    result = {}

    for label, admin_groups in (('member', None), ('admin', {'800001'})):
        bot = make_bot(store, admin_groups=admin_groups)
        dispatcher = msghandler.MessageDispatcher(bot=bot)
        await dispatcher.dispatch(
            bot, make_event('查树', 900 if label == 'member' else 901))
        replies = [text_of(params['message']) for api, params in bot.sent
                   if api == 'send_to_group']
        result[label] = {
            'parts': len(replies),
            'max_chars': max((len(reply) for reply in replies), default=0),
            'members': sum(reply.count('->') for reply in replies),
            'empty': sum(1 for reply in replies if not reply),
        }

    print('LONG=' + json.dumps({
        'result': result,
        'warnings': [line for line in warnings if '配额' in line or '丢弃' in line],
    }, ensure_ascii=False))


asyncio.run(main())
'''
    result = run_kanna(code)
    assert result.returncode == 0, result.stderr
    data = _marker(result.stdout, 'LONG')
    member = data['result']['member']
    admin = data['result']['admin']

    # 5 档：只发 5 条，剩下的走降级日志（不崩、不静默）。
    assert member['parts'] == 5
    assert member['members'] < 200
    assert data['warnings'], '被动回复配额耗尽必须留下 WARN'

    # 50 档：全部分片发完，成员一个不少。
    assert admin['parts'] > 5
    assert admin['members'] == 200

    # 每个分片按 07 的 1500 字符阈值切，不撞单条上限。
    assert member['max_chars'] <= 1500
    assert admin['max_chars'] <= 1500


# ------------------------------------------- upload_group_file / 退群


def test_upload_group_file_is_unavailable_without_crashing(run_kanna):
    code = r'''
from hoshino import HoshinoBot
from hoshino.bot_api import install_bot_api_fallbacks
from hoshino.modules.kanna_connection_redive_2 import support_query

async def main():
    tmp = Path(tempfile.mkdtemp())
    await use_temp_db(str(tmp))
    await seed_account(700001, viewer_id=12345, name='测试员')

    # 导出原始box 会写 resource/data/temp；重定向到临时目录，绝不写外部仓库。
    (tmp / 'temp').mkdir()
    support_query.FilePath = types.SimpleNamespace(
        data=types.SimpleNamespace(value=tmp))

    store = FakeStore({700001: 'USER', 800001: 'GROUP'})
    install_bot_api_fallbacks()
    bot = HoshinoBot()
    bot._store = store
    bot.sent = []

    async def call_api(api, **params):
        bot.sent.append((api, params))
        return {'ok': True}

    bot._call_api = call_api
    warnings = collect_logs('hoshino.bot_api')
    dispatcher = msghandler.MessageDispatcher(bot=bot)
    ok = await dispatcher.dispatch(bot, make_event('导出原始box', 950))

    replies = [text_of(params['message']) for api, params in bot.sent
               if api == 'send_to_group']
    apis = [api for api, params in bot.sent]

    # 直接调用 API 也要给出“不可用”，而不是静默失败。
    direct = None
    try:
        await bot.call_action(action='upload_group_file', group_id=800001,
                              name='x.json', file=str(tmp / 'x.json'))
    except FinishedException as exc:
        direct = type(exc).__name__

    # 退群能力：不调用不存在的 adapter API，抛兼容层 CQHttpError。
    leave = None
    try:
        await bot.set_group_leave(group_id=800001)
    except CQHttpError as exc:
        leave = type(exc).__name__

    print('UPLOAD=' + json.dumps({
        'ok': ok,
        'replies': replies,
        'apis': apis,
        'direct': direct,
        'leave': leave,
        'warnings': [line for line in warnings if 'upload_group_file' in line],
        'file_written': (tmp / 'temp' / 'box_700001.json').is_file(),
    }, ensure_ascii=False))


asyncio.run(main())
'''
    result = run_kanna(code)
    assert result.returncode == 0, result.stderr
    data = _marker(result.stdout, 'UPLOAD')

    assert data['ok'] is True
    assert any('不可用' in reply for reply in data['replies'])
    assert not any('已上传' in reply for reply in data['replies'])
    assert 'upload_group_file' not in data['apis']
    assert data['direct'] == 'FinishedException'
    assert data['leave'] == 'CQHttpError'
    assert 'set_group_leave' not in data['apis']
    assert data['warnings']
    assert data['file_written'] is True
