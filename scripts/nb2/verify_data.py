#!/usr/bin/env python3
"""数据面核对（ticket 12）：读真实数据，产出可 diff 的命中/未命中清单。

检查四块数据在 nb2（Gensokyo idmap + 映射表）下是否仍能被同一批 vuin 读到：

1. kanna `resource/data/data.db`：按 schema 发现所有 `user_id` / `group_id` 列，
   把实际值与 `IdentityStore` 求交集；
2. `monitor_registry`：落盘文件是 kanna 的 `resource/data/monitors.json`（JSON），
   比对每条登记的 `bot_id` 与 `--self-id`；
3. `~/.hoshino/pcr_query/clan_index.db`：只报存在与表，确认没有身份键；
4. `~/.hoshino/service_config/`：列出当前配置，切流后按此重建。

用法（在仓库根目录）：

    # 只读演练：映射库用 import_idmap.py 临时导入的副本，不碰生产库
    python scripts/nb2/import_idmap.py --db <idmap 快照> \
        --target /tmp/nb2-identity.sqlite3 --apply
    python scripts/nb2/verify_data.py --identity-db /tmp/nb2-identity.sqlite3

    # 输出 JSON 供切流前后 diff；Markdown 写入文件
    python scripts/nb2/verify_data.py --json --out /tmp/before.json
    python scripts/nb2/verify_data.py --out docs/nb2-data-verify.md

脚本对 kanna / pcr_query / service_config 只开只读连接，对映射库只用公开查询 API
（`vuin_to_openid` / `is_group` / `is_known_group`），不写任何真实数据。
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# hoshino.log 的 handler 在 import 时绑到当时的 sys.stdout；先把 sys.stdout
# 指向 stderr，让 `--json` 的 stdout 只留机器可读的 JSON（config 加载告警等
# 日志仍会出现在 stderr）。
_real_stdout = sys.stdout
sys.stdout = sys.stderr
try:
    from hoshino.identity.store import DEFAULT_DB_PATH, IdentityStore  # noqa: E402
finally:
    sys.stdout = _real_stdout

DEFAULT_SELF_ID = int(os.environ.get('HOSHINO_SELF_ID', '4011264549'))
def _default_kanna_db():
    """按部署形态找 kanna 主库：模块符号链接 → 同级 clone → 本机开发路径。"""
    candidates = [
        REPO_ROOT / 'hoshino' / 'modules' / 'kanna_connection_redive_2'
        / 'resource' / 'data' / 'data.db',
        REPO_ROOT.parent / 'kanna_connection_redive_2' / 'resource' / 'data' / 'data.db',
        Path.home() / 'Projects' / 'github' / 'kanna_connection_redive_2'
        / 'resource' / 'data' / 'data.db',
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


DEFAULT_KANNA_DB = Path(os.environ.get(
    'HOSHINO_KANNA_DB', _default_kanna_db()))
DEFAULT_PCR_QUERY_DB = Path(os.path.expanduser('~/.hoshino/pcr_query/clan_index.db'))
DEFAULT_SERVICE_CONFIG_DIR = Path(os.path.expanduser('~/.hoshino/service_config'))

IDENTITY_COLUMN_NAMES = ('user_id', 'group_id')
# pcr_query 不应出现身份键；发现这些列就说明验收前提不成立。
IDENTITY_KEY_PATTERN = ('user_id', 'group_id', 'qq', 'uin', 'openid')


# --------------------------------------------------------------------------- 工具


def _display_path(path):
    """报告里把 home 缩成 `~`，让切流前后的 diff 只反映数据差异。"""
    if path is None:
        return None
    path = Path(path).expanduser()
    try:
        relative = path.relative_to(Path.home())
    except ValueError:
        return str(path)
    return str(Path('~') / relative)


def _read_only_connection(path):
    uri = Path(path).expanduser().resolve().as_uri() + '?mode=ro'
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _quote(identifier):
    return '"' + str(identifier).replace('"', '""') + '"'


def _table_names(connection):
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
    return [row[0] for row in rows]


def _table_columns(connection, table):
    return connection.execute(f'PRAGMA table_info({_quote(table)})').fetchall()


def _as_vuin(value):
    """把 SQLite 里的值读成 vuin；非整数（如 VARCHAR 列）返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text and text.lstrip('+-').isdigit():
            return int(text)
    return None


# --------------------------------------------------------------------------- 各数据面


