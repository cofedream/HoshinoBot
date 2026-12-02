# 从 OneBot/CQHTTP 迁移到 QQ 官方机器人（botpy）改造评估

> 结论先行：**接 SDK 是半天的活，替换掉现在这套协议层是 3～4 周的事，而让功能不回退是 2～3 个月的事。**
> 官方机器人和 go-cqhttp 不是"同一个东西换了个接口"，而是**换了一个产品**：身份体系（openid）、
> 消息触达模型（@ 才收/主动消息要群主授权）、群管理能力（内邀制）、权限模型（拿不到群角色）
> 都变了。真正的工作量不在 `qq-botpy`，在 `nonebot 1.x` 这层框架和上述语义鸿沟上。
>
> 如果你的痛点只是"go-cqhttp 没人维护了，得一直挂着个客户端"，**先考虑换一个仍在维护的
> OneBot v11 实现（NapCatQQ / Lagrange.OneBot 等），零代码**；如果目标是"官方身份、不怕风控、
> 长期合规"，再走本文的迁移路线。
>
> 补充（2026-11-30）：`nonebot2 + nonebot-adapter-qq` 能把**协议层**成本降到接近 0，
> 但不等于整体改动最小——HoshinoBot 的框架层仍要迁，详见第 5 节。
>
> 调研日期：2026-11-30 ｜ 环境：Python 3.10.22 / nonebot 1.8.0 / aiocqhttp 1.4.4 / qq-botpy 1.2.1

---

## 1. 一句话结论与难度分级

| 目标 | 难度 | 预估 |
| --- | --- | --- |
| 用 botpy 连上开放平台，群里 @ 一下能回文本 | ★☆☆☆☆ | 0.5～1 天 |
| 做一个"伪 CQHttp"适配层，让 HoshinoBot **代码不改**能收发群 @ 消息 | ★★★☆☆ | 1～2 周（PoC 1～2 天） |
| 把图片、@、分群开关、定时推送、权限、私聊都对齐 | ★★★★☆ | 再加 3～5 周 |
| 连 kanna / pcr-query / pcrjjc2 三个外挂仓库一起迁 | ★★★★★ | 再加 3～6 周，且部分功能永久缺失 |
| nonebot2 + adapter-qq + 兼容层（协议层不自己写） | ★★★★☆ | 4～7 周，终点最好，见第 5 节 |

**综合判断：中等偏难。** 不是"接入一个新 SDK"，是"换一个 IM 平台 + 重写框架适配层 + 迁移数据"。

---

## 2. 现状：HoshinoBot 到底依赖协议层的什么

### 2.1 框架层（`hoshino/` 核心，994 行）

| 依赖点 | 位置 | 说明 |
| --- | --- | --- |
| `nonebot.init` / `get_bot()` | `hoshino/__init__.py:54` | 整个启动流程建立在 nonebot 1.x 上 |
| `bot._wsr_api_clients` | `hoshino/__init__.py:83` | 用反向 WS 连接数当"机器人账号列表" |
| `bot.asgi` + Quart/hypercorn | `run.py:11` | 现在跑的是 aiocqhttp 的 ASGI 服务（CQHTTP 反向 WS 端点） |
| `CQEvent`（dict 风格） | `hoshino/typing.py:5` | 插件到处用 `ev.group_id` / `ev.user_id` / `ev.message_id` |
| `Message` / `MessageSegment` / CQ 码 | `hoshino/typing.py:6`、`hoshino/R.py:36` | 图片、@、回复、合并转发都走 CQ 码 |
| `message_preprocessor` | `hoshino/msghandler.py:7` | Hoshino 自己的触发器链挂在这上面，且**只处理群消息** |
| `nonebot.on_command` / `CommandSession` | `hoshino/service.py:315,404` | 8 处命令 + `sucmd`，带多轮参数解析 |
| `nonebot.scheduler`（APScheduler） | `hoshino/service.py:356` | 定时推送 |
| `bot.set_group_ban` | `hoshino/util/__init__.py:56` | 禁言 |
| `bot.delete_msg` | `hoshino/util/__init__.py:43` | 撤回 |
| `sender.role` / `anonymous` | `hoshino/priv.py:65` | 群管理员/群主判定、匿名判定 |

