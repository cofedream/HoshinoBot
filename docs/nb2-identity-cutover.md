# 身份切流手册（ticket 11：配置重键与超管采集）

> 适用：nb1 → nb2 切流。目标是把 `SUPERUSERS` / `BLACK_LIST` / `WHITE_LIST`
> 里的**真实 QQ 号**换成 **vuin**，并给采集不到的人留好**认领码**。
> 代码部分已就绪：`scripts/nb2/rekey_config.py`、`scripts/nb2/issue_claim_codes.py`、
> `hoshino/claim.py`（`/注册`）。**本手册里标了「人」的步骤必须由 coffee 执行**。

> **新增超管 / 黑名单用户不需要本文流程**：让对方发一条消息，从日志拿
> `openid=… vuin=…`，把那个 **vuin** 直接写进 `hoshino/config/__bot__.py` 的
> `SUPERUSERS` / `BLACK_LIST` 即可。本文只用于“**保留旧数据键**”：当某个人的
> 新 openid 必须锚定到某个**已有 vuin**（例如 kanna 旧数据以真实 QQ 为键）时才用
> pin 或认领码。本项目只有 coffee 自己属于这种情况，且已经 pin 好。

## ⚠️ agent 不能代做的部分

以下动作涉及生产账号、真实人员或线上配置，**agent 不执行、也不能假装已执行**：

| 步骤 | 为什么 agent 不能做 |
| --- | --- |
| 让超管在生产群各发一条消息 | 需要真人用自己的 QQ 在**生产群**发言，openid 才会落进 Gensokyo 库 |
| 从 `UserInfo` 昵称确认「谁是谁」 | 昵称 → 真人的判断只有维护者知道 |
| 用旧 bot 私聊发认领码 | 要登录旧 bot、私聊真实用户 |
| 决定每个人的目标 vuin | 业务决定（保留旧号还是换新号） |
| 把重键结果装进真实 `hoshino/config/__bot__.py` | 脚本按设计**拒绝**写这个路径；必须人工 review + 替换 |
| 停旧栈 / 起新栈 / 生产冒烟 | 切流操作（ticket 18） |

agent 能做的：跑脚本的 dry-run、读只读快照、跑沙箱测试、生成本手册与代码。
本手册里的 `.scratch/nb2-migration/identity/*.tsv` 由 coffee 写入（agent 不碰 `.scratch/`）。

## 0. 前置与备份（人）

1. 冻结窗口内先做备份：`git tag pre-nb2-cutover`；备份 `hoshino/config/`、
   `~/.hoshino/nb2-identity.sqlite3`（若已存在）、kanna 的 `data.db`、
   Gensokyo 的 `idmap-identity.db`。
2. 只读复制一份 Gensokyo 库快照，后续一律读快照：
   ```bash
   cp ~/Applications/Gensokyo/idmap-identity.db /tmp/idmap-snapshot.db
   ```
3. 确认身份库已由 ticket 10 导入（没有就先跑导入器）：
   ```bash
   /home/coffee/Projects/github/HoshinoBot/.venv-nb2/bin/python \
     scripts/nb2/import_idmap.py --db /tmp/idmap-snapshot.db \
     --target ~/.hoshino/nb2-identity.sqlite3 --dry-run
   ```

## 1. 采集超管（人）

配置里的 3 个编号（`<owner_qq>`、`<owner_hash_vuin>`、`<owner_test_vuin>`）可能是同一人的
不同编号。**请每位超管用真实 QQ 在生产群各发一条普通消息**（全量消息已开），
不要 @bot、不要私聊旧 bot——全量消息事件才会把 openid 写进 Gensokyo 库。

- 判断发成功：Gensokyo 日志出现该群的全量消息事件；或按下一步从 `UserInfo`
  里看到新昵称。
- 采集不到（人不在、群没开全量消息）：直接记下来，走第 4 步认领码。

## 2. 从 `UserInfo` 对人（人）

用只读快照打印 `UserInfo`（`<rawID>:<userID>` → `{"nickname": ...}`）：

```bash
/home/coffee/Projects/github/HoshinoBot/.venv-nb2/bin/python - <<'PY'
import json
from hoshino.identity.bbolt import read_buckets

data = open('/tmp/idmap-snapshot.db', 'rb').read()
for key, value in read_buckets(data).get('UserInfo', {}).items():
    print(key.decode('utf-8', 'replace'), value.decode('utf-8', 'replace'))
PY
```

把昵称对到真人，并**决定每个人的目标 vuin**：

