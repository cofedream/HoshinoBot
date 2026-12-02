# NoneBot2 迁移（nb2 + adapter-qq）

- **Status**: implemented on `feat/nb2-migration`（2026-12-01）；切流（§8）待人工执行
- **分支**: `feat/nb2-migration`（原地改造）
- **负责人**: coffee
- **工期**: 39.5 人日（1 人约 8 周；评估区间 28～45）
- **前置**: 本 spec 与 `docs/nb2-idmap-gensokyo.md` 是唯一执行依据；评估文档只作背景。

## 0. 一句话

把 **nb1 + aiocqhttp + Gensokyo 网关**改造成 **nb2 + adapter-qq + Hoshino 兼容层**的单进程机器人，
4 个启用模块在**能力回退**清单内行为等价，身份数据零迁移。

## 1. 目标（可验收）

1. **单进程**：`python run.py` 启动一个 bot 进程，进程内直连腾讯官方平台；不再需要 Gensokyo、NapCat 或任何外部 OneBot 客户端。
2. **模块等价**：`botmanage`、`priconne`、`pcr-query`、`kanna_connection_redive_2` 在 §6 能力回退清单之外行为与现在一致；插件代码目标 **0 改动**。`priconne` 于 2026-12-02 经用户确认**重新启用并保留**（kanna 的 `util/tools.py`、`jjckiller/get_img.py` 依赖 `priconne.chara`，`clanbattle/base.py` 依赖 `priconne._pcr_data`）。
3. **数据零迁移**：kanna `data.db`、`sldao`、`service_config`、pcr_query 的主键不变；openid 只在兼容层出现，配置与数据库只见 **vuin**。
4. **可回滚**：切流失败时 15 分钟内切回 `main 之前` + 旧 venv + Gensokyo。
5. **环境分离**：测试应用 `1905723448`（`QQ_IS_SANDBOX=true`）只用于 spike 与开发；切流使用生产应用 `1906062656`，`self_id=4011264549`。

## 2. 非目标

- 其余 13 个未启用模块（pcrjjc2、groupmaster、dice、setu、twitter…）——迁移后再评估。
- NapCat / Lagrange / 任何外部 OneBot 实现。
- 22 个命令全等价；只保证 §7 的 MVP 与模块验收命令集。
- Gensokyo 的 idmap 以外的能力（lotus、图床、webui）。
- 历史消息、合并转发、OCR、群文件。
- nb1/nb2 双栈并行；回滚靠切分支，不靠同时运行。

## 3. 决策

| # | 决策 | 记录 |
| --- | --- | --- |
| D1 | 目标架构 = nb2 + adapter-qq，单进程 | ADR-0002 |
| D2 | 无 nb1/nb2 双栈；回滚 = 切回 `main 之前` + 旧 venv | ADR-0002 |
| D3 | 身份 = 导入 Gensokyo idmap，vuin 为唯一主键 | ADR-0001 |
| D4 | 测试应用只用于 spike/开发；切流换生产应用 | 本 spec §8 |
| D5 | 一次**冻结窗口**，不双跑、不灰度 | 本 spec §8 |
| D6 | 兼容层保持 **OneBot 形状**，插件 0 改动优先 | ADR-0002 |
| D7 | 被动回复由兼容层记账（5/50 次、60 分钟） | 本 spec §5.5 |
| D8 | MVP = `查公会` / `合刀` / `帮助` 三条链路（priconne 已移出） | 本 spec §7 |
| D9 | 原地改造 + 独立 venv（nb1/nb2 不能共用 venv） | 本 spec §4 |
| D10 | 配置只允许 vuin；真实 QQ 号必须经**身份锚定**或认领码进入 | 本 spec §5.2 |

## 4. 目标架构

```
QQ 用户 ──→ 腾讯官方服务器 ──WSS──→ python run.py
                                       └─ nb2 driver
                                          ├─ nonebot-adapter-qq
                                          ├─ hoshino/compat/   ← 约 3000 行（实测 3132；票面 700–1000 低估）
                                          │   ├─ event_proxy    OneBot 形状事件 + 去重 + mention 归一化
                                          │   ├─ message        Message/MessageSegment/CQ 编解码
                                          │   ├─ bot_proxy      send/finish/API 映射 + 被动回复台账
                                          │   └─ session        CommandSession/argparse/permission
                                          └─ hoshino/modules/  ← 插件，0 改动
```