def inspect_kanna(kanna_db, store, override_vuins):
    """扫描 kanna 库，返回 {tables, key_columns, tables_without_identity_keys}。"""
    connection = _read_only_connection(kanna_db)
    try:
        tables = _table_names(connection)
        key_columns = []
        tables_without_identity_keys = []
        warnings = []

        for table in tables:
            identity_columns = [
                column for column in _table_columns(connection, table)
                if column['name'] in IDENTITY_COLUMN_NAMES]
            if not identity_columns:
                tables_without_identity_keys.append(table)
                continue

            row_count = connection.execute(
                f'SELECT COUNT(*) FROM {_quote(table)}').fetchone()[0]
            for column in identity_columns:
                name = column['name']
                raw_values = connection.execute(
                    f'SELECT DISTINCT {_quote(name)} FROM {_quote(table)} '
                    f'WHERE {_quote(name)} IS NOT NULL').fetchall()
                numeric_values = set()
                non_numeric_values = set()
                for row in raw_values:
                    vuin = _as_vuin(row[0])
                    if vuin is None:
                        non_numeric_values.add(str(row[0]))
                    else:
                        numeric_values.add(vuin)

                hits = []
                missing = []
                for vuin in sorted(numeric_values):
                    openid = store.vuin_to_openid(vuin)
                    if openid is not None:
                        hits.append(vuin)
                        if name == 'group_id' and not store.is_group(vuin):
                            warnings.append(_warning(
                                table, name, vuin, 'group-id-not-a-group'))
                        if name == 'group_id' and not store.is_known_group(openid):
                            warnings.append(_warning(
                                table, name, vuin, 'group-not-in-registry'))
                        if name == 'user_id' and store.is_group(vuin):
                            warnings.append(_warning(
                                table, name, vuin, 'group-id-in-user-column'))
                    elif vuin in override_vuins:
                        # override（pin）能让 openid_to_vuin(create=False) 命中，
                        # 但还没落 identities 行；功能可用，记一条告警。
                        hits.append(vuin)
                        warnings.append(_warning(
                            table, name, vuin, 'override-without-identity'))
                    else:
                        missing.append(vuin)

                key_columns.append({
                    'table': table,
                    'column': name,
                    'sql_type': str(column['type'] or ''),
                    'rows': int(row_count),
                    'distinct': len(numeric_values),
                    'hits': len(hits),
                    'misses': len(missing),
                    'hit_values': hits,
                    'missing_values': missing,
                    'non_numeric_values': sorted(non_numeric_values),
                })

        return {
            'tables': len(tables),
            'table_names': tables,
            'key_columns': key_columns,
            'tables_without_identity_keys': tables_without_identity_keys,
            'warnings': warnings,
        }
    finally:
        connection.close()


def _warning(table, column, value, reason):
    return {'table': table, 'column': column, 'value': value, 'reason': reason}


def inspect_monitors(monitors_path, self_id):
    """读取 kanna 的 monitor_registry JSON（`resource/data/monitors.json`）。"""
    path = Path(monitors_path).expanduser() if monitors_path is not None else None
    result = {
        'path': _display_path(path),
        'exists': bool(path is not None and path.is_file()),
        'version': None,
        'entries': 0,
        'bot_ids': {},
        'mismatched': [],
        'verdict': 'missing',
    }
    if path is None:
        result['verdict'] = 'not-checked'
        return result
    if not result['exists']:
        return result

    try:
        with open(path, encoding='utf-8') as file:
            payload = json.load(file)
    except (OSError, ValueError) as error:
        result['verdict'] = 'invalid'
        result['error'] = str(error)
        return result

    entries = payload.get('monitors') if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        result['verdict'] = 'invalid'
        result['error'] = 'monitors 字段不是列表'
        return result

    result['version'] = payload.get('version')
    distribution = {}
    mismatched = []
    for entry in entries:
        if not isinstance(entry, dict):
            result['verdict'] = 'invalid'
            result['error'] = 'monitors 里混入非对象条目'
            return result
        result['entries'] += 1
        bot_id = entry.get('bot_id')
        if bot_id is not None:
            distribution[str(bot_id)] = distribution.get(str(bot_id), 0) + 1
        if bot_id != int(self_id):
            mismatched.append({
                'kind': entry.get('kind'),
                'group_id': entry.get('group_id'),
                'bot_id': bot_id,
                'user_id': entry.get('user_id'),
            })

    result['bot_ids'] = distribution
    result['mismatched'] = mismatched
    if mismatched:
        result['verdict'] = 'mismatch'
    elif not entries:
        result['verdict'] = 'empty'
    else:
        result['verdict'] = 'ok'
    return result


