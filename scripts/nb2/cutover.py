#!/usr/bin/env python3
"""切流工具（ticket 18）：分步 checklist、预检、沙箱演练。

三种用法（脚本本身**不执行**真实切流、不停任何进程、不写生产配置）：

    python scripts/nb2/cutover.py                 # 打印分步 checklist（同 --list）
    python scripts/nb2/cutover.py --check         # 只做预检，FAIL 即退出 1
    python scripts/nb2/cutover.py --rehearse      # 临时目录演练：备份 → 导入 → 回滚
    python scripts/nb2/cutover.py --rehearse --workdir /tmp/nb2-cutover --keep

`--check` 的检查项与 `docs/nb2-cutover.md` 的“预检”一节一一对应；`--rehearse`
不碰真实 `~/.hoshino`、真实 config/data.db/idmap，也不创建 git tag。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROOT = Path(os.environ.get(
    'HOSHINO_CUTOVER_ROOT', '/home/coffee/Projects/github/HoshinoBot'))
DEFAULT_IDMAP_SOURCE = Path(os.environ.get(
    'HOSHINO_IDMAP_SOURCE', '/home/coffee/Applications/Gensokyo/idmap-identity.db'))
FIXTURE_IDMAP = REPO_ROOT / 'tests' / 'fixtures' / 'idmap-synthetic.bolt'

EXPECTED_BRANCH = 'feat/nb2-migration'
FREEZE_TAG = 'pre-nb2-cutover'
PRODUCTION_APP_ID = '1906062656'
PRODUCTION_SELF_ID = 4011264549
EXPECTED_ADAPTER_VERSION = '1.7.4'
IDMAP_DB_ENV = 'HOSHINO_IDMAP_DB'

PASS, WARN, FAIL = 'PASS', 'WARN', 'FAIL'


# --------------------------------------------------------------------------- 预检


@dataclass(frozen=True)
class Check:
    id: str
    status: str
    title: str
    detail: str
    remedy: str = ''


@dataclass(frozen=True)
class CheckContext:
    root: Path
    venv_python: Path
    old_venv: Path
    idmap_source: Path
    identity_db: Path
    env_file: Path


def _run(command, *, cwd=None, timeout=60, env=None):
    return subprocess.run(
        [str(part) for part in command],
        cwd=None if cwd is None else str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def _git(ctx: CheckContext, *args, timeout=30):
    return _run(['git', '-C', ctx.root, *args], timeout=timeout)


def _safe_run(command, **kwargs):
    """预检不能因为某个可执行文件损坏/超时整体崩掉：失败折成 None。"""
    try:
        return _run(command, **kwargs)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _read_env_file(path: Path) -> dict[str, str]:
    """只做部署检查用的 .env 解析：忽略注释、去引号，绝不打印值。"""
    env: dict[str, str] = {}
    text = path.read_text(encoding='utf-8')
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[len('export '):]
        key, separator, value = line.partition('=')
        if not separator:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        env[key.strip()] = value
    return env


def _qq_app_ids(raw: str) -> list[str]:
    try:
        bots = json.loads(raw)
    except (TypeError, ValueError):
        return []
    ids = []
    for bot in bots if isinstance(bots, list) else []:
        if isinstance(bot, dict) and bot.get('id') is not None:
            ids.append(str(bot['id']))
    return ids


def check_layout(ctx: CheckContext) -> Check:
    if not ctx.root.is_dir():
        return Check('P01', FAIL, '部署根目录存在', f'目录不存在：{ctx.root}',
                     '按 docs/nb2-cutover.md 的部署位置，在主 checkout 执行')
    result = _git(ctx, 'rev-parse', '--show-toplevel')
    if result.returncode != 0:
        return Check('P01', FAIL, '部署根目录是 git 仓库',
                     '不是 git 仓库或无法读取 toplevel', '在 HoshinoBot 主 checkout 下执行')
    toplevel = Path(result.stdout.strip()).resolve()
    if toplevel != ctx.root.resolve():
        return Check('P01', FAIL, '部署根目录是 git 仓库',
                     f'toplevel={toplevel}，必须直接在 {ctx.root} 部署',
                     '不要从 worktree 部署；切流在主 checkout 上做')
    return Check('P01', PASS, '部署根目录是 git 仓库', str(toplevel))


def check_branch(ctx: CheckContext) -> Check:
    result = _git(ctx, 'branch', '--show-current')
    if result.returncode != 0:
        return Check('P02', FAIL, '部署分支', '无法读取当前分支', '确认 git 状态后重试')
    branch = result.stdout.strip()
    tag = _git(ctx, 'rev-parse', '--verify', '--quiet', f'refs/tags/{FREEZE_TAG}')
    if branch != EXPECTED_BRANCH:
        # D-1 预检时主 checkout 还在 master 是正常的：部署在冻结窗口内做。
        expected_ref = _git(ctx, 'rev-parse', '--verify', '--quiet',
                            f'refs/heads/{EXPECTED_BRANCH}')
        if expected_ref.returncode != 0:
            return Check('P02', FAIL, '部署分支',
                         f'当前 {branch}，且本地不存在 {EXPECTED_BRANCH}',
                         f'git branch -a 确认分支；git checkout {EXPECTED_BRANCH}')
        return Check('P02', WARN, '部署分支',
                     f'当前 {branch}；{EXPECTED_BRANCH} 已存在但未切（D-1 属预期）',
                     f'停旧栈后 git checkout {EXPECTED_BRANCH}，再重跑 --check')
    if tag.returncode == 0:
        return Check('P02', WARN, '部署分支',
                     f'{branch}；tag {FREEZE_TAG} 已存在，冻结时不能重复打 tag',
                     f'git tag -d {FREEZE_TAG}（确认上次切流已结束后）')
    return Check('P02', PASS, '部署分支', f'{branch}（尚未打 {FREEZE_TAG} tag）')


def check_worktree(ctx: CheckContext) -> Check:
    result = _git(ctx, 'status', '--porcelain')
    if result.returncode != 0:
        return Check('P03', WARN, '工作区状态', '无法读取 git status', '人工确认后继续')
    tracked = [line for line in result.stdout.splitlines() if not line.startswith('??')]
    untracked = [line for line in result.stdout.splitlines() if line.startswith('??')]
    if tracked:
        preview = '、'.join(line[3:] for line in tracked[:5])
        return Check('P03', WARN, '工作区状态',
                     f'{len(tracked)} 个已跟踪改动（{preview}…）；切流前应提交或还原',
                     'git status 确认；切流前 git stash 或 commit')
    detail = '干净' if not untracked else f'仅未跟踪文件 {len(untracked)} 个（软链/配置/依赖，属预期）'
    return Check('P03', PASS, '工作区状态', detail)


def check_venv_new(ctx: CheckContext) -> Check:
    path = Path(ctx.venv_python)
    if not path.is_file():
        return Check('P04', FAIL, '.venv-nb2 可用', f'缺少 {path}',
                     'python -m venv .venv-nb2 && .venv-nb2/bin/pip install -r requirements-nb2-test.txt')
    result = _safe_run([
        path, '-c',
        'import importlib.metadata, nonebot, nonebot.adapters.qq\n'
        'print(importlib.metadata.version("nonebot-adapter-qq"))',
    ], timeout=120)
    if result is None:
        return Check('P04', FAIL, '.venv-nb2 可用', f'{path} 无法执行（权限/损坏）',
                     '重装 .venv-nb2；不要用不可执行的 python 切流')
    if result.returncode != 0:
        return Check('P04', FAIL, '.venv-nb2 可用',
                     '导入 nonebot / adapter-qq 失败：' + result.stderr.strip().splitlines()[-1],
                     '在 .venv-nb2 里 pip install -r requirements-nb2-test.txt')
    version = result.stdout.strip()
    if version != EXPECTED_ADAPTER_VERSION:
        return Check('P04', WARN, '.venv-nb2 可用',
                     f'adapter-qq {version}（评估基于 {EXPECTED_ADAPTER_VERSION}）',
                     '记录差异；adapter 行为变化需重跑冒烟')
    return Check('P04', PASS, '.venv-nb2 可用', f'nonebot + adapter-qq {version}')


def check_venv_old(ctx: CheckContext) -> Check:
    path = Path(ctx.old_venv)
    if not path.is_file():
        return Check('P05', FAIL, '旧 venv 可回滚', f'缺少 {path}',
                     '恢复旧 .venv（master 用）；没有它无法 15 分钟内回滚')
    result = _safe_run([path, '-c', 'import nonebot, aiocqhttp'], timeout=120)
    if result is None:
        return Check('P05', FAIL, '旧 venv 可回滚', f'{path} 无法执行（权限/损坏）',
                     '修好旧 .venv；回滚依赖它')
    if result.returncode != 0:
        return Check('P05', FAIL, '旧 venv 可回滚',
                     '导入 nonebot/aiocqhttp 失败：' + result.stderr.strip().splitlines()[-1],
                     '修好旧 .venv 再切流，否则回滚不可用')
    return Check('P05', PASS, '旧 venv 可回滚', str(path))


def check_companions(ctx: CheckContext) -> Check:
    modules = ctx.root / 'hoshino' / 'modules'
    required = {
        'kanna_connection_redive_2': modules / 'kanna_connection_redive_2' / 'jjckiller',
        'pcr-query': modules / 'pcr-query' / '__init__.py',
        'convert2img': modules / 'convert2img' / 'convert2img.py',
        'multicq_send': modules / 'multicq_send' / '__init__.py',
    }
    missing = [name for name, path in required.items() if not path.exists()]
    if missing:
        return Check('P06', FAIL, '未跟踪依赖存在',
                     '缺少：' + '、'.join(missing),
                     '必须在主 checkout 部署；缺的文件用 git status --ignored 确认后从原位置恢复')
    return Check('P06', PASS, '未跟踪依赖存在', 'kanna / pcr-query / convert2img / multicq_send')


def check_kanna_data(ctx: CheckContext) -> Check:
    data_dir = ctx.root / 'hoshino' / 'modules' / 'kanna_connection_redive_2' / 'resource' / 'data'
    data_db = data_dir / 'data.db'
    temp_dir = data_dir / 'temp'
    if not data_db.is_file():
        return Check('P07', FAIL, 'kanna 数据目录', f'缺少 {data_db}',
                     '确认 kanna data.db 路径；没有它 kanna 命令全部不可用')
    if not temp_dir.is_dir():
        return Check('P07', FAIL, 'kanna 数据目录', f'缺少 {temp_dir}',
                     f'mkdir -p {temp_dir}（convert2img 出图需要）')
    if not os.access(temp_dir, os.W_OK):
        return Check('P07', FAIL, 'kanna 数据目录', f'{temp_dir} 不可写',
                     f'chown/chmod 让运行用户可写：{temp_dir}')
    return Check('P07', PASS, 'kanna 数据目录', 'data.db 存在；temp/ 可写')


def check_production_env(ctx: CheckContext) -> Check:
    path = Path(ctx.env_file)
    if not path.is_file():
        return Check('P08', FAIL, '生产应用凭证', f'缺少 {path}',
                     '按 docs/nb2-cutover.md 第 5 步准备 .env（生产应用 + self_id）')
    try:
        env = _read_env_file(path)
    except OSError as exc:
        return Check('P08', FAIL, '生产应用凭证', f'读取 {path} 失败：{exc}',
                     '确认 .env 属主/权限（600），用运行用户可读')
    app_ids = _qq_app_ids(env.get('QQ_BOTS', ''))
    if PRODUCTION_APP_ID not in app_ids:
        actual = '、'.join(app_ids) or '无法解析 QQ_BOTS'
        return Check('P08', FAIL, '生产应用凭证',
                     f'QQ_BOTS 未包含生产应用 {PRODUCTION_APP_ID}（当前：{actual}）',
                     '切流第 5 步把 .env 换成生产应用；D-1 预检时本条 FAIL 属预期')
    raw_self_id = env.get('HOSHINO_SELF_ID', '')
    try:
        self_id = int(raw_self_id)
    except (TypeError, ValueError):
        self_id = None
    if self_id != PRODUCTION_SELF_ID:
        return Check('P08', FAIL, '生产应用凭证',
                     f'HOSHINO_SELF_ID 未设置为 {PRODUCTION_SELF_ID}',
                     '在 .env 设置 HOSHINO_SELF_ID=4011264549')
    if env.get('QQ_IS_SANDBOX', '').strip().lower() in ('1', 'true', 'yes'):
        return Check('P08', FAIL, '生产应用凭证', 'QQ_IS_SANDBOX 仍为真',
                     '生产窗口删除 QQ_IS_SANDBOX 或设为 false')
    driver = env.get('DRIVER', '').strip()
    if not driver:
        return Check('P08', WARN, '生产应用凭证',
                     f'生产应用 {PRODUCTION_APP_ID} / self_id 已设置，但 .env 无 DRIVER',
                     '补 DRIVER=~httpx+~websockets，否则退回未安装的 ~fastapi')
    return Check('P08', PASS, '生产应用凭证',
                 f'生产应用 {PRODUCTION_APP_ID}、self_id {PRODUCTION_SELF_ID}、driver 已设（值不打印）')


def check_no_proxy(ctx: CheckContext, environ=None) -> Check:
    environ = os.environ if environ is None else environ
    run_py = ctx.root / 'run.py'
    source = None
    branch = _git(ctx, 'branch', '--show-current')
    if branch.returncode == 0 and branch.stdout.strip() != EXPECTED_BRANCH:
        # D-1 预检时还没 checkout；直接检查将要部署的分支里的 run.py。
        projected = _git(ctx, 'show', f'{EXPECTED_BRANCH}:run.py')
        if projected.returncode == 0:
            source = projected.stdout
    if source is None:
        if not run_py.is_file():
            return Check('P09', FAIL, 'NO_PROXY 清洗', f'缺少 {run_py}',
                         '部署目录不完整；确认切到了 feat/nb2-migration')
        try:
            source = run_py.read_text(encoding='utf-8')
        except OSError as exc:
            return Check('P09', FAIL, 'NO_PROXY 清洗', f'读取 {run_py} 失败：{exc}',
                         '确认文件权限后重试')
    if 'def sanitize_no_proxy' not in source or 'sanitize_no_proxy()' not in source:
        return Check('P09', FAIL, 'NO_PROXY 清洗',
                     'run.py 没有启动时清洗 NO_PROXY 的逻辑（部署到了旧代码？）',
                     'git checkout feat/nb2-migration；ticket 18 已加入清洗')
    bracketed = [key for key in ('NO_PROXY', 'no_proxy')
                 if '[' in (environ.get(key) or '') or ']' in (environ.get(key) or '')]
    if bracketed:
        return Check('P09', PASS, 'NO_PROXY 清洗',
                     f'当前 shell 的 {"、".join(bracketed)} 含方括号条目，run.py 启动时会剔除')
    return Check('P09', PASS, 'NO_PROXY 清洗', 'run.py 已含清洗；当前环境无需剔除')


def check_idmap_source(ctx: CheckContext) -> Check:
    path = Path(ctx.idmap_source)
    if not path.is_file():
        return Check('P10', FAIL, 'idmap 源可读', f'缺少 {path}',
                     '确认 Gensokyo idmap-identity.db 路径；先停 Gensokyo 再复制快照')
    try:
        size = path.stat().st_size
    except OSError as exc:
        return Check('P10', FAIL, 'idmap 源可读', f'无法读取 {path}：{exc}',
                     '确认文件权限（600）后重试')
    if size == 0:
        return Check('P10', FAIL, 'idmap 源可读', f'{path} 是空文件',
                     '重新从 Gensokyo 目录复制快照')
    return Check('P10', PASS, 'idmap 源可读', f'{path}（{size} 字节）')


def check_identity_target(ctx: CheckContext) -> Check:
    target = Path(ctx.identity_db).expanduser()
    parent = target.parent
    if not parent.is_dir():
        return Check('P11', FAIL, '身份库目标可写', f'父目录不存在：{parent}',
                     f'mkdir -p {parent}')
    if not os.access(parent, os.W_OK):
        return Check('P11', FAIL, '身份库目标可写', f'父目录不可写：{parent}',
                     f'chown/chmod 让运行用户可写：{parent}')
    if target.exists():
        return Check('P11', WARN, '身份库目标可写',
                     f'{target} 已存在；--apply 会幂等合并，但冻结时仍应先备份',
                     f'cp {target} {target}.pre-cutover.bak')
    return Check('P11', PASS, '身份库目标可写', f'{parent} 可写；{target.name} 尚不存在')


def check_identity_env(ctx: CheckContext) -> Check:
    """``HOSHINO_IDMAP_DB`` 必须写进 .env：``hoshino.init()`` 启动时自检。"""
    path = Path(ctx.env_file)
    if not path.is_file():
        return Check('P12', FAIL, 'HOSHINO_IDMAP_DB 已设置', f'缺少 {path}',
                     '按 docs/nb2-cutover.md 第 5 步准备 .env')
    try:
        env = _read_env_file(path)
    except OSError as exc:
        return Check('P12', FAIL, 'HOSHINO_IDMAP_DB 已设置',
                     f'读取 {path} 失败：{exc}', '确认 .env 属主/权限（600）')
    raw = env.get(IDMAP_DB_ENV, '').strip()
    if not raw:
        return Check('P12', FAIL, 'HOSHINO_IDMAP_DB 已设置',
                     f'{path} 未设置 {IDMAP_DB_ENV}',
                     f'在 .env 增加 {IDMAP_DB_ENV}=~/.hoshino/nb2-identity.sqlite3；'
                     'hoshino.init() 启动自检未设置会直接拒绝启动')
    target = Path(raw).expanduser()
    expected = Path(ctx.identity_db).expanduser()
    if target != expected:
        return Check('P12', WARN, 'HOSHINO_IDMAP_DB 已设置',
                     f'{IDMAP_DB_ENV} 指向 {target}，与预检 --identity-db={expected} 不同',
                     '确认 .env 指向 S7 导入的那个身份库')
    if not target.is_file():
        return Check('P12', WARN, 'HOSHINO_IDMAP_DB 已设置',
                     f'{IDMAP_DB_ENV} 已设置，但 {target} 尚不存在',
                     'S6/S7 导入后生成；启动前必须存在，否则 init 拒绝启动')
    return Check('P12', PASS, 'HOSHINO_IDMAP_DB 已设置',
                 f'{IDMAP_DB_ENV} 指向身份库且文件存在（值不打印）')


CHECKS = (
    check_layout,
    check_branch,
    check_worktree,
    check_venv_new,
    check_venv_old,
    check_companions,
    check_kanna_data,
    check_production_env,
    check_no_proxy,
    check_idmap_source,
    check_identity_target,
    check_identity_env,
)


def run_checks(ctx: CheckContext, environ=None) -> list[Check]:
    results = []
    for check in CHECKS:
        if check is check_no_proxy:
            results.append(check(ctx, environ=environ))
        else:
            results.append(check(ctx))
    return results


def render_checks(results: list[Check]) -> str:
    lines = []
    for item in results:
        line = f'[{item.status}] {item.id} {item.title}：{item.detail}'
        if item.status == FAIL and item.remedy:
            line += f' | 处置：{item.remedy}'
        lines.append(line)
    counts = {status: sum(1 for item in results if item.status == status)
              for status in (PASS, WARN, FAIL)}
    if counts[FAIL]:
        lines.append(f'预检失败：{counts[PASS]} PASS / {counts[WARN]} WARN / {counts[FAIL]} FAIL')
    else:
        lines.append(f'预检通过：{counts[PASS]} PASS / {counts[WARN]} WARN / 0 FAIL')
    return '\n'.join(lines)



# --------------------------------------------------------------------------- 清单

ROLLBACK_TRIGGERS = (
    '导入校验 ≠ 42 + 补采数',
    '启动 5 分钟未连上 WS',
    '冒烟任一链路失败且 10 分钟内无法修复',
    '出现重复执行（双推未去重）',
)

OBSERVATION_ITEMS = (
    '同一事件只执行一次（查刀/合刀不重复出图）',
    'WS 断线后能自动重连，日志无持续 traceback',
    '被动回复未触发 5/50 次上限（同一群连续命令）',
    '主动消息逐群复核（合刀预约/提醒）',
    '日志里的 openid → vuin 映射可用于排查',
    '查树/查公会等大输出分片发送无丢片',
    'kanna data.db 只读可写正常，无 database locked',
)

BACKUP_ENV_NOTE = '备份目录 chmod 700；.env 含凭据，不要提交、不要贴群'


@dataclass(frozen=True)
class Step:
    id: str
    phase: str
    title: str
    who: str
    run: tuple[str, ...]
    verify: tuple[str, ...]
    on_failure: str
    human: bool = False


STEPS = (
    Step(
        'S1', '预检', '跑 --check，确认部署形态', 'coffee',
        ('cd /home/coffee/Projects/github/HoshinoBot',
         'mkdir -p hoshino/modules/kanna_connection_redive_2/resource/data/temp',
         '.venv-nb2/bin/python scripts/nb2/cutover.py --check'),
        ('P07 PASS；P02 WARN（尚未切分支）属预期',
         'P08 在 .env 换生产应用后必须转 PASS；D-1 时可先记 FAIL',
         'P09 FAIL 说明 run.py 缺 NO_PROXY 清洗（不应发生）'),
        '按每行“处置”逐项修；P04/P05/P06/P07 任一 FAIL 不允许进入冻结窗口',
    ),
    Step(
        'S2', '预检', '公告；确认超管与 override 表', 'coffee',
        ('群公告：02:00–04:00 维护，期间 bot 不可用',
         '按 docs/nb2-identity-cutover.md §1–§5 完成：采集超管 → override 表 → 认领码',
         '确认 hoshino/config/__bot__.py 的 SUPERUSERS 只含 vuin（重键 --dry-run 0 无法映射）'),
        ('配置里没有未锚定的真实 QQ 号',
         '目标群超管近期发过言（事件能拿到 openid）'),
        '未采集到超管 → 先走 ticket 11 的认领流程；不要带病切流', True,
    ),
    Step(
        'S3', '冻结', '打 tag；备份 config / data.db / idmap / .env', 'coffee',
        ('cd /home/coffee/Projects/github/HoshinoBot',
         'git tag pre-nb2-cutover',
         'BK=~/backups/nb2-cutover-$(date +%Y%m%d-%H%M) && mkdir -p "$BK" && chmod 700 "$BK"',
         'cp -a hoshino/config "$BK/config"',
         'cp -aL hoshino/modules/kanna_connection_redive_2/resource/data/data.db "$BK/data.db"',
         'cp -a /home/coffee/Applications/Gensokyo/idmap-identity.db "$BK/idmap-identity.db"',
         'cp -a .env "$BK/env"',
         '[ -f ~/.hoshino/nb2-identity.sqlite3 ] && cp -a ~/.hoshino/nb2-identity.sqlite3 "$BK/identity.sqlite3" || true'),
        ('git tag -l pre-nb2-cutover 有输出',
         'find "$BK" -type f -not -name sha256.txt -exec sha256sum {} + | tee "$BK/sha256.txt" 无报错',
         'ls -l "$BK" 四份备份齐全且非空；身份库若已存在也要在 $BK/identity.sqlite3'),
        'tag 已存在 → 不要覆盖，先确认上次切流已结束；备份失败 → 停在冻结，不起新栈', True,
    ),
    Step(
        'S4', '冻结', '停 Gensokyo 与旧 Hoshino', 'coffee',
        ('停 Gensokyo 进程',
         '停旧 Hoshino（master + 旧 .venv）进程'),
        ('pgrep -af "gensokyo|HoshinoBot/run.py" 无旧栈进程',
         'ss -ltnp | grep 61028 无监听（Gensokyo 反连端口）'),
        '还有残留进程 → 不要继续；双栈会双推、双分配 ID', True,
    ),
    Step(
        'S5', '冻结', '复制 idmap 快照', 'coffee',
        ('cp /home/coffee/Applications/Gensokyo/idmap-identity.db "$BK/idmap-identity.db"',
         'chmod 600 "$BK/idmap-identity.db"'),
        ('sha256sum "$BK/idmap-identity.db" 记录在案',
         '文件非空、mtime 在停栈之后'),
        '文件被占用或 hash 变化 → 确认 Gensokyo 已停后再复制', True,
    ),
    Step(
        'S6', '导入', '导入器 dry-run（不写库）', 'coffee',
        ('.venv-nb2/bin/python scripts/nb2/import_idmap.py '
         '--db "$BK/idmap-identity.db" '
         '--target ~/.hoshino/nb2-identity.sqlite3 --dry-run',),
        ('打印“将导入 42 + 补采数 条、丢弃 4 条、override 1 条”'
         '（补采数是切流前补进 idmap 快照的新增身份）',
         '群注册表种子数符合 §5.1（4 条 group_private 单独确认）',
         '目标库 ~/.hoshino/nb2-identity.sqlite3 未被创建/修改',
         'HOSHINO_IDMAP_DB 指向 ~/.hoshino/nb2-identity.sqlite3（S9 写进 .env）'),
        '数量不符 → 停止并回滚旧栈；绝不带病 --apply',
    ),
    Step(
        'S7', '导入', '导入器 apply + 校验 42+补采数/4/1', 'coffee',
        ('.venv-nb2/bin/python scripts/nb2/import_idmap.py '
         '--db "$BK/idmap-identity.db" '
         '--target ~/.hoshino/nb2-identity.sqlite3 --apply',
         'sqlite3 ~/.hoshino/nb2-identity.sqlite3 '
         '"select count(*) from identities; select count(*) from overrides; '
         'select count(*) from group_registry;"'),
        ('identities = 42 + 补采数；overrides = 1 + ticket 11 额外 pin 数；group_registry = 预期群数',
         '重跑 --dry-run 显示“新增 0 / 已存在 42 + 补采数”，确认幂等',
         '任意 openid 可反查到 vuin（日志或 sqlite 抽查）'),
        '校验 ≠ 42 + 补采数 → 回滚触发条件 1，立即执行 S14',
    ),
    Step(
        'S8', '导入', '数据面核对（命中/未命中）', 'coffee',
        ('.venv-nb2/bin/python scripts/nb2/verify_data.py '
         '--identity-db ~/.hoshino/nb2-identity.sqlite3 '
         '--json --out /tmp/nb2-verify-after.json',),
        ('kanna 身份键 17 命中 / 0 未命中（对齐 docs/nb2-data-verify.md 基线）',
         'monitor_registry.bot_id == 4011264549',
         '/tmp/nb2-verify-after.json 留档，供 24h 后 diff'),
        '出现未命中或 bot_id 不符 → 回滚触发条件 1，执行 S14',
    ),
    Step(
        'S9', '切流', '换生产应用 .env', 'coffee',
        ('编辑 .env：QQ_BOTS 换生产应用 1906062656（生产 secret）',
         '设置 HOSHINO_SELF_ID=4011264549',
         '设置 HOSHINO_IDMAP_DB=~/.hoshino/nb2-identity.sqlite3（S7 已导入）',
         '删除 QQ_IS_SANDBOX 或设为 false'),
        ('.venv-nb2/bin/python scripts/nb2/cutover.py --check',
         'P08/P12 PASS 且 0 FAIL'),
        'P08/P12 仍 FAIL → 不要启动；停在窗口内修，修不好走 S14',
    ),
    Step(
        'S10', '切流', '启动 nb2，5 分钟内确认 WS 与首条事件', 'coffee',
        ('cd /home/coffee/Projects/github/HoshinoBot',
         'nohup .venv-nb2/bin/python run.py >> log/nb2.log 2>&1 &'),
        ('tail -f log/nb2.log 出现 WS 连接与首条事件（≤5 分钟）',
         'pgrep -af "run.py" 只有一个 nb2 进程',
         '日志出现 kanna ready: startup 6/6 步完成（否则未跟踪软链/convert2img 缺失）',
         '启动日志无 traceback、无 InvalidURL / Unknown scheme for proxy'),
        '5 分钟未连上 → 回滚触发条件 2，执行 S14', True,
    ),
    Step(
        'S11', '冒烟', 'MVP 三链路 × 2 个生产群', 'coffee',
        ('群 A：十连', '群 A：查公会', '群 A：合刀',
         '群 B：十连', '群 B：查公会', '群 B：合刀'),
        ('十连有图片回复；查公会返回公会信息；合刀返回刀表/预约提示',
         '每条命令只执行一次（无双推、无重复出图）',
         '日志出现 openid → vuin 映射'),
        '任一链路失败且 10 分钟内无法修复 → 回滚触发条件 3，执行 S14', True,
    ),
    Step(
        'S12', '观察', '恢复公告；24h 观察', 'coffee',
        ('发恢复公告', '按 24h 观察清单盯日志与群反馈；旧栈保持可启动至 D+3'),
        ('观察清单逐项确认（--list 尾部）：无重复执行、WS 自动重连、'
         '被动回复未超限、主动消息逐群可用、openid→vuin 可排查、分片无丢片',),
        '命中 P0（重复执行/大面积无响应/身份串号）→ 立即 S14', True,
    ),
    Step(
        'S13', '观察', 'D+3 下线旧栈', 'coffee',
        ('停用 Gensokyo 自启（保留程序与配置）', '保留 tag pre-nb2-cutover 与备份目录，不删除'),
        ('git tag -l pre-nb2-cutover 仍在',
         'ls ~/backups/nb2-cutover-* 仍在',
         'Gensokyo 不再随开机启动'),
        '有 P1 未闭环 → 推迟下线，先清 P1', True,
    ),
    Step(
        'S14', '回滚', '触发即执行：15 分钟内切回旧栈', 'coffee',
        ('pkill -f ".venv-nb2/bin/python run.py"',
         'cd /home/coffee/Projects/github/HoshinoBot && git checkout master',
         'cp -a "$BK/config/." hoshino/config/',
         'cp -a "$BK/data.db" hoshino/modules/kanna_connection_redive_2/resource/data/data.db',
         'cp -a "$BK/idmap-identity.db" /home/coffee/Applications/Gensokyo/idmap-identity.db',
         'cp -a "$BK/env" .env',
         '启动 Gensokyo，再用旧 .venv 启动旧 Hoshino（master 的 run.py）'),
        ('旧 bot 在 5 分钟内在群里响应十连',
         'pgrep -af gensokyo 有进程；ss -ltnp | grep 61028 有监听',
         '从“决定回滚”到旧 bot 上线计时 ≤15 分钟'),
        '备份恢复失败 → 用 tag pre-nb2-cutover 重拉代码；仍失败 → 按 sha256.txt 手工逐项恢复', True,
    ),
)


def render_checklist() -> str:
    lines = [
        'nb2 切流 checklist（真实执行由人完成；脚本只读/只打印）',
        '[人] 标记的步骤必须由人操作或确认；时间窗 02:00–04:00，执行人 coffee。',
        f'回滚 tag：{FREEZE_TAG}；备份保留至 D+3。',
    ]
    current_phase = None
    for step in STEPS:
        if step.phase != current_phase:
            current_phase = step.phase
            lines.append('')
            lines.append(f'## {current_phase}')
        marker = ' [人]' if step.human else ''
        lines.append(f'[{step.id}] {step.title}{marker}（{step.who}）')
        lines.append('  命令：')
        lines.extend(f'    {command}' for command in step.run)
        lines.append('  验证：')
        lines.extend(f'    {command}' for command in step.verify)
        lines.append(f'  失败处置：{step.on_failure}')
    lines.append('')
    lines.append('## 回滚触发（任一命中立即 S14）')
    lines.extend(f'- {trigger}' for trigger in ROLLBACK_TRIGGERS)
    lines.append('')
    lines.append('## 24h 观察清单')
    lines.extend(f'- {item}' for item in OBSERVATION_ITEMS)
    lines.append('')
    lines.append(BACKUP_ENV_NOTE)
    return '\n'.join(lines)



# --------------------------------------------------------------------------- 演练

IMPORT_PLAN_RE = re.compile(r'将导入 (\d+) 条、丢弃 (\d+) 条、override (\d+) 条')
GROUP_SEED_RE = re.compile(r'群注册表种子 (\d+) 条')
TRACKED_RELATIVE = (
    'hoshino/config',
    'kanna/resource/data/data.db',
    'gensokyo/idmap-identity.db',
    '.env',
)


class RehearseError(RuntimeError):
    pass


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _tracked_hashes(base: Path) -> dict[str, str]:
    hashes = {}
    for relative in TRACKED_RELATIVE:
        path = base / relative
        if path.is_dir():
            for file in sorted(path.rglob('*')):
                if file.is_file():
                    hashes[str(file.relative_to(base))] = _sha256_file(file)
        elif path.is_file():
            hashes[relative] = _sha256_file(path)
    return hashes


def _copy_tracked(from_base: Path, to_base: Path) -> None:
    for relative in TRACKED_RELATIVE:
        source = from_base / relative
        destination = to_base / relative
        if source.is_dir():
            shutil.copytree(source, destination)
        elif source.is_file():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        else:
            raise RehearseError(f'缺少待备份路径：{source}')


def _restore_tracked(from_base: Path, to_base: Path) -> None:
    for relative in TRACKED_RELATIVE:
        source = from_base / relative
        destination = to_base / relative
        if destination.is_dir():
            shutil.rmtree(destination)
        elif destination.exists():
            destination.unlink()
        if source.is_dir():
            shutil.copytree(source, destination)
        elif source.is_file():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        else:
            raise RehearseError(f'备份缺少：{source}')


def _make_deploy_tree(sandbox: Path, fixture: Path) -> tuple[Path, Path]:
    """造一个假“生产 checkout”：config、kanna data.db、Gensokyo idmap、.env。"""
    deploy = sandbox / 'deploy'
    config = deploy / 'hoshino' / 'config'
    config.mkdir(parents=True)
    (config / '__init__.py').write_text('MODULES_ON = set()\n', encoding='utf-8')
    (config / '__bot__.py').write_text('SUPERUSERS = {123456789}\n', encoding='utf-8')
    (config / 'priconne.py').write_text('# fixture\n', encoding='utf-8')

    data_db = deploy / 'kanna' / 'resource' / 'data' / 'data.db'
    data_db.parent.mkdir(parents=True)
    connection = sqlite3.connect(data_db)
    try:
        connection.execute('CREATE TABLE account (user_id INTEGER PRIMARY KEY)')
        connection.execute('INSERT INTO account VALUES (123456789)')
        connection.commit()
    finally:
        connection.close()

    idmap = deploy / 'gensokyo' / 'idmap-identity.db'
    idmap.parent.mkdir(parents=True)
    shutil.copy2(fixture, idmap)

    (deploy / '.env').write_text(
        'DRIVER=~httpx+~websockets\n'
        f"QQ_BOTS='[{{\"id\":\"{PRODUCTION_APP_ID}\",\"secret\":\"rehearse-not-a-secret\"}}]'\n"
        f'HOSHINO_SELF_ID={PRODUCTION_SELF_ID}\n',
        encoding='utf-8',
    )
    return deploy, idmap


def _rehearse_import(sandbox: Path, source: Path, target: Path,
                     *, apply: bool) -> tuple[dict[str, int], str]:
    env = os.environ.copy()
    env['HOME'] = str(sandbox / 'home')
    command = [
        sys.executable, str(REPO_ROOT / 'scripts' / 'nb2' / 'import_idmap.py'),
        '--db', str(source), '--target', str(target),
        '--apply' if apply else '--dry-run',
    ]
    result = _run(command, cwd=REPO_ROOT, timeout=300, env=env)
    if result.returncode != 0:
        raise RehearseError(
            f'导入器退出 {result.returncode}：{result.stderr.strip()[-500:] or result.stdout.strip()[-500:]}')
    match = IMPORT_PLAN_RE.search(result.stdout)
    if not match:
        raise RehearseError('导入器输出里没有计划行：' + result.stdout.strip()[-500:])
    plan = {
        'imports': int(match.group(1)),
        'dropped': int(match.group(2)),
        'overrides': int(match.group(3)),
        'groups': 0,
    }
    group_match = GROUP_SEED_RE.search(result.stdout)
    if group_match:
        plan['groups'] = int(group_match.group(1))
    return plan, result.stdout


def _count(target: Path, table: str) -> int:
    connection = sqlite3.connect(target)
    try:
        return connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
    finally:
        connection.close()


def rehearse(ctx: CheckContext, args) -> int:
    parent = Path(args.workdir).expanduser().resolve() if args.workdir else None
    if parent is not None:
        parent.mkdir(parents=True, exist_ok=True)
    sandbox = Path(tempfile.mkdtemp(prefix='nb2-cutover-', dir=None if parent is None else str(parent)))
    (sandbox / 'home').mkdir()
    (sandbox / 'backup').mkdir()
    fixture = Path(args.fixture).expanduser().resolve()
    started = time.perf_counter()
    results: list[tuple[str, str, str, float]] = []

    def step(step_id: str, title: str, action) -> None:
        begin = time.perf_counter()
        try:
            detail = action()
        except RehearseError:
            raise
        except Exception as exc:  # 子进程超时、OSError 等同样要留住沙箱
            raise RehearseError(f'{step_id} {title} 出错：{exc}') from exc
        results.append((step_id, title, detail, time.perf_counter() - begin))

    print('演练：备份 → 导入（dry-run / apply）→ 回滚（临时目录，不碰生产）')
    print(f'沙箱目录：{sandbox}')
    try:
        deploy, live_idmap = _make_deploy_tree(sandbox, fixture)
        backup = sandbox / 'backup'
        target = sandbox / 'home' / '.hoshino' / 'nb2-identity.sqlite3'
        target.parent.mkdir(parents=True, exist_ok=True)
        head_result = _run(['git', '-C', ctx.root, 'rev-parse', 'HEAD'], timeout=30)
        head = head_result.stdout.strip() if head_result.returncode == 0 else None

        def freeze():
            _copy_tracked(deploy, backup)
            manifest = {
                'tag': FREEZE_TAG,
                'head': head,
                'files': _tracked_hashes(backup),
                'note': '演练模拟：未在真实仓库打 tag',
            }
            (backup / 'manifest.json').write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            (backup / 'tag.txt').write_text(f'{FREEZE_TAG} {head or ""}\n', encoding='utf-8')
            if _tracked_hashes(deploy) != manifest['files']:
                raise RehearseError('备份后校验和不一致')
            return (f'config {sum(1 for key in manifest["files"] if key.startswith("hoshino/config"))} 文件、'
                    f'data.db、idmap、.env 已备份；HEAD {head[:7] if head else "非 git 目录"}')

        step('R1', '冻结与备份', freeze)

        def dry_run():
            plan, _output = _rehearse_import(sandbox, live_idmap, target, apply=False)
            if target.exists():
                raise RehearseError('--dry-run 之后目标库被创建了')
            return (f'计划 将导入 {plan["imports"]} 条、丢弃 {plan["dropped"]} 条、'
                    f'override {plan["overrides"]} 条；目标库未创建')

        step('R2', '导入 dry-run（不写库）', dry_run)

        def apply():
            plan, output = _rehearse_import(sandbox, live_idmap, target, apply=True)
            identities = _count(target, 'identities')
            overrides = _count(target, 'overrides')
            groups = _count(target, 'group_registry')
            # 导入器会把 DEFAULT_OVERRIDES 一并写入（即使快照里没有该 openid），
            # 所以 override 期望值取 apply 汇总里的“override N 条；群注册表”，
            # 而不是 dry-run 计划里的“override N 条”（后者只数命中的 pin）。
            written = re.search(r'override (\d+) 条；群注册表', output)
            if not written:
                raise RehearseError('apply 输出里没有 override 汇总行')
            expected_overrides = int(written.group(1))
            if identities != plan['imports']:
                raise RehearseError(f'identities={identities} ≠ 计划 {plan["imports"]}')
            if overrides != expected_overrides:
                raise RehearseError(f'overrides={overrides} ≠ 写入报告 {expected_overrides}')
            if groups != plan['groups']:
                raise RehearseError(f'group_registry={groups} ≠ 计划 {plan["groups"]}')
            return (f'identities={identities}、overrides={overrides}、groups={groups}；'
                    f'与 dry-run/apply 报告一致（生产窗口期望 42+补采数/1/群数）')

        step('R3', '导入 apply 与校验', apply)

        def rollback():
            quarantine = sandbox / 'quarantine'
            quarantine.mkdir()
            if target.exists():
                shutil.move(str(target), str(quarantine / target.name))
            _restore_tracked(backup, deploy)
            manifest = json.loads((backup / 'manifest.json').read_text(encoding='utf-8'))
            if _tracked_hashes(deploy) != manifest['files']:
                raise RehearseError('回滚后 sha256 与备份清单不一致')
            if target.exists():
                raise RehearseError('回滚后 nb2 身份库仍存在')
            point = manifest.get('head')
            if point:
                exists = _run(['git', '-C', ctx.root, 'cat-file', '-e', f'{point}^{{commit}}'], timeout=30)
                if exists.returncode != 0:
                    raise RehearseError(f'回滚点 {point} 在仓库里不存在')
            return (f'备份 sha256 全部一致；nb2 身份库已移出；'
                    f'回滚点 {point[:7] if point else "未校验（非 git）"} 存在；'
                    f'旧栈恢复命令见 S14')

        step('R4', '回滚到冻结前状态', rollback)
    except RehearseError as exc:
        print(f'[FAIL] 演练中断：{exc}')
        print(f'沙箱保留供排查：{sandbox}')
        return 1

    elapsed = time.perf_counter() - started
    for step_id, title, detail, seconds in results:
        print(f'[PASS] {step_id} {title}（{seconds:.2f}s）：{detail}')
    print(f'演练通过：{len(results)} 步 / 总耗时 {elapsed:.2f}s（目标 ≤ 1 小时）')
    if args.keep:
        print(f'沙箱保留：{sandbox}')
    else:
        shutil.rmtree(sandbox, ignore_errors=True)
        print('沙箱已清理（加 --keep 保留）')
    return 0


# --------------------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='nb2 切流工具：清单 / 预检 / 沙箱演练（不执行真实切流）。')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--list', action='store_true', help='打印分步 checklist（默认）')
    mode.add_argument('--check', action='store_true', help='只做预检')
    mode.add_argument('--rehearse', action='store_true', help='临时目录演练备份/导入/回滚')
    parser.add_argument('--root', type=Path, default=DEFAULT_ROOT,
                        help='部署根目录（默认主 checkout %(default)s）')
    parser.add_argument('--venv-python', type=Path, default=None,
                        help='nb2 venv python（默认 <root>/.venv-nb2/bin/python）')
    parser.add_argument('--old-venv', type=Path, default=None,
                        help='回滚用旧 venv python（默认 <root>/.venv/bin/python）')
    parser.add_argument('--env-file', type=Path, default=None,
                        help='生产 .env（默认 <root>/.env）')
    parser.add_argument('--idmap-source', type=Path, default=DEFAULT_IDMAP_SOURCE,
                        help='Gensokyo idmap-identity.db（默认生产路径）')
    parser.add_argument('--identity-db', type=Path, default=None,
                        help='nb2 身份库（默认 ~/.hoshino/nb2-identity.sqlite3）')
    parser.add_argument('--fixture', type=Path, default=FIXTURE_IDMAP,
                        help='演练用合成 idmap bbolt（默认 tests/fixtures 里的 9 条样本）')
    parser.add_argument('--workdir', type=Path, default=None,
                        help='演练沙箱父目录（默认系统临时目录）')
    parser.add_argument('--keep', action='store_true', help='演练结束后保留沙箱目录')
    return parser


def build_context(args) -> CheckContext:
    root = Path(args.root).expanduser().resolve()
    return CheckContext(
        root=root,
        venv_python=Path(args.venv_python or root / '.venv-nb2' / 'bin' / 'python').expanduser(),
        old_venv=Path(args.old_venv or root / '.venv' / 'bin' / 'python').expanduser(),
        idmap_source=Path(args.idmap_source).expanduser(),
        identity_db=Path(args.identity_db or Path.home() / '.hoshino' / 'nb2-identity.sqlite3').expanduser(),
        env_file=Path(args.env_file or root / '.env').expanduser(),
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    ctx = build_context(args)

    if args.rehearse:
        return rehearse(ctx, args)
    if args.check:
        results = run_checks(ctx)
        print(render_checks(results))
        return 1 if any(item.status == FAIL for item in results) else 0
    print(render_checklist())
    return 0


if __name__ == '__main__':
    sys.exit(main())