- 分支 `feat/nb2-migration` 原地重写 `run.py` 与 `hoshino/*`，新增 `hoshino/compat/`。
- 新 venv：`.venv-nb2`（`nonebot2[fastapi]` + `nonebot-adapter-qq` + 现有插件依赖），旧 `.venv` 保留给 `main 之前`。
- 配置：`.env`（adapter-qq + driver）+ `hoshino/config/*.py`（保留 nb1 形状，去掉 `nonebot.default_config`）。
- `self_id`：兼容层统一上报 `HOSHINO_SELF_ID`，生产 `4011264549`。
- 冒烟注意：worktree 里没有 `.env`，nb2 会退回默认 `~fastapi` 驱动（未安装）。离线冒烟必须带 `HOSHINO_DRIVER='~httpx+~websockets'`。

## 5. 身份与数据

### 5.1 idmap 导入（权威事实见 `docs/nb2-idmap-gensokyo.md`）

- 来源：`/home/coffee/Applications/Gensokyo/idmap-identity.db`（bbolt，只读快照）。
- `ids` 92 key = 46 正向 + 46 反向；正向里 **42 条真 openid**，4 条数字孤儿必须丢弃。
- 42 条中 41 条可由 md5 算法复现，1 条**锚定**为真实 QQ `<owner_qq>`（`BEEF001F…`）。
- 导入后正向数必须 = 42（含 1 条 pin）+ 切流前补采的新增数；每条可反查回 openid。
- 从 `config` 桶 `<vuin>:type` 建立**群注册表**种子（4 条 `group_private` 是 C2C 用户，其余导入时打印确认）。
- 新 openid 用同一算法分配（md5 → 数字 → 9→18 位 → 右补零 → `ParseInt`），冲突按反向表判据重试。
- **openid 是应用级作用域**：测试应用给出的 openid 不在生产 idmap 里（已实测），所以 spike 期所有身份都是临时的，导入的 42 条只在生产应用下生效。
- 测试 fixture：`scripts/nb2/fixtures/` 是 ticket 10 的 **Go 合成 bbolt 生成器**（产出 `tests/fixtures/idmap-synthetic.bolt`，用 bbolt 官方库校验页布局/inline bucket）；运行时不依赖 Go，生成器保留以便重生 fixture。

### 5.2 配置语义（只允许 vuin）

2026-12-02 收敛结果：**只有 coffee 一个超管**，`SUPERUSERS = [<owner_qq>]`，`BLACK_LIST = []`。

| 值 | 来源 | 处置 |
| --- | --- | --- |
| `<owner_qq>` | 真实 QQ；idmap 中 `BEEF001F…` 被**锚定**到它；kanna `account`/`sldao` 的数据以它为键 | **保留（pin）** |
| `<owner_hash_vuin>` | 同一 openid 的算法值（pin 前会得到） | 已从配置删除；kanna 数据中不存在 |
| `<owner_test_vuin>` | 测试应用 openid `BEEF001D…` 的算法值 | 已从配置删除；生产应用下不会出现 |
| `BLACK_LIST <blacklist_qq>` | 真实 QQ，kanna 数据中不存在 | 已清空 |

规则：配置只写 vuin；因为唯一的真实 QQ 已通过 idmap **身份锚定**，不需要采集、不需要认领码。

### 5.3 身份收敛（已完成）

- 单超管：`SUPERUSERS=[<owner_qq>]`，`BLACK_LIST=[]`。
- 验证：kanna `data.db` 中 `account.user_id` 与 `sldao.user_id` 只有 `<owner_qq>` 命中；`<owner_hash_vuin>`、`<owner_test_vuin>`、`<blacklist_qq>` 均不存在（2026-12-02 只读查询）。
- 认领码流程（`/注册`）仍然保留，作为将来新增超管/黑名单用户的兜底，本项目切流**不需要**执行采集或发码。

### 5.4 数据面清单

| 数据 | 位置 | 键 | 迁移动作 |
| --- | --- | --- | --- |
| kanna 主库（17 表） | `kanna_connection_redive_2/resource/data/data.db` | `account.user_id` / `sldao.user_id` / `group_id` 等 INTEGER | 不动 |
| `monitor_registry.bot_id` | kanna `util/monitor_registry.py` | int | 必须等于 `self_id` |
| pcr_query | `~/.hoshino/pcr_query/clan_index.db` | 无用户身份（clan 元数据） | 不动 |
| service_config | `~/.hoshino/service_config/` | 群/服务 | 当前为空，切流后重建 |

### 5.5 消息 ID 与被动回复台账

- 入站事件自带字符串 `message_id`（`ROBOT1.0_…`），兼容层映射为进程内 int 并反向缓存，TTL **6 分钟**。
- 出站时按 `(group, user)` 取最近一条真实 message_id，走**被动回复**；每次回复消耗该 msg_id 的配额（5 次，bot 管理员 50 次，60 分钟）。
- 配额耗尽或需主动推送时，检查群 `allow_proactive_msg`，再走主动消息（60/30 qpm，单群 1000/天）。

