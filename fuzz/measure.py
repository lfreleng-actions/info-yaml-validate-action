# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Measure a parsed document as the schema check's bounds count it.

YAML aliases make a parsed document a graph that may share or contain
its own containers, so each walk here is iterative and measures each
container once: its cost follows the text, not the expansion. These
restate the bounds ``info_yaml/checks.py`` documents rather than call
its own measure.
"""

from __future__ import annotations

import sys
from typing import Any

# The depth reported for a document that contains itself.
CYCLIC_DEPTH = sys.maxsize
# The most values the schema check accepts, counting each alias as a
# copy of what it names, restated from info_yaml/checks.py.
MAX_EXPANDED_VALUES = 100_000
# The most text it accepts, counted the same way: "the characters of each
# string, the bytes of each binary value and about the decimal digits of
# each integer (a third of its bits)", restated from info_yaml/checks.py.
MAX_EXPANDED_TEXT = 1_000_000
# The bits past which an int may hold more digits than repr() will show
# under any digit limit: PYTHONINTMAXSTRDIGITS may lower the default
# 4,300 to as few as str_digits_check_threshold (640). A third of the
# bits bounds the digits from above, so below this repr() always
# succeeds and only these are tried.
_DISPLAYABLE_BITS = sys.int_info.str_digits_check_threshold * 3

_CONTAINERS = (dict, list, set, frozenset, tuple)


def _children(value: Any) -> list[Any]:
    """The values a container holds."""
    if isinstance(value, dict):
        return [*value.keys(), *value.values()]
    return list(value)


def nesting_depth(document: Any) -> int:
    """How many containers deep a parsed document nests, iteratively.

    YAML aliases make the document a graph, so each container is measured
    once, and its children are listed only when it is entered and when it
    is finished; one that contains itself counts as ``CYCLIC_DEPTH``.
    """
    depth: dict[int, int] = {}
    entered: set[int] = set()
    stack: list[tuple[Any, bool]] = [(document, False)]
    while stack:
        node, finished = stack.pop()
        if not isinstance(node, _CONTAINERS):
            continue
        key = id(node)
        if finished:
            entered.discard(key)
            deepest = 0
            for child in _children(node):
                if isinstance(child, _CONTAINERS):
                    deepest = max(deepest, depth.get(id(child), CYCLIC_DEPTH))
            depth[key] = min(CYCLIC_DEPTH, deepest + 1)
            continue
        if key in depth or key in entered:
            continue
        entered.add(key)
        stack.append((node, True))
        stack.extend((child, False) for child in _children(node))
    return depth.get(id(document), 0)


def text_of(value: Any) -> int:
    """The text a value that holds no other counts, as documented."""
    if type(value) is bool:
        return 0
    if isinstance(value, int):
        return abs(value).bit_length() // 3
    if isinstance(value, str):
        return len(value)
    if isinstance(value, bytes):
        return len(value)
    return 0


def expanded_size(document: Any) -> tuple[int, int]:
    """How many values and how much text ``document`` holds, aliases expanded.

    Each container is measured once, iteratively; one that contains
    itself counts as ``CYCLIC_DEPTH`` values.
    """
    if not isinstance(document, _CONTAINERS):
        return 1, text_of(document)
    sizes: dict[int, tuple[int, int]] = {}
    entered: set[int] = set()
    stack: list[tuple[Any, bool]] = [(document, False)]
    while stack:
        node, finished = stack.pop()
        if not isinstance(node, _CONTAINERS):
            continue
        key = id(node)
        if finished:
            entered.discard(key)
            values, text = 1, 0
            for child in _children(node):
                if isinstance(child, _CONTAINERS):
                    child_values, child_text = sizes.get(id(child), (CYCLIC_DEPTH, 0))
                    values += child_values
                    text += child_text
                else:
                    values += 1
                    text += text_of(child)
            sizes[key] = (min(CYCLIC_DEPTH, values), min(CYCLIC_DEPTH, text))
            continue
        if key in sizes or key in entered:
            continue
        entered.add(key)
        stack.append((node, True))
        stack.extend((child, False) for child in _children(node))
    return sizes[id(document)]


def too_large(document: Any) -> bool:
    """Whether ``document`` exceeds either documented bound."""
    values, text = expanded_size(document)
    return values > MAX_EXPANDED_VALUES or text > MAX_EXPANDED_TEXT


def holds_undisplayable_int(document: Any) -> bool:
    """Whether ``document`` holds an int too long for ``repr``.

    Each value is visited once, so an int named by many aliases is
    converted once.
    """
    seen: set[int] = set()
    stack: list[Any] = [document]
    while stack:
        node = stack.pop()
        if isinstance(node, int) and not isinstance(node, bool):
            if node.bit_length() > _DISPLAYABLE_BITS and id(node) not in seen:
                seen.add(id(node))
                try:
                    repr(node)
                except ValueError:
                    return True
        elif isinstance(node, _CONTAINERS) and id(node) not in seen:
            seen.add(id(node))
            stack.extend(_children(node))
    return False
