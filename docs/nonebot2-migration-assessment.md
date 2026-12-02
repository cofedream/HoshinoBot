# 用 NoneBot2 替换 HoshinoBot 基座的改造评估

> **结论先行**
>
> 1. **换 NoneBot2 不会带来"单进程连 QQ"。** NoneBot2 是机器人框架，不是 QQ 协议实现；
>    适配器虽然跑在 bot 进程里，但 OneBot 适配器只是"协议客户端"，
>    对端 NapCat / Lagrange / go-cqhttp 仍是独立进程。`python run.py` 在 nb1 和 nb2 下都只启动 bot 自己。
> 2. **真正要改的是 Hoshino 的约 1,600 行框架层，不是 3.2 万行业务代码。** 用一层兼容层，
>    启用中的 4 个模块可以做到接近 0 行改动；不用兼容层、按 nb2 原生写法重写，则是全部重写。
> 3. **量级：核心重写约 1,000 行 + 兼容层约 500～800 行，1 人 4～7 周**（启用模块达到功能等价）。
>    同一目标如果走"nb1 + 官方 QQ 适配层"的既有设计，是 2～4 周且插件零改动。
> 4. **如果痛点只是"go-cqhttp 登不上/没人维护"：换 NapCat 或 Lagrange.OneBot，0 行代码、1 天。**
>    为这个痛点迁 nb2 是纯亏。
>
> 评估日期：2026-12-01 ｜ 版本基线：nonebot2 2.5.0 / nonebot-adapter-onebot 2.4.6（API 形状已实测）
> 关联文档：[QQ 官方机器人迁移评估](qqbot-migration-assessment.md)、
> [单进程官方适配层设计](qq-official-adapter-design.md)

---

> **2026-12-01 复核（执行以 `.scratch/nb2-migration/spec.md` 为准）**
>
> - 路线已定为 **nb2 + adapter-qq**（ADR-0002），不是本文路线 B 的 OneBot 版本；本文的文件级清单（§5.1）仍是有效的改造范围。
> - 身份方案已改为**导入 Gensokyo idmap**（ADR-0001），不是“兼容层重新做哈希”。
> - 真实单进程由官方 adapter 负责：本文“换 nb2 不会带来单进程”针对的是 OneBot 适配器，结论仍然成立。

## 1. 先把目标拆开：三个需求，三种答案

"用 nb2 换基座"和"单进程连 QQ"是两件正交的事，混在一起会得出错误的方案。

| 你真正想要的 | 最小可行做法 | 代码改动 | 工期 |
| --- | --- | --- | --- |
| 不再受 go-cqhttp 登录/维护困扰 | 换成 NapCatQQ / Lagrange.OneBot，仍是 OneBot v11 | **0 行** | 半天～1 天 |
| `python run.py` 一条命令把 QQ 客户端也带起来 | run.py 里用 `subprocess` 托管 NapCat（或 `nonebot-plugin-gocqhttp`） | 30～80 行 | 1～2 天 |
| bot 本身只有一个 Python 进程（QQ 客户端另算） | 换 nb2（本文评估的正是这个） | 框架层重写 + 兼容层 | 4～7 周 |
| **本机真的只有一个进程**，不装任何 QQ 客户端 | 只能用 QQ 官方机器人协议（`nonebot-adapter-qq` 或自写 botpy 层） | 换平台 + 框架迁移 | 2～4 周（保留 nb1 走伪 CQHttp）或 7～11 周（换 nb2，详见 [adapter-qq 评估](nb2-adapter-qq-assessment.md)） |

关键事实：**OneBot v11 只规定"框架 ↔ 客户端"的协议，不规定客户端怎么登 QQ。**
框架侧无论 nb1 还是 nb2，都要有一个外部 OneBot 实现。

所以"用 nb2 实现 `python run.py` 单进程连 QQ"这个目标本身不成立；
要么接受"2 个本机进程 + 1 条命令"，要么换到官方协议。

### 1.1 适配器不等于协议实现

"NoneBot2 有适配器"没错，适配器也确实运行在 bot 进程内；但**"适配器在进程内"和"对端在进程内"是两回事**。
按对端形态分两类：

