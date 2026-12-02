#!/usr/bin/env python3
"""初始化一个空的 nb2 身份库（首次部署用；迁移旧数据请用 import_idmap.py）。

用法（在仓库根目录）：

    # 路径取 .env 的 HOSHINO_IDMAP_DB（读不到则 ~/.hoshino/nb2-identity.sqlite3）
    .venv/bin/python scripts/nb2/init_identity.py

    # 显式指定路径
    .venv/bin/python scripts/nb2/init_identity.py --db /path/to/nb2-identity.sqlite3

脚本只建空表和目录，不写入任何身份；已有文件会被拒绝覆盖，避免误伤生产库。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hoshino.identity.store import DEFAULT_DB_PATH, IdentityStore  # noqa: E402

DB_PATH_ENV = 'HOSHINO_IDMAP_DB'


def _env_or_dotenv(key: str) -> str | None:
    """真实环境变量优先；没有就只读当前目录的 .env（不写回 os.environ）。"""
    raw = os.environ.get(key)
    if raw:
        return raw
    try:
        from dotenv import dotenv_values

        return dotenv_values('.env').get(key)
    except Exception:
        return None


def default_db_path() -> Path:
    raw = _env_or_dotenv(DB_PATH_ENV)
    return Path(raw).expanduser() if raw else DEFAULT_DB_PATH


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='初始化空的 nb2 身份映射库（不导入任何旧数据）。')
    parser.add_argument(
        '--db', default=None, metavar='PATH',
        help='身份库路径；默认取 $HOSHINO_IDMAP_DB / .env / '
             f'{DEFAULT_DB_PATH}')
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    path = Path(args.db).expanduser() if args.db else default_db_path()

    if path.exists():
        print(f'错误：{path} 已存在，拒绝覆盖。'
              '迁移旧数据请用 scripts/nb2/import_idmap.py。', file=sys.stderr)
        return 1

    try:
        with IdentityStore(path):
            pass
    except Exception as exc:
        print(f'错误：无法创建身份库 {path}：{exc}', file=sys.stderr)
        return 1

    print(f'已创建空身份库：{path}')
    print('请在 .env 中确认：')
    print(f'    {DB_PATH_ENV}={path}')
    print('启动后日志会打印 openid=… vuin=…；把该 vuin 填进 '
          'hoshino/config/__bot__.py 的 SUPERUSERS。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
