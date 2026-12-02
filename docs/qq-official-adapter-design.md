# 单进程 QQ 官方机器人适配层设计（hoshino/qq）

> 目标：`python run.py` **一个进程**完成 QQ 消息收发，不再需要 go-cqhttp；
> Hoshino 的触发器、Service、插件代码保持不动。
>
> 这是[迁移评估](qqbot-migration-assessment.md)里"路线 A"的落地设计。
> 设计日期：2026-11-30 ｜ 基线：nonebot 1.8.0 / aiocqhttp 1.4.4 / qq-botpy 1.2.1

> **历史设计，未采用（2026-12-02 注）**
>
> 本文是 nb1 时代“进程内嵌 botpy”的路线 A 设计，最终没有落地。实际迁移走的是
> NoneBot2 + adapter-qq + 兼容层，见 [nb2 评估](nb2-adapter-qq-assessment.md) 与
> [ADR-0001](adr/0001-reuse-gensokyo-idmap.md)。
>
> **§8 的 `_hash_id`（sha256）不要照抄**：现在身份的 int64 是 Gensokyo 的
> md5 → 数字 → vuin 算法，实现见 `hoshino/identity/vuin.py`，事实来源见
> [nb2-idmap-gensokyo.md](nb2-idmap-gensokyo.md)。

---

## 1. 范围

**做：**

- 进程内嵌 botpy Client，直连 `api.bot.qq.com`（WebSocket）；
- 官方事件 → OneBot v11 事件 → 现有 `nonebot` / `hoshino` 分发链；
- 插件的 OneBot API 调用 → 官方 REST；
- 群 @ 消息、群全量消息（可选）、C2C 私聊；
- 文本、图片、Markdown（用于 @）、引用回复；
- 被动消息（`msg_id`）与主动消息（配额）记账；
- 群注册表、ID 映射与持久化；
- 调度器/`on_startup` 在无 Quart 情况下的正确启动。

**不做：**

- QQ 频道（guild）支持：保持现状，`send_guild_channel_msg` 直接报不支持；
- 群管理高级接口（成员列表/禁言/踢人）：平台内邀制，按"能力探测"实现，探测不到就降级；
- 多机器人实例、Web 控制台、热重载（沿用现有机制）；
- 协议端兼容（go-cqhttp 仍可通过 `QQ_MODE=onebot` 使用）。

---

## 2. 总体架构

```
                    ┌─────────────────── python run.py（单进程）───────────────────┐
                    │                                                              │
  QQ 用户 ──► 腾讯  │  botpy Client (WS)                                            │
                    │      │ on_group_at_message_create / on_c2c_message_create     │
                    │      ▼                                                       │
                    │  hoshino/qq/client.py                                        │
                    │      │ convert/inbound.py：官方对象 → OneBot v11 dict        │
                    │      ▼                                                       │
                    │  OfficialBot.feed(payload) → CQHttp._handle_event()          │
                    │      │                                                       │
                    │      ▼                                                       │
                    │  NoneBot 分发 → message_preprocessor → hoshino.trigger 链    │
                    │      │                                                       │
                    │      ▼                                                       │
                    │  插件：await bot.send(ev, "text", at_sender=True)             │
                    │      │                                                       │
                    │      ▼                                                       │
                    │  OfficialBot.call_action('send_msg', ...)                    │
                    │      │ convert/outbound.py + ids.py + ledger.py              │
                    │      ▼                                                       │
                    │  botpy BotAPI / REST → api.bot.qq.com                        │
                    └──────────────────────────────────────────────────────────────┘
```

要点：**不经过 OneBot 的 WebSocket/JSON-RPC**。事件直接以 dict 形式喂给
`CQHttp._handle_event()`，API 直接以方法调用进入 `call_action()`。省掉一层序列化和一个端口。

---

## 3. 启动与生命周期

### 3.1 配置分流

`hoshino/config/__bot__.py` 增加：

```python
QQ_MODE = 'onebot'          # 'onebot'（现状） | 'official'
QQ_APPID = ''
QQ_SECRET = ''
QQ_SANDBOX = False
```

`run.py`：

```python
bot = hoshino.init()
if hoshino.config.QQ_MODE == 'official':
    from hoshino.qq.runtime import run_official
    run_official(bot, hoshino.config)   # 内部 asyncio.run(_main(...))
else:
    app = bot.asgi
    bot.run(use_reloader=False, loop=asyncio.get_event_loop())
```

