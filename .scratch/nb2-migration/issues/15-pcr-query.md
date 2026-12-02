# 15 — pcr-query 模块兼容

Status: resolved
Type: task
Blocked by: 07, 08, 13
Estimate: 1 人日

## 问题

pcr-query 是外部仓库（10,578 行、63 个 py、10 个入口、3 个定时任务），有 pytest，且不 import nonebot——理论上最干净，但用 `bot.finish`、图片与 `clan_index.db`。

## 做法

1. 在 nb2 venv 下跑它的 pytest，记录失败项。
2. 命令清单：`查公会`、`查排名`、`订阅` 等逐条跑。
3. 图片与 `bot.finish` 走 07；`~/.hoshino/pcr_query/clan_index.db` 无身份键，不动。
4. 3 个定时任务观察一次。

## 验收

- [ ] pytest 全绿，或失败项逐条说明（平台相关 / 环境相关）
- [ ] `查公会` 在沙箱返回正确结果
- [ ] 定时任务注册并触发
- [ ] 不改 pcr-query 源码

## 备注

这是模块里风险最低的一个，用来验证“兼容层足够完整”这个假设；若这里都需要改插件，说明 07/08 有缺口。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/15-pcr-query` @ `1655282`，合并 commit `c27758e`
- 主仓：267 passed + 1 xfail（带外部插件）；pcr-query 自带：194 passed
- 命令：`查公会`、`查排名`、`刷新公会总表`、`详细查询` 全部零改动走通；`bot.finish` 带原始 `msg_id` 走被动回复
- 更正：票面“63 py / 10,578 行 / 3 个定时任务”把遗留 worktree 也数进去了；生产软链指向的 main 实际是 **27 py / 4,743 行 / 1 个 job**
- pcr-query 源码零改动；`clan_index.db` 无身份键
