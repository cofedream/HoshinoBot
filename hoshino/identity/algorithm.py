"""身份 ID 派生算法的可替换接缝（ticket 20）。

`IdentityStore` 只依赖 :class:`IdAlgorithm`：算法按尝试顺序给出候选 vuin，
存储层负责用反向表 / override 判断候选是否已被占用。默认实现是 Gensokyo
的 md5 算法（纯函数仍留在 :mod:`hoshino.identity.vuin`）。

注意：换实现不会迁移既有绑定。ADR-0001 要求默认行为与 Gensokyo 一致；
替换只用于测试、对账或未来独立的命名空间。
"""

from __future__ import annotations

from typing import Iterator, Protocol, runtime_checkable

from .vuin import MAX_DIGITS, MIN_DIGITS, md5_digits, vuin_from_digits

__all__ = ['IdAlgorithm', 'GensokyoMd5Algorithm', 'ensure_algorithm']


@runtime_checkable
class IdAlgorithm(Protocol):
    """按优先级产出某个原始 id 的候选 int64。"""

    def candidates(self, raw_id: str) -> Iterator[int]:
        """按尝试顺序产出**有限**的候选序列；判重由调用方负责。"""
        ...


class GensokyoMd5Algorithm:
    """Gensokyo 的 md5 → 数字 → 9..18 位算法。

    位数递增时取同一 md5 数字串的更长前缀，与 `idmap/service.go` 的冲突
    重试一致；每次调用都从 :data:`MIN_DIGITS` 位开始。
    """

    min_digits = MIN_DIGITS
    max_digits = MAX_DIGITS

    def candidates(self, raw_id: str) -> Iterator[int]:
        digits = md5_digits(raw_id)
        for length in range(self.min_digits, self.max_digits + 1):
            yield vuin_from_digits(digits, length)


def ensure_algorithm(algorithm: IdAlgorithm | None = None) -> IdAlgorithm:
    """校验并返回算法实例；``None`` 取默认的 Gensokyo md5 实现。"""
    if algorithm is None:
        return GensokyoMd5Algorithm()
    if isinstance(algorithm, type) or not isinstance(algorithm, IdAlgorithm):
        raise TypeError(
            'algorithm 必须是实现了 candidates(raw_id) 的实例，'
            '见 hoshino.identity.algorithm.IdAlgorithm')
    return algorithm
