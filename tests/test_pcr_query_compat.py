"""ticket 15：pcr-query 模块兼容（不改插件源码）。

pcr-query 是外部仓库、不 import nonebot，只有 ``bot.finish`` / ``hoshino``
这几处平台接触面。这里在**子进程**里按生产路径加载它（plugin_loader →
``hoshino.modules.pcr-query``），用 07 的 ``BotProxy`` + 假的 ``_call_api``
把一条消息从入站 dispatch 到 adapter 出站参数，逐条覆盖：

- ``查公会`` / ``搜公会`` / ``查排名`` / ``查名次`` 与各自的用法提示；
- ``bot.finish``：一条回复、``FinishedException`` 被分发器吞掉、走被动回复；
- ``详细查询图``：未配置游戏账号时走文字回退，且 ``at_sender=True`` 走 Markdown 的 ``qqbot-at-user`` 真 @；
- ``刷新公会总表`` 的 ``priv.check_priv`` + 无 SESSDATA 拒绝；
- 定时任务：模块里每个 ``@sv.scheduled_job`` 都真的注册进 APScheduler，
  cron 时刻正确，且「会战窗口外不抓」；
- ``clan_index.db``：落在临时 ``$HOME`` 下、表里没有身份键。

隔离约定：

- ``HOME`` 指向 ``tmp_path``，绝不写真实的 ``~/.hoshino/pcr_query``；
- 插件目录下的 config.json（含真实凭据）不读：把两个
  ``DEFAULT_CONFIG_PATH`` 都改到临时空配置；
- 禁网：替换 ``socket.socket.connect`` / ``socket.create_connection``，
  任何网络访问直接 AssertionError；
- 不含真实 openid：vuin / openid 都是合成值。

外部插件目录用 ``HOSHINO_PCR_QUERY_ROOT`` 指定（本仓库不 vendor 它，
也不把软链入库，否则 pytest 会把插件自带的 tests/ 一起收集）。未指定或目录
不存在时整份用例 skip；跑法::

    HOSHINO_PCR_QUERY_ROOT=/path/to/pcr-query \
        .venv/bin/python -m pytest tests/test_pcr_query_compat.py
"""

import json
import os
from pathlib import Path

import pytest

ENV_PLUGIN_ROOT = 'HOSHINO_PCR_QUERY_ROOT'
RESULT_PREFIX = 'TICKET15_RESULT='


def _plugin_root() -> Path:
    raw = os.environ.get(ENV_PLUGIN_ROOT)
    if not raw:
        pytest.skip(f'未设置 {ENV_PLUGIN_ROOT}，跳过 pcr-query 兼容用例')
    root = Path(raw)
    if not (root / '__init__.py').is_file():
        pytest.skip(f'{ENV_PLUGIN_ROOT}={raw} 不是 pcr-query 仓库（缺 __init__.py）')
    return root.resolve()


@pytest.fixture(scope='session')
def pcr_root() -> Path:
    return _plugin_root()


