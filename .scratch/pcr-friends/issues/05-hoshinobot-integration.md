# 05 — HoshinoBot 接入与离线验收

Status: resolved
Type: task
Blocked by: 01, 02, 03, 04
Repo: HoshinoBot

## 交付什么

把 `pcr-friends` 以外部插件形态接入 HoshinoBot，并把 `pcr-account` 的新协议与 `重登pcr` 一起接入验证：完成本地安装/软链、`MODULES_ON` 配置、插件加载与离线测试；补齐 HoshinoBot README 的扩展模块说明。真实账号验证与发布留到工单 06。

## 验收标准

- [x] `pcr-friends` 仓库可被 `hoshino/modules/pcr-friends` 软链发现，按现有外部插件方式加入 `MODULES_ON`；不需要把插件代码复制进主仓。
- [x] 在可用的本地环境中安装包含工单 01/02 改动的 pcr-account（发布前可用 editable/PYTHONPATH），`pcr-friends` 能加载。
- [x] HoshinoBot 启动/加载测试显示 `pcr-friends` 的 `好友` Service 注册成功，`查好友`、`查好友申请`、`查已发申请` 及五条写命令的命令入口与预期一致；`pcr-account` 的账号管理注册 `重登pcr`。
- [x] 通过宿主帮助机制能看到 `帮助pcr好友` 分类与 `帮助好友` 服务说明；不存在 `好友帮助` 命令。
- [x] 离线测试通过：pcr-account 全量测试、pcr-friends 测试、HoshinoBot 相关加载/兼容测试（如仓库已有对应测试模式）。
- [x] HoshinoBot README 的扩展模块说明补充 `pcr-friends` 的安装、依赖与命令入口；不把未发布版本写成已发布状态。
- [x] 不进行真实登录、不执行真实写操作；不做版本号/ tag / push / PR / 依赖 pin 决定（由工单 06 与用户确认）。

## 备注

- 需要工单 01–04 的代码都已完成；本地验证可用 `PYTHONPATH` 或 editable 安装指向 pcr-account 与 pcr-friends 的新代码。
- 真实账号只读冒烟和最终发布不在本工单，见 [06](06-live-verification.md)。

## Comments

### 2026-12-29 合并完成

- 工单分支 `ticket/05-hoshinobot-integration`（`b909bd6`）已用 `git merge --no-ff` 合并到集成分支 `feat/pcr-friends`，无冲突；merge commit `5207797`（父提交 `64e4f2b`、`b909bd6`）。集成 worktree 合并后工作区干净。
- HoshinoBot 全量测试（带外部插件环境变量）：
  `HOSHINO_PCR_FRIENDS_ROOT=/home/coffee/Projects/github/_worktrees/pcr-friends/pcr-friends-integration HOSHINO_PCR_ACCOUNT_ROOT=/home/coffee/Projects/github/_worktrees/pcr-friends/pcr-account-integration .venv/bin/python -m pytest tests -q` → `372 passed, 28 skipped`（与实现报告一致，新增 3 条兼容用例全部通过）。
- HoshinoBot 不带环境变量：`369 passed, 31 skipped`，新增 3 条兼容用例默认 skip（`未设置 HOSHINO_PCR_FRIENDS_ROOT`），原测试不受影响。
- 关联离线测试复核：pcr-account `187 passed, 2 skipped, 31 subtests passed`；pcr-friends `63 passed`（两者均以 `PYTHONPATH` 指向本地未发布的 pcr-account 协议代码运行，未安装到 venv）。
- 关键交付：`tests/test_pcr_friends_compat.py` 在子进程里用临时目录构造 `hoshino/modules/pcr-friends`、`hoshino/modules/pcr-account` 软链布局，经生产加载路径（`plugin_loader` → `hoshino.modules` → `MODULES_ON`）验证：两个插件加载成功、失败列表为空、实际导入确为本地 checkout 的 pcr-account 且含全部 `friend_*` 协议方法；`好友` Service 注册（bundle `pcr好友`、默认启用、可见、`help_` 含查询/写命令与台服限制），`账号管理` Service 归属 bundle `pcr账号`；三条查询、五条写命令及别名的群聊触发器与私聊全局命令名一致、无重复；`重登pcr` 归属 `账号管理`；不存在 `好友帮助`；宿主 `帮助` 显示 `[帮助pcr好友]`，`帮助pcr好友`/`帮助好友` 能展示好友分类与服务说明，`帮助好友帮助` 只作为未知帮助项；非法目标（`加好友 abc`、`同意好友 123`、`删除好友 abc`、私聊 `加好友 abc`）被拒绝且不创建账号服务。测试禁网（`socket.connect`/`create_connection` 直接断言失败）、`HOME` 与账号数据目录指向临时目录，不登录、不写真实数据。
- README 扩展模块说明已补充 `pcr-friends`（独立仓库、**尚未发布**、软链 + `MODULES_ON`、依赖同一份 `pcr-account` 且其含好友协议与 `重登pcr` 的新版本同样**尚未发布**、发布前用 editable/PYTHONPATH、全部查询/写命令入口、群聊/私聊与默认账号限制、B服/渠道服限制、帮助入口与不注册 `好友帮助`、顶号提示 `重登pcr`），并在模块状态表标注为扩展；`.gitignore` 新增 `hoshino/modules/pcr-friends`，本地插件软链与 `hoshino/config/*` 均未提交。
- 范围核对：合并仅涉及 `.gitignore`、`README.md`、`tests/test_pcr_friends_compat.py` 三个文件；未改动 pcr-account / pcr-friends 仓库、用户 HoshinoBot 主检出的本地配置与软链；未 push、未打 tag、未改版本号。
- 遗留问题：无验收未满足项。真实账号只读冒烟与发布确认（含 `pending_list`/`request_list` 方向确认）按计划留待 [06](06-live-verification.md)。

### 2026-12-29 代码审查澄清

- README 第 9 节标题去掉超出工单 05 范围的 `autopcr`，恢复为“扩展模块：kanna / pcr-query / pcr-friends”；autopcr 的原有说明 bullet 保留不变。其余扩展说明与测试结论不变；工单状态保持 resolved。