### 2.2 插件层（内置 17 个模块，79 个 py，约 8.1k 行；另有 3 个软链接外部仓库见 2.3）

| 用法 | 数量（内置模块） |
| --- | --- |
| `Service(...)` 实例 | 64 |
| `bot.send(...)` | 193 |
| `at_sender=True` | 102 |
| `scheduled_job` | 15 |
| `broadcast(...)` | 15 |
| `send_private_msg` | 16 |
| 图片发送（`MessageSegment.image` / `pic2b64` / `fig2b64`） | 17 处，5 个模块 |
| `get_group_list` | 3（botmanage/billing、broadcast、ls） |
| `get_group_member_list` | 2（botmanage/billing、pcrclanbattle 一键入会） |
| `get_group_member_info` | 4 |
| `set_group_kick` | 1 |
| `delete_msg` | 5 |
| `get_friend_list` | 1（`botmanage/ls.py`） |
| 裸 CQ 码字符串（`[CQ:at,qq=]` / `[CQ:reply,id=]` / `[CQ:image,file=]`） | 14 |

### 2.3 外挂仓库（软链接进来的独立 git 仓库）

| 仓库 | 行数 | 迁移影响 |
| --- | --- | --- |
| `kanna_connection_redive_2` | 18,540 | 6 个 Service、4 个定时任务、165 处消息发送、自带 FastAPI WebUI、按 QQ 号/群号存 SQL、私聊绑定流程 |
| `pcr-query` | 4,743 | 边界较干净（业务层不 import nonebot），但入口层 490 行 + 4 个定时任务 + 图片版详情 |
| `pcrjjc2` | 3,084 | 私聊绑定、群内推送、图片、`NoticeSession` |

当前 `hoshino/config/__bot__.py` 实际启用的是 `botmanage`、`pcr-query`、`priconne`、
`kanna_connection_redive_2`。**也就是说：迁移面不是全部 20 个目录，而是这 4 个 + 框架本身，
其中 kanna 一个就顶掉全部内置模块的两倍体量。**

---

## 3. 官方平台现在有什么（截至 2026-11-30）

先说结论：**平台能力这两年在快速补齐**，很多"老文章说不行"的功能现在有了，但大多带条件。

### 3.1 能力对照

| 能力 | 官方 API | botpy 1.2.1 | 对 HoshinoBot 的影响 |
| --- | --- | --- | --- |
| 群 @ 消息 | `GROUP_AT_MESSAGE_CREATE` | ✅ `on_group_at_message_create` | 默认**只能收到 @ 消息** |
| 群全量消息 | `GROUP_MESSAGE_CREATE` | ❌ 未实现 | 需要群主开启，且 botpy 收不到，要自己补 |
| 单聊消息 | `C2C_MESSAGE_CREATE` / `POST /v2/users/{openid}/messages` | ✅ | 需要用户先加机器人/发起会话 |
| 发群文本/Markdown/富媒体 | `POST /v2/groups/{group_openid}/messages` | ✅ `post_group_message` | 文本不能 @ 人，Markdown 才能 |
| @ 指定用户 | `<qqbot-at-user id="member_openid" />` | ❌ 需自己拼 | **仅 Markdown 消息支持**；文本消息不支持 |
| @ 全体 | `<qqbot-at-everyone />` | ❌ | 需机器人为群管理员，每群每天 1 次 |
| 图片/语音/视频 | `POST /v2/groups/{group_openid}/files` | 🟡 只封装了 `url` | 本地图/`base64://` 要自己走 `file_data`（≤5MB）或分片 |
| 撤回自己消息 | 有（2 分钟内） | 🟡 频道有，群聊未封装 | 现有"反滥用撤回"逻辑要重写 |
| 撤回他人消息 | 需机器人为群管理员（群主授权） | ❌ | 群管模块基本作废 |
| 群成员列表/信息 | 2026-09-03 新增 | ❌ | **内邀接口**，个人开发者大概率拿不到 |
| 群禁言 | 2026-08-12 新增 | ❌ | 同上；`util.silence` 直接失效 |
| 踢人/黑名单/入群审批 | 2026-08～09 新增 | ❌ | 同上 |
| 群列表 | **没有** | ❌ | `get_enable_groups()` / `broadcast` 全部要改成"注册表" |
| 好友列表 | **没有**（只有 FRIEND_ADD/DEL 事件） | ❌ | `botmanage/ls.py` 失效 |
| 群公告/群名片/头衔/戳一戳/运气王 | **没有** | ❌ | 相关插件功能删除 |
| 主动消息 | 需群主在群设置里开"机器人主动在群聊内发言" | ✅（不带 `msg_id`） | 定时推送的前提；用户也可拒收 |
| 被动回复 | 60 分钟 / 5 次（管理员 50 次） | ✅ | 比老文档的"5 分钟/5 次"宽松了 |

