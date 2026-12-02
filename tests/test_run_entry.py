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
    # 本机有实例配置时会加载本地模块；缺图片资源等软错误允许留 traceback。
    if not (repo_root / 'hoshino' / 'config' / '__bot__.py').exists():
        assert 'Traceback' not in output


def test_run_py_sanitizes_bracketed_no_proxy(repo_root, child_env, tmp_path):
    """NO_PROXY 里的 `[::1]` 会让 httpx 抛 InvalidURL；run.py 必须在导入插件前清掉。"""
    bracketed = 'localhost,127.0.0.1,[::1]'
    result = subprocess.run(
        [sys.executable, '-c', (
            'import run, os\n'
            'import httpx\n'
            'httpx.Client()\n'
            "print('NO_PROXY=' + os.environ['NO_PROXY'])\n"
            "print('no_proxy=' + os.environ['no_proxy'])\n"
        )],
        cwd=str(repo_root),
        env={
            **child_env,
            'HOSHINO_INIT_ONLY': '1',
            'HOME': str(tmp_path),
            'NO_PROXY': bracketed,
            'no_proxy': bracketed,
        },
        capture_output=True,
        text=True,
        timeout=120,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert 'InvalidURL' not in output
    assert 'NO_PROXY=localhost,127.0.0.1' in output
    assert 'no_proxy=localhost,127.0.0.1' in output


def test_sanitize_no_proxy_merges_case_and_drops_bracketed_entries():
    import run

    env = {'NO_PROXY': 'localhost, [::1],127.0.0.1',
           'no_proxy': 'localhost,[fe80::1]'}
    run.sanitize_no_proxy(env)
    assert env['NO_PROXY'] == 'localhost,127.0.0.1'
    assert env['no_proxy'] == 'localhost,127.0.0.1'

    only_bracketed = {'NO_PROXY': '[::1]'}
    run.sanitize_no_proxy(only_bracketed)
    assert 'NO_PROXY' not in only_bracketed
    assert 'no_proxy' not in only_bracketed
