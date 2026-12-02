# 18 — 切流、冒烟与回滚

Status: ready-for-human
Type: task
Blocked by: 12, 13, 14, 15, 16, 17
Estimate: 2 人日

## 问题

切流是一次性、不可并行的动作：Gensokyo 与 nb2 不能同时分配 ID。需要一份人可执行的 checklist、一次演练、以及明确的回滚判据。

## 做法

0. 代码前置：`run.py` 启动时清洗 `NO_PROXY` 里带 `[]` 的条目（本机 `[::1]` 会让 httpx 抛 `InvalidURL`），并加回归测试。
1. 产出 `wizard` 形式的 checklist（`.scratch/nb2-migration/cutover.md`），每步一句话 + 验证命令 + 失败处置。
2. **沙箱演练一次**：用测试应用模拟“停旧栈 → 快照 → 导入 → 起新栈 → 冒烟 → 回滚”，计时。
3. 生产执行（02:00–04:00，冻结窗口）：
   - 公告 + 确认超管 openid 已采集
   - `git tag pre-nb2-cutover`；备份 `hoshino/config/`、`data.db`、`idmap-identity.db`
   - 停 Gensokyo 与旧 Hoshino（同一套栈：Gensokyo 反连 `127.0.0.1:61028`）
   - 快照 `idmap-identity.db` → 导入器 `--dry-run` → `--apply` → 校验
   - `.env` 换生产应用 `1906062656`，`HOSHINO_SELF_ID=4011264549`
   - 起 nb2 → 5 分钟内确认 WS 与首条事件
   - 冒烟：`查公会` / `合刀` / `帮助` × 2 个生产群；`MODULES_ON` 保持 4 个模块（`priconne` 重新启用）
4. 24 小时观察；D+3 再下线旧栈（保留 tag 与备份）。

## 验收

- [ ] `NO_PROXY` 清洗已实现并有测试
- [ ] 部署按主 checkout 切分支（保留未跟踪软链/目录），checklist 里有验证 `kanna` 能加载的步骤
- [ ] checklist 每一步都有验证命令与失败处置
- [ ] 沙箱演练完成，记录总耗时（目标 ≤ 1 小时）
- [ ] 回滚演练：15 分钟内切回 `main 之前` + 旧 venv + Gensokyo
- [ ] `MODULES_ON` 保持 4 个模块（`priconne` 重新启用）；`res.zip` 的 `gadget/` 与 `comic/` 已补
- [ ] 生产冒烟 `查公会` / `合刀` / `帮助` × 2 群通过
- [ ] 24 小时无 P0；P1 清单与处置记录在案

## 回滚触发（任一命中）

- 导入校验 ≠ 42 + 补采数
- 启动 5 分钟未连上 WS
- 冒烟任一链路失败且 10 分钟内无法修复
- 出现重复执行（双推未去重）

## 备注

执行人 coffee；agent 只产出 checklist 与脚本，不代替人停生产进程。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/18-cutover` @ `2d67e1b`，合并 commit `27a66ea`
- `pytest -q` → 316 passed + 28 skipped（新增 9）
- `run.py`：启动时清洗 `NO_PROXY`/`no_proxy` 中含 `[]` 的条目（在 `import hoshino` 之前），有回归测试
- `scripts/nb2/cutover.py`：`--list`（14 步）/`--check`（11 项预检）/`--rehearse`（备份→导入→回滚，0.8s 通过）
- 真实主 checkout `--check`：7 PASS / 2 WARN / 2 FAIL（P07 缺 kanna `resource/data/temp/`、P08 `.env` 仍是测试应用）；窗口内人工处理
- `docs/nb2-cutover.md`：谁/何时/命令/失败处置/回滚判据（≤15 分钟）/24h 观察
- 未执行真实切流；停进程、换生产 `.env`、冒烟、回滚均标注为人工步骤

> 代码已完成并合入集成分支；剩余人工步骤见 `docs/nb2-identity-cutover.md` / `docs/nb2-cutover.md`。

## Comments

### 2026-12-02 沙箱整栈验证

- 测试应用 + 四个模块（含 priconne，当时尚未移出）在沙箱群真机跑通：`帮助`、`查公会 事务所`、`合刀 40000` 均有回复；日志可见 openid→vuin、群 openid→vuin、`query_clan` 的 `bot.finish`。
- 期间修复两个真 bug（已提交）：`hoshino.init()` 未把 `.env` 读进 `os.environ`；分发时未把 `bot.self_id` 传给归一化（adapter 事件没有 `self_id` 字段）。
- priconne 于同日移出范围：切流 `MODULES_ON` 去掉 `priconne`，冒烟命令改为 `查公会` / `合刀` / `帮助`。
