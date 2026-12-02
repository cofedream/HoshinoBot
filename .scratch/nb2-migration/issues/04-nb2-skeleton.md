# 04 — nb2 骨架与配置桥

Status: resolved
Type: task
Blocked by: 01, 02, 03
Estimate: 2 人日

## 问题

在 `feat/nb2-migration` 上把 nb2 跑起来的最小骨架：独立 venv、依赖锁定、入口、配置加载、日志、`self_id`。nb1 与 nb2 的 import 名都是 `nonebot`，**不能共用 venv**。

## 做法

1. 新建 `.venv-nb2`；`requirements-nb2.txt` 锁 `nonebot2==2.5.0`、`nonebot-adapter-qq==1.7.4`（以 spike 实测版本为准）、`nonebot-plugin-apscheduler`。
2. `run.py` 重写：`nonebot.init()` → 注册 adapter → `nonebot.run()`；保留 `ALL_PROXY` 规范化逻辑。
3. `hoshino/__init__.py`：`init()` 不再建 `CQHttp`，改为持有 nb2 bot 引用；`bot.run` 兼容层。
4. `hoshino/config/`：去掉 `nonebot.default_config`，加 `.env` → 配置桥；`HOSHINO_SELF_ID` 覆盖上报值。
5. 日志：保留 `hoshino/log.py` + loguru，加 `openid → vuin` 结构化日志。
6. `master` 分支保持原样；`python run.py` 在旧 venv 下仍可启动。

## 验收

- [ ] `.venv-nb2/bin/python run.py` 在沙箱连上，收到事件能打印
- [ ] 旧 `.venv` + `master` 启动不受影响（回滚路径可用）
- [ ] 依赖全部锁版本，`pip check` 通过
- [ ] `self_id` 来源清晰：生产 `4011264549`，开发用 adapter 上报值
- [ ] `.env.example` 与实际键一致；`.env` 已被 `.gitignore` 忽略

## 备注

本 ticket 不接任何插件；插件从 13 开始。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/04-nb2-skeleton` @ `258bc3c`，合并 commit `dd353d5`（--no-ff）
- `pytest -q` → 11 passed；`HOSHINO_INIT_ONLY=1` 离线冒烟 exit 0
- 偏差：
  - adapter-qq 1.7.4 不支持 `~none` 驱动，离线验证统一用 `~httpx+~websockets` + `HOSHINO_INIT_ONLY=1`
  - `hoshino/config/__init__.py` 纳入版本管理（`.gitignore` 只放行它，`__bot__.py` 与模块配置仍忽略）
  - `bot.run` 兼容门面留到 07
- 风险：切分支会静默覆盖主 checkout 里被忽略的旧 loader；旧 loader 已备份到 `~/.hoshino/backup-config-20261201/`，回滚按 spec §8 恢复
