"""批量下载公主连结全部角色头像（1/3/6 星）

头像来源与 hoshino/modules/priconne/chara.py::download_chara_icon 相同：
    https://redive.estertion.win/icon/unit/{id}{star}1.webp
保存为（与 R.img('priconne/unit/icon_unit_{id}{star}1.png') 一致）：
    res/img/priconne/unit/icon_unit_{id}{star}1.png

用法：
    .venv/bin/python scripts/download_all_chara_icons.py                 # 补齐缺失的 1/3/6 星
    .venv/bin/python scripts/download_all_chara_icons.py --force         # 全部重新下载
    .venv/bin/python scripts/download_all_chara_icons.py --stars 6       # 只补 6 星
    .venv/bin/python scripts/download_all_chara_icons.py --limit 10      # 试跑前 10 个角色
    .venv/bin/python scripts/download_all_chara_icons.py --ids 1001 1002  # 指定角色

注意：本脚本只负责 unit 头像；star.png / star_disabled.png / star_pink.png /
equip.png / icon_unit_100031.png 等 gadget 资源不在该站点上，需从 res.zip 获取。
"""
import argparse
import asyncio
import sys
from io import BytesIO
from pathlib import Path

import aiohttp
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from hoshino.modules.priconne import _pcr_data  # noqa: E402

BASE_URL = 'https://redive.estertion.win/icon/unit/'
UNIT_SUBDIR = Path('img') / 'priconne' / 'unit'


def is_npc(id_):
    """与 chara.py::is_npc 保持一致：只处理可玩角色 1001~1899"""
    if id_ in _pcr_data.UnavailableChara:
        return True
    return not (1000 < id_ < 1900)


def playable_ids():
    return [i for i in _pcr_data.CHARA_NAME if not is_npc(i)]


async def download_one(session, sem, unit_dir, id_, star, force, retries=3):
    save_path = unit_dir / f'icon_unit_{id_}{star}1.png'
    if not force and save_path.exists():
        return 'skip'
    url = f'{BASE_URL}{id_}{star}1.webp'
    async with sem:
        for attempt in range(retries):
            try:
                timeout = aiohttp.ClientTimeout(total=20)
                async with session.get(url, timeout=timeout) as rsp:
                    if rsp.status != 200:
                        raise RuntimeError(f'HTTP {rsp.status}')
                    data = await rsp.read()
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
    print(f'角色数: {len(ids)}，星级: {stars}，任务数: {len(ids) * len(stars)}')

    sem = asyncio.Semaphore(args.concurrency)
    async with aiohttp.ClientSession() as session:
        tasks = [
            download_one(session, sem, unit_dir, id_, star, args.force)
            for id_ in ids for star in stars
        ]
        results = await asyncio.gather(*tasks)

    ok = results.count('ok')
    skip = results.count('skip')
    fail = results.count('fail')
    print(f'完成: 下载 {ok}，已存在跳过 {skip}，失败 {fail}')
    return 1 if fail else 0


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
