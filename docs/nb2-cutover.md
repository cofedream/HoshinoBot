# nb2 切流手册（ticket 18）

> 执行人：coffee。冻结窗口：**02:00–04:00**，一次完成，不灰度、不双栈。
> 本文件是给人执行的清单；`scripts/nb2/cutover.py` 只做**预检**、**打印清单**与
> **临时目录演练**，不会停任何进程、不会写生产配置、不会打 tag。
> 唯一依据：`.scratch/nb2-migration/spec.md` §8 与本文件；冲突时以 spec 为准。

## 0. 角色与原则

| 角色 | 谁 | 职责 |
| --- | --- | --- |
| 执行 | coffee | 冻结、停栈、导入、换 `.env`、启动、冒烟、回滚 |
| 决策 | coffee | 按 §7 判据决定“继续 / 回滚”，不现场改判据 |
| 观察 | coffee | 24h 盯日志与群反馈；P0 立即回滚 |

- **部署位置**：主 checkout `/home/coffee/Projects/github/HoshinoBot`，**不是** worktree。
  `hoshino/modules/kanna_connection_redive_2`、`pcr-query` 是未跟踪软链，
  `convert2img`、`multicq_send` 是未跟踪目录；从干净 worktree 部署会让 kanna 加载失败。
- 冻结窗口内只做本清单的事；不升级依赖、不改插件、不清理数据库。
- Gensokyo 与 nb2 不能同时运行：两边都会分配/映射 ID。
- 所有“验证”不过就停在该步，按“失败处置”处理；**不带着已知失败往下走**。

## 1. D-1 准备（切流前 24h）

1. **预检**（可反复跑）：

   ```bash
   cd /home/coffee/Projects/github/HoshinoBot
   mkdir -p hoshino/modules/kanna_connection_redive_2/resource/data/temp
   .venv-nb2/bin/python scripts/nb2/cutover.py --check
   ```

   - 目标：`P01/P04/P05/P06/P07/P10/P11` PASS。
   - `P02 WARN`（还在 main）、`P08 FAIL`（`.env` 仍是测试应用）与 `P12 FAIL`
     （`.env` 尚未写 `HOSHINO_IDMAP_DB`）在 D-1 属**预期**；
     窗口内切分支、换 `.env` 后重跑，必须 `0 FAIL`。
   - `P09 FAIL` 说明 `run.py` 缺 NO_PROXY 清洗，不应发生；确认部署的是
     `feat/nb2-migration` 的 tip。
   - 其余 FAIL 按输出里的“处置”逐项修。

2. **演练**（临时目录，不碰生产）：

   ```bash
   .venv-nb2/bin/python scripts/nb2/cutover.py --rehearse
   ```

   预期 4 步全 PASS，总耗时远小于 1 小时。它会在临时目录造一份假 checkout，
   走“备份 → dry-run → apply → 校验 → 回滚 → sha256 复核”，并验证回滚点在
   git 里存在；**不会**创建 `pre-nb2-cutover` tag。演练后可加 `--keep` 检查产物。

3. **生产 `.env` 预备**（不要提交，不要贴群）：

   ```dotenv
   DRIVER=~httpx+~websockets
   QQ_BOTS='[{"id":"1906062656","secret":"<生产 secret>", ...}]'
   HOSHINO_SELF_ID=4011264549
   # 指向第 4 步导入的身份库；hoshino.init() 启动时自检，未设置/文件不存在会拒绝启动
   HOSHINO_IDMAP_DB=~/.hoshino/nb2-identity.sqlite3
   # 不要设置 QQ_IS_SANDBOX，或设为 false
   ```

   放在仓库外（如 `~/nb2-cutover.env`），窗口内再替换 `.env`；`--check --env-file` 可提前校验。
   预检 `P12` 会检查 `HOSHINO_IDMAP_DB` 已写进 `.env`。

4. **身份侧（已收敛，2026-12-02）**：单超管，`SUPERUSERS=[<owner_qq>]`、`BLACK_LIST=[]`
   已在主 checkout 的 `__bot__.py` 改好并备份；**跳过采集 / overrides / 认领码 / 重键**。
   详见 `docs/nb2-identity-cutover.md` 顶部说明；
   最终 `hoshino/config/__bot__.py` 的 `SUPERUSERS`/名单只含 vuin
   （重键 `--dry-run` 应 0 个无法映射、0 个将改写）。
5. **回滚齿轮**：确认旧 `.venv/bin/python` 能 `import nonebot, aiocqhttp`；
   确认 Gensokyo 与旧 bot 的启动命令；确认备份盘空间 ≥ `data.db` 两倍。
6. **公告**：02:00–04:00 维护，期间 bot 不可用。

> 以上“确认/公告/改 `.env`/停起进程”都属于**必须由人执行**的动作。

