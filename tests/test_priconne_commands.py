"""ticket 14：priconne 模块在 nb2 沙箱下的命令、图片、定时与广播。

所有用例都走**真实插件加载**（``plugin_loader`` 扫描
``hoshino/modules/priconne``）与真实 :class:`hoshino.HoshinoBot` 门面，只把
adapter 缝 ``_call_api`` 换成记录器；每个用例独立子进程 + 临时 ``HOME``，
不联网、不连真实 QQ。测试里的 openid 全是 ``TEST_*`` 假值。

图片资源在临时 ``RES_DIR`` 里用 Pillow 现场生成，避免依赖仓库里被 gitignore
的 ``res/``；``chara.download_chara_icon`` 被替换成 no-op，杜绝任何头像下载。

``priconne.arena`` 的 ``@upload.args_parser`` 与多轮 ``session.get`` 由
ticket 19 的兼容层补齐：本文件覆盖 arena 包加载成功、``上传作业`` 的
prompt → 继续 → 取消三条路径（``test_arena_upload_multi_round``）。
"""

# ---------------------------------------------------------------------------
# 子进程沙箱公共部分
# ---------------------------------------------------------------------------

SANDBOX = r'''
import asyncio
import json
import os
import random
import sys
import time

import hoshino
from hoshino.compat.nonebot import install_nonebot_shims

install_nonebot_shims()

from hoshino import config

HOME = os.environ['HOME']
RES = os.path.join(HOME, 'res')

from PIL import Image


def make_asset(rel, size=(8, 8), color=(200, 30, 30, 255)):
    path = os.path.join(RES, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if path.lower().endswith(('.jpg', '.jpeg')):
        Image.new('RGB', size, color[:3]).save(path)
    else:
        Image.new('RGBA', size, color).save(path)
    return path


# chara.py / arena/__init__.py 在 import 阶段就会打开这些图。
for _rel in (
    'img/priconne/gadget/equip.png',
    'img/priconne/gadget/star.png',
    'img/priconne/gadget/star_disabled.png',
    'img/priconne/gadget/star_pink.png',
    'img/priconne/gadget/thumb-up-i.png',
    'img/priconne/gadget/thumb-up-a.png',
    'img/priconne/gadget/thumb-down-i.png',
    'img/priconne/gadget/thumb-down-a.png',
    'img/priconne/unit/icon_unit_100031.png',
    'img/priconne/unit/icon_unit_100011.png',
    'img/priconne/unit/icon_unit_100061.png',
    'img/priconne/kokkoro_stamp.png',
    'img/priconne/comic/episode_132.png',
    'img/priconne/quick/r18-5-cn-0.png',
    'img/priconne/quick/黄骑充电.jpg',
    'img/priconne/KyaruMiniGame/注音文字.jpg',
    'img/priconne/KyaruMiniGame/接龙.jpg',
    'img/BuyPotion.jpg',
):
    make_asset(_rel)

with open(os.path.join(RES, 'img/priconne/comic/index.json'),
          'w', encoding='utf8') as f:
    json.dump({'132': {'title': '测试第132话',
                       'link': 'https://example.invalid/132'}},
              f, ensure_ascii=False)

config.RES_DIR = RES
config.RES_PROTOCOL = os.environ.get('HOSHINO_TEST_RES_PROTOCOL', 'file')
config.RES_URL = 'http://127.0.0.1:5000/static/'
config.DEBUG = False

SELF_ID = 4011264549
GROUP_VUIN = 800001
USER_VUIN = 700001
SUPERUSER = 900001
GROUP_OPENID = 'TEST_GROUP_OPENID_0001'
USER_OPENID = 'TEST_USER_OPENID_0001'

config.SELF_ID = SELF_ID
config.SUPERUSERS = [SUPERUSER]

from hoshino.compat.identity import IdentityStoreResolver, set_identity_resolver
from hoshino.identity import IdentityStore

store = IdentityStore(os.path.join(HOME, 'idmap.sqlite3'))
store.add_identity(USER_OPENID, USER_VUIN, type='group')
store.add_identity(GROUP_OPENID, GROUP_VUIN, type='group')
store.seed_group(GROUP_OPENID)
set_identity_resolver(IdentityStoreResolver(store))

from hoshino import plugin_loader

load = plugin_loader.load_modules({'priconne'})
FAILED = [f.name for f in load.failed]
print('LOADED', load.loaded)
print('FAILED', FAILED)

from hoshino.modules.priconne import chara


async def _no_download(*args, **kwargs):
    """测试不联网：任何缺失头像都退回 UNKNOWN 占位图。"""
    return 1


chara.download_chara_icon = _no_download

# 默认关闭的订阅服务在真实群里要先「启用」；这里直接开给沙箱群。
from hoshino.modules.priconne import arena_reminder, buy_potion_reminder
from hoshino.modules.priconne import comic, news

comic.sv.set_enable(GROUP_VUIN)
news.svtw.set_enable(GROUP_VUIN)
news.svbl.set_enable(GROUP_VUIN)
news.svjp.set_enable(GROUP_VUIN)
buy_potion_reminder.sv.set_enable(GROUP_VUIN)
arena_reminder.svtw.set_enable(GROUP_VUIN)
arena_reminder.svjp.set_enable(GROUP_VUIN)
# 新闻抓取与平台无关（本票只验发送路径）：直接放缓存，不触发 HTTP。
news.SonetSpider.item_cache = [news.Item(idx='1', content='测试新闻标题')]

from hoshino import HoshinoBot, msghandler
from hoshino.bot_api import install_bot_api_fallbacks
from hoshino.compat.event import CQEvent
from hoshino.compat.message import Message

install_bot_api_fallbacks()

# 抽卡/签到都用全局 random；固定种子让命令矩阵可重复。
random.seed(20261201)


class Api:
    def __init__(self):
        self.calls = []

    async def __call__(self, api, **params):
        self.calls.append((api, params))
        return {'ok': True}


api = Api()
bot = HoshinoBot(store=store)
bot._call_api = api
hoshino.get_bot = lambda *args, **kwargs: bot

dispatcher = msghandler.MessageDispatcher(bot=bot)
_next_id = [0]


def make_event(text, *, to_me=True, user=USER_VUIN, group=GROUP_VUIN,
               role='member', nickname='测试'):
    _next_id[0] += 1
    message_id = _next_id[0]
    return CQEvent({
        'post_type': 'message',
        'time': time.time(),
        'self_id': SELF_ID,
        'message_type': 'group',
        'sub_type': 'normal',
        'user_id': user,
        'group_id': group,
        'message_id': message_id,
        'raw_message_id': f'ROBOT1.0_test-{message_id}',
        'message': Message(text),
        'raw_message': text,
        'to_me': to_me,
        'sender': {'user_id': user, 'role': role, 'nickname': nickname},
    })


def reset():
    api.calls.clear()
    bot._silences.clear()


def sends():
    return [params for name, params in api.calls if name == 'send_to_group']


def segments(params):
    out = []
    for segment in params['message']:
        if segment.type == 'file_image':
            content = segment.data.get('content') or b''
            out.append(('file_image', len(content)))
        elif segment.type == 'image':
            out.append(('image', segment.data.get('url')
                        or segment.data.get('file') or ''))
        elif segment.type == 'text':
            out.append(('text', segment.data.get('text', '')))
        elif segment.type == 'mention_user':
            out.append(('mention_user', segment.data.get('user_id')))
        else:
            out.append((segment.type, str(segment.data)[:120]))
    return out


def text_of(params):
    return ''.join(value for kind, value in segments(params)
                   if kind == 'text')


def image_count(params):
    return sum(1 for kind, _ in segments(params)
               if kind in ('file_image', 'image'))


async def run(text, **kwargs):
    reset()
    handled = await dispatcher.dispatch(bot, make_event(text, **kwargs))
    return handled, sends()
'''

