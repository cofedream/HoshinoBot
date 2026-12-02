# 03 — spike：归一化最小验证

Status: resolved
Type: spike
Blocked by: 01
Estimate: 1 人日

## 问题

Hoshino 的触发器假设 `message[0]` 是 `text`、`ev['to_me']` 来自 OneBot 的 at 段、`on_fullmatch` 要求整条消息只有一个段。在把 01 的原始 payload 喂给兼容层之前，先做一个 100 行以内的探针，确认这三条假设能被修复。

## 做法

1. 从 `01-payload/` 取样本，写一个**不进主仓**的归一化函数（放 `spike/03-normalize/`）：
   - 按 `message_id` 去重，同一 id 保留 AT 事件；
   - 剥掉消息开头指向 bot 的 `mention_user`；
   - 用 `mentions[].is_you` 计算 `to_me`；
   - 把其他 `<@openid>` 转成 `[CQ:at,qq=<vuin>]`（或按配置保留）。
2. 断言：归一化后的文本能被 `^查卡` 前缀匹配；`to_me` 在 AT 事件为 true；双推样本只执行一次。
3. 把“输入 JSON → 期望归一化结果”保存成测试向量。

## 验收

- [ ] `03-normalize.md` 记录三个断言的结果
- [ ] 测试向量落盘（供 06 复用），至少覆盖：AT 文本、全量 @bot、双推同 id、@他人、图片+文本
- [ ] 若去重后 AT 与全量内容不一致，说明保留哪一条、为什么
- [ ] 结论若与 06 的设计冲突（例如 AT 事件没有 mentions），写进 `01-payload.md` 的“意外”小节

## 备注

这个探针代码不进主仓；它的价值是测试向量与结论，不是实现。

## Comments

### 2026-12-01 结果

已执行，结论见 `.scratch/nb2-migration/spike/03-*.md`；原始数据在同目录的 jsonl/json。
