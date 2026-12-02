# NoneBot2 + adapter-qq 迁移评估（接受能力回退）

> **结论先行**
>
> 1. **技术上可行，而且是 nb2 生态里唯一能做到"真单进程 + 个人 QQ 场景可落地"的方案**：
>    bot 一个进程，`adapter-qq` 直连腾讯官方 WebSocket/WebHook，不需要 NapCat/Lagrange。
> 2. **工作量是"换 NapCat"的几十倍**：启用模块达到可用约 **33～55 人日（7～11 周）**；
>    最小可用（@ 文本 + 图片 + 1 条命令）约 **10～15 人日（2～3 周）**。
> 3. 相对 [2026-11-30 的评估](qqbot-migration-assessment.md) 有 **三处更正**：
>    群成员角色 `member_role` 已在消息事件里；群成员/禁言/踢人/入群审批接口已进 adapter-qq 1.7.4
>    （但平台只对内邀应用开放）；群全量消息仍需群主在群设置里开。
> 4. **最大代价不是代码，是身份。** openid 不能反查 QQ 号，kanna 的账号绑定、
>    `service_config` 的分群开关、黑白名单/超管配置全部失效；要么重绑，要么做一条迁移通道。
>
> 评估日期：2026-12-01 ｜ 基线：nonebot2 2.5.0 / nonebot-adapter-qq 1.7.4 / Python 3.10.22

---

> **2026-12-01 复核更正（执行以 `.scratch/nb2-migration/spec.md` 与 `nb2-idmap-gensokyo.md` 为准）**
>
> - 身份映射不是 46 条：46 条正向里 **42 条是真 openid**，4 条是数字孤儿（需丢弃）；42 条中 41 条可由算法复现，1 条被锚定为真实 QQ `<owner_qq>`。
> - “openid → int64 哈希映射”**不需要重新实现**：直接导入 Gensokyo 的 `idmap-identity.db`（ADR-0001），kanna/sldao 数据零迁移。
> - `msgid_ttl_seconds=3600` 只作用于 `latest_*`；`cache` 桶是硬编码 **6 分钟**，别照抄注释。
> - 工期按 spec 的 **40 人日**执行；本文的 33～55 仅作背景区间。

## 1. 范围与前提

**做：**

- 用 nb2 + `nonebot-adapter-qq` 替换 nb1 + aiocqhttp；
- 保留 Hoshino 的 `Service` / `trigger` / `priv` 语义，用兼容层把插件 API 桥到 adapter-qq；
- 群 @ 消息、群全量消息（群主开启时）、C2C 私聊、群成员变更、入群申请；
- 文本、图片（URL / 本地文件上传）、@（尽力）、引用回复；
- 群注册表、openid 配置、主动消息闸门；
- 启用中的 4 个模块（botmanage / priconne / pcr-query / kanna）的回归。

**不做 / 接受回退：**

- 没有群列表、好友列表、群文件上传、合并转发、撤回事件、撤回他人消息；
- 默认只能收到 @ 消息；全量消息要群主逐群开；
- 主动群消息要群主逐群开；被动回复受 5 条/60 分钟限制；
- 群成员列表/禁言/踢人/审批：adapter 有接口，但**平台只对内邀应用开放**，拿不到就降级；
- `groupmaster` 的反撤回、`picfinder` 的引用搜图、`pcrjjc2` 的 geetest 网页等按"不可用"处理。

---

## 2. adapter-qq 1.7.4 现在能做什么

### 2.1 能力矩阵

