# 17 — kanna 启动序列与 WebUI

Status: resolved
Type: task
Blocked by: 16
Estimate: 2 人日

## 问题

kanna 注册了 8 个 `on_startup`，并且启动自己的 Quart WebUI（`kanna_connection_redive_2_web`）与登录/刷新任务。nb2 的启动钩子与事件循环语义不同，顺序错了会表现为“命令在、数据不在”。

## 做法

1. 梳理 8 个 startup 的依赖顺序（DB 初始化 → 缓存 → WebUI → 登录/刷新 → 定时任务）。
2. 在 nb2 下按序执行：`nonebot.on_startup` 或兼容层的 `on_startup`；失败要阻断后续并打印哪一步。
3. WebUI：确认端口不冲突（现有 15630 属 Gensokyo，弃用后可复用或换端口）；在独立 task 里起 Quart，不阻塞 driver。
4. 关闭顺序：先停 WebUI 与定时任务，再断 WS；避免端口残留。
5. 冷启动日志加一行“kanna ready”，便于切流 checklist 判断。

## 验收

- [ ] 冷启动无异常，8 个 startup 按序执行，日志可读
- [ ] WebUI 可访问（本地 curl 通过）
- [ ] 重启两次不残留端口/文件锁
- [ ] 登录/刷新任务在启动后按预期调度
- [ ] 关闭时无未捕获异常

## 备注

如果 WebUI 与 nb2 driver 抢事件循环，优先把 WebUI 放独立线程/进程，不要改 kanna 的 event loop 假设。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/17-kanna-startup` @ `4dbc775`，合并 commit `ecb3296`
- 带外部仓库：296 passed；无外部仓库：268 passed + 28 skipped
- 实测定正：startup 钩子 **6 个**（票面 8 个，`jjckiller/query_jjc.py` 的死代码不计）；**WebUI 已被 kanna HEAD 移除**，无 Quart/15630
- 启动序列：6 步按注册顺序、每步日志、失败 fail-fast、幂等；关闭顺序 scheduler → 后台任务 → SQLite dispose
- `monitor_registry.bot_id == self_id == 4011264549` 已用真实命令链验证
- 新增 `hoshino/startup.py`、`docs/nb2-kanna-startup.md`