## 2. 冻结（T0，约 10 分钟）

```bash
cd /home/coffee/Projects/github/HoshinoBot
git status                      # 已跟踪改动必须先提交或 stash；未跟踪软链/目录保留
git tag pre-nb2-cutover
BK=~/backups/nb2-cutover-$(date +%Y%m%d-%H%M)
mkdir -p "$BK" && chmod 700 "$BK"
cp -a hoshino/config "$BK/config"
cp -aL hoshino/modules/kanna_connection_redive_2/resource/data/data.db "$BK/data.db"
cp -a /home/coffee/Applications/Gensokyo/idmap-identity.db "$BK/idmap-identity.db"
cp -a .env "$BK/env"
[ -f ~/.hoshino/nb2-identity.sqlite3 ] && cp -a ~/.hoshino/nb2-identity.sqlite3 "$BK/identity.sqlite3" || true
find "$BK" -type f -not -name sha256.txt -exec sha256sum {} + | tee "$BK/sha256.txt"
ls -l "$BK"
```

**验证**

- `git tag -l pre-nb2-cutover` 有输出；tag 指向 main 之前最后一个 commit。
- 四份备份齐全且非空；身份库已存在时要多一份 `$BK/identity.sqlite3`；`sha256.txt` 已生成。
- `pgrep -af "gensokyo|HoshinoBot/run.py"` 在停栈前**有**旧进程（正常）。

**失败处置**

- tag 已存在：**不要覆盖**；确认上次切流已结束、备份可用后再决定删 tag。
- 备份失败/空间不足：停在此步，恢复旧栈继续服务，另约窗口。
- 已跟踪改动无法干净 checkout：D-1 就应处理；窗口内 `git stash` 并记录。

## 3. 停旧栈、快照 idmap（约 10 分钟）

```bash
# 人：停 Gensokyo；停旧 Hoshino（main 之前提交 + 旧 .venv）
pgrep -af "gensokyo|HoshinoBot/run.py"     # 应为空
ss -ltnp | grep 61028                      # 应无监听（Gensokyo 反连端口）
cp /home/coffee/Applications/Gensokyo/idmap-identity.db "$BK/idmap-identity.db"
chmod 600 "$BK/idmap-identity.db"
```

**验证**：旧栈进程为空、61028 无监听；快照 hash 记录在案，mtime 在停栈之后。

**失败处置**：有残留进程/端口仍监听 → 不要继续（双栈会双推、双分配 ID）；
快照 hash 变化 → 确认 Gensokyo 真的已停，重新复制。

## 4. 切分支、导入身份（约 15 分钟）

```bash
git checkout feat/nb2-migration
git rev-parse --short HEAD                 # 记录到证据

.venv-nb2/bin/python scripts/nb2/import_idmap.py \
    --db "$BK/idmap-identity.db" \
    --target ~/.hoshino/nb2-identity.sqlite3 --dry-run
```

**dry-run 验证**：`将导入 42 条`、`丢弃 4 条`；
`override` 条数 = 1（默认 pin）+ ticket 11 额外 pin（以目标库里已有 override 为准，可能 >1）；
群注册表种子数符合 spec §5.1；目标库 `~/.hoshino/nb2-identity.sqlite3` **未被创建/修改**。
同时确认 `HOSHINO_IDMAP_DB` 指向 `~/.hoshino/nb2-identity.sqlite3`（第 5 步写进 `.env`）。

> 若 ticket 11 已在 D-1 把 override/认领码写进 `~/.hoshino/nb2-identity.sqlite3`，
> 目标库会已存在：这是预期，`--apply` 幂等合并；S3 已把它一并备份。
> 身份侧完整流程见 `docs/nb2-identity-cutover.md`。

dry-run 通过后再 apply：

```bash
.venv-nb2/bin/python scripts/nb2/import_idmap.py \
    --db "$BK/idmap-identity.db" \
    --target ~/.hoshino/nb2-identity.sqlite3 --apply

sqlite3 ~/.hoshino/nb2-identity.sqlite3 \
  "select count(*) from identities; select count(*) from overrides; select count(*) from group_registry;"
```

**apply 验证**

- `identities = 42`、`overrides = 1`、`group_registry = 2`。
- 再跑一次 `--dry-run`：应显示“新增 0 / 已存在 42 + 补采数”，确认幂等。
- 抽查任一 openid 能反查回 vuin。

```bash
.venv-nb2/bin/python scripts/nb2/verify_data.py \
    --identity-db ~/.hoshino/nb2-identity.sqlite3 \
    --json --out /tmp/nb2-verify-after.json
```

**数据面验证**：kanna 身份键 17 命中 / 0 未命中（对齐 `docs/nb2-data-verify.md` 基线）；
`monitor_registry.bot_id == 4011264549`。

