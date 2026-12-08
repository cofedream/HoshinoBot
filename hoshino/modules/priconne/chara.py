import asyncio
import importlib
import json
import os
import time
from io import BytesIO

import pygtrie
from fuzzywuzzy import process
from PIL import Image

import hoshino
from hoshino import R, log, sucmd, util, aiorequests
from hoshino.typing import CommandSession

from . import _pcr_data

logger = log.new_logger('chara', hoshino.config.DEBUG)
UNKNOWN = 1000

# 花名册运行时覆盖层。
#
# `_pcr_data.py` 是随仓库分发的基线数据，任何时候都不应被程序写入；
# 每日从上游同步的新数据写到这个覆盖文件里，加载时叠加在基线之上。
# 放在 ~/.hoshino 下，既不会污染 git 工作区，也不进版本管理。
# 删除该文件即可完整回退到基线。
OVERRIDE_PATH = os.path.expanduser('~/.hoshino/pcr_data.json')

try:
    gadget_equip = R.img('priconne/gadget/equip.png').open()
    gadget_star = R.img('priconne/gadget/star.png').open()
    gadget_star_dis = R.img('priconne/gadget/star_disabled.png').open()
    gadget_star_pink = R.img('priconne/gadget/star_pink.png').open()
    unknown_chara_icon = R.img(f'priconne/unit/icon_unit_{UNKNOWN}31.png').open()
except Exception as e:
    logger.exception(e)


class Roster:

    def __init__(self):
        self._roster = pygtrie.CharTrie()
        self.update()

    def update(self):
        importlib.reload(_pcr_data)
        result = {'success': 0, 'duplicate': 0, 'override': False}
        self._apply_override(result)
        self._roster.clear()
        for idx, names in _pcr_data.CHARA_NAME.items():
            for n in names:
                n = util.normalize_str(n)
                if n not in self._roster:
                    self._roster[n] = idx
                    result['success'] += 1
                else:
                    result['duplicate'] += 1
                    logger.warning(f'priconne.chara.Roster: 出现重名{n}于id{idx}与id{self._roster[n]}')
        return result

    def _apply_override(self, result):
        '''把 ~/.hoshino/pcr_data.json 叠加到内置基线之上

        覆盖文件读写失败、结构不对、或数据量明显异常时一律忽略，
        继续使用仓库内基线 —— 花名册不能因为一次坏同步就整体失效。
        '''
        if not os.path.isfile(OVERRIDE_PATH):
            return
        try:
            with open(OVERRIDE_PATH, encoding='utf8') as f:
                data = json.load(f)
            names = {int(k): list(v) for k, v in data['CHARA_NAME'].items()}
            profiles = {int(k): dict(v) for k, v in data['CHARA_PROFILE'].items()}
            unavailable = set(data['UnavailableChara'])
        except Exception as e:
            logger.warning(f'pcr_data 覆盖层读取失败，回退到内置基线: {type(e).__name__} {e}')
            return

        if len(names) < 300:
            logger.warning(f'pcr_data 覆盖层只有 {len(names)} 个角色，判定为异常，回退到内置基线')
            return

        _pcr_data.CHARA_NAME.update(names)
        _pcr_data.CHARA_PROFILE.update(profiles)
        _pcr_data.UnavailableChara.update(unavailable)
        result['override'] = True

    def get_id(self, name):
        name = util.normalize_str(name)
        return self._roster[name] if name in self._roster else UNKNOWN

    def guess_id(self, name):
        """@return: id, name, score"""
        name, score = process.extractOne(name, self._roster.keys(), processor=util.normalize_str)
        return self._roster[name], name, score

    def parse_team(self, namestr):
        """@return: List[ids], unknown_namestr"""
        namestr = util.normalize_str(namestr.strip())
        team = []
        unknown = []
        while namestr:
            item = self._roster.longest_prefix(namestr)
            if not item:
                unknown.append(namestr[0])
                namestr = namestr[1:].lstrip()
            else:
                team.append(item.value)
                namestr = namestr[len(item.key):].lstrip()
        return team, ''.join(unknown)


roster = Roster()


def name2id(name):
    return roster.get_id(name)


def fromid(id_, star=0, equip=0):
    return Chara(id_, star, equip)


def fromname(name, star=0, equip=0):
    id_ = name2id(name)
    return Chara(id_, star, equip)