| 能力 | adapter-qq 1.7.4 | 说明 | 对 Hoshino 的影响 |
| --- | --- | --- | --- |
| 群 @ 消息 | ✅ `GroupAtMessageCreateEvent` | 需 intent `c2c_group_at_messages` | 所有指令默认必须 @ |
| 群全量消息 | ✅ `GroupMessageCreateEvent` | 需群主开"获取全部消息" | 不开则 keyword/fullmatch 收不到非 @ 消息 |
| C2C 私聊 | ✅ `C2CMessageCreateEvent` | 被动回复；主动需用户先发起 | 私聊推送基本作废 |
| 群成员角色 | ✅ `author.member_role`（member/admin/owner） | 2026 新增 | `priv` 的群管判断可保留 |
| 群成员列表/信息 | ✅ `get_group_members` / `get_group_member` | **仅内邀应用** | 内邀可用，否则降级 |
| 禁言 | ✅ `set_group_members_mute` | 仅内邀 | `util.silence` 内邀可用 |
| 踢人/黑名单 | ✅ `batch_remove_group_members` / `post_group_member_blacklist` | 仅内邀 | `groupmaster` 部分可恢复 |
| 入群审批 | ✅ `get_group_join_request_list` / `approval_join_request` | 仅内邀 | 可替代 `on_request` |
| 群信息 | ✅ `get_group_info`（名称/人数/标签） | 可能同样受内邀限制 | 群注册表可补名字 |
| 群列表 | ❌ 没有 | — | 必须自建注册表 |
| 好友列表 | ❌ 没有 | — | `ls -f`、按好友广播作废 |
| 撤回事件 | ❌ 没有 | 只有 `GroupMsgReject/Receive`（审核/接收） | 反撤回作废 |
| 撤回他人消息 | ⚠️ 群管理员可撤回普通成员（2 分钟内） | `delete_group_message`，超时不可撤回 | 反滥用可保留；反撤回仍无事件 |
| 合并转发 | ❌ 没有 | — | 拆成多条 |
| 群文件上传 | ❌ 没有 | 只有媒体发送 | kanna 的 `upload_group_file` 作废 |
| 群公告/名片/头衔/戳一戳 | ❌ 没有 | — | 相关功能删除 |
| 主动群消息 | ⚠️ 需 `allow_proactive_msg` | 群主逐群开 | 定时推送大面积失效 |
| 被动回复 | ⚠️ 5 次/60 分钟；bot 开发者为群主/管理员时 50 次 | `msg_seq` 自增 | 50 次基本够；长输出仍要合并 |
| 文本 @ 用户 | ⚠️ `mention_user` → `<@openid>` | 文本是否解析需实测；Markdown 明确支持 | 70 处 `at_sender` 退化 |
| 图片 | ✅ URL / `file_image(bytes)` | ≤10MB 直传，>10MB 分片 | `R.img` 要改上传 |
| 语音/视频/文件 | ✅ `file_audio/video/file` | — | 可用 |

### 2.2 与 2026-11-30 评估的三处更正

1. **群角色能拿到。** 旧评估说"拿不到 role"；现在 `GroupMemberAuthor.member_role` 是
   `Literal["member","admin","owner"]`，`priv.get_user_priv` 的群管/群主分支可以保留，
   只需把 `ev.sender.role` 映射到 `author.member_role`。
2. **群管理接口已经不是"完全没有"。** adapter-qq 1.7.4 已封装成员列表、成员信息、禁言、
   踢人、黑名单、入群审批、群信息；但第三方 SDK 文档同样注明**只对内邀应用开放**。
   所以这不是"平台没能力"，而是"你的应用有没有权限"——接入前先确认。
3. **群全量消息是"群主开关"，不是"平台不支持"。** 群主在群设置里把
   "机器人可获取的群聊消息范围"设为全部消息，adapter 就能收 `GROUP_MESSAGE_CREATE`；
   不开则只有 @ 消息。

---

## 3. 迁移后的架构（单进程）

```
QQ 用户 ──→ 腾讯官方服务器 ──WebSocket/WebHook──→ python run.py
                                                    └─ nb2 driver + adapter-qq + Hoshino 兼容层 + 插件
```

**本机只有 bot 一个进程。** 这是和 nb1/OneBot 方案的本质区别。

兼容层（新增，约 700～1,000 行）分四块：

1. **事件代理**：把 adapter-qq 的 `GroupAtMessageCreateEvent` 等包成 Hoshino 熟悉的
   "OneBot 形状"事件：`group_id` / `user_id` / `message_id` / `self_id` / `sender.role` /
   `to_me` / `raw_message`，并提供 `ev['prefix']`、`ev['match']` 等 overlay 字段。