- 想保留旧身份（kanna 里的 `account.user_id` 等数据）：目标 = 他原来用的编号；
- 新号/无历史数据：目标 = 该 openid 的算法值（`IdentityStore` 会算）；
- 黑名单 `<blacklist_qq>`（真实 QQ，不在当前 idmap）：等该用户发言后按同样流程 pin；
  实在采不到就**临时从 `BLACK_LIST` 移除**并在切流后补认领码。

把结论写成 `overrides.tsv`（**coffee 写，agent 不碰**）：
`.scratch/nb2-migration/identity/overrides.tsv`，两列：
`<32 位 hex openid>\t<目标 vuin>`，`#` 开头为注释。模板见同目录的
真实 `overrides.tsv` 由人填写、**不入库**（已写进
`.gitignore`）。

## 3. 写 override（人执行命令）

对 `overrides.tsv` 的每一行执行一次（可重复、幂等）：

```bash
/home/coffee/Projects/github/HoshinoBot/.venv-nb2/bin/python \
  scripts/nb2/import_idmap.py --db /tmp/idmap-snapshot.db \
  --target ~/.hoshino/nb2-identity.sqlite3 \
  --override <openid>=<目标vuin> --apply
```

注意：

- `--override` 对**快照里没有的 openid 也生效**（直接写 override 表），所以补采的
  人不必先出现在 `ids` bucket 里；
- 同一个人只能有一个目标 vuin；出现 `IdentityConflictError` 先停下来查，不要
  反复重试；
- 全部写完后再跑一次 `--dry-run`，确认 `override` 条数 = 采集人数。

## 4. 给采集不到的人发认领码（人）

先确认目标 vuin **还没有身份**（发码脚本会自动拒绝已有身份的目标）。
一般就是配置里那个旧编号（如 `<owner_test_vuin>`）：

```bash
/home/coffee/Projects/github/HoshinoBot/.venv-nb2/bin/python \
  scripts/nb2/issue_claim_codes.py \
  --db ~/.hoshino/nb2-identity.sqlite3 \
  --ttl-days 7 --out /tmp/claim-codes.tsv <owner_test_vuin> <blacklist_qq>
```

- 输出每个 `vuin → 认领码`（形如 `ABCD-EFGH-JKLM`），默认 **7 天**有效；
- 用**旧 bot 私聊**把对应码发给对应的人（人做），并告知：切流后在新 bot 私聊
  发 `/注册 <码>`；**认领前不要先用新 bot 聊天**（先用会占用一个临时算法身份，
  认领后旧数据不会自动合并）；
- 如果冻结窗口超过 7 天，重新发码或加大 `--ttl-days`。

## 5. 配置重键（脚本干跑，人 review / 安装）

先复制真实配置为**副本**（人；脚本只读源文件）：

```bash
cp hoshino/config/__bot__.py /tmp/__bot__.py
```

干跑，逐行核对判类与行号：

```bash
/home/coffee/Projects/github/HoshinoBot/.venv-nb2/bin/python \
  scripts/nb2/rekey_config.py \
  --source /tmp/__bot__.py --db ~/.hoshino/nb2-identity.sqlite3 \
  --map <owner_hash_vuin>=<owner_qq> \
  --dry-run
```

判类含义：

| 输出 | 含义 | 动作 |
| --- | --- | --- |
| `保留（已是 vuin）` | 身份库里已有该 vuin（导入或 pin） | 不用改 |
| `保留（已发认领码，等用户 /注册）` | 目标 vuin 有未使用、未过期的码 | 不用改 |
| `→ N（映射）` | 真实 QQ 或作废旧值，被 `--map` 换成 vuin | 会改写 |
| `无法映射` | 不在身份库、没有映射、也没有认领码 | **先解决**：采集/pin、发码，或加 `--map` |

`<owner_hash_vuin>` 是 `BEEF001D…` 的算法值；该 openid 已被 pin 到 `<owner_qq>`，所以
它必然显示「无法映射」，用 `--map <owner_hash_vuin>=<owner_qq>` 消掉。其他作废旧值同理。

注意：把真实 QQ 映射到**它自己**（`--map <blacklist_qq>=<blacklist_qq>`）只有在它已经
pin 成 vuin 后才成立；身份库里没有这个 vuin 时，重键仍判「无法映射」并拒绝写
文件——避免把真实 QQ 原样留在配置里。

写副本：

```bash
/home/coffee/Projects/github/HoshinoBot/.venv-nb2/bin/python \
  scripts/nb2/rekey_config.py \
  --source /tmp/__bot__.py --db ~/.hoshino/nb2-identity.sqlite3 \
  --map <owner_hash_vuin>=<owner_qq> \
  --out /tmp/__bot__.rekeyed.py --apply

diff -u /tmp/__bot__.py /tmp/__bot__.rekeyed.py
```

