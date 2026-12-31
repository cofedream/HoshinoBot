# HoshinoBot
[![License](https://img.shields.io/github/license/cofedream/HoshinoBot)](LICENSE)
![Python Version](https://img.shields.io/badge/python-3.10-blue)
![NoneBot Version](https://img.shields.io/badge/nonebot-2.5.0-blue)

[![试用/赞助群](https://img.shields.io/badge/试用/赞助-Hoshinoのお茶会-brightgreen)](https://jq.qq.com/?_wv=1027&k=eYGgrL4A)
[![开发交流群](https://img.shields.io/badge/开发交流-Hoshinoの4番灵装-brightgreen)](https://jq.qq.com/?_wv=1027&k=6zyqKSqT)
[![防炸群备胎](https://img.shields.io/badge/开发交流-Hoshinoの5番灵装-brightgreen)](https://jq.qq.com/?_wv=1027&k=WYcls71E)
[![Telegram](https://img.shields.io/badge/Telegram-后花园国际部-blue)](https://t.me/+u2Sv4sS-8CEwZjc1)

A QQ-bot for Princess Connect Re:Dive based on [NoneBot2](https://nonebot.dev/)

<details>
  <summary>开发历史</summary>

- 2019.09.20 HoshinoBot诞生
- ... (待补充)
- 2020年8月2日0点，CoolQ框架停止维护。HoshinoBot改用gocqhttp作为无头QQ客户端。
- 2026.12.02 迁移到 NoneBot2 + QQ 官方机器人，改为单进程直连；不再依赖 go-cqhttp 等无头客户端。

</details>


## 简介

**HoshinoBot:** 基于 [NoneBot2](https://nonebot.dev/) 的开源 QQ 群机器人，通过 QQ 官方机器人平台以单进程接入。


## 更新公告
- 2026.12.02: 迁移到 NoneBot2 + QQ 官方机器人；部署指南已按新架构重写。
- 2025.09.30: 勝利を信じて！
- 2025.05.08: **【喜报】** HoshinoBot现已更新[**超详细技术文档**](https://deepwiki.com/Ice9Coffee/HoshinoBot)（该文档对应上游 NoneBot 1 版本，不是本仓库）！配有7*24h客服在线解决您的任何疑问！直达链接：https://deepwiki.com/Ice9Coffee/HoshinoBot
- 2023.04: 支持Twitter API v2。使用前请按照[指引](https://github.com/Ice9Coffee/HoshinoBot/pull/271#issuecomment-1505584958)升级框架。由于Twitter API政策仍在频繁调整，不保证未来的可用性。感谢贡献者[@othinus001](https://github.com/othinus001)！

## 功能介绍

HoshinoBot 的功能开发以服务 [公主连结☆Re:Dive](http://priconne-redive.jp) 玩家为核心。

> 当前版本默认只启用 `botmanage`、`priconne` 等少数模块；哪些模块可用、哪些是扩展或未迁移，见部署指南的「模块状态」和「扩展模块」。

<details>
  <summary>主要功能</summary>

- **转蛋模拟**：单抽、十连、抽一井
- **竞技场解法查询**：支持按服务器过滤，支持反馈点赞点踩
- **竞技场结算提醒**
- **公会战管理**：详细说明见[此文档](hoshino/modules/pcrclanbattle/clanbattle/README.md)
- **Rank推荐表搬运**
- **常用网址速查**
- **官方推特转发**
- **官方四格推送**
- **角色别称转换**
- **切噜语编解码**：切噜～♪
- **竞技场余矿查询**

> 由于bot的功能会快速迭代开发，使用方式这里不进行具体的说明，请向bot发送"帮助"查看可用分类，再发送"帮助分类名"查看服务列表，发送"帮助服务名"查看单个服务的详细说明。会战管理功能的详细说明，请[点击这里](hoshino/modules/pcrclanbattle/clanbattle/README.md)

</details>

<details>
  <summary>通用功能</summary>

- **[蜜柑计划](http://mikanani.me)番剧更新订阅**
- **入群欢迎**&**退群提醒**
- **复读**
- **掷骰子**
- **精致睡眠套餐**
- **机器翻译**
- **反馈发送**：反馈内容将由bot私聊发送给维护组

</details>

此外，HoshinoBot 为 [艦隊これくしょん](http://www.dmm.com/netgame/feature/kancolle.html) 玩家开发了以下功能

<details>
  <summary>点击展开</summary>

- **官推转发**：「艦これ」開発/運営 & C2機関
- **时报**
- **演习时间提醒**
- **月度远征提醒**
- **舰娘信息查询**：`*晓改二`
- **装备信息查询**：`*震电改`
- **战果人事表查询**：`人事表191201`

> 艦これ相关功能由于个人精力实在有限，无法进行更多功能（如海图攻略）的开发/维护。
>
> 如果您有新的想法，欢迎联系我！即便您不会编程，您也可以在内容更新上帮到我们！

</details>

-------------

### 功能模块控制

HoshinoBot 的功能繁多，各群可根据自己的需要进行开关控制，群管理发送 `lssv` 即可查看功能模块的启用状态，使用以下命令进行控制：

```
启用 service-name
禁用 service-name
```


## 如何开始使用

QQ群[![试用/赞助群](https://img.shields.io/badge/试用/赞助-Hoshinoのお茶会-brightgreen)](https://jq.qq.com/?_wv=1027&k=eYGgrL4A)提供了我们部署的bot，提供Hoshino的原生服务。您可以在这里试用bot功能、赞助开发者，赞助者可邀请bot加入自己的群使用。

如果您具备基本的 Linux 与 Python 能力，并拥有一台服务器（轻量级即可），可以按[部署指南](#部署指南)自行部署；部署前需要先在 QQ 开放平台创建一个机器人应用（AppID / AppSecret）。


## 开源协议及免责声明

本项目遵守GPL-3.0协议开源，请在协议允许的条件及范围内使用本项目。本项目的开发者不会强制向您索要任何费用，同时也不会提供任何质保，一切因本项目引起的法律、利益纠纷由与本项目的开发者无关。
- 对于自行搭建、小范围私用的非营利性bot，若遇到任何部署、开发上的疑问，欢迎提交issue或加入[开发交流群](https://jq.qq.com/?_wv=1027&k=6zyqKSqT)（如炸群请加备用群[星乃の5番灵装](https://jq.qq.com/?_wv=1027&k=WYcls71E)）讨论，我们欢迎有礼貌、描述详尽的提问！
- 对于以营利为目的部署的bot，由部署者负责，与本项目的开发者无关，本项目的开发者及社区没有义务回答您部署时的任何疑问。
- 对于HoshinoBot插件的开发者，在您发布插件或利用插件营利时，请遵守GPL-3.0协议将插件代码开源。

最终解释权归HoshinoBot开发组所有。


## 部署指南

> 本指南面向**从零部署**：NoneBot2 + QQ 官方机器人，单进程，不需要 go-cqhttp / NapCat 之类的无头客户端，也不需要公网 IP（WebSocket 方式）。
> 旧版 NoneBot 1 + go-cqhttp 指南已删除；需要查阅时见迁移前最后一个 tag `pre-nb2-cutover`。

### 0. 准备

| 项 | 要求 |
| --- | --- |
| 系统 | Linux（推荐 Debian/Ubuntu）或 Windows 10/11 |
| Python | 3.10（与 `mise.toml`、`requirements.txt` 一致；3.11+ 未验证） |
| Git | 任意较新版本 |
| 账号 | 一个完成实名认证的 QQ 开放平台账号 |
| 应用 | 一个 QQ 机器人应用，拿到 AppID / AppSecret |

### 1. 申请并配置 QQ 官方机器人

1. 打开 [QQ 开放平台](https://q.qq.com/)，用已实名的 QQ 登录，创建机器人，记下 **AppID** 和 **AppSecret**。
2. 在「开发设置」里按控制台要求配置 **IP 白名单**（填这台服务器的出口 IP）；没有固定 IP 时先跳过，以控制台提示为准。
3. 事件订阅：至少需要群 @ 消息（`c2c_group_at_messages`）和群成员变更（`group_members`）；本指南只使用 **WebSocket** 方式，不需要填回调地址。
4. 开发期用**沙箱**：把测试群/私聊加到沙箱，群人数一般有上限；功能验收后再提交发布，发布通过后机器人才能加入正式群。
5. 群主侧（按需）：
   - 把机器人拉进群；
   - 要让它收到群内**全部消息**（复读、关键词类），在群设置里打开「机器人接收全部消息」（名称以平台为准）；
   - 要用预约/提醒等**主动消息**，在群设置里打开「允许机器人主动发消息」。

> 平台界面和权限会变，以上只是清单，具体以 [QQ 机器人官方文档](https://bot.q.qq.com/wiki/) 为准。

### 2. 拉代码、建虚拟环境、装依赖

```bash
git clone https://github.com/cofedream/HoshinoBot.git
cd HoshinoBot
python3.10 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Windows（PowerShell）：

```powershell
git clone https://github.com/cofedream/HoshinoBot.git
cd HoshinoBot
py -3.10 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

> 依赖版本已在 `requirements.txt` 中逐个钉死，请在 Python 3.10 下使用。
> 装依赖报错时先解决报错，不要带着一半依赖启动；下载慢可以换 PyPI 镜像。
> 没有 `python3.10` 命令时，换成你本机 Python 3.10 解释器的路径。

下文命令以 Linux 为例，Windows 按这张表替换：

| Linux | Windows |
| --- | --- |
| `.venv/bin/python` | `.venv\Scripts\python` |
| `cp a b` | `Copy-Item a b` |
| `chmod 600 .env` | 跳过 |
| `journalctl -u hoshinobot -f` | 任务计划程序 / NSSM 的日志 |

### 3. 配置 `.env`

```bash
cp .env.example .env
chmod 600 .env          # Windows 可跳过
```

编辑 `.env`：

```dotenv
DRIVER=~httpx+~websockets
QQ_BOTS='[{"id":"<APP_ID>","secret":"<APP_SECRET>","intent":{"c2c_group_at_messages":true,"group_members":true},"use_websocket":true}]'

# 可选：需要固定 bot 自身标识时才填，例如沿用旧数据里的 bot uin
# HOSHINO_SELF_ID=<BOT_UIN>

HOSHINO_IDMAP_DB=~/.hoshino/nb2-identity.sqlite3
```

- `QQ_BOTS` 的 `id` / `secret` 就是上一步的 AppID / AppSecret；**不要**把 `.env` 提交到 git 或发到群里。
- `HOSHINO_SELF_ID` 可以不填：不填时用平台上报的 AppID。只有当你要沿用旧数据（例如 kanna 的 `bot_id`）时才填成固定的 bot uin。
- `HOSHINO_IDMAP_DB` 是身份库路径，下一步会创建；启动时如果它没设置或文件不存在，进程会直接拒绝启动。

### 4. 初始化身份库

官方平台不给 QQ 号，只给每个用户/群一个 `openid`。HoshinoBot 会把 `openid` 映射成一个稳定的虚拟 QQ 号（**vuin**），配置、数据库和插件只看到 vuin。

首次部署建一个空库即可：

```bash
.venv/bin/python scripts/nb2/init_identity.py
```

预期输出类似：

```
已创建空身份库：/home/<you>/.hoshino/nb2-identity.sqlite3
```

脚本默认读 `.env` 里的 `HOSHINO_IDMAP_DB`（读不到就用 `~/.hoshino/nb2-identity.sqlite3`）；如果文件已存在，它会拒绝覆盖——迁移旧数据请改用 `scripts/nb2/import_idmap.py`。

> 空库不需要手动填任何数据：第一条消息到达时会自动分配 vuin，群也会在第一次收到群消息时进入群注册表。

超管可以用 `/me` 核对当前用户（群聊里还有群/频道）的 openid 与 vuin；普通成员执行 `/me` 只显示自己的用户 vuin，不显示 openid 与群/频道映射。身份映射是 openid 的确定性派生值，不做运行期改号，所以没有 Gensokyo 的 `/bind`；需要固定某个 openid 的 vuin（迁移、超管/黑名单、认领码）时按上面的导入/配置流程处理。

### 5. 复制并编辑实例配置

```bash
cp hoshino/config_example/*.py hoshino/config/
```

> 如果 `hoshino/config/__bot__.py` 已经存在（升级/重装），不要直接覆盖：先备份，再按需合并。

然后编辑 `hoshino/config/__bot__.py`：

- `SUPERUSERS`：先保留占位 `[10000]`，按第 7 步换成你的 vuin；**这里的数字都是 vuin，不是 QQ 号**。
- `BLACK_LIST` / `WHITE_LIST`：同样填 vuin。
- `MODULES_ON`：默认启用 `botmanage`、`dice`、`groupmaster`、`pcrclanbattle`、`priconne`。其中 `pcrclanbattle` 和 `groupmaster/anti_abuse.py` 在当前适配下会加载失败（见第 6 步），不影响其它功能；不需要会战管理就把 `pcrclanbattle` 注释掉。
- `RES_DIR`：默认 `./res/`，没有图片资源也能跑，只是图片类功能会降级。
- `DISABLED_SERVICES`：硬关闭的服务名集合（填 Service 名，见「服务列表 -a」）。与群内「启用/禁用」不同，这里列出的服务**不注册定时任务**、不响应消息、群管理员也无法启用，且不出现在帮助面板里；只有改这里并重启才能解开。默认空集合。
- `DEBUG`：生产环境保持 `False`。

> 不要移动/重命名整个 `config_example` 目录；`hoshino/config/__init__.py` 已经在仓库里，复制 `.py` 即可。

### 6. 启动

```bash
.venv/bin/python run.py
```

启动成功的标志：

- 日志出现 `nb2 initialized: driver=CombinedDriver`；
- 日志出现 `bot connected: self_id=...`，并且 nonebot 打印 WebSocket 已连接；
- 群里 @ 机器人发 `help` 有回复。

默认配置下还会看到几类**预期内**的 ERROR（不影响启动）：

- `pcrclanbattle`：`ModuleNotFoundError: matplotlib`（后续还会撞上 NoneBot 1 的 `nonebot.NoneBot` / `Context_T`）；
- `groupmaster/anti_abuse.py`：`ImportError: cannot import name '_check_calling_me_nickname'`；
- `priconne`：没有 `res/` 时会报「缺少图片资源」，装好资源包后消失，纯文字功能仍可用。

> 前两条是当前适配的已知缺口，不要靠补装 matplotlib 解决；不需要会战管理就把 `pcrclanbattle` 注释掉。

其它 ERROR（尤其是 `HOSHINO_IDMAP_DB`、`QQ_BOTS`、`InvalidURL` / `Unknown scheme for proxy`）要当成故障处理。

后台运行（Linux，systemd）：

```ini
# /etc/systemd/system/hoshinobot.service
[Unit]
Description=HoshinoBot (NoneBot2)
After=network-online.target

[Service]
Type=simple
User=<you>
WorkingDirectory=/home/<you>/HoshinoBot
ExecStart=/home/<you>/HoshinoBot/.venv/bin/python run.py
Restart=on-failure
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now hoshinobot
journalctl -u hoshinobot -f
```

Windows 可以用「任务计划程序」或 NSSM 把 `run.py` 注册成开机启动；不要直接关掉终端。

### 7. 设置第一位超管

1. 保持 `SUPERUSERS = [10000]` 启动，在群里 @ 机器人随便发一句话（私聊也可以，但要你先发起会话）。
2. 日志会出现类似：

   ```
   hoshino | openid=<你的 openid> vuin=<你的 vuin> event ...
   ```

3. 把 `hoshino/config/__bot__.py` 的 `SUPERUSERS` 改成这个 **vuin**，重启。
4. 在群里 @ 机器人发 `/ls -b`，返回 bot 数量就说明超管生效。

> 之后要加超管/黑名单，同样让对方发一条消息、从日志抄 vuin 填进去即可。不要把真实 QQ 号写进这些名单——这里只认 vuin。

### 8. 冒烟

在一到两个群里按顺序发：

| 命令 | 期望 |
| --- | --- |
| `@bot help` | 帮助菜单 |
| `@bot /ls -b` | bot 数量（超管） |
| `@bot 单抽` | 单抽结果（缺图片资源时只剩文字） |
| 私聊 `help` | 被动回复一条 |

同时检查日志：

- 出现 `openid=… vuin=…`：身份映射在工作；
- 同一条命令只执行一次：没有重复推送；
- 没有 `HOSHINO_IDMAP_DB` / `QQ_BOTS` / 代理相关 traceback。

没反应时按顺序查：是不是没 @；群有没有开「接收全部消息」；是否触发了被动回复配额（每条消息 5 次，管理员 50 次，60 分钟窗口）；日志里有没有事件。

### 9. 扩展模块：kanna / pcr-query / pcr-friends

这些模块不在本仓库里，需要单独 clone（或从本地 checkout 软链）到 `hoshino/modules/`：

```bash
cd hoshino/modules
git clone https://github.com/cofedream/kanna_connection_redive_2
git clone https://github.com/cofedream/pcr-query

# kanna 的前置（放着即可，不要写进 MODULES_ON）
git clone https://github.com/SonderXiaoming/multicq_send
git clone https://github.com/SonderXiaoming/convert2img
```

然后在 `hoshino/config/__bot__.py` 的 `MODULES_ON` 里加上：

```python
'kanna_connection_redive_2',
'pcr-query',
# pcr-friends 的账号解析、共享会话与好友协议来自 pcr-account（同一份发行版）
'pcr-account',
'pcr-friends',
```

- `pcr-query`：先复制 `config.json.example` 为 `config.json` 并填 `SESSDATA`，首次用超管发 `刷新公会总表`；它和 `pcrjjc2` 都注册 `查公会`，不要同时启用。
- `kanna`：需要绑定游戏账号后才能用出刀/合刀/BOX；`multicq_send`、`convert2img` 只作为依赖存在，不要加入 `MODULES_ON`。
- `autopcr`（自动清日常）：独立仓库软链到 `hoshino/modules/autopcr` 后加入 `MODULES_ON`。它会在 `AUTOPCR_SERVER_PORT`（默认 13200）自起 Web 服务提供登录/验证码/配置日常，依赖安装与环境变量见 `autopcr/README.md`。
- `pcr-friends`（游戏内好友）：独立仓库（`https://github.com/cofedream/pcr-friends`，尚无版本 tag）；从本地 checkout 软链到 `hoshino/modules/pcr-friends` 后加入 `MODULES_ON`。它只提供好友指令与输出（Service `好友`，bundle `pcr好友`，默认启用、可见），账号解析、共享登录会话与好友协议全部复用 `pcr-account`，所以还要把 `pcr-account` 插件壳软链到 `hoshino/modules/pcr-account` 并加入 `MODULES_ON`，bot 的 venv 里只装同一份 `pcr-account` 发行版。`pcr-account` 需 v0.3.4（含好友协议、`重登pcr`、维护识别与好友写操作空响应修复）；`pcr-friends/requirements.txt` 已固定该版本，本地开发仍可用 `pip install -e /path/to/pcr-account` 或 `PYTHONPATH` 覆盖。命令：`查好友`、`查好友申请`、`查已发申请`（查询）与 `加好友 <viewer_id>`、`同意好友 <viewer_id>`、`拒绝好友 <viewer_id>`、`取消申请 <viewer_id>`、`删好友 <viewer_id>`（写）；群聊和私聊都可用，只操作发送者本人的默认绑定账号，当前只支持 B服/渠道服。帮助由宿主自带的 `帮助pcr好友` / `帮助好友` 提供，不注册 `好友帮助`；共享会话被顶号时提示发送 `重登pcr`（pcr-account 的账号管理指令），不会自动强制重登。别名表与部署细则见 `pcr-friends/README.md`。
- 这几个模块会用到主动消息/私聊，群主侧要按第 1 步打开对应开关。

### 10. 官方平台限制（必读）

| 限制 | 影响 |
| --- | --- |
| 群里默认只收 @ 消息 | 不加 @ 的命令不会触发；需要全量消息时让群主在群设置里开启 |
| 私聊只能被动回复 | 用户先说话才能回；主动私聊基本不可用 |
| 被动回复配额 | 同一条消息最多回 5 次（bot 是管理员时 50 次），60 分钟窗口；长输出要分片 |
| 主动消息要逐群开关 | 预约/提醒/推送依赖群主开启，且受 qpm 与每日上限约束 |
| 没有历史消息、群文件、好友/群列表 | 依赖这些的旧功能不可用或降级 |
| 群注册表 | 广播/定时任务只对“已经发过消息、进过注册表”的群生效 |
| 撤回/禁言/踢人等管理 API 受限 | 部分群管功能会失效或只能操作 bot 自己发的消息 |

### 11. 模块状态

| 状态 | 模块 |
| --- | --- |
| 默认启用、有测试 | `botmanage`、`priconne`、`custom_qa`（自定义问答） |
| 默认启用、部分可用 | `dice`、`groupmaster`（`anti_abuse.py` 加载失败） |
| 默认启用、当前不可用 | `pcrclanbattle`（缺 matplotlib / NoneBot 1 API，加载失败，不影响启动） |
| 扩展（仓库外） | `kanna_connection_redive_2`、`pcr-query`、`pcr-friends`（按第 9 步安装）；`pcr-account`（账号管理 / 好友依赖，见第 9 步） |
| 未随当前启用集验证 | `kancolle`、`setu`、`translate`、`twitter`、`twitter-v2`、`mikan`、`hourcall`、`picfinder`、`deepchat`、`flac` 等 |

> 状态表按 `hoshino/modules/` 与测试覆盖整理；“未验证”不等于永久不可用，但默认不开，出了问题也不在部署指南的保证范围内。

### 12. 更进一步：资源与 key

本bot功能繁多，部分功能需要静态图片资源和带有认证的api key，恕不能公开。下面只列当前启用集相关的部分。

#### 静态图片资源

如果您希望看到更为精致的图片版结果，需要准备静态图片资源，其中包括：

- 公主连接官方四格漫画
- 公主连接每月rank推荐表
- 表情包杂图
- setu库
- [是谁呼叫舰队](http://fleet.diablohu.com/)舰娘&装备页面截图

等资源。自行收集可能较为困难，所以我们准备了一个较为精简的资源包以及下载脚本，可以满足公主连接相关功能的日常使用。如果需要，请加入QQ群 **Hoshino的后花园** 761100284，下载群文件中的`res.zip`，解压到仓库根目录的 `res/`。

> 资源包不是启动必需；没有它时图片类功能会报缺少资源或降级为纯文字。

角色头像缺失时，bot 会自动按优先级下载：默认先查 [bwiki](https://wiki.biligame.com/pcr)（国内网络更快），未收录或失败再回退 [干炸里脊资源站](https://redive.estertion.win/)。想调整顺序时，在 `hoshino/config/priconne.py` 里加（可选，不加即用默认值）：

```python
class chara:
    ICON_SOURCES = ("bilibili", "estertion")   # 也支持 "bwiki" 别名
```

批量补齐头像（默认同样走 bwiki，未收录的自动回退）：

```bash
.venv/bin/python scripts/download_all_chara_icons.py
```

#### pcrdfans授权key

竞技场查询功能的数据来自 [公主连结Re: Dive Fan Club - 硬核的竞技场数据分析站](https://pcrdfans.com/) ，查询需要授权key。您可以向pcrdfans的作者索要。（注：由于最近机器人搭建者较多，pcrdfans的作者最近常被打扰，我们**不建议**您因本项目而去联系他，推荐您前往网站[pcrdfans.com](https://pcrdfans.com)进行查询）

若您已有授权key，在文件`hoshino/config/priconne.py`中填写您的key：

```python
class arena:
    AUTH_KEY = "your_key"
```

#### 未随当前适配验证的模块（仅供参考）

<details>
<summary>mikan / hourcall / twitter</summary>

**蜜柑番剧 RSS Token**：注册 [蜜柑计划](https://mikanani.me/)，添加订阅后复制 RSS 里的 `token`，填到 `hoshino/config/mikan.py` 的 `MIKAN_TOKEN`：

```python
MIKAN_TOKEN = "abcdfegABCFEFG+123=="
```

`token` 里可能有 URL 转义：`%2b` 换成 `+`、`%2f` 换成 `/`、`%3d` 换成 `=`。启用 `mikan` 模块后，推送依赖群主开启主动消息。

**时报文本**：在 `hoshino/config/hourcall.py` 填文本，`HOUR_CALLS_ON` 决定日替顺序；`hourcall` 默认关闭，定时推送依赖主动消息。

**推特转发**：在 `hoshino/config/twitter.py` 填 key；`twitter` / `twitter-v2` 未随当前适配验证，可能因平台或 API 变化不可用。

</details>

## 友情链接

**公主连结 bilibili wiki**: https://wiki.biligame.com/pcr

**干炸里脊资源站**: https://redive.estertion.win/

**公主连结Re: Dive Fan Club - 硬核的竞技场数据分析站**: https://pcrdfans.com/

**yobot**: https://yobot.win/