官方模式下 **不启动 Quart**，`HOST`/`PORT` 失效，61028 端口不再监听。

### 3.2 启动序列（必须按顺序）

```
1. nonebot.init(config)                     # CQHttp.__init__ 注册 _before_serving
2. hoshino.init()                           # 加载插件；插件注册 on_startup / scheduler
3. bot._loop = asyncio.get_running_loop()   # 兜底；_before_serving 也会设
4. for f in bot.server_app.before_serving_funcs:
       await f()                            # 关键：手动跑 Quart 的钩子
5. client = OfficialClient(appid, secret, intents)
6. asyncio.create_task(client.start(appid, secret))
7. await ready 事件；安装 SIGINT/SIGTERM 处理
```

第 4 步是**本设计最容易踩的坑**：`nonebot.init()` 把 `scheduler.start()` 挂在
`server_app.before_serving` 上（`nonebot/__init__.py:87`），不跑 Quart 就不会触发；
kanna 的 `@nonebot.on_startup`（数据库建表、twitter stream）也挂在这里。手动执行
`bot.server_app.before_serving_funcs` 等价于 Quart 的启动钩子，必须放在插件全部加载之后。

### 3.3 关闭

收到 SIGINT/SIGTERM 后：取消 `client.start()` 任务 → `await client.close()` →
停止 APScheduler（`nonebot.scheduler.shutdown()`）→ 落盘 ID/配额状态 → 退出。

### 3.4 与现有 `get_self_ids()` 的关系

`hoshino/__init__.py:83` 读的是 `bot._wsr_api_clients`（反向 WS 连接表），官方模式下恒为空，
`broadcast()` 和 `Service.get_enable_groups()` 会"静默不发"。`OfficialBot` 覆盖该方法，
返回 `[str(appid)]`；同时 `call_action` 忽略 `self_id` 参数。

---

## 4. 模块划分与接口

```
hoshino/qq/
├── __init__.py      # 导出 OfficialBot / run_official
├── config.py        # QQConfig：从 hoshino.config 读取并校验
├── bot.py           # OfficialBot(CQHttp)：call_action 分发、feed()、get_self_ids()
├── client.py        # OfficialClient(botpy.Client)：事件回调 → inbound → bot.feed()
├── runtime.py       # run_official()：启动序列、信号、任务管理
├── ids.py           # IdMap：openid ↔ 合成 int，消息 id 映射，持久化
├── registry.py      # GroupRegistry：群注册表（群列表的唯一来源）
├── ledger.py        # PassiveLedger：msg_id/msg_seq、主动消息配额
├── rest.py          # 官方 REST 薄封装（botpy 没覆盖的接口）
└── convert/
    ├── inbound.py   # 官方事件 → OneBot v11 payload
    └── outbound.py  # aiocqhttp Message → 官方发送参数（可拆多条）
```

### 4.1 关键接口

```python
class OfficialBot(CQHttp):
    def __init__(self, config: QQConfig, ids: IdMap, registry: GroupRegistry,
                 ledger: PassiveLedger, rest: Rest): ...

    # aiocqhttp 的唯一 API 出口；所有 bot.xxx() / bot.call_action() 都到这里
    async def call_action(self, action: str, **params) -> Any: ...

    # 事件入口：payload 是 OneBot v11 dict
    async def feed(self, payload: dict) -> None:
        await self._handle_event(payload)

    def get_self_ids(self) -> list[str]: ...   # 返回 [str(appid)]


class OfficialClient(botpy.Client):
    async def on_group_at_message_create(self, msg: botpy.message.GroupMessage): ...
    async def on_c2c_message_create(self, msg: botpy.message.C2CMessage): ...
    async def on_group_add_robot(self, ev): ...
    async def on_group_del_robot(self, ev): ...
    # 以下为可选/待实测：群成员增减、消息接收开关
```

