# kanna 命令与 SQL 兼容（ticket 16）

> 范围：kanna 命令链、SQL 身份键、`message_preprocessor`、5/50 长输出、群文件/退群降级。
> 不含启动序列与 WebUI（ticket 17）。kanna 源码 **零改动**。

## 结论

- kanna 在 nb2 兼容层下可离线加载并注册全部命令/触发器；
  `plugin_loader.load_modules({'kanna_connection_redive_2'})` 的 `failed` 为空
  （测试内为两个未 vendored 的兄弟模块注入桩，见“缺口”）。
- 命令矩阵中 MVP 相关命令（`绑定账号`、`合刀`、`预约`、`挂树`、`查树`、`成员`、
  `出刀监控` 命令链）全部跑通；需要游戏登录/网络的部分用 monkeypatch 桩。
- `account.user_id` / `NoticeCache.user_id` / `group_id` 全部是 **idmap 的 int vuin**；
  临时库读写、真实 `data.db` 只读（SHA-256 前后一致）。
- `message_preprocessor` 对同一条消息只执行一次（08 分发去重 + 06 adapter 双推去重）。
- 长名单/刀表按 07 台账分片：5 档只发 5 条并 WARN 丢弃余下，50 档全部分片发完。
- 群文件命令给用户可见“不可用”提示后中断，不崩、不谎报“已上传”。

## 复现

```bash
# kanna 是外部仓库；worktree 里建软链（不要提交）
ln -s /home/coffee/Projects/github/kanna_connection_redive_2 \
      hoshino/modules/kanna_connection_redive_2

/home/coffee/Projects/github/HoshinoBot/.venv/bin/python -m pytest \
    tests/test_kanna_core.py -q
```

测试用合成 openid（形状真实、内容假），全部在子进程里跑；不联网、不写真实
`resource/data/data.db`、不写真实 `resource/data/monitors.json`。

## 命令矩阵

| 票据命令 | kanna 实际入口 | 状态 | 说明 |
| --- | --- | --- | --- |
| 绑定 | `绑定账号` / `B绑定账号` / `渠绑定账号` / `台绑定账号` / `绑定账号帮助` | 可用（降级依赖登录） | `CommandSession`；测试打桩 `get_access_key` / `query` / `check_client`，验证绑定结果落库与提示。生产需真实 B 站/渠道服/台服凭据 |
| 查刀 | **无此命令** | — | 本提交的 kanna 没有 `查刀`；对应能力是 `状态` / `今日出刀` / `查树`。`今日出刀` 走图片（`image_draw`） |
| 合刀 | `合刀` | 可用 | 纯本地计算，1/2/3 参数三种形态；参数错误回帮助文案 |
| 预约 | `预约 N [周目] [留言]` / `预约表` / `取消预约` / `清空预约` | 可用 | `on_rex`；写 `NoticeCache`（临时库） |
| 挂树 | `(上\|挂)树 N` / `下树` / `查树` | 可用 | 写/删 `NoticeCache`；`查树` 展示昵称走 `util/member.py` 缓存→接口→fallback |
| 查树 | `查树` | 可用 | 长名单按 07 台账分片（见下） |
| 成员 | `成员管理帮助` / `绑定本群公会` / `账号权限变更` / `退出公会` | 可用 | `绑定本群公会` 调 `bot.get_group_info`（07 已实现）；其余为 DB 操作 |
| 监控 | `出刀监控` / `取消出刀监控` / `状态` | 降级 | 命令链、选号、DB 可用；真实登录/轮询留给 ticket 17。测试对 `query` / `ClanBattle.init` / `pool.add_task` 打桩 |
| 群文件 | `导出原始box` / `会战一键规划` / `竞技场一键规划` / `导出图书馆` | 不可用 | `bot.call_action(action='upload_group_file')` → 用户可见提示 + `FinishedException` 中断；不再发“文件已上传” |
| 退群 | kanna 无 `quit` / 退群 | — | `退出公会` 是**游戏公会**退会（删 `ClanBattleMember`），不调用 `set_group_leave`；QQ 退群仍由 ticket 13 的 `bot_api` 降级 |

`@on_command` 在生产实例配置 `COMMAND_START = {'', '/'}`（`config_example/__bot__.py`）
下同时匹配裸命令与 `/命令`（QQ 机器人菜单只发 `/` 开头的指令）；测试显式设置同一配置，
避免用 `/绑定账号` 掩盖差异。

## 证据

### 加载与注册

- `LOAD_RESULT.loaded == ['kanna_connection_redive_2']`，`failed == []`。
- `CommandSession` 命令：`绑定账号`、`B绑定账号`、`渠绑定账号`、`台绑定账号`、
  `查看绑定账号`、`解绑账号`、`切换默认账号`（+ 别名）。
- Service 触发器：`合刀`、`查树`、`成员管理帮助`、`出刀监控`、`状态`、`预约表`
  进 prefix trie；`预约`、`(上|挂)树` 进 rex。
- kanna 的 `message_preprocessor` 已注册（`get_preprocessors()` 计数 ≥1）。

### SQL / 身份键（临时库）

测试用真实的 ticket 10 `IdentityStore`（临时文件）把合成 openid 映射成 vuin，
再经 `from_adapter_event` 出门：