| 类型 | 代表 | 适配器做什么 | 对端 | 本机进程 |
| --- | --- | --- | --- | --- |
| 外部实现型 | `adapter-onebot`（v11/v12）、`adapter-milky`、`adapter-satori` | 把事件/动作翻译成 OneBot/Milky/Satori 的 JSON，经 WS/HTTP 收发 | NapCat / Lagrange / go-cqhttp 等 | bot + 外部实现，**2 个** |
| 平台直连型 | `adapter-qq`、`adapter-telegram`、`adapter-discord` | 直接连平台官方 API | 腾讯/Telegram/Discord 的服务器 | 只有 bot，**1 个** |

官方文档的原话是：**"NoneBot2 不是某个平台或者协议的具体实现，它只负责和已有协议适配器通信。"**

看代码更直接：OneBot v11 适配器的 `_call_api()` 只是把
`{"action": ..., "params": ..., "echo": ...}` 通过 WebSocket 发出，或 HTTP POST 到 `api_root`；
QQ 登录、加密、签名、心跳都在 NapCat/Lagrange 那一侧，适配器里没有这些。

所以：**加 `nonebot-adapter-onebot` 之后仍然是 2 个进程；要 1 个进程，只能用平台直连型适配器
（`adapter-qq`），那等于换到 QQ 官方机器人平台。**

---

## 2. 现状盘点

### 2.1 代码体量

| 部分 | 文件数 | 行数 | 说明 |
| --- | --- | --- | --- |
| `hoshino/` 框架核心 | 9 | 994 | `__init__` 83、`service` 425、`trigger` 175、`msghandler` 33、`priv` 84、`R` 60、`typing` 9、`log` 26、`aiorequests` 99 |
| `hoshino/util` + `hoshino/config` | 12 | 633 | util 228、config 221、textfilter 184 |
| 内置模块（不含 3 个外挂仓库） | 79 | 8,228 | 17 个目录 |
| 外挂仓库（3 个软链接） | 129 | 32,331 | kanna 18,590 / pcr-query 10,641 / pcrjjc2 3,100 |
| **合计** | **241** | **≈42,000** | |

当前 `hoshino/config/__bot__.py` 实际启用：`botmanage`、`pcr-query`、`priconne`、
`kanna_connection_redive_2`。**启用集 = 146 个文件 / 32,399 行 / 135 个入口**，
占全仓库代码的 77%。其中 kanna 一个仓库就占 57%。

### 2.2 进程拓扑（现在 vs 换 nb2 之后）

```
现在：
  QQ 客户端 ──→ NapCat/go-cqhttp（独立进程）──反向 WS──→ python run.py
                                                         └─ Quart/hypercorn + nonebot 1.8 + hoshino

换 NoneBot2 + adapter-onebot：
  QQ 客户端 ──→ NapCat/Lagrange（独立进程）──反向 WS──→ python run.py
                                                         └─ uvicorn/fastapi + nonebot 2.5 + adapter + hoshino 兼容层
```

**进程数完全不变。** 变化只在第二个框里面。

### 2.3 框架层对 nb1 的依赖点

| # | 依赖点 | 位置 | 换 nb2 后 |
| --- | --- | --- | --- |
| 1 | `nonebot.init` / `get_bot` 全局单例 | `hoshino/__init__.py:52-56` | 语义不同，改为 driver + `get_bots()` |
| 2 | `bot._wsr_api_clients` 当账号列表 | `hoshino/__init__.py:83` | 不存在，改用 `get_bots()` |
| 3 | `bot.asgi` + Quart/hypercorn | `run.py:17,24` | 不存在，改 `nonebot.run()` |
| 4 | `aiocqhttp.Event`（dict 风格） | `hoshino/typing.py:5` | pydantic 事件，**不可下标** |
| 5 | `Message` / `MessageSegment` / CQ 码 | `typing.py:6`、`R.py:36-45` | 基本可复用（见 3.1） |
| 6 | `message_preprocessor` | `hoshino/msghandler.py:7` | `event_preprocessor`，语义不同 |
| 7 | `nonebot.on_command` + `CommandSession` | `service.py:286-330, 404` | 无 `CommandSession`，需自建 |
| 8 | `nonebot.scheduler`（APScheduler） | `service.py:341-360` | 需 `nonebot-plugin-apscheduler` |
| 9 | `bot.set_group_ban` / `delete_msg` | `hoshino/util/__init__.py:41-60` | 动态 API 可调，`self_id` 参数要处理 |
| 10 | `sender.role` / `anonymous` | `hoshino/priv.py:55-78` | 字段还在，dict 访问要改 |
| 11 | `nonebot.load_plugins(dir, name)` | `hoshino/__init__.py:66-69` | 签名变为 `load_plugins(*dirs)` |
| 12 | `nonebot.default_config` | `hoshino/config/__init__.py:4` | 不存在，需配置桥接 |
| 13 | `bot.finish/silence/get_self_ids` 猴子补丁 | `hoshino/__init__.py:23-33,54-56` | 全部要重做 |
| 14 | `bot.config`（插件直接读） | 11 处 | nb2 Bot 无 `config`，需 shim |

