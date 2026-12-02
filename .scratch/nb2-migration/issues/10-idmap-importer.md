# 10 — idmap 导入器与身份映射表

Status: resolved
Type: task
Blocked by: 04
Estimate: 2 人日

## 问题

nb2 侧需要一个持久映射表，把 openid 换成 **vuin**，并且与 Gensokyo 的数据完全一致：42 条正向、1 条**身份锚定**、4 条数字孤儿必须丢弃。事实来源见 `docs/nb2-idmap-gensokyo.md`。

## 做法

1. `scripts/nb2/import_idmap.py`：只读复制 `idmap-identity.db`，用 bbolt 读取 `ids` bucket（Go 工具或 python `bbolt` 库），输出 TSV 便于 diff。
2. 写 SQLite 映射表：`identities(openid TEXT PRIMARY KEY, vuin INTEGER UNIQUE, type TEXT, source TEXT)` + `overrides(openid TEXT PRIMARY KEY, vuin INTEGER, note TEXT)`。
3. 导入规则：丢弃 4 条数字孤儿（`217140502→207211570` 等）；应用 override（默认 `BEEF001F… → <owner_qq>`）；按 `config` 桶 `<vuin>:type` 写 `type`；群身份写入群注册表种子。
4. API：`openid_to_vuin(openid, *, create=True)`、`vuin_to_openid(vuin)`、`is_group(vuin)`；新 openid 用同一算法分配（md5 → 数字 → 9→18 位 → 右补零 → `ParseInt`），冲突查反向表。
5. CLI：`--dry-run` 打印“将导入 N 条、丢弃 M 条、override K 条”，`--apply` 写库。

## 验收

- [ ] `--dry-run` 输出：42 条有效、4 条丢弃、1 条 override
- [ ] apply 后正向数 = 42（含 pin），反向数 = 42，全部可反查
- [ ] 4 条孤儿不在库里；`<owner_qq>` 只作为 pin 目标出现
- [ ] 单测用 41 条算法向量（从 `docs/nb2-idmap-gensokyo.md` 的样本生成）
- [ ] 不修改 Gensokyo 的库文件（只读快照）

## 备注

若切流前补采到新超管 openid，计入 override 表并增加正向数；验收时以“42 + 补采数”为准。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/10-idmap-importer` @ `62acc0e`，合并 commit `e888250`
- `pytest -q` → 100 passed（新增 65）
- 真实库只读 `--dry-run`：导入 42、丢弃 4、override 1、群种子 2、反向 42/42；与 Go dump 逐字一致
- 实现：纯 Python 只读 bbolt（无 Go 依赖）、`hoshino/identity/{vuin,bbolt,store,importer}.py`、CLI `scripts/nb2/import_idmap.py`
- 已知例外：`DEFAULT_OVERRIDES` 与文档包含真实 openid `BEEF001F…`——这是 spec §5.2 要求的**身份锚定**，属功能性数据，非凭据，保留
- API 注意：`openid_to_vuin(create=True)` 有写库副作用；纯查询传 `create=False`