def guess_id(name):
    """@return: id, name, score"""
    return roster.guess_id(name)


def is_npc(id_):
    if id_ in _pcr_data.UnavailableChara:
        return True
    else:
        return not (1000 < id_ < 1900)


async def gen_team_pic(team, size=64, star_slot_verbose=True):
    num = len(team)
    des = Image.new('RGBA', (num*size, size), (255, 255, 255, 255))
    for i, chara in enumerate(team):
        src = await chara.render_icon(size, star_slot_verbose)
        des.paste(src, (i * size, 0), src)
    return des


# ---------------------------------------------------------------
# 角色头像下载源，按优先级从前往后尝试
#
# 默认优先 bilibili wiki（国内网络环境更快更稳），失败后回退到
# 干炸里脊资源站（redive.estertion.win）。顺序可通过
# hoshino/config/priconne.py 中的 chara.ICON_SOURCES 调整。
# ---------------------------------------------------------------
BWIKI_API = 'https://wiki.biligame.com/pcr/api.php'
ESTERTION_UNIT_URL = 'https://redive.estertion.win/icon/unit/{id_}{star}1.webp'

ICON_SOURCES = ('bilibili', 'estertion')
try:
    from hoshino.config.priconne import chara as _chara_config
    if getattr(_chara_config, 'ICON_SOURCES', None):
        ICON_SOURCES = tuple(_chara_config.ICON_SOURCES)
except Exception:
    pass

# bwiki 文件名与图片直链一一对应，缓存解析结果，避免重复查询；
# 未收录的文件也缓存一段时间，防止反复请求把 wiki 惹毛
_bwiki_url_cache = {}   # {(id_, star): (url or None, timestamp)}
_BWIKI_MISS_TTL = 6 * 3600
# bwiki 主站对并发较敏感，限制同时进行的 API 请求数
# （按事件循环惰性创建，避免重启换 loop 后信号量绑定报错）
_BWIKI_MAX_CONCURRENCY = 4
_bwiki_semaphores = {}


def _get_bwiki_semaphore():
    loop = asyncio.get_running_loop()
    sem = _bwiki_semaphores.get(loop)
    if sem is None:
        sem = _bwiki_semaphores[loop] = asyncio.Semaphore(_BWIKI_MAX_CONCURRENCY)
    return sem


async def _bwiki_icon_url(id_, star):
    '''用 MediaWiki API 查询头像文件的直链，未收录时返回 None'''
    key = (id_, star)
    cached = _bwiki_url_cache.get(key)
    if cached is not None:
        url, ts = cached
        if url or time.time() - ts < _BWIKI_MISS_TTL:
            return url

    params = {
        'action': 'query',
        'format': 'json',
        'prop': 'imageinfo',
        'iiprop': 'url',
        'titles': f'File:Icon_unit_{id_}{star}1.png',
    }
    try:
        async with _get_bwiki_semaphore():
            rsp = await aiorequests.get(BWIKI_API, params=params, timeout=10)
        if 200 != rsp.status_code:
            logger.warning(f'bwiki query failed. HTTP {rsp.status_code}')
            return None     # 网络异常，不缓存，下次重试
        pages = (await rsp.json()).get('query', {}).get('pages', {}) or {}
    except Exception as e:
        logger.warning(f'bwiki query failed. {type(e)}')
        logger.debug(e)
        return None

    url = None
    for page in pages.values():
        imageinfo = page.get('imageinfo') or []
        if imageinfo and imageinfo[0].get('url'):
            url = imageinfo[0]['url']
            break
    if not url:
        logger.debug(f'bwiki has no icon_unit_{id_}{star}1.png')
    _bwiki_url_cache[key] = (url, time.time())
    return url


async def _fetch_bytes(url, timeout, retries=2):
    '''下载二进制内容，失败重试一次，最终失败返回 None'''
    for attempt in range(retries):
        try:
            rsp = await aiorequests.get(url, stream=True, timeout=timeout)
            if 200 == rsp.status_code:
                return await rsp.content
            logger.warning(f'Failed to download {url}. HTTP {rsp.status_code}')
        except Exception as e:
            logger.warning(f'Failed to download {url}. {type(e)}')
            logger.debug(e)
        if attempt < retries - 1:
            await asyncio.sleep(0.5)
    return None