---

## 3. nb2 与 nb1 的差异：哪些白拿，哪些绕不过

### 3.1 已实测可直接复用的（这是好消息）

在 nonebot2 2.5.0 + adapter-onebot 2.4.6 上逐条验证：

| 能力 | 结论 | 对迁移的意义 |
| --- | --- | --- |
| `bot.send(ev, msg, at_sender=True)` | ✅ v11 `Bot.send` 原生支持 `at_sender` | **189 处 `bot.send`、70 处 `at_sender` 可不动** |
| `MessageSegment.image("base64://…" / "file:///…" / http)` | ✅ `f2s()` 原样传递字符串 | `R.img()` 的 60 处调用可不动 |
| `Message("[CQ:at,qq=…]")` | ✅ 解析成 `MessageSegment(type='at')` | 12 处裸 CQ 码可保留 |
| `bot.send_group_msg(...)` 等任意 OneBot API | ✅ `Bot.__getattr__` 动态生成 `call_api` | 不用逐个实现 API 方法 |
| `Message` 是 `list` 子类 | ✅ 可 `append` / `del` / 索引 | trigger 的消息裁剪可继续 |
| `MessageSegment.data` 是普通 dict | ✅ 可原地改 `data["text"]` | 剥前缀/后缀可继续 |
| 事件字段可赋值 | ✅ `event.message = oldmsg` 合法 | 但只是字段级，见 3.2 |
| `Message.extract_plain_text()` | ✅ 同名同功能 | 文本提取可复用 |
| `nonebot.run()` | ✅ 单进程启动 driver | `python run.py` 形态不变 |

也就是说：**消息发送、图片、CQ 码、API 调用这四层几乎零成本**，
Hoshino 里最"脏"的 200 多处发送代码不用碰。

### 3.2 必须重写/兼容的（这是成本所在）

| 差异 | 影响面（启用集） | 说明 |
| --- | --- | --- |
| 事件不是 dict | 111 处 `CQEvent` 注解、14 处 `ev[...]` | `ev['to_me']`、`ev['message_type']`、`ev['prefix']`、`ev['match']` 全部失效，要包一层 Mapping 代理 |
| 没有 `bot.finish` | **58 处** | 需要"发消息 + 中断整条消息链"的等价物；nb2 的 `Matcher.finish` 只在单个 matcher 内有效 |
| 没有 `bot.silence` / `get_self_ids` | 10 处 `get_self_ids` | 多账号语义消失，单账号下可用 `get_bots()` 模拟 |
| 没有 `CommandSession` | **22 个命令**（botmanage 9、priconne 3、kanna 10） | `session.ctx`、`session.send`、`session.finish`、`session.current_arg_text`、`session.argv`、`session.get`、`shell_like`、`argparse` 都要 shim 或改写 |
| 没有 `nonebot.scheduler` | **13 个定时任务** | 换 `nonebot-plugin-apscheduler`，`sv.scheduled_job` 做转发 |
| `message_preprocessor` 语义不同 | kanna `clanbattle` 1 处 | nb1 里它可"取消整条消息"，nb2 的 `event_preprocessor` 异常会中断事件处理，需实测 |
| `on_notice` / `on_request` 的 Session | botmanage 2 处、kanna 1 处 | nb1 的 `session.approve()/reject()` 无对应物，要改成直接调 API |
| `nonebot.load_plugins(dir, name)` | 1 处（框架） | nb2 是 `load_plugins(*dirs)`，插件名/包扫描规则不同 |
| `bot.asgi` / `server_app` | pcrjjc2 的 geetest 路由 | nb2 无 ASGI app 对象，Quart Blueprint 必须重写成 FastAPI 路由或砍掉 |
| `_wsr_api_clients` 多账号 | `hoshino.get_self_ids()` | nb2 一个 Bot 实例 = 一个账号，多账号要自己维护列表 |

