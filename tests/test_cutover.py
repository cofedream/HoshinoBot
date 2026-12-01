"""切流工具（ticket 18）：预检、清单、沙箱演练。

只跑离线检查与临时目录演练，不碰真实 `~/.hoshino`、不碰生产 checkout、
不创建 git tag。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / 'scripts' / 'nb2' / 'cutover.py'
FIXTURE = Path(__file__).parent / 'fixtures' / 'idmap-synthetic.bolt'


def run_cutover(*args, env=None, timeout=180):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *[str(arg) for arg in args]],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, **(env or {})},
    )


def make_checkout(tmp_path, *, app_id='1906062656', self_id='4011264549',
                  sandbox='false', secret='TOP-SECRET'):
    """造一个“主 checkout”形状的目录：带未跟踪软链/目录、venv、生产 .env。"""
    root = tmp_path / 'HoshinoBot'
    modules = root / 'hoshino' / 'modules'
    kanna = modules / 'kanna_connection_redive_2'
    (kanna / 'resource' / 'data' / 'temp').mkdir(parents=True)
    (kanna / 'jjckiller').mkdir()
    (kanna / 'resource' / 'data' / 'data.db').write_bytes(b'')
    (modules / 'pcr-query').mkdir(parents=True)
    (modules / 'pcr-query' / '__init__.py').write_text('')
    (modules / 'convert2img').mkdir(parents=True)
    (modules / 'convert2img' / 'convert2img.py').write_text('')
    (modules / 'multicq_send').mkdir(parents=True)
    (modules / 'multicq_send' / '__init__.py').write_text('')
    (root / 'hoshino' / 'config').mkdir(parents=True)
    (root / 'hoshino' / 'config' / '__init__.py').write_text('')

    (root / '.venv' / 'bin').mkdir(parents=True)
    # 用包装脚本而不是软链：软链会让 venv 的 pyvenv.cfg 解析失败、导入不到包。
    # 测试机没有 nb1 的 aiocqhttp，用 stub 目录冒充旧栈依赖。
    stubs = tmp_path / 'old-venv-stubs'
    (stubs / 'aiocqhttp').mkdir(parents=True)
    (stubs / 'aiocqhttp' / '__init__.py').write_text('')
    old_python = root / '.venv' / 'bin' / 'python'
    old_python.write_text(
        f'#!/bin/sh\nPYTHONPATH="{stubs}${{PYTHONPATH:+:$PYTHONPATH}}" '
        f'exec {sys.executable} "$@"\n',
        encoding='utf-8',
    )
    old_python.chmod(0o755)

    (root / '.env').write_text(
        '# 本地配置\n'
        'DRIVER=~httpx+~websockets\n'
        f"QQ_BOTS='[{{\"id\":\"{app_id}\",\"secret\":\"{secret}\"}}]'\n"
        f'HOSHINO_SELF_ID={self_id}\n'
        'HOSHINO_IDMAP_DB=~/.hoshino/nb2-identity.sqlite3\n'
        f'QQ_IS_SANDBOX={sandbox}\n',
        encoding='utf-8',
    )

    (root / 'run.py').write_text(
        (REPO_ROOT / 'run.py').read_text(encoding='utf-8'), encoding='utf-8')

    subprocess.run(['git', 'init', '-q', '-b', 'feat/nb2-migration', str(root)],
                   check=True, capture_output=True, text=True)
    for key, value in (('user.email', 'cutover@example.invalid'),
                       ('user.name', 'cutover rehearsal')):
        subprocess.run(['git', '-C', str(root), 'config', key, value], check=True)
    subprocess.run(['git', '-C', str(root), 'add', '-A'], check=True)
    subprocess.run(['git', '-C', str(root), 'commit', '-q', '-m', 'fixture'],
                   check=True, capture_output=True, text=True)
    return root


def check_args(root, tmp_path):
    home = tmp_path / 'home'
    (home / '.hoshino').mkdir(parents=True, exist_ok=True)
    return [
        '--check',
        '--root', root,
        '--venv-python', sys.executable,
        '--old-venv', root / '.venv' / 'bin' / 'python',
        '--idmap-source', FIXTURE,
        '--identity-db', home / '.hoshino' / 'nb2-identity.sqlite3',
    ], {'HOME': str(home)}


def test_check_reports_missing_prerequisites(tmp_path):
    root = tmp_path / 'empty-checkout'
    root.mkdir()
    home = tmp_path / 'home'
    home.mkdir()
    env = {'HOME': str(home)}
    args = [
        '--check', '--root', root,
        '--venv-python', tmp_path / 'missing' / 'python',
        '--old-venv', root / '.venv' / 'bin' / 'python',
        '--idmap-source', tmp_path / 'missing-idmap.db',
        '--identity-db', home / '.hoshino' / 'nb2-identity.sqlite3',
    ]
    result = run_cutover(*args, env=env)
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert '预检失败' in output
    for check_id in ('P01', 'P02', 'P04', 'P05', 'P06', 'P07', 'P08', 'P09', 'P12'):
        assert f'[FAIL] {check_id}' in output, output
    assert '处置：' in output


def test_check_passes_on_complete_main_checkout(tmp_path):
    root = make_checkout(tmp_path)
    args, env = check_args(root, tmp_path)
    result = run_cutover(*args, env=env)
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert '预检通过' in output
    assert '[FAIL]' not in output
    assert '[PASS] P08' in output
    assert 'TOP-SECRET' not in output


def test_check_fails_when_env_still_uses_test_application(tmp_path):
    root = make_checkout(tmp_path, app_id='1905723448', self_id='1905723448',
                         sandbox='true')
    args, env = check_args(root, tmp_path)
    result = run_cutover(*args, env=env)
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert '[FAIL] P08' in output
    assert '1906062656' in output
    assert 'TOP-SECRET' not in output


def load_cutover_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location('cutover_under_test', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass 需要能从 sys.modules 找到模块
    spec.loader.exec_module(module)
    return module


def test_list_has_verify_and_failure_handling_for_every_step():
    module = load_cutover_module()
    steps = module.STEPS
    assert len(steps) >= 12
    for step in steps:
        assert isinstance(step.run, tuple) and step.run, step.id
        assert isinstance(step.verify, tuple) and step.verify, step.id
        assert step.on_failure, step.id
    phases = {step.phase for step in steps}
    assert {'预检', '冻结', '导入', '切流', '冒烟', '观察', '回滚'} <= phases

    text = module.render_checklist()
    for command in ('十连', '查公会', '合刀'):
        assert command in text
    for trigger in module.ROLLBACK_TRIGGERS:
        assert trigger in text


def sha256(path):
    import hashlib

    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_rehearse_backup_import_rollback_in_temp_dir(tmp_path):
    workdir = tmp_path / 'sandbox'
    workdir.mkdir()
    home = tmp_path / 'home'
    home.mkdir()
    tags_before = subprocess.run(
        ['git', '-C', str(REPO_ROOT), 'tag', '-l'],
        capture_output=True, text=True, check=True).stdout

    result = run_cutover(
        '--rehearse', '--workdir', workdir, '--fixture', FIXTURE, '--keep',
        env={'HOME': str(home)}, timeout=300)
    output = result.stdout + result.stderr

    assert result.returncode == 0, output
    for marker in ('[PASS] R1', '[PASS] R2', '[PASS] R3', '[PASS] R4', '演练通过'):
        assert marker in output, output
    assert '将导入 9 条、丢弃 2 条' in output, output

    sandboxes = list(workdir.iterdir())
    assert len(sandboxes) == 1, sandboxes
    sandbox = sandboxes[0]
    manifest = json.loads((sandbox / 'backup' / 'manifest.json').read_text(encoding='utf-8'))
    assert manifest['tag'] == 'pre-nb2-cutover'
    assert manifest['files']

    # 回滚后：新身份库被移除、备份文件全部恢复到 deploy，且 sha256 与 manifest 一致。
    assert not (sandbox / 'home' / '.hoshino' / 'nb2-identity.sqlite3').exists()
    for relative, digest in manifest['files'].items():
        restored = sandbox / 'deploy' / relative
        assert restored.is_file(), relative
        assert sha256(restored) == digest, relative

    # 演练不碰真实 ~/.hoshino，也不在生产仓库建 tag。
    assert not (home / '.hoshino').exists()
    tags_after = subprocess.run(
        ['git', '-C', str(REPO_ROOT), 'tag', '-l'],
        capture_output=True, text=True, check=True).stdout
    assert tags_after == tags_before


def test_check_before_branch_checkout_warns_instead_of_failing(tmp_path):
    """D-1 预检时主 checkout 还在 master：WARN，不阻断；窗口内切分支后转 PASS。"""
    root = make_checkout(tmp_path)
    subprocess.run(['git', '-C', str(root), 'branch', 'master'], check=True)
    subprocess.run(['git', '-C', str(root), 'checkout', '-q', 'master'], check=True)
    # 旧分支上的 run.py 没有清洗逻辑，预检应看 feat/nb2-migration 里的版本。
    (root / 'run.py').write_text('print("old master run.py")\n', encoding='utf-8')

    args, env = check_args(root, tmp_path)
    result = run_cutover(*args, env=env)
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert '[WARN] P02' in output
    assert '[PASS] P09' in output
    assert '[FAIL]' not in output


def test_check_fails_when_deployed_run_py_lacks_no_proxy_cleanup(tmp_path):
    """P09 防止把没有 NO_PROXY 清洗的旧 run.py 部署出去。"""
    root = make_checkout(tmp_path)
    (root / 'run.py').write_text('print("old run.py without sanitizer")\n',
                                encoding='utf-8')
    args, env = check_args(root, tmp_path)
    result = run_cutover(*args, env=env)
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert '[FAIL] P09' in output
    assert 'sanitize_no_proxy' in output or 'NO_PROXY' in output


def test_check_fails_when_idmap_db_env_missing(tmp_path):
    """review 修复：hoshino.init 启动自检依赖 .env 的 HOSHINO_IDMAP_DB。"""
    root = make_checkout(tmp_path)
    env_path = root / '.env'
    kept = [line for line in env_path.read_text(encoding='utf-8').splitlines()
            if not line.startswith('HOSHINO_IDMAP_DB=')]
    env_path.write_text('\n'.join(kept) + '\n', encoding='utf-8')

    args, env = check_args(root, tmp_path)
    result = run_cutover(*args, env=env)
    output = result.stdout + result.stderr

    assert result.returncode == 1, output
    assert '[FAIL] P12' in output
    assert 'HOSHINO_IDMAP_DB' in output
    assert '处置：' in output
