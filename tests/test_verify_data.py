"""数据面核对脚本的规格测试。

全部使用合成的 kanna-like SQLite / 身份库 / monitors.json / clan_index.db，
不读真实数据；openid 全是重复字符的假值，vuin 是手写的字面量。
脚本与报告的输出是给切流前后 diff 用的，所以这里也断言排序与确定性。
"""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from hoshino.identity.store import IdentityStore, TYPE_GROUP

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / 'scripts' / 'nb2' / 'verify_data.py'

OPENID_A = 'A' * 32
OPENID_B = 'B' * 32
OPENID_C = 'C' * 32          # 只存在于 overrides（没有 identities 行）
OPENID_G = 'D' * 32          # 群身份
OPENID_UNSEEDED_GROUP = 'E' * 32

VUIN_A = 100000001
VUIN_B = 100000002
VUIN_C = 300000001
VUIN_G = 200000001
VUIN_UNSEEDED_GROUP = 200000002
VUIN_MISSING_USER = 999999999
VUIN_MISSING_GROUP = 400000004
SELF_ID = 1230000001          # 合成 self_id，避免测试里出现真实 QQ

# kanna `data.db` 的 17 张表（列做最小化，但保留真实库里的 user_id / group_id
# 列名与类型），用来验证脚本按 schema 发现身份键而不是写死表名。
KANNA_SCHEMA = {
    'account': 'CREATE TABLE account (id INTEGER PRIMARY KEY, user_id INTEGER, '
               'platform INTEGER, name TEXT)',
    'cookiecache': 'CREATE TABLE cookiecache (user_id VARCHAR)',
    'sldao': 'CREATE TABLE sldao (group_id INTEGER, user_id INTEGER, time INTEGER)',
    'arenasetting': 'CREATE TABLE arenasetting (user_id INTEGER, setting TEXT)',
    'granddefencecache': 'CREATE TABLE granddefencecache (user_id INTEGER, data TEXT)',
    'supportunit': 'CREATE TABLE supportunit (group_id INTEGER, unit INTEGER)',
    'battleentrystate': 'CREATE TABLE battleentrystate (group_id INTEGER, data TEXT)',
    'noticecache': 'CREATE TABLE noticecache (group_id INTEGER, user_id INTEGER, data TEXT)',
    'webaccount': 'CREATE TABLE webaccount (account VARCHAR PRIMARY KEY, password VARCHAR)',
    'blackunit': 'CREATE TABLE blackunit (user_id INTEGER, unit INTEGER)',
    'playerunit': 'CREATE TABLE playerunit (user_id INTEGER, unit INTEGER)',
    'webnotificationevent': 'CREATE TABLE webnotificationevent (user_id INTEGER, '
                            'group_id INTEGER)',
    'clanbattlekpi': 'CREATE TABLE clanbattlekpi (group_id INTEGER, kpi TEXT)',
    'recorddao': 'CREATE TABLE recorddao (id INTEGER PRIMARY KEY, group_id INTEGER, '
                 'pcrid INTEGER)',
    'webnotificationsetting': 'CREATE TABLE webnotificationsetting (user_id INTEGER)',
    'clanbattlemember': 'CREATE TABLE clanbattlemember (group_id INTEGER, user_id INTEGER)',
    'refreshaccount': 'CREATE TABLE refreshaccount (account VARCHAR PRIMARY KEY, '
                      'password VARCHAR)',
}


def make_kanna_db(path):
    connection = sqlite3.connect(path)
    try:
        for statement in KANNA_SCHEMA.values():
            connection.execute(statement)
        connection.executemany(
            'INSERT INTO account (user_id) VALUES (?)',
            [(VUIN_A,), (VUIN_B,), (VUIN_MISSING_USER,)])
        connection.executemany(
            'INSERT INTO sldao (group_id, user_id) VALUES (?, ?)',
            [(VUIN_G, VUIN_A), (VUIN_G, VUIN_B)])
        connection.executemany(
            'INSERT INTO blackunit (user_id) VALUES (?)', [(VUIN_C,)])
        connection.execute(
            'INSERT INTO noticecache (group_id, user_id) VALUES (?, ?)',
            (VUIN_G, VUIN_A))
        connection.executemany(
            'INSERT INTO battleentrystate (group_id) VALUES (?)', [(VUIN_G,)])
        connection.executemany(
            'INSERT INTO recorddao (group_id) VALUES (?)',
            [(VUIN_G,), (VUIN_MISSING_GROUP,)])
        connection.execute(
            'INSERT INTO webnotificationevent (user_id, group_id) VALUES (?, ?)',
            (VUIN_A, VUIN_G))
        connection.commit()
    finally:
        connection.close()