2. **消息模型**：定义与 nb1 同形的 `Message` / `MessageSegment`（text/image/at/reply/record），
   让插件的 `MessageSegment.image(...)`、`ev.message.extract_plain_text()` 继续可用；
   发送时再转成 adapter-qq 的 `Message`。
3. **Bot 代理**：`send` / `finish` / `silence` / `get_self_ids` / `config` / `loop`，
   以及 `send_group_msg` / `send_private_msg` / `get_group_list` 等 API 的映射。
4. **命令会话**：`CommandSession` 的 `ctx` / `send` / `finish` / `current_arg_text` /
   `argv` / `state`，以及 `nonebot.argparse.ArgumentParser`、`nonebot.permission` 的等价物。

> 设计取舍：**保持 OneBot 形状**，而不是把 135 个入口改成 adapter-qq 原生。
> 这样 3.2 万行业务代码基本不动；代价是兼容层要长期跟着 adapter-qq 演进。

---

## 4. 映射表

### 4.1 事件

| nb1 / OneBot | adapter-qq | 备注 |
| --- | --- | --- |
| `message.group` | `GroupAtMessageCreateEvent` | 默认只有 @ |
| `message.group`（全量） | `GroupMessageCreateEvent` | 群主开全量 |
| `message.private` | `C2CMessageCreateEvent` | 只对已发起会话的用户 |
| `notice.group_increase` | `GroupMemberAddEvent` | 需 intent `group_members` |
| `notice.group_decrease` | `GroupMemberRemoveEvent` | 同上 |
| `notice.group_recall` | ❌ | 无对应事件 |
| `request.group.invite` | `GroupJoinRequestEvent` / `GroupAddRobotEvent` | 入群申请/被拉群 |
| `notice.friend_add` | `FriendAddEvent` | — |

### 4.2 消息段

| OneBot 段 | adapter-qq | 处理 |
| --- | --- | --- |
| `text` | `text` | 直接转 |
| `image` + http(s) URL | `image(url)` | 直接转 |
| `image` + `file://` / `base64://` / 本地路径 | `file_image(bytes)` | 读文件后上传；>10MB 分片 |
| `at(qq)` | `mention_user(openid)` | 文本 @ 需实测；Markdown 的 `<qqbot-at-user>` 才稳 |
| `reply(id)` | `message_reference` / `msg_ref_id` | 尽力保留 |
| `record` | `audio` / `file_audio` | 需公网 URL 或上传 |
| `face` / `redbag` / `poke` / `node` | ❌ | 丢弃或降级为文本 |

### 4.3 Bot API

| Hoshino 调用 | adapter-qq | 说明 |
| --- | --- | --- |
| `bot.send(ev, msg, at_sender=True)` | `bot.send(ev, qq_msg)` | 自动带 `msg_id`/`msg_seq`；@ 需附加 `mention_user` |
| `bot.send_group_msg(self_id, group_id, msg)` | `send_to_group(group_openid, msg)` | 主动消息，需 `allow_proactive_msg` |
| `bot.send_private_msg(self_id, user_id, msg)` | `send_to_c2c(openid, msg)` | 只能被动；主动需用户先说话 |
| `bot.get_group_list()` | ❌ | 自建注册表（`GroupAddRobotEvent` + 首条消息 + `get_group_info`） |
| `bot.get_group_member_list()` | `get_group_members(group_openid=...)` | 仅内邀 |
| `bot.get_group_member_info()` | `get_group_member(group_openid, member_openid)` | 仅内邀 |
| `bot.set_group_ban()` | `set_group_members_mute(group_id, members)` | 仅内邀 |
| `bot.set_group_kick()` | `batch_remove_group_members` | 仅内邀 |
| `bot.delete_msg()` | `delete_group_message` / `delete_c2c_message` | 一般只能删自己发的 |
| `bot.get_friend_list()` | ❌ | 删除该功能 |
| `bot.send_group_forward_msg()` | ❌ | 拆成多条 |
| `call_action('upload_group_file')` | ❌ | 改发 `file_file` 附件 |
| `bot.get_self_ids()` | `nonebot.get_bots().keys()` | 单账号即 1 |

---