## 6. 能力回退（明确接受）

| 能力 | 迁移后 |
| --- | --- |
| 历史消息 `get_msg` | 不可用 |
| 合并转发 `send_group_forward_msg` | 不可用 |
| OCR `.ocr_image` | 不可用 |
| 群文件 `upload_group_file` | 不可用 |
| 退群 `set_group_leave` | 不可用（`quit` 作废） |
| 撤回事件 / 反撤回 | 无事件；撤回窗口 2 分钟 |
| 群列表 / 好友列表 | 无 API；靠群注册表与事件积累 |
| `ls -f`（好友） | 作废 |
| 主动消息 | 需群主开关；60/30 qpm；单群 1000/天。沙箱群实测可用，**生产群逐群复核** |
| 被动回复 | 5 次；bot 为管理员 50 次；60 分钟。沙箱实测连续 6 条成功（≥6），生产群复核 |
| 多图一条 | adapter 1.7.4 只取 `image[-1]`，必须拆条或 `concat_pic` |
| 文本+图片一条 | API 可发，平台是否保留文本待视觉确认；不确定就拆两条 |
| 文本 @ | `mention_user` 渲染不保证；`at_sender` 允许去掉 |
| 引用回复 `reference` | adapter 丢弃，消息只剩文本（spike 01） |
| 多 CQ 账号 `multicq_send` | 无意义 |
| priconne 抽卡/竞技场/官漫图片 | 无 `res.zip`（`gadget/`、`comic/` 缺失），图片类命令不可用；用户 2026-12-02 接受 |
| kanna 竞技场命令 | 需账号绑定；`竞技场一键规划` 依赖 `upload_group_file`（不可用）；未真机验证 |
| 一条消息多段 | 文本/图片必须拆分（一条消息只能一种 `msg_type`） |

## 7. 门禁与验收

- **G0（01–03）**：spike 结论落盘到 `.scratch/nb2-migration/spike/`，验证三件事：AT/full 是否**双推**、全量事件 @bot 首段是否 `mention_user` 且 `to_me=False`、一条消息是否只能一种 `msg_type`。任一与评估相反 → 先改 spec 再继续。**2026-12-01 已通过**：全量模式无双推、@ 首段确为 mention、出站多图只取 `image[-1]`、文本+图片可同条。
- **G1（04–09）**：沙箱群跑通 `帮助` / `查公会`，且**未改任何插件文件**；图片路径由 05 的离线测试覆盖。
- **G2（10–12）**：导入 42 条（含 1 条 pin）+ 补采增量，校验通过；kanna `data.db` 在 nb2 下可读且 `account.user_id` 命中 idmap。
- **G3（13–17）**：4 模块验收命令逐条通过，能力回退清单逐项确认。
- **G4（18）**：切流 checklist 全绿；**MVP = `查公会` / `合刀` / `帮助` × 2 个生产群**；24 小时无 P0。

全局 DoD：插件 0 改动（或每处改动有 ticket 记录）、无静默失败、日志含 `openid → vuin` 便于排查、回滚步骤演练过一遍。

## 8. 切流

**冻结窗口**：02:00–04:00，一次完成；执行人 coffee；checklist 由 ticket 18 产出（wizard 形式）。

**部署位置**：在**主 checkout** 上 `git checkout feat/nb2-migration` 部署。`hoshino/modules/kanna_connection_redive_2`、`hoshino/modules/pcr-query` 是未跟踪软链，`hoshino/modules/convert2img`、`hoshino/modules/multicq_send` 是未跟踪目录（kanna 依赖）——从干净 worktree 部署会让 kanna 加载失败。

1. 公告；确认配置里的超管已发过言、override 表已定稿。
2. `git tag pre-nb2-cutover`；备份 `hoshino/config/`、`data.db`、`idmap-identity.db`。
3. 停 Gensokyo 与旧 Hoshino（两者是同一套栈：Gensokyo 反向 WS 连 `127.0.0.1:61028`）。
4. 快照 `idmap-identity.db`，运行导入器（先 `--dry-run` 校验，再 apply）。
5. `.env` 换生产应用 `1906062656`，设 `HOSHINO_SELF_ID=4011264549`。
6. 起 nb2；5 分钟内确认 WS 已连、收到首条事件。
7. 冒烟三条链路 × 2 群。
8. 发公告，进入 24 小时观察；旧栈保持可启动至 D+3。