**失败处置**：dry-run 数量不符 → 停，回滚旧栈（§7），绝不带病 apply；
apply 后计数 ≠ 42 + 补采数 → **回滚触发条件 1**，立即执行 §7。

## 5. 换生产应用、启动 nb2（约 10 分钟）

```bash
cp ~/nb2-cutover.env .env          # 或手工编辑：生产应用 1906062656 + HOSHINO_SELF_ID + HOSHINO_IDMAP_DB

同时确认 `hoshino/config/__bot__.py` 的 `MODULES_ON` 保持 4 个模块（`priconne` 已重新启用，kanna 依赖其 `chara`/`_pcr_data`）。`res.zip` 的 `img/priconne/gadget/` 与 `img/priconne/comic/` 未安装（用户 2026-12-02 决定不获取），抽卡图、竞技场图标、官漫按不可用接受，**不要**放进切流冒烟。
.venv-nb2/bin/python scripts/nb2/cutover.py --check    # 必须 0 FAIL（P02/P08/P12 应 PASS）
nohup .venv-nb2/bin/python run.py >> log/nb2.log 2>&1 &
tail -f log/nb2.log
```

**启动前确认**：`.env` 的 `HOSHINO_IDMAP_DB` 指向第 4 步导入的身份库，且文件存在。
`hoshino.init()` 会在启动时自检身份解析器；未设置或文件不存在会直接拒绝启动
（避免第一条事件才炸）。`P12` 会检查该键是否写进 `.env`。

**验证**：5 分钟内日志出现 WS 连接与首条事件；`pgrep -af "run.py"` 只有一个 nb2 进程；
日志出现 `kanna ready: startup 6/6 步完成`（kanna 能加载，说明未跟踪软链/`convert2img`/`multicq_send`
都在）；日志无 traceback、无 `InvalidURL` / `Unknown scheme for proxy`。
若 kanna 加载失败，先查 P06（未跟踪依赖）与 P07（`resource/data/temp/`），不要盲目重启。

**失败处置**：5 分钟未连上 → **回滚触发条件 2**，执行 §7；不要反复重启超过一次
（每次重启都消耗窗口时间）。

## 6. 冒烟：MVP × 2 个生产群（10 分钟内）

在**两个不同生产群**各发三条，逐条记录时间与结果：

| # | 群 | 命令 | 期望 | 通过判据 |
| --- | --- | --- | --- | --- |
| 1 | 群 A | `查公会 事务所` | 公会查询结果 | 有结果、只执行一次 |
| 2 | 群 A | `查公会` | 公会战/公会信息 | 有结果、只执行一次 |
| 3 | 群 A | `合刀` | 刀表/预约提示 | 有结果、只执行一次 |
| 4 | 群 B | `查公会 事务所` + `合刀 40000` | 查询与合刀结果 | 有结果、只执行一次 |
| 5 | 群 B | `查公会` | 同上 | 有结果、只执行一次 |
| 6 | 群 B | `合刀` | 同上 | 有结果、只执行一次 |

**验证**：每条都有预期回复；日志出现 `openid → vuin` 映射；无重复出图/重复扣费。

**失败处置**：任一链路失败且 10 分钟内无法修复 → **回滚触发条件 3**，执行 §7。

## 7. 回滚（任一触发，15 分钟内完成）

**触发条件（命中任一即回滚，不商量）**

1. 导入校验 ≠ 42 + 补采数；
2. 启动后 5 分钟未连上 WS；
3. 冒烟任一链路失败且 10 分钟内无法修复；
4. 出现重复执行（双推未去重）。

**步骤（预算 ≈ 12 分钟）**

```bash
# 1) 停 nb2（1 min）
pkill -f ".venv-nb2/bin/python run.py"; pgrep -af "run.py"

# 2) 切回 main 之前（1 min）
cd /home/coffee/Projects/github/HoshinoBot
git checkout main~1 && git rev-parse --short HEAD

# 3) 恢复备份（2 min）
cp -a "$BK/config/." hoshino/config/
cp -a "$BK/data.db" hoshino/modules/kanna_connection_redive_2/resource/data/data.db
cp -a "$BK/idmap-identity.db" /home/coffee/Applications/Gensokyo/idmap-identity.db
cp -a "$BK/env" .env
diff -r "$BK/config" hoshino/config
cmp "$BK/data.db" hoshino/modules/kanna_connection_redive_2/resource/data/data.db
cmp "$BK/idmap-identity.db" /home/coffee/Applications/Gensokyo/idmap-identity.db

# 4) 起 Gensokyo，再用旧 .venv 启动旧 Hoshino（5 min）
# 5) 群里发一条 `查公会 事务所`，确认旧 bot 5 分钟内响应（3 min）
```