LOAD_CHECK = r'''
from hoshino import R
from hoshino.compat.message import Message

res = R.img('priconne/unit/icon_unit_100031.png')
segment = res.cqcode
assert segment.type == 'image', segment
assert segment.data['file'].startswith('file:///'), segment.data
packed = Message([segment]).to_adapter()[0]
assert packed.type == 'file_image', packed
with open(res.path, 'rb') as f:
    assert packed.data['content'] == f.read()
print('FILE_PROTOCOL_OK')

REQUIRED = [
    'hoshino.modules.priconne.chara',
    'hoshino.modules.priconne.cherugo',
    'hoshino.modules.priconne.comic',
    'hoshino.modules.priconne.gacha',
    'hoshino.modules.priconne.gacha.gacha',
    'hoshino.modules.priconne.games.desc_guess',
    'hoshino.modules.priconne.games.avatar_guess',
    'hoshino.modules.priconne.login_bonus',
    'hoshino.modules.priconne.news',
    'hoshino.modules.priconne.news.spider',
    'hoshino.modules.priconne.query',
    'hoshino.modules.priconne.query.miner',
    'hoshino.modules.priconne.query.whois',
    'hoshino.modules.priconne.pcr_data_updater',
    'hoshino.modules.priconne.buy_potion_reminder',
    'hoshino.modules.priconne.arena_reminder',
]
missing = [name for name in REQUIRED if name not in sys.modules]
assert not missing, missing
assert FAILED == [], FAILED
print('ARENA_OK')
print('LOAD_OK')
'''


