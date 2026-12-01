"""把 nb1 形状配置里的真实 QQ 号重键成 **vuin**（ticket 11）。

规则见 spec §5.2：``SUPERUSERS`` / ``BLACK_LIST`` / ``WHITE_LIST`` 只允许写
vuin。本模块只做四件事：

1. **解析**：``.py`` 用 ``ast`` 读字面量（绝不执行配置代码），``.json`` 用
   ``json``；拿到每个键的容器、元素与源码行号。
2. **判类**：身份库里已有的 vuin（identities / overrides）保留；已发未用认领码
   的目标 vuin 也保留（等用户 ``/注册``）；其余交给显式映射表；再剩下的就是
   **无法映射**（需要采集/pin 或发认领码）。
3. **改写**：只替换有映射的容器字面量，其余行原样保留；重复值合并。
4. **落盘**：调用方负责写**副本**；本模块不接触任何真实配置。

身份库一律以只读 URI 打开（``mode=ro``），不会建库、不会写库。
"""

from __future__ import annotations

import ast
import json
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

__all__ = [
    'ALREADY_VUIN',
    'CLAIM_PENDING',
    'CONFIG_KEYS',
    'MAPPED',
    'RekeyError',
    'RekeyPlan',
    'ReservedVuins',
    'UNMAPPED',
    'build_plan',
    'format_plan',
    'load_mapping',
    'load_reserved_vuins',
    'merge_mappings',
    'parse_config',
    'render',
]

CONFIG_KEYS = ('SUPERUSERS', 'BLACK_LIST', 'WHITE_LIST')

ALREADY_VUIN = 'already-vuin'
CLAIM_PENDING = 'claim-pending'
MAPPED = 'mapped'
UNMAPPED = 'unmapped'

_STATUS_LABELS = {
    ALREADY_VUIN: '保留（已是 vuin）',
    CLAIM_PENDING: '保留（已发认领码，等用户 /注册）',
}


class RekeyError(ValueError):
    """配置或身份库不符合重键前提。"""


@dataclass(frozen=True)
class RawEntry:
    key: str
    value: int
    line: int
    index: int


@dataclass(frozen=True)
class RawContainer:
    key: str
    kind: str            # set / list / tuple / json-list
    start: int
    end: int
    entries: tuple[RawEntry, ...]


@dataclass(frozen=True)
class ParsedConfig:
    source: str
    kind: str            # python / json
    text: str
    containers: tuple[RawContainer, ...]


@dataclass(frozen=True)
class Entry:
    key: str
    value: int
    line: int
    index: int
    status: str
    new_value: int | None


@dataclass(frozen=True)
class PlannedContainer:
    key: str
    kind: str
    start: int
    end: int
    entries: tuple[Entry, ...]


@dataclass(frozen=True)
class ReservedVuins:
    """身份库里已经占用或预留的 vuin。"""

    identities: frozenset[int] = frozenset()
    overrides: frozenset[int] = frozenset()
    claim_targets: frozenset[int] = frozenset()

    @property
    def known(self) -> frozenset[int]:
        return self.identities | self.overrides


@dataclass(frozen=True)
class RekeyPlan:
    source: str
    kind: str
    text: str
    containers: tuple[PlannedContainer, ...]
    duplicates: tuple[tuple[str, int, int], ...] = ()

    @property
    def entries(self) -> tuple[Entry, ...]:
        return tuple(entry for container in self.containers
                     for entry in container.entries)

    @property
    def changes(self) -> tuple[Entry, ...]:
        return tuple(entry for entry in self.entries
                     if entry.status == MAPPED and entry.new_value != entry.value)

    @property
    def unmapped(self) -> tuple[Entry, ...]:
        return tuple(entry for entry in self.entries if entry.status == UNMAPPED)

    @property
    def can_apply(self) -> bool:
        return not self.unmapped

    def changed_lines(self) -> list[int]:
        return sorted({entry.line for entry in self.changes})


# ---------------------------------------------------------------------- 解析


def parse_config(path: str | Path) -> ParsedConfig:
    source = Path(path).expanduser()
    if not source.is_file():
        raise RekeyError(f'找不到配置文件：{source}')
    try:
        text = source.read_text(encoding='utf-8')
    except UnicodeDecodeError as exc:
        raise RekeyError(f'配置文件不是 UTF-8：{source}') from exc
    kind = 'json' if source.suffix.lower() == '.json' else 'python'
    if kind == 'json':
        return _parse_json(text, str(source))
    return _parse_python(text, str(source))


