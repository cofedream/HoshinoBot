"""工单 05 验收：pcr-friends / pcr-account 作为外部插件接入 HoshinoBot。

两个插件都不在本仓库里：按 README「扩展模块」以软链放进
``hoshino/modules/<name>`` 并加入 ``MODULES_ON``。本文件在**子进程**里用临时
目录构造同样的软链布局，再走生产加载路径（plugin_loader → ``hoshino.modules``
→ ``MODULES_ON``），逐条验收：

- ``pcr-account`` 与 ``pcr-friends`` 都加载成功，失败列表为空，且实际导入的
  是本地 checkout 的 pcr-account（含好友协议），不是 venv 里已发布的旧版本；
- ``好友`` Service 注册成功（bundle ``pcr好友``、默认启用、可见、有帮助文本），
  ``账号管理`` Service 注册 ``重登pcr``；
- 三条查询与五条写命令的群聊触发器、私聊全局命令名与别名都注册上，且不存在
  ``好友帮助`` 命令；
- 宿主帮助（botmanage/help.py）能展示 ``帮助pcr好友`` 分类与 ``帮助好友``
  服务说明；
- 群聊写命令走 Service 触发器、私聊写命令走全局命令；非法目标不加载账号服务、
  不发请求。

隔离约定：``HOME`` 指向临时目录（不写真实 ``~/.hoshino``）、账号数据目录指向
临时目录、禁网、不连数据库、不登录游戏账号、不含真实 openid。

外部插件根目录用环境变量指定；未设置或目录不对时整份用例 skip::

    HOSHINO_PCR_FRIENDS_ROOT=/path/to/pcr-friends \
    HOSHINO_PCR_ACCOUNT_ROOT=/path/to/pcr-account \
        .venv/bin/python -m pytest tests/test_pcr_friends_compat.py

``pcr-account`` 的 ``lib/`` 会被插到子进程 ``sys.path`` 最前面，确保验证的是
本地 checkout 的未发布协议（发布前用 editable/PYTHONPATH 验证的做法，见
README「扩展模块」）。
"""

import json
import os
from pathlib import Path

import pytest

ENV_FRIENDS_ROOT = 'HOSHINO_PCR_FRIENDS_ROOT'
ENV_ACCOUNT_ROOT = 'HOSHINO_PCR_ACCOUNT_ROOT'
RESULT_PREFIX = 'TICKET05_RESULT='

# 好友命令的群聊入口（Service 触发器）与私聊入口（全局 on_command）应一致。
EXPECTED_PREFIX_OWNERS = {
    '查好友': '好友',
    '好友列表': '好友',
    '查好友申请': '好友',
    '收到的申请': '好友',
    '查已发申请': '好友',
    '发出的申请': '好友',
    '加好友': '好友',
    '同意好友': '好友',
    '接受好友': '好友',
    '拒绝好友': '好友',
    '取消申请': '好友',
    '取消好友申请': '好友',
    '删好友': '好友',
    '删除好友': '好友',
    '重登pcr': '账号管理',
}

EXPECTED_COMMANDS = {
    '查好友': ['好友列表'],
    '查好友申请': ['收到的申请'],
    '查已发申请': ['发出的申请'],
    '加好友': [],
    '同意好友': ['接受好友'],
    '拒绝好友': [],
    '取消申请': ['取消好友申请'],
    '删好友': ['删除好友'],
    '重登pcr': [],
}

INVALID_TARGET_HINT = '目标必须是完整的 13 位数字 viewer_id'


def _root_from_env(env_name: str) -> Path:
    raw = os.environ.get(env_name)
    if not raw:
        pytest.skip(f'未设置 {env_name}，跳过 pcr-friends 兼容用例')
    root = Path(raw)
    if not (root / '__init__.py').is_file() or not (root / 'service.py').is_file():
        pytest.skip(f'{env_name}={raw} 不是预期的插件仓库（缺 __init__.py / service.py）')
    return root.resolve()