```python
# convert/inbound.py
def group_message_to_onebot(msg, *, self_id: int, ids: IdMap, now: int) -> dict
def c2c_message_to_onebot(msg, *, self_id: int, ids: IdMap, now: int) -> dict
def notice_to_onebot(event, kind: str, *, ids: IdMap) -> dict

# convert/outbound.py
@dataclass
class OutboundPart:          # 一条待发送的官方消息
    msg_type: int            # 0 文本 / 2 markdown / 7 媒体
    content: str | None
    media_bytes: bytes | None
    markdown: dict | None
    reference_id: str | None

def message_to_parts(msg: Message, *, at_mode: str) -> list[OutboundPart]
```

```python
# ids.py
class IdMap:
    def group_id(self, group_openid: str) -> int
    def user_id(self, openid: str) -> int          # 群 member_openid 与 C2C user_openid 分表
    def message_id(self, official_id: str, *, conversation: str) -> int
    def official_message_id(self, message_id: int) -> tuple[str, str] | None
    def save(self) -> None

# registry.py
class GroupRegistry:
    def upsert(self, group_openid: str, **fields) -> int
    def mark_left(self, group_openid: str) -> None
    def to_onebot_list(self) -> list[dict]         # get_group_list 的返回
    def resolve(self, group_id: int) -> str | None

# ledger.py
class PassiveLedger:
    def note_inbound(self, group_openid: str, msg_id: str, *, admin: bool = False) -> None
    def take(self, group_openid: str) -> tuple[str, int] | None   # (msg_id, msg_seq)
    def allow_active(self, group_openid: str) -> bool
    def note_active_sent(self, group_openid: str) -> None
    def mark_active_blocked(self, group_openid: str, reason: str) -> None
```

---

## 5. 事件映射（官方 → OneBot v11）

| 官方事件 | OneBot `post_type` | 说明 |
| --- | --- | --- |
| `GROUP_AT_MESSAGE_CREATE` | `message/group` | 默认唯一能收到的群消息；`to_me=true` |
| `GROUP_MESSAGE_CREATE` | `message/group` | 全量模式；botpy 1.2.1 无 parser，需注入（见 15.2） |
| `C2C_MESSAGE_CREATE` | `message/private`（`sub_type=friend`） | 用户先私聊机器人 |
| `GROUP_ADD_ROBOT` | `notice/group_increase`（`sub_type=invite`） | 同时写群注册表 |
| `GROUP_DEL_ROBOT` | `notice/group_decrease`（`sub_type=leave`） | 标记退群 |
| `GROUP_MEMBER_ADD` / `REMOVE` | `notice/group_increase` / `group_decrease` | 需 intents/parser 支持，待实测 |
| `FRIEND_ADD` / `FRIEND_DEL` | `request/friend` / `notice/friend_decrease` | 可选 |
| `GROUP_MSG_RECEIVE` / `REJECT` | 不转发，更新 `active_ok` | 主动消息开关状态 |
| `READY` | `meta_event/lifecycle/connect` | 连接就绪 |

### 5.1 群消息 payload

```json
{
  "post_type": "message",
  "message_type": "group",
  "sub_type": "normal",
  "time": 1796100000,
  "self_id": 102000001,
  "message_id": 1796100000123,
  "group_id": 4823910477,
  "user_id": 3819204411,
  "message": [
    {"type": "text", "data": {"text": "查一下今天新闻"}}
  ],
  "raw_message": "查一下今天新闻",
  "font": 0,
  "sender": {"user_id": 3819204411, "nickname": "", "card": "", "role": "member"},
  "to_me": true
}
```

字段规则：

| 字段 | 来源 | 备注 |
| --- | --- | --- |
| `self_id` | `int(appid)` | 固定 |
| `group_id` | `ids.group_id(group_openid)` | 62 位正整数，稳定 |
| `user_id` | `ids.user_id(author.member_openid)` | 同上 |
| `message_id` | `ids.message_id(msg.id)` | 单调递增 int64，保留 5000 条 LRU |
| `message` | `content` + `attachments` + `mentions` | 见 7.1 |
| `raw_message` | `str(Message(message))` | CQ 字符串 |
| `sender.role` | 官方群事件**不提供** | 固定 `member` |
| `to_me` | @ 消息恒 true；全量模式看 mentions | |
| `anonymous` | 无 | 不设置 |

### 5.2 私聊

`user_id = ids.user_id(author.user_openid)`，`message_type=private`。
注意：官方**群 `member_openid` 与私聊 `user_openid` 是两套 ID**，同一个真人会得到两个合成
`user_id`——这是平台语义，适配层不做（也无法做）合并。`SUPERUSERS` 需要按场景分别配置，
或在文档里说明"以群身份为准"。