# 子进程公共前导：加载插件、隔离 HOME/config、搭好 dispatch 与出站记录。
# 场景体（每个用例自己传）在 asyncio.run(main()) 里用 await send(...)。
PRELUDE = r'''
import asyncio
import importlib
import json
import os
import re
import socket
import sqlite3
import time
from types import SimpleNamespace


def _forbid_network(*args, **kwargs):
    raise AssertionError('测试禁网：pcr-query 兼容用例里发生了网络访问')


socket.socket.connect = _forbid_network
socket.create_connection = _forbid_network

import hoshino
import hoshino.modules as _modules

_modules.__path__ = list(_modules.__path__) + [os.environ['PCRQ_PARENT']]
importlib.invalidate_caches()

from hoshino import plugin_loader

load = plugin_loader.load_modules({'pcr-query'}, package='hoshino.modules')
mod = importlib.import_module('hoshino.modules.pcr-query')

# 插件目录下的 config.json 不许读（里面有真实 SESSDATA / 游戏账号）：
# 入口的 load_clan_config 与 game.config.load_game_config 各有一份路径常量。
_tmp = os.environ['PCRQ_TMP']
_config_path = os.path.join(_tmp, 'config.json')
with open(_config_path, 'w', encoding='utf8') as _fp:
    json.dump({}, _fp)
mod.DEFAULT_CONFIG_PATH = _config_path
_game_config = importlib.import_module('hoshino.modules.pcr-query.game.config')
_game_config.DEFAULT_CONFIG_PATH = _config_path

GROUP_VUIN = 800001
GROUP_OPENID = '99990000AAAABBBBCCCCDDDDEEEEFFFF'
USER_VUIN = 700001
USER_OPENID = '11112222333344445555666677778888'
SELF_ID = 4011264549

from hoshino import msghandler
from hoshino.compat.bot import BotProxy
from hoshino.compat.event import CQEvent
from hoshino.compat.message import Message


class _Identity:
    """只读 vuin → 合成 openid；发送路径只需要这一个查询。"""

    _mapping = {GROUP_VUIN: GROUP_OPENID, USER_VUIN: USER_OPENID}

    def vuin_to_openid(self, vuin):
        return self._mapping.get(int(vuin))


class _Api:
    """记录 07 真正要发给 adapter 的 (api, params)，完全离线。"""

    def __init__(self):
        self.calls = []

    async def __call__(self, api, **params):
        self.calls.append((api, params))
        if api == 'get_group_bot_state':
            return SimpleNamespace(
                member_openid='BOTOPENID', member_role='member',
                allow_proactive_msg=True)
        return {'ok': True}


_api = _Api()
_bot = BotProxy(store=_Identity())
_bot._call_api = _api
_dispatcher = msghandler.MessageDispatcher(bot=_bot)
_seq = [0]


def _make_event(text, message_id, user_id=USER_VUIN):
    return CQEvent({
        'post_type': 'message',
        'time': int(time.time()),
        'message_type': 'group',
        'sub_type': 'normal',
        'self_id': SELF_ID,
        'user_id': user_id,
        'group_id': GROUP_VUIN,
        'message_id': message_id,
        'raw_message_id': f'ROBOT1.0_ticket15-{message_id}',
        'message': Message(text),
        'raw_message': text,
        'to_me': False,
        'sender': {'user_id': user_id, 'nickname': '测试员', 'card': '测试员'},
    })


async def send(text, user_id=USER_VUIN):
    """dispatch 一条消息，只返回这条消息产生的出站。"""
    _seq[0] += 1
    marker = len(_api.calls)
    handled = await _dispatcher.dispatch(
        _bot, _make_event(text, _seq[0], user_id))
    fresh = _api.calls[marker:]
    sends = [params for api, params in fresh
             if api in ('send_to_group', 'send_to_c2c')]
    texts = []
    at_targets = []
    images = []
    for params in sends:
        segments = params['message']
        markdowns = [seg.data['markdown'].content for seg in segments
                     if seg.type == 'markdown']
        texts.append(''.join(
            [seg.data.get('text', '') for seg in segments if seg.type == 'text']
            + markdowns))
        # adapter-qq 把 at 渲染成 mention_user（data 键 user_id）；
        # 兼容层内部也可能出现 nb1 形状的 at（data 键 qq）；
        # 群聊真 @ 走 Markdown 的 <qqbot-at-user id="openid" />。
        at_targets.append(
            [seg.data.get('user_id') or seg.data.get('qq')
             for seg in segments if seg.type in ('mention_user', 'at')]
            + [openid for md in markdowns
               for openid in re.findall(r'<qqbot-at-user id="([^"]+)" />', md)])
        images.append([
            seg.data for seg in segments if seg.type == 'image'])
    return {
        'handled': handled,
        'texts': texts,
        'ats': at_targets,
        'images': images,
        'msg_ids': [params.get('msg_id') for params in sends],
        'send_count': len(sends),
        'apis': [api for api, _ in fresh],
    }


ROWS = [
    {'rank': 1, 'clan_name': '807事务所', 'leader_name': '会长甲',
     'damage': 12_345_678_900},
    {'rank': 2, 'clan_name': '甜心俱乐部', 'leader_name': '会长乙',
     'damage': 11_000_000_000},
    {'rank': 3, 'clan_name': '事务所分部', 'leader_name': '会长丙',
     'damage': 9_000_000_000},
]


def seed(rows, *, battle_id='191', battle_name='第191届会战',
         ranking_time='2026-11-25'):
    mod.store.upsert_page(battle_id, battle_name, ranking_time, rows)
    mod.store.set_meta(
        battle_id=battle_id, battle_name=battle_name,
        ranking_time=ranking_time, row_count=len(rows),
        updated_at='2026-11-25 05:10:00')


def report(value):
    print('TICKET15_RESULT=' + json.dumps(value, ensure_ascii=False))
'''