## 5. 逐模块影响（启用集）

启用集：146 文件 / 32,399 行 / 135 个入口 / 22 个命令 / 13 个定时 / 5 个 broadcast /
189 处 `bot.send` / 58 处 `bot.finish` / 70 处 `at_sender` / 12 处裸 CQ 码。

| 模块 | 行数 | 入口 | 迁移后可用度 | 主要缺口 | 改动量 |
| --- | --- | --- | --- | --- | --- |
| `botmanage` | 440 | 14（9 命令） | 部分 | 群列表/好友列表/群文件没有；`ls -f` 废；broadcast 受主动消息限制；feedback 私聊需先会话 | 中（约 60% 文件） |
| `priconne` | 2,728 | 38 | 大部分 | 默认必须 @；news/comic/reminder 的 5 个 broadcast 受群主开关限制；70 处 `at_sender` 弱化 | 低（<10%）+ 运营配置 |
| `pcr-query` | 10,641 | 10 | 基本全部 | 主要是 `bot.finish` 和图片适配；无用户绑定，无数据迁移 | **极低** |
| `kanna_connection_redive_2` | 18,590 | 73（10 命令） | 大部分 | 账号绑定是 QQ 号，openid 无法映射；`upload_group_file` 5 处废；`offline_file` 通知废；5 条回复上限 | **高**（数据 + 发送层） |

**其余模块（未启用）：**

- `pcrjjc2`：绑定/推送改 openid；geetest 的 Quart 路由必须重写或砍掉；私聊被动。
- `pcrclanbattle`：一键入会依赖成员列表，需内邀；其余可跑。
- `groupmaster`：反撤回、反滥用撤回、入群审批大部分作废（角色判断可保留）。
- `picfinder`：C2C 图片搜索可行，引用/私聊行为弱化。
- `kancolle` / `twitter` / `mikan` / `hourcall`：代码改动小，推送受主动消息限制。
- `setu`：图片发送可行，但官方平台有内容审核风险。

---

## 6. 身份与数据迁移（最大的隐性成本）

### 6.1 openid 不能反查 QQ 号

- 群成员是 `member_openid`，单聊是 `user_openid`，每个机器人一套；
- `union_openid` 只能跨机器人关联，**不能映射回 QQ 号**；
- 换 appid 后所有 openid 变化，数据再次失效。

### 6.2 会失效的数据

| 数据 | 位置 | 影响 |
| --- | --- | --- |
| 超管/黑名单/白名单 | `hoshino/config/__bot__.py` | 全部要换成 openid |
| 分群服务开关 | `~/.hoshino/service_config/*.json` | 群号变 openid，旧配置作废 |
| kanna 游戏账号绑定 | SQLite `user_id: int` | 旧 QQ 号无法匹配，且字段要改成字符串 |
| pcrjjc2 竞技场绑定 | `binds.json` | 同上 |
| kanna WebUI 的按 QQ 查询 | `webui/api.py` | 查询条件要改 openid |

### 6.3 推荐的迁移通道（而不是让用户重绑）

kanna 绑定的是**游戏账密/token**，让用户重填成本极高。建议保留旧 bot 一个迁移窗口：

1. 旧 bot（nb1）加一条 `迁移码` 指令，按旧 QQ 号生成一次性 code 并落库；
2. 新 bot 加一条 `绑定迁移码 <code>`，把旧 QQ 记录挂到新 openid；
3. 迁移期双跑（旧 bot 只管迁移，新 bot 管业务），两周后下线旧 bot。

这条通道约 **2～3 人日**，但能把"所有用户重绑"变成"发一条指令"。

---

## 7. 主动消息与被动回复：最容易上线后才发现的问题

1. **被动回复 5 次/60 分钟，bot 开发者是群主/管理员时 50 次。** adapter-qq 的 `send()`
   会自动递增 `_reply_seq`，第 6 条（或第 51 条）被平台拒绝。50 次基本够用，但长帮助、
   名单、分页仍要合并；C2C 与群回复共用同一个 `msg_id` 的计数。
