# 模块热重载可行性调研

> **环境提示（2026-12-02）**：本文调研于 NoneBot 1.8 + aiocqhttp + Quart；迁移到
> NoneBot2 后未复核，文中的路径、API 与配置可能已失效。

> 结论先行：**技术上可行，已经在本仓库用原型跑通**。但不能直接用 nonebot 自带的
> `reload_plugin`，需要补一层 Hoshino 自己的注册表清理；并且必须接受"部分模块只能整进程重启"
> 的边界。如果目标只是"加插件后别让我手动敲重启"，**自动重启**是成本最低、零正确性风险的方案；
> 如果目标是"连 1 秒中断都不要"，则走下面的进程内热重载。

调研日期：2026-11-27
环境：Python 3.10.22 / nonebot 1.8.0 / aiocqhttp 1.4.4 / Quart 0.20 / APScheduler 3.11.3

---

## 1. 现状：框架手里已经有什么

| 能力 | 位置 | 实际情况 |
| --- | --- | --- |
| 模块加载 | `hoshino/__init__.py:66-69` | 遍历 `MODULES_ON`，对每个目录调 `nonebot.load_plugins(dir, 'hoshino.modules.<name>')`，**逐文件**注册成 Plugin |
| 单文件重载 | `nonebot/plugin.py:270` `reload_plugin()` | 先 `remove_plugin`（退订命令/NLP/notice/request），再删 `sys.modules` 里同前缀的模块，再 `import_module` |
| 卸载插件 | `nonebot/plugin.py:75` `remove_plugin()` | 只清 nonebot 自己的注册表，清不到 Hoshino 的 Service/trigger |
| 自动重启 | `run.py:20` `use_reloader=False` | 被显式关掉；即使打开，Quart 的 reloader（`quart/app.py:873`）也只监视**启动时已 import 的文件**，新增文件不触发，且动作是 `restart()` 整进程 exec（`quart/utils.py:139`），不是热重载 |
| 1.9.x 增强 | [changelog](https://v1.nonebot.dev/changelog.html) | 1.9.0 起 `remove_plugin` 会一并清理 `message_preprocessor`，新增 `unload_plugin`、`on_plugin`；1.9.1 新增 `fast` 参数，并把 sys.modules 清理改成模块边界判断。**本仓库锁的是 1.8.0** |

所以：框架的"模块级重载"骨架是有的，但它假设插件的全部注册行为都发生在 nonebot 的注册表里。
Hoshino 恰好不是——它有一整套自己的全局注册表。

---

## 2. 为什么 `nonebot.plugin.reload_plugin` 直接用会坏

Hoshino 的模块在 import 时做的事远不止 `on_command`：

- `Service.__init__` 往 `_loaded_services` / `_service_bundle` 里登记，并**断言服务名唯一**
  （`hoshino/service.py:23-24, 128`）；
- `sv.on_prefix/on_suffix/on_keyword/on_rex` 往 `trigger.prefix.trie` / `suffix.trie` /
  `keyword.allkw` / `rex.allrex` 里塞 `ServiceFunc`（`hoshino/trigger.py:164-169`）；
- `sv.on_message` 直接往 aiocqhttp 的 `bot._bus` 订阅（`hoshino/service.py:197`）；
- `sv.scheduled_job` 往 `nonebot.scheduler` 加 APScheduler job（`hoshino/service.py:341`）；
- 少数模块 `@bot.on_startup`（`hoshino/modules/twitter/stream/__init__.py:16`）；
- 极少数模块注册 `message_preprocessor`。

`reload_plugin` 一个都清不掉。实测（见第 3 节）：直接调用会先被
`Service name "xxx" already exist!` 断言打断，`reload_plugin` 返回 `None`；而此时它**已经**
把 Plugin 从 `_plugins` 里删掉、把 `sys.modules` 清了，模块进入"插件表里没了、旧 service 和
trigger 还活着"的半死状态。

另外几个细节：

1. **`importlib.reload` 也不是替代品**。它复用同一个模块对象，不会清掉模块命名空间里旧的名字；
   其他模块 `from x import y` 拿到的仍是旧对象；`Service` 的断言同样会被触发。
   对"模块里有注册副作用"的场景，删掉模块再 import 比 `reload` 干净。

2. **粒度不对**。Hoshino 的模块是"目录 + 多个 .py"，`load_plugins` 是逐文件注册 Plugin 的；
   而文件之间有 import 依赖（如 `priconne/games/avatar_guess.py:12` 依赖 `priconne.chara`）。
   只重载一个文件，另一个文件里的 `from ... import chara` 仍指向旧对象。必须**按目录整体**卸载。
3. **1.8.0 的 sys.modules 清理是裸 `startswith(module_path)`**（`nonebot/plugin.py:276`），
   模块名互为前缀时会误杀（重载 `hoshino.modules.foo` 会连 `hoshino.modules.foo_extra` 一起删）。
   1.9.1 已改成模块边界判断（`n == path or n.startswith(path + '.')`），自己实现时应照抄这个判断。
4. **`remove_command` 不清理 `_patterns`**（只有 aliases 会被清）。如果模块用
   `on_command(..., patterns=...)`，重载时会因为 `re.compile` 的缓存返回同一个 Pattern 对象，
   新 pattern 被 "already exists" 跳过，旧 pattern 继续派发到已卸载的旧 Command。
   本仓库目前没有 `patterns=` 用法，属于"以后别踩"的坑。

---

## 3. 实测原型：按目录卸载 + 重载

原型脚本：`/tmp/hot_reload_probe/probe.py`（跑完即删的探针模块，不在仓库里）。
构造了一个最小模块目录，包含 Service、prefix/keyword/rex/command、scheduled_job、
message_preprocessor、on_startup、on_message，另有一个外部模块持有它的 `sv` 引用。

### 3.1 卸载步骤（8 步，均已验证）

```python
def unload_dir(prefix):                       # prefix = 'hoshino.modules.<name>'
    # 1. nonebot: commands / nlp / notice-request handlers
    for path in list(PluginManager._plugins):
        if path == prefix or path.startswith(prefix + '.'):
            PluginManager.remove_plugin(path)
    # 2. Hoshino trigger 表（注意：列表清空后要删 key，
    #    否则 PrefixTrigger 仍会吃掉消息前缀却不 yield 任何 handler）
    purge_trie(trigger.prefix.trie); purge_trie(trigger.suffix.trie)
    purge_dict_list(trigger.keyword.allkw); purge_dict_list(trigger.rex.allrex)
    # 3. Service 注册表 + bundle
    for name, sv in list(_loaded_services.items()):
        if owned(sv._module, prefix):
            del _loaded_services[name]
            _service_bundle[bundle].remove(sv)
    # 4. APScheduler job（按 wrapper 的 __module__ 匹配；@wraps 会复制 __module__）
    for job in nonebot.scheduler.get_jobs():
        if owned(job.func.__module__, prefix):
            nonebot.scheduler.remove_job(job.id)
    # 5. message_preprocessor
    # 6. aiocqhttp bot._bus（Service.on_message / @bot.on_message）
    # 7. Quart before_serving（@bot.on_startup）
    # 8. sys.modules：删 prefix 及 prefix + '.' 开头的所有子模块
```

唯一需要改动的现有代码：让 `Service` 记住自己定义在哪个模块——

```python
# hoshino/service.py, Service.__init__ 第一行
self._module = sys._getframe(1).f_globals.get('__name__', '')
```

（`ServiceFunc.func.__module__` 因为 `@wraps` 也会指向源模块，但 Service 可能没有任何
handler，所以必须单独记。）

### 3.2 结果

修改磁盘上的模块（prefix: `probe-a`→`probe-b`，keyword/command 改名并新增一个 keyword），
然后执行 `unload_dir + load_plugins`：

| 指标 | 重载前 (v1) | 直接 reload_plugin | 卸载后 | 重载后 (v2) | 再连续重载 ×2 |
| --- | --- | --- | --- | --- | --- |
| services | hotprobe, hotprobe-ext | 不变 | 仅 ext | hotprobe, hotprobe-ext | 同左 |
| plugins | 3 | **2（core 丢失）** | 1 | 3 | 3 |
| prefix | probe-a | probe-a（旧值） | — | probe-b | probe-b |
| keyword | probekw | probekw（旧值） | — | probe-new, probekw2 | 同左 |
| commands | probe-cmd | probe-cmd（旧值） | — | probe-cmd2 | probe-cmd2 |
| scheduler jobs | 1 | 1 | 0 | 1 | 1 |
| message_preprocessors | 2 | 2 | 1 | 2 | 2 |
| before_serving | 3 | 3 | 2 | 3 | 3 |
| bot._bus 订阅 | 4 | 4 | 3 | 4 | 4 |

12 项断言全过，连续重载结果幂等。结论：**目录级卸载 + 重新 load_plugins 是可行的**，
不会残留重复 handler、重复 job、重复 service。

### 3.3 加载耗时（实测）

| 模块 | 文件数 | import 耗时 |
| --- | --- | --- |
| hourcall | 1 | 2.7 ms |
| botmanage | 11 | 2.2 ms |
| dice | 1 | 13.5 ms |
| mikan | 1 | 35.6 ms |
| priconne | 22 | 59.3 ms |
| groupmaster | 13 | 118.2 ms |
| translate | 1 | 197.2 ms |

重载 = 卸载 + 重新 import，量级基本相同；`pcr-query`（63 文件）和
`kanna_connection_redive_2`（56 文件，含 DB）会更久。重载是同步执行的，期间事件循环被占用，
bot 不处理消息——这是"热"重载的固有代价，100ms 级可接受，秒级就会有感知。

---

## 4. 先例：上游其实拒绝过热重载

- HoshinoBot issue [#87 "Service层重做"](https://github.com/Ice9Coffee/HoshinoBot/issues/87#issuecomment-637791166)：
  有人提出 "Service管理和 reload 热更新"，维护者 Ice9Coffee 的回复是
  "reload 热更新感觉会有很多坑，有不少功能内部是有状态的……个人觉得 bot 也无热更新需要
  （毕竟重启一下也就几秒钟）"，并主张**只做配置热更新**（卡池、boss 血量等写进 config.json）。
  这和本次调研的结论一致：**代码热重载不是不可能，而是收益/风险比不划算**。
- 现成的 nonebot v1 第三方方案
  [`ffreemt/nonebot-plugins-watch`](https://github.com/ffreemt/nonebot-plugins-watch)
  就是 watchgod + `plugin.reload_plugin()`，同样**不处理** Hoshino 的 trigger/Service 注册表，
  拿过来也跑不起来。
- `nonepkg/plugin-manager`（PyPI `nonebot-plugin-manager`）只支持 NoneBot 2，不适用。

---

## 5. 推荐架构：三层，按风险递进

### L1 自动重启（先做这个）

一个后台 watch 任务（轮询 mtime 或 `watchdog`）盯 `hoshino/modules/**` 与
`hoshino/config/**`，变更去抖 1s 后：

- 发一条通知给 SUPERUSER；
- `os.execv(sys.executable, [sys.executable, *sys.argv])`，或 `SIGTERM` 交给 systemd/pm2 拉起。

特点：**零正确性风险**，新增/删除/改动任何文件都能生效；代价是 1–3 秒中断，OneBot 反向 WS
会自动重连（go-cqhttp 侧有重试）。它解决"不想手动重启"，但不解决"不想有任何中断"。
Quart 自带的 reloader 不能替代它：只盯已 import 的文件，新增插件不触发。

### L2 新增模块热加载（真正实现"加插件不重启"）

新增模块没有旧状态要清，是最安全的场景：

1. 用户把目录放进 `hoshino/modules/<name>/`，并在 `hoshino/config/__bot__.py` 的
   `MODULES_ON` 里加一行；
2. watcher 检测到目录或 `__bot__.py` 变化；
3. 用 `runpy.run_path('hoshino/config/__bot__.py')` **只读取**新的 `MODULES_ON`
   （不 reload 活的 config 模块，避免污染），与当前已加载集合求差；
4. 新增项：`importlib.import_module('hoshino.config.' + name)`（补上启动时漏掉的配置加载），
   再 `load_plugins(...)`；
5. 删除项：`unload_dir(prefix)`；
6. 全程不重启。

注意 `load_plugins` 会跳过以 `_` 开头的文件，所以"只有 `__init__.py` 的包"不会被加载——
这是 Hoshino 已有的坑，热加载器应保持一致或顺手修掉。

watcher 的忽略规则：`__pycache__`、`*.pyc`、`.git`、`.agents`（`pcr-query` 仓库里内嵌了
worktree）、`res/`、`log/`、编辑器临时文件；只对 `hoshino/modules/**/*.py` 和
`hoshino/config/*.py` 反应。三个模块目录是软链接（`kanna_connection_redive_2`、`pcrjjc2`、
`pcr-query`），轮询要用 `Path.stat()` 跟随链接，`os.walk` 默认不跟。

### L3 已有模块热重载（best-effort，建议只在 DEBUG 下开）

在 L2 基础上加：

- 目录内容变化 → `unload_dir` + `load_plugins`；
- 失败（import 异常、断言、半注册）→ 记录日志、通知 SUPERUSER，并**回退到 L1 整进程重启**；
- denylist 内的模块直接走 L1（见第 7 节）；
- 提供超管命令：`hotreload <name>` / `hotload <name>` / `hotunload <name>`（私聊，
  `force_private=True`），便于线上救火；
- 可选：把运行时启用的模块持久化到 `~/.hoshino/hot_modules.json`，启动时与 `MODULES_ON` 合并。

### 可选：升级到 nonebot 1.9.1 值不值？

1.9.1 能白送这些东西：`unload_plugin()`、`remove_plugin` 顺带清理 message_preprocessor、
sys.modules 的模块边界判断、`fast` 参数、`on_plugin` 生命周期回调。但**它替代不了 `unload_dir`**：

- `on_plugin` 只能在**插件模块内部**注册，在 `hoshino/__init__.py` 里注册会直接
  `RuntimeError`，所以 Hoshino 装不了"全局卸载钩子"，还是得自己扫注册表；
- `_patterns` 在 1.9.1 里依然不清理；
- `fast=True` 会保留同一个模块对象、**不重新读代码**，对"改代码热重载"没有意义。

权限方面：1.9.0 把 int 权限换成了 `PermissionPolicy_T`，但保留了 `GROUP_ADMIN` / `GROUP` /
`EVERYBODY` 这些名字（变成可调用的 legacy 常量）。本仓库只把它们当装饰器参数用
（`translate.py`、`botmanage/service_manage.py`），不做 `int()`/位运算，理论上源码兼容；
但 `hoshino/msghandler.py` 在插件外注册 `message_preprocessor`，1.9.0 起会告警。

结论：**为了热重载单独升级 1.8.0 → 1.9.1 不划算**。真要做，建议作为独立的技术债任务，
连同权限/命令行为一起回归；L1/L2/L3 都不依赖升级。

### 不要做的事

- 不要试图"每个模块一个进程"来做隔离：Hoshino 的 `Service`/`trigger`/`broadcast`/`priv`
  都是进程内全局对象，改成多进程等于重写框架。
- 不要在没有 denylist 的情况下默认开启自动热重载：下面这些模块重载后行为是不对的。

---

## 6. 无法通用解决的边界（必须写进文档）

1. **跨目录旧引用**。实测：`_hotprobe_ext` 里 `from ...core import sv`，重载 `_hotprobe` 后
   `ext.IMPORTED is core.sv` 为 `False`——外部模块永远拿着旧对象。目录级 purge 只能保证
   同目录内一致。本仓库真实存在的跨目录依赖是
   **`kanna_connection_redive_2` → `priconne.{chara,_pcr_data}`**（`util/tools.py:7`、
   `webui/api.py:17-18` 等十余处），而 `kanna` 和 `priconne` 在当前配置里都是启用的。
   单独重载 `priconne` 后，`kanna` 仍用旧模块和旧 `_pcr_data`，会出现"两份角色数据/两套类"
   的分裂状态，且旧对象无法回收。结论：**凡是有别的模块 import 它的模块，不要单独热重载**，
   要么两个一起按依赖顺序重载，要么走 L1 重启。
2. **import/启动期后台任务**。`twitter` 的 stream daemon（`twitter/stream/__init__.py:22-23`）
   在 `on_startup` 里 `create_task`，重载时旧任务不停、新任务不会启动（启动钩子已经跑过了），
   结果是旧 service 继续推、新 service 永远不工作。`kanna` 的 uvicorn 线程
   （`webui/api.py:2436-2450`）同理。
3. **内存态**。`pcrclanbattle` 的进行中会战、`pcrjjc2` 的登录态、`kanna` 的任务池，
   重载等于丢状态；这些模块应直接走重启。
4. **类身份**。重载后新旧 `Roster`/`Chara`/`Service` 是不同类，`isinstance`、`pickle`、
   `except SomeException` 都可能失效。
5. **资源泄漏**。模块级 `aiohttp`/`httpx` client、sqlite 连接、文件句柄不会因为重载而关闭；
   反复重载内存只涨不降（旧模块被旧闭包/旧任务引用，GC 收不掉）。
6. **失败的原子性**。`load_plugins` 内部 `try/except` 只记日志，import 到一半时已经注册的
   command/trigger 不会回滚。所以失败路径必须整进程重启，不能"再试一次"。
7. **配置热更新是另一件事**。`hoshino/config/<name>.py` 改了，只有 `from hoshino.config import X`
   的模块会拿旧值；`MODULES_ON` 之外的配置项建议仍走重启。
8. **进行中的会话**。`CommandSession`（`session.get()` 暂停态）和 `broadcast` 循环可能引用旧函数。

---

## 7. 模块分级建议

| 等级 | 模块 | 原因 |
| --- | --- | --- |
| ✅ 可热重载 | dice, hourcall, mikan, translate, setu, convert2img, deepchat, botmanage, picfinder, groupmaster, kancolle | 基本无内存态，无 import 期任务 |
| ⚠️ 视情况 | priconne（15 个 service，会重读 `_pcr_data`/`Roster`）、pcr-query（会重建公会索引缓存） | 能跑通，但重载成本高、状态会重建 |
| ❌ 只重启 | twitter, twitter-v2, kanna_connection_redive_2, pcrjjc2, pcrclanbattle | 启动期任务/线程、登录态、进行中会战状态 |

注意：`priconne` 标注"视情况"还有个额外条件——它被 `kanna_connection_redive_2` 依赖，
两者同时启用时单独重载 `priconne` 会产生跨目录旧引用（见第 6 节第 1 条）。

（`multicq_send` 是只有 `__init__.py` 的包，即使写进 `MODULES_ON`，`load_plugins` 也不会加载它，
与热重载无关，但值得顺手确认它是否还在用。）

---

## 8. 工作量估算

| 项 | 规模 | 估时 |
| --- | --- | --- |
| L1 自动重启（watcher + execv/信号 + 通知） | ~80–120 行 | 0.5–1 天 |
| L2 新增模块热加载（MODULES_ON diff + 配置加载 + 命令） | ~150–200 行 | 1–2 天 |
| L3 目录级热重载（8 步清理 + denylist + 失败回退 + 命令） | ~250–350 行 | 2–4 天（含逐模块回归） |
| `Service._module` 一行改动 | 1 行 | — |
| 可选：升级 nonebot 1.8.0 → 1.9.1 | 需回归权限/命令行为 | 单独评估 |

---

## 9. 建议的落地顺序

1. **先上 L1**。它 100% 解决"加插件要手动重启"，且不引入任何正确性风险。对绝大多数部署足够。
2. **再做 L2**。这是"加插件零中断"的最小闭环，风险低（新模块无旧状态）。
3. **L3 作为 DEBUG 模式的开发者特性**，默认关闭，denylist 默认拦住 5 个状态型模块，
   失败一律回退 L1。线上不开 L3 也不会损失什么。

如果只能选一个：选 L1。如果一定要"零中断新增插件"：L2 就够，不需要 L3 的全量重载。

---

## 附录：复现原型

- 脚本：`/tmp/hot_reload_probe/probe.py`
- 运行：`cd /home/coffee/Projects/github/HoshinoBot && .venv/bin/python /tmp/hot_reload_probe/probe.py`
- 输出：`/tmp/hot_reload_probe/out3.log`（12 项断言全 PASS）
- 脚本会在 `hoshino/modules/_hotprobe*` 下生成临时模块，运行结束不会自动删除；
  复现前请确认这两个目录不存在，复现后手动删除。

---

## 参考来源

- nonebot v1 changelog（1.9.0 / 1.9.1 变更）：<https://v1.nonebot.dev/changelog.html>
- nonebot v1.9.1 `plugin.py`：<https://raw.githubusercontent.com/nonebot/nonebot/v1.9.1/nonebot/plugin.py>
- nonebot v1.9.1 `command/__init__.py`（`remove_command` 不清理 `_patterns`）：<https://raw.githubusercontent.com/nonebot/nonebot/v1.9.1/nonebot/command/__init__.py>
- nonebot v1.9.1 `permission.py`（legacy 权限常量）：<https://raw.githubusercontent.com/nonebot/nonebot/v1.9.1/nonebot/permission.py>
- HoshinoBot issue #87（维护者对热更新的态度）：<https://github.com/Ice9Coffee/HoshinoBot/issues/87#issuecomment-637791166>
- nonebot v1 第三方 watch 插件（只调 `reload_plugin`）：<https://github.com/ffreemt/nonebot-plugins-watch>
- 本仓库内：`hoshino/__init__.py`、`hoshino/service.py`、`hoshino/trigger.py`、`hoshino/msghandler.py`、`run.py`
- 本机安装：`nonebot/plugin.py`（1.8.0）、`quart/app.py`、`quart/utils.py`、`apscheduler/schedulers/base.py`