@pytest.fixture(scope='session')
def friends_root() -> Path:
    return _root_from_env(ENV_FRIENDS_ROOT)


@pytest.fixture(scope='session')
def account_root() -> Path:
    root = _root_from_env(ENV_ACCOUNT_ROOT)
    if not (root / 'lib' / 'pcr_account' / '__init__.py').is_file():
        pytest.skip(f'{ENV_ACCOUNT_ROOT}={root} 缺 lib/pcr_account（不是 pcr-account checkout）')
    return root


PRELUDE = r'''
import asyncio
import importlib
import json
import os
import socket
import sys
import time


def _forbid_network(*args, **kwargs):
    raise AssertionError('测试禁网：pcr-friends 兼容用例里发生了网络访问')


socket.socket.connect = _forbid_network
socket.create_connection = _forbid_network

# 本地 checkout 的 pcr-account 必须压过 venv 里已发布的旧版本。
sys.path.insert(0, os.environ['PFR_ACCOUNT_LIB'])

import hoshino
import hoshino.modules as _modules

# 临时目录里的 pcr-friends / pcr-account 软链 = README 里的安装布局。
_modules.__path__ = [os.environ['PFR_MODULES_PARENT'], *_modules.__path__]
importlib.invalidate_caches()

from hoshino.compat.nonebot import install_nonebot_shims

install_nonebot_shims()

import hoshino.config as config

config.MODULES_ON = {'pcr-account', 'pcr-friends'}
# 生产 __bot__.py 同时允许裸命令与 / 前缀，私聊入口按它匹配。
config.COMMAND_START = {'', '/'}

from hoshino import plugin_loader, trigger
from hoshino.service import Service, get_commands

os.environ.pop(plugin_loader.SKIP_ENV, None)
load = plugin_loader.load_modules()  # 默认从 config.MODULES_ON 取

mod = importlib.import_module('hoshino.modules.pcr-friends')
account_mod = importlib.import_module('hoshino.modules.pcr-account')
help_mod = importlib.import_module('hoshino.modules.botmanage.help')

import pcr_account
from pcr_client.base import BaseClient

from hoshino import msghandler
from hoshino.compat.event import CQEvent
from hoshino.compat.message import Message

GROUP_ID = 800001
USER_ID = 700002
SELF_ID = 4011264549
_seq = [0]


class FakeBot:
    def __init__(self):
        self.sent = []
        self.config = config

    def remember_event(self, event):
        pass

    async def send(self, event, message, at_sender=False, **kwargs):
        self.sent.append((str(message), at_sender, kwargs))


def make_event(text, *, message_type='group', to_me=False, role='member'):
    _seq[0] += 1
    i = _seq[0]
    data = {
        'post_type': 'message',
        'time': int(time.time()),
        'message_type': message_type,
        'sub_type': 'normal' if message_type == 'group' else 'friend',
        'self_id': SELF_ID,
        'user_id': USER_ID,
        'message_id': i,
        'raw_message_id': f'ROBOT1.0_ticket05-{i}',
        'message': Message(text),
        'raw_message': text,
        'to_me': to_me,
        'sender': {'user_id': USER_ID, 'nickname': '测试员'},
    }
    if message_type == 'group':
        data['group_id'] = GROUP_ID
    if role is not None:
        data['sender']['role'] = role
    return CQEvent(data)


def report(value):
    print('TICKET05_RESULT=' + json.dumps(value, ensure_ascii=False))
'''


