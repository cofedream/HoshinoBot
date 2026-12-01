"""vuin 派生算法的规格测试。

算法见 `docs/nb2-idmap-gensokyo.md` §2：原始 id 的 md5 hex 只保留数字，
取前 `length` 位、不足右补 `0`、再按十进制解析（前导零被吃掉）。

所有输入都是**合成**的 32 位 hex 串，不含任何真实 openid。期望值是按上述
规则独立手算出的字面量（md5 十六进制串见注释），不是调用被测代码算出来的。
"""

import pytest

from hoshino.identity.vuin import derive_vuin, md5_digits, vuin_from_digits


def test_md5_digits_keeps_only_decimal_digits():
    # md5('1111…') = 1a80cbf2859e019559365d6be478794e
    assert md5_digits('11111111111111111111111111111111') == '18028590195593656478794'


def test_derive_vuin_takes_first_nine_digits():
    # 数字串前 9 位 = 180285901
    assert derive_vuin('11111111111111111111111111111111') == 180285901


def test_derive_vuin_hashes_raw_id_without_case_normalization():
    # 大写串 = 894544982…，小写串 = 189345989…：大小写不归一。
    assert derive_vuin('A2B3C4D5E6F708192A3B4C5D6E7F8091') == 894544982
    assert derive_vuin('a2b3c4d5e6f708192a3b4c5d6e7f8091') == 189345989


def test_derive_vuin_eats_leading_zero_via_parse_int():
    # 数字串 = 035327958…，9 位串是 "035327958"，ParseInt 后是 35327958。
    assert derive_vuin('00000000000000000000000000000003') == 35327958


def test_vuin_from_digits_pads_short_digit_string_on_the_right():
    # 数字不足位数时右补 0，而不是左补：'123' + '000000' = 123000000。
    assert vuin_from_digits('123', 9) == 123000000
    assert vuin_from_digits('123', 10) == 1230000000


def test_vuin_from_digits_truncates_long_digit_string():
    assert vuin_from_digits('9876543210', 9) == 987654321


def test_vuin_from_digits_rejects_out_of_range_length():
    with pytest.raises(ValueError):
        vuin_from_digits('123456789', 8)
    with pytest.raises(ValueError):
        vuin_from_digits('123456789', 19)


def test_vuin_from_digits_accepts_full_eighteen_digits():
    # int64 上限是 19 位，18 位以内不会溢出——这是重试上限的依据。
    assert vuin_from_digits('999999999999999999', 18) == 999999999999999999