def _parse_python(text: str, source: str) -> ParsedConfig:
    try:
        tree = ast.parse(text, filename=source)
    except SyntaxError as exc:
        raise RekeyError(
            f'{source} 不是合法 Python：{exc.msg}（第 {exc.lineno} 行）') from exc

    containers: list[RawContainer] = []
    handled: set[int] = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            value = node.value
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            value = node.value
            targets = [node.target]
        else:
            continue
        for target in targets:
            if not isinstance(target, ast.Name) or target.id not in CONFIG_KEYS:
                continue
            containers.append(_python_container(target.id, value, text, source))
            handled.add(id(node))

    # 只支持模块顶层赋值；嵌套赋值（函数/条件块里）会被静默漏掉，必须报错。
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        if id(node) in handled or node.value is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Name) and target.id in CONFIG_KEYS:
                raise RekeyError(
                    f'{source} 第 {node.lineno} 行的 {target.id} 不是模块顶层赋值；'
                    '重键只支持顶层的字面量配置')

    if not containers:
        keys = '/'.join(CONFIG_KEYS)
        raise RekeyError(f'{source} 里没有找到 {keys} 的字面量赋值')
    return ParsedConfig(source=source, kind='python', text=text,
                        containers=tuple(containers))


def _python_container(key: str, node: ast.AST, text: str,
                      source: str) -> RawContainer:
    kind = {ast.Set: 'set', ast.List: 'list', ast.Tuple: 'tuple'}.get(type(node))
    elements: list[ast.AST] = []
    if kind is not None:
        elements = list(node.elts)
    elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
          and node.func.id in ('set', 'list', 'tuple')
          and not node.args and not node.keywords):
        kind = node.func.id
    else:
        raise RekeyError(
            f'{key} 必须是字面量 set/list/tuple（或空 set()/list()），'
            f'第 {getattr(node, "lineno", "?")} 行不是')

    entries = []
    for index, element in enumerate(elements):
        if not (isinstance(element, ast.Constant)
                and isinstance(element.value, int)
                and not isinstance(element.value, bool)):
            raise RekeyError(
                f'{key} 第 {getattr(element, "lineno", "?")} 行有非整数字面量；'
                '重键只接受数字（真实 QQ 或 vuin）')
        entries.append(RawEntry(key=key, value=int(element.value),
                                line=int(element.lineno), index=index))

    return RawContainer(
        key=key, kind=kind,
        start=_offset(text, node.lineno, node.col_offset),
        end=_offset(text, node.end_lineno, node.end_col_offset),
        entries=tuple(entries))


def _offset(text: str, lineno: int, col: int) -> int:
    """AST 的 ``col_offset`` 是 UTF-8 字节偏移，这里换算成整串字节偏移。"""
    lines = text.splitlines(keepends=True)
    return sum(len(line.encode('utf-8')) for line in lines[:lineno - 1]) + col


def _parse_json(text: str, source: str) -> ParsedConfig:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RekeyError(f'{source} 不是合法 JSON：{exc.msg}（第 {exc.lineno} 行）') from exc
    if not isinstance(data, dict):
        raise RekeyError(f'{source} 的顶层必须是对象')

    containers: list[RawContainer] = []
    for key in CONFIG_KEYS:
        if key not in data:
            continue
        values = data[key]
        if not isinstance(values, list):
            raise RekeyError(f'{source} 的 {key} 必须是数组')
        lines = _json_value_lines(text, key, len(values))
        entries = []
        for index, value in enumerate(values):
            if not isinstance(value, int) or isinstance(value, bool):
                raise RekeyError(f'{source} 的 {key}[{index}] 不是整数：{value!r}')
            entries.append(RawEntry(key=key, value=value, line=lines[index],
                                    index=index))
        containers.append(RawContainer(key=key, kind='json-list',
                                       start=0, end=0, entries=tuple(entries)))

    if not containers:
        keys = '/'.join(CONFIG_KEYS)
        raise RekeyError(f'{source} 里没有 {keys} 字段')
    return ParsedConfig(source=source, kind='json', text=text,
                        containers=tuple(containers))