> 官方配额：群主动消息 1000 条/群/天，单关系 20 条/分钟，Bot 维度 60 条/分钟；
> 历史上多次调整（更早的文档写的是"每群每月 4 条"），**以接入时管理端为准**。

### 3.2 身份模型（最大的坑）

- 群成员是 `member_openid`，单聊用户是 `user_openid`，**两套 ID，不保证能关联**（要关联得申请 `union_openid`，邮件申请、需绑定 QQ 互联应用）。
- openid **每个机器人各不相同**，且**无法反查 QQ 号**。
- 结果：
  - `SUPERUSERS = [<owner_qq>, ...]` 全部失效；
  - `priv` 的按 QQ 号黑白名单失效；
  - pcr 绑定、kanna 的账号库、公会战成员表全部按 QQ 号存 → **旧数据无法迁移**，只能让用户重新绑定；
  - 同一个人"群里 @ 你"和"私聊你"可能是两个 ID，跨场景的"绑定后群里用"流程要重新设计。

### 3.3 SDK 本身的状态

- `qq-botpy` 最新版 **1.2.1，发布于 2024-03-22**，仓库代码最后提交 2024-05。
- 它把域名写死成 `api.sgroup.qq.com`，而官方 2026-08-10 起统一到 `api.bot.qq.com`（老域名目前还能用，但没有保证）。
- 2026 年新增的群管理、素材管理、全量消息事件、Webhook 接入，**botpy 一概没有**。
- 结论：**别把 botpy 当"官方长期维护的框架"用，把它当"WS 连接 + 消息收发的最小客户端"**，
  新接口自己用 `botpy.http` 或 `aiohttp` 直连 REST。

### 3.4 运营门槛（比代码更劝退）

| 门槛 | 说明 |
| --- | --- |
| 主体 | 个人主体**不能公开使用**，只能把机器人加到自己当群主/管理员的群；企业主体才能公开 |
| 沙箱 | 沙箱群 ≤20 人，群主/管理员必须是开发者 |
| IP 白名单 | 提审前必须配，服务器 IP 变了要改 |
| 群主逐群授权 | 全量消息、主动发言、撤回成员消息，都是**群主在手机 QQ 群里手动开** |
| 内容审核 | 官方机器人有审核和运营规范，`setu`、`picfinder` 这类功能有封禁风险，且封禁基本不可解 |

---

## 4. 四条改造路线

### 路线 A：进程内"伪 CQHttp"适配层（推荐先做 PoC）

保留 nonebot 1.x / hoshino / 全部插件代码，只把"传输层"换掉：

```
botpy Client (WS 收事件)
      │  构造成 OneBot v11 事件 dict
      ▼
aiocqhttp.Event ──► bot._handle_event(payload)  ← nonebot 现成的分发入口
      │
      ▼
nonebot 命令 / hoshino trigger 链 / 插件
      │  bot.send(...) → call_action('send_msg', ...)
      ▼
重写 CQHttp.call_action：OneBot 动作 → 官方 REST
```

可行性已经确认：`aiocqhttp.CQHttp._handle_event()` 接收的就是 OneBot 事件 dict，
`call_action()` 是唯一 API 出口（`aiocqhttp/__init__.py:231,592`），两者都可以在子类里拦。
botpy 的 `Client.start(appid, secret)` 是协程，可以 `create_task` 进 Hoshino 现有的事件循环。

- 优点：插件**零改动**；nonebot 的 CommandSession、APScheduler、message_preprocessor 全部复用；
  可以和现有协议 bot 并存灰度。
- 缺点：要做 ID 映射（openid ↔ 合成数字 ID）和消息 ID 映射；映射不到的能力只能返回失败。

**工作量**：PoC 1～2 天（文本收发）；完整可用 2～4 周。