@pytest.fixture
def run_scenario(run_python, friends_root, account_root, tmp_path):
    """在子进程里跑一段场景体，返回 ``report()`` 的 JSON。"""

    plugins = tmp_path / 'plugins'
    plugins.mkdir()
    (plugins / 'pcr-friends').symlink_to(friends_root, target_is_directory=True)
    (plugins / 'pcr-account').symlink_to(account_root, target_is_directory=True)
    env = {
        'HOME': str(tmp_path),
        'PFR_MODULES_PARENT': str(plugins),
        'PFR_ACCOUNT_LIB': str(account_root / 'lib'),
        'PFR_TMP': str(tmp_path),
        'PCR_ACCOUNT_DATA_DIR': str(tmp_path / 'pcr_account'),
        'PCR_CLIENT_DATA_DIR': str(tmp_path / 'pcr_client'),
        'PYTHONDONTWRITEBYTECODE': '1',
    }

    def _run(body):
        result = run_python(PRELUDE + '\n' + body, env=env)
        assert result.returncode == 0, (
            f'场景失败（exit={result.returncode}）\n'
            f'--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}')
        lines = [line for line in result.stdout.splitlines()
                 if line.startswith(RESULT_PREFIX)]
        assert lines, f'场景没有 report()：\n{result.stdout}\n{result.stderr}'
        return json.loads(lines[-1][len(RESULT_PREFIX):])

    return _run


# ------------------------------------------------------------------ 加载与注册


def test_plugins_load_and_register_services_commands_and_help(run_scenario,
                                                              friends_root,
                                                              account_root):
    result = run_scenario(r'''
async def main():
    services = Service.get_loaded_services()
    friends = services['好友']
    bundles = {name: sorted(s.name for s in svs)
               for name, svs in Service.get_bundles().items()}
    prefixes = sorted(trigger.prefix.trie.keys())
    owners = {
        key: sorted({sf.sv.name for sf in trigger.prefix.trie[key]})
        for key in prefixes
    }
    commands = [
        {
            'names': list(command.names),
            'aliases': list(command.aliases),
            'service': command.service.name if command.service else None,
        }
        for command in get_commands()
    ]
    report({
        'failed': [failure.name for failure in load.failed],
        'failed_errors': [failure.error for failure in load.failed],
        'loaded': list(load.loaded),
        'module_file': mod.__file__,
        'account_module_file': account_mod.__file__,
        'pcr_account_file': pcr_account.__file__,
        'friend_protocol': {
            name: hasattr(BaseClient, method)
            for name, method in {
                'list': 'friend_list',
                'pending': 'friend_pending_list',
                'request_list': 'friend_request_list',
                'request': 'friend_request',
                'accept': 'friend_accept',
                'reject': 'friend_reject',
                'cancel': 'friend_cancel',
                'remove': 'friend_remove',
            }.items()
        },
        'services': sorted(services),
        'bundles': bundles,
        'friends_service': {
            'name': friends.name,
            'visible': friends.visible,
            'enable_on_default': friends.enable_on_default,
            'help': friends.help,
        },
        'prefixes': prefixes,
        'prefix_owners': owners,
        'commands': commands,
    })

asyncio.run(main())
''')

    assert result['failed'] == [], result['failed_errors']
    assert result['loaded'] == ['pcr-account', 'pcr-friends']
    assert result['module_file'].endswith('/pcr-friends/__init__.py')
    assert result['account_module_file'].endswith('/pcr-account/__init__.py')
    assert Path(result['pcr_account_file']).resolve().is_relative_to(
        account_root / 'lib'), result['pcr_account_file']
    assert all(result['friend_protocol'].values()), result['friend_protocol']

    assert '好友' in result['services']
    assert '账号管理' in result['services']
    assert result['bundles']['pcr好友'] == ['好友']
    assert result['bundles']['pcr账号'] == ['账号管理']

    friends = result['friends_service']
    assert friends['name'] == '好友'
    assert friends['visible'] is True
    assert friends['enable_on_default'] is True
    for text in ('查好友', '查好友申请', '查已发申请', '加好友', '同意好友',
                 '拒绝好友', '取消申请', '删好友', '只支持 B服/渠道服'):
        assert text in friends['help'], (text, friends['help'])

    # 群聊触发器：每条命令/别名都注册到对应 Service 上。
    for word, service_name in EXPECTED_PREFIX_OWNERS.items():
        assert word in result['prefixes'], (word, result['prefixes'])
        assert result['prefix_owners'][word] == [service_name], (
            word, result['prefix_owners'][word])

    # 私聊全局命令：名称与别名与好友插件/账号管理一致，且无重复。
    registered = {}
    for command in result['commands']:
        for name in command['names']:
            if name in EXPECTED_COMMANDS:
                assert name not in registered, f'命令重复注册：{name}'
                registered[name] = command['aliases']
    assert registered == EXPECTED_COMMANDS

    # 不注册「好友帮助」：既不是触发器，也不是命令。
    assert '好友帮助' not in result['prefixes']
    for command in result['commands']:
        names = command['names'] + command['aliases']
        assert '好友帮助' not in names, names


