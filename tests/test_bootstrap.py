"""nb2 启动骨架：离线初始化、adapter 注册、self_id 上报。"""

import subprocess
import sys

import pytest

CODE_INIT_AND_PRINT_SELF_IDS = (
    'import hoshino\n'
    "hoshino.init(driver='~httpx+~websockets')\n"
    'print(hoshino.get_self_ids())\n'
)


def test_init_with_none_driver_registers_qq_adapter(hoshino_module, monkeypatch):
    monkeypatch.delenv('HOSHINO_SELF_ID', raising=False)
    monkeypatch.setattr(hoshino_module.config, 'SELF_ID', None, raising=False)
    import nonebot
    from nonebot.adapters.qq import Adapter

    driver = hoshino_module.init(driver='~httpx+~websockets')
    assert driver is nonebot.get_driver()
    assert isinstance(nonebot.get_adapter(Adapter), Adapter)
    # 未配置 HOSHINO_SELF_ID、也没有 bot 连接：交给 adapter 上报
    assert hoshino_module.get_self_ids() == []


def test_get_bot_before_connect_raises(hoshino_module):
    with pytest.raises(ValueError):
        hoshino_module.get_bot()


def test_self_id_override_is_reported_by_get_self_ids(repo_root, child_env):
    result = subprocess.run(
        [sys.executable, '-c', CODE_INIT_AND_PRINT_SELF_IDS],
        cwd=str(repo_root),
        env={**child_env, 'HOSHINO_SELF_ID': '4011264549'},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "['4011264549']"