### 路线 B：独立 OneBot v11 网关（跨进程）

写一个独立进程：botpy 收事件 → 反向 WS 推给 nonebot 的 `/ws/`；nonebot 的 API 调用 → HTTP 转官方 REST。
本质和 A 一样，多一层进程和协议序列化。

- 优点：可以开源复用，受益面是整个 nonebot1 生态；HoshinoBot 仓库可以完全不侵入。
- 缺点：多一个进程要部署；调试链路更长；工作量 +1 周。
- 社区已有类似项目（把官方 QQ 机器人包成 OneBot/其他协议），但成熟度和维护状态需要自己评估。

### 路线 C：原生 botpy 重写（Hoshino 2）

把 nonebot 完全去掉，在 botpy 上重写 Service / trigger / 权限 / 调度 / 命令会话。

- 优点：架构干净，没有协议翻译层，长期维护成本最低。
- 缺点：nonebot 的 `CommandSession`（多轮参数）、`on_notice`、`on_request`、插件注册、热重载全部要重造；
  插件 193 处 `bot.send`、102 处 `at_sender` 都要改签名。**6～10 周起步**，且功能照样缺失。

### 路线 D：双栈并行

老协议 bot 继续跑推送和群管，官方 bot 只接新群的 @ 指令。

- 1 周内能上线，但同一个群里两个机器人身份，运营和权限都割裂，只适合过渡。

### 对比

| | A 适配层 | B OneBot 网关 | C 原生重写 | D 双栈 |
| --- | --- | --- | --- | --- |
| 插件改动 | 0 | 0 | 全部 | 0 |
| 核心工作量 | 2～4 周 | 3～5 周 | 6～10 周 | 1 周 |
| 功能保留度 | 中 | 中 | 中 | 高（但分裂） |
| 长期维护 | 中（翻译层要跟平台变） | 中 | 低 | 高（两套） |
| 推荐度 | ★★★★★ 先 PoC | ★★★☆☆ | ★★☆☆☆ | ★★★☆☆ 过渡 |

---

## 5. 追加评估：nonebot2 + adapter-qq 是不是"改动最小"？

> 2026-11-30 追加。结论：**是"协议层改动最小"，不是"整体改动最小"。**

### 5.1 adapter-qq 确实把协议层做完了

`nonebot-adapter-qq`（当前 1.7.4，2026-11-11，活跃）已经封装了官方协议：

| 能力 | 实现 |
| --- | --- |
| 连接 | WebSocket / WebHook 二选一，AppID+Secret 鉴权，token 自动刷新 |
| 群事件 | `GroupAtMessageCreateEvent` / `GroupMessageCreateEvent`（全量）/ `GroupAddRobotEvent` 等 |
| 单聊 | `C2CMessageCreateEvent` |
| 被动回复 | `bot.send(event, msg)` 自动带 `msg_id` 并递增 `msg_seq`，不用自己做去重记账 |
| 主动消息 | `bot.send_to_group(group_openid, msg)`（不带 `msg_id`） |
| 图片 | `MessageSegment.image(url)` / `MessageSegment.file_image(bytes/Path)`，后者自动走 `file_data` 并 base64；>10MB 走分片上传（平台直传上限 5MB，5～10MB 区间需实测） |
| 富文本 | Markdown / Keyboard / Reference / Ark / Embed |
| 测试 | 配合 nonebug 可做离线行为测试 |

对照第 6 节里"协议层 2～3 周"的估算，这块基本归零。而且它由 nonebot 官方组织维护、
跟着平台更新，比自己写 botpy 适配层更稳。

### 5.2 但它不解决 HoshinoBot 本身

HoshinoBot 是 nonebot 1.x 应用，和 nonebot2 的差异是"框架级"的，不是"改改 import"：

| nonebot 1.x（现在） | nonebot 2.x |
| --- | --- |
| `CQEvent`（dict，可 `.get`/赋值） | 按平台定义的 pydantic `Event` 子类，不可变 |
| `nonebot.on_command` + `CommandSession`（`session.get` 多轮） | matcher + `CommandArg` / Alconna + `session.pause` |
| `message_preprocessor` | `event_preprocessor` |
| `bot.send(ev, msg, at_sender=)` | `bot.send(event, message)`，@ 由 `MessageSegment` 表达 |
| `nonebot.scheduler`（内置 APScheduler） | 需 `nonebot-plugin-apscheduler` |
| `hoshino.get_bot()` 全局单例 | 无全局 bot，`bot` 由 DI 注入 |
| `hoshino.typing` 直接 re-export aiocqhttp | 每个 adapter 自己的 `Message` / `MessageSegment` |

