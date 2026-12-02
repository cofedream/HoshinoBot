#!/usr/bin/env python3
"""把 Gensokyo 的 `idmap-identity.db` 导入 nb2 的身份映射表（ticket 10）。

用法（在仓库根目录）：

    # 只读演练：打印 42 条有效 / 4 条丢弃 / 1 条 override，不写用户库
    python scripts/nb2/import_idmap.py \
        --db /home/coffee/Applications/Gensokyo/idmap-identity.db --dry-run

    # 真正落库（冻结窗口内；目标库默认 ~/.hoshino/nb2-identity.sqlite3）
    python scripts/nb2/import_idmap.py \
        --db /home/coffee/Applications/Gensokyo/idmap-identity.db \
        --target ~/.hoshino/nb2-identity.sqlite3 --apply

    # 顺便导出 ids bucket 的 TSV，和线上 dump 逐行 diff
    python scripts/nb2/import_idmap.py --db <快照> --out /tmp/ids.tsv --dry-run

`--db` 是 Gensokyo 的 bbolt 快照（只读复制后解析）；`--target` 才是 nb2 的 SQLite。
不给 `--dry-run` / `--apply` 时按 `--dry-run` 处理（默认不写库）。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hoshino.identity.algorithm import GensokyoMd5Algorithm  # noqa: E402
from hoshino.identity.importer import (  # noqa: E402
    OPENID_PATTERN,
    SnapshotError,
    apply_plan,
    build_plan,
    dump_ids_tsv,
    format_plan,
    load_overrides,
    read_snapshot,
)
from hoshino.identity.store import (  # noqa: E402
    DEFAULT_DB_PATH,
    IdentityConflictError,
    IdentityStore,
)

DEFAULT_SOURCE = os.environ.get(
    'HOSHINO_IDMAP_SOURCE', '/home/coffee/Applications/Gensokyo/idmap-identity.db')


def _parse_override(text: str) -> tuple[str, int]:
    openid, separator, vuin = text.partition('=')
    if not separator or not OPENID_PATTERN.fullmatch(openid):
        raise argparse.ArgumentTypeError(f'override 需要 <32 位 hex openid>=<vuin>：{text!r}')
    try:
        return openid, int(vuin)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f'override 的 vuin 不是整数：{text!r}') from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='导入 Gensokyo idmap（bbolt 只读快照）到 nb2 身份映射表（SQLite）。')
    parser.add_argument(
        '--db', dest='source', default=DEFAULT_SOURCE,
        help='Gensokyo 的 idmap-identity.db 快照路径（只读，默认生产实例路径）')
    parser.add_argument(
        '--target', default=os.environ.get('HOSHINO_IDMAP_DB', str(DEFAULT_DB_PATH)),
        help='nb2 的 SQLite 映射库路径（默认 %(default)s）')
    parser.add_argument(
        '--override', action='append', type=_parse_override, default=[],
        metavar='OPENID=VUIN',
        help='额外 pin（可重复）；目标库里已有的 override 也会被自动读取')
    parser.add_argument(
        '--out', default=None,
        help='把快照的 ids bucket 按 Gensokyo dump 形状写成 TSV，便于逐行 diff')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='只打印导入计划，不写库（默认）')
    mode.add_argument('--apply', action='store_true', help='把计划写入 SQLite 映射库')
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    apply = bool(args.apply)
    # 漂移检查与落库后的分配共用同一个算法实例，避免两处实现漂移。
    algorithm = GensokyoMd5Algorithm()

    try:
        snapshot = read_snapshot(args.source)
        overrides = {**load_overrides(args.target), **dict(args.override)}
        plan = build_plan(snapshot, overrides=overrides, algorithm=algorithm)
    except SnapshotError as exc:
        print(f'错误: {exc}', file=sys.stderr)
        return 1

    print(format_plan(plan))

    if args.out:
        out_path = Path(args.out).expanduser()
        text = dump_ids_tsv(snapshot)
        out_path.write_text(text, encoding='utf-8')
        print(f'已输出 ids TSV: {out_path}（{len(text.splitlines())} 行）')

    if not apply:
        print(f'dry-run：未写库（确认后加 --apply 写入 {Path(args.target).expanduser()}）')
        return 0

    try:
        with IdentityStore(args.target, algorithm=algorithm) as store:
            report = apply_plan(store, plan)
            group_total = len(store.group_openids())
    except (IdentityConflictError, SnapshotError) as exc:
        print(f'错误: {exc}', file=sys.stderr)
        return 1

    print(f'已写入 {Path(args.target).expanduser()}：新增 {report.inserted}、'
          f'已存在 {report.unchanged}；override {report.overrides_written} 条；'
          f'群注册表 +{report.groups_seeded}（共 {group_total} 群）')
    if report.unchanged and not report.inserted:
        print('提示：本次没有任何新增，重复执行是幂等的。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
