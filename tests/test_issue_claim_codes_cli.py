"""`issue_claim_codes.py` 的端到端测试：只在临时库里发码，不碰真实身份库。"""

import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / 'scripts' / 'nb2' / 'issue_claim_codes.py'
sys.path.insert(0, str(REPO_ROOT))

from hoshino.identity import IdentityStore  # noqa: E402


def run_cli(*args, env=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *[str(arg) for arg in args]],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, **(env or {})},
    )


def query(db_path, sql, params=()):
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(sql, params).fetchall()
    finally:
        connection.close()


def make_store(db_path):
    store = IdentityStore(db_path)
    store.close()


def test_issues_codes_for_a_batch_with_default_seven_day_ttl(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_store(db)

    result = run_cli('--db', db, OWNER_TEST_VUIN, BLACKLIST_QQ)

    assert result.returncode == 0, result.stderr
    assert 'OWNER_TEST_VUIN' in result.stdout
    assert 'BLACKLIST_QQ' in result.stdout
    rows = query(db, 'SELECT * FROM claim_codes ORDER BY target_vuin')
    assert [row['target_vuin'] for row in rows] == [OWNER_TEST_VUIN, BLACKLIST_QQ]
    for row in rows:
        expires = datetime.fromisoformat(row['expires_at'])
        created = datetime.fromisoformat(row['created_at'])
        assert expires - created == timedelta(days=7)
        assert row['used_at'] is None
        assert len(row['code']) == 12


def test_printed_codes_are_human_readable_and_match_the_database(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_store(db)

    result = run_cli('--db', db, OWNER_TEST_VUIN)
    assert result.returncode == 0, result.stderr

    code = query(db, 'SELECT code FROM claim_codes')[0]['code']
    assert len(code) == 12
    assert code.isalnum()
    assert code.upper() == code
    pretty = '-'.join(code[i:i + 4] for i in range(0, len(code), 4))
    assert pretty in result.stdout, result.stdout


def test_ttl_days_is_configurable(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_store(db)

    result = run_cli('--db', db, '--ttl-days', 1, OWNER_TEST_VUIN)
    assert result.returncode == 0, result.stderr
    row = query(db, 'SELECT created_at, expires_at FROM claim_codes')[0]
    assert (datetime.fromisoformat(row['expires_at'])
            - datetime.fromisoformat(row['created_at'])) == timedelta(days=1)


def test_codes_differ_between_runs(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_store(db)

    first = run_cli('--db', db, OWNER_TEST_VUIN)
    second = run_cli('--db', db, OWNER_TEST_VUIN)
    assert first.returncode == 0 and second.returncode == 0
    codes = [row['code'] for row in query(db, 'SELECT code FROM claim_codes')]
    assert len(codes) == 2 and len(set(codes)) == 2


def test_out_writes_a_tsv_for_the_operator(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    out = tmp_path / 'codes.tsv'
    make_store(db)

    result = run_cli('--db', db, '--out', out, OWNER_TEST_VUIN, BLACKLIST_QQ)
    assert result.returncode == 0, result.stderr
    lines = out.read_text(encoding='utf-8').splitlines()
    assert lines[0].split('\t') == ['vuin', 'code', 'expires_at']
    assert len(lines) == 3
    assert lines[1].split('\t')[0] == 'OWNER_TEST_VUIN'
    assert lines[2].split('\t')[0] == 'BLACKLIST_QQ'
    assert any('已写入' in line for line in result.stdout.splitlines())


def test_vuins_can_come_from_a_file(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    source = tmp_path / 'vuins.txt'
    make_store(db)
    source.write_text('# 待发码的超管\nOWNER_TEST_VUIN\nBLACKLIST_QQ\n', encoding='utf-8')

    result = run_cli('--db', db, '--file', source)
    assert result.returncode == 0, result.stderr
    assert query(db, 'SELECT COUNT(*) AS n FROM claim_codes')[0]['n'] == 2


def test_refuses_a_target_that_already_has_an_identity(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    store = IdentityStore(db)
    store.add_identity('PINNED_OPENID', OWNER_TEST_VUIN,
                       type='group_private', source='gensokyo')
    store.close()

    result = run_cli('--db', db, OWNER_TEST_VUIN)

    assert result.returncode == 1
    assert '已有身份' in result.stderr
    assert query(db, 'SELECT COUNT(*) AS n FROM claim_codes')[0]['n'] == 0


def test_missing_identity_database_is_a_clean_error(tmp_path):
    db = tmp_path / 'nope.sqlite3'

    result = run_cli('--db', db, OWNER_TEST_VUIN)

    assert result.returncode == 1
    assert '身份库' in result.stderr
    assert not db.exists()


def test_invalid_target_is_rejected(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_store(db)

    result = run_cli('--db', db, 'abc')
    assert result.returncode == 1
    assert 'vuin' in result.stderr
