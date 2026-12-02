# 14 — priconne 模块兼容

Status: resolved
Type: task
Blocked by: 07, 08, 09, 13
Estimate: 2 人日

## 问题

priconne 有 22 个 py、约 38 个入口、8 个定时任务、5 处 broadcast；大量图片、`at_sender`、以及“文本+图片”单条发送。它是 MVP 三条链路的主战场。

## 做法

1. 命令清单：`查卡`、`查jjc`、`来一井`、`十连`、`抽卡`、`新闻`、`官漫` 等逐条跑。
2. 图片：`R.img()` + `RES_PROTOCOL=file` 在本机路径下能否上传；失败则改 `http`（需要 RES_URL 可达）或 base64。
3. “文本+图片”按 02 的结论拆分；`at_sender` 按 07 的策略降级。
4. 8 个定时任务：逐个在沙箱观察一次；broadcast 走 08 的闸门。
5. 新闻/官漫这类外部抓取与平台无关，只验发送路径。

## 验收

- [ ] 命令清单表：命令 / 可用 / 图片 / 降级
- [ ] `查卡` 在沙箱返回正确的图与文本
- [ ] 定时任务全部注册成功，至少一个真实触发
- [ ] 广播受限时有日志、不崩
- [ ] 不改 priconne 任何文件（若有改动，单独立 ticket）

## 备注

`查卡` 是 G1 的门禁命令；本 ticket 与 15 共同构成 MVP 前半段。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/14-priconne` @ `efeb168`，合并 commit `089df85`
- `pytest -q` → 252 passed + 1 xfailed（新增 9）
- 覆盖：十连/来一井/单抽/查看卡池/一个顶俩/官漫/新闻/jjc 等；文本+图片同条、多图拆条、`R.img` file/http、8 个定时任务注册与真实触发、broadcast 闸门
- 缺口：`priconne.arena` 因 `@handler.args_parser` 缺失 import 失败 → 已立 ticket 19；`查卡`/`抽卡`/`查jjc` 不是该模块的真实命令名（实际为 `十连`/`单抽`/`来一井`/`jjc`）


## Comments

### 2026-12-02 移出迁移范围

用户确认 priconne 当前不需要（十连等功能不用），切流时从 `MODULES_ON` 去掉；本票代码与测试保留作历史，不再作为验收门禁。

### 2026-12-02 重新启用

用户确认保留 priconne（kanna 依赖其 chara/_pcr_data），切流 `MODULES_ON` 保持 4 个模块。已知资源缺口：`res/img/priconne/gadget/`、`comic/` 未安装，抽卡图/竞技场图标/官漫会失败，需补 `res.zip`。

2026-12-02：用户明确不获取 `res.zip`（需加群），priconne 的抽卡图/竞技场图标/官漫等图片类命令按“不可用”接受；`新闻` / `猜头像` / `猜角色` 等不依赖缺失资源的命令不受影响。
