"""Gensokyo `idmap-identity.db` → nb2 身份映射表的导入器。

流程（`docs/nb2-idmap-gensokyo.md` §7）：

1. 把 bbolt 文件复制到临时目录再读（源文件只读，绝不打开、绝不写）。
2. 解析 `ids` / `config` 两个 bucket。
3. 剔除 4 条数字孤儿（key 是 C2C 用户的 vuin，value 是其二次 hash，不是 openid）。
4. 应用 override（**身份锚定**）：默认没有硬编码；切流时用 `--override OPENID=VUIN` 传入。
5. 按 `config` 桶的 `<vuin>:type` 写 `type`；`type=group` 的身份写进群注册表种子。
6. `--dry-run` 只输出计划；`--apply` 落 SQLite。两边共用同一份 `ImportPlan`。

计数口径：`将导入 N 条` 指快照里的 32 位 hex openid 数（含 pin）；`丢弃 M 条` 指数字孤儿；
`override K 条` 指快照中命中 override 的 openid 数。
"""

from __future__ import annotations

import hashlib
import re
import shutil
import sqlite3
import struct
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .algorithm import IdAlgorithm, ensure_algorithm
from .bbolt import BboltError, read_buckets
from .store import (
    SOURCE_IMPORTED,
    SOURCE_OVERRIDE,
    IdentityConflictError,
    IdentityStore,
)

# 不在公开仓库里硬编码任何真实 openid/QQ；切流时通过 --override 传入。
DEFAULT_OVERRIDES: dict[str, int] = {}

OVERRIDE_NOTE = 'Gensokyo idmap 导入（身份锚定）'

OPENID_PATTERN = re.compile(r'^[0-9A-Fa-f]{32}$')
NUMERIC_PATTERN = re.compile(r'^[0-9]+$')

REVERSE_PREFIX = 'row-'
TYPE_SUFFIX = ':type'
PERMIT_SUFFIX = ':permit_receive_all_qq_group_messages'

TYPE_UNKNOWN_LABEL = '未知'


class SnapshotError(ValueError):
    """快照结构不符合 Gensokyo 的已知布局。"""


@dataclass(frozen=True)
class Snapshot:
    """从 bbolt 快照解析出的只读事实。"""

    entries: dict[str, int] = field(default_factory=dict)          # 正向 key → 原始 vuin
    reverse: dict[int, str] = field(default_factory=dict)          # row-<vuin> → 原始 key
    types: dict[int, str] = field(default_factory=dict)            # config 的 <vuin>:type
    permits: set[str] = field(default_factory=set)                 # 已开全量消息的群 openid
    sha256: str = ''
    source: str = ''


@dataclass(frozen=True)
class PlannedIdentity:
    openid: str
    vuin: int
    source: str
    type: str | None
    pinned: bool


@dataclass(frozen=True)
class ImportPlan:
    valid: list[PlannedIdentity]
    dropped: list[tuple[str, int]]
    override_targets: list[tuple[str, int]]
    overrides_applied: list[tuple[str, int, int]]
    unmatched_types: list[tuple[int, str]]
    reverse_missing: list[str]
    reverse_mismatch: list[str]
    algorithm_checked: int
    algorithm_mismatch: list[str]
    conflicts: list[str]
    type_counts: Counter
    source: str = ''
    sha256: str = ''

    @property
    def importable_count(self) -> int:
        return len(self.valid)

    @property
    def dropped_count(self) -> int:
        return len(self.dropped)

    @property
    def override_count(self) -> int:
        return len(self.overrides_applied)

    @property
    def group_count(self) -> int:
        return sum(1 for item in self.valid if item.type == 'group')


@dataclass(frozen=True)
class ApplyReport:
    inserted: int
    unchanged: int
    overrides_written: int
    groups_seeded: int


# ---------------------------------------------------------------------- 读取


def read_snapshot(path: str | Path) -> Snapshot:
    """只读复制 `path` 后解析；源文件不会被打开写入，也不会被 bbolt 加锁。"""
    source = Path(path).expanduser()
    if not source.is_file():
        raise SnapshotError(f'找不到 bbolt 快照：{source}')
    with tempfile.TemporaryDirectory(prefix='nb2-idmap-') as tmpdir:
        copy = Path(tmpdir) / 'snapshot.db'
        shutil.copyfile(source, copy)
        data = copy.read_bytes()
    return parse_snapshot(data, source=str(source))


