# kanna 启动序列与 WebUI（ticket 17）

> 范围：kanna 的 `@nonebot.on_startup` 执行顺序/失败处理/幂等、关闭顺序、
> `monitor_registry.bot_id`、重启残留，以及 WebUI 的真实结论。
> kanna 源码 **零改动**。

## 结论

- **真实 startup 钩子是 6 个，不是票面写的 8 个**。`jjckiller/query_jjc.py` 里
  确实有一个 `@nonebot.on_startup`，但该模块从未被 import（`jjckiller/__init__.py`
  只 import `base/get_img/model`），所以装饰器不执行、钩子不注册。
- 6 个钩子按 **注册顺序 = kanna import 顺序** 执行：apiclient → login（建表）→
  clanbattle（池、重启补播、战报刷新）→ jjckiller（池）。每一步有
  `startup [i/6] 模块.函数` INFO 日志；失败时 ERROR 指向具体步骤并**阻断后续**，
  随后抛 `StartupError`（fail fast，不允许“命令在、数据不在”地继续服务）。
- 重复调用 `hoshino.startup.run_startups()` 幂等：第二次只记 INFO，不重跑钩子
  （否则会多起两个 `task_loop`、重复注册 cron）。
- 全部完成后打一行 **`kanna ready: startup 6/6 步完成，后台任务 4 个，…s`**。
- **WebUI 已移除**：kanna HEAD `58a7dfb chore: 移除网页端 WebUI 模块` 删掉了
  `webui/`（Quart 应用、2450 行 `webui/api.py`）与相关依赖。仓库里没有
  Quart/FastAPI/`webaccount`/15630 端口的任何引用，`webui/` 目录也不存在。
  票面“WebUI 可访问（本地 curl 通过）”**已过时**，本 ticket 记为“已移除”，
  不硬造 Web server。
- 关闭顺序：`hoshino.startup.shutdown()` 先停 APScheduler、再取消启动期间创建的
  4 个后台任务（两个 pool 的 `task_loop` + apiclient 两个统计重置）、最后
  `dispose()` kanna 的 SQLite 引擎；WS 由 adapter 的 `on_shutdown` 在之后断开
  （nb2 的 shutdown 钩子倒序执行，`hoshino.init` 的钩子注册在 adapter 之后）。
- 连续两次冷启动：都 `kanna ready`，退出后无 `.tmp`/`-journal`/`-wal` 残留，
  临时 SQLite 可被独占打开；进程全程不持有任何 LISTEN socket。

## 复现

```bash
# kanna 是外部仓库；worktree 里建软链（不要提交）
ln -s /home/coffee/Projects/github/kanna_connection_redive_2 \
      hoshino/modules/kanna_connection_redive_2

/home/coffee/Projects/github/HoshinoBot/.venv-nb2/bin/python -m pytest \
    tests/test_kanna_startup.py -q

# 全量（pcr-query 用例需要外部仓库）
HOSHINO_PCR_QUERY_ROOT=/home/coffee/Projects/github/pcr-query \
/home/coffee/Projects/github/HoshinoBot/.venv-nb2/bin/python -m pytest tests/ -q
```

测试全部在**子进程**里跑：`HOME` 指向临时目录、剥离代理变量、不联网、
`pcr_sqla` 指向临时 SQLite、`monitor_registry._PATH` 指向临时
`monitors.json`；真实 kanna `resource/data/data.db` 只读。

## startup 钩子清单（真实注册顺序）

| # | 钩子 | 做什么 | 依赖/失败后果 |
| --- | --- | --- | --- |
| 1 | `client.apiclient.init` | 为 B/渠道服两个 API 根各起一个 `reset_statistics()` 后台任务 | 无 DB 依赖；失败则后续全停 |
| 2 | `login.init_database` | `pcr_sqla.create_all()` 建 13 张表 | 写库步骤的地基；必须在 `refresh_record` 之前 |
| 3 | `clanbattle.start_loop_handle` | `clanbattle_pool.init()` 起队列 `task_loop` | 出刀监控的消费端 |
| 4 | `clanbattle.announce_restart_monitor_exit` | 起一次性任务，读残留 `monitors.json` 补播“监控已退出” | 读盘失败只 WARN，不阻断 |
| 5 | `clanbattle.refresh_record` | `@sv.scheduled_job(cron 8)` 的包装体，启动时先刷一次战报 | 依赖第 2 步建表；同时注册每日 8 点 cron |
| 6 | `jjckiller.start_loop_handle` | `arena_pool.init()` 起竞技场队列 `task_loop` | 最后一个，失败不影响出刀侧 |

顺序证据（子进程实测）：

```
startup: 共 6 步（按注册顺序）：1) kanna_connection_redive_2.client.apiclient.init
  -> 2) kanna_connection_redive_2.login.init_database
  -> 3) kanna_connection_redive_2.clanbattle.start_loop_handle
  -> 4) kanna_connection_redive_2.clanbattle.announce_restart_monitor_exit
  -> 5) kanna_connection_redive_2.clanbattle.refresh_record
  -> 6) kanna_connection_redive_2.jjckiller.start_loop_handle
startup [1/6] kanna_connection_redive_2.client.apiclient.init ...
...
startup [6/6] kanna_connection_redive_2.jjckiller.start_loop_handle 完成 (0.000s)
kanna ready: startup 6/6 步完成，后台任务 4 个，0.015s
```

