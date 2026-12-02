# 07 — Bot 代理与被动回复台账

Status: resolved
Type: task
Blocked by: 06
Estimate: 4 人日

## 问题

插件通过 `bot.send(ev, msg, at_sender=True)`、`bot.finish`、`bot.silence`、`bot.get_self_ids()` 以及与 nb1 相同的 API 名发消息。官方平台要求：被动回复要带 `msg_id`、有 5/50 次与 60 分钟配额；一条消息只能一种 `msg_type`。

## 做法

1. `hoshino/compat/bot.py`：`send` / `send_group_msg` / `send_private_msg` / `send_msg` / `get_group_info` / `get_group_member_info` / `set_group_ban` / `delete_msg` / `get_self_ids`；`finish` 抛 `FinishedException`（与 nb1 同名）。
2. **被动回复台账**：按 `(group_openid, user_openid)` 记录最近真实 message_id（6 分钟）与已用次数（5 或 50，60 分钟窗口）；不带 `message_id` 的发送先查台账。
3. 台账耗尽 → 检查群 `allow_proactive_msg` → 走主动消息（限流 60/30 qpm、单群 1000/天）；未开则降级为日志 + 丢弃。
4. 消息拆分：文本与图片分段发送（一条消息一种 `msg_type`）；**多图必须拆条或 `concat_pic`**（adapter 1.7.4 只取 `image[-1]`，02 已确认）；文本+图片按 02 的视觉结论决定是否拆；总条数计入配额；超长按 40054007 分片。
5. `at_sender`：能渲染就渲染，不能就退化为前缀昵称；`msg_seq` 全局递增，失败 +1 重试。

## 验收

- [ ] 沙箱群：文本、图片、at、引用各一条成功
- [ ] 连续 6 条被动回复：全部成功（02 已实测 ≥6）
- [ ] 两张图一条：拆成两条，或合成一张后单条发出
- [ ] 文本+图片：按 02 的视觉结论实现（保留/拆分）
- [ ] 主动消息在未开开关的群：有明确 WARN 日志，不抛未捕获异常
- [ ] `bot.finish` 中断当前 handler，后续代码不执行
- [ ] `bot.silence` 只影响当前群，不误杀其它 group 的响应
- [ ] 超长消息分片，条数计入台账

## 备注

台账持久化到内存即可（6 分钟窗口），但进程重启后从空开始；不要持久化，避免脏数据。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/07-bot-proxy` @ `0345707`，合并 commit `9ba6dbd`
- `pytest -q` → 178 passed（新增 37）
- 覆盖：被动台账 5/50 档、6 分钟窗口、`msg_seq`、主动消息开关与限流、多图拆条、文本+图片同条、长文分片、`at_sender` 降级、`finish`/`silence`、vuin→openid
- 关键核实：`get_group_bot_state(group_id=)` 存在，返回 `member_role`，5/50 档判定成立
- 偏差：`silence` 实现为“当前群+用户不回复”，非 nb1 禁言；`delete_msg` 依赖 `remember_event`（08 分发时必须调用）