---

## 6. 动作映射（OneBot action → 官方）

`OfficialBot.call_action` 内是一张 `action -> handler` 表，未命中直接抛
`ActionFailed({"retcode": 1404, "message": "action not supported"})`。
这样插件的 `except ActionFailed` / `except CQHttpError` 仍然有效。

| OneBot action | 实现 | 降级 |
| --- | --- | --- |
| `send_msg` | 按 `message_type` 走群/私聊 | — |
| `send_group_msg` | `post_group_message`（可选 `msg_id`/`msg_seq`） | — |
| `send_private_msg` | `post_c2c_message` | 用户未与机器人建立会话则失败 |
| `delete_msg` | 群撤回 REST（botpy 未封装）+ 2 分钟限制 | 超时/非自己消息 → `ActionFailed` |
| `get_group_list` | `GroupRegistry.to_onebot_list()` | 冷启动为空 |
| `get_group_info` | 注册表 + 官方群信息（若有权限） | 返回注册表字段 |
| `get_group_member_list` | 官方 2026-09 接口（内邀）；否则已见用户缓存；否则 `[]` | 插件提示"缓存未更新" |
| `get_group_member_info` | 同上；否则合成 `{role: member}` | — |
| `get_stranger_info` | `GET /v2/users/{openid}/info`（2026-11 新增） | 失败返回合成昵称 |
| `get_friend_list` | C2C 会话注册表（非真实好友列表） | `[]` |
| `get_msg` | 消息 LRU（入站+出站原文） | 未命中 → `ActionFailed` |
| `set_group_ban` | 官方禁言 REST（内邀） | `ActionFailed`，`util.silence` 记日志 |
| `set_group_kick` | 官方批量移除 REST（内邀） | 同上 |
| `set_group_card` / `set_group_whole_ban` | 无 | `ActionFailed` |
| `set_group_leave` | 无 | `ActionFailed` |
| `send_group_forward_msg` | 无（合并转发仅频道有） | `ActionFailed` |
| `send_guild_channel_msg` | 不在范围 | `ActionFailed` |
| `.ocr_image` | 无 | `ActionFailed` |
| `can_send_image` / `get_status` / `get_version_info` | 静态返回 | — |

> "内邀接口"指 2026-08/09 新增的群成员/禁言/踢人接口，官方 FAQ 明确"内邀接口暂未开放申请"。
> 设计上做成**能力探测**：启动时/首次调用失败后置 `capabilities.group_admin=False`，
> 之后直接走降级，不再重复打接口。

---

## 7. 消息转换

### 7.1 入站

官方群消息的 `content` 是纯文本，@ 会被替换成 `<@openid>`（全量模式下还会带
`<@!openid>`、`@everyone` 等旧格式）。转换规则：

| 输入 | 输出 |
| --- | --- |
| 普通文本 | `{"type":"text","data":{"text": ...}}` |
| `<@openid>` / `<@!openid>` | `{"type":"at","data":{"qq": str(ids.user_id(openid))}}` |
| `<qqbot-at-user id="openid" />` | 同上 |
| `<@all>` / `@everyone` | `{"type":"at","data":{"qq":"all"}}` |
| `attachments[].content_type` 以 `image/` 开头 | `{"type":"image","data":{"file": url, "url": url}}` |
| `message_reference.message_id` | `{"type":"reply","data":{"id": ids.message_id(...)}}`（能映射到时） |
| 其他附件 | `{"type":"file","data":{...}}`（插件一般不处理） |

注意：`Message.extract_plain_text()` 只取 text 段，`trigger.py` 的 `_PlainTextExtractor`
依赖它——at 段会被正确忽略，前缀/关键词匹配行为与 go-cqhttp 一致。

### 7.2 出站

`aiocqhttp.Message` 是消息段列表，官方一条消息只能承载一种形态。转换策略：

1. 按段类型分组，连续文本合成一段，图片/语音/视频各自成段；
2. `at` 按 `QQ_AT_MODE` 处理（见 7.3）；
3. `reply` 转 `message_reference`；
4. 生成 1～N 个 `OutboundPart`，依次发送，每个都尝试走被动回复；
5. 被动窗口用完（5 次）后，剩余部分按主动消息发（受配额约束），并打 warning。

