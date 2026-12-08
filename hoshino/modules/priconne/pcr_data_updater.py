import ast
import json
import os
import random

import hoshino
from hoshino import Service, aiorequests, priv, sucmd
from hoshino.config import SUPERUSERS
from hoshino.typing import CommandSession

from . import chara

sv = Service("pcr-data-updater", use_priv=priv.SU, manage_priv=priv.SU, visible=False)

# 上游把花名册发布成一个 Python 文件。这里不再 exec 它，而是用 ast 只取出
# 三个模块级字面量赋值 —— 数据该是数据，不该是可执行代码。
UPSTREAM_URL = 'https://raw.githubusercontent.com/Ice9Coffee/LandosolRoster/master/_pcr_data.py'
WANTED = ('CHARA_NAME', 'CHARA_PROFILE', 'UnavailableChara')
MIN_CHARA = 300     # 低于这个数基本可以断定上游返了错误页或残缺数据


async def report_to_su(sess, msg_with_sess, msg_wo_sess):
    if sess:
        await sess.send(msg_with_sess)
    else:
        bot = hoshino.get_bot()
        sid = bot.get_self_ids()
        if len(sid) > 0:
            sid = random.choice(sid)
            await bot.send_private_msg(self_id=sid, user_id=SUPERUSERS[0], message=msg_wo_sess)


def parse_pcr_data(src):
    '''从上游 _pcr_data.py 源码里安全提取数据，不执行任何代码

    只接受模块顶层的 `NAME = <字面量>` 赋值，值必须是 dict/list/set/str/int
    这类字面量；出现函数调用、导入、表达式一律视为不可信并报错。
    '''
    tree = ast.parse(src)
    found = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id in WANTED:
                found[target.id] = ast.literal_eval(node.value)

    missing = [k for k in WANTED if k not in found]
    if missing:
        raise ValueError(f'上游数据缺少 {", ".join(missing)}')

    names = found['CHARA_NAME']
    if not isinstance(names, dict) or len(names) < MIN_CHARA:
        raise ValueError(f'上游 CHARA_NAME 只有 {len(names)} 条，低于预期 {MIN_CHARA}')

    return {
        'CHARA_NAME': {int(k): list(v) for k, v in names.items()},
        'CHARA_PROFILE': {int(k): dict(v) for k, v in found['CHARA_PROFILE'].items()},
        'UnavailableChara': sorted(int(i) for i in found['UnavailableChara']),
    }


def write_override(data, path=None):
    '''原子写入覆盖层，避免半截文件被下一次加载读到'''
    path = path or chara.OVERRIDE_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)


async def pull_chara(sess: CommandSession = None):
    try:
        rsp = await aiorequests.get(UPSTREAM_URL, timeout=300)
        rsp.raise_for_status()
        src = await rsp.text
        data = parse_pcr_data(src)
        write_override(data)
        result = chara.roster.update()
    except Exception as e:
        sv.logger.exception(e)
        await report_to_su(sess, f'Error: {e}', f'pcr_data定时更新时遇到错误：\n{e}')
        return

    result = (
        f"角色别称导入成功 {result['success']}，重名 {result['duplicate']}，"
        f"角色 {len(data['CHARA_NAME'])}（写入 {chara.OVERRIDE_PATH}）"
    )
    await report_to_su(sess, result, f'pcr_data定时更新：\n{result}')


sucmd('update-pcr-chara', force_private=False, aliases=('重载花名册', '更新花名册'))(pull_chara)
sv.scheduled_job('cron', hour=5, jitter=300)(pull_chara)