# ------------------------------------------------------------------ 宿主帮助


def test_host_help_shows_pcr_friends_bundle_and_service(run_scenario):
    result = run_scenario(r'''
async def main():
    bot = FakeBot()
    dispatcher = msghandler.MessageDispatcher(bot=bot)

    async def ask(text):
        before = len(bot.sent)
        handled = await dispatcher.dispatch(bot, make_event(text))
        return {
            'handled': handled,
            'texts': [message for message, _at, _kw in bot.sent[before:]],
        }

    report({
        'host': await ask('帮助'),
        'bundle': await ask('帮助pcr好友'),
        'service': await ask('帮助好友'),
        'missing': await ask('帮助好友帮助'),
    })

asyncio.run(main())
''')

    host = result['host']
    assert host['handled'] is True
    assert len(host['texts']) == 1, host['texts']
    assert '当前可用分类' in host['texts'][0]
    assert '[帮助pcr好友]' in host['texts'][0]
    assert '[帮助pcr账号]' in host['texts'][0]

    bundle = result['bundle']
    assert bundle['handled'] is True
    assert len(bundle['texts']) == 1, bundle['texts']
    assert 'pcr好友' in bundle['texts'][0]
    assert '|○| 好友' in bundle['texts'][0]
    assert '好友帮助' not in bundle['texts'][0]

    service = result['service']
    assert service['handled'] is True
    assert len(service['texts']) == 1, service['texts']
    assert '|○| 好友' in service['texts'][0]
    assert '【查好友】' in service['texts'][0]
    assert '【加好友 viewer_id】' in service['texts'][0]
    assert '好友帮助' not in service['texts'][0]

    # 宿主只是把「好友帮助」当成未知帮助项，不存在同名命令。
    missing = result['missing']
    assert missing['handled'] is True
    assert '未找到帮助：好友帮助' in missing['texts'][0]


# ------------------------------------------------------------------ 触发入口


def test_invalid_write_targets_do_not_touch_account_service(run_scenario):
    result = run_scenario(r'''
async def main():
    bot = FakeBot()
    dispatcher = msghandler.MessageDispatcher(bot=bot)

    async def ask(text, *, message_type='group', to_me=False):
        before = len(bot.sent)
        handled = await dispatcher.dispatch(
            bot, make_event(text, message_type=message_type, to_me=to_me))
        return {
            'handled': handled,
            'texts': [message for message, _at, _kw in bot.sent[before:]],
        }

    report({
        # 群聊：Service 前缀触发器（命令、别名）。
        'group_bad': await ask('加好友 abc'),
        'group_short': await ask('同意好友 123'),
        'group_alias': await ask('删除好友 abc'),
        # 私聊：全局 on_command。
        'private_bad': await ask('加好友 abc', message_type='private',
                                 to_me=True),
        'account_service_created': pcr_account.has_service(),
    })

asyncio.run(main())
''')

    for key in ('group_bad', 'group_short', 'group_alias', 'private_bad'):
        outcome = result[key]
        assert outcome['handled'] is True, key
        assert len(outcome['texts']) == 1, (key, outcome['texts'])
        text = outcome['texts'][0]
        assert INVALID_TARGET_HINT in text, (key, text)
        assert '一次只处理一个目标' in text, (key, text)
    # 非法目标在加载账号服务之前就拒绝，不会建库、登录或发游戏请求。
    assert result['account_service_created'] is False