| CQ 段 | 官方形态 |
| --- | --- |
| `text` | `msg_type=0, content` |
| `image`（`http(s)`） | 上传 URL → `msg_type=7, media.file_info` |
| `image`（`base64://` / `file:///`） | 解码字节 → REST `file_data` → `msg_type=7` |
| `at` | 见 7.3 |
| `reply` | `message_reference.message_id` |
| `face` / `record` / `share` / `json` / `xml` / `forward` | 降级为文本占位或丢弃 + 日志 |

### 7.3 @ 的三种策略（`QQ_AT_MODE`）

| 值 | 行为 | 代价 |
| --- | --- | --- |
| `drop`（默认） | 丢弃 at 段，只发文本 | 回复不再 @ 人，交互感下降 |
| `markdown` | 整条消息改 `msg_type=2`，at 转 `<qqbot-at-user id="member_openid" />` | 排版按 Markdown 渲染；长文本/特殊字符要转义；走内容审核 |
| `text` | 只支持 `at all`（`<qqbot-at-everyone />`），其余丢弃 | 需机器人为群管理员，每群每天 1 次 |

`at_sender=True` 在 `CQHttp.send` 里是**自动加 at 段**，适配层无法区分"用户主动 @"
和"框架自动 @"。所以 `markdown` 模式要谨慎（102 处 `at_sender` 全部会触发）。
建议第一期用 `drop`，确认体验可接受后再按 Service 灰度。

### 7.4 图片上传

- botpy 1.2.1 的 `post_group_file` **只接受 URL**；本地图必须自己调 REST：
  `POST /v2/groups/{group_openid}/files`，`file_data = base64(bytes)`；
- 平台限制：直传 ≤5MB，超过需分片（botpy 未封装，第一阶段直接报错并提示）；
- `file_info` 有 TTL（示例 300s），拿到后立即发消息；可做一个 `(sha256, group_openid) →
  (file_info, expire)` 的小缓存，避免同一张图重复上传；
- 频道/群/私聊的上传接口互不通用。

### 7.5 被动回复预算

官方限制：同一个 `msg_id` 60 分钟内最多回复 5 次（机器人为群主/管理员时 50 次）。
Hoshino 一条指令经常产生"文字 + 图"两条消息，所以：

- `PassiveLedger` 按 `group_openid` 记住最近一条入站 `msg_id`；
- 每次发送取 `(msg_id, msg_seq)`，`msg_seq` 从 1 递增；
- 达到上限或超时 → 转主动消息（若群允许），否则丢弃并打 error；
- 发送失败且错误码指向 `msg_id` 失效 → 清窗口，降级主动重试一次。

---

## 8. ID 体系

### 8.1 合成规则

> **未采用**：现行实现不用 sha256 合成 ID。openid → vuin 走 Gensokyo 的
> `md5 → 只留数字 → 9..18 位 → 右补零 → ParseInt`，冲突重试在
> `hoshino/identity/store.py`；消息 id 用进程内单调计数 + TTL 映射
> （`hoshino/compat/event.py` 的 `MessageIdMap`），不落 `ids.json`。
> 下面保留原始草案，仅作历史记录。

```python
def _hash_id(prefix: str, openid: str) -> int:
    h = hashlib.sha256(f"{prefix}:{openid}".encode()).digest()
    return int.from_bytes(h[:8], "big") & ((1 << 62) - 1)   # 正数，int64 安全
```

- 群：`g:{group_openid}`；群用户：`u:{member_openid}`；私聊用户：`c:{user_openid}`；
- `self_id = int(appid)`；
- 消息 id：单调计数，起点 `int(time.time() * 1000)`，持久化 `last_message_id`。

### 8.2 持久化

> **未采用**：现行持久化是 `hoshino/identity/store.py` 的 SQLite 身份表
> （`HOSHINO_IDMAP_DB`），不是 `~/.hoshino/qq/` 下的 JSON。下表仅作历史记录。

`~/.hoshino/qq/`：

