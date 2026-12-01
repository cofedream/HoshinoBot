# idmap 合成 bbolt fixture

`idmap-synthetic.bolt` 是给 `hoshino/identity/bbolt.py`（纯 Python 只读解析）用的
**真实 bbolt 字节**样本。内容全部是合成 openid（32 位 hex）与手算的 vuin，**不含任何
真实数据**。

为什么不把 fixture 也手写：手写字节等于把“读取器以为的格式”再写一遍，测试会自证；
用 bbolt 官方库写出才能真正校验页布局、inline bucket 与 branch page 遍历。

## 重新生成

依赖 Go（本机模块缓存已含 bbolt 1.3.9，离线可构建）：

```bash
cd scripts/nb2/fixtures
GOFLAGS=-mod=mod GOPROXY=off go run . ../../../tests/fixtures/idmap-synthetic.bolt
```

生成器会先用 md5 算法复算 9 条 openid 的 vuin，与字面量不一致时拒绝产出。

## 内容

| bucket | 内容 |
| --- | --- |
| `ids` | 9 条合成 openid（22 个 key：9 正向 + 2 条数字孤儿 + 11 条 `row-` 反向） |
| `config` | `416008900:type=group`、`145700412:type=group_private`、孤儿 `666000111:type=group_private`、1 条 `permit_receive_all_qq_group_messages` |
| `UserInfo` | 1 条昵称 JSON |
| `bulk` | 100 条 `bulk-NNN`，把桶撑到多页以覆盖 branch page |

`ids` 有 22 条 → 超过 1 KiB 内联阈值，走磁盘叶子页；`config` 只有 4 条 → inline bucket；
`bulk` 100 条 → 多叶子 + branch page。三条路径都被测试覆盖。

> 不要往这个文件里写真实 openid：测试与 fixture 都必须保持可公开。
