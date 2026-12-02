"""openid ↔ vuin 的持久映射（SQLite）。

数据模型（与 ticket 10 的约定一致）：

- `identities(openid TEXT PRIMARY KEY, vuin INTEGER UNIQUE, type TEXT, source TEXT)`
  —— 正向表就是身份表；`type` 取 `group` / `group_private` / `NULL`（未知）。
- `overrides(openid TEXT PRIMARY KEY, vuin INTEGER, note TEXT)`
  —— **身份锚定**（pin）：显式把 openid 固定到指定 vuin，优先于算法。
- `group_registry(openid TEXT PRIMARY KEY, vuin INTEGER UNIQUE, source TEXT, added_at TEXT)`
  —— **群注册表**种子；导入的群身份先落在这里，后续事件只做追加（06/13 消费）。
- `claim_codes(code TEXT PRIMARY KEY, target_vuin INTEGER, created_at TEXT,
  expires_at TEXT, used_at TEXT)` —— **认领码**（ticket 11）：一次性把 VOID 的
  openid 锚定到 `target_vuin`；`used_at` 非空即已核销。

分配规则（`docs/nb2-idmap-gensokyo.md` §2、§7）：

1. 先查正向表与 override；都没有才用 `algorithm` 分配（默认 Gensokyo md5）。
2. 默认算法的候选从 9 位递增到 18 位；以“该 vuin 是否已被占用”为判据，占用包括反向表
   （`identities.vuin`）与 override 预留的 vuin。
3. 候选耗尽仍冲突则报错——绝不静默换算法。

本模块假定单线程（nb2 是单 asyncio 事件循环）；sqlite 连接不跨线程共享。
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .algorithm import IdAlgorithm, ensure_algorithm

DEFAULT_DB_PATH = Path(os.path.expanduser('~/.hoshino/nb2-identity.sqlite3'))

TYPE_GROUP = 'group'
TYPE_GROUP_PRIVATE = 'group_private'

SOURCE_ALGORITHM = 'algorithm'
SOURCE_OVERRIDE = 'override'
SOURCE_IMPORTED = 'gensokyo'
SOURCE_CLAIM = 'claim'

_SCHEMA = """
CREATE TABLE IF NOT EXISTS identities (
    openid TEXT PRIMARY KEY,
    vuin INTEGER NOT NULL UNIQUE,
    type TEXT,
    source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS overrides (
    openid TEXT PRIMARY KEY,
    vuin INTEGER NOT NULL,
    note TEXT
);

CREATE INDEX IF NOT EXISTS overrides_vuin_idx ON overrides (vuin);

CREATE TABLE IF NOT EXISTS group_registry (
    openid TEXT PRIMARY KEY,
    vuin INTEGER NOT NULL UNIQUE,
    source TEXT NOT NULL,
    added_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS claim_codes (
    code TEXT PRIMARY KEY,
    target_vuin INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);

CREATE INDEX IF NOT EXISTS claim_codes_vuin_idx ON claim_codes (target_vuin);
"""


class IdentityConflictError(RuntimeError):
    """映射冲突：同一 openid 换 vuin、同一 vuin 被两个 openid 占用，或 pin 冲突。"""


@dataclass(frozen=True)
class Identity:
    openid: str
    vuin: int
    type: str | None
    source: str


@dataclass(frozen=True)
class ClaimCode:
    """一行认领码；时间都是带时区的 datetime（落库为 ISO 文本）。"""

    code: str
    target_vuin: int
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None = None


class IdentityStore:
    """身份映射表。`path` 不存在时自动建库并建表。

    `algorithm` 只负责产出候选（见 :class:`hoshino.identity.algorithm.IdAlgorithm`）；
    缺省是 Gensokyo 的 md5 算法。判重仍由本类用反向表与 override 完成。
    """

    def __init__(self, path: str | os.PathLike[str] = DEFAULT_DB_PATH, *,
                 algorithm: IdAlgorithm | None = None):
        self.algorithm = ensure_algorithm(algorithm)
        self.path = Path(path).expanduser()
        if self.path.parent and not self.path.parent.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute('PRAGMA busy_timeout = 5000')
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # ------------------------------------------------------------------ 查询

    def get_identity(self, openid: str) -> Identity | None:
        row = self._conn.execute(
            'SELECT openid, vuin, type, source FROM identities WHERE openid = ?',
            (openid,)).fetchone()
        return _identity(row) if row is not None else None

    def vuin_to_openid(self, vuin: int) -> str | None:
        row = self._conn.execute(
            'SELECT openid FROM identities WHERE vuin = ?', (int(vuin),)).fetchone()
        return row['openid'] if row is not None else None

    def is_group(self, vuin: int) -> bool:
        row = self._conn.execute(
            'SELECT 1 FROM identities WHERE vuin = ? AND type = ?',
            (int(vuin), TYPE_GROUP)).fetchone()
        return row is not None

    def get_override(self, openid: str) -> int | None:
        row = self._conn.execute(
            'SELECT vuin FROM overrides WHERE openid = ?', (openid,)).fetchone()
        return int(row['vuin']) if row is not None else None

    def override_openid_for(self, vuin: int) -> str | None:
        """返回 override 预留了 ``vuin`` 的 openid；没有被预留时返回 None。"""
        return self._override_owner(vuin)

    def is_known_group(self, openid: str) -> bool:
        row = self._conn.execute(
            'SELECT 1 FROM group_registry WHERE openid = ?', (openid,)).fetchone()
        return row is not None

    def group_openids(self) -> list[str]:
        rows = self._conn.execute(
            'SELECT openid FROM group_registry ORDER BY openid').fetchall()
        return [row['openid'] for row in rows]

    def get_claim_code(self, code: str) -> ClaimCode | None:
        row = self._conn.execute(
            'SELECT code, target_vuin, created_at, expires_at, used_at '
            'FROM claim_codes WHERE code = ?', (code,)).fetchone()
        return _claim_code(row) if row is not None else None

    def claim_code_count(self) -> int:
        row = self._conn.execute('SELECT COUNT(*) AS n FROM claim_codes').fetchone()
        return int(row['n'])

    # ------------------------------------------------------------------ 写入

    def set_override(self, openid: str, vuin: int, note: str | None = None) -> None:
        """写一条身份锚定；只写 override 表，身份行在真正需要时再落库。"""
        with self._conn:
            self._conn.execute(
                'INSERT INTO overrides (openid, vuin, note) VALUES (?, ?, ?) '
                'ON CONFLICT(openid) DO UPDATE SET vuin = excluded.vuin, note = excluded.note',
                (openid, int(vuin), note))

    def add_identity(self, openid: str, vuin: int, *, type: str | None = None,
                     source: str = SOURCE_ALGORITHM) -> bool:
        """写入一条导入/分配结果；已存在且一致时返回 False（幂等）。"""
        vuin = int(vuin)
        existing = self.get_identity(openid)
        if existing is not None:
            if existing.vuin != vuin:
                raise IdentityConflictError(
                    f'openid {openid!r} 已映射到 {existing.vuin}，拒绝改成 {vuin}')
            if type is not None and existing.type != type:
                with self._conn:
                    self._conn.execute(
                        'UPDATE identities SET type = ? WHERE openid = ?', (type, openid))
            return False

        owner = self.vuin_to_openid(vuin)
        if owner is not None and owner != openid:
            raise IdentityConflictError(f'vuin {vuin} 已属于 {owner!r}')
        reserved = self._override_owner(vuin)
        if reserved is not None and reserved != openid:
            raise IdentityConflictError(f'vuin {vuin} 已被 {reserved!r} 的 override 预留')

        with self._conn:
            self._conn.execute(
                'INSERT INTO identities (openid, vuin, type, source) VALUES (?, ?, ?, ?)',
                (openid, vuin, type, source))
        return True

    def seed_group(self, openid: str, *, source: str = SOURCE_IMPORTED) -> bool:
        """把一条 `type=group` 的身份登记进群注册表；返回是否新增。"""
        identity = self.get_identity(openid)
        if identity is None:
            raise IdentityConflictError(f'openid {openid!r} 还没有身份，无法登记为群')
        if identity.type != TYPE_GROUP:
            raise IdentityConflictError(
                f'openid {openid!r} 的 type 是 {identity.type!r}，不是群身份')
        with self._conn:
            cursor = self._conn.execute(
                'INSERT OR IGNORE INTO group_registry (openid, vuin, source, added_at) '
                'VALUES (?, ?, ?, ?)',
                (openid, identity.vuin, source, _now()))
        return cursor.rowcount > 0

    # ------------------------------------------------------------- 认领码

    def add_claim_code(self, code: str, target_vuin: int, *,
                       created_at: datetime, expires_at: datetime) -> bool:
        """登记一条认领码；`code` 已存在时返回 False（调用方负责重试）。"""
        with self._conn:
            cursor = self._conn.execute(
                'INSERT OR IGNORE INTO claim_codes '
                '(code, target_vuin, created_at, expires_at, used_at) '
                'VALUES (?, ?, ?, ?, NULL)',
                (code, int(target_vuin), _iso(created_at), _iso(expires_at)))
        return cursor.rowcount > 0

    def mark_claim_code_used(self, code: str, *, used_at: datetime) -> bool:
        """核销认领码；返回是否真正改到一行（已核销的码返回 False）。"""
        with self._conn:
            cursor = self._conn.execute(
                'UPDATE claim_codes SET used_at = ? WHERE code = ? AND used_at IS NULL',
                (_iso(used_at), code))
        return cursor.rowcount > 0

    def claim_identity(self, openid: str, vuin: int, *, note: str | None = None) -> bool:
        """把 `openid` 锚定到 `vuin`（认领码核销用）。

        与 :meth:`add_identity` 的区别：允许覆盖**算法分配**的旧 vuin（VOID 的
        openid 在首条事件时已被自动分配），并原子地写入 override。导入 / pin /
        认领过的身份不允许被换号；目标 vuin 属于别的 openid 时报冲突。
        """
        vuin = int(vuin)
        existing = self.get_identity(openid)
        if existing is not None:
            if existing.type == TYPE_GROUP:
                raise IdentityConflictError(f'openid {openid!r} 是群身份，不能认领')
            if existing.source != SOURCE_ALGORITHM:
                raise IdentityConflictError(
                    f'openid {openid!r} 已有 {existing.source} 身份 {existing.vuin}，'
                    f'拒绝认领')
        owner = self.vuin_to_openid(vuin)
        if owner is not None and owner != openid:
            raise IdentityConflictError(f'vuin {vuin} 已属于 {owner!r}')
        reserved = self._override_owner(vuin)
        if reserved is not None and reserved != openid:
            raise IdentityConflictError(f'vuin {vuin} 已被 {reserved!r} 的 override 预留')

        identity_type = existing.type if existing is not None else None
        with self._conn:
            self._conn.execute('DELETE FROM identities WHERE openid = ?', (openid,))
            self._conn.execute(
                'INSERT INTO identities (openid, vuin, type, source) VALUES (?, ?, ?, ?)',
                (openid, vuin, identity_type, SOURCE_CLAIM))
            self._conn.execute(
                'INSERT INTO overrides (openid, vuin, note) VALUES (?, ?, ?) '
                'ON CONFLICT(openid) DO UPDATE SET vuin = excluded.vuin, '
                'note = excluded.note',
                (openid, vuin, note))
        return True

    # ------------------------------------------------------------------ 分配

    def openid_to_vuin(self, openid: str, *, create: bool = True) -> int | None:
        """返回 openid 的 vuin；`create=False` 时只查不建。"""
        identity = self.get_identity(openid)
        if identity is not None:
            return identity.vuin

        override = self.get_override(openid)
        if override is not None:
            owner = self.vuin_to_openid(override)
            if owner is not None and owner != openid:
                raise IdentityConflictError(
                    f'override 目标 vuin {override} 已属于 {owner!r}')
            if not create:
                return override
            self.add_identity(openid, override, source=SOURCE_OVERRIDE)
            return override

        if not create:
            return None

        vuin = self._allocate(openid)
        self.add_identity(openid, vuin, source=SOURCE_ALGORITHM)
        return vuin

    def register_group(self, openid: str, *, create: bool = True) -> int | None:
        """群身份入口：确保身份存在、标记 `type=group` 并登记群注册表。"""
        identity = self.get_identity(openid)
        if identity is not None and identity.type not in (None, TYPE_GROUP):
            raise IdentityConflictError(
                f'openid {openid!r} 已登记为 {identity.type!r}，不能再当群')
        vuin = self.openid_to_vuin(openid, create=create)
        if vuin is None:
            return None
        self.add_identity(openid, vuin, type=TYPE_GROUP)
        self.seed_group(openid, source='event')
        return vuin

    # ------------------------------------------------------------------ 内部

    def _allocate(self, openid: str) -> int:
        for candidate in self.algorithm.candidates(openid):
            if not self._vuin_taken(candidate, exclude_openid=openid):
                return candidate
        raise IdentityConflictError(
            f'openid {openid!r} 的候选 vuin 全部冲突'
            f'（算法 {type(self.algorithm).__name__}）')

    def _vuin_taken(self, vuin: int, *, exclude_openid: str) -> bool:
        if self.vuin_to_openid(vuin) is not None:
            return True
        owner = self._override_owner(vuin)
        return owner is not None and owner != exclude_openid

    def _override_owner(self, vuin: int) -> str | None:
        row = self._conn.execute(
            'SELECT openid FROM overrides WHERE vuin = ?', (int(vuin),)).fetchone()
        return row['openid'] if row is not None else None

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None  # type: ignore[assignment]

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        self.close()


def _identity(row: sqlite3.Row) -> Identity:
    return Identity(openid=row['openid'], vuin=int(row['vuin']),
                    type=row['type'], source=row['source'])


def _claim_code(row: sqlite3.Row) -> ClaimCode:
    return ClaimCode(
        code=row['code'],
        target_vuin=int(row['target_vuin']),
        created_at=datetime.fromisoformat(row['created_at']),
        expires_at=datetime.fromisoformat(row['expires_at']),
        used_at=(datetime.fromisoformat(row['used_at'])
                 if row['used_at'] is not None else None),
    )


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec='seconds')


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')
