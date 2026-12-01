"""pytest 公共夹具。

测试不得联网：nb2 用 `~httpx+~websockets` 驱动初始化（adapter-qq 1.7.4 要求
HTTPClient + WebSocketClient；`~none` 会被 adapter 拒绝）。两个 driver 只建
client，不发起连接。需要环境隔离的用例走子进程。
`.env` 只在主 checkout 本地存在，测试既不读取也不要求它。
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

# 在导入任何测试模块 / hoshino 之前清掉外部注入的 self_id，保证默认值用例可重复。
os.environ.pop('HOSHINO_SELF_ID', None)
os.environ.pop('HOSHINO_INIT_ONLY', None)


@pytest.fixture(scope='session')
def repo_root():
    return REPO_ROOT


@pytest.fixture(scope='session', autouse=True)
def identity_db_env(tmp_path_factory):
    """给 ``hoshino.init()`` 的启动自检准备一个可用身份库。

    review 修复后 init 在非 ``HOSHINO_INIT_ONLY=1`` 时启动即要求
    ``HOSHINO_IDMAP_DB`` 可解析；不关心身份库的接线用例不应各自造库。
    需要验证"缺失即失败"的用例显式删掉该环境变量（见 test_init_identity_gate）。
    """
    from hoshino.identity import IdentityStore

    db = tmp_path_factory.mktemp('identity') / 'nb2-identity.sqlite3'
    IdentityStore(db)

    previous = os.environ.get('HOSHINO_IDMAP_DB')
    os.environ['HOSHINO_IDMAP_DB'] = str(db)
    yield db
    if previous is None:
        os.environ.pop('HOSHINO_IDMAP_DB', None)
    else:
        os.environ['HOSHINO_IDMAP_DB'] = previous


@pytest.fixture
def child_env():
    """子进程基线环境：无 self_id，固定离线驱动。"""
    env = os.environ.copy()
    env.pop('HOSHINO_SELF_ID', None)
    env.pop('HOSHINO_INIT_ONLY', None)
    env['HOSHINO_DRIVER'] = '~httpx+~websockets'
    return env


@pytest.fixture
def run_python(child_env):
    def _run(code, *, cwd=REPO_ROOT, env=None):
        return subprocess.run(
            [sys.executable, '-c', code],
            cwd=str(cwd),
            env={**child_env, **(env or {})},
            capture_output=True,
            text=True,
            timeout=120,
        )

    return _run


@pytest.fixture(scope='session')
def hoshino_module():
    import hoshino

    return hoshino


@pytest.fixture(scope='session')
def hoshino_config():
    import hoshino.config

    return hoshino.config