所以"用 nb2 + adapter-qq"只是把**传输和平台协议**解决了，`hoshino/` 这 994 行核心
（Service、trigger、权限、消息处理、调度）仍然要迁。

### 5.3 hoshino.nb2 不是这个仓库的"nb2 分支"

`AkiraXie/hoshino.nb2` 是从 2021 年起持续重写的**另一个项目**（默认分支 `dev`，目前仍在更新）：

- 要求 Python ≥ 3.12 + uv，`nonebot2>=2.5`；
- `run.py` 只注册 OneBot V11、Telegram、Milky 三个 adapter，**没有 adapter-qq**
  （`nonebot-adapter-qq` 只是 `nonebot-plugin-uninfo` 的传递依赖）；
- `Service` 的写法已经变成 `sv.on_alconna(Alconna(...))` + `UniMessage` + DI，
  原 Hoshino 插件（`sv.on_keyword` + `async def f(bot, ev)`）不能直接跑；
- 仓库里只有它自己的模块（AI、微博、直播推送等），**没有 priconne / kanna / pcr-query**。

要用它，等于：给它补一套 `hoshino/platform/qq/`（它那套平台抽象不小）+ 把业务插件按新 API
重写。这是三条路里工作量最大的，不是捷径。

### 5.4 三条子路线

| 子路线 | 做法 | 插件改动 | 新增代码 | 预估 |
| --- | --- | --- | --- | --- |
| E1 兼容层 | nb2 + adapter-qq + 把 nb1 的 `Service`/`CQEvent` 语义 shim 出来 | 0（命令类除外） | shim + 核心迁移 ~1.5k 行 | 4～7 周 |
| E2 原生重写 | 按 nb2 习惯重写插件（Alconna/UniMessage/DI） | 全部 | — | 2～4 个月起 |
| E3 改造 hoshino.nb2 | 补 QQ 平台层 + 按它的 API 重写插件 | 全部 | 平台层 + 插件 | 3 个月起 |

### 5.5 与路线 A 的正面对比

| | A：伪 CQHttp（留在 nb1） | E1：nb2 + adapter-qq + shim |
| --- | --- | --- |
| 协议层 | 自己写 10～15 人日 | **0**（adapter 负责） |
| 框架层 | 核心小改 3～5 人日 | 核心迁移 10～16 人日 |
| 插件 | 0 改动 | 0 改动（`on_command` 类要重写） |
| 内置部分合计 | 15～20 人日 | 21～33 人日 |
| 含三个外挂仓库 | 48～78 人日 | 41～66 人日 |
| 最短可用路径 | **1～2 天 PoC** | 2～3 天 spike + 2 周 shim |
| 长期风险 | nb1 已停更，协议层自己维护 | nb2 + adapter 活跃，shim 自己维护 |
| 终点 | 死框架上的兼容层 | 活生态上的兼容层 |

**结论**：E1 的总工作量和 A 同量级（含外挂仓库时甚至略低），但**最短可用路径比 A 慢 1～2 周**。
它多花的钱买的是"协议层以后不用自己写"。

### 5.6 E1 必须提前知道的 6 个硬细节

1. **事件不可变**：Hoshino 的 trigger 会剥前缀改 `event.message`（`trigger.py:54-57,96-99`），
   nb2 的 pydantic 事件不能原地改 → shim 必须提供"可变的 message 副本 + overlay 字段"
   （`prefix` / `suffix` / `match`）。
2. **命令会话**：`on_command` 8 处 + `sucmd` + priconne/arena 的多轮参数，nb2 要换成
   `CommandArg`/Alconna 或自己实现一个 `session.get` 等价物，这是最容易被低估的一块。
3. **`message_preprocessor`**：nb2 的 `event_preprocessor` 语义不同（异常会中断后续 matcher），
   需要实测 `CanceledException`/`SwitchException` 的等价行为。