def make_identity_db(path):
    store = IdentityStore(path)
    try:
        store.add_identity(OPENID_A, VUIN_A, source='gensokyo')
        store.add_identity(OPENID_B, VUIN_B, source='gensokyo')
        store.set_override(OPENID_C, VUIN_C, note='只 pin 未落身份行')
        store.add_identity(OPENID_G, VUIN_G, type=TYPE_GROUP, source='gensokyo')
        store.seed_group(OPENID_G)
        store.add_identity(OPENID_UNSEEDED_GROUP, VUIN_UNSEEDED_GROUP,
                           type=TYPE_GROUP, source='gensokyo')
    finally:
        store.close()


def make_clean_kanna_db(path):
    """命中率 100% 的 kanna fixture，用于只关心其它数据面的用例。"""
    make_kanna_db(path)
    connection = sqlite3.connect(path)
    try:
        connection.execute('DELETE FROM account WHERE user_id = ?',
                           (VUIN_MISSING_USER,))
        connection.execute('DELETE FROM recorddao WHERE group_id = ?',
                           (VUIN_MISSING_GROUP,))
        connection.commit()
    finally:
        connection.close()


def kanna_columns(report):
    return {(column['table'], column['column']): column
            for column in report['kanna']['key_columns']}


def test_kanna_identity_keys_hit_and_miss(tmp_path):
    kanna_db = tmp_path / 'data.db'
    identity_db = tmp_path / 'identity.sqlite3'
    make_kanna_db(kanna_db)
    make_identity_db(identity_db)

    from_script = _load_script()
    report = from_script.build_report(kanna_db=kanna_db, identity_db=identity_db)

    assert report['kanna']['tables'] == 17
    columns = kanna_columns(report)

    account = columns[('account', 'user_id')]
    assert account['sql_type'] == 'INTEGER'
    assert account['rows'] == 3
    assert account['distinct'] == 3
    assert account['hits'] == 2
    assert account['misses'] == 1
    assert account['missing_values'] == [VUIN_MISSING_USER]

    # 空表也要出现在报告里（ticket 点名的 clanbattlemember / arenasetting）。
    assert columns[('clanbattlemember', 'user_id')]['distinct'] == 0
    assert columns[('arenasetting', 'user_id')]['misses'] == 0

    # VARCHAR user_id 也按列名发现，但不参与数字比对。
    assert columns[('cookiecache', 'user_id')]['sql_type'] == 'VARCHAR'

    sldao_user = columns[('sldao', 'user_id')]
    assert (sldao_user['hits'], sldao_user['misses']) == (2, 0)
    sldao_group = columns[('sldao', 'group_id')]
    assert (sldao_group['hits'], sldao_group['misses']) == (1, 0)

    # 只存在于 overrides 的 pin 也算命中，但要给出告警。
    blackunit = columns[('blackunit', 'user_id')]
    assert (blackunit['hits'], blackunit['misses']) == (1, 0)
    assert any(w['reason'] == 'override-without-identity'
               and w['value'] == VUIN_C for w in report['warnings'])

    # recorddao 的未知群必须逐条列出。
    recorddao = columns[('recorddao', 'group_id')]
    assert recorddao['hits'] == 1
    assert recorddao['missing_values'] == [VUIN_MISSING_GROUP]

    # 没有身份键的表单独列出，不混进 key_columns。
    assert 'refreshaccount' in report['kanna']['tables_without_identity_keys']
    assert report['summary']['kanna_misses'] == 2
    assert report['summary']['ok'] is False


