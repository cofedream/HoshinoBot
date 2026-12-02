"""Gensokyo 的 vuin 派生算法（`idmap/service.go:GenerateRowID` 的 Python 等价）。

规则（见 `docs/nb2-idmap-gensokyo.md` §2）：

1. 输入是原始 id 字符串本身：`md5` 后转 32 位 hex，不加盐、不拼 `uin`、不做大小写归一。
2. 只保留 `'0'..'9'`，丢掉 `a-f`。
3. 取前 `length` 位；不足时在**右侧**补 `'0'`。
4. 按十进制解析——前导零被吃掉，所以最终 vuin 可能不足 9 位
   （例：9 位串 `028473313` 的 vuin 是 `28473313`）。
5. 冲突重试由 `IdentityStore` 负责：`length` 从 9 递增到 18，以反向表为判据。
"""

from __future__ import annotations

import hashlib

MIN_DIGITS = 9
MAX_DIGITS = 18


def md5_digits(raw_id: str) -> str:
    """返回 `raw_id` 的 md5 十六进制串中仅由数字组成的子串。"""
    return ''.join(ch for ch in hashlib.md5(raw_id.encode('utf-8')).hexdigest()
                   if '0' <= ch <= '9')


def vuin_from_digits(digits: str, length: int) -> int:
    """从 md5 数字串派生 vuin：取前 `length` 位，不足右补 0，再按十进制解析。

    `length` 限定在 9..18，与 Gensokyo 的重试范围一致。
    """
    if not MIN_DIGITS <= length <= MAX_DIGITS:
        raise ValueError(f'vuin 位数必须在 {MIN_DIGITS}..{MAX_DIGITS} 之间: {length!r}')
    if not digits:
        raise ValueError('md5 数字串为空，无法派生 vuin')
    if len(digits) >= length:
        text = digits[:length]
    else:
        text = digits + '0' * (length - len(digits))
    return int(text)


def derive_vuin(raw_id: str, length: int = MIN_DIGITS) -> int:
    """按 Gensokyo 算法为 `raw_id` 派生一个候选 vuin（不查冲突）。"""
    return vuin_from_digits(md5_digits(raw_id), length)