### 3.3 环境层面绕不过去的硬约束

1. **nb1 和 nb2 不能装在同一个环境。** 两者都占用顶层包 `nonebot`（发行名不同：
   `nonebot` vs `nonebot2`），pip 会互相覆盖。迁移必须新建 venv，现有 `.venv` 不能平滑升级。
2. **`requirements.txt` / `constraints.txt` 要重写。** 现在锁的 `nonebot[scheduler]==1.8.0`
   和 `aiocqhttp==1.4.4` 要删掉，换成 `nonebot2[fastapi]==2.5.0` +
   `nonebot-adapter-onebot==2.4.6` + `nonebot-plugin-apscheduler==0.5.0`。
   默认会装到 pydantic 2.x；kanna 的模型代码已用 `pydantic.v1` 兼容层（`client/common.py:4-7`），风险可控但需实测。
3. **`pcrjjc2/requirements.txt` 还锁着 `nonebot~=1.9.1`。** 它虽然是独立仓库、当前未启用，
   但一旦启用就必须先改依赖，否则和主环境冲突。
4. **三个外挂仓库是独立 git 仓库（软链接）。** 改动要向上游提 PR 或 fork 维护，
   这是代码之外的协作成本。

---

## 4. 四条路线对比

| | A：不换框架，换客户端 | B：nb2 + 兼容层 | C：nb2 原生重写 | D：nb2 + adapter-qq |
| --- | --- | --- | --- | --- |
| 做法 | 继续 nb1，NapCat/Lagrange 替换 gocqhttp | 在 nb2 上重建 Hoshino 的 `Service/trigger/priv`，用 shim 保住插件 API | 全部插件改成 matcher + DI + Alconna | 换官方 QQ 协议，框架同时迁 nb2 |
| 插件改动 | 0 | 0～2% | **100%** | 0～2%（但平台能力缺失） |
| 核心改动 | 0 | 1,000 行重写 + 500～800 行 shim | 框架 1,000 行 + 插件 3.2 万行 | 同 B + 平台桥接 |
| 本机进程 | 2 | 2 | 2 | **1** |
| 工期 | 0.5～1 天 | 4～7 周 | 2～3 个月 | 7～11 周 |
| 风险 | 非官方协议风控 | shim 长期自维护 | 回归面最大 | 平台能力缩水（见另一文档） |
| 适合 | 只想解决登录问题 | 要 nb2 生态、想保留业务代码 | 准备重写业务 | 要官方身份/单进程 |

**对本仓库，我的排序是：A（若痛点是登录）> B（若痛点是框架维护）> D（若必须单进程）> C（不建议）。**

如果目标是 D（真单进程），**不建议先迁 nb2 再换 adapter-qq**：
现有的[官方适配层设计](qq-official-adapter-design.md)已经能做到"单进程 + 插件零改动"，
工期 2～4 周；换成 nb2 会把 2～4 周变成 7～11 周（[详细评估](nb2-adapter-qq-assessment.md)），还多一层 shim。
只有当你本来就打算把框架迁到 nb2 时，D 才有意义。

---

## 5. 路线 B 的改动清单

### 5.1 文件级

| 文件 | 现行数 | 处理方式 | 预计 diff |
| --- | --- | --- | --- |
| `run.py` | 24 | 重写为 `nonebot.init()` + 注册 adapter + `nonebot.run()` | 30～50 |
| `hoshino/__init__.py` | 83 | 重写启动/单例/`get_self_ids` | 120～160 |
| `hoshino/service.py` | 425 | 重写约 70%：Service/装饰器/命令/broadcast/scheduler | 350～450 |
| `hoshino/trigger.py` | 175 | 适配：事件代理、消息副本、overlay 字段 | 100～150 |
| `hoshino/msghandler.py` | 33 | 重写为单个 nb2 matcher，复刻触发器链 | 60～100 |
| `hoshino/typing.py` | 9 | 重写：re-export v11 类型 + `CQEvent` 别名 | 60～90 |
| `hoshino/priv.py` | 84 | 小改：dict 访问 → 属性/代理 | 15～30 |
| `hoshino/R.py` | 60 | 小改：`MessageSegment.image` 已兼容 | 10～20 |
| `hoshino/util/__init__.py` | 228 | 小改：`ActionFailed`/`escape` 换来源，`silence` 处理 `self_id` | 20～40 |
| `hoshino/config/*.py` | 221 | 去掉 `nonebot.default_config`，加 nb2 配置桥接 | 40～80 |
| `hoshino/log.py` | 26 | 不动（与 loguru 并存） | 0 |
| `hoshino/aiorequests.py` | 99 | 不动 | 0 |
| **新增** `hoshino/compat/` | — | 事件代理、Bot 代理、CommandSession、argparse、perm | 500～700 |
| 插件（启用集 146 文件） | 32,399 | 目标 0 改动；命令层不 shim 则改 4 个文件约 400～600 行 | 0～600 |
| **合计** | | | **约 1,300～2,500 行** |

