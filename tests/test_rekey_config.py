"""配置重键（ticket 11）：把 nb1 形状配置里的真实 QQ 换成 vuin。

用例只在临时目录里生成配置副本与身份库；绝不读写仓库里的真实
``hoshino/config/__bot__.py``。身份库事实用 ticket 10 的公开 API 构造。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / 'scripts' / 'nb2' / 'rekey_config.py'
sys.path.insert(0, str(REPO_ROOT))

from hoshino import claim  # noqa: E402
from hoshino.identity import IdentityStore  # noqa: E402

OPENID_PINNED = 'PINNED_OPENID'
OPENID_IMPORTED = '11111111111111111111111111111111'
PINNED_VUIN = OWNER_QQ
IMPORTED_VUIN = 888888888
CLAIM_VUIN = OWNER_TEST_VUIN
STALE_VUIN = OWNER_HASH_VUIN          # OPENID_PINNED 的算法值（pin 后作废）
REAL_QQ = BLACKLIST_QQ
MAPPED_VUIN = 444444444
UNMAPPED_VUIN = 555555555

CONFIG_PY = '''"""实例配置副本"""
PORT = 8080

BLACK_LIST = [BLACKLIST_QQ]   # 黑名单
WHITE_LIST = []
SUPERUSERS = [OWNER_QQ, OWNER_QQ, OWNER_HASH_VUIN, 888888888, OWNER_TEST_VUIN, 555555555]
MODULES_ON = {'dice'}
'''


def run_cli(*args, env=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *[str(arg) for arg in args]],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, **(env or {})},
    )


def make_identity_db(path):
    store = IdentityStore(path)
    store.set_override(OPENID_PINNED, PINNED_VUIN, note='ticket 11 采集')
    store.openid_to_vuin(OPENID_PINNED)
    store.add_identity(OPENID_IMPORTED, IMPORTED_VUIN, type='group',
                       source='gensokyo')
    store.seed_group(OPENID_IMPORTED)
    claim.issue_claim_code(store, CLAIM_VUIN)
    store.close()


def write_config(tmp_path, text=CONFIG_PY, name='__bot__.py'):
    path = tmp_path / name
    path.write_text(text, encoding='utf-8')
    return path


def test_dry_run_reports_statuses_and_changed_lines(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    source = write_config(tmp_path)

    result = run_cli('--source', source, '--db', db,
                     '--map', f'{STALE_VUIN}={PINNED_VUIN}',
                     '--map', f'{REAL_QQ}={MAPPED_VUIN}')

    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert '已是 vuin' in output
    assert '认领码' in output
    assert '映射' in output
    assert '无法映射' in output
    assert '第 6 行' in output          # SUPERUSERS 的值行
    assert '第 4 行' in output          # BLACK_LIST 的值行
    assert 'dry-run' in output
    assert not (tmp_path / '__bot__.rekeyed.py').exists()


def test_apply_without_allow_unmapped_refuses_to_write(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    source = write_config(tmp_path)
    out = tmp_path / '__bot__.rekeyed.py'

    result = run_cli('--source', source, '--db', db, '--out', out,
                     '--map', f'{STALE_VUIN}={PINNED_VUIN}', '--apply')

    assert result.returncode == 1
    assert '无法映射' in result.stderr
    assert not out.exists()


def test_apply_rewrites_mapped_values_and_preserves_other_lines(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    source = write_config(tmp_path)
    out = tmp_path / '__bot__.rekeyed.py'

    result = run_cli('--source', source, '--db', db, '--out', out, '--apply',
                     '--allow-unmapped',
                     '--map', f'{STALE_VUIN}={PINNED_VUIN}',
                     '--map', f'{REAL_QQ}={MAPPED_VUIN}')

    assert result.returncode == 0, result.stderr
    text = out.read_text(encoding='utf-8')
    # OWNER_QQ 出现三次（原本两次 + OWNER_HASH_VUIN 的映射）只保留一次；重复值合并。
    assert 'SUPERUSERS = [OWNER_QQ, 888888888, OWNER_TEST_VUIN, 555555555]' in text
    assert 'BLACK_LIST = [444444444]   # 黑名单' in text
    assert "MODULES_ON = {'dice'}" in text
    assert '"""实例配置副本"""' in text
    assert 'PORT = 8080' in text
    assert '555555555' in text          # 未映射的保留原值
    assert source.read_text(encoding='utf-8') == CONFIG_PY  # 源文件不动
    assert '重复' in result.stdout


def test_json_copy_is_supported(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    source = write_config(
        tmp_path,
        json.dumps({
            'SUPERUSERS': [PINNED_VUIN, STALE_VUIN],
            'BLACK_LIST': [REAL_QQ],
            'WHITE_LIST': [],
        }, ensure_ascii=False, indent=2),
        name='__bot__.json')
    out = tmp_path / '__bot__.rekeyed.json'

    result = run_cli('--source', source, '--db', db, '--out', out, '--apply',
                     '--map', f'{STALE_VUIN}={PINNED_VUIN}',
                     '--map', f'{REAL_QQ}={MAPPED_VUIN}')
    assert result.returncode == 0, result.stderr

    data = json.loads(out.read_text(encoding='utf-8'))
    assert data['SUPERUSERS'] == [PINNED_VUIN]
    assert data['BLACK_LIST'] == [MAPPED_VUIN]
    assert data['WHITE_LIST'] == []


def test_already_vuin_and_claim_pending_values_are_kept(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    source = write_config(
        tmp_path,
        'SUPERUSERS = [OWNER_QQ, 888888888, OWNER_TEST_VUIN]\n', name='__bot__.py')
    out = tmp_path / 'out.py'

    result = run_cli('--source', source, '--db', db, '--out', out, '--apply')
    assert result.returncode == 0, result.stderr
    assert out.read_text(encoding='utf-8') == (
        'SUPERUSERS = [OWNER_QQ, 888888888, OWNER_TEST_VUIN]\n')


def test_source_is_parsed_not_executed(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    marker = tmp_path / 'executed'
    source = write_config(
        tmp_path,
        'SUPERUSERS = [OWNER_QQ]\n'
        f'open({str(marker)!r}, "w").write("boom")\n',
        name='__bot__.py')
    out = tmp_path / 'out.py'

    result = run_cli('--source', source, '--db', db, '--out', out, '--apply')
    assert result.returncode == 0, result.stderr
    assert not marker.exists()


def test_refuses_to_overwrite_the_source(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    source = write_config(tmp_path)

    result = run_cli('--source', source, '--db', db, '--out', source, '--apply')
    assert result.returncode == 1
    assert '源文件' in result.stderr
    assert source.read_text(encoding='utf-8') == CONFIG_PY


def test_refuses_to_write_the_real_config_path(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    source = write_config(tmp_path)
    real = REPO_ROOT / 'hoshino' / 'config' / '__bot__.py'

    result = run_cli('--source', source, '--db', db, '--out', real, '--apply')
    assert result.returncode == 1
    assert '真实' in result.stderr or 'hoshino/config' in result.stderr


def test_map_file_and_inline_map_are_merged(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    source = write_config(tmp_path)
    mapping = tmp_path / 'rekey.map'
    mapping.write_text(
        '# 旧编号 -> 目标 vuin\n'
        f'{STALE_VUIN}={PINNED_VUIN}\n', encoding='utf-8')

    result = run_cli('--source', source, '--db', db, '--map-file', mapping,
                     '--map', f'{REAL_QQ}={MAPPED_VUIN}')
    assert result.returncode == 0, result.stderr
    assert f'{STALE_VUIN}（第 6 行）→ {PINNED_VUIN}（映射）' in result.stdout
    assert f'{REAL_QQ}（第 4 行）→ {MAPPED_VUIN}（映射）' in result.stdout


def test_missing_identity_database_is_a_clean_error(tmp_path):
    source = write_config(tmp_path)
    result = run_cli('--source', source, '--db', tmp_path / 'nope.db')
    assert result.returncode == 1
    assert '身份库' in result.stderr


def test_non_literal_container_is_a_clean_error(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    source = write_config(tmp_path, 'SUPERUSERS = set(SUPERUSERS)\n')
    result = run_cli('--source', source, '--db', db)
    assert result.returncode == 1
    assert 'SUPERUSERS' in result.stderr


def test_conflicting_maps_are_rejected(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    source = write_config(tmp_path)
    result = run_cli('--source', source, '--db', db,
                     '--map', f'{STALE_VUIN}={PINNED_VUIN}',
                     '--map', f'{STALE_VUIN}={MAPPED_VUIN}')
    assert result.returncode == 1
    assert '冲突' in result.stderr


def test_multibyte_text_before_the_value_keeps_offsets_right(tmp_path):
    """AST 的 col_offset 是 UTF-8 字节偏移；中文标识符不能把改写位置带偏。"""
    from hoshino import config_rekey

    source = tmp_path / '__bot__.py'
    source.write_text('中文 = 1; SUPERUSERS = [OWNER_QQ]  # 注释\n',
                      encoding='utf-8')
    parsed = config_rekey.parse_config(source)
    plan = config_rekey.build_plan(
        parsed,
        reserved=config_rekey.ReservedVuins(),
        mapping={OWNER_QQ: 999999})
    assert config_rekey.render(plan) == '中文 = 1; SUPERUSERS = [999999]  # 注释\n'


def test_self_map_without_a_pinned_identity_is_still_unmapped(tmp_path):
    """把真实 QQ 映射到它自己，只有在它已是 vuin 时才允许；否则必须拦住。"""
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    source = write_config(tmp_path)
    out = tmp_path / 'out.py'

    result = run_cli('--source', source, '--db', db, '--out', out, '--apply',
                     '--map', f'{REAL_QQ}={REAL_QQ}')

    assert result.returncode == 1
    assert '无法映射' in result.stderr
    assert not out.exists()


def test_nested_assignment_is_a_clean_error(tmp_path):
    db = tmp_path / 'identity.sqlite3'
    make_identity_db(db)
    source = write_config(
        tmp_path,
        'if True:\n    SUPERUSERS = [OWNER_QQ]\n', name='__bot__.py')
    result = run_cli('--source', source, '--db', db)
    assert result.returncode == 1
    assert '模块顶层' in result.stderr
