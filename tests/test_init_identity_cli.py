"""初始化空身份库 CLI 的端到端测试：只碰 tmp 路径，不读真实生产库。"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / 'scripts' / 'nb2' / 'init_identity.py'
EXPECTED_TABLES = {'identities', 'overrides', 'group_registry', 'claim_codes'}


def run_cli(*args, env=None):
    child = os.environ.copy()
    child.update(env or {})
    return subprocess.run(
        [sys.executable, str(SCRIPT), *[str(arg) for arg in args]],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        env=child,
    )


def table_names(db_path):
    connection = sqlite3.connect(db_path)
    try:
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    finally:
        connection.close()
    return {row[0] for row in rows}


def test_creates_empty_store_and_prints_next_steps(tmp_path):
    target = tmp_path / 'nested' / 'identity.sqlite3'
    result = run_cli('--db', target)
    assert result.returncode == 0, result.stderr
    assert target.is_file()
    assert EXPECTED_TABLES <= table_names(target)
    assert '已创建空身份库' in result.stdout
    assert f'HOSHINO_IDMAP_DB={target}' in result.stdout
    assert 'SUPERUSERS' in result.stdout


def test_refuses_to_overwrite_existing_file(tmp_path):
    target = tmp_path / 'identity.sqlite3'
    target.write_bytes(b'existing')
    result = run_cli('--db', target)
    assert result.returncode == 1
    assert '已存在' in result.stderr
    assert target.read_bytes() == b'existing'


def test_reads_hoshino_idmap_db_from_env(tmp_path):
    target = tmp_path / 'from-env.sqlite3'
    result = run_cli(env={'HOSHINO_IDMAP_DB': str(target)})
    assert result.returncode == 0, result.stderr
    assert target.is_file()
    assert EXPECTED_TABLES <= table_names(target)


def test_explicit_db_wins_over_env(tmp_path):
    env_target = tmp_path / 'env.sqlite3'
    explicit = tmp_path / 'explicit.sqlite3'
    result = run_cli('--db', explicit,
                     env={'HOSHINO_IDMAP_DB': str(env_target)})
    assert result.returncode == 0, result.stderr
    assert explicit.is_file()
    assert not env_target.exists()
