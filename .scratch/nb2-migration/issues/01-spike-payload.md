# 01 — spike：抓原始 payload

Status: resolved
Type: spike
Blocked by: —
Estimate: 1 人日

## 问题

adapter-qq 的真实事件到底长什么样，有三件事查文档定不了：

1. 同一条 `@bot` 消息是否**同时**以 `GROUP_AT_MESSAGE_CREATE` 和 `GROUP_MESSAGE_CREATE` 推送（**AT 与全量双推**）；
2. **全量消息**事件里 @bot 是不是消息开头的 `mention_user`、`to_me` 是否为 `false`；
3. adapter 要求必填的 `group_id` 到底是什么——官方事件文档只有 `group_openid`，两者是否同一个值。

## 测试夹具

- 应用：`1905723448`（`QQ_IS_SANDBOX=true`，凭证见本地 `.env`）
- 群：`group_openid BEEF9999000000000000000000000000`
- 成员：`member_openid BEEF001D000000000000000000000000`
- 算法预期（仅用于核对映射实现，不代表已入库）：群 `940121072`、成员 `<owner_test_vuin>`

> openid 是应用级作用域：这两个值不在生产 idmap 的 42 条里。本 ticket 只验事件形状，不验身份连续性。

## 做法

1. 最小脚本起 adapter-qq，两个 handler 都开，原样打印事件 JSON。
2. 在群里依次发：纯文本、`@bot 查卡`、`@bot` + 图片、`@bot` + `@他人`、图片 + 文本、引用回复、私聊一条。
3. 每条事件落盘，**不加工**，带时间戳与 handler 名。
4. 对同 `message_id` 的两个事件做 diff（handler / to_me / content / mentions / author.member_role）。

## 验收

- [ ] `.scratch/nb2-migration/spike/01-payload/` 每个场景至少 1 条原始 JSON
- [ ] `01-payload.md` 结论表：双推 是/否；mention 是否首段；`to_me` 实际值；`member_role` 实际值；`group_id` 真身
- [ ] 若双推：给出同 id 两事件的完整 diff
- [ ] 若 `group_id` ≠ `group_openid`：说明它是什么、是否稳定、能否从事件推导
- [ ] 记录 adapter-qq 版本号

## 备注

结论直接决定 06 的去重窗口与 01 的 `group_id` 参数策略；不通过不改兼容层。

## Comments

### 2026-12-01 结果

已执行，结论见 `.scratch/nb2-migration/spike/01-*.md`；原始数据在同目录的 jsonl/json。
