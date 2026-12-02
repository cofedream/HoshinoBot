# 06 — 事件代理与 OneBot 形状

Status: resolved
Type: task
Blocked by: 05, 03
Estimate: 3 人日

## 问题

插件要看到 OneBot v11 形状的 `ev`：`ev['group_id']`、`ev['user_id']`、`ev['message_id']`、`ev['to_me']`、`ev.sender.role`、`ev['raw_message']`、`ev['message']`。adapter-qq 的事件字段不同，且存在 **AT 与全量双推** 与 **mention 首段** 两个 P0。

## 做法

1. `hoshino/compat/event.py`：把 `GroupAtMessageCreateEvent` / `GroupMessageCreateEvent` / C2C 事件包成 `CQEvent` 同形对象；提供 `__getitem__`、属性访问、`sender`、`message`、`raw_message`、`to_me`、`self_id`、`group_id`/`user_id`（vuin）。
2. 去重：按原始 `message_id` 的 TTL 缓存（默认 **2 分钟**）。01 在全量模式未观察到双推，去重保留给“未开全量消息、走 AT 事件”的群，同 id 优先保留 AT 事件。
3. 归一化（按 01/03 实测固定）：用 `mentions[].is_you` 判定 self mention（**不能比较 `self_id`**：bot 的 mention openid 与 appid/READY user.id 都不同）→ 剥掉首段 self mention → 对紧随的 text 段 `lstrip()` → **若该 text 为空则删除**（否则 `on_fullmatch` 的 `len==1` 判断会被空段破坏）→ 用 `mentions` 计算 `to_me` → 其他 `<@openid>` → `CQ:at,qq=<vuin>` 或保留。
4. `group_id` 与 `group_openid` 同值（01 已实测），API 的 `group_id` 参数直接传它；`group_id` 的 vuin 走 idmap（10 的 API），未登记时创建并写入**群注册表**。
5. overlay 字段：`ev['prefix']`、`ev['match']` 由触发器写入。

## 验收

- [ ] 若出现双推：只产出 1 个事件、AT 优先；全量模式下单事件
- [ ] 归一化后 `ev.message[0].type == "text"`，`^查卡` 能被匹配
- [ ] `to_me` 在全量 @ 时按 `mentions` 修正为 true
- [ ] `ev['group_id']` / `ev['user_id']` 是 int（vuin）
- [ ] 每条事件日志含 `openid → vuin`

## 备注

与 08 的触发器链共用事件对象；先于 08 完成。