def parse_snapshot(data: bytes, *, source: str = '<memory>') -> Snapshot:
    try:
        buckets = read_buckets(data)
    except BboltError as exc:
        raise SnapshotError(f'无法解析 bbolt 快照 {source}: {exc}') from exc

    ids = buckets.get('ids')
    if ids is None:
        raise SnapshotError(f'快照 {source} 缺少 ids bucket')

    entries: dict[str, int] = {}
    reverse: dict[int, str] = {}
    for raw_key, raw_value in ids.items():
        key = _decode(raw_key, 'ids key', source)
        if key.startswith(REVERSE_PREFIX):
            suffix = key[len(REVERSE_PREFIX):]
            if not NUMERIC_PATTERN.fullmatch(suffix):
                raise SnapshotError(f'ids 反向 key 不是 row-<数字>：{key!r}（{source}）')
            reverse[int(suffix)] = _decode(raw_value, f'{key} 的值', source)
            continue
        if len(raw_value) != 8:
            raise SnapshotError(
                f'ids 正向条目 {key!r} 的值不是 8 字节 int64（{source}）')
        vuin = struct.unpack('>q', raw_value)[0]
        if vuin <= 0:
            raise SnapshotError(f'ids 正向条目 {key!r} 的 vuin 非正数：{vuin}（{source}）')
        entries[key] = vuin

    types: dict[int, str] = {}
    permits: set[str] = set()
    for raw_key, raw_value in (buckets.get('config') or {}).items():
        key = _decode(raw_key, 'config key', source)
        value = _decode(raw_value, f'config[{key}]', source)
        if key.endswith(TYPE_SUFFIX):
            vuin_text = key[:-len(TYPE_SUFFIX)]
            if not NUMERIC_PATTERN.fullmatch(vuin_text):
                raise SnapshotError(f'config type key 不是 <vuin>:type：{key!r}（{source}）')
            types[int(vuin_text)] = value
        elif key.endswith(PERMIT_SUFFIX):
            permits.add(key[:-len(PERMIT_SUFFIX)])

    return Snapshot(entries=entries, reverse=reverse, types=types, permits=permits,
                    sha256=hashlib.sha256(data).hexdigest(), source=source)


def _decode(raw: bytes, label: str, source: str) -> str:
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise SnapshotError(f'{label} 不是 UTF-8 文本（{source}）') from exc


# ---------------------------------------------------------------------- 计划


def _produces(algorithm: IdAlgorithm, openid: str, vuin: int) -> bool:
    """快照值是否在该算法的候选序列内（pin 不参与）。"""
    return any(candidate == vuin for candidate in algorithm.candidates(openid))


def build_plan(snapshot: Snapshot, overrides: dict[str, int] | None = None, *,
               algorithm: IdAlgorithm | None = None) -> ImportPlan:
    """把快照事实折成导入计划；不接触目标库。

    `algorithm` 缺省是 Gensokyo md5，与 `IdentityStore` 用的是同一套接缝；
    快照值只做“是否在候选序列内”的漂移检查，落库仍以快照为准。
    """
    algorithm = ensure_algorithm(algorithm)
    merged_overrides = {**DEFAULT_OVERRIDES, **(overrides or {})}

    dropped: list[tuple[str, int]] = []
    forward: dict[str, int] = {}
    for key, vuin in snapshot.entries.items():
        if OPENID_PATTERN.fullmatch(key):
            # 32 位 hex 一律是 openid——哪怕它恰好全由数字组成。
            forward[key] = vuin
        elif NUMERIC_PATTERN.fullmatch(key):
            # 数字孤儿：C2C 用户的 vuin 被当成 openid 再 hash 了一次，必须丢弃。
            dropped.append((key, vuin))
        else:
            raise SnapshotError(
                f'未知的 ids key 形状：{key!r}——若是 idmap_isolation 的 <uin>:<openid>，'
                '当前导入器不支持')

    conflicts: list[str] = []
    valid: list[PlannedIdentity] = []
    seen_vuins: dict[int, str] = {}
    for openid in sorted(forward):
        raw_vuin = forward[openid]
        pinned = openid in merged_overrides
        vuin = merged_overrides[openid] if pinned else raw_vuin
        if vuin <= 0:
            conflicts.append(f'vuin {vuin} 非正数（openid 尾号 {openid[-6:]}）')
        elif vuin in seen_vuins:
            conflicts.append(
                f'vuin {vuin} 被多个身份占用：…{seen_vuins[vuin][-6:]} / …{openid[-6:]}')
        seen_vuins.setdefault(vuin, openid)
        valid.append(PlannedIdentity(
            openid=openid, vuin=vuin,
            source=SOURCE_OVERRIDE if pinned else SOURCE_IMPORTED,
            type=snapshot.types.get(vuin), pinned=pinned))

    override_targets = sorted(merged_overrides.items())
    override_vuins: dict[int, str] = {}
    for openid, vuin in override_targets:
        if vuin in override_vuins:
            conflicts.append(f'override 目标 vuin {vuin} 被多条 pin 占用')
        override_vuins.setdefault(vuin, openid)

    overrides_applied = [
        (item.openid, forward[item.openid], item.vuin)
        for item in valid if item.pinned
    ]

    type_counts: Counter = Counter()
    for item in valid:
        type_counts[item.type or TYPE_UNKNOWN_LABEL] += 1

    # 用同一算法复算快照值：pin 之外必须落在候选序列内，否则说明算法漂移。
    algorithm_checked = 0
    algorithm_mismatch: list[str] = []
    for item in valid:
        if item.pinned:
            continue
        algorithm_checked += 1
        if not _produces(algorithm, item.openid, forward[item.openid]):
            algorithm_mismatch.append(item.openid)

    unmatched_types = sorted(
        (vuin, type_name) for vuin, type_name in snapshot.types.items()
        if vuin not in seen_vuins)

    reverse_values = set(snapshot.reverse.values())
    reverse_missing = [item.openid for item in valid if item.openid not in reverse_values]
    reverse_mismatch = [
        item.openid for item in valid
        if snapshot.reverse.get(forward[item.openid]) != item.openid
    ]

    return ImportPlan(
        valid=valid, dropped=dropped, override_targets=override_targets,
        overrides_applied=overrides_applied, unmatched_types=unmatched_types,
        reverse_missing=reverse_missing, reverse_mismatch=reverse_mismatch,
        algorithm_checked=algorithm_checked, algorithm_mismatch=algorithm_mismatch,
        conflicts=conflicts, type_counts=type_counts,
        source=snapshot.source, sha256=snapshot.sha256)