4. **`at_sender`**：adapter-qq 的 `MentionUser` 渲染成 `<@id>`（旧语法），
   而群聊只认 Markdown 的 `<qqbot-at-user id="member_openid" />` → 102 处 `at_sender=True`
   要么降级为不 @，要么改发 Markdown。
5. **平台缺失的 API**：`get_self_ids` / `send_group_msg` / `get_group_list` / `get_group_member_list`
   在 nb2 里没有对应物，shim 要自己维护"群注册表"和"多机器人"概念。
6. **身份仍是两套**：adapter-qq 的 `get_user_id()` 在群事件返回 `member_openid`、
   在 C2C 返回 `user_openid`，跨场景不保证可关联（第 3.2 节的问题原样保留）。

### 5.7 建议

- 先花 **2～3 天做 spike**：nb2 + adapter-qq，在沙箱群验证"@ 收消息 → 文本回复 → 图片 →
  主动消息"四件事，确认 5.1 表里的每一条都成立。
- spike 通过后按目标二选一：
  - **要最快让现有插件跑起来** → 路线 A（1～2 天 PoC，2～3 周完整），接受 nb1 停更；
  - **要长期不再自己维护协议层** → E1（多花 1～2 周最短路径，换 adapter 持续维护）。
- **不要**把 hoshino.nb2 当迁移目标：它是另一个产品，插件生态和 API 都对不上。
- 路线 A 的落地设计（模块、事件/API 映射、ID 体系、启动序列）见
  [qq-official-adapter-design.md](qq-official-adapter-design.md)。
- 无论选哪条，第 3 节的平台能力缺口（openid、群列表、成员/禁言内邀、@ 限制、审核）
  一个都不会消失。


## 6. 工作量估算（1 名熟悉本仓库的开发者）

| 工作项 | 人日 |
| --- | --- |
| botpy 接入：鉴权、intents、WS 生命周期、日志 | 1～2 |
| OneBot 事件构造（群 @/全量/C2C/入群退群）+ 消息段互转 | 5～8 |
| API 映射：send_msg / 图片上传 / get_group_list / 成员 / 禁言 / 撤回 | 5～8 |
| ID 映射与持久化（群 openid、用户 openid、消息 id） | 3～5 |
| 被动 `msg_id`/`msg_seq` 记账、主动消息配额、`file_info` 过期处理 | 3～5 |
| Hoshino 核心改造（priv / broadcast / msghandler / run.py / self_ids） | 3～5 |
| 内置 4 个启用模块适配 | 8～12 |
| kanna / pcr-query / pcrjjc2 | 15～25 |
| 测试、灰度、回滚、文档 | 5～8 |
| **合计** | **48～78 人日（约 2.5～4 个月）** |

最小可用路径（只覆盖群 @ 文本 + 图片 + 一条主动推送 + 当前启用的 4 个模块）：**15～20 人日**。

> 这个估算的前提是"接受功能回退"。如果要追求和现在**等价**的体验（群管、按 QQ 号权限、
> 群列表、私聊推送），不存在可行路径——平台就没这些能力。

---

## 7. 按模块的影响清单

| 模块 | 主要依赖 | 迁移后 | 处理方式 |
| --- | --- | --- | --- |
| `dice` `translate` `deepchat` `flac` | 纯文本 | ✅ 基本可用 | 只改事件字段 |
| `priconne` 查询/抽卡/竞技场 | 图片、@、分群配置 | 🟡 可用 | 图片走 `file_data`；@ 改 Markdown；分群开关按 openid 重配 |
| `priconne` news/comic/reminder | 定时 + `broadcast` | 🟡 有条件 | 需群主开主动发言；群列表改注册表 |
| `mikan` `hourcall` `kancolle/reminder` | 定时 + `broadcast` | 🟡 有条件 | 同上；hourcall 24 条/天在配额内 |
| `twitter` `twitter-v2` | 定时推送、关注流 | 🟡 有条件 | 同上 |
| `groupmaster`（反滥用/违禁词/禁言/踢人） | 角色、禁言、撤回、redbag 事件 | ❌ 基本作废 | 需内邀接口 + 群管理员权限，且拿不到 role |
| `botmanage`（broadcast/ls/billing/feedback） | 群列表、好友列表、私聊 | 🟡 重写 | 群列表改注册表；好友列表删除；反馈改单聊（需对方先加好友） |
| `picfinder` | 回复引用、图片、@、私聊 | 🟡 重做交互 | `[CQ:reply]` → `message_reference`；@ → Markdown |
| `pcrclanbattle` | 成员列表、按 QQ 号入会、图片 | ❌ 部分作废 | "一键入会"依赖成员列表；入会要改成 openid |
| `pcrjjc2` | 私聊绑定、群推送、图片 | 🟡 可用但要改流程 | 绑定改 openid；推送需群主开主动发言 |
| `pcr-query` | 定时、图片版详情、入口层 | 🟡 中等 | 业务层干净，主要改入口 + 4 个定时任务 |
| `kanna_connection_redive_2` | 私聊绑定、SQL 存 QQ 号、WebUI、165 处发送 | ❌ 大工程 | 建议**单独评估**，或长期留在旧协议 |