def _json_value_lines(text: str, key: str, count: int) -> list[int]:
    """尽力给 JSON 数组元素算行号；算不到就返回 0（报告里显示“行?”）。"""
    pattern = re.compile(r'"' + re.escape(key) + r'"\s*:\s*\[(.*?)\]', re.S)
    match = pattern.search(text)
    if match is None:
        return [0] * count
    lines = []
    for number in re.finditer(r'-?\d+', match.group(1)):
        position = match.start(1) + number.start()
        lines.append(text.count('\n', 0, position) + 1)
    return (lines + [0] * count)[:count]


# ---------------------------------------------------------------------- 身份库


def load_reserved_vuins(db_path: str | Path, *,
                        now: datetime | None = None) -> ReservedVuins:
    """只读读取身份库里的 vuin；库不存在直接报错（不建空库）。"""
    path = Path(db_path).expanduser()
    if not path.is_file():
        raise RekeyError(f'身份库不存在：{path}（先运行 scripts/nb2/import_idmap.py）')
    try:
        connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    except sqlite3.Error as exc:
        raise RekeyError(f'无法只读打开身份库 {path}：{exc}') from exc

    moment = _iso(now)
    try:
        identities = {int(row[0]) for row in
                      connection.execute('SELECT vuin FROM identities')}
        overrides = {int(row[0]) for row in
                     connection.execute('SELECT vuin FROM overrides')}
        try:
            claim_targets = {int(row[0]) for row in connection.execute(
                'SELECT target_vuin FROM claim_codes '
                'WHERE used_at IS NULL AND expires_at > ?', (moment,))}
        except sqlite3.OperationalError:
            # ticket 11 之前建的库没有认领码表：按“没有认领码”处理。
            claim_targets = set()
    except sqlite3.Error as exc:
        raise RekeyError(f'身份库结构不符合预期：{path}（{exc}）') from exc
    finally:
        connection.close()

    return ReservedVuins(identities=frozenset(identities),
                         overrides=frozenset(overrides),
                         claim_targets=frozenset(claim_targets))


def load_mapping(path: str | Path) -> dict[int, int]:
    """读 ``旧编号 → 目标 vuin`` 映射：``.json`` 对象或 ``from=to``/TSV。"""
    source = Path(path).expanduser()
    if not source.is_file():
        raise RekeyError(f'找不到映射文件：{source}')
    text = source.read_text(encoding='utf-8')

    if source.suffix.lower() == '.json':
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise RekeyError(f'映射文件不是合法 JSON：{source}（{exc.msg}）') from exc
        if not isinstance(data, dict):
            raise RekeyError(f'映射文件的 JSON 顶层必须是对象：{source}')
        pairs = list(data.items())
    else:
        pairs = []
        for number, line in enumerate(text.splitlines(), 1):
            entry = line.strip()
            if not entry or entry.startswith('#'):
                continue
            old, new = _split_mapping_line(entry, source, number)
            pairs.append((old, new))

    mapping: dict[int, int] = {}
    for raw_old, raw_new in pairs:
        try:
            old, new = int(raw_old), int(raw_new)
        except (TypeError, ValueError) as exc:
            raise RekeyError(f'映射文件里有非整数：{raw_old!r} → {raw_new!r}') from exc
        if old <= 0 or new <= 0:
            raise RekeyError(f'映射必须是正整数：{old} → {new}')
        mapping = merge_mappings(mapping, {old: new})
    return mapping


def _split_mapping_line(line: str, source: Path, number: int) -> tuple[str, str]:
    for separator in ('=', '\t'):
        if separator in line:
            old, _, new = line.partition(separator)
            return old.strip(), new.strip()
    raise RekeyError(
        f'{source}:{number}: 映射行需要 “旧编号=目标vuin” 或两列 TSV：{line!r}')


def merge_mappings(base: dict[int, int],
                   extra: dict[int, int]) -> dict[int, int]:
    """合并映射；同一个旧编号指向不同目标时报冲突。"""
    merged = dict(base)
    for old, new in extra.items():
        if old in merged and merged[old] != new:
            raise RekeyError(
                f'映射冲突：{old} 同时指向 {merged[old]} 和 {new}')
        merged[old] = new
    return merged


# ---------------------------------------------------------------------- 计划