def inspect_pcr_query(pcr_db):
    """检查 pcr_query 的 clan 元数据库：只报存在、表与列，不读业务值。"""
    path = Path(pcr_db).expanduser() if pcr_db is not None else None
    result = {
        'path': _display_path(path),
        'exists': bool(path is not None and path.is_file()),
        'tables': [],
        'identity_columns': [],
        'verdict': 'missing',
    }
    if path is None:
        result['verdict'] = 'not-checked'
        return result
    if not result['exists']:
        return result

    connection = _read_only_connection(path)
    try:
        for table in _table_names(connection):
            columns = [column['name'] for column in _table_columns(connection, table)]
            result['tables'].append({'name': table, 'columns': columns})
            for column in columns:
                if column.lower() in IDENTITY_KEY_PATTERN:
                    result['identity_columns'].append(
                        {'table': table, 'column': column})
    finally:
        connection.close()

    result['verdict'] = ('identity-keys-present' if result['identity_columns']
                         else 'ok')
    return result


def inspect_service_config(service_config_dir):
    """列出 `~/.hoshino/service_config/*.json`；当前为空，切流后按此重建。"""
    path = (Path(service_config_dir).expanduser()
            if service_config_dir is not None else None)
    result = {
        'path': _display_path(path),
        'exists': bool(path is not None and path.is_dir()),
        'entries': 0,
        'files': [],
        'verdict': 'missing',
    }
    if path is None:
        result['verdict'] = 'not-checked'
        return result
    if not result['exists']:
        return result

    result['files'] = sorted(
        entry.name for entry in path.iterdir() if entry.is_file())
    result['entries'] = len(result['files'])
    result['verdict'] = 'configured' if result['files'] else 'empty'
    return result


def _identity_meta(identity_db):
    """只读读取映射库的规模与 pin 集合；不经过可写连接。"""
    connection = _read_only_connection(identity_db)
    try:
        tables = set(_table_names(connection))
        required = {'identities', 'overrides', 'group_registry'}
        if not required <= tables:
            missing = ', '.join(sorted(required - tables))
            raise ValueError(f'{identity_db} 不是 IdentityStore 库，缺少表：{missing}')
        counts = {
            'identities': connection.execute(
                'SELECT COUNT(*) FROM identities').fetchone()[0],
            'overrides': connection.execute(
                'SELECT COUNT(*) FROM overrides').fetchone()[0],
            'groups': connection.execute(
                'SELECT COUNT(*) FROM group_registry').fetchone()[0],
        }
        override_vuins = {
            int(row['vuin']) for row in connection.execute(
                'SELECT vuin FROM overrides')}
    finally:
        connection.close()
    return counts, override_vuins


# --------------------------------------------------------------------------- 报告


def build_report(*, kanna_db, identity_db, self_id=DEFAULT_SELF_ID,
                 monitors_path=None, pcr_db=None, service_config_dir=None,
                 notes=()):
    kanna_path = Path(kanna_db).expanduser()
    identity_path = Path(identity_db).expanduser()
    if not kanna_path.is_file():
        raise FileNotFoundError(f'kanna 主库不存在：{kanna_path}')
    if not identity_path.is_file():
        raise FileNotFoundError(
            f'身份映射库不存在：{identity_path}（先跑 scripts/nb2/import_idmap.py）')

    identity_counts, override_vuins = _identity_meta(identity_path)
    store = IdentityStore(identity_path)
    try:
        kanna = inspect_kanna(kanna_path, store, override_vuins)
    finally:
        store.close()

    warnings = kanna.pop('warnings')
    report = {
        'self_id': int(self_id),
        'notes': list(notes),
        'identity': {
            'path': _display_path(identity_path),
            **{key: int(value) for key, value in identity_counts.items()},
        },
        'warnings': warnings,
        'kanna': {'path': _display_path(kanna_path), **kanna},
        'monitors': inspect_monitors(monitors_path, self_id),
        'pcr_query': inspect_pcr_query(pcr_db),
        'service_config': inspect_service_config(service_config_dir),
    }
    report['summary'] = _summarize(report, kanna)
    return report


