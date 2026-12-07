"""批量下载公主连结全部角色头像（1/3/6 星）

头像来源与 hoshino/modules/priconne/chara.py::download_chara_icon 一致，默认优先
bilibili wiki（国内网络更快），未收录时回退到干炸里脊资源站：

    bwiki:     https://wiki.biligame.com/pcr/api.php  (MediaWiki API 解析直链)
    estertion: https://redive.estertion.win/icon/unit/{id}{star}1.webp

保存为（与 R.img('priconne/unit/icon_unit_{id}{star}1.png') 一致）：
    res/img/priconne/unit/icon_unit_{id}{star}1.png

用法：
    .venv/bin/python scripts/download_all_chara_icons.py                 # 补齐缺失的 1/3/6 星
    .venv/bin/python scripts/download_all_chara_icons.py --force         # 全部重新下载
    .venv/bin/python scripts/download_all_chara_icons.py --stars 6       # 只补 6 星
    .venv/bin/python scripts/download_all_chara_icons.py --limit 10      # 试跑前 10 个角色
    .venv/bin/python scripts/download_all_chara_icons.py --ids 1001 1002  # 指定角色
    .venv/bin/python scripts/download_all_chara_icons.py --source estertion   # 强制走老源
    .venv/bin/python scripts/download_all_chara_icons.py --no-fallback   # 不回退 estertion

注意：本脚本只负责 unit 头像；star.png / star_disabled.png / star_pink.png /
equip.png / icon_unit_100031.png 等 gadget 资源不在该站点上，需从 res.zip 获取。
"""
import argparse
import asyncio
import re
import sys
from io import BytesIO
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from hoshino import aiorequests  # noqa: E402
from hoshino.modules.priconne import _pcr_data  # noqa: E402

BWIKI_API = 'https://wiki.biligame.com/pcr/api.php'
BWIKI_BATCH = 50    # MediaWiki 单次查询 titles 上限，别超过 50
ESTERTION_BASE = 'https://redive.estertion.win/icon/unit/'
UNIT_SUBDIR = Path('img') / 'priconne' / 'unit'


def is_npc(id_):
    """与 chara.py::is_npc 保持一致：只处理可玩角色 1001~1899"""
    if id_ in _pcr_data.UnavailableChara:
        return True
    return not (1000 < id_ < 1900)


def playable_ids():
    return [i for i in _pcr_data.CHARA_NAME if not is_npc(i)]


def chunked(seq, size):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


async def bwiki_resolve_urls(id_stars, concurrency=2, retries=3):
    """批量解析头像文件直链，返回 {(id_, star): url}

    每个请求最多查 BWIKI_BATCH 个文件，避免逐个头像请求 wiki。
    """
    sem = asyncio.Semaphore(concurrency)
    result = {}

    async def query(batch):
        titles = '|'.join(f'File:Icon_unit_{id_}{star}1.png' for id_, star in batch)
        params = {
            'action': 'query',
            'format': 'json',
            'prop': 'imageinfo',
            'iiprop': 'url',
            'titles': titles,
        }
        data = None
        async with sem:
            for attempt in range(retries):
                try:
                    rsp = await aiorequests.get(BWIKI_API, params=params, timeout=30)
                    if 200 != rsp.status_code:
                        raise RuntimeError(f'HTTP {rsp.status_code}')
                    data = await rsp.json()
                    break
                except Exception as e:
                    if attempt == retries - 1:
                        print(f'  bwiki 解析失败 {batch[0]}~{batch[-1]}: {type(e).__name__}: {e}')
                        return
                    await asyncio.sleep(1 + attempt)

        pages = (data.get('query') or {}).get('pages') or {}
        for page in pages.values():
            imageinfo = page.get('imageinfo') or []
            # 标题会被规范成 "文件:Icon unit 100131.png"，从中还原 id 与星级
            m = re.search(r'unit[ _](\d+)1\.png$', page.get('title', ''))
            if not imageinfo or not m or not imageinfo[0].get('url'):
                continue
            digits = m.group(1)
            result[(int(digits[:-1]), int(digits[-1]))] = imageinfo[0]['url']

    await asyncio.gather(*(query(batch) for batch in chunked(id_stars, BWIKI_BATCH)))
    return result


