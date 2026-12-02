# Gensokyo idmap 事实（核实版）

> 上一版同名文档在评估会话中丢失；本版基于 2026-12-01 对 `Gensokyo-NewQQ`（HEAD `baa401e`）
> 与运行实例 `/home/coffee/Applications/Gensokyo` 的只读调查重写。标注【核实】的条目有代码
> 行号或数据库实测；【推断】为证据推出但未直接证实。

## 1. 结论数字

| 项目 | 数值 |
| --- | --- |
| `idmap-identity.db` 的 `ids` bucket | 92 key = 46 正向 + 46 反向【核实】 |
| 正向条目构成 | 42 条 32 位 hex openid + 4 条数字孤儿【核实】 |
| 可由算法复现 | 42 条中 41 条；1 条被手工**身份锚定**成 `<owner_qq>`【核实】 |
| `config` bucket | 8 条（6 条 `<vuin>:type` + 2 条 `permit_receive_all_qq_group_messages`）【核实】 |
| `UserInfo` bucket | 4 条（昵称，可用于切流前认人）【核实】 |
| `idmap-msg.db` | 独立 bbolt，`cache` 桶硬编码 6 分钟 TTL，无长期数据【核实】 |
| 旧 `idmap.db` | 不存在，双写/旧库迁移分支未参与运行【核实】 |

**导入时必须剔除的 4 条数字孤儿**：

```
ids/217140502  -> 207211570
ids/<owner_qq> -> 200415875
ids/326946221  -> 219030737
ids/496022852  -> 967304041
```

它们的 key 是 C2C 用户的 **vuin**，value 是把该数字串再 hash 一次的结果，没有对应 `config`
条目——是重复身份，不是别名。注意 `<owner_qq>` 同时是另一条 openid 的锚定值，两者不要混。

## 2. 算法（`idmap/service.go:323-355`、`idmap/new_service.go:195-209`）

1. 输入是原始 id 字符串本身；`md5` 后转 32 位 hex（不加盐、不拼 `uin`、不做大小写归一）。
2. 只保留 `'0'..'9'`，丢掉 `a-f`，一般剩约 20 位。
3. 取前 `length` 位；不足时**在右侧补 `'0'`**。
4. `strconv.ParseInt(..., 10, 64)`——前导零被吃掉，所以最终 vuin 可能不足 9 位
   （实例：`BEEF0006…` 的 9 位串是 `028473313`，实际 vuin `28473313`）。
5. 冲突重试：`digits` 从 9 递增到 18，同一 md5 数字串多取一位；以反向 key `row-<id>` 是否
   存在为判据；18 位仍冲突则报错。

正/反向映射（`new_service.go:212-224`）：

- 正向 `ids/<openid>` → 8 字节大端 int64
- 反向 `ids/row-<十进制 vuin>` → openid 字节串

## 3. 持久化布局（`new_service.go:26-36, 49-96`）

`idmap-identity.db`（bbolt）：

| bucket | key | value |
| --- | --- | --- |
| `ids` | openid 原文（隔离开启时 `<uin>:openid`） | 8 字节大端 int64 |
| `ids` | `row-<vuin>` | openid 字节串 |
| `config` | `<vuin>:type` → `group` / `group_private` | 字符串 |
| `config` | `<群 openid>:permit_receive_all_qq_group_messages` | `1` |
| `UserInfo` | `<rawID>:<userID>` | JSON `{"nickname","remark","user_id"}` |

`idmap-msg.db`：`cache`（真实 message_id ↔ 虚拟消息号、`ts:`）、`latest_by_group_user`、
`latest_expires_at`。

## 4. 运行实例实际取值（`/home/coffee/Applications/Gensokyo/config.yml`）

| 配置 | 取值 | 位置 |
| --- | --- | --- |
| `app_id` | `1906062656` | `:12` |
| `uin` | `4011264549` | `:13` |
| `use_uin` | `true` | `:14` |
| `idmap_isolation` | `false` | `:15` |
| `hash_id` | `true` | `:49` |
| `op_userid_type` | `"vuin"` | `:50` |
| `msgid_ttl_seconds` | `3600` | `:51` |
| `master_id` | `["<owner_hash_vuin>","<owner_qq>"]` | `:65` |
| `remove_at` | `false` | `:115` |
| `convert_other_at` | `false` | `:116` |
| `string_ob11` | `false` | `:178` |
| `union_id` | `false` | `:192` |

**TTL 有两套，别照抄注释**：`cache` 桶的 message_id 映射是硬编码 **6 分钟**（`new_service.go:959-1005`），
`msgid_ttl_seconds=3600` 只作用于 `latest_by_group_user` / `latest_expires_at`（`:1042-1058`）。

## 5. 双推去重与 @ 归一化（改造时要照搬的行为）

- **按消息 ID 去重**：`botgo/event/event.go:33` 全局 `sync.Map`，AT（`:170`）、C2C（`:184`）、
  全量（`:326`）三个入口共用 `LoadOrStore(data.ID)`；每 5 分钟整表清空（`:17-30`），去重窗口 ≤5 分钟。
- **to_me**：AT 事件恒为 `true`（`Processor/ProcessGroupMessage.go:39`）；全量事件遍历
  `mentions`，`IsYou` 才置 true（`ProcessGroupNormalMessage.go:99-108`）。
- **文本归一化**：`RevertTransformedText`（`handlers/message_parser.go:1785`）把 self-@ 剥掉
  （全量消息必剥；AT 消息在 `remove_at=false` 时转成 `[CQ:at,qq=4011264549]`），其他 `<@openid>`
  因 `convert_other_at=false` **原样保留**、不建映射。

## 6. 被动回复台账（nb2 兼容层必须自己实现）

Hoshino 的 `bot.send` 从不带 `message_id`，Gensokyo 会用 `latest_by_group_user` 反查该群/该用户
最近一条真实 message_id，使发送变成**被动回复**。6 分钟 `cache` + 1 小时 `latest_*` 就是它的
配额窗口。nb2 侧不搬历史消息映射（无长期数据），但必须复刻这张台账，否则所有回复都变**主动消息**。

## 7. 导入规则（给 nb2 导入器）

1. 只读复制 `idmap-identity.db` 快照，不直接打开线上文件。
2. 导入 42 条 openid 映射；剔除 4 条数字孤儿。
3. 应用 override 表，默认含 `<pinned_openid> → <owner_qq>`。
4. 从 `config` 桶 `<vuin>:type` 分类身份：4 条 `group_private` 是 C2C 用户，剩余条目在导入脚本里
   打印确认（`permit_receive_all_qq_group_messages` 有 2 条，推测即 2 个已开全量消息的群）。
5. 把群身份写入**群注册表**种子，避免冷启动时广播只覆盖“已产生事件”的群。
6. 校验：正向数必须等于 `42 + override 数`；每条都能反查回 openid；`self_id` 固定 `4011264549`。
7. 新 openid 用第 2 节算法分配，先查反向表再落库，冲突按 9→18 位重试。