### 5.2 模块级兼容矩阵（启用集）

| 模块 | 行数 | 入口 | 关键依赖 | shim 后改动 | 风险 |
| --- | --- | --- | --- | --- | --- |
| `botmanage` | 440 | 14（9 个命令） | `CommandSession`、`perm`、`argparse`、群列表、私聊 | 小～中 | 命令语义（`session.argv`/`current_arg_text`） |
| `priconne` | 2,728 | 38 | 图片、`at_sender`、8 定时、5 broadcast | **几乎 0** | 图片路径/定时任务 |
| `pcr-query` | 10,641 | 10 | 3 定时、`bot.finish`、图片 | **0**（不 import nonebot） | 低，且有 pytest |
| `kanna_connection_redive_2` | 18,590 | 73（10 个命令） | 命令、`on_notice`、`on_startup`×8、`message_preprocessor`、SQL、WebUI | 中 | `session.ctx` 与启动时序 |
| `pcrjjc2`（未启用） | 3,100 | 28 | Quart Blueprint、`NoticeSession`、命令 | **大** | geetest 路由必须重写 |
| `pcrclanbattle`（未启用） | 1,965 | 4 | 成员列表、命令 | 中 | 一键入会 |
| `groupmaster`（未启用） | 567 | 30 | `on_notice`/`on_request`、角色、禁言 | 中 | `session.approve/reject` |
| `picfinder`、`kancolle` 等其余模块 | ≈2,300 | 63 | 图片、回复、私聊、纯文本 | 低～中 | 回复引用/私聊行为 |

全模块 260 个入口，启用集 135 个。**"0 改动"的前提是兼容层足够完整**；
一旦某个 API 漏了，就是逐个插件文件改。

### 5.3 依赖与部署

```toml
# 迁移后新增/替换
nonebot2[fastapi]==2.5.0
nonebot-adapter-onebot==2.4.6
nonebot-plugin-apscheduler==0.5.0

# 删除
# nonebot[scheduler]==1.8.0
# aiocqhttp==1.4.4
```

`.env` 大致形态：

```dotenv
DRIVER=~fastapi
HOST=127.0.0.1
PORT=61028
SUPERUSERS=["<owner_qq>", "<owner_hash_vuin>", "<owner_test_vuin>"]
COMMAND_START=[""]
ONEBOT_ACCESS_TOKEN=xxx
# 正向 WS 时才需要；反向 WS 由 NapCat 连 ws://127.0.0.1:61028/onebot/v11/ws
# ONEBOT_WS_URLS=["ws://127.0.0.1:3001"]
```

`run.py` 本体很短，真正的活都在 `hoshino/` 里：

```python
import nonebot
from nonebot.adapters.onebot.v11 import Adapter

nonebot.init(driver="~fastapi")
nonebot.get_driver().register_adapter(Adapter)
nonebot.load_plugins(...)   # 需要适配 Hoshino 的模块加载
nonebot.run()
```

---

## 6. "单进程"到底怎么实现

### 6.1 三个层次，别混为一谈

| 说法 | 含义 | nb2 能否做到 |
| --- | --- | --- |
| 一个 bot 进程 | driver + adapter + 插件都在一个 Python 进程 | ✅ 能，`python run.py` |
| 一个命令启动 | 一条命令把 bot 和 QQ 客户端都拉起来 | 🟡 能，但要 run.py 托管子进程 |
| 一个 OS 进程连 QQ | 本机只有 bot 进程，没有 QQ 客户端 | ❌ 不能，nb2 不含 QQ 协议 |