**回滚触发（任一命中即回滚）**：导入校验 ≠ 42 + 补采数；启动 5 分钟未连上；冒烟任一链路失败且 10 分钟内无法修复；出现重复执行（双推未去重）。
**回滚步骤**：停 nb2 → `git checkout main~1` → 起 Gensokyo + 旧 Hoshino → 恢复备份。

## 9. 未决事实与风险

| # | 未决 | 由谁解决 |
| --- | --- | --- |
| 1 | AT 与全量是否对同一 message_id 双推 | **已解决**：全量模式下未观察到，只收 `GROUP_MESSAGE_CREATE`；去重保留给未开全量的群（spike 01） |
| 2 | `group_id` 到底是什么（adapter 必填，官方文档只有 group_openid） | **已解决**：与 `group_openid` 同值（spike 01） |
| 3 | 文本 @ 的渲染与 `at_sender` 降级 | spike 02 |
| 4 | `member_role` 是否总有值 | **已解决**：`owner` 有值；仍需在普通成员上复核（spike 01） |
| 5 | 第 6 / 第 51 条回复的真实行为 | spike 02 |
| 6 | 测试应用与生产应用的内邀权限差异 | 切流前确认 |
| 7 | kanna WebUI 端口与 `on_startup` 时序 | ticket 17 |
| 8 | adapter-qq 版本锁定（评估基于 1.7.4） | **已解决**：`.venv-nb2` 实测 1.7.4（ticket 04） |
| 9 | kanna 依赖的 `multicq_send` / `convert2img` 未入库 | 部署必须保留主 checkout 的未跟踪目录（§8） |
| 10 | `NO_PROXY` 含 `[::1]` 会让 httpx 抛 `InvalidURL` | 本机实测；ticket 18 在 run.py 启动时清洗 |

## 10. 工单索引

| # | 工单 | 阶段 | 人日 | 依赖 |
| --- | --- | --- | --- | --- |
| 01 | spike：抓原始 payload | 门禁 | 1 | — |
| 02 | spike：发送形态与配额 | 门禁 | 1.5 | — |
| 03 | spike：归一化最小验证 | 门禁 | 1 | 01 |
| 04 | nb2 骨架与配置桥 | 兼容层 | 2 | 01–03 |
| 05 | 消息模型与 CQ 编解码 | 兼容层 | 3 | 04 |
| 06 | 事件代理与 OneBot 形状 | 兼容层 | 3 | 05, 03 |
| 07 | Bot 代理与被动回复台账 | 兼容层 | 4 | 06 |
| 08 | Service 与触发器链 | 兼容层 | 3 | 07, 09 |
| 09 | CommandSession / argparse / 权限 | 兼容层 | 3 | 07 |
| 10 | idmap 导入器与身份映射表 | 身份 | 2 | 04 |
| 11 | 配置重键与超管采集 | 身份 | 1.5 | 10 |
| 12 | 数据面核对 | 身份 | 1.5 | 10 |
| 13 | botmanage 模块兼容 | 模块 | 2 | 07–09 |
| 14 | priconne 模块兼容（2026-12-02 重新启用） | 模块 | 2 | 07–09, 13 |
| 15 | pcr-query 模块兼容 | 模块 | 1 | 07, 08, 13 |
| 16 | kanna 命令与 SQL 兼容 | 模块 | 4 | 07–09, 12, 13 |
| 17 | kanna 启动序列与 WebUI | 模块 | 2 | 16 |
| 18 | 切流、冒烟与回滚 | 切流 | 2 | 12–17 |
| 19 | `on_command.args_parser` 与多轮会话 | 兼容层 | 2 | 09 |

合计 41.5 人日（新增 19 号票后）。编号连续，`Blocked by` 以文件内为准。

## 11. 参考

- 2026-12-02 沙箱整栈验证：`帮助` / `查公会` / `合刀` 在测试应用真机通过；期间修复 `.env` 未进 `os.environ` 与 adapter 事件缺 `self_id` 两个 bug。
- `docs/nb2-idmap-gensokyo.md` — 身份映射权威事实（42/4/1、算法、TTL、去重与归一化）
- `docs/nb2-adapter-qq-assessment.md` — adapter-qq 能力矩阵与 P0/P1
- `docs/nonebot2-migration-assessment.md` — nb1→nb2 框架差异与文件级清单
- `docs/qqbot-migration-assessment.md`、`docs/qq-official-adapter-design.md` — 官方平台与替代路线
- `docs/adr/0001-reuse-gensokyo-idmap.md`、`docs/adr/0002-nonebot2-adapter-qq-single-process.md`
- `GLOSSARY.md` — 术语（vuin、身份锚定、全量消息、被动回复…）
