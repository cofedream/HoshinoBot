"""入口：`run.py` 在离线驱动下完成初始化后退出。"""

import subprocess
import sys


def test_run_py_completes_initialization_offline(repo_root, child_env, tmp_path):
    result = subprocess.run(
        [sys.executable, 'run.py'],
        cwd=str(repo_root),
        env={
            **child_env,
            'HOSHINO_INIT_ONLY': '1',
            'HOME': str(tmp_path),  # 不碰真实 ~/.hoshino
        },
        capture_output=True,
        text=True,
        timeout=120,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert 'NoneBot is initializing' in output
    assert 'Traceback' not in output
