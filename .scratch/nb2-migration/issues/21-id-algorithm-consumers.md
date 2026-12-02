# 21 — importer 与运维脚本复用算法接缝

Status: resolved
Type: task
Blocked by: 20
Estimate: 0.5 人日

## 问题

ticket 20 给 `IdentityStore` 加了 `IdAlgorithm`，但 `importer.build_plan` 仍直接调
`derive_vuin`，`scripts/nb2/import_idmap.py` 也不持有算法实例：漂移检查与落库分配
可能各走各的实现。另外严格比较 9 位值会把 Gensokyo 合法存下的 10..18 位重试候选
误报为漂移。

## 做法

1. `algorithm.py` 增加 `ensure_algorithm(None → GensokyoMd5Algorithm；传类或非法对象
   立即 TypeError)`，`IdentityStore` 与 `build_plan` 共用。
2. `build_plan(..., *, algorithm=None)`：用 `algorithm.candidates()` 判断快照值是否在
   候选序列内；pin 仍不参与。落库仍以快照为准。
3. `scripts/nb2/import_idmap.py` 建一个 `GensokyoMd5Algorithm` 实例，同时传给
   `build_plan` 与 `IdentityStore`。
4. 测试：注入算法接受/拒绝快照值；10 位重试候选不算漂移；非法算法 TypeError。

## 验收

- [x] 默认 `build_plan` 行为对真实 fixture 不变（8/8 复现）
- [x] `build_plan(..., algorithm=FakeAlgorithm(...))` 可接受任意快照值
- [x] 快照值不在候选序列内仍产生 `算法漂移告警`
- [x] CLI 的漂移检查与 `IdentityStore` 使用同一实例
- [x] `python -m pytest -q tests` 全绿

## Comments

### 2026-12-02 结果

- `hoshino/identity/algorithm.py`：新增 `ensure_algorithm`；协议文档明确候选是有限序列。
- `hoshino/identity/store.py`：构造改走 `ensure_algorithm`，校验逻辑只剩一份。
- `hoshino/identity/importer.py`：`build_plan` 注入 `algorithm`，漂移检查改为
  “快照值是否在候选序列内”；告警文案改为“不在候选序列内”。
- `scripts/nb2/import_idmap.py`：一个 `GensokyoMd5Algorithm` 实例同时用于
  `build_plan` 与 `IdentityStore`。
- 测试新增 4 条（10 位候选不误报、注入算法接受/拒绝、非法算法）。
- `pytest -q tests` → 349 passed, 16 skipped。