def _summarize(report, kanna):
    hits = sum(column['hits'] for column in kanna['key_columns'])
    misses = sum(column['misses'] for column in kanna['key_columns'])
    values = sum(column['distinct'] for column in kanna['key_columns'])
    monitor_mismatches = len(report['monitors'].get('mismatched') or [])
    pcr_identity_columns = len(report['pcr_query'].get('identity_columns') or [])
    monitor_invalid = report['monitors'].get('verdict') == 'invalid'
    return {
        'kanna_values': values,
        'kanna_hits': hits,
        'kanna_misses': misses,
        'monitor_mismatches': monitor_mismatches,
        'pcr_identity_columns': pcr_identity_columns,
        'ok': (misses == 0 and monitor_mismatches == 0
               and pcr_identity_columns == 0 and not monitor_invalid),
    }


REASON_TEXT = {
    'override-without-identity': '只有 override/pin，还没有 identities 行',
    'group-id-not-a-group': 'group_id 对应的身份不是群',
    'group-not-in-registry': '群身份还没进群注册表',
    'group-id-in-user-column': 'user_id 列里出现群身份',
}

VERDICT_TEXT = {
    'not-checked': '未检查',
    'missing': '路径不存在',
    'invalid': '格式错误',
    'empty': '空',
    'ok': '通过',
    'mismatch': 'bot_id 不一致',
    'configured': '有配置',
    'identity-keys-present': '发现身份键',
}


def _md_cell(value):
    return str(value).replace('|', '\\|')


def _yes_no(flag):
    return '是' if flag else '否'


def format_markdown(report):
    lines = ['# 数据面核对报告', '']
    for note in report.get('notes') or []:
        lines.append(f'> {note}')
    if report.get('notes'):
        lines.append('')

    identity = report['identity']
    kanna = report['kanna']
    summary = report['summary']
    lines += [
        f"- self_id：`{report['self_id']}`",
        f"- 身份映射库：`{identity['path']}`"
        f"（identities {identity['identities']} / overrides {identity['overrides']}"
        f" / 群 {identity['groups']}）",
        f"- kanna 主库：`{kanna['path']}`"
        f"（{kanna['tables']} 表 / {len(kanna['key_columns'])} 个身份键列）",
        '',
        '## kanna 身份键',
        '',
        '| 表 | 列 | 类型 | 行数 | 去重值 | 命中 | 未命中 |',
        '| --- | --- | --- | ---: | ---: | ---: | ---: |',
    ]
    for column in kanna['key_columns']:
        lines.append(
            '| {table} | {column} | {sql_type} | {rows} | {distinct} | '
            '{hits} | {misses} |'.format(**{
                key: _md_cell(column[key])
                for key in ('table', 'column', 'sql_type', 'rows', 'distinct',
                            'hits', 'misses')}))

    lines += ['', '未命中清单：', '']
    missing = [(column['table'], column['column'], value)
               for column in kanna['key_columns']
               for value in column['missing_values']]
    if missing:
        lines += ['| 表 | 列 | 值 | 建议 |',
                  '| --- | --- | ---: | --- |']
        for table, column, value in missing:
            lines.append(
                f'| {table} | {column} | {value} | '
                '不在身份表/override，需 11 补 pin 或确认是新用户 |')
    else:
        lines.append('无。')

    if kanna['tables_without_identity_keys']:
        lines += ['', '无身份键的表：' + ', '.join(
            kanna['tables_without_identity_keys'])]

    warnings = report.get('warnings') or []
    if warnings:
        lines += ['', '### 告警', '']
        for warning in warnings:
            reason = REASON_TEXT.get(warning['reason'], warning['reason'])
            lines.append(
                f"- `{warning['table']}.{warning['column']}={warning['value']}`"
                f"：{reason}")

    monitors = report['monitors']
    lines += ['', '## monitor_registry', '',
              f"- 路径：`{monitors['path']}`",
              f"- 存在：{_yes_no(monitors['exists'])}",
              f"- 版本：{monitors['version']}",
              f"- 登记数：{monitors['entries']}"]
    distribution = monitors.get('bot_ids') or {}
    lines.append('- bot_id 分布：' + (
        '、'.join(f'`{bot_id}` × {count}'
                 for bot_id, count in sorted(distribution.items()))
        if distribution else '无'))
    lines.append(f"- 结论：`{monitors['verdict']}`")
    if monitors.get('mismatched'):
        lines += ['', '| kind | group_id | bot_id | user_id |',
                  '| --- | ---: | ---: | ---: |']
        for entry in monitors['mismatched']:
            lines.append(
                f"| {_md_cell(entry['kind'])} | {_md_cell(entry['group_id'])} | "
                f"{_md_cell(entry['bot_id'])} | {_md_cell(entry['user_id'])} |")
    elif monitors['verdict'] == 'empty':
        lines += ['', '当前没有监控登记（`monitors: []`），bot_id 检查通过。']

    pcr_query = report['pcr_query']
    lines += ['', '## pcr_query', '',
              f"- 路径：`{pcr_query['path']}`",
              f"- 存在：{_yes_no(pcr_query['exists'])}",
              '- 表：' + ('、'.join(f"`{table['name']}`"
                                   for table in pcr_query['tables'])
                          if pcr_query['tables'] else '无')]
    if pcr_query.get('identity_columns'):
        lines.append('- 身份键：' + '、'.join(
            f"`{column['table']}.{column['column']}`"
            for column in pcr_query['identity_columns']) + '（需复核）')
    else:
        lines.append('- 身份键：无（clan 元数据，不需要迁移）')
    lines.append(f"- 结论：`{pcr_query['verdict']}`")

    service_config = report['service_config']
    lines += ['', '## service_config', '',
              f"- 路径：`{service_config['path']}`",
              f"- 存在：{_yes_no(service_config['exists'])}",
              '- 配置文件：' + ('、'.join(f'`{name}`'
                                    for name in service_config['files'])
                              if service_config['files'] else '无')]
    if service_config['verdict'] == 'empty':
        lines += ['', '当前为空，切流后需要重建。']
    lines.append(f"- 结论：`{service_config['verdict']}`")

    lines += ['', '## 结论', '',
              f"- kanna 身份值 {summary['kanna_values']} 个"
              f"（按列去重后求和）：命中 {summary['kanna_hits']}，"
              f"未命中 {summary['kanna_misses']}",
              f"- monitor_registry：{VERDICT_TEXT.get(monitors['verdict'], monitors['verdict'])}",
              f"- pcr_query：{VERDICT_TEXT.get(pcr_query['verdict'], pcr_query['verdict'])}",
              f"- service_config：{VERDICT_TEXT.get(service_config['verdict'], service_config['verdict'])}",
              '',
              f"结果：**{'PASS' if summary['ok'] else 'FAIL'}**"]
    return '\n'.join(lines) + '\n'


