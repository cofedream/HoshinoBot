# 05 — 消息模型与 CQ 编解码

Status: resolved
Type: task
Blocked by: 04
Estimate: 3 人日

## 问题

插件的 3 万行代码建立在 nb1 的 `Message` / `MessageSegment` 上：`MessageSegment.image()`、`ev.message.extract_plain_text()`、裸 CQ 码字符串、`R.img()`。nb2 的 `Message` 语义不同，必须提供同形模型。

## 做法

1. `hoshino/compat/message.py`：定义与 nb1 同形的 `Message`（list 子类）与 `MessageSegment`（text/image/at/reply/record/face），保留 `+`、`str()`、`extract_plain_text()`、`append`。
2. CQ 编解码：`CQ:image,file=…`、`CQ:at,qq=…`、`CQ:reply,id=…`，含 `&` `[` `]` `,` 转义往返。
3. 与 adapter-qq 的互转：入站段 → 模型；出站模型 → adapter 段（图片走 `file_image`，at 走 `mention_user`）。
4. `hoshino/R.py`：`R.img()` 支持 `file` / `http` / `base64` 三种 `RES_PROTOCOL`，路径与现在一致。

## 验收

- [ ] 单测：CQ 字符串 → Message → CQ 字符串往返（含转义字符）
- [ ] 单测：`extract_plain_text()` 对文本+图片+at 混合消息的结果与 nb1 一致
- [ ] `R.img()` 三种协议各产出一条可用消息
- [ ] 用 03 的测试向量验证入站转换
- [ ] 不 import `nonebot`（nb1）任何符号

## 备注

图片 URL 的 `rkey` 会过期，入站图片必须即时处理，不能缓存 URL。

## Comments

### 2026-12-01 结果

- 实现分支 `impl/05-message-model` @ `03c7dab`，合并 commit `48b2ae0`
- `pytest -q` → 33 passed（新增 22）
- 覆盖：CQ 往返/转义、`extract_plain_text`、`+`/`append`、三种 `R.img` 协议、03 的 6 条入站向量、出站转换
- 偏差：
  - base64 协议编码原始字节而非 PIL 重编码（nb2 venv 暂无 Pillow，待模块票补齐）
  - 入站 `mention_user` 暂转 `CQ:at,qq=<openid>`，vuin 映射由 06 负责
  - 出站 `at`/`reply` 是原样透传，vuin→openid 与 message_id 替换由 07 负责
- `.scratch` 内保留 spike 原始 openid，源码与测试无真实 ID