def format_plan(plan: ImportPlan) -> str:
    lines = [
        f'来源: {plan.source}（sha256={plan.sha256[:12]}…）',
        f'将导入 {plan.importable_count} 条、丢弃 {plan.dropped_count} 条、'
        f'override {plan.override_count} 条',
        f"类型分布: group={plan.type_counts.get('group', 0)}, "
        f"group_private={plan.type_counts.get('group_private', 0)}, "
        f"未知={plan.type_counts.get(TYPE_UNKNOWN_LABEL, 0)}；"
        f'群注册表种子 {plan.group_count} 条',
        f'反向校验: {plan.importable_count - len(plan.reverse_missing)}/'
        f'{plan.importable_count} 条可反查',
    ]
    if plan.algorithm_checked:
        lines.append(
            f'算法复现: {plan.algorithm_checked - len(plan.algorithm_mismatch)}/'
            f'{plan.algorithm_checked} 条与快照一致（pin 不参与）')
    if plan.overrides_applied:
        targets = '、'.join(str(target) for _openid, _raw, target in plan.overrides_applied)
        lines.append(f'override 目标 vuin: {targets}')
    if plan.unmatched_types:
        detail = '、'.join(f'vuin {vuin}={type_name}'
                           for vuin, type_name in plan.unmatched_types)
        lines.append(f'config 中有 {len(plan.unmatched_types)} 条 type 无对应身份：{detail}')
    if plan.reverse_mismatch:
        lines.append(f'反向校验告警: {len(plan.reverse_mismatch)} 条 openid 的 row- 值不一致')
    if plan.algorithm_mismatch:
        tails = '、'.join(openid[-6:] for openid in plan.algorithm_mismatch[:5])
        lines.append(f'算法漂移告警: {len(plan.algorithm_mismatch)} 条快照值不在候选序列内'
                     f'（…{tails}）')
    for conflict in plan.conflicts:
        lines.append(f'冲突: {conflict}')
    return '\n'.join(lines)


# ---------------------------------------------------------------------- 落库


def apply_plan(store: IdentityStore, plan: ImportPlan) -> ApplyReport:
    """把计划写入 `store`；有冲突时整体拒绝（不写任何一行）。"""
    if plan.conflicts:
        raise IdentityConflictError('导入计划存在冲突：\n' + '\n'.join(plan.conflicts))

    inserted = unchanged = 0
    for item in plan.valid:
        if store.add_identity(item.openid, item.vuin, type=item.type, source=item.source):
            inserted += 1
        else:
            unchanged += 1

    for openid, vuin in plan.override_targets:
        store.set_override(openid, vuin, note=OVERRIDE_NOTE)

    groups_seeded = 0
    for item in plan.valid:
        if item.type == 'group' and store.seed_group(item.openid, source=SOURCE_IMPORTED):
            groups_seeded += 1

    return ApplyReport(inserted=inserted, unchanged=unchanged,
                       overrides_written=len(plan.override_targets),
                       groups_seeded=groups_seeded)


def load_overrides(db_path: str | Path) -> dict[str, int]:
    """只读读取目标库已有的 override（ticket 11 采集的 pin 会在重跑导入时生效）。"""
    path = Path(db_path).expanduser()
    if not path.is_file():
        return {}
    try:
        connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    except sqlite3.Error:
        return {}
    try:
        rows = connection.execute('SELECT openid, vuin FROM overrides').fetchall()
    except sqlite3.Error:
        return {}
    finally:
        connection.close()
    return {openid: int(vuin) for openid, vuin in rows}


def dump_ids_tsv(snapshot: Snapshot) -> str:
    """按 Gensokyo dump 的形状输出 `ids` bucket，便于和线上快照逐行 diff。"""
    lines = [f'{key}\tI:{vuin}' for key, vuin in snapshot.entries.items()]
    lines += [f'{REVERSE_PREFIX}{vuin}\tS:{key}'
              for vuin, key in snapshot.reverse.items()]
    return '\n'.join(sorted(lines)) + '\n'
