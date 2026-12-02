# 20 — 身份 ID 派生算法的可注入接缝

Status: resolved
Type: task
Blocked by: 10
Estimate: 0.5 人日

## 问题

hash_id（openid → int64 vuin）的纯函数已在 `hoshino/identity/vuin.py`，但
`IdentityStore` 直接 import 具体函数，`_allocate` 把“候选生成 + 9..18 位重试”
写死在存储类里。换算法、单独测冲突策略、给导入器复用实现都要改 store。

兼容层不依赖 hash（只依赖 `IdentityResolver`），所以本票只收窄存储层与算法之间的
接缝，不动 compat/事件层。

## 做法

1. 新增 `hoshino/identity/algorithm.py`：`IdAlgorithm` 协议（`candidates(raw_id)`
   按尝试顺序产出候选）与默认实现 `GensokyoMd5Algorithm`。
2. `IdentityStore.__init__(..., *, algorithm=None)` 注入；缺省用 Gensokyo md5，
   传入对象缺 `candidates`（或是类而不是实例）时立即 `TypeError`。
3. `_allocate` 改为遍历 `self.algorithm.candidates(openid)`，判重仍由
   `_vuin_taken`（反向表 + override）负责；候选耗尽抛 `IdentityConflictError`。
4. `vuin.py` 不动，`md5_digits` / `vuin_from_digits` / `derive_vuin` 保持原签名；
   importer 的算法漂移校验仍用 `derive_vuin`。
5. 新增 `tests/test_identity_algorithm.py`：FakeAlgorithm 覆盖跳过已占用候选、
   候选耗尽、非法算法；默认实现与 `derive_vuin` 逐位一致。

## 验收

- [x] 不传 algorithm 时行为与现在完全一致（既有 33 条定向测试全绿）
- [x] FakeAlgorithm 能让 store 分配任意候选序列，且 `_vuin_taken` 仍生效
- [x] 候选耗尽抛 `IdentityConflictError`，不静默换算法
- [x] 非法 algorithm 在构造时 `TypeError`
- [x] `python -m pytest -q tests` 全绿

## Comments

### 2026-12-02 结果

- 接缝：`hoshino/identity/algorithm.py`（`IdAlgorithm` + `GensokyoMd5Algorithm`）。
- `IdentityStore` 只依赖 `candidates(raw_id)`，构造时校验实例；`_allocate` 不再
  直接 import `md5_digits` / `vuin_from_digits`。
- `hoshino/identity/__init__.py` 懒加载导出新增 `IdAlgorithm` 与
  `GensokyoMd5Algorithm`；`vuin.py` 与 importer 未改。
- 测试：新增 `tests/test_identity_algorithm.py` 7 条（默认候选序列、注入分配、
  反向表判重、override 判重、候选耗尽、非法对象、类而非实例）。
- `pytest -q tests` → 344 passed, 16 skipped；定向 41 passed。
- 已知环境问题：工作区有未跟踪的 `hoshino/modules/pcr-query/tests/`，直接跑
  `pytest -q` 会在收集阶段因 `ModuleNotFoundError: clan` 报错（本票之前即如此）；
  本票以 `pytest -q tests` 为准。
- 后续：ticket 21 把 importer/CLI 也接入同一接缝，测试总数增至 349 passed。