def _load_script():
    import importlib.util

    specification = importlib.util.spec_from_file_location('verify_data', SCRIPT)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def test_monitor_registry_bot_ids_are_compared_to_self_id(tmp_path):
    kanna_db = tmp_path / 'data.db'
    identity_db = tmp_path / 'identity.sqlite3'
    make_kanna_db(kanna_db)
    make_identity_db(identity_db)
    monitors = tmp_path / 'monitors.json'
    monitors.write_text(json.dumps({
        'version': 1,
        'monitors': [
            {'kind': 'clan', 'group_id': VUIN_G, 'bot_id': SELF_ID,
             'user_id': VUIN_A, 'loop_num': 1, 'started_at': 1,
             'heartbeat': 2, 'token': 'a'},
            {'kind': 'arena', 'group_id': VUIN_MISSING_GROUP, 'bot_id': 123456,
             'user_id': VUIN_B, 'loop_num': 2, 'started_at': 3,
             'heartbeat': 4, 'token': 'b'},
        ],
    }), encoding='utf-8')

    report = _load_script().build_report(
        kanna_db=kanna_db, identity_db=identity_db, monitors_path=monitors,
        self_id=SELF_ID)

    section = report['monitors']
    assert section['exists'] is True
    assert section['version'] == 1
    assert section['entries'] == 2
    assert section['bot_ids'] == {str(SELF_ID): 1, '123456': 1}
    assert section['mismatched'] == [
        {'kind': 'arena', 'group_id': VUIN_MISSING_GROUP, 'bot_id': 123456,
         'user_id': VUIN_B}]
    assert section['verdict'] == 'mismatch'
    assert report['summary']['monitor_mismatches'] == 1
    assert report['summary']['ok'] is False


def test_monitor_registry_empty_and_missing_are_not_failures(tmp_path):
    kanna_db = tmp_path / 'data.db'
    identity_db = tmp_path / 'identity.sqlite3'
    make_clean_kanna_db(kanna_db)
    make_identity_db(identity_db)

    script = _load_script()
    empty = tmp_path / 'empty.json'
    empty.write_text('{"version": 1, "monitors": []}', encoding='utf-8')
    report = script.build_report(
        kanna_db=kanna_db, identity_db=identity_db, monitors_path=empty)
    assert report['monitors']['verdict'] == 'empty'
    assert report['monitors']['entries'] == 0
    assert report['summary']['ok'] is True

    report = script.build_report(
        kanna_db=kanna_db, identity_db=identity_db,
        monitors_path=tmp_path / 'nope.json')
    assert report['monitors']['exists'] is False
    assert report['monitors']['verdict'] == 'missing'
    assert report['summary']['ok'] is True


def make_clan_index(path, *, with_identity_column=False):
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            'CREATE TABLE clan_meta (key TEXT, value TEXT)')
        connection.execute(
            'CREATE TABLE clan_rank (battle_id TEXT, battle_name TEXT, '
            'ranking_time TEXT, rank INTEGER, clan_name TEXT, '
            'leader_name TEXT, damage INTEGER)')
        connection.execute("INSERT INTO clan_meta VALUES ('version', '1')")
        if with_identity_column:
            connection.execute('CREATE TABLE old_mapping (user_id INTEGER)')
            connection.execute('INSERT INTO old_mapping VALUES (123456789)')
        connection.commit()
    finally:
        connection.close()


def test_pcr_query_reports_tables_and_has_no_identity_keys(tmp_path):
    kanna_db = tmp_path / 'data.db'
    identity_db = tmp_path / 'identity.sqlite3'
    pcr_db = tmp_path / 'clan_index.db'
    make_clean_kanna_db(kanna_db)
    make_identity_db(identity_db)
    make_clan_index(pcr_db)

    report = _load_script().build_report(
        kanna_db=kanna_db, identity_db=identity_db, pcr_db=pcr_db)

    section = report['pcr_query']
    assert section['exists'] is True
    assert [table['name'] for table in section['tables']] == ['clan_meta', 'clan_rank']
    assert section['identity_columns'] == []
    assert section['verdict'] == 'ok'
    assert report['summary']['pcr_identity_columns'] == 0
    assert report['summary']['ok'] is True


def test_pcr_query_flags_unexpected_identity_columns(tmp_path):
    kanna_db = tmp_path / 'data.db'
    identity_db = tmp_path / 'identity.sqlite3'
    pcr_db = tmp_path / 'clan_index.db'
    make_clean_kanna_db(kanna_db)
    make_identity_db(identity_db)
    make_clan_index(pcr_db, with_identity_column=True)

    report = _load_script().build_report(
        kanna_db=kanna_db, identity_db=identity_db, pcr_db=pcr_db)

    assert report['pcr_query']['identity_columns'] == [
        {'table': 'old_mapping', 'column': 'user_id'}]
    assert report['pcr_query']['verdict'] == 'identity-keys-present'
    assert report['summary']['ok'] is False


