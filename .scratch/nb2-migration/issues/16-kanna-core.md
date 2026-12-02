# 16 — kanna 命令与 SQL 兼容

Status: resolved
Type: task
Blocked by: 07, 08, 09, 12, 13
Estimate: 4 人日

## 问题

kanna 是最大的模块（15,135 行、46 个 py、约 73 个入口、10 个命令），依赖 `session.ctx`、`message_preprocessor`、8 个 `on_startup`、SQLite（17 张表，`user_id/group_id INTEGER`），以及 `upload_group_file` 等官方平台没有的能力。

## 做法

1. 命令清单：`绑定`、`查刀`、`合刀`、`预约`、`挂树`、`查树`、`成员`、`监控` 等逐条跑。
2. SQL 层：确认 `account.user_id` 等与 idmap 一致（12 已验证）；`int(user_id)`、`int(group_id)` 全部走 vuin。
3. `message_preprocessor`：全量消息下每条消息都会进来，确认不会重复处理、不会触发两次。
4. `upload_group_file` 改为不可用提示；`quit`/退群类不可用。
5. 成员信息缓存 + 限流：`get_group_member_info` 30 QPM，加缓存避免打满。
6. 5/50 被动回复上限：长输出（成员名单、刀表）合并或分片。

## 验收

- [ ] `绑定`、`查刀`、`合刀` 在沙箱通过（MVP 后半段）
- [ ] `message_preprocessor` 对同一条消息只执行一次
- [ ] 长输出不撞 5/50 上限，或降级有日志
- [ ] 群文件相关命令有明确不可用提示
- [ ] 不改 kanna 源码（改动必须单独立 ticket 并说明阻塞点）

## 备注

`合刀` 是 MVP 的第三条链路；本 ticket 不负责启动序列（17）。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/16-kanna-core` @ `51fb4ec`，合并 commit `c922248`
- 带两个外部仓库全量：392 passed + 1 xfailed + 61 subtests；无外部仓库：252 passed + 21 skipped
- 命令：绑定账号/合刀/预约/挂树/查树/成员管理可用；监控降级；群文件命令“不可用”且不谎报成功
- 证据：`查树` 200 成员在 5 档发 5 条（其余 WARN 丢弃）、50 档 16 分片全发；preprocessor 同事件只一次；身份键全为 int vuin
- 部署阻断：kanna 无条件 import `multicq_send` 与 `convert2img.convert2img`，两者未入库 → 必须从主 checkout 部署（已有 §8 说明），并预建 `resource/data/temp/`
- `查刀` 不是 kanna 真实命令（用 `状态`/`今日出刀`/`查树` 覆盖）