def build_plan(parsed: ParsedConfig, *, reserved: ReservedVuins,
               mapping: dict[int, int] | None = None) -> RekeyPlan:
    mapping = mapping or {}
    counts = Counter((container.key, entry.value)
                     for container in parsed.containers
                     for entry in container.entries)
    duplicates = tuple(
        (key, value, count) for (key, value), count in sorted(counts.items())
        if count > 1)

    containers = []
    for container in parsed.containers:
        entries = []
        for raw in container.entries:
            status, new_value = _classify(raw.value, reserved, mapping)
            entries.append(Entry(key=raw.key, value=raw.value, line=raw.line,
                                 index=raw.index, status=status,
                                 new_value=new_value))
        containers.append(PlannedContainer(
            key=container.key, kind=container.kind, start=container.start,
            end=container.end, entries=tuple(entries)))

    return RekeyPlan(source=parsed.source, kind=parsed.kind, text=parsed.text,
                     containers=tuple(containers), duplicates=duplicates)


def _classify(value: int, reserved: ReservedVuins,
              mapping: dict[int, int]) -> tuple[str, int | None]:
    if value in reserved.known:
        return ALREADY_VUIN, None
    if value in reserved.claim_targets:
        return CLAIM_PENDING, None
    if value in mapping:
        target = mapping[value]
        if target == value:
            # 自映射只有在目标已经是身份库里的 vuin 时才成立（例如“pin 到
            # 真实 QQ 后保留该号”）；否则配置里留着的仍是真实 QQ。
            return UNMAPPED, None
        return MAPPED, target
    return UNMAPPED, None


def format_plan(plan: RekeyPlan) -> str:
    lines = [f'来源: {plan.source}（{plan.kind}）']
    for entry in plan.entries:
        where = f'第 {entry.line} 行' if entry.line else '行?'
        if entry.status == MAPPED:
            change = ('映射（值不变）' if entry.new_value == entry.value
                      else f'→ {entry.new_value}（映射）')
        elif entry.status == UNMAPPED:
            change = '无法映射（不在身份库，也没有映射；需采集/pin 或认领码）'
        else:
            change = _STATUS_LABELS[entry.status]
        lines.append(f'{entry.key}: {entry.value}（{where}）{change}')

    for key, value, count in plan.duplicates:
        lines.append(f'重复值: {key} 的 {value} 出现 {count} 次（改写时合并）')

    if plan.changes:
        changed = '、'.join(str(line) for line in plan.changed_lines())
        lines.append(f'将改写 {len(plan.changes)} 个值（第 {changed} 行）')
    else:
        lines.append('无需改写：所有值都已是 vuin / 认领码目标')

    if plan.unmapped:
        values = '、'.join(str(entry.value) for entry in plan.unmapped)
        lines.append(f'无法映射 {len(plan.unmapped)} 个：{values}')
    return '\n'.join(lines)


# ---------------------------------------------------------------------- 改写


def render(plan: RekeyPlan) -> str:
    if plan.kind == 'json':
        return _render_json(plan)
    return _render_python(plan)


def _replacement_values(container: PlannedContainer) -> list[int]:
    values: list[int] = []
    for entry in container.entries:
        value = (entry.new_value
                 if entry.status == MAPPED and entry.new_value is not None
                 else entry.value)
        if value not in values:
            values.append(value)
    return values


def _container_changed(container: PlannedContainer) -> bool:
    return any(entry.status == MAPPED and entry.new_value != entry.value
               for entry in container.entries)


def _render_python(plan: RekeyPlan) -> str:
    data = plan.text.encode('utf-8')
    replacements = []
    for container in plan.containers:
        if not _container_changed(container):
            continue
        literal = _literal(container.kind, _replacement_values(container))
        replacements.append((container.start, container.end, literal))
    for start, end, literal in sorted(replacements, reverse=True):
        data = data[:start] + literal.encode('utf-8') + data[end:]
    return data.decode('utf-8')


def _literal(kind: str, values: list[int]) -> str:
    body = ', '.join(str(value) for value in values)
    if kind == 'set':
        return 'set()' if not values else '{' + body + '}'
    if kind == 'tuple':
        if not values:
            return '()'
        return '(' + body + (',' if len(values) == 1 else '') + ')'
    return '[' + body + ']'


def _render_json(plan: RekeyPlan) -> str:
    data = json.loads(plan.text)
    for container in plan.containers:
        if not _container_changed(container):
            continue
        data[container.key] = _replacement_values(container)
    return json.dumps(data, ensure_ascii=False, indent=4) + '\n'


def _iso(moment: datetime | None) -> str:
    if moment is None:
        moment = datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec='seconds')