def build_parser():
    parser = argparse.ArgumentParser(
        description='数据面核对：kanna / monitor_registry / pcr_query / service_config。')
    parser.add_argument(
        '--kanna-db', default=str(DEFAULT_KANNA_DB),
        help='kanna 主库 data.db（默认 %(default)s）')
    parser.add_argument(
        '--identity-db', default=str(DEFAULT_DB_PATH),
        help='nb2 身份映射库（默认 %(default)s；纯查询，不建库）')
    parser.add_argument(
        '--monitors', default=None,
        help='monitor_registry 的 monitors.json（默认 kanna 主库同目录）')
    parser.add_argument(
        '--pcr-db', default=str(DEFAULT_PCR_QUERY_DB),
        help='pcr_query 的 clan_index.db（默认 %(default)s）')
    parser.add_argument(
        '--service-config-dir', default=str(DEFAULT_SERVICE_CONFIG_DIR),
        help='Hoshino service_config 目录（默认 %(default)s）')
    parser.add_argument(
        '--self-id', type=int, default=DEFAULT_SELF_ID,
        help='期望的 bot self_id（默认 %(default)s）')
    parser.add_argument('--json', action='store_true', help='输出 JSON（键排序，便于 diff）')
    parser.add_argument('--out', default=None, help='写入文件而不是标准输出')
    parser.add_argument('--note', action='append', default=[],
                        help='报告开头的说明，可重复')
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    kanna_db = Path(args.kanna_db).expanduser()
    monitors = (Path(args.monitors).expanduser() if args.monitors
                else kanna_db.parent / 'monitors.json')
    try:
        report = build_report(
            kanna_db=kanna_db,
            identity_db=Path(args.identity_db),
            self_id=args.self_id,
            monitors_path=monitors,
            pcr_db=Path(args.pcr_db),
            service_config_dir=Path(args.service_config_dir),
            notes=args.note,
        )
    except (FileNotFoundError, ValueError, sqlite3.Error) as error:
        print(f'错误：{error}', file=sys.stderr)
        return 2

    if args.json:
        text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    else:
        text = format_markdown(report)

    if args.out:
        out = Path(args.out).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding='utf-8')
        print(f'报告已写入 {out}', file=sys.stderr)
    else:
        sys.stdout.write(text)
    return 0 if report['summary']['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
