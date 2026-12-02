"""配置桥：nb1 形状的键、self_id 来源。"""

NB1_SHAPED_KEYS = (
    'API_ROOT',
    'ACCESS_TOKEN',
    'SECRET',
    'HOST',
    'PORT',
    'DEBUG',
    'SUPERUSERS',
    'NICKNAME',
    'COMMAND_START',
    'COMMAND_SEP',
    'SESSION_EXPIRE_TIMEOUT',
    'SESSION_RUN_TIMEOUT',
    'SHORT_MESSAGE_MAX_LENGTH',
    'APSCHEDULER_CONFIG',
    # hoshino 自有键
    'BLACK_LIST',
    'WHITE_LIST',
    'RES_DIR',
    'RES_PROTOCOL',
    'RES_URL',
    'MODULES_ON',
    'SELF_ID',
)

CODE_PRINT_SELF_ID = 'import hoshino.config as c; print(c.SELF_ID)'


def _last_stdout_line(result):
    # 配置加载可能打印加载日志；只取最后一行实际输出
    return result.stdout.strip().splitlines()[-1]


def test_config_exposes_nb1_shaped_keys_without_default_config(hoshino_config):
    for key in NB1_SHAPED_KEYS:
        assert hasattr(hoshino_config, key), f'hoshino.config 缺少 {key}'
    # SUPERUSERS 仍是插件能直接迭代 / in 判断的整数集合
    assert all(isinstance(uin, int) for uin in hoshino_config.SUPERUSERS)


def test_self_id_defaults_to_none_so_compat_layer_uses_adapter_value(
    run_python, repo_root, tmp_path
):
    # 在无 .env 的目录里导入，避免依赖开发者本地配置
    result = run_python(
        CODE_PRINT_SELF_ID,
        cwd=tmp_path,
        env={'PYTHONPATH': str(repo_root)},
    )
    assert result.returncode == 0, result.stderr
    assert _last_stdout_line(result) == 'None'


def test_self_id_env_override(run_python):
    result = run_python(CODE_PRINT_SELF_ID, env={'HOSHINO_SELF_ID': '4011264549'})
    assert result.returncode == 0, result.stderr
    assert _last_stdout_line(result) == '4011264549'


def test_self_id_read_from_dotenv(run_python, repo_root, tmp_path):
    (tmp_path / '.env').write_text('HOSHINO_SELF_ID=123456\n', encoding='utf-8')
    result = run_python(
        CODE_PRINT_SELF_ID,
        cwd=tmp_path,
        env={'PYTHONPATH': str(repo_root)},
    )
    assert result.returncode == 0, result.stderr
    assert _last_stdout_line(result) == '123456'


def test_self_id_real_env_wins_over_dotenv(run_python, repo_root, tmp_path):
    (tmp_path / '.env').write_text('HOSHINO_SELF_ID=123456\n', encoding='utf-8')
    result = run_python(
        CODE_PRINT_SELF_ID,
        cwd=tmp_path,
        env={'PYTHONPATH': str(repo_root), 'HOSHINO_SELF_ID': '4011264549'},
    )
    assert result.returncode == 0, result.stderr
    assert _last_stdout_line(result) == '4011264549'


def test_config_does_not_load_nb1_default_config(hoshino_config):
    """nb1 的 nonebot.default_config 在 nb2 venv 里不存在；能导入即已解耦。"""
    import sys

    assert 'nonebot.default_config' not in sys.modules
