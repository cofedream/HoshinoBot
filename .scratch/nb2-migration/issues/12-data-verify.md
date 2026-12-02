# 12 — 数据面核对

Status: resolved
Type: task
Blocked by: 10
Estimate: 1.5 人日

## 问题

“数据可用”不能只靠口头保证。需要一份可重复运行的对账报告：kanna 17 张表、`sldao`、`monitor_registry`、pcr_query、`service_config` 在 nb2 下是否仍能被同一批 vuin 读到。

## 做法

1. `scripts/nb2/verify_data.py`：
   - 读 `kanna_connection_redive_2/resource/data/data.db`，抽取 `account.user_id`、`sldao.user_id`、`clanbattlemember.user_id` 等；
   - 与 nb2 映射表求交集，输出未命中清单；
   - 读 `monitor_registry` 的 `bot_id`，与 `self_id` 比对；
   - 检查 `~/.hoshino/service_config/` 与 `~/.hoshino/pcr_query/clan_index.db`（后者无身份键，只报存在）。
2. 产出 `data-verify.md`：每张表 / 每类键 / 命中数 / 未命中数。
3. 任何未命中必须解释：是 pin 遗漏、孤儿，还是正常新用户。

## 验收

- [ ] 报告显示 kanna 用户 ID 全部命中，或逐条列出未命中原因
- [ ] `monitor_registry.bot_id` 全为 `4011264549`
- [ ] pcr_query 确认无身份键，不需要迁移
- [ ] `service_config` 为空，切流后重建的清单已列出
- [ ] 脚本可在切流前后各跑一次，输出可 diff

## 备注

若发现未命中且数量 > 0，先回到 11 补 override，不要带着缺口切流。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/12-data-verify` @ `de08b26`，合并 commit `f3788f3`
- `pytest -q` → 141 passed（新增 15）
- 真实数据（只读）：kanna 19 个身份键列、17 个去重键值，**命中 17 / 未命中 0**；`monitor_registry` 是 `resource/data/monitors.json`（空）；pcr_query 无身份键；service_config 为空
- 报告：`docs/nb2-data-verify.md`；脚本 `scripts/nb2/verify_data.py` 支持 `--json` 前后 diff
- 偏差：生产身份库尚未落库，切流前需先 `import_idmap.py --apply` 再复跑并与本次基线 diff
