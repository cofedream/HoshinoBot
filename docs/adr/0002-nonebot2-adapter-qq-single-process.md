# 用 nb2 + adapter-qq 单进程替换 nb1 + OneBot 网关

> **状态（2026-12-02）**：切流已完成，`main` 已经是 nb2；回滚点是迁移前最后一个 tag
> `pre-nb2-cutover`，不是 `main` + 旧 venv。

目标是**单进程**连 QQ。OneBot 适配器只是协议客户端，仍需 NapCat/Lagrange 登录；官方
`nonebot-adapter-qq` 是唯一能在进程内直连平台的方案，代价是**能力回退**（无历史消息、无群文件、
反撤回失效、被动回复 5/50 次等）。因此目标态定为 nb2 + `nonebot-adapter-qq` + Hoshino 兼容层，
**不做 nb1/nb2 双栈**：回滚靠切回 `main` + 旧 venv，而不是长期并行两套基座。

## Considered Options

- **NapCat/Lagrange + adapter-onebot**：0 行代码改动、1 天可完成，但仍是两进程，不满足目标。
- **nb1 + 进程内官方适配层**：2～4 周、插件零改动，但停在停更的 nb1 上。
- **nb2 + adapter-qq + 兼容层**（选中）：7～11 周，换来可长期维护的基座与真正的单进程。

## Consequences

- 兼容层保持 **OneBot 形状**，启用集插件目标 0 改动；代价是 shim 要长期跟 adapter 演进。
- 被动回复配额与主动消息开关成为设计约束，必须由兼容层记账。
- 需要官方应用的内邀权限；权限拿不到时，群管理类功能按不可用处理。
