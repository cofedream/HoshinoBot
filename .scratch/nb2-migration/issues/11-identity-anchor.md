# 11 — 配置重键与超管采集

Status: ready-for-human
Type: task
Blocked by: 10
Estimate: 1.5 人日

## 问题

`SUPERUSERS` / `BLACK_LIST` / `WHITE_LIST` 现在混了三套编号：`<owner_qq>` 是真实 QQ（pin 目标），`<owner_hash_vuin>` 与 `<owner_test_vuin>` 是算法派生的 **vuin**。切流第一天必须保证权限正确，而 openid 不能反查真实 QQ。

## 做法

1. 配置只保留 vuin；`hoshino/config/__bot__.py` 加注释说明来源（哪条 pin、哪条采集）。
2. 切流前采集：让配置里的超管（3 个值，可能是同一人的不同编号）在**生产群**各发一条消息（全量消息已开），从 `UserInfo` 桶昵称对人，生成 override 表（谁 pin 成哪个旧 ID）。
3. 采集不到的人走**认领码**：旧 bot 私聊发一次性码 → 新 bot 输入码绑定 → 写回 override。
4. `/注册` 只对无身份（VOID）的 openid 开放，绑定后立即失效。
5. `BLACK_LIST` 的真实 QQ `<blacklist_qq>` 先临时移除，等该用户发言后 pin。

## 验收

- [ ] `__bot__.py` 里没有任何真实 QQ 号（除注释）
- [ ] 配置里的超管在沙箱或生产验证权限通过
- [ ] 认领码流程完整演练一次（发码 → 输码 → 权限生效）
- [ ] `self_id` 校验：生产 `4011264549`，与 kanna `monitor_registry.bot_id` 一致
- [ ] 采集结果写入 `.scratch/nb2-migration/identity/overrides.tsv`

## 备注

这是**有截止时间**的 ticket：必须在冻结窗口前完成，不接受“上线后再认”。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/11-identity-anchor` @ `85877c0`，合并 commit `a219c92`
- `pytest -q` → 307 passed + 28 skipped（新增 39）
- 新增：`hoshino/claim.py`（`/注册` 认领码，仅 VOID 可用）、`hoshino/config_rekey.py` + `scripts/nb2/rekey_config.py`（ast 解析、拒绝写真实 config）、`scripts/nb2/issue_claim_codes.py`（批量发码、7 天）、`docs/nb2-identity-cutover.md`
- 测试覆盖：重键映射/未知/已是 vuin/拒绝写真实文件；发码/核销一次/过期/VOID/权限提升/`/注册` 端到端
- **未执行、必须由 coffee 做**：3 个超管在生产群发言采 openid → 按昵称对人 → 写 `overrides.tsv` → `import_idmap --override --apply` → 给采集不到的人发码 → 重键真实配置 → 切流后验证
- 偏差：认领码测试沿用了既有真实标识（`4011264549`、`<owner_test_vuin>`、`BEEF001F…`），非本票新引入

> 代码已完成并合入集成分支；剩余人工步骤见 `docs/nb2-identity-cutover.md` / `docs/nb2-cutover.md`。

### 2026-12-02 收敛

确认只有 coffee 一个超管：`SUPERUSERS=[<owner_qq>]`、`BLACK_LIST=[]`，已在主 checkout 的 `__bot__.py` 修改并备份。kanna 数据只以 `<owner_qq>` 为键；`<owner_hash_vuin>`/`<owner_test_vuin>`/`<blacklist_qq>` 在数据中不存在。**不需要采集、不需要认领码**；`/注册` 保留给未来新增用户。
