#!/usr/bin/env python3
"""给一批 ``vuin`` 发一次性认领码（ticket 11）。

用法（在仓库根目录）：

    # 给两个未采集的超管/黑名单用户发码，默认 7 天有效
    python scripts/nb2/issue_claim_codes.py \
        --db ~/.hoshino/nb2-identity.sqlite3 <owner_test_vuin> <blacklist_qq>

    # 从文件读（一行一个 vuin，# 开头是注释），并留一份给管理员私聊用的 TSV
    python scripts/nb2/issue_claim_codes.py --file /tmp/claim-vuins.txt \
        --out /tmp/claim-codes.tsv

``--db`` 必须指向已有的 nb2 身份库（先跑 ``import_idmap.py``）；本脚本**不会**
创建新库，也**不会**替管理员发消息——码只打印出来，私聊发送必须由人完成。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hoshino import claim  # noqa: E402
from hoshino.identity.store import DEFAULT_DB_PATH, IdentityStore  # noqa: E402


def _parse_vuin(raw: str) -> int:
    text = str(raw).strip()
    try:
        vuin = int(text)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(f'vuin 必须是整数：{raw!r}') from exc
    if vuin <= 0:
        raise argparse.ArgumentTypeError(f'vuin 必须是正整数：{raw!r}')
    return vuin


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='给一批 vuin 生成一次性认领码（写入 nb2 身份库的 claim_codes 表）。')
    parser.add_argument(
        'vuins', nargs='*', help='目标 vuin（旧编号/真实 QQ），空格分隔，可多个')
    parser.add_argument(
        '--file', default=None,
        help='从文件读目标 vuin：一行一个，空行与 # 开头的注释忽略')
    parser.add_argument(
        '--db',
        default=os.environ.get('HOSHINO_IDMAP_DB', str(DEFAULT_DB_PATH)),
        help='nb2 身份库路径（必须已存在；默认 %(default)s）')
    parser.add_argument(
        '--ttl-days', type=int, default=claim.DEFAULT_TTL_DAYS,
        help='认领码有效天数（默认 %(default)s）')
    parser.add_argument(
        '--out', default=None, help='把 vuin / code / expires_at 写成 TSV')
    return parser


def _collect_targets(args) -> list[int]:
    targets: list[int] = []
    seen: set[int] = set()

    def add(vuin: int) -> None:
        if vuin not in seen:
            seen.add(vuin)
            targets.append(vuin)

    for raw in args.vuins:
        try:
            add(_parse_vuin(raw))
        except argparse.ArgumentTypeError as exc:
            raise ValueError(str(exc)) from exc

    if args.file:
        path = Path(args.file).expanduser()
        if not path.is_file():
            raise ValueError(f'找不到文件：{path}')
        for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            text = line.strip()
            if not text or text.startswith('#'):
                continue
            try:
                add(_parse_vuin(text))
            except argparse.ArgumentTypeError as exc:
                raise ValueError(f'{path}:{number}: {exc}') from exc

    if not targets:
        raise ValueError('至少要给一个 vuin（位置参数或 --file）')
    if args.ttl_days <= 0:
        raise ValueError(f'--ttl-days 必须是正数：{args.ttl_days}')
    return targets


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        targets = _collect_targets(args)
    except ValueError as exc:
        print(f'错误: {exc}', file=sys.stderr)
        return 1

    db_path = Path(args.db).expanduser()
    if not db_path.is_file():
        print(f'错误: 身份库不存在：{db_path}（先运行 scripts/nb2/import_idmap.py）',
              file=sys.stderr)
        return 1

    try:
        with IdentityStore(db_path) as store:
            # 先整体校验：目标已经有身份时发码毫无意义，直接拒绝、一行不写。
            problems = []
            for vuin in targets:
                owner = store.vuin_to_openid(vuin)
                reserved = store.override_openid_for(vuin)
                if owner or reserved:
                    problems.append(
                        f'vuin {vuin} 已有身份（openid={owner or reserved}），'
                        '不需要认领码')
            if problems:
                for problem in problems:
                    print(f'错误: {problem}', file=sys.stderr)
                return 1

            issued = []
            for vuin in targets:
                code = claim.issue_claim_code(store, vuin, ttl_days=args.ttl_days)
                record = store.get_claim_code(code)
                issued.append((vuin, code, record.expires_at))
    except ValueError as exc:
        print(f'错误: {exc}', file=sys.stderr)
        return 1

    print('# 一次性认领码；请用旧 bot 私聊发给对应的人，让其在切流后的新 bot 发 /注册')
    print('vuin\tcode\texpires_at')
    for vuin, code, expires_at in issued:
        print(f'{vuin}\t{claim.format_code(code)}\t{expires_at.isoformat()}')

    if args.out:
        out_path = Path(args.out).expanduser()
        lines = ['vuin\tcode\texpires_at']
        lines += [f'{vuin}\t{code}\t{expires_at.isoformat()}'
                  for vuin, code, expires_at in issued]
        out_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        print(f'已写入 {out_path}（{len(issued)} 条）')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