async def _fetch_bwiki_icon(id_, star):
    url = await _bwiki_icon_url(id_, star)
    if not url:
        return None
    # 直链在 patchwiki CDN 上，不经过 wiki 主站，无需限流
    return await _fetch_bytes(url, timeout=10)


async def _fetch_estertion_icon(id_, star):
    url = ESTERTION_UNIT_URL.format(id_=id_, star=star)
    return await _fetch_bytes(url, timeout=5)


_ICON_FETCHERS = {
    'bilibili': _fetch_bwiki_icon,
    'bwiki': _fetch_bwiki_icon,
    'estertion': _fetch_estertion_icon,
}


async def download_chara_icon(id_, star):
    save_path = R.img(f'priconne/unit/icon_unit_{id_}{star}1.png').path
    for source in ICON_SOURCES:
        fetcher = _ICON_FETCHERS.get(source)
        if fetcher is None:
            logger.warning(f'Unknown chara icon source "{source}", skipped')
            continue
        try:
            content = await fetcher(id_, star)
        except Exception as e:
            logger.warning(f'Failed to download icon_unit_{id_}{star}1.png from {source}. {type(e)}')
            logger.debug(e)
            continue
        if not content:
            continue
        try:
            img = Image.open(BytesIO(content))
            img.save(save_path)
        except Exception as e:
            logger.warning(f'Invalid image from {source} for icon_unit_{id_}{star}1.png. {type(e)}')
            logger.debug(e)
            continue
        logger.info(f'Saved icon_unit_{id_}{star}1.png from {source} to {save_path}')
        return 0    # ok
    logger.error(f'Failed to download icon_unit_{id_}{star}1.png from all sources: {", ".join(ICON_SOURCES)}')
    return 1        # error


class Chara:

    def __init__(self, id_, star=0, equip=0):
        self.id = id_
        self.star = star
        self.equip = equip

    @property
    def name(self):
        return _pcr_data.CHARA_NAME[self.id][0] if self.id in _pcr_data.CHARA_NAME else _pcr_data.CHARA_NAME[UNKNOWN][0]

    @property
    def is_npc(self) -> bool:
        return is_npc(self.id)

    @property
    def icon(self):
        import warnings
        warnings.warn(
            "`Chara.icon` is deprecated and will be removed in the next version. Use async method `Chara.get_icon()` instead.",
            DeprecationWarning
        )
        star = '3' if 1 <= self.star <= 5 else '6'
        res = R.img(f'priconne/unit/icon_unit_{self.id}{star}1.png')
        if not res.exist:
            res = R.img(f'priconne/unit/icon_unit_{self.id}31.png')
        if not res.exist:
            res = R.img(f'priconne/unit/icon_unit_{self.id}11.png')
        if not res.exist:   # FIXME: 不方便改成异步请求
            loop = asyncio.get_running_loop()
            loop.run_until_complete(
                asyncio.gather(
                    download_chara_icon(self.id, 6),
                    download_chara_icon(self.id, 3),
                    download_chara_icon(self.id, 1),
                )
            )
            res = R.img(f'priconne/unit/icon_unit_{self.id}{star}1.png')
        if not res.exist:
            res = R.img(f'priconne/unit/icon_unit_{self.id}31.png')
        if not res.exist:
            res = R.img(f'priconne/unit/icon_unit_{self.id}11.png')
        if not res.exist:
            res = R.img(f'priconne/unit/icon_unit_{UNKNOWN}31.png')
        return res

    async def get_icon(self, star=0) -> R.ResImg:
        star = star or self.star
        star = 1 if 1 <= star < 3 else 3 if 3 <= star < 6 else 6
        res = R.img(f'priconne/unit/icon_unit_{self.id}{star}1.png')
        if not res.exist:
            res = R.img(f'priconne/unit/icon_unit_{self.id}31.png')
        if not res.exist:
            res = R.img(f'priconne/unit/icon_unit_{self.id}11.png')
        if not res.exist:
            await asyncio.gather(
                download_chara_icon(self.id, 6),
                download_chara_icon(self.id, 3),
                download_chara_icon(self.id, 1),
            )
            res = R.img(f'priconne/unit/icon_unit_{self.id}{star}1.png')
        if not res.exist:
            res = R.img(f'priconne/unit/icon_unit_{self.id}31.png')
        if not res.exist:
            res = R.img(f'priconne/unit/icon_unit_{self.id}11.png')
        if not res.exist:
            res = R.img(f'priconne/unit/icon_unit_{UNKNOWN}31.png')
        return res

    async def get_icon_cqcode(self, star=0):
        return (await self.get_icon(star)).cqcode

    async def render_icon(self, size, star_slot_verbose=True) -> Image:
        icon = await self.get_icon()
        pic = icon.open().convert('RGBA').resize((size, size), Image.LANCZOS)

        l = size // 6
        star_lap = round(l * 0.15)
        margin_x = (size - 6*l) // 2
        margin_y = round(size * 0.05)
        if self.star:
            for i in range(5 if star_slot_verbose else min(self.star, 5)):
                a = i*(l-star_lap) + margin_x
                b = size - l - margin_y
                s = gadget_star if self.star > i else gadget_star_dis
                s = s.resize((l, l), Image.LANCZOS)
                pic.paste(s, (a, b, a+l, b+l), s)
            if 6 == self.star:
                a = 5*(l-star_lap) + margin_x
                b = size - l - margin_y
                s = gadget_star_pink
                s = s.resize((l, l), Image.LANCZOS)
                pic.paste(s, (a, b, a+l, b+l), s)
        if self.equip:
            l = round(l * 1.5)
            a = margin_x
            b = margin_x
            s = gadget_equip.resize((l, l), Image.LANCZOS)
            pic.paste(s, (a, b, a+l, b+l), s)
        return pic