`--apply` 在还有「无法映射」时**拒绝写文件**（退出码 1）。确认要保留原值继续，
才加 `--allow-unmapped`（会告警）。脚本按设计拒绝 `--out` 等于源文件或
`hoshino/config/__bot__.py`——**装进真实配置是人的步骤**。

人工安装前检查：

- [ ] diff 只有三个键的容器行变化，`PORT` / `MODULES_ON` / 注释都在；
- [ ] 每个数字都有来源注释（哪条 pin、哪条采集、哪个认领码）；
- [ ] 人工把 `/tmp/__bot__.rekeyed.py` 合进 `hoshino/config/__bot__.py`；
- [ ] 再跑一次 `--dry-run --source hoshino/config/__bot__.py`，结果应为
      **0 个无法映射、0 个将改写**（`--source` 只读，安全）。

## 6. 切流后验证（人）

1. **身份/权限**：让配置里的每位超管私聊新 bot 发：
   ```
   /ls -f
   ```
   - 超管：收到「共 N 个好友」+「好友列表不可用」的降级提示（说明
     `SUPERUSERS` 里的 vuin 命中）；
   - 非超管：**没有任何回复**（`sucmd` 的权限包装直接 return）。
   日志里应能看到 `openid → vuin`，且 vuin 就是配置里的值。
2. **认领码演练**（生产）：
   - 让一位没采集到的用户私聊发 `/注册 <码>`；
   - 期望回复「认领成功：你的账号已绑定到 <vuin>。」；
   - 再让他发 `/ls -f`：如果他就在 `SUPERUSERS` 里，应收到超管回复；
   - 再用同一张码：应回复「这个认领码已经被使用过了。」；
   - 沙箱预演（agent 可跑）：
     ```bash
     /home/coffee/Projects/github/HoshinoBot/.venv-nb2/bin/python -m pytest \
       tests/test_claim.py -q
     ```
3. **`self_id`**：确认 `.env` 的 `HOSHINO_SELF_ID=4011264549`，与新 bot 日志
   `bot connected: self_id=...` 一致；kanna 的 `monitor_registry.bot_id` 必须等于
   该值（ticket 12/18 负责完整校验）。
4. **冻结窗口内**：先不要宣布成功，按 ticket 18 的 24 小时观察执行。

## 7. 失败处置

| 现象 | 处置 |
| --- | --- |
| `/ls -f` 超管无回复 | 查 `config.SUPERUSERS` 是否就是日志里的 vuin；查 `hoshino/config/__bot__.py` 是否真被替换 |
| `/注册` 回「认领码无效/已用/过期」 | 分别是对应原因；过期就重新发码（第 4 步） |
| `/注册` 回「功能未启用」 | 检查 `HOSHINO_CLAIM_DISABLED` 是否被设成 1 |
| `/注册` 回「还没有发放任何认领码」 | `claim_codes` 表为空：先跑第 4 步 |
| `/注册` 回「已经有身份了」 | 该 openid 已被导入/pin/认领过，不能用码改号；走 override 修正 |
| 认领时回「身份已被其他账号占用」 | 目标 vuin 已属于别人：停手，人工核对 override 与配置 |
| 重键后仍有真实 QQ | 回第 5 步看「无法映射」名单，补采集/发码/`--map` |

## 8. 验收对照（ticket 11）

- [ ] `__bot__.py` 里每个数字都是 vuin（除注释；`<owner_qq>` 是 pin 目标，本身就是 vuin）
      —— 用第 5 步的 `--dry-run` 复核：0 个无法映射、0 个将改写；
- [ ] 配置里的超管在沙箱或生产验证权限通过 —— 第 6 步 `/ls -f`；
- [ ] 认领码流程完整演练一次（发码 → 输码 → 权限生效）—— 第 6 步；
- [ ] `self_id` 校验：生产 `4011264549`，与 kanna `monitor_registry.bot_id` 一致；
- [ ] 采集结果写入 `.scratch/nb2-migration/identity/overrides.tsv`（coffee 写，真实数据不入库）。

## 附：代码侧事实（供 review）

- 认领码表：`claim_codes(code, target_vuin, created_at, expires_at, used_at)`，
  默认 7 天，一次核销；只对 **VOID**（无 override 且来源 `algorithm`）的 openid 开放。
- `/注册` 在 `hoshino.init()` 末尾注册；认领成功后写 override 与
  `identities.source='claim'`，权限立即生效；失败原因分
  `invalid / used / expired / bound / taken`。
- 重键脚本用 `ast` 解析配置，**不执行**配置代码；身份库只读打开；只写 `--out`。
- 回归：`tests/test_claim.py`、`tests/test_issue_claim_codes_cli.py`、
  `tests/test_rekey_config.py`。