@pytest.fixture
def run_scenario(run_python, pcr_root, tmp_path):
    """在子进程里跑一段场景体，返回 ``report()`` 的 JSON。"""

    def _run(body):
        env = {
            'HOME': str(tmp_path),
            'PCRQ_PARENT': str(pcr_root.parent),
            'PCRQ_TMP': str(tmp_path),
            'PYTHONDONTWRITEBYTECODE': '1',
        }
        result = run_python(PRELUDE + '\n' + body, env=env)
        assert result.returncode == 0, (
            f'场景失败（exit={result.returncode}）\n'
            f'--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}')
        lines = [line for line in result.stdout.splitlines()
                 if line.startswith(RESULT_PREFIX)]
        assert lines, f'场景没有 report()：\n{result.stdout}\n{result.stderr}'
        return json.loads(lines[-1][len(RESULT_PREFIX):])

    return _run


# ------------------------------------------------------------------ 加载


def test_plugin_loads_through_plugin_loader_unmodified(run_scenario):
    """加载器按 ``hoshino.modules.pcr-query`` 加载，服务与触发器都注册上。"""
    result = run_scenario(r'''
async def main():
    from hoshino.service import Service
    from hoshino import trigger
    report({
        'failed': [failure.name for failure in load.failed],
        'loaded': load.loaded,
        'imported': load.imported,
        'services': sorted(Service.get_loaded_services()),
        'prefixes': sorted(trigger.prefix.trie.keys()),
        'rex': sorted(pattern.pattern for pattern in trigger.rex.allrex),
        'module_file': mod.__file__,
    })

asyncio.run(main())
''')
    assert result['failed'] == []
    assert result['loaded'] == ['pcr-query']
    assert result['services'] == ['查公会', '详细查询']
    assert result['module_file'].endswith('/pcr-query/__init__.py')
    for prefix in ('查公会', '搜公会', '公会查询', '查排名', '查名次',
                   '刷新公会总表', '更新公会总表'):
        assert prefix in result['prefixes'], result['prefixes']


# ------------------------------------------------------------------ 查公会


def test_chagonghui_searches_clan_name_fragment(run_scenario):
    result = run_scenario(r'''
async def main():
    seed(ROWS)
    report(await send('查公会 事务所'))

asyncio.run(main())
''')
    assert result['handled'] is True
    assert result['send_count'] == 1
    text = result['texts'][0]
    assert '【查公会 事务所】命中 2 个 / 共 3 个公会（第191届会战）' in text
    assert '1. 807事务所   第1名   会长：会长甲   123.5亿' in text
    assert '2. 事务所分部   第3名   会长：会长丙   90.0亿' in text
    assert '甜心俱乐部' not in text


def test_chagonghui_alias_and_usage(run_scenario):
    result = run_scenario(r'''
async def main():
    seed(ROWS)
    alias = await send('搜公会 事务所')
    usage = await send('查公会')
    report({'alias': alias, 'usage': usage})

asyncio.run(main())
''')
    assert result['alias']['handled'] is True
    assert '命中 2 个' in result['alias']['texts'][0]
    assert result['usage']['handled'] is True
    assert result['usage']['texts'][0].startswith('用法：查公会 <关键词>')


def test_chagonghui_reports_empty_index(run_scenario):
    """总表没建立时给一句可执行的提示，不抛异常。"""
    result = run_scenario(r'''
async def main():
    report(await send('查公会 事务所'))

asyncio.run(main())
''')
    assert result['send_count'] == 1
    assert '公会总表还没建立' in result['texts'][0]


def test_chagonghui_miss_guides_numeric_keyword_to_rank(run_scenario):
    result = run_scenario(r'''
async def main():
    seed(ROWS)
    word = await send('查公会 不存在的公会')
    number = await send('查公会 99')
    report({'word': word, 'number': number})

asyncio.run(main())
''')
    assert '没找到名字含「不存在的公会」的公会' in result['word']['texts'][0]
    assert '查排名' not in result['word']['texts'][0]
    assert '要按名次查请用：查排名 99' in result['number']['texts'][0]