2. **主动消息要群主逐群开，且有限额。** 广播/定时任务前应查
   `get_group_bot_state(group_id).allow_proactive_msg`；限额是 Bot 60 qpm（认证）/30 qpm（未认证）、
   单群 1000 条/天、单关系 20 qpm。为 false 的群直接跳过并记日志，否则会"每条都失败、日志刷屏"。
3. **群全量消息也要群主开。** 不开时 `on_keyword` / `on_fullmatch` 收不到非 @ 消息，
   等于所有功能都必须 @ 触发。这是最大的产品行为变化。
4. **文本 @ 不确定。** adapter-qq 有 `mention_user`（渲染 `<@openid>`），但官方明确支持的是
   Markdown 的 `<qqbot-at-user id="..."/>`；文本 @ 需要沙箱实测。不行就把 70 处
   `at_sender` 降级为"不 @ 或改 Markdown"。

---

## 8. 复核：在"openid 当 QQ 号、权限全开、全量消息"前提下，还剩什么

先确认三个前提带来的收益：

| 旧问题 | 状态 |
| --- | --- |
| 必须 @ 才能触发 | ✅ 全量模式解决（但引入下面 P0-1/P0-2） |
| 拿不到群角色 | ✅ `author.member_role` 可用 |
| 成员/禁言/踢人/审批不可用 | ✅ adapter 已封装，内邀权限到手即可用 |
| 被动回复只有 5 次 | ✅ bot 开发者是群主/管理员时为 **50 次** |
| openid 数据不可迁移 | ✅ 接受重绑/重键 |

但仍有 **5 个 P0**，其中 3 个是"权限和全量模式都解决不了"的。

### 8.1 P0：不处理就会出错

| # | 问题 | 证据 | 后果 | 处理 |
| --- | --- | --- | --- | --- |
| 1 | **@ 消息可能双事件重复**：同一条消息同时以 `GROUP_AT_MESSAGE_CREATE` 和 `GROUP_MESSAGE_CREATE` 推送 | 官方说明"相同 msg_id 可能重复推送"；第三方实现明确按 `id` 做 AT/full 去重 | 每条 @ 指令执行两次：抽卡两次、绑定两次、扣次数两次 | 入站按 `event.id` 做 TTL 去重（5 分钟），同 id 优先保留 AT 事件 |
| 2 | **全量事件里 @bot 是消息开头的 `mention_user`，且 `to_me=False`** | 实测 `content="<@BOT> 查卡"` → `[mention_user, text]`，`to_me=False`；`GroupAtMessageCreateEvent` 才置 `to_me=True` | Hoshino 的 `PrefixTrigger` 要求 `message[0].type=="text"`，`on_fullmatch` 要求 `len(message)==1`，`only_to_me` 看 `to_me` → **@ 的 prefix/fullmatch/only_to_me 指令全部不触发** | 兼容层在 trigger 前剥掉开头指向 bot 的 mention，并据 `mentions[].is_you` 计算 `to_me`；或去重时保留 AT 事件 |
| 3 | **int → str 的类型迁移**，不只是值变了 | openid 形如 `A1B2C3…`，`int()` 直接 ValueError；kanna `database/models.py` 10+ 张表 `user_id: int`、`util/member.py`、`monitor_registry.py:140`、`login.py`、`member/__init__.py:70`；`botmanage/service_manage.py:93 int(gid)`；`group_leave.py` 的 `^\d+$` | kanna 绑定/成员名/监控注册/DB 主键全部炸；超管按群号启用服务的命令也炸 | 二选一：(a) 全量改 `str` + DB 迁移；(b) 兼容层做 **openid → 稳定 int64 映射**（哈希 + 持久化反查表），插件和 DB 继续用 int。推荐 (b)，改动集中在兼容层，代价是碰撞处理与反查表备份 |
| 4 | **群注册表冷启动**：没有群列表 API，openid 不能从旧群号推导 | `GroupAddRobotEvent` 只在被拉群时触发；`get_group_info` 需要已有 group id | 迁移后第一次定时广播只覆盖"已产生过事件"的群；安静的群永远收不到，直到有人说话 | 迁移公告要求每群发任意消息；旧 bot 过渡期继续推送；或提供"群主发送 /注册"指令 |
| 5 | **一条消息只能一种 `msg_type`**（0 文本 / 2 Markdown / 7 富媒体 / 8 卡片） | 官方发送接口只接受一个 `media.file_info`；adapter `_extract_qq_media` 只取 `image[-1]`；`post_group_messages` 同时传 `content`+`media` 的行为未定义 | `text + 图片` 单条、多图单条会丢文本/丢图/报 22006；`login_bonus` 这类常见写法直接踩 | 发送层拆分：文本一条、每张图一条（或先 `concat_pic` 合成一张），总条数控制在 50 内 |