async def download_one(sem, unit_dir, id_, star, url, retries=3):
    save_path = unit_dir / f'icon_unit_{id_}{star}1.png'
    async with sem:
        for attempt in range(retries):
            try:
                rsp = await aiorequests.get(url, stream=True, timeout=20)
                if 200 != rsp.status_code:
                    raise RuntimeError(f'HTTP {rsp.status_code}')
                data = await rsp.content
                img = Image.open(BytesIO(data)).convert('RGBA')
                img.save(save_path)
                return 'ok'
            except Exception as e:
                if attempt == retries - 1:
                    print(f'  FAIL {id_}-{star}: {type(e).__name__}: {e}')
                    return 'fail'
                await asyncio.sleep(1 + attempt)
    return 'fail'


async def main():
    parser = argparse.ArgumentParser(description='批量下载公主连结角色头像')
    parser.add_argument('--stars', default='1,3,6', help='要下载的星级，逗号分隔（默认 1,3,6）')
    parser.add_argument('--force', action='store_true', help='已存在的头像也重新下载')
    parser.add_argument('--limit', type=int, default=0, help='只处理前 N 个角色（试跑用）')
    parser.add_argument('--ids', type=int, nargs='*', help='只处理指定的角色 id')
    parser.add_argument('--concurrency', type=int, default=8, help='并发数（默认 8，别开太大）')
    parser.add_argument('--res-dir', default=str(REPO_ROOT / 'res'), help='资源目录（默认仓库下的 res/）')
    parser.add_argument('--source', choices=('bwiki', 'estertion'), default='bwiki',
                        help='首选下载源（默认 bwiki）')
    parser.add_argument('--no-fallback', action='store_true',
                        help='bwiki 未收录时不再回退 estertion')
    args = parser.parse_args()

    stars = [int(s) for s in args.stars.split(',') if s.strip()]
    for s in stars:
        if s not in (1, 3, 6):
            parser.error('星级只能是 1、3、6')

    unit_dir = Path(args.res_dir) / UNIT_SUBDIR
    unit_dir.mkdir(parents=True, exist_ok=True)
    print(f'资源目录: {unit_dir}')

    ids = args.ids if args.ids else playable_ids()
    if args.limit:
        ids = ids[:args.limit]
    total = len(ids) * len(stars)
    pending = [
        (id_, star) for id_ in ids for star in stars
        if args.force or not (unit_dir / f'icon_unit_{id_}{star}1.png').exists()
    ]
    skipped = total - len(pending)
    print(f'角色数: {len(ids)}，星级: {stars}，任务数: {total}，待下载 {len(pending)}，已存在 {skipped}')
    if not pending:
        print('完成: 无需下载')
        return 0

    ok = fail = 0
    sem = asyncio.Semaphore(args.concurrency)
    remaining = pending

    if args.source == 'bwiki':
        print('解析 bwiki 图片直链 ...')
        urls = await bwiki_resolve_urls(remaining)
        hit = [(id_, star) for id_, star in remaining if (id_, star) in urls]
        missing = [(id_, star) for id_, star in remaining if (id_, star) not in urls]
        print(f'  bwiki 收录 {len(hit)}，未收录 {len(missing)}')
        tasks = [download_one(sem, unit_dir, id_, star, urls[(id_, star)])
                 for id_, star in hit]
        results = await asyncio.gather(*tasks)
        ok += results.count('ok')
        fail += results.count('fail')
        failed = [hit[i] for i, r in enumerate(results) if r == 'fail']
        remaining = missing + failed
        if remaining and not args.no_fallback:
            print(f'回退 estertion 补齐 {len(remaining)} 个 ...')
        elif remaining:
            print(f'  {len(remaining)} 个文件 bwiki 未收录或下载失败，已跳过')
            remaining = []

    if remaining:
        tasks = [
            download_one(sem, unit_dir, id_, star, f'{ESTERTION_BASE}{id_}{star}1.webp')
            for id_, star in remaining
        ]
        results = await asyncio.gather(*tasks)
        ok += results.count('ok')
        fail += results.count('fail')

    print(f'完成: 下载 {ok}，已存在跳过 {skipped}，失败 {fail}')
    return 1 if fail else 0


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
