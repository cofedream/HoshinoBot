# 复用 Gensokyo 的 idmap 作为身份唯一事实来源

官方平台只提供 openid 且不能反查 QQ 号，而 kanna、sldao、pcr_query 等既有数据以 int64 为
主键——这些 int64 是 Gensokyo 用 md5 派生并持久化的 **vuin**。因此 nb2 兼容层不实现新的 ID
体系，而是把 `idmap-identity.db`（bbolt）**导入** nb2 的持久映射表：已有 42 条 openid 映射原样
保留，新 openid 用同一算法（md5 → 十进制数字 → 9–18 位 → 右补零 → `ParseInt`）分配，并保留一张
显式 override 表用于**身份锚定**（线上先例：`BEEF001D… → <owner_qq>`）。

## Considered Options

- **直接用 openid 字符串**：要改 10+ 张表的主键类型并迁 SQLite，且 openid 是 32 位 hex，`int()`
  直接报错。
- **新 hash 方案**：算法干净，但所有既有绑定数据全部变成孤儿。
- **复用 Gensokyo idmap**（选中）：数据零迁移，代价是兼容层要长期兼容 bbolt 的库结构，且切流必须原子。

## Consequences

- Gensokyo 与 nb2 绝不能同时分配 ID；**切流**必须在**冻结窗口**内完成快照、导入、启动。
- 导入必须剔除 4 条数字孤儿（`217140502→207211570` 等重复身份），并逐条校验 42 条映射。
- 新 openid 的首次分配发生在 nb2 内，算法与冲突重试规则必须与 Gensokyo 保持一致，否则将来
  无法用同一份数据对账。
