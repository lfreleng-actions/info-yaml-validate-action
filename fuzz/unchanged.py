# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Tell whether a check left a parsed document as the text built it.

The schema oracle judges findings against the very document the check
read, since a set holding a NaN, whose hash is its identity, prints its
members in an order that differs from one parse to the next. To catch a
check that changes its input, that document must still equal a second
parse of the same text, compared here without the equality the check
itself might rely on:

- scalars match by type and by how they print, so ``True`` is not ``1``,
  ``0.0`` is not ``-0.0`` and every NaN matches every other NaN;
- lists and mappings match in order, keys included;
- sets match as multisets of their members, since their order is not
  part of the document.

The walk is iterative and visits each pair of values once, scalars
included, and prints each scalar once however many sets hold it, so its
cost follows the text, not the expansion of its aliases: a long string
named by many aliases is printed once.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

_SEQUENCES = (list, tuple)
_SETS = (set, frozenset)


class _ScalarKeys:
    """What a value that holds no other must keep to stay the same.

    Each value is keyed once, by identity, since both documents stay
    alive throughout and no id is reused. Equal keys are shared, so sets
    naming one long string compare their keys by identity, not by text.
    """

    def __init__(self) -> None:
        self._by_id: dict[int, tuple[type, Any]] = {}
        self._shared: dict[tuple[type, Any], tuple[type, Any]] = {}

    def __call__(self, value: Any) -> tuple[type, Any]:
        key = self._by_id.get(id(value))
        if key is None:
            if type(value) is int:
                # repr() refuses an int past the digit limit; compare its value.
                key = (int, value)
            else:
                key = (type(value), repr(value))
            key = self._shared.setdefault(key, key)
            self._by_id[id(value)] = key
        return key


def same_document(left: Any, right: Any) -> bool:
    """Whether ``left`` and ``right`` hold the same values, as described."""
    scalar_key = _ScalarKeys()
    seen: set[tuple[int, int]] = set()
    stack: list[tuple[Any, Any]] = [(left, right)]
    while stack:
        a, b = stack.pop()
        if type(a) is not type(b):
            return False
        # Both documents stay alive throughout, so no id is reused.
        pair = (id(a), id(b))
        if pair in seen:
            continue
        seen.add(pair)
        if isinstance(a, (dict, *_SEQUENCES, *_SETS)):
            if len(a) != len(b):  # pyright: ignore[reportUnknownArgumentType]
                return False
            if isinstance(a, dict):
                stack.extend(zip(a, b, strict=True))  # pyright: ignore[reportUnknownArgumentType]
                stack.extend(zip(a.values(), b.values(), strict=True))  # pyright: ignore[reportUnknownArgumentType, reportUnknownMemberType, reportAttributeAccessIssue]
            elif isinstance(a, _SEQUENCES):
                stack.extend(zip(a, b, strict=True))  # pyright: ignore[reportUnknownArgumentType]
            elif Counter(map(scalar_key, a)) != Counter(map(scalar_key, b)):  # pyright: ignore[reportUnknownArgumentType]
                return False
        elif scalar_key(a) != scalar_key(b):
            return False
    return True
