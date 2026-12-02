"""review 修复：``hoshino.init()`` 启动时自检身份解析器（``HOSHINO_IDMAP_DB``）。

身份解析器原本是懒加载的：没设置 ``HOSHINO_IDMAP_DB`` 时，进程能正常启动，
直到第一条群消息才抛 RuntimeError，现场表现为“bot 在线但所有群命令无响应”。
init 现在在非 ``HOSHINO_INIT_ONLY=1`` 时立刻校验，配置错误直接启动失败。
"""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

INIT_CODE = (
    'import hoshino\n'
    "hoshino.init(driver='~httpx+~websockets')\n"
    "print('INIT_OK')\n"
)


def run_init(env, cwd):
    env = {**env, 'PYTHONPATH': str(REPO_ROOT)}
    return subprocess.run(
        [sys.executable, '-c', INIT_CODE],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def base_env():
    env = {
        key: value for key, value in os.environ.items()
        if key not in ('HOSHINO_IDMAP_DB', 'HOSHINO_INIT_ONLY', 'HOSHINO_SELF_ID')
    }
    env['HOSHINO_DRIVER'] = '~httpx+~websockets'
    return env


def make_identity_db(tmp_path):
    from hoshino.identity import IdentityStore

    db = tmp_path / 'nb2-identity.sqlite3'
    IdentityStore(db)
    return db


def test_init_without_idmap_db_fails_before_serving(tmp_path):
    result = run_init(base_env(), tmp_path)
    output = result.stdout + result.stderr

    assert result.returncode != 0, output
    assert 'HOSHINO_IDMAP_DB' in output, output
    assert '身份解析器' in output, output
    assert 'INIT_OK' not in result.stdout


def test_init_with_missing_idmap_file_fails(tmp_path):
    env = base_env()
    env['HOSHINO_IDMAP_DB'] = str(tmp_path / 'not-imported.sqlite3')

    result = run_init(env, tmp_path)
    output = result.stdout + result.stderr

    assert result.returncode != 0, output
    assert 'HOSHINO_IDMAP_DB' in output, output
    assert '不存在' in output, output


def test_init_with_valid_idmap_db_passes(tmp_path):
    env = base_env()
    env['HOSHINO_IDMAP_DB'] = str(make_identity_db(tmp_path))

    result = run_init(env, tmp_path)
    output = result.stdout + result.stderr

    assert result.returncode == 0, output
    assert 'INIT_OK' in result.stdout


def test_init_only_skips_identity_self_check(tmp_path):
    env = base_env()
    env['HOSHINO_INIT_ONLY'] = '1'
    # 没有 HOSHINO_IDMAP_DB，但离线冒烟模式不要求身份库。
    result = run_init(env, tmp_path)
    output = result.stdout + result.stderr

    assert result.returncode == 0, output
    assert 'INIT_OK' in result.stdout

def test_init_reads_idmap_db_from_dotenv(tmp_path):
    """`.env` 里的 HOSHINO_IDMAP_DB 必须生效（nb2 不会把它写进 os.environ）。"""
    db = make_identity_db(tmp_path)
    (tmp_path / '.env').write_text(f'HOSHINO_IDMAP_DB={db}\n', encoding='utf-8')

    result = run_init(base_env(), tmp_path)
    output = result.stdout + result.stderr

    assert result.returncode == 0, output
    assert 'INIT_OK' in result.stdout
