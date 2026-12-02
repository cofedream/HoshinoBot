// 生成 `tests/fixtures/idmap-synthetic.bolt`：一份真实 bbolt 写出的合成 idmap 快照。
//
// 存在的理由：读取器是纯 Python 实现的 bbolt 只读解析，必须在 CI 里对着**真实 bbolt
// 字节**验证，而不是只验证“我自己写的假文件”。这份 fixture 由 bbolt 官方库写出，
// 但内容全部是合成 openid（32 位 hex，非真实数据）。
//
// 用法见同目录 README.md。不要在测试运行时调用它。
package main

import (
	"crypto/md5"
	"encoding/binary"
	"encoding/hex"
	"fmt"
	"os"
	"strconv"
	"strings"

	bbolt "go.etcd.io/bbolt"
)

const (
	idsBucket      = "ids"
	configBucket   = "config"
	userInfoBucket = "UserInfo"
	bulkBucket     = "bulk"
	revPrefix      = "row-"
)

type entry struct {
	key   string
	value int64
}

// 9 条合成 openid 与按 docs/nb2-idmap-gensokyo.md §2 手算的 vuin（字面量）。
// 其中 G 的 9 位数字串是 "055711461"，ParseInt 后为 55711461；F 是 "035327958" → 35327958。
var openids = []entry{
	{"11111111111111111111111111111111", 180285901},
	{"A2B3C4D5E6F708192A3B4C5D6E7F8091", 894544982},
	{"DEADBEEFDEADBEEFDEADBEEFDEADBEEF", 416008900},
	{"FACEFEEDFACEFEEDFACEFEEDFACEFEED", 145700412},
	{"C0FFEE00C0FFEE00C0FFEE00C0FFEE00", 674819404},
	{"00000000000000000000000000000003", 35327958},
	{"22222222222222222222222222222222", 55711461},
	{"33333333333333333333333333333333", 302357039},
	{"44444444444444444444444444444444", 886207410},
}

// 2 条数字孤儿：key 是 C2C 用户的 vuin，value 是再 hash 一次的结果，导入时必须丢弃。
var orphans = []entry{
	{"666000111", 999000111},
	{"666000222", 999000222},
}

// 冲突重试用：这条 openid 的算法值在 fixture 里刻意留空，由测试自行预占。
func generateRowID(id string, length int) int64 {
	sum := md5.Sum([]byte(id))
	var digits strings.Builder
	for _, r := range hex.EncodeToString(sum[:]) {
		if r >= '0' && r <= '9' {
			digits.WriteRune(r)
		}
	}
	s := digits.String()
	if len(s) >= length {
		s = s[:length]
	} else {
		s += strings.Repeat("0", length-len(s))
	}
	v, err := strconv.ParseInt(s, 10, 64)
	if err != nil {
		panic(err)
	}
	return v
}

func putInt(b *bbolt.Bucket, key string, v int64) error {
	buf := make([]byte, 8)
	binary.BigEndian.PutUint64(buf, uint64(v))
	return b.Put([]byte(key), buf)
}

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: go run . <output.bolt>")
		os.Exit(2)
	}
	out := os.Args[1]

	// 自检：生成的算法值必须与手算字面量一致，否则不要产出 fixture。
	for _, e := range openids {
		if got := generateRowID(e.key, 9); got != e.value {
			fmt.Fprintf(os.Stderr, "algorithm self-check failed for %s: got %d want %d\n", e.key, got, e.value)
			os.Exit(1)
		}
	}

	_ = os.Remove(out)
	db, err := bbolt.Open(out, 0600, nil)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	defer db.Close()

	err = db.Update(func(tx *bbolt.Tx) error {
		ids, err := tx.CreateBucketIfNotExists([]byte(idsBucket))
		if err != nil {
			return err
		}
		for _, e := range openids {
			if err := putInt(ids, e.key, e.value); err != nil {
				return err
			}
			if err := ids.Put([]byte(revPrefix+strconv.FormatInt(e.value, 10)), []byte(e.key)); err != nil {
				return err
			}
		}
		for _, o := range orphans {
			if err := putInt(ids, o.key, o.value); err != nil {
				return err
			}
			if err := ids.Put([]byte(revPrefix+strconv.FormatInt(o.value, 10)), []byte(o.key)); err != nil {
				return err
			}
		}

		cfg, err := tx.CreateBucketIfNotExists([]byte(configBucket))
		if err != nil {
			return err
		}
		// 1 个群、1 个 C2C 用户、1 条孤儿 vuin 的 type（导入时应报“无对应身份”）。
		_ = cfg.Put([]byte("416008900:type"), []byte("group"))
		_ = cfg.Put([]byte("145700412:type"), []byte("group_private"))
		_ = cfg.Put([]byte("666000111:type"), []byte("group_private"))
		_ = cfg.Put([]byte("DEADBEEFDEADBEEFDEADBEEFDEADBEEF:permit_receive_all_qq_group_messages"), []byte("1"))

		ui, err := tx.CreateBucketIfNotExists([]byte(userInfoBucket))
		if err != nil {
			return err
		}
		_ = ui.Put([]byte("11111111111111111111111111111111:180285901"),
			[]byte(`{"nickname":"fixture","remark":"","user_id":"180285901"}`))

		// 100 条无关键：把 ids 之外的桶撑到多页，确保读取器覆盖 branch page 遍历。
		bulk, err := tx.CreateBucketIfNotExists([]byte(bulkBucket))
		if err != nil {
			return err
		}
		for i := 0; i < 100; i++ {
			key := fmt.Sprintf("bulk-%03d", i)
			buf := make([]byte, 8)
			binary.BigEndian.PutUint64(buf, uint64(i))
			if err := bulk.Put([]byte(key), buf); err != nil {
				return err
			}
		}
		return nil
	})
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	_ = db.Close()

	fi, err := os.Stat(out)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	fmt.Printf("wrote %s (%d bytes): %d openid, %d orphan, %d reverse, 4 config, 100 bulk\n",
		out, fi.Size(), len(openids), len(orphans), len(openids)+len(orphans))
}
