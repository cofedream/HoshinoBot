#!/usr/bin/env python3
"""把 nb1 形状的 ``__bot__.py`` 副本重键成只含 **vuin** 的配置（ticket 11）。

用法（在仓库根目录）：

    # 演练：打印每个值的判类与源码行号，不写文件
    python scripts/nb2/rekey_config.py \
        --source /tmp/__bot__.py --db ~/.hoshino/nb2-identity.sqlite3 \
        --map <owner_hash_vuin>=<owner_qq>

    # 写副本（绝不覆盖源文件 / 真实 hoshino/config/__bot__.py）
    python scripts/nb2/rekey_config.py \
        --source /tmp/__bot__.py --db ~/.hoshino/nb2-identity.sqlite3 \
        --map <owner_hash_vuin>=<owner_qq> --map <blacklist_qq>=444444444 \
        --out /tmp/__bot__.rekeyed.py --apply

默认是 ``--dry-run``。无法映射的值默认让 ``--apply`` 拒绝写文件（退出码 1）；
确认要保留原值继续时加 ``--allow-unmapped``。脚本只读身份库，也只写 ``--out``。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hoshino.config_rekey import (  # noqa: E402
    RekeyError,
    build_plan,
    format_plan,
    load_mapping,
    load_reserved_vuins,
    merge_mappings,
    parse_config,
    render,
)
from hoshino.identity.store import DEFAULT_DB_PATH  # noqa: E402

REAL_CONFIG = REPO_ROOT / 'hoshino' / 'config' / '__bot__.py'


def _parse_mapping(text: str) -> tuple[int, int]:
    old, separator, new = text.partition('=')
    if not separator:
        raise argparse.ArgumentTypeError(
            f'--map 需要 “旧编号=目标vuin”：{text!r}')
    try:
        return int(old), int(new)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f'--map 的两边都必须是整数：{text!r}') from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='把 nb1 配置里的真实 QQ 重键成 vuin，并写出副本。')
    parser.add_argument('--source', required=True,
                        help='nb1 形状的配置副本（.py 或 .json）；只读')
    parser.add_argument(
        '--db',
        default=os.environ.get('HOSHINO_IDMAP_DB', str(DEFAULT_DB_PATH)),
        help='nb2 身份库（只读；默认 %(default)s）')
    parser.add_argument(
        '--map', action='append', type=_parse_mapping, default=[],
        metavar='FROM=TO', help='额外映射（可重复）：旧编号 → 目标 vuin')
    parser.add_argument('--map-file', default=None,
                        help='映射文件：.json 对象或 “旧编号=目标vuin”/TSV')
    parser.add_argument('--out', default=None,
                        help='--apply 时的输出副本路径（不能是源文件或真实配置）')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true',
                      help='只打印计划，不写文件（默认）')
    mode.add_argument('--apply', action='store_true', help='写出 --out 副本')
    parser.add_argument('--allow-unmapped', action='store_true',
                        help='有无法映射的值时仍写副本（保留原值并告警）')
    return parser


def _check_out_path(out: Path, source: Path) -> None:
    resolved_out = out.expanduser().resolve()
    if resolved_out == source.expanduser().resolve():
        raise RekeyError(f'拒绝覆盖源文件：{out}（请给一个副本路径）')
    if resolved_out == REAL_CONFIG.resolve():
        raise RekeyError(
            f'拒绝写入真实配置 {REAL_CONFIG}；请写到副本，确认后再由人替换')


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    apply = bool(args.apply)

    try:
        parsed = parse_config(args.source)
        reserved = load_reserved_vuins(args.db)
        mapping: dict[int, int] = {}
        for old, new in args.map:
            mapping = merge_mappings(mapping, {old: new})
        if args.map_file:
            mapping = merge_mappings(mapping, load_mapping(args.map_file))
        plan = build_plan(parsed, reserved=reserved, mapping=mapping)
    except RekeyError as exc:
        print(f'错误: {exc}', file=sys.stderr)
        return 1

    print(format_plan(plan))

    if not apply:
        print(f'dry-run：未写文件（确认后加 --apply --out <副本路径>）')
        return 0

    out = Path(args.out) if args.out else None
    if out is None:
        print('错误: --apply 需要 --out <副本路径>', file=sys.stderr)
        return 1
    source = Path(args.source)
    try:
        _check_out_path(out, source)
    except RekeyError as exc:
        print(f'错误: {exc}', file=sys.stderr)
        return 1

    if plan.unmapped and not args.allow_unmapped:
        values = '、'.join(str(entry.value) for entry in plan.unmapped)
        print(f'错误: 仍有无法映射的值：{values}。先采集/pin 或发认领码，'
              '或在 --map 里指定目标；确需保留原值请加 --allow-unmapped。',
              file=sys.stderr)
        return 1
    if plan.unmapped:
        values = '、'.join(str(entry.value) for entry in plan.unmapped)
        print(f'警告: 以下值无法映射、按原样保留：{values}', file=sys.stderr)

    out.expanduser().write_text(render(plan), encoding='utf-8')
    print(f'已写入 {out.expanduser()}（源文件未改）')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