### 6.2 真·单进程的三条路

| 方案 | 原理 | 可行性 | 代价 |
| --- | --- | --- | --- |
| `nonebot-adapter-qq` | 连腾讯官方 WebSocket/REST | 高 | 换平台：openid、@ 才收、无群列表、群管内邀制（见另一文档） |
| 自写 botpy 适配层（现有设计） | 进程内 botpy Client | 高 | 2～4 周，插件零改动 |
| 进程内嵌 OneBot 实现 | 自己实现 QQ 登录/协议 | **极低** | 等于重写 NapCat，且要自己扛风控 |

`nonebot-plugin-gocqhttp`（0.6.12）确实能让 nb2 自动下载并托管 go-cqhttp，
但它只是"一个命令"，仍是 2 个进程，而且 go-cqhttp 已停止维护，登录新版 QQ 基本不可用。
把它当"单进程方案"是误解。

### 6.3 如果只是想要"一条命令"

在 `run.py` 里加 30～80 行：启动时 `subprocess.Popen` 拉起 NapCat/Lagrange，
退出时回收；健康检查失败就重启。这是运维脚本的活，和换不换 nb2 无关，
现有 nb1 也能做。

---

## 7. 硬骨头（按风险排序）

1. **事件可变性。** Hoshino 的触发器会剥前缀、剥后缀、写 `prefix`/`suffix`/`match`
   到事件上（`trigger.py:64, 106`）。nb2 事件是 pydantic 模型，不可下标；
   必须提供"可写副本 + Mapping 代理"，且 `bot.send` 要能解包回真实事件。
   这是兼容层的第一块基石，做不干净后面全是补丁。
2. **"1 条消息最多 1 个 handler"的语义。** nb1 靠 `message_preprocessor` 抛
   `CanceledException` 截断；nb2 的 matcher 是"多个响应器按优先级依次尝试"。
   要用一个高优先级 matcher 复刻整条 trigger 链，再 `stop_propagation()`，
   并保证命令 matcher 不会重复触发。
3. **`CommandSession`。** 启用集 22 个命令，涉及 `ctx`、`send`、`finish`、
   `current_arg_text`、`argv`、`shell_like`、`argparse`、`perm`。
   nb2 的 `Matcher.pause/got` 能做多轮，但 API 形状完全不同。
   不做 shim 就要改 4 个文件、约 400～600 行；做 shim 约 150～250 行。
4. **`bot.finish` 的 58 处调用。** 它同时做"发消息"和"中断消息链"两件事，
   在 nb2 里没有直接对应物，必须由兼容层自己抛/接一个专用异常。
5. **`message_preprocessor` vs `event_preprocessor`。** kanna 的 clanbattle 用它做
   出刀消息预处理；nb2 的 preprocessor 异常会中断事件处理，但无法"取消后继续走 matcher"。
   需要实测，必要时改成 matcher 内部逻辑。
6. **多账号。** `get_self_ids()`、`send_group_msg(self_id=...)` 在 nb2 里是
   "一个 Bot 实例一个账号"。当前部署大概率单账号，但代码里有 10 处 `get_self_ids`，
   要明确降级为单账号还是维护 Bot 列表。
7. **pcrjjc2 的 Quart 路由。** `geetest.py:31` 直接
   `hoshino.get_bot().server_app.register_blueprint(...)`；nb2 没有 `server_app`。
   该模块当前未启用，但一旦启用就是硬阻断。
8. **没有自动化回归。** 框架层 0 测试；只有 pcr-query 自带 pytest（业务层，不受影响）。
   135 个入口、13 个定时任务、189 个发送点只能靠人工/灰度验证，这是工期里最不可压缩的部分。

---

## 8. 工期估算（1 名熟悉本仓库的开发者）

| 工作项 | 人日 |
| --- | --- |
| nb2 启动骨架、driver、配置桥接、依赖替换 | 1～2 |
| 事件/消息兼容层（Mapping、副本、overlay） | 2～3 |
| `Service` / `trigger` / `msghandler` 迁移（135 个入口语义） | 4～6 |
| `CommandSession` 兼容（22 个命令、argparse、perm） | 2～4 |
| Bot 兼容（`send`/`finish`/`silence`/`get_self_ids`/`config`/`loop`/`on_startup`/API 转发） | 2～3 |
| 调度（apscheduler）与 `broadcast` | 1～2 |
| `on_notice` / `on_request` | 1～2 |
| 插件加载、热重载、部署、文档 | 1～2 |
| 启用 4 模块回归（135 入口 / 13 定时 / 189 发送点） | 5～8 |
| 灰度与回滚 | 2～3 |
| **合计** | **21～35 人日（4～7 周）** |