### 8.2 P1：会坏一部分功能，或必须沙箱实测

| # | 问题 | 说明 |
| --- | --- | --- |
| 6 | 50 次上限不等于无限 | 长帮助/名单/分页仍要合并或分片；C2C 与群回复共用同一 `msg_id` 计数 |
| 7 | 主动消息配额 | Bot 维度 60 qpm（认证）/30 qpm（未认证）；单群 1000 条/天；单关系 20 qpm。13 个定时任务要统一限流；每群 `allow_proactive_msg` 仍要逐个确认——"全量消息"和"主动发言"是两个开关 |
| 8 | 文本 @ 仍不保证 | adapter 的 `mention_user` 渲染 `<@openid>`，但 Markdown 的 `<qqbot-at-user>` 需要 Markdown 模板权限（304036/40034127）；70 处 `at_sender` 可能只能去掉 |
| 9 | 消息长度 / URL 限制 | 错误码 40054007 消息长度超限、40054010 不允许发送 URL；`ls`/`help`/带链接的查询结果要分片或改文案 |
| 10 | `msg_seq` 重启重置 | adapter 的 `_reply_seq` 从 0 开始；同一 `msg_id` 重推后可能撞"msg_id+msg_seq 重复"（40054005）。需要全局递增或失败 +1 重试 |
| 11 | 群管理接口的 ID 参数不一致 | `get_group_info(group_id=)`、`set_group_members_mute(group_id=)`、`post_group_members(group_id=)` 用 `group_id`；`get_group_members(group_openid=)` 用 openid。官方事件文档只列了 `group_openid`，adapter 却把 `group_id` 设为必填——**必须抓一次真实 payload 确认 `group_id` 是什么**，否则群管理调不通 |
| 12 | 撤回只有 2 分钟窗口 | 官方：bot 是群管理员时可撤回自己的和普通成员的消息，超 2 分钟不可撤回；但**没有撤回事件**，反撤回仍然死 |
| 13 | 退群/被踢 | 没有 `set_group_leave`，`quit` 命令作废；`GroupDelRobotEvent` 能感知被踢，但 `alert` 要私聊超管，C2C 主动消息可能失败 |
| 14 | 无历史消息 / 合并转发 / OCR / 群文件 | `get_msg`、`send_group_forward_msg`、`.ocr_image`、`upload_group_file` 都没有对应；picfinder、anti_msg_recall、kanna 的群文件功能按不可用处理 |
| 15 | 全量消息带来的负载 | kanna 的 `message_preprocessor` 现在会处理每条群消息；`util/member.py` 无缓存时会调 `get_group_member_info`，该接口 30 QPM，容易打满。需要缓存 + 限流 |
| 16 | 群成员列表分页 + 60 QPM | billing 跨群遍历成员要 cursor 循环并限速 |
| 17 | 图片 URL 有时效 | 入站附件的 `rkey` 会过期，不能缓存 URL 稍后转发；要即时下载/上传 |
| 18 | 通知语义变了 | `GroupJoinRequestEvent` 是"人申请入群"，不是"邀请机器人入群"；`group_invite` 的 approve/reject 不能直接沿用。`GroupMemberAddEvent` 也没有 operator |
| 19 | `message_id` 是字符串 | `ROBOT1.0_…` 不能 `int()`；picfinder 的 `int(tmid)` 会炸（当前未启用） |
| 20 | 多 CQ 账号发送 | `multicq_send` 在单官方 bot 下无意义 |

### 8.3 结论

