# 13 — botmanage 模块兼容

Status: resolved
Type: task
Blocked by: 07, 08, 09
Estimate: 2 人日

## 问题

botmanage 有 11 个 py、约 14 个入口（9 个命令），依赖 `CommandSession`、`perm`、`argparse`、群列表与私聊。官方平台**没有群列表/好友列表**，`ls -f` 作废，broadcast 受主动消息限制。

## 做法

0. **插件加载器**（本票先做）：`hoshino.init()` 之后、shim 就位之后，按 `MODULES_ON` 导入 `hoshino.modules.<name>`；加载失败要报出模块名与原因，不能静默跳过。14/15/16 依赖这一步。

1. 命令清单逐个跑：`帮助`、`服务`、`启用/禁用`、`ls`、`broadcast`、`quit`、`alert`…
2. 群列表改为**群注册表**（10 的种子 + 事件积累）；`ls -f` 明确标记不可用并给出替代文案。
3. `service_manage.py:93 int(gid)` 等 int 假设改为 vuin；`group_leave.py` 的 `^\d+$` 同步改。
4. broadcast：先查每群 `allow_proactive_msg`，未开则跳过并记 WARN；按 1000/天与 60/30 qpm 限流。
5. `quit`：无 `set_group_leave`，改为“停止响应 + 提示管理员手动移除”。

## 验收

- [ ] 命令清单表：命令 / 可用 / 降级方式 / 备注
- [ ] `帮助`、`服务`、`启用/禁用` 在沙箱通过
- [ ] `ls` 只列群注册表内的群；`ls -f` 有明确不可用提示
- [ ] broadcast 在未开主动消息群不崩、有日志、有跳过统计
- [ ] `quit` 不再调用不存在的 API

## 备注

`botmanage` 的私聊命令需要 C2C；沙箱阶段先验群命令即可。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/13-botmanage` @ `efa3710`，合并 commit `1002b20`
- `pytest -q` → 243 passed（新增 13）
- 新增：`hoshino/plugin_loader.py`（按 `MODULES_ON` 排序加载、失败不静默、幂等、`HOSHINO_SKIP_PLUGINS=1`）、`hoshino/bot_api.py`（群列表/好友/退群降级）
- botmanage 10 个命令实测：帮助/服务列表/启用禁用/ls -g/broadcast/quit/alert 可用或按 §6 降级；`int(gid)` 与 `^\d+$` 在 vuin 下成立，插件零改动
- 不可用：billing（缺成员列表）、清理数据、入群邀请