| 文件 | 内容 | 写入时机 |
| --- | --- | --- |
| `ids.json` | `{groups: {openid: gid}, users: {openid: uid}, last_message_id}` | 启动加载；新增映射时 debounce 5s 落盘 |
| `groups.json` | 群注册表 | 入群/收到消息时 |
| `quota.json` | `{date, per_group: {openid: count}}` | 每次主动发送后 debounce |
| `messages.jsonl` | 可选：消息原文（调试用，默认关） | — |

消息 id → 官方 id 的映射只放内存 LRU（5000 条），因为 `get_msg`/`delete_msg` 只对近期消息有意义；
进程重启后旧消息 id 失效，属于可接受退化。

### 8.3 冷启动

首次启动时群注册表为空 → `get_group_list` 返回 `[]` → 推送类功能"看起来没反应"。
这是平台限制（没有群列表接口），只能：

1. 每个群 @ 一次机器人（产生消息事件，自动登记）；
2. 或者机器人被重新拉群（`GROUP_ADD_ROBOT`）；
3. 提供 `qq-import` 运维脚本：从日志/手工表格导入 `group_openid`（可选）。

文档里必须写清楚，否则上线第一天会以为坏了。

---

## 9. 群注册表

```json
{
  "groups": {
    "B2C3D4E5F6A1...": {
      "group_id": 4823910477,
      "name": "",
      "joined_at": 1796000000,
      "active_ok": true,
      "last_msg_at": 1796100000
    }
  }
}
```

- `upsert`：`GROUP_ADD_ROBOT`、任何群消息事件；
- `mark_left`：`GROUP_DEL_ROBOT`；
- `to_onebot_list()`：返回 `group_id` / `group_name`（未知则 `群{gid}`）/ `member_count=0`；
- `resolve(group_id)`：反查 openid，供 `send_group_msg(group_id=...)` 使用。

`broadcast()` / `get_enable_groups()` 的语义因此变成"向所有见过的群发"；没 @ 过的群不在列表里。

---

## 10. 被动/主动消息状态机

```
入站群消息
   └─► Ledger.note_inbound(group_openid, msg_id, admin?)
          window = {msg_id, seq:0, replies:0, expires:now+3600}

发送
   ├─ window 有效 且 replies < limit(5/50) ─► 被动：msg_id+seq++
   ├─ window 失效/超限 ─► 主动：检查 active_ok、日配额(1000)、分钟桶(20/qpm、60/qpm)
   └─ 主动失败 ─► 记日志，必要时 mark_active_blocked

GROUP_MSG_REJECT 事件 ─► active_ok=false（该群不再尝试主动）
GROUP_MSG_RECEIVE 事件 ─► active_ok=true
```

配额实现：进程内 `deque` 滑窗做 qpm，`quota.json` 做日计数（按 Asia/Shanghai 自然日）。
主动消息失败不重试（避免放大），只记录并回报给调用方。

---

## 11. 配置项

```python
# hoshino/config/__bot__.py
QQ_MODE = 'onebot'            # onebot | official
QQ_APPID = ''
QQ_SECRET = ''
QQ_SANDBOX = False
QQ_INTENTS = {'public_messages': True}   # 传给 botpy.Intents(**QQ_INTENTS)
QQ_AT_MODE = 'drop'           # drop | markdown | text
QQ_PASSIVE_LIMIT = 5          # 管理员群可配 50
QQ_ACTIVE_DAILY = 1000
QQ_FULL_MESSAGE = False       # 预留：全量消息
QQ_STATE_DIR = '~/.hoshino/qq'
```

校验：`official` 模式下 appid/secret 缺失直接启动失败并给出中文提示。

---

## 12. 失败与降级矩阵

| 功能 | 依赖 | 官方模式下 |
| --- | --- | --- |
| 前缀/关键词/正则/全匹配触发 | 群消息 | ✅（@ 消息；全量需群主开） |
| `bot.send` 文本 | `post_group_message` | ✅ |
| `bot.send` 图片 | 上传 + `msg_type=7` | ✅（≤5MB） |
| `at_sender` | Markdown | 🟡 默认丢 @ |
| 定时推送 | 主动消息 | 🟡 群主开关 + 1000/天 |
| 私聊命令（sucmd、绑定） | C2C | 🟡 用户须先发起会话 |
| 群列表 / 广播 | 注册表 | 🟡 只覆盖见过的群 |
| 群成员列表 / 一键入会 | 内邀接口 | ❌ 默认不可用 |
| 禁言 / 踢人 | 内邀接口 | ❌ 默认不可用 |
| 撤回 | 官方撤回 | 🟡 仅自己 2 分钟内 |
| 管理员权限 | `sender.role` | ❌ 恒为 member |
| 合并转发 / OCR / 群名片 | 无 | ❌ |
| 戳一戳 / 运气王 / 红包 | 无 | ❌ |