# ------------------------------------------------------------------ 查排名


def test_charank_returns_exact_rank_and_alias(run_scenario):
    result = run_scenario(r'''
async def main():
    seed(ROWS)
    by_rank = await send('查排名 2')
    alias = await send('查名次 2')
    missing = await send('查排名 99')
    bad = await send('查排名 abc')
    report({'by_rank': by_rank, 'alias': alias,
            'missing': missing, 'bad': bad})

asyncio.run(main())
''')
    assert '【查排名 2】第2名 / 共 3 个公会（第191届会战）' in result['by_rank']['texts'][0]
    assert '1. 甜心俱乐部   第2名   会长：会长乙   110.0亿' in result['by_rank']['texts'][0]
    assert '甜心俱乐部' in result['alias']['texts'][0]
    assert '公会不存在：公会总表里没有第 99 名' in result['missing']['texts'][0]
    assert result['bad']['texts'][0].startswith('用法：查排名 <名次>')


# ------------------------------------------------------- bot.finish / 未知指令


def test_bot_finish_replies_once_and_stops_the_chain(run_scenario):
    """``bot.finish`` 只发一条、走被动回复配额、且被分发器当成已处理。"""
    result = run_scenario(r'''
async def main():
    seed(ROWS)
    report(await send('查公会 事务所'))

asyncio.run(main())
''')
    assert result['handled'] is True
    assert result['send_count'] == 1
    # 07 的被动回复：必须带原始 msg_id（而不是退化成主动消息）。
    assert result['msg_ids'] == ['ROBOT1.0_ticket15-1']
    assert result['apis'] == [
        'get_group_bot_state', 'send_to_group']


def test_unregistered_command_is_silent(run_scenario):
    """``订阅`` 不是 pcr-query 的指令：不分发、不回复、不报错。"""
    result = run_scenario(r'''
async def main():
    seed(ROWS)
    report(await send('订阅 事务所'))

asyncio.run(main())
''')
    assert result['handled'] is False
    assert result['send_count'] == 0


# ------------------------------------------------------------------ 刷新


def test_refresh_requires_superuser_and_sessdata(run_scenario):
    result = run_scenario(r'''
async def main():
    ordinary = await send('刷新公会总表')
    hoshino.config.SUPERUSERS = [USER_VUIN]
    superuser = await send('刷新公会总表')
    report({'ordinary': ordinary, 'superuser': superuser})

asyncio.run(main())
''')
    assert '只有主人才能刷新公会总表' in result['ordinary']['texts'][0]
    assert '还没有配置 SESSDATA' in result['superuser']['texts'][0]
    # 两条都在联网之前就回绝：场景里 socket 已被禁，任何请求都会直接炸。
    assert result['superuser']['send_count'] == 1


# ------------------------------------------------ 详细查询（文字回退 / at_sender）


def test_detail_image_request_falls_back_to_text_with_at_sender(run_scenario):
    """当前插件没有图片版（IMAGE_FALLBACK），``图`` 只走文字；at_sender 被渲染。"""
    result = run_scenario(r'''
async def main():
    report(await send('详细查询图 1234567890123'))

asyncio.run(main())
''')
    assert result['handled'] is True
    assert result['send_count'] == 1
    assert '还没有配置游戏账号' in result['texts'][0]
    # 合成 openid 由 07 的 vuin→openid 换出来，at_sender 渲染成 at 段。
    assert result['ats'] == [['11112222333344445555666677778888']]


def test_detail_image_branch_only_sends_text(run_scenario):
    """``详细查询图`` 的图片版还没迁进来：分支只发文字，07 的图片路径不参与。

    注入假的 profile 与排版，避免联网与真实账号；断言没有 image 段、正文是
    ``IMAGE_FALLBACK`` + 文字版，成功路径不带 at（与插件约定一致）。
    """
    result = run_scenario(r'''
async def main():
    async def fake_fetch(cfg, viewer_id):
        return {'viewer_id': int(viewer_id)}

    mod._fetch_profile = fake_fetch
    mod.generate_profile_text = lambda data: '文字版正文'
    mod.load_game_config = lambda warn=None: {
        'account': 'synthetic', 'password': 'synthetic',
        'platform': 2, 'channel': 1, 'configured': True}

    report(await send('详细查询图 1234567890123'))

asyncio.run(main())
''')
    assert result['send_count'] == 1
    assert '（图片版还没迁进来，先给你文字版）' in result['texts'][0]
    assert '文字版正文' in result['texts'][0]
    assert result['images'] == [[]]
    # 成功查询按插件约定不 @ 查询人（只有出错才 at_sender）。
    assert result['ats'] == [[]]