- 调度器在 startup 全部完成后才 `start()`（`hoshino.init` 的 driver startup 钩子），
  避免 cron 与建表/池初始化抢跑。
- `refresh_boss_info`（cron 1 点）与 `refresh_record`（cron 8 点）在 import 阶段
  注册，启动后 `scheduler.get_jobs()` 为这 2 个；调度器在 6 步全部完成后才
  `start()`。kanna **没有“启动时登录”**：登录发生在用户发 `绑定账号`/`出刀监控`
  时；启动期拉起的是 2 个 pool `task_loop` 与 2 个 API 统计重置循环（共 4 个后台
  任务），实测 `clanbattle_pool.loop_num == arena_pool.loop_num == 1`。

### 失败处理与幂等

- 在第 3 步注入失败：`completed` 只有前 2 步，后续（含第 6 步）不执行；
  ERROR 日志为 `startup [3/8] __main__.injected_fail 失败，后续 5 步未执行：RuntimeError: boom`，
  并抛 `StartupError`；`kanna ready` 不出现。
- 首次成功后再次调用：返回 `skipped=True`，后台任务数不变，日志
  `startup 已执行过（6/6 步），跳过重复执行`。

## WebUI：已移除（不是“待起”）

| 检查 | 结果 |
| --- | --- |
| `webui/` 目录 | 不存在（HEAD `58a7dfb` 删除） |
| `quart` / `fastapi` / `uvicorn` / `flask` import | kanna 无引用；加载后 `sys.modules` 里也没有 |
| `webaccount` / 15630 | 仓库内无引用 |
| 运行中本进程 LISTEN socket | 启动后与关闭后均为空 |
| 15630 端口现状 | 由 Gensokyo 占用（`ss -ltnp` 实测 `gensokyo-linux-`），与 kanna 无关；kanna 不再监听 |

因此 ticket 17 的“WebUI 可访问”验收项按 **已移除** 结案；关闭序列里没有 web
server 可停，只剩调度器/后台任务。若将来要恢复 WebUI，应另立 ticket（重新引入
Quart 应用并把监听放到独立线程/进程），不要在本 ticket 里硬造。

## `monitor_registry.bot_id`

走真实命令链 `出刀监控`（`@sv.on_prefix` + `check_account_qqid` + 真
`ClanBattle.init`，游戏客户端打桩），`clanbattle/__init__.py` 把 `ev.self_id`
传给 `ClanBattle.init(..., bot_id=ev.self_id)`，`model.py` 再原样传给
`monitor_registry.register(..., bot_id=bot_id)`。临时 `monitors.json` 实测：

```json
{"kind": "clan", "group_id": 800001, "bot_id": 4011264549,
 "user_id": 700001, "loop_num": 1, "account_name": "测试员", ...}
```

`entry["bot_id"] == ev["self_id"] == 4011264549`（生产 self_id）。写入是
`json → .tmp → os.replace` 原子落盘，测试后无 `.tmp` 残留。

## 关闭顺序与重启残留

1. `scheduler.shutdown(wait=False)`（先停 cron，避免关闭过程中再触发）；
2. `cancel()` + `gather()` 启动期间创建的 4 个后台任务；
3. `kanna pcr_sqla.engine.dispose()` 释放 SQLite 连接；
4. 之后 adapter 的 `shutdown()` 取消 WS 任务（nb2 shutdown 钩子倒序）。

实测：`driver._lifespan._shutdown_funcs[-1]` 是 `_hoshino_shutdown`，adapter 的
`shutdown` 在它之前注册 → 倒序执行时 hoshino 先跑。连续两次冷启动都完整
`kanna ready`；退出后临时目录无 `.tmp`/`-journal`/`-wal`，`BEGIN EXCLUSIVE`
可立即拿到锁；进程无 LISTEN socket，无 “Task was destroyed but it is pending”。

## 改动文件

- `hoshino/startup.py`（新增）：启动序列、失败阻断、幂等、ready 日志、关闭序列。
- `hoshino/service.py`：新增 `get_startup_funcs()`（注册表只读视图）。
- `hoshino/__init__.py`：driver startup 改走 `startup.run_startups()`；新增
  `@driver_obj.on_shutdown` → `startup.shutdown()`。
- `tests/test_kanna_startup.py`（新增，7 个用例）。
- `run.py`：更新过时的 `kanna_connection_redive_2_web` 注释（WebUI 已移除，
  httpx 代理清洗仍针对 kanna client）。

## 风险 / 未决

- **startup 失败即进程启动失败** 是刻意选择：kanna 的池/建表没起来时继续服务
  只会“命令在、数据不在”。若生产希望“带病运行”，需要在 18 号票明确降级策略。
- 票面“8 个 startup”与实际 6 个的差异已在本文件与测试里固定；`query_jjc.py`
  是死代码（含 `竞技场查防守` 的重复实现），未删除（kanna 零改动）。
- 本机代理变量 `NO_PROXY` 含 `[::1]` 会让 kanna 的 `httpx.AsyncClient()` 在
  import 抛 `InvalidURL`，表现为插件加载失败、startup 只剩部分钩子；测试子进程
  已剥离代理，生产清洗仍归 18 号票（spec §9 #10）。
- kanna 的 `multicq_send` / `convert2img` 缺口、`resource/data/temp/` 预建仍按
  ticket 16 的部署说明处理，本 ticket 未 vendor。