- `ev.user_id == user_vuin`、`ev.group_id == group_vuin`，两者 `isinstance(..., int)`；
  `int(ev.user_id) == ev.user_id`、`int(ev.group_id) == ev.group_id`。
- `查看绑定账号` 用同一个 `user_vuin` 命中 `account.user_id`，回复含账号昵称。
- `预约 2 3 留言` 写入 `NoticeCache`：`row.user_id == user_vuin`、
  `row.group_id == group_vuin`，且 `type(...) is int`（不是 str/bytes）。
- `store.vuin_to_openid(user_vuin) == USER_OPENID`、
  `store.vuin_to_openid(group_vuin) == GROUP_OPENID`，与 idmap 一致。
- `pcr_sqla` 被重定向到 `sqlite+aiosqlite:///<tmp>/data.db`；测试前后真实
  `resource/data/data.db` 的 SHA-256 相同。

### `message_preprocessor` 去重

- 同一条 `CQEvent` 连续 dispatch 两次：第二次被 08 的 `EventDeduper` 丢弃，
  返回 `False`；`remember_member_name` 只调用一次。
- 06 的 adapter 层：同一原始 `message_id` 的 AT/全量事件第二次
  `from_adapter_event` 返回 `None`，只产出一个 `CQEvent`。
- 三条不同消息（含非命令闲聊）→ preprocessor 调用 3 次，说明全量消息都会进，
  但每条恰好一次。

### 长输出 / 5/50 台账

`查树` 预置 200 个不同成员、名字很长（每行 ~80 字），经 07 的 `BotProxy`：

| 群档 | 分片数 | 实际发出 | 成员数 | 结果 |
| --- | ---: | ---: | ---: | --- |
| 普通群（5） | 16 | 5 | < 200 | 第 6 片起 WARN “被动回复配额已用尽…丢弃消息”，不抛异常 |
| bot 管理员（50） | 16 | 16 | 200 | 全部分片发完，一个成员不少 |

每个分片的纯文本 ≤ 1500 字（`DEFAULT_MAX_TEXT_CHARS`），不会撞单条上限；
分片按换行切，不把成员行切碎。

### 群文件 / 退群

- `导出原始box`：临时目录里确实生成了 `box_<vuin>.json`（证明命令链走到
  `call_action`），随后用户收到含“不可用”的群消息；没有 `upload_group_file`
  进入 adapter，也没有“已上传”假成功。
- 直接 `await bot.call_action(action='upload_group_file', ...)` 抛
  `FinishedException`；adapter 调用列表里没有该 action。
- `await bot.set_group_leave(group_id=...)` 抛兼容层 `CQHttpError`，
  adapter 调用列表里没有 `set_group_leave`（ticket 13 行为保持）。

## kanna 源码 / 部署缺口（未改，只列）

1. **两个兄弟模块没有 vendor 进本仓库**：kanna 无条件 import
   `hoshino.modules.multicq_send`（`util/tools.py`、`client/bilbili_login.py`）与
   `hoshino.modules.convert2img.convert2img`（`clanbattle/base.py`）。本 worktree
   没有这两个模块，生产 `plugin_loader` 会逐个记失败，kanna 只剩
   `basedata/errorclass/setting/member` 能加载。测试内用 `sys.modules` 桩绕过。
   需要 17/18 决定：vendor 最小兼容实现（`multicq_send` 在单 bot 下直接转
   `send_group_msg`/`send_private_msg`；`convert2img` 可先只提供
   `grid2imgb64`），或部署时软链原 HoshinoBot 的同名模块。
2. **`resource/data/temp/` 不存在**：`导出原始box`、一键规划、`导出图书馆` 会先
   `open(..., 'w')` 写临时文件，目录缺失时在 `call_action` 之前就抛
   `FileNotFoundError`，用户看不到“不可用”提示。部署需预建该目录（或 17 的
   startup 统一建），并注意 kanna 把临时文件写在自身仓库目录下（只读部署需改
   `FilePath.data` 指向可写目录；那属于 kanna 改动，须另立 ticket）。
3. **`查刀` 不存在**：ticket 里的命令清单与实际注册名不一致；本 ticket 按
   `状态` / `今日出刀` / `查树` 验收，未新增命令。
4. **`get_group_member_info` 冷缓存突发**：kanna `util/member.py` 会永久缓存
   事件昵称与接口结果，但冷启动时一个 200 人 `查树` 会连续打 200 次接口，
   超过 30 QPM 后接口失败会 fallback 为“未知”（不崩，但名字缺失）。07 的
   `BotProxy` 没有对 `get_group_member_info` 做限流；本 ticket 未改兼容层。
   建议 17/18 评估预热或令牌桶。
5. **启动序列（ticket 17 已完成）**：实测只有 **6 个** 真实 `on_startup`
   （`jjckiller/query_jjc.py` 的钩子因模块未被 import 而不注册），顺序、失败处理、
   幂等、`monitor_registry.bot_id == self_id` 与 WebUI 已移除的结论见
   `docs/nb2-kanna-startup.md`。
6. **代理环境**：本机 `no_proxy` 含 `[::1]`，httpx 1.x 在 import 时抛
   `InvalidURL`（kanna `client/apiclient.py` 构造 `httpx.AsyncClient`）。测试
   子进程剥离代理变量；生产 `.env`/shell 不应带这种 `no_proxy` 值。
