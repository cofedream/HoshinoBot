"""ticket 17：kanna 启动序列、关闭顺序与 WebUI 结论。

kanna 是外部仓库（`KANNA_REPO`，默认主 checkout 旁的只读 clone），所有用例都在
**子进程**里跑，且：

- 不联网（`~httpx+~websockets` 驱动只建 client；kanna 登录/查询全部打桩）；
- `HOME` 指向 `tmp_path`，不写真实 `~/.hoshino`；
- `pcr_sqla` 单例改指向临时 SQLite，真实 `resource/data/data.db` 只读；
- `monitor_registry._PATH` 改指向临时 `monitors.json`，不写外部仓库。

本地运行前在 worktree 里建**未跟踪**软链（不要提交）::

    ln -s /path/to/kanna_connection_redive_2 \
          hoshino/modules/kanna_connection_redive_2

缺软链时整个文件 skip。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
KANNA_MODULE = REPO_ROOT / 'hoshino' / 'modules' / 'kanna_connection_redive_2'
KANNA_REPO = Path(
    os.environ.get(
        'KANNA_REPO',
        '/home/coffee/Projects/github/kanna_connection_redive_2',
    )
)
KANNA_REAL_DB = KANNA_REPO / 'resource' / 'data' / 'data.db'

pytestmark = pytest.mark.skipif(
    not (KANNA_MODULE / 'database' / 'dal.py').is_file(),
    reason='未安装 kanna：请在 hoshino/modules/ 下建本地软链（不要提交）',
)

SELF_ID = 4011264549

#: 真实注册的 5 个 `@nonebot.on_startup`，顺序 = kanna 模块 import 顺序。
#: 票面写 8 个不准；`jjckiller/query_jjc.py` 的钩子不注册（该模块从未被 import）。
#: 账号/登录迁到 pcr-account 后，kanna 只剩 `bootstrap.init_database` 一个建表钩子
#: （`client.apiclient.init` 与 `login.init_database` 已随 client/、login.py 删除）。
EXPECTED_STEPS = [
    'kanna_connection_redive_2.bootstrap.init_database',
    'kanna_connection_redive_2.clanbattle.start_loop_handle',
    'kanna_connection_redive_2.clanbattle.announce_restart_monitor_exit',
    'kanna_connection_redive_2.clanbattle.refresh_record',
    'kanna_connection_redive_2.jjckiller.start_loop_handle',
]

PRELUDE = r'''
import asyncio, json, logging, os, sys, tempfile, types
from pathlib import Path
from types import SimpleNamespace

# --- nb1 shim（ticket 08/09）------------------------------------------------
import hoshino
from hoshino.compat.nonebot import install_nonebot_shims

hoshino.config.COMMAND_START = {'', '/'}
install_nonebot_shims()


# --- kanna 依赖、但本仓库没有的两个兄弟模块 ---------------------------------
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

from hoshino import msghandler, service, startup
from hoshino.compat.bot import BotProxy
from hoshino.compat.event import CQEvent
from hoshino.compat.message import Message
from hoshino.modules.kanna_connection_redive_2 import clanbattle
from hoshino.modules.kanna_connection_redive_2.basedata import ItemID
from hoshino.modules.kanna_connection_redive_2.database import dal as kdal
from hoshino.modules.kanna_connection_redive_2.util import monitor_registry

SELF_ID = 4011264549


def collect_logs(logger_name):
    records = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    logging.getLogger(logger_name).addHandler(Capture())
    return records


async def use_temp_db(tmpdir):
    fresh = kdal.SQALA(str(Path(tmpdir) / 'data.db'))
    kdal.pcr_sqla.engine = fresh.engine
    kdal.pcr_sqla.async_session = fresh.async_session
    kdal.pcr_sqla.url = fresh.url
    await kdal.pcr_sqla.create_all()
    return kdal.pcr_sqla


def use_temp_monitor_registry(tmpdir):
    monitor_registry._PATH = Path(tmpdir) / 'monitors.json'
    monitor_registry.reset_state()
    return monitor_registry._PATH


def text_of(adapter_message):
    extract = getattr(adapter_message, 'extract_plain_text', None)
    return extract() if callable(extract) else str(adapter_message)


class FakeStore:
    def __init__(self, pairs):
        self._v2o = {int(vuin): openid for vuin, openid in pairs.items()}
        self._o2v = {openid: int(vuin) for vuin, openid in pairs.items()}

    def vuin_to_openid(self, vuin):
        return self._v2o.get(int(vuin))

    def openid_to_vuin(self, openid, *, create=True):
        return self._o2v.get(openid)

    def register_group(self, openid, *, create=True):
        return self.openid_to_vuin(openid, create=create)


def make_bot(store):
    bot = BotProxy(store=store)
    bot.sent = []

    async def call_api(api, **params):
        bot.sent.append((api, params))
        return {'ok': True}

    bot._call_api = call_api
    return bot


def make_event(text, message_id, *, user_id=700001, group_id=800001,
               to_me=False):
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
        'sender': {'user_id': user_id, 'role': 'member', 'nickname': '测试员'},
    })


async def seed_account(user_id, *, viewer_id=12345, name='测试员'):
    """账号库已归 pcr-account：经它的进程级单例写，kanna 只读。

    本文件的 HOME 指向 tmp_path，``PCR_ACCOUNT_DATA_DIR`` 未设时它的默认库
    落在临时 HOME 下，不会碰到真实的 ``~/.pcr_account``。
    """
    from pcr_account.runtime import get_ready_service

    service = await get_ready_service()
    await service.store.add_account(user_id, {
        'platform': 0,
        'viewer_id': viewer_id,
        'name': name,
        'is_default': 1,
    })
'''


def _clean_env(home: Path) -> dict:
    """离线子进程环境：剥离代理、临时 HOME、固定 self_id。"""
    env = {
        key: value for key, value in os.environ.items()
        if key.lower() not in {
            'http_proxy', 'https_proxy', 'all_proxy', 'no_proxy',
            'node_use_env_proxy',
        }
    }
    env['HOME'] = str(home)
    env['HOSHINO_SELF_ID'] = str(SELF_ID)
    env['PYTHONPATH'] = str(REPO_ROOT)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env.setdefault('HOSHINO_DRIVER', '~httpx+~websockets')
    return env


@pytest.fixture
def run_kanna(tmp_path):
    home = tmp_path / 'home'
    home.mkdir()

    def _run(code: str, *, env=None, timeout=180) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, '-c', PRELUDE + '\n' + code],
            cwd=str(REPO_ROOT),
            env={**_clean_env(home), **(env or {})},
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    return _run


def _marker(stdout: str, name: str):
    for line in reversed(stdout.splitlines()):
        if line.startswith(name + '='):
            return json.loads(line[len(name) + 1:])
    raise AssertionError(f'{name} 未出现在 stdout：\n{stdout}')


# ------------------------------------------------------- 盘点真实 startup 钩子


def test_kanna_registers_five_startup_hooks_in_dependency_order(run_kanna):
    code = r'''
print('STEPS=' + json.dumps([step.name for step in startup.list_steps()]))
'''
    result = run_kanna(code)
    assert result.returncode == 0, result.stderr

    steps = _marker(result.stdout, 'STEPS')
    # 票面写 8 个；实际只有 5 个。多余的钩子不能凭空出现。
    assert steps == EXPECTED_STEPS
    assert len(steps) == 5
    # `jjckiller/query_jjc.py` 的钩子不在列：该模块没有被 import。
    assert not any('query_jjc' in name for name in steps)
    # 依赖顺序：建表在写库的 refresh_record 之前；两个后台池最后各自启动。
    assert steps.index('kanna_connection_redive_2.bootstrap.init_database') < \
        steps.index('kanna_connection_redive_2.clanbattle.refresh_record')
    assert steps[-1] == 'kanna_connection_redive_2.jjckiller.start_loop_handle'
    # 已迁出 kanna 的两个钩子不能再回来（否则说明 login/client 被恢复了一半）。
    assert not any('login.init_database' in name or 'apiclient.init' in name
                   for name in steps)


# ------------------------------------------------- 按序执行、幂等与 ready 日志


def test_run_startups_executes_in_order_and_is_idempotent(run_kanna):
    code = r'''
async def main():
    tmp = Path(tempfile.mkdtemp())
    await use_temp_db(tmp)
    monitor_path = use_temp_monitor_registry(tmp)
    logs = collect_logs('hoshino.startup')

    first = await startup.run_startups()
    await asyncio.sleep(0.01)  # 让两个 pool 的 task_loop 真正跑起来
    tasks_after_first = len(asyncio.all_tasks())
    jobs = sorted(job.func.__name__ if hasattr(job.func, '__name__') else str(job.func)
                  for job in service.scheduler.get_jobs())
    pool_loops = {
        'clanbattle': clanbattle.clanbattle_pool.loop_num,
        'arena': __import__(
            'hoshino.modules.kanna_connection_redive_2.jjckiller',
            fromlist=['arena_pool']).arena_pool.loop_num,
    }

    second = await startup.run_startups()
    tasks_after_second = len(asyncio.all_tasks())

    import sqlite3
    table_names = sorted(row[0] for row in sqlite3.connect(
        str(tmp / 'data.db')).execute(
            "select name from sqlite_master where type='table'"))

    print('RUN=' + json.dumps({
        'steps': first.steps,
        'completed': first.completed,
        'failed_step': first.failed_step,
        'error': first.error,
        'kanna_ready': first.kanna_ready,
        'background_tasks': first.background_tasks,
        'jobs': jobs,
        'pool_loops': pool_loops,
        'logs': logs,
        'second_skipped': second.skipped,
        'tasks_after_first': tasks_after_first,
        'tasks_after_second': tasks_after_second,
        'monitor_path_exists': monitor_path.exists(),
        'db_tables': table_names,
        'expected_tables': sorted(kdal.DataBase.metadata.tables),
    }, ensure_ascii=False))

    await startup.shutdown()


asyncio.run(main())
'''
    result = run_kanna(code)
    assert result.returncode == 0, result.stderr
    data = _marker(result.stdout, 'RUN')

    assert data['steps'] == EXPECTED_STEPS
    assert data['completed'] == EXPECTED_STEPS
    assert data['failed_step'] is None and data['error'] is None
    assert data['kanna_ready'] is True

    # 每一步都有带序号/名字的日志：顺序错了看日志就能定位到第几步。
    logs = data['logs']
    for index, name in enumerate(EXPECTED_STEPS, start=1):
        assert any(line.startswith(f'startup [{index}/5] {name}') for line in logs), name
    assert any(line.startswith('kanna ready') for line in logs)
    # 3 条定时任务：BOSS 信息、出刀记录、BOX 缓存自动刷新。
    assert data['jobs'] == ['auto_refresh_box_cache', 'refresh_boss_info',
                            'refresh_record']
    assert data['pool_loops'] == {'clanbattle': 1, 'arena': 1}
    assert data['db_tables'] == data['expected_tables'], \
        'bootstrap.init_database 没有建表'
    # 账号表已归 pcr-account（它自己的 @on_startup 建），kanna 只剩业务表。
    assert 'recorddao' in data['db_tables'] and 'noticecache' in data['db_tables']
    assert 'account' not in data['db_tables'], '账号表不该再由 kanna 建'
    assert not data['monitor_path_exists'], '启动不应写监控登记'

    # 幂等：第二次调用不重跑钩子（不新增后台任务）。
    assert data['second_skipped'] is True
    assert data['tasks_after_second'] == data['tasks_after_first']
    assert any('跳过重复执行' in line for line in logs)


# ----------------------------------------------------- 失败阻断后续并指向步骤


def test_startup_failure_blocks_remaining_steps_and_names_the_step(run_kanna):
    code = r'''
async def main():
    tmp = Path(tempfile.mkdtemp())
    await use_temp_db(tmp)
    use_temp_monitor_registry(tmp)
    logs = collect_logs('hoshino.startup')

    reached = []

    async def injected_fail():
        reached.append('fail')
        raise RuntimeError('boom')

    async def injected_later():
        reached.append('later')

    # 插在 bootstrap.init_database 之后：前面的真实步骤照常跑，后面的必须被阻断。
    service._startup_funcs.insert(2, (None, injected_fail))
    service._startup_funcs.append((None, injected_later))

    failure = None
    try:
        await startup.run_startups()
    except startup.StartupError as exc:
        failure = {
            'message': str(exc),
            'step': exc.step.name,
            'remaining': exc.remaining,
        }

    report = startup.last_report()
    print('FAIL=' + json.dumps({
        'failure': failure,
        'completed': report.completed,
        'failed_step': report.failed_step,
        'error': report.error,
        'reached': reached,
        'logs': logs,
    }, ensure_ascii=False))


asyncio.run(main())
'''
    result = run_kanna(code)
    assert result.returncode == 0, result.stderr
    data = _marker(result.stdout, 'FAIL')

    failure = data['failure']
    assert failure is not None, data['logs']
    assert failure['step'] == '__main__.injected_fail'
    assert 'injected_fail' in failure['message']
    assert '后续' in failure['message']

    # 前两步跑了，失败步之后的步骤（含 injected_later 与真实 kanna 钩子）全部没跑。
    assert data['reached'] == ['fail']
    assert data['completed'] == EXPECTED_STEPS[:2]
    assert data['failed_step'] == '__main__.injected_fail'
    # 5 个真实钩子 + 注入失败 + 注入后续 = 7 步；失败在第 3 步，剩 4 步。
    assert failure['remaining'] == 4

    logs = data['logs']
    assert any(line.startswith('startup [3/7] __main__.injected_fail 失败')
               for line in logs)
    assert any(line.startswith('startup [3/7] __main__.injected_fail ...')
               for line in logs)
    assert not any('kanna ready' in line for line in logs)


# ------------------------------------------------------------ 关闭顺序与残留


def test_shutdown_stops_scheduler_then_background_tasks_and_releases_db(run_kanna):
    code = r'''
async def main():
    tmp = Path(tempfile.mkdtemp())
    await use_temp_db(tmp)
    use_temp_monitor_registry(tmp)
    await startup.run_startups()
    await asyncio.sleep(0.01)
    service.scheduler.start()
    running_before = service.scheduler.running
    bg_before = sorted(task.get_name() for task in startup._startup_tasks)
    logs = collect_logs('hoshino.startup')

    db_path = str(tmp / 'data.db')
    await startup.shutdown()

    import sqlite3
    exclusive = {'ok': True, 'error': None}
    try:
        conn = sqlite3.connect(db_path)
        conn.execute('BEGIN EXCLUSIVE')
        conn.rollback()
        conn.close()
    except Exception as exc:
        exclusive = {'ok': False, 'error': f'{type(exc).__name__}: {exc}'}

    residue = sorted(path.name for path in Path(tmp).glob('*')
                     if path.suffix in {'.tmp', '-journal', '-wal'} or path.name.endswith('.tmp'))

    print('SHUTDOWN=' + json.dumps({
        'running_before': running_before,
        'running_after': service.scheduler.running,
        'bg_before': bg_before,
        'bg_after': len(startup._startup_tasks),
        'exclusive': exclusive,
        'residue': residue,
        'logs': logs,
    }, ensure_ascii=False))


asyncio.run(main())
'''
    result = run_kanna(code)
    assert result.returncode == 0, result.stderr
    data = _marker(result.stdout, 'SHUTDOWN')

    assert data['running_before'] is True
    assert data['running_after'] is False
    # 启动期间创建的常驻后台任务：clanbattle / jjckiller 两个后台池各 1 个。
    assert len(data['bg_before']) >= 2, data['bg_before']
    assert data['bg_after'] == 0
    assert data['exclusive']['ok'] is True, data['exclusive']
    assert data['residue'] == [], data['residue']

    logs = data['logs']
    stop_scheduler = next(i for i, line in enumerate(logs) if '停止定时任务' in line)
    cancel_tasks = next(i for i, line in enumerate(logs) if '已取消' in line)
    released = next(i for i, line in enumerate(logs) if 'SQLite 连接已释放' in line)
    done = next(i for i, line in enumerate(logs) if line.startswith('shutdown 完成'))
    assert stop_scheduler < cancel_tasks < released < done, logs
    assert 'Task was destroyed' not in result.stderr


# ------------------------------------------ hoshino.init 的接线与关闭倒序（WS）


def test_hoshino_init_wires_startup_and_shutdown_around_adapter(run_kanna):
    code = r'''
def _install_stubs():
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


async def main():
    # 生产路径：MODULES_ON 里只有 kanna，由 hoshino.init() 走 plugin_loader 加载。
    hoshino.config.MODULES_ON = {'kanna_connection_redive_2'}
    _install_stubs()
    driver = hoshino.init(driver='~httpx+~websockets')

    tmp = Path(tempfile.mkdtemp())
    await use_temp_db(tmp)
    use_temp_monitor_registry(tmp)
    logs = collect_logs('hoshino.startup')

    startup_hooks = [getattr(func, '__name__', str(func))
                     for func in driver._lifespan._startup_funcs]
    shutdown_hooks = [getattr(func, '__qualname__', str(func))
                      for func in driver._lifespan._shutdown_funcs]

    hook = next(func for func in driver._lifespan._startup_funcs
                if getattr(func, '__name__', '') == '_hoshino_startup')
    await hook()
    report = startup.last_report()
    running_after_startup = service.scheduler.running

    await startup.shutdown()

    print('INIT=' + json.dumps({
        'loaded': LOAD_RESULT.loaded,
        'failed': [(f.name, f.error) for f in LOAD_RESULT.failed],
        'startup_hooks': startup_hooks,
        'shutdown_hooks': shutdown_hooks,
        'steps': report.steps,
        'completed': report.completed,
        'kanna_ready': report.kanna_ready,
        'running_after_startup': running_after_startup,
        'running_after_shutdown': service.scheduler.running,
        'logs': logs,
    }, ensure_ascii=False))


asyncio.run(main())
'''
    result = run_kanna(code)
    assert result.returncode == 0, result.stderr
    data = _marker(result.stdout, 'INIT')

    assert data['loaded'] == ['kanna_connection_redive_2']
    assert data['failed'] == []
    assert data['steps'] == EXPECTED_STEPS
    assert data['completed'] == EXPECTED_STEPS
    assert data['kanna_ready'] is True
    assert any(line.startswith('kanna ready') for line in data['logs'])

    assert '_hoshino_startup' in data['startup_hooks']
    # nb2 的 shutdown 钩子倒序执行：hoshino 的关闭必须排在 adapter.shutdown 之后
    # 注册（= 先执行），先停调度器/后台任务，再让 adapter 断 WS。
    assert data['shutdown_hooks'][-1].endswith('._hoshino_shutdown')
    assert any('shutdown' in name and not name.endswith('_hoshino_shutdown')
               for name in data['shutdown_hooks'][:-1])

    assert data['running_after_startup'] is True
    assert data['running_after_shutdown'] is False


# ------------------------------------------------- monitor_registry 的 bot_id


def test_monitor_registration_records_self_id_as_bot_id(run_kanna):
    code = r'''
class FakeClient:
    """只满足 ClanBattle.init 的最小游戏客户端；不发任何网络请求。"""

    async def home_index(self):
        return SimpleNamespace(user_clan=SimpleNamespace(clan_id=123456))

    async def load_index(self):
        return SimpleNamespace(
            user_info=SimpleNamespace(viewer_id=12345, user_name='测试员'),
            item_list=[SimpleNamespace(id=ItemID.clanbattle_coin.value, stock=0)],
        )

    async def clan_battle_top(self, clan_id, coin):
        return SimpleNamespace(
            clan_battle_id=1,
            damage_history=[],
            user_clan=SimpleNamespace(clan_name='测试公会'),
            lap_num=1,
            boss_info=[],
        )

    async def clan_info(self, clan_id):
        return SimpleNamespace(clan=SimpleNamespace(members=[]))


async def main():
    tmp = Path(tempfile.mkdtemp())
    await use_temp_db(tmp)
    monitor_path = use_temp_monitor_registry(tmp)
    await seed_account(700001, viewer_id=12345, name='测试员')

    async def fake_query(account, is_force=False):
        return FakeClient()

    clanbattle.query = fake_query

    bot = make_bot(FakeStore({700001: 'USER', 800001: 'GROUP'}))
    dispatcher = msghandler.MessageDispatcher(bot=bot)
    event = make_event('出刀监控', 601)
    ok = await dispatcher.dispatch(bot, event)

    data = json.loads(monitor_path.read_text(encoding='utf-8'))
    entry = data['monitors'][0]
    leftovers = sorted(path.name for path in Path(tmp).glob('*')
                       if path.name.endswith('.tmp'))

    print('MONITOR=' + json.dumps({
        'ok': ok,
        'event_self_id': event['self_id'],
        'config_self_id': hoshino.config.SELF_ID,
        'event_user_id': event['user_id'],
        'entry': entry,
        'monitor_path': str(monitor_path),
        'leftovers': leftovers,
        'replies': [text_of(params['message']) for api, params in bot.sent
                    if api == 'send_to_group'],
    }, ensure_ascii=False))


asyncio.run(main())
'''
    result = run_kanna(code)
    assert result.returncode == 0, result.stderr
    data = _marker(result.stdout, 'MONITOR')

    assert data['ok'] is True
    assert data['config_self_id'] == SELF_ID
    assert data['event_self_id'] == SELF_ID
    entry = data['entry']
    assert entry['bot_id'] == SELF_ID
    assert entry['bot_id'] == data['event_self_id']
    assert entry['kind'] == 'clan'
    assert entry['group_id'] == 800001
    assert entry['user_id'] == data['event_user_id'] == 700001
    assert entry['loop_num'] == 1
    assert data['leftovers'] == []
    assert any('开始监控中' in reply for reply in data['replies'])


# --------------------------------------------------- 重启两次：无端口/文件锁残留


RESTART_CODE = r'''
def own_listening_ports():
    """本进程持有的 TCP LISTEN 端口（扫 /proc/self/fd + /proc/self/net/tcp*）。"""
    inodes = set()
    for fd in os.listdir('/proc/self/fd'):
        try:
            target = os.readlink(f'/proc/self/fd/{fd}')
        except OSError:
            continue
        if target.startswith('socket:['):
            inodes.add(target[len('socket:['):-1])
    ports = []
    for table in ('/proc/self/net/tcp', '/proc/self/net/tcp6'):
        try:
            with open(table, encoding='utf-8') as fp:
                next(fp)
                for line in fp:
                    parts = line.split()
                    if parts[3] != '0A':  # TCP_LISTEN
                        continue
                    if parts[9] in inodes:
                        ports.append(int(parts[1].split(':')[1], 16))
        except FileNotFoundError:
            continue
    return sorted(set(ports))


async def main():
    state = Path(os.environ['STATE_DIR'])
    state.mkdir(parents=True, exist_ok=True)
    await use_temp_db(state)
    monitor_path = use_temp_monitor_registry(state)

    logs = collect_logs('hoshino.startup')
    report = await startup.run_startups()
    await asyncio.sleep(0.01)
    service.scheduler.start()

    web_modules = [name for name in
                   ('quart', 'fastapi', 'uvicorn', 'flask')
                   if name in sys.modules]
    # 启动完成后本进程没有任何 TCP 监听端口：kanna 不再起 WebUI。
    listening_after_startup = own_listening_ports()

    ready_line = next((line for line in logs if line.startswith('kanna ready')), None)
    await startup.shutdown()
    listening_after_shutdown = own_listening_ports()

    print('RESTART=' + json.dumps({
        'index': int(os.environ['RUN_INDEX']),
        'steps': report.steps,
        'completed': report.completed,
        'kanna_ready': report.kanna_ready,
        'ready_line': ready_line,
        'web_modules': web_modules,
        'webui_dir_exists': (Path(os.environ['KANNA_REPO']) / 'webui').exists(),
        'listening_after_startup': listening_after_startup,
        'listening_after_shutdown': listening_after_shutdown,
        'monitor_path': str(monitor_path),
        'monitors_exists': monitor_path.exists(),
    }, ensure_ascii=False))


asyncio.run(main())
'''


def test_restart_twice_leaves_no_port_or_file_lock(tmp_path):
    home = tmp_path / 'home'
    home.mkdir()
    state = tmp_path / 'state'
    code = PRELUDE + '\n' + RESTART_CODE
    runs = []
    for index in (1, 2):
        result = subprocess.run(
            [sys.executable, '-c', code],
            cwd=str(REPO_ROOT),
            env={
                **_clean_env(home),
                'STATE_DIR': str(state),
                'RUN_INDEX': str(index),
                'KANNA_REPO': str(KANNA_REPO),
            },
            capture_output=True,
            text=True,
            timeout=180,
        )
        assert result.returncode == 0, result.stderr
        assert 'Task was destroyed' not in result.stderr
        runs.append(_marker(result.stdout, 'RESTART'))

    for expected_index, run in enumerate(runs, start=1):
        assert run['index'] == expected_index
        assert run['steps'] == EXPECTED_STEPS
        assert run['completed'] == EXPECTED_STEPS
        assert run['kanna_ready'] is True
        assert run['ready_line'] is not None
        # 第二次冷启动也完整 ready，说明第一次退出没有留下会挡路的状态。
        assert run['web_modules'] == [], run['web_modules']
        assert run['webui_dir_exists'] is False
        # 启动/关闭全程没有本进程持有的 LISTEN socket（无 WebUI、无 ASGI server）。
        assert run['listening_after_startup'] == [], run['listening_after_startup']
        assert run['listening_after_shutdown'] == [], run['listening_after_shutdown']

    # 两次退出后：没有临时文件/文件锁残留。
    residue = sorted(path.name for path in state.glob('*')
                     if path.suffix in {'.tmp', '-journal', '-wal'}
                     or path.name.endswith('.tmp'))
    assert residue == [], residue
    assert (state / 'data.db').is_file()

    import sqlite3
    conn = sqlite3.connect(str(state / 'data.db'))
    conn.execute('BEGIN EXCLUSIVE')
    conn.rollback()
    conn.close()

    # 注：旧 kanna WebUI 用的 15630 现在由 Gensokyo 占用（外部服务），
    # 本测试不碰它；kanna HEAD 已无 WebUI，进程也不监听任何端口。