def test_priconne_plugins_load_and_register_services(run_python, tmp_path):
    result = run_python(SANDBOX + LOAD_CHECK, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'LOAD_OK' in result.stdout
    assert 'ARENA_OK' in result.stdout
    assert 'LOADED' in result.stdout
    assert 'FILE_PROTOCOL_OK' in result.stdout


GACHA_COMMANDS = r'''
async def main():
    # 十连：文本 + 合成图必须同一条消息；at_sender 走 mention_user。
    handled, sent = await run('十连')
    assert handled is True
    assert len(sent) == 1, sent
    message = segments(sent[0])
    kinds = [kind for kind, _ in message]
    assert 'mention_user' in kinds, message
    assert 'file_image' in kinds, message
    assert any(kind == 'text' and '素敵な仲間が増えますよ！' in value
               for kind, value in message), message
    assert sent[0].get('msg_id'), sent[0]
    assert sent[0].get('msg_seq') is not None, sent[0]
    assert sent[0]['group_openid'] == GROUP_OPENID, sent[0]

    # 单抽：单张头像图 + 文本，仍是一条。
    handled, sent = await run('单抽')
    assert handled is True and len(sent) == 1, sent
    assert image_count(sent[0]) == 1, segments(sent[0])
    assert '素敵な仲間が増えますよ！' in text_of(sent[0])

    # 来一井：井图（多格合成成一张）+ 文本，一条。
    handled, sent = await run('来一井')
    assert handled is True and len(sent) == 1, sent
    assert image_count(sent[0]) == 1, segments(sent[0])
    assert '素敵な仲間が増えますよ！' in text_of(sent[0])
    print('GACHA_OK')


asyncio.run(main())
'''


def test_gacha_commands_send_text_and_image_in_one_message(run_python,
                                                           tmp_path):
    result = run_python(SANDBOX + GACHA_COMMANDS, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'GACHA_OK' in result.stdout


COMIC_NEWS_COMMANDS = r'''
async def main():
    handled, sent = await run('官漫132')
    assert handled is True, handled
    assert len(sent) == 1, sent
    message = segments(sent[0])
    assert image_count(sent[0]) == 1, message
    assert '第132話 测试第132话' in text_of(sent[0]), message

    handled, sent = await run('台服新闻')
    assert handled is True, handled
    assert len(sent) == 1, sent
    assert '测试新闻标题' in text_of(sent[0]), segments(sent[0])
    print('COMIC_NEWS_OK')


asyncio.run(main())
'''


def test_comic_and_news_use_send_path_without_network(run_python, tmp_path):
    result = run_python(SANDBOX + COMIC_NEWS_COMMANDS,
                        env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'COMIC_NEWS_OK' in result.stdout


LOOKUP_COMMANDS = r'''
async def main():
    cases = {
        'jjc': 'pcrdfans.com',
        'pcr速查': '兰德索尔图书馆',
        '切噜一下 测试': '切噜～♪',
        '挖矿 100': '钻',
    }
    for command, needle in cases.items():
        handled, sent = await run(command)
        assert handled is True, command
        assert len(sent) == 1, (command, sent)
        assert needle in text_of(sent[0]), (command, segments(sent[0]))

    # 角色别称查询：CQ 图片 + 角色名。
    handled, sent = await run('谁是 凯露')
    assert handled is True and len(sent) == 1, sent
    assert image_count(sent[0]) == 1, segments(sent[0])
    assert '凯留' in text_of(sent[0]), segments(sent[0])
    print('LOOKUP_OK')


asyncio.run(main())
'''


def test_lookup_commands_run_offline(run_python, tmp_path):
    result = run_python(SANDBOX + LOOKUP_COMMANDS, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'LOOKUP_OK' in result.stdout


MULTI_IMAGE = r'''
async def main():
    # 卡池资讯：每个 UP 角色一张图；多图必须拆条，每条最多一张。
    # MIX 卡池当前配置 2 个 UP；数据更新导致条数变化时同步改这里。
    handled, sent = await run('查看卡池')
    assert handled is True
    assert len(sent) == 2, [segments(item) for item in sent]
    counts = [image_count(item) for item in sent]
    assert counts == [1, 1], counts

    # 一个顶俩：两条 CQ 图片；同样拆成两条，不丢图。
    handled, sent = await run('一个顶俩')
    assert handled is True
    assert len(sent) == 2, [segments(item) for item in sent]
    assert [image_count(item) for item in sent] == [1, 1]
    print('MULTI_IMAGE_OK')


asyncio.run(main())
'''


def test_multi_image_messages_are_split_not_dropped(run_python, tmp_path):
    result = run_python(SANDBOX + MULTI_IMAGE, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'MULTI_IMAGE_OK' in result.stdout


HTTP_PROTOCOL = r'''
async def main():
    assert config.RES_PROTOCOL == 'http'
    handled, sent = await run('单抽')
    assert handled is True and len(sent) == 1, sent
    message = segments(sent[0])
    images = [value for kind, value in message if kind == 'image']
    assert images, message
    assert images[0].startswith(
        'http://127.0.0.1:5000/static/img/priconne/'), images
    assert image_count(sent[0]) == 1
    print('HTTP_OK')


asyncio.run(main())
'''


def test_http_protocol_sends_url_images(run_python, tmp_path):
    result = run_python(SANDBOX + HTTP_PROTOCOL,
                        env={'HOME': str(tmp_path),
                             'HOSHINO_TEST_RES_PROTOCOL': 'http'})
    assert result.returncode == 0, result.stderr
    assert 'HTTP_OK' in result.stdout


BROADCAST_GATE = r'''
async def main():
    os.environ.pop('HOSHINO_PROACTIVE_MSG', None)
    reset()
    await buy_potion_reminder.hour_call()
    assert sends() == [], sends()
    print('BROADCAST_GATED')

    os.environ['HOSHINO_PROACTIVE_MSG'] = 'true'
    reset()
    await buy_potion_reminder.hour_call()
    sent = sends()
    assert len(sent) == 1, sent
    assert sent[0]['group_openid'] == GROUP_OPENID, sent[0]
    assert 'msg_id' not in sent[0], sent[0]   # 主动消息，不走被动回复
    assert '骑士君，该上线买经验药水啦~' in text_of(sent[0])
    assert image_count(sent[0]) == 1, segments(sent[0])
    print('BROADCAST_OK')


asyncio.run(main())
'''


def test_broadcast_respects_proactive_gate_and_logs(run_python, tmp_path):
    result = run_python(SANDBOX + BROADCAST_GATE, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'BROADCAST_OK' in result.stdout
    # 闸门关闭时必须留下可见日志，不是静默 no-op。
    assert '丢弃消息' in result.stdout
    assert 'BROADCAST_GATED' in result.stdout


SCHEDULED_JOBS = r'''
EXPECTED = {
    'pcr_reminder_tw': "cron[hour='14', minute='45']",
    'pcr_reminder_jp': "cron[hour='13', minute='45']",
    'hour_call': "cron[hour='*/6']",
    'update_seeker': "cron[minute='*/5', second='25']",
    'sonet_news_poller': "cron[minute='*/5']",
    'bili_news_poller': "cron[minute='*/5']",
    'jp_news_poller': "cron[minute='*/5']",
    'pull_chara': "cron[hour='5']",
}

from hoshino import scheduler

jobs = {job.func.__name__: job for job in scheduler.get_jobs()}
assert len(jobs) == 8, sorted(jobs)
assert set(jobs) == set(EXPECTED), (sorted(jobs), sorted(EXPECTED))
for name, trigger in EXPECTED.items():
    assert str(jobs[name].trigger) == trigger, (name, str(jobs[name].trigger))
print('JOBS', sorted(jobs))
print('JOBS_OK')
'''


def test_eight_scheduled_jobs_registered_with_expected_triggers(run_python,
                                                               tmp_path):
    result = run_python(SANDBOX + SCHEDULED_JOBS, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'JOBS_OK' in result.stdout


SCHEDULER_TRIGGER = r'''
from datetime import datetime, timedelta

from hoshino import scheduler


async def main():
    scheduler.start()
    assert scheduler.running

    target = [job for job in scheduler.get_jobs()
              if job.func.__name__ == 'pcr_reminder_tw']
    assert len(target) == 1, target

    os.environ['HOSHINO_PROACTIVE_MSG'] = 'true'
    reset()
    target[0].modify(
        next_run_time=datetime.now(scheduler.scheduler.timezone)
        + timedelta(seconds=0.05))
    for _ in range(30):
        if sends():
            break
        await asyncio.sleep(0.1)

    sent = sends()
    assert len(sent) == 1, sent
    assert sent[0]['group_openid'] == GROUP_OPENID, sent[0]
    assert '骑士君、准备好背刺了吗？' in text_of(sent[0]), segments(sent[0])
    scheduler.shutdown(wait=False)
    print('TRIGGER_OK')


asyncio.run(main())
'''


def test_scheduler_really_fires_a_priconne_job(run_python, tmp_path):
    result = run_python(SANDBOX + SCHEDULER_TRIGGER,
                        env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'TRIGGER_OK' in result.stdout


ARENA_LOAD = r'''
from hoshino import plugin_loader

load = plugin_loader.load_modules({'priconne'})
failed = [f.name for f in load.failed]
assert not failed, [(f.name, f.error) for f in load.failed]

import sys
assert 'hoshino.modules.priconne.arena' in sys.modules
from hoshino.modules.priconne.arena import upload
assert callable(upload.args_parser), upload.args_parser
assert callable(upload.args_parser_func), upload.args_parser_func

from hoshino import service
commands = {cmd.name: cmd for cmd in service.get_commands()}
assert 'arena-upload' in commands, sorted(commands)
assert commands['arena-upload'].func is upload
print('ALL_MODULES_OK')
'''


def test_priconne_arena_package_loads(run_python, tmp_path):
    result = run_python(SANDBOX + ARENA_LOAD, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'ALL_MODULES_OK' in result.stdout


ARENA_UPLOAD = r'''
async def main():
    from hoshino.modules.priconne import chara

    # 队伍文本用角色本名拼 5 个（头像缺失时兼容层回退到 UNKNOWN 占位图）。
    name = chara.fromid(1060).name
    team = (name * 5) + '33333' + '11111'

    # 1) 没有参数：args_parser 发开场白，handler 的 get('atk_team') 发提示。
    handled, sent = await run('/上传作业')
    assert handled is True, handled
    assert len(sent) == 2, [segments(item) for item in sent]
    assert '我将帮您上传作业' in text_of(sent[0]), segments(sent[0])
    assert '请输入进攻队' in text_of(sent[1]), segments(sent[1])

    # 2) 提供进攻队：解析器写入 state，继续要防守队。
    handled, sent = await run(team)
    assert handled is True, handled
    assert len(sent) == 1, [segments(item) for item in sent]
    assert '请输入防守队' in text_of(sent[0]), segments(sent[0])

    # 3) 提供防守队：合成作业图 + 确认提示。
    handled, sent = await run(team)
    assert handled is True, handled
    assert len(sent) == 1, [segments(item) for item in sent]
    assert image_count(sent[0]) >= 1, segments(sent[0])
    kinds = [kind for kind, _ in segments(sent[0])]
    assert 'mention_user' in kinds, segments(sent[0])
    confirm_text = text_of(sent[0])
    assert '确认上传' in confirm_text, confirm_text
    assert '取消' in confirm_text, confirm_text

    # 4) 取消：finish 发最后一条并结束会话。
    handled, sent = await run('取消')
    assert handled is True, handled
    assert len(sent) == 1, [segments(item) for item in sent]
    assert '已取消上传' in text_of(sent[0]), segments(sent[0])

    # 5) 会话已结束：队伍文本不再被当作续跑。
    handled, sent = await run(team)
    assert handled is False, handled
    assert sent == [], sent
    print('ARENA_UPLOAD_OK')


asyncio.run(main())
'''


def test_arena_upload_multi_round(run_python, tmp_path):
    result = run_python(SANDBOX + ARENA_UPLOAD, env={'HOME': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert 'ARENA_UPLOAD_OK' in result.stdout
