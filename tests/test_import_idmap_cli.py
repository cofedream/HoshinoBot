"""CLI 端到端测试：只跑合成 fixture，不碰真实库。"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / 'scripts' / 'nb2' / 'import_idmap.py'
FIXTURE = Path(__file__).parent / 'fixtures' / 'idmap-synthetic.bolt'
# fixture 自带的 pin：C0FFEE… 的算法值 674819404 锚定到 777777777。
PIN = 'C0FFEE00C0FFEE00C0FFEE00C0FFEE00=777777777'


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
    try:
        return connection.execute(sql, params).fetchall()
    finally:
        connection.close()


def test_dry_run_prints_ticket_counts_and_writes_nothing(tmp_path):
    target = tmp_path / 'identity.sqlite3'
    result = run_cli('--db', FIXTURE, '--target', target, '--dry-run', '--override', PIN)
    assert result.returncode == 0, result.stderr
    assert '将导入 9 条、丢弃 2 条、override 1 条' in result.stdout
    assert '群注册表种子 1 条' in result.stdout
    assert 'dry-run' in result.stdout
    assert not target.exists()


def test_default_mode_is_dry_run(tmp_path):
    target = tmp_path / 'identity.sqlite3'
    result = run_cli('--db', FIXTURE, '--target', target, '--override', PIN)
    assert result.returncode == 0, result.stderr
    assert '将导入 9 条、丢弃 2 条、override 1 条' in result.stdout
    assert not target.exists()


def test_apply_writes_identities_overrides_and_group_seed(tmp_path):
    target = tmp_path / 'identity.sqlite3'
    result = run_cli('--db', FIXTURE, '--target', target, '--apply', '--override', PIN)
    assert result.returncode == 0, result.stderr
    assert '新增 9' in result.stdout
    assert 'override 2 条' in result.stdout
    assert '群注册表 +1' in result.stdout

    assert query(target, 'SELECT COUNT(*) FROM identities')[0][0] == 9
    assert query(target, 'SELECT COUNT(*) FROM overrides')[0][0] == 2
    assert query(target, 'SELECT openid FROM group_registry')[0][0] == (
        'DEADBEEFDEADBEEFDEADBEEFDEADBEEF')
    assert query(target, "SELECT openid FROM identities WHERE vuin = 666000111") == []
    assert query(target, 'SELECT openid FROM identities WHERE vuin = 777777777')[0][0] == (
        'C0FFEE00C0FFEE00C0FFEE00C0FFEE00')

    again = run_cli('--db', FIXTURE, '--target', target, '--apply', '--override', PIN)
    assert again.returncode == 0, again.stderr
    assert '新增 0' in again.stdout
    assert '已存在 9' in again.stdout
    assert '重复执行是幂等的' in again.stdout


def test_out_writes_go_dump_shaped_tsv(tmp_path):
    out = tmp_path / 'ids.tsv'
    target = tmp_path / 'identity.sqlite3'
    result = run_cli('--db', FIXTURE, '--target', target, '--out', out, '--dry-run')
    assert result.returncode == 0, result.stderr
    lines = out.read_text(encoding='utf-8').splitlines()
    assert len(lines) == 22
    assert '11111111111111111111111111111111\tI:180285901' in lines
    assert 'row-35327958\tS:00000000000000000000000000000003' in lines
    assert lines == sorted(lines)
    assert not target.exists()


def test_missing_source_is_a_clean_error(tmp_path):
    target = tmp_path / 'identity.sqlite3'
    result = run_cli('--db', tmp_path / 'nope.db', '--target', target, '--dry-run')
    assert result.returncode == 1
    assert '错误' in result.stderr
    assert not target.exists()


def test_source_and_target_can_come_from_environment(tmp_path):
    target = tmp_path / 'identity.sqlite3'
    env = {'HOSHINO_IDMAP_SOURCE': str(FIXTURE), 'HOSHINO_IDMAP_DB': str(target)}
    result = run_cli('--dry-run', env=env)
    assert result.returncode == 0, result.stderr
    assert '将导入 9 条、丢弃 2 条、override 0 条' in result.stdout
    assert not target.exists()


def test_apply_picks_up_overrides_already_in_target(tmp_path):
    target = tmp_path / 'identity.sqlite3'
    first = run_cli('--db', FIXTURE, '--target', target, '--apply', '--override', PIN)
    assert first.returncode == 0, first.stderr

    connection = sqlite3.connect(target)
    try:
        connection.execute(
            "INSERT INTO overrides (openid, vuin, note) VALUES (?, ?, 'ticket 11')",
            ('ABCDEF0123456789ABCDEF0123456789', 123456789))
        connection.commit()
    finally:
        connection.close()

    dry = run_cli('--db', FIXTURE, '--target', target, '--dry-run')
    assert dry.returncode == 0, dry.stderr
    assert 'override 1 条' in dry.stdout  # 快照里命中 override 的仍只有 1 条
