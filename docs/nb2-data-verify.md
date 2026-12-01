# 数据面核对报告

> 身份映射库由 scripts/nb2/import_idmap.py 从 Gensokyo idmap 快照临时导入（42 条 + 1 pin），未写生产库；切流后改用 ~/.hoshino/nb2-identity.sqlite3 重跑并 diff。

- self_id：`4011264549`
- 身份映射库：`/tmp/nb2-verify-identity.sqlite3`（identities 42 / overrides 1 / 群 2）
- kanna 主库：`~/Projects/github/kanna_connection_redive_2/resource/data/data.db`（17 表 / 19 个身份键列）

## kanna 身份键

| 表 | 列 | 类型 | 行数 | 去重值 | 命中 | 未命中 |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| account | user_id | INTEGER | 4 | 4 | 4 | 0 |
| arenasetting | user_id | INTEGER | 0 | 0 | 0 | 0 |
| battleentrystate | group_id | INTEGER | 2 | 2 | 2 | 0 |
| blackunit | user_id | INTEGER | 0 | 0 | 0 | 0 |
| clanbattlekpi | group_id | INTEGER | 0 | 0 | 0 | 0 |
| clanbattlemember | group_id | INTEGER | 0 | 0 | 0 | 0 |
| clanbattlemember | user_id | INTEGER | 0 | 0 | 0 | 0 |
| cookiecache | user_id | VARCHAR | 0 | 0 | 0 | 0 |
| granddefencecache | user_id | INTEGER | 0 | 0 | 0 | 0 |
| noticecache | group_id | INTEGER | 0 | 0 | 0 | 0 |
| noticecache | user_id | INTEGER | 0 | 0 | 0 | 0 |
| playerunit | user_id | INTEGER | 0 | 0 | 0 | 0 |
| recorddao | group_id | INTEGER | 883 | 2 | 2 | 0 |
| sldao | group_id | INTEGER | 8 | 1 | 1 | 0 |
| sldao | user_id | INTEGER | 8 | 8 | 8 | 0 |
| supportunit | group_id | INTEGER | 0 | 0 | 0 | 0 |
| webnotificationevent | user_id | INTEGER | 0 | 0 | 0 | 0 |
| webnotificationevent | group_id | INTEGER | 0 | 0 | 0 | 0 |
| webnotificationsetting | user_id | INTEGER | 0 | 0 | 0 | 0 |

未命中清单：

无。

无身份键的表：refreshaccount, webaccount

## monitor_registry

- 路径：`~/Projects/github/kanna_connection_redive_2/resource/data/monitors.json`
- 存在：是
- 版本：1
- 登记数：0
- bot_id 分布：无
- 结论：`empty`

当前没有监控登记（`monitors: []`），bot_id 检查通过。

## pcr_query

- 路径：`~/.hoshino/pcr_query/clan_index.db`
- 存在：是
- 表：`clan_meta`、`clan_rank`
- 身份键：无（clan 元数据，不需要迁移）
- 结论：`ok`

## service_config

- 路径：`~/.hoshino/service_config`
- 存在：是
- 配置文件：无

当前为空，切流后需要重建。
- 结论：`empty`

## 结论

- kanna 身份值 17 个（按列去重后求和）：命中 17，未命中 0
- monitor_registry：空
- pcr_query：通过
- service_config：空

结果：**PASS**