def test_detail_usage_without_viewer_id(run_scenario):
    result = run_scenario(r'''
async def main():
    report(await send('详细查询'))

asyncio.run(main())
''')
    assert result['texts'][0].startswith('用法：详细查询 <13位uid>')


# ------------------------------------------------------------------ 定时任务


def test_every_scheduled_job_is_registered(run_scenario):
    """模块里每个 ``@sv.scheduled_job`` 都在 APScheduler 里，cron 时刻原样。"""
    result = run_scenario(r'''
import ast

async def main():
    from hoshino.compat.scheduler import scheduler

    def decorated_names(path):
        tree = ast.parse(open(path, encoding='utf8').read())
        names = []
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if (isinstance(dec, ast.Call)
                        and isinstance(dec.func, ast.Attribute)
                        and dec.func.attr == 'scheduled_job'):
                    names.append(node.name)
        return names

    expected = decorated_names(mod.__file__)
    jobs = {}
    for job in scheduler.get_jobs():
        fields = {field.name: str(field) for field in job.trigger.fields}
        jobs[job.func.__name__] = fields
    report({'expected': expected, 'jobs': jobs})

asyncio.run(main())
''')
    assert result['expected'], 'pcr-query 一个定时任务都没有？'
    assert set(result['jobs']) == set(result['expected']), result
    clan = result['jobs']['refresh_clan_index_scheduled']
    assert (clan['hour'], clan['minute']) == ('5', '10')


def test_clan_refresh_job_runs_only_inside_battle_window(run_scenario):
    """触发已注册的 job：窗口内调用一次刷新，窗口外一次都不调，且不发网络。"""
    result = run_scenario(r'''
async def main():
    from hoshino.compat.scheduler import scheduler

    calls = []

    async def fake_refresh():
        calls.append(1)
        return 'stub'

    mod.refresh_clan_index = fake_refresh
    job = next(job for job in scheduler.get_jobs()
               if job.func.__name__ == 'refresh_clan_index_scheduled')

    mod.window.in_battle_window = lambda today: True
    await job.func()
    inside = len(calls)

    mod.window.in_battle_window = lambda today: False
    await job.func()
    outside = len(calls)

    report({'inside': inside, 'outside': outside})

asyncio.run(main())
''')
    assert result['inside'] == 1
    assert result['outside'] == 1


# ------------------------------------------------------------------ 数据库


def test_clan_index_db_lives_under_temp_home_without_identity_columns(run_scenario):
    """``clan_index.db`` 是可重建缓存：落在 $HOME 下，表里没有任何身份键。"""
    result = run_scenario(r'''
async def main():
    seed(ROWS)
    path = mod.store.db_path
    conn = sqlite3.connect(path)
    columns = {}
    for table in ('clan_rank', 'clan_meta'):
        columns[table] = [row[1] for row in conn.execute(
            f'PRAGMA table_info({table})')]
    conn.close()
    report({'path': path, 'columns': columns})

asyncio.run(main())
''')
    # 场景里的 $HOME 就是 tmp_path；这里只断言落在 $HOME 下、不落真实 home。
    assert result['path'].endswith('/.hoshino/pcr_query/clan_index.db')
    assert not result['path'].startswith(os.path.expanduser('~/.hoshino'))
    identity_keys = ('openid', 'vuin', 'user_id', 'uid', 'qq')
    for table, cols in result['columns'].items():
        lowered = [name.lower() for name in cols]
        for column in lowered:
            for key in identity_keys:
                assert key not in column, (table, cols)
    assert result['columns']['clan_rank'] == [
        'battle_id', 'battle_name', 'ranking_time', 'rank', 'clan_name',
        'leader_name', 'damage']
    assert result['columns']['clan_meta'] == ['key', 'value']
