# 22 — 旧适配层设计里的 `_hash_id` 标注为未采用

Status: resolved
Type: task
Blocked by: 20
Estimate: 0.2 人日

## 问题

`docs/qq-official-adapter-design.md` §8.1 仍写着 sha256 的 `_hash_id` 合成规则，
很容易被误读成当前实现；实际 nb2 走的是 Gensokyo 的 md5 → vuin（ADR-0001）。

## 做法

1. 文档顶部加“历史设计，未采用”横幅，指向 nb2 评估与 ADR-0001。
2. §8.1 的 `_hash_id` 前加“未采用”说明，指出 `hoshino/identity/vuin.py` 与
   `hoshino/identity/store.py` 的实际实现，以及消息 id 的 `MessageIdMap`。
3. §8.2 的 JSON 持久化同样标注为历史方案，现行是 SQLite 身份表。

## 验收

- [x] 读到 §8.1 时能立刻知道 sha256 方案没有落地
- [x] 文档给出实际算法与持久化的代码位置
- [x] 不改历史草案正文，只加标注

## Comments

### 2026-12-02 结果

- 顶部横幅、§8.1、§8.2 三处标注已加；原始 `_hash_id` 代码块保留作历史记录。