- 你接受的三点（openid、权限、全量）把**旧评估里一半的"平台不可用"问题消掉了**，
  但没有消掉"框架/类型/消息模型"这一层；
- 真正会卡住上线的是 **P0-1（重复事件）、P0-2（mention 前缀）、P0-3（int→str）**，
  这三项必须在 spike 里先验，不要等接完 4 个模块再发现；
- P0-4（群注册表）和 P0-5（消息拆分）是"上线后第一批投诉"的来源，设计时就要有方案；
- 工期维持 **33～55 人日**；如果接受"重绑 + 去掉 at_sender + 砍掉推送类功能"，
  可以压到 **25～35 人日**。

---

## 9. 部署

```dotenv
# WebSocket 方式（推荐）
DRIVER=~httpx+~websockets
QQ_IS_SANDBOX=true
QQ_BOTS='
[
  {
    "id": "你的AppID",
    "secret": "你的AppSecret",
    "intent": {
      "c2c_group_at_messages": true,
      "group_members": true
    },
    "use_websocket": true
  }
]
'
```

- WebHook 方式：`DRIVER=~fastapi`，回调地址 `https://host:port/qq/webhook`；
- `run.py` 仍是 `nonebot.init()` → 注册 `Adapter` → `nonebot.run()`；
- 单进程，不需要额外客户端；但需要公网可达（WebHook）或出站 WS（WebSocket 方式不需要公网）。

---

## 10. 工期

| 工作项 | 人日 |
| --- | --- |
| 平台接入：应用/沙箱/intent/driver/adapter 配置 | 1～2 |
| nb2 启动骨架 + Hoshino 核心迁移（Service/trigger/msghandler/typing/config） | 6～9 |
| adapter-qq 事件桥（@/全量/C2C/群通知/入群申请） | 2～3 |
| 消息转换层（段互转、图片上传、@、引用、CQ 降级） | 3～5 |
| Bot API 桥（send/send_group_msg/send_private_msg/get_group_*/禁言/踢人/撤回） | 3～5 |
| `CommandSession` + argparse + permission 兼容 | 2～4 |
| 群注册表 + openid 配置 + 主动消息闸门 | 2～3 |
| 被动回复配额记账与降级 | 1～2 |
| 启用 4 模块适配（botmanage 3、priconne 3、pcr-query 1、kanna 8） | 6～10 |
| 数据迁移/迁移码通道 | 2～4 |
| 回归、灰度、文档 | 5～8 |
| **合计** | **33～55 人日（7～11 周）** |

- **最小可用**（@ 文本 + 图片 + 1 条命令 + 被动回复）：10～15 人日。
- **启用集可用（接受回退）**：33～55 人日。
- 若内邀接口拿不到、主动消息普遍不开，建议把 priconne 推送类和 botmanage 广播类功能
  直接标记为"不可用"，可省 5～8 人日。
- 若要做全 20 个模块，再加 3～5 周。

> 估算前提：开发者熟悉 nb1 和 nb2、有沙箱群、能拿到内邀接口的测试权限（至少能确认有没有）。

---

## 11. 风险清单

| # | 风险 | 影响 | 缓解 |
| --- | --- | --- | --- |
| 1 | 默认只能收 @ 消息 | 所有功能都要 @，用户体验大变 | 逐群开全量消息；或接受 @ 触发 |
| 2 | 主动消息需群主开 | 定时推送大面积失效 | 上线前逐群确认；做开关检查与日志 |
| 3 | 被动回复 5 条/60 分钟 | 长任务/分页失败 | 记账 + 合并 + 主动消息回退 |
| 4 | openid 不可反查 | 绑定/权限数据全失效 | 迁移码通道；或接受重绑 |
| 5 | 群管理接口仅内邀 | 成员/禁言/踢人/审批不可用 | 先确认资格，拿不到就砍功能 |
| 6 | 文本 @ 不确定 | 70 处 `at_sender` 退化 | 沙箱实测；改 Markdown 或不 @ |
| 7 | 图片上传延迟/大小 | kanna 图片多，发送变慢 | 缓存 file_info、压缩、批量合并 |
| 8 | 内容审核 | setu/picfinder 有封禁风险 | 默认关闭或移除 |
| 9 | 双跑迁移期 | 两个 bot 身份并存 | 限定迁移窗口，只保留迁移指令 |
| 10 | adapter 跟随平台演进 | 未来可能有不兼容变更 | 锁版本 + 关注 release |