def test_service_config_lists_files_to_rebuild(tmp_path):
    kanna_db = tmp_path / 'data.db'
    identity_db = tmp_path / 'identity.sqlite3'
    make_clean_kanna_db(kanna_db)
    make_identity_db(identity_db)
    service_config = tmp_path / 'service_config'
    service_config.mkdir()

    script = _load_script()
    empty = script.build_report(
        kanna_db=kanna_db, identity_db=identity_db,
        service_config_dir=service_config)
    assert empty['service_config']['exists'] is True
    assert empty['service_config']['entries'] == 0
    assert empty['service_config']['verdict'] == 'empty'
    assert empty['summary']['ok'] is True

    (service_config / 'pcrclanbattle.json').write_text('{}', encoding='utf-8')
    (service_config / 'priconne.json').write_text('{}', encoding='utf-8')
    configured = script.build_report(
        kanna_db=kanna_db, identity_db=identity_db,
        service_config_dir=service_config)
    assert configured['service_config']['files'] == [
        'pcrclanbattle.json', 'priconne.json']
    assert configured['service_config']['verdict'] == 'configured'


def build_fixture_report(tmp_path, **overrides):
    kanna_db = tmp_path / 'data.db'
    identity_db = tmp_path / 'identity.sqlite3'
    make_kanna_db(kanna_db)
    make_identity_db(identity_db)
    monitors = tmp_path / 'monitors.json'
    monitors.write_text('{"version": 1, "monitors": []}', encoding='utf-8')
    pcr_db = tmp_path / 'clan_index.db'
    make_clan_index(pcr_db)
    service_config = tmp_path / 'service_config'
    service_config.mkdir(exist_ok=True)
    arguments = dict(
        kanna_db=kanna_db, identity_db=identity_db, monitors_path=monitors,
        pcr_db=pcr_db, service_config_dir=service_config)
    arguments.update(overrides)
    return _load_script().build_report(**arguments)


def test_markdown_report_is_human_readable_and_deterministic(tmp_path):
    script = _load_script()
    report = build_fixture_report(tmp_path)

    markdown = script.format_markdown(report)

    assert markdown.startswith('# 数据面核对报告')
    assert '| account | user_id | INTEGER | 3 | 3 | 2 | 1 |' in markdown
    assert '| clanbattlemember | user_id | INTEGER | 0 | 0 | 0 | 0 |' in markdown
    assert '## monitor_registry' in markdown
    assert '## pcr_query' in markdown
    assert '## service_config' in markdown
    assert '999999999' in markdown
    assert '400000004' in markdown
    assert '无身份键的表' in markdown
    assert markdown == script.format_markdown(report)
    assert '2026-' not in markdown  # 报告不带时间戳，便于直接 diff


def test_markdown_reports_clean_run_as_pass(tmp_path):
    kanna_db = tmp_path / 'data.db'
    identity_db = tmp_path / 'identity.sqlite3'
    make_clean_kanna_db(kanna_db)
    make_identity_db(identity_db)
    script = _load_script()
    report = script.build_report(kanna_db=kanna_db, identity_db=identity_db)
    markdown = script.format_markdown(report)
    assert 'PASS' in markdown
    assert '未命中清单' in markdown


def run_cli(*args, env=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *[str(arg) for arg in args]],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, **(env or {})},
    )


def cli_fixture(tmp_path):
    kanna_db = tmp_path / 'data.db'
    identity_db = tmp_path / 'identity.sqlite3'
    make_kanna_db(kanna_db)
    make_identity_db(identity_db)
    return kanna_db, identity_db


def test_cli_json_is_sorted_and_reports_failure(tmp_path):
    kanna_db, identity_db = cli_fixture(tmp_path)
    result = run_cli('--kanna-db', kanna_db, '--identity-db', identity_db,
                     '--monitors', tmp_path / 'monitors.json',
                     '--pcr-db', tmp_path / 'missing.db',
                     '--service-config-dir', tmp_path / 'missing-dir',
                     '--json')
    assert result.returncode == 1, result.stderr
    payload = json.loads(result.stdout)
    assert payload['summary']['ok'] is False
    assert payload['summary']['kanna_misses'] == 2
    assert payload['monitors']['verdict'] == 'missing'
    # sort_keys 保证切流前后可以逐行 diff。
    assert result.stdout == json.dumps(
        payload, ensure_ascii=False, indent=2, sort_keys=True) + '\n'