---

## 8. 必须提前想清楚的 6 个产品问题

1. **用户必须 @ 机器人才能触发指令，能接受吗？**（全量模式要群主逐群开，且 botpy 收不到全量事件）
2. **每个群的群主愿意去手机 QQ 里开"主动发言"吗？** 不开就没有定时推送。
3. **主体是个人还是企业？** 个人主体不能公开使用，只能加自己管理的群。
4. **旧的 QQ 号绑定数据怎么办？** openid 不可反查，**无法迁移**，只能让用户重新绑定。
5. **群管功能（禁言/踢人/撤回）还要不要？** 要的话得先确认能否拿到内邀接口。
6. **`setu` / `picfinder` 这类内容还要不要？** 官方平台会审核，封禁不可解。

---

## 9. 建议的下一步（1 周 PoC，先花小钱验证大风险）

不改仓库，单独开一个 `poc/` 分支或目录，做四件事：

1. 用 botpy 连上（先沙箱群，≤20 人），把 `GROUP_AT_MESSAGE_CREATE` 转成 OneBot 事件，喂给 `bot._handle_event`；
2. 重写 `call_action('send_msg')` → `post_group_message`，跑通 `dice 1d6`；
3. 用 `file_data` 上传一张 `pic2b64` 的图，跑通"抽卡"；
4. 用 `post_group_message`（不带 `msg_id`）向一个开了主动发言的群推一条消息。

验收标准：

- 4 个用例全过 → 说明路线 A 可行，按 15～20 人日排期；
- 图片或主动消息有一个过不了 → 先解决平台侧（权限/主体），再谈代码；
- 过程中记录所有"官方 API 没有对应实现"的调用，形成**功能回退清单**，交给产品决策。

> 如果 PoC 之后结论是"功能回退不可接受"，那正确答案不是硬迁，而是：
> 继续用 OneBot v11，但把 go-cqhttp 换成仍在维护的实现（NapCatQQ / Lagrange.OneBot），
> 零代码、零迁移，代价是仍然属于非官方协议、有风控风险。

---

## 10. 参考

- Python SDK 接入指南：<https://bot.q.qq.com/wiki/develop/pythonsdk/>
- 消息收发概述（主动/被动、频率、时效）：<https://bot.qq.com/wiki/develop/api-v2/server-inter/message/overview.html>
- 文本交互（@ 语法）：<https://bot.qq.com/wiki/develop/api-v2/server-inter/message/trans/text-chain.html>
- 群聊富媒体上传：<https://bot.qq.com/wiki/develop/api-v2/autogen/api/v2_groups_group_openid_files.post.html>
- 变更记录（群管理/禁言/域名统一等）：<https://bot.qq.com/wiki/develop/api-v2/changelog.html>
- 接口索引：<https://bot.qq.com/wiki/develop/api-v2/autogen/>
- 常见问题（个人主体、群主授权、内邀接口）：<https://bot.qq.com/wiki/bot_FAQ/>
- qq-botpy 版本：<https://pypi.org/project/qq-botpy/>（1.2.1 / 2024-03-22）
- botpy 仓库：<https://github.com/tencent-connect/botpy>
- nonebot-adapter-qq：<https://github.com/nonebot/adapter-qq>
- hoshino.nb2（另一个项目，非本仓库分支）：<https://github.com/AkiraXie/hoshino.nb2>
- 相关 issue：<https://github.com/Ice9Coffee/HoshinoBot/issues/196>