---

## 12. 建议的 spike（2～3 天，沙箱群）

1. 建应用、开沙箱、配 `QQ_BOTS` 与 intent，WS 连上；
2. **先抓原始 payload**，确认三件事：
   - 全量模式下 @ 一条消息，是否**同时**收到 `GROUP_AT_MESSAGE_CREATE` 和 `GROUP_MESSAGE_CREATE`；
   - 事件里到底有没有 `group_id`、值是什么（官方文档只写 `group_openid`，adapter 却设为必填）；
   - 全量事件里 @bot 的消息首段是不是 `mention_user`，`to_me` 是不是 `false`；
3. 验证发送：
   - @ 文本 → 回复；
   - 同一条消息回第 2、第 6、第 51 条（确认 5/50 上限）；
   - `text + 图片` 一条、两张图一条（确认是否要拆分）；
   - 本地图片 → `file_image` → 群里显示；
   - 群主开主动消息 → `send_to_group` 成功；
   - `author.member_role` 是否有值（admin/owner/member）；
   - C2C 私聊 → 回复。
4. 跑三条真实链路：`priconne 查卡`（图片）、`pcr-query 查公会`（finish）、`kanna 合刀`（命令 + 多轮）。
5. 记录所有失败点，形成"降级清单"；特别是主动消息、@、消息拆分。

**验收标准**：第 2、3 步全过 + 三条链路全过 → 按 33～55 人日排期；
若 AT/full 确实双推 → 先实现去重再排期；若 `group_id` 不是稳定值 → 群管理接口按"不可用"处理；
主动消息过不了 → 先砍推送类功能；`member_role` 为空 → 权限体系要重做（+3～5 人日）。

---

## 13. 与另外两条路线对比

| | nb1 + 伪 CQHttp（现有设计） | **nb2 + adapter-qq（本文）** | nb2 + adapter-onebot |
| --- | --- | --- | --- |
| 本机进程 | 1（bot） | **1（bot）** | 2（bot + NapCat） |
| 插件改动 | 0 | 0～2%（兼容层完备时） | 0～2% |
| 核心改动 | 协议层 10～15 人日 | 框架迁移 + 协议桥 33～55 人日 | 框架迁移 21～35 人日 |
| 平台能力 | 官方平台（同样回退） | 官方平台（同样回退） | 个人 QQ 全能力 |
| 用户数据 | 需 openid 迁移 | 需 openid 迁移 | **不用迁** |
| 工期 | 2～4 周 | 7～11 周 | 4～7 周 |
| 适合 | 要单进程且不想动框架 | 要单进程 + nb2 生态 | 要 nb2 但保留个人 QQ |

如果目标只是"单进程"，nb1 + 伪 CQHttp 仍然是最短路径（2～4 周）；
本文这条路多花的 4～7 周，买的是"框架迁到 nb2、以后走官方生态"。

---

## 14. 参考

- adapter-qq 仓库：<https://github.com/nonebot/adapter-qq>
- adapter-qq 1.7.4：<https://pypi.org/project/nonebot-adapter-qq/>
- 群成员列表 API：<https://bot.q.qq.com/wiki/develop/api-v2/autogen/api/v2_groups_group_openid_members.get.html>
- 群成员信息 API：<https://bot.qq.com/wiki/develop/api-v2/autogen/api/v2_groups_group_openid_members_member_openid.get.html>
- 群全量消息/主动发言的群主设置：<https://bot.q.qq.com/wiki/agent-qqbot/>
- 第三方 SDK 对"成员接口仅内邀"的说明：<https://pypi.org/project/oibot/>
- 相关文档：[官方平台迁移评估](qqbot-migration-assessment.md)、
  [nb1 伪 CQHttp 设计](qq-official-adapter-design.md)、
  [nb2 基座评估](nonebot2-migration-assessment.md)