@sucmd('download-pcr-chara-icon', force_private=False, aliases=('下载角色头像'))
async def download_pcr_chara_icon(sess: CommandSession):
    '''
    覆盖更新1、3、6星头像
    '''
    name = sess.current_arg_text.strip()
    if not name:
        await sess.send('用法：下载角色头像 <角色名>\n例：下载角色头像 凯露')
        return
    ch = fromname(name)
    if ch.id == UNKNOWN:
        _, guess, score = guess_id(name)
        tip = f'\n你是不是想找「{guess}」？' if score >= 60 else ''
        await sess.send(f'未找到角色「{name}」{tip}')
        return
    stars = (6, 3, 1)
    try:
        ret = await asyncio.gather(*(download_chara_icon(ch.id, s) for s in stars))
    except Exception as e:
        logger.exception(e)
        await sess.send(f'「{name}」的头像更新出错了，详情见后台日志')
        return
    ok = [s for s, r in zip(stars, ret) if r == 0]
    if not ok:
        await sess.send(f'「{name}」的头像下载失败，可能是网络异常，请稍后再试')
        return
    msg = await ch.get_icon_cqcode(6) + \
        await ch.get_icon_cqcode(3) + \
        await ch.get_icon_cqcode(1)
    if len(ok) < len(stars):
        miss = [s for s in stars if s not in ok]
        notes = []
        if 6 in miss:
            notes.append('没有六星立绘，已用低星级图代替')
        others = [s for s in miss if s != 6]
        if others:
            notes.append(f'{"/".join(map(str, others))}星头像下载失败，请稍后再试')
        msg += f'\n「{name}」' + '；'.join(notes)
    await sess.send(msg)


@sucmd('download-star6-chara-icon', force_private=False, aliases=('下载六星头像', '更新六星头像'))
async def download_star6_chara_icon(sess: CommandSession):
    '''
    尝试下载缺失的六星头像，已有头像不会被覆盖
    '''
    try:
        tasks = []
        for id_ in _pcr_data.CHARA_NAME:
            if is_npc(id_):
                continue
            res = R.img(f'priconne/unit/icon_unit_{id_}61.png')
            if not res.exist:
                tasks.append(download_chara_icon(id_, 6))
        ret = await asyncio.gather(*tasks)
        if not ret:
            await sess.send('所有角色的六星头像都已存在，无需更新')
            return
        succ = sum(r == 0 for r in ret)
        fail = len(ret) - succ
        if fail:
            msg = f'更新完成：成功 {succ} 张，失败 {fail} 张六星头像' \
                '\n失败的可能是网络异常，也可能是该角色尚未实装六星'
        else:
            msg = f'更新完成：成功下载 {succ} 张六星头像'
        await sess.send(msg)
    except Exception as e:
        logger.exception(e)
        await sess.send('更新六星头像出错了，详情见后台日志')