---

## 13. 测试计划

**单元（无网络）**

- `convert/inbound`：用官方文档的 payload 样例做 fixture，断言 OneBot dict；
- `convert/outbound`：CQ 字符串 → `OutboundPart` 列表，覆盖文本/图/at/reply/混合；
- `ids`：同一 openid 反复映射稳定；重启后从 `ids.json` 恢复；冲突重哈希；
- `ledger`：被动窗口过期、5 次上限、主动配额、`GROUP_MSG_REJECT`。

**集成（无网络）**

- 用 stub `Rest`/stub botpy API 记录调用参数，跑一个真实的 `dice` 插件 handler，
  断言最终发出 `post_group_message(msg_type=0, content=...)`；
- 模拟"文字+图"指令，断言两次发送、`msg_seq` 递增。

**沙箱联调（真实）**

1. 群里 @bot 发 `dice 1d6` → 收到文本；
2. `抽卡` → 收到图片；
3. 定时任务向已登记群主动推送一条；
4. 私聊发 `帮助` → 收到 C2C 回复；
5. 长文本（帮助菜单）排版可接受。

---

## 14. 里程碑

| 阶段 | 内容 | 预估 |
| --- | --- | --- |
| M0 PoC | client + 入站文本 + `send_msg` 文本 + `run.py` 分流 | 1～2 天 |
| M1 | 图片上传、被动记账、群注册表、`get_group_list`、调度器启动 | 1 周 |
| M2 | 主动消息配额、C2C、notice 映射、配置/日志/关闭 | 1 周 |
| M3（可选） | 全量消息 parser、内邀群管、Markdown @ 灰度 | 3～5 天 |
| M4 | 文档、迁移说明、双模回归 | 2～3 天 |

---

## 15. 风险与待实测

1. **botpy 停更**：1.2.1（2024-03），域名仍写死 `api.sgroup.qq.com`；2026-08 官方统一到
   `api.bot.qq.com`。需要 pin 版本 + 在 `rest.py` 里补新域名/新接口，并监控官方变更。
2. **`GROUP_MESSAGE_CREATE` 不在 botpy 的 parser 表里**：`ConnectionState` 用
   `inspect.getmembers` 收集 `parse_*`（`connection.py:85-90`），可以在子类里注入
   `parse_group_message_create`，或在 `_bot_login` 后往 `parsers` 里塞一个函数。需实测。
3. **群成员增减事件**：botpy 1.2.1 的 intents 没有单独的 group_members 位，可能收不到；
   收不到就只保留"入群/退群机器人"两个事件。
4. **图片直传 5MB 上限**：Hoshino 的 `file:///` 大图（如合并长图）可能超限；需要分片或压缩。
5. **Markdown @** 的渲染与审核：`markdown` 模式全量打开前必须灰度。
6. **被动回复 5 次**：一条指令拆成多条消息时容易被低估；`PassiveLedger` 要暴露 metrics。
7. **`sender.role` 恒 member**：`priv` 的 ADMIN/OWNER 分支失效，群管类插件要单独评估。
8. **群注册表冷启动**：见 8.3，必须在运维文档里写"先让每个群 @ 一次"。
9. **`ActionFailed` 兼容**：错误码用 OneBot 风格（如 1404），不要直接抛 botpy 的
   `ServerError`，否则插件的 `except` 接不住。

---

## 16. 开放问题（需要产品决策）

1. `QQ_AT_MODE` 默认 `drop` 能接受吗？还是第一期就上 `markdown`？
2. 要不要全量消息模式（群主逐群开 + 自打 botpy parser）？
3. `QQ_MODE` 是否长期保留双模（go-cqhttp 回滚通道）？
4. 群管（禁言/踢人/成员列表）是否申请内邀？不申请就在文档里明确"不可用"。
5. `SUPERUSERS` 用合成 id 还是改成"私聊里发一条口令自动登记"？后者体验更好。