**验证**：旧 bot 5 分钟内在群里响应 `查公会`；`pgrep -af gensokyo` 有进程；
`ss -ltnp | grep 61028` 有监听；从“决定回滚”到旧 bot 上线 ≤15 分钟。

**失败处置**：备份恢复失败 → 用 `git checkout pre-nb2-cutover` 重拉代码；
仍失败 → 按 `$BK/sha256.txt` 手工逐项恢复，并在群里公告延迟。

> 回滚不依赖 nb2 的任何数据：Gensokyo 的 idmap 只被读取过，nb2 身份库是独立文件。
> 回滚后 `~/.hoshino/nb2-identity.sqlite3` 可保留，等下次窗口重跑导入（幂等）。

## 8. 24 小时观察（D0–D1）

| 观察项 | 信号 | 处置 |
| --- | --- | --- |
| 重复执行 | 同一条命令两次出图/两次扣费 | **P0 → 立即回滚** |
| WS 稳定性 | 断线能否自动重连，日志是否刷 traceback | 连续断 >3 次或 10 分钟未恢复 → 回滚 |
| 被动回复配额 | 5/50 次、60 分钟限制是否触发 | 触发即降级（改主动消息/拆命令）并记录 |
| 主动消息 | 预约/提醒逐群是否送达 | 单群失败 → 记录 P1；多群失败 → 评估回滚 |
| 身份排查 | 日志是否有 `openid → vuin` | 缺失 → 记录 P1，补日志前不排查身份问题 |
| 大输出分片 | `查树`/`查公会` 是否丢片 | 丢片 → P1，按 ticket 16 的分片阈值修 |
| kanna 数据 | `database locked`、写失败 | 出现 → P0/P1 视影响，必要时回滚 |

- **P0**：重复执行、大面积无响应、身份串号、数据写入损坏 → 立即 §7 回滚。
- **P1**：单群主动消息失败、分片丢失、日志缺映射 → 记录并 24h 内修，不回滚。
- 观察期旧栈保持**可启动**（不删目录、不停用配置），直到 D+3。

## 9. D+3 下线旧栈

1. 确认 24h 无 P0、P1 已闭环或有明确修复计划。
2. 停用 Gensokyo 自启（保留程序与配置，不删除）。
3. 保留 `pre-nb2-cutover` tag 与 `~/backups/nb2-cutover-*` 至少 30 天。
4. 在 ticket 18 记录：窗口起止、冒烟结果、回滚耗时（若发生）、P0/P1 清单。

## 10. 证据留档

- `git tag pre-nb2-cutover` 指向的 commit、`feat/nb2-migration` 部署 commit。
- `$BK/sha256.txt` 与备份目录（权限 700）。
- `/tmp/nb2-verify-after.json`（数据面 diff 基线）。
- 冒烟 6 条的时间戳与截图/日志片段。
- `log/nb2.log` 首 100 行与 24h 内的异常段。

## 11. 工具速查

```bash
# 打印分步清单（与 §2–§8 对应，含每步验证与失败处置）
.venv-nb2/bin/python scripts/nb2/cutover.py --list

# 只做预检；FAIL 退出码 1
.venv-nb2/bin/python scripts/nb2/cutover.py --check

# 临时目录演练：备份 → dry-run → apply → 回滚；不碰生产、不建 tag
.venv-nb2/bin/python scripts/nb2/cutover.py --rehearse [--workdir DIR] [--keep]
```

`cutover.py` 的预检项：`P01` 主 checkout/`P02` 分支与 tag/`P03` 工作区/
`P04` `.venv-nb2`/`P05` 旧 venv/`P06` 未跟踪依赖/`P07` kanna 数据目录与 `temp/`/
`P08` 生产应用凭证/`P09` NO_PROXY 清洗/`P10` idmap 源/`P11` 身份库目标可写/
`P12` `.env` 的 `HOSHINO_IDMAP_DB`。
身份/配置/认领码侧的预检与验收在 `docs/nb2-identity-cutover.md`。

**与票面的差异（有意为之）**

- 票面要求 checklist 落在 `.scratch/nb2-migration/cutover.md`；本仓库的 issue 追踪
  约定把可执行产物放 `docs/`，结构化步骤在 `cutover.py` 的 `STEPS`，本文是给人读的版本。
- `--rehearse` 覆盖“备份 → 导入 → 回滚”；**不停进程、不连 QQ、不冒烟**，启动与
  冒烟必须在真实窗口由人做（见 §5–§6）。
- 演练使用 `tests/fixtures/idmap-synthetic.bolt`（9 条），因此计数是 9/2/1，
  不是生产的 42/4/1；生产窗口以 §4 的 42 + 补采数为准。