- **最小可用（只跑通 priconne 文本+图片 1 条链路）**：5～8 人日。
- **启用集功能等价**：21～35 人日。
- **连 3 个外挂仓库全部 20 个模块**：再加 10～20 人日，总计 6～10 周。
- **nb2 原生重写（不用 shim）**：2～3 个月起，且业务代码全部要动。

作为对照：
- 换 NapCat/Lagrange：**0 行、1 天**。
- nb1 + 官方 QQ 适配层（现有设计，单进程）：**2～4 周，插件零改动**。
- 直接迁官方平台 + nb2：**7～11 周，且平台能力回退**（见 [adapter-qq 评估](nb2-adapter-qq-assessment.md)）。

---

## 9. 建议的下一步

### 9.1 先做 1～2 天 spike（不改主仓库）

1. 新建独立 venv（**不要动现有 `.venv`**），装 `nonebot2[fastapi]==2.5.0` +
   `nonebot-adapter-onebot==2.4.6`；
2. 起 NapCat，反向 WS 连 nb2；
3. 写一个最小兼容层：`on_prefix` + `bot.send(at_sender=True)` + `R.img` + `bot.finish`；
4. 跑通三条链路：
   - `priconne` 的文本指令（如 `查卡`，走图片）；
   - `pcr-query` 的 `查公会`（走 `bot.finish` + 定时任务）；
   - `kanna` 的 `合刀`（走最复杂的 73 个入口之一）。

### 9.2 验收标准

- 三条链路全过 → 说明兼容层方向可行，按 21～35 人日排期；
- 图片/`bot.finish`/定时任务任一失败 → 先补兼容层，不要进入插件适配；
- 记录所有"nb2 没有对应物"的调用，形成**兼容层清单**；
- spike 期间**不要**改 `hoshino/modules/` 下任何业务文件，确保改动可回滚。

### 9.3 决策建议

- **痛点只是登录/维护** → 换 NapCat/Lagrange，立刻结束，不迁 nb2。
- **痛点是 nb1 停更、想要 nb2 生态** → 走 B，但接受"兼容层要长期自维护"；
  新插件可以按 nb2 原生写，老插件继续走 shim。
- **目标是真·单进程** → 走现有的官方适配层设计（2～4 周），而不是"先换 nb2"；
  换 nb2 只会把 2～4 周变成 7～11 周。
- **不要**为了"单进程"去用 `nonebot-plugin-gocqhttp`：它仍是两个进程，
  且 go-cqhttp 已停更。

---

## 10. 参考

- NoneBot2 文档：<https://nonebot.dev/>
- NoneBot2 适配器列表：<https://nonebot.dev/docs/advanced/adapter>
- NoneBot2 官方说明（"不是某个平台或协议的具体实现"）：<https://pypi.org/project/nonebot2/>
- adapter-qq（平台直连型，单进程）：<https://github.com/nonebot/adapter-qq>
- 本文配套的 adapter-qq 路线评估：[nb2-adapter-qq-assessment.md](nb2-adapter-qq-assessment.md)
- adapter-onebot（外部实现型）：<https://github.com/nonebot/adapter-onebot>
- NoneBot2 2.5.0（PyPI）：<https://pypi.org/project/nonebot2/>
- nonebot-adapter-onebot 2.4.6：<https://pypi.org/project/nonebot-adapter-onebot/>
- nonebot-plugin-apscheduler：<https://pypi.org/project/nonebot-plugin-apscheduler/>
- nonebot-plugin-gocqhttp：<https://pypi.org/project/nonebot-plugin-gocqhttp/>
- adapter-onebot `Bot.send`（`at_sender`）：<https://github.com/nonebot/adapter-onebot/blob/master/nonebot/adapters/onebot/v11/bot.py>
- aiocqhttp（nb1 的 OneBot 客户端）：<https://github.com/nonebot/aiocqhttp>
- hoshino.nb2（另一个项目，非本仓库分支）：<https://github.com/AkiraXie/hoshino.nb2>