def test_cli_out_writes_markdown_and_leaves_identity_db_untouched(tmp_path):
    kanna_db, identity_db = cli_fixture(tmp_path)
    before = hashlib.sha256(identity_db.read_bytes()).hexdigest()
    out = tmp_path / 'report.md'
    result = run_cli('--kanna-db', kanna_db, '--identity-db', identity_db,
                     '--monitors', tmp_path / 'monitors.json',
                     '--pcr-db', tmp_path / 'missing.db',
                     '--service-config-dir', tmp_path / 'missing-dir',
                     '--out', out)
    assert result.returncode == 1, result.stderr
    assert out.read_text(encoding='utf-8').startswith('# 数据面核对报告')
    assert hashlib.sha256(identity_db.read_bytes()).hexdigest() == before


def test_cli_returns_zero_when_everything_matches(tmp_path):
    kanna_db = tmp_path / 'data.db'
    identity_db = tmp_path / 'identity.sqlite3'
    make_clean_kanna_db(kanna_db)
    make_identity_db(identity_db)
    monitors = tmp_path / 'monitors.json'
    monitors.write_text('{"version": 1, "monitors": []}', encoding='utf-8')
    result = run_cli('--kanna-db', kanna_db, '--identity-db', identity_db,
                     '--monitors', monitors,
                     '--pcr-db', tmp_path / 'missing.db',
                     '--service-config-dir', tmp_path / 'missing-dir',
                     '--json')
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['summary']['ok'] is True


def test_cli_missing_inputs_are_clean_errors(tmp_path):
    kanna_db, identity_db = cli_fixture(tmp_path)
    missing_kanna = run_cli('--kanna-db', tmp_path / 'nope.db',
                            '--identity-db', identity_db)
    assert missing_kanna.returncode == 2
    assert '错误' in missing_kanna.stderr

    missing_identity = run_cli('--kanna-db', kanna_db,
                               '--identity-db', tmp_path / 'nope.sqlite3')
    assert missing_identity.returncode == 2
    assert 'import_idmap.py' in missing_identity.stderr


def test_cli_defaults_monitors_to_kanna_data_dir(tmp_path):
    kanna_db, identity_db = cli_fixture(tmp_path)
    monitors = tmp_path / 'monitors.json'
    monitors.write_text(json.dumps({'version': 1, 'monitors': [
        {'kind': 'clan', 'group_id': VUIN_G, 'bot_id': 123,
         'user_id': VUIN_A}]}), encoding='utf-8')
    result = run_cli('--kanna-db', kanna_db, '--identity-db', identity_db,
                     '--json')
    assert result.returncode == 1, result.stderr
    payload = json.loads(result.stdout)
    assert payload['monitors']['path'].endswith('monitors.json')
    assert payload['monitors']['bot_ids'] == {'123': 1}


def test_non_numeric_user_id_is_listed_not_counted_as_miss(tmp_path):
    kanna_db = tmp_path / 'data.db'
    identity_db = tmp_path / 'identity.sqlite3'
    make_clean_kanna_db(kanna_db)
    make_identity_db(identity_db)
    connection = sqlite3.connect(kanna_db)
    try:
        connection.execute("INSERT INTO cookiecache (user_id) VALUES ('cookie-token')")
        connection.commit()
    finally:
        connection.close()

    report = _load_script().build_report(kanna_db=kanna_db, identity_db=identity_db)
    cookiecache = kanna_columns(report)[('cookiecache', 'user_id')]
    assert cookiecache['non_numeric_values'] == ['cookie-token']
    assert cookiecache['misses'] == 0
    assert report['summary']['kanna_misses'] == 0


def test_invalid_monitors_json_fails_the_run(tmp_path):
    kanna_db = tmp_path / 'data.db'
    identity_db = tmp_path / 'identity.sqlite3'
    make_clean_kanna_db(kanna_db)
    make_identity_db(identity_db)
    monitors = tmp_path / 'monitors.json'
    monitors.write_text('{not json', encoding='utf-8')

    report = _load_script().build_report(
        kanna_db=kanna_db, identity_db=identity_db, monitors_path=monitors,
        self_id=SELF_ID)
    assert report['monitors']['verdict'] == 'invalid'
    assert report['summary']['ok'] is False
