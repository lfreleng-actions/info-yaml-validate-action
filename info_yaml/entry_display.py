# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Render declared repository entries without recursive or unbounded repr."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Literal, TypeAlias, TypeGuard, cast

ENTRY_DISPLAY_LIMIT = 500

_Container: TypeAlias = (
    dict[object, object]
    | list[object]
    | tuple[object, ...]
    | set[object]
    | frozenset[object]
)
_Piece: TypeAlias = tuple[Literal[True], str] | tuple[Literal[False], object]

_BRACKETS: dict[type[object], tuple[str, str]] = {
    list: ("[", "]"),
    tuple: ("(", ")"),
    dict: ("{", "}"),
    set: ("{", "}"),
    frozenset: ("frozenset({", "})"),
}
_EMPTY: dict[type[object], str] = {
    list: "[]",
    tuple: "()",
    dict: "{}",
    set: "set()",
    frozenset: "frozenset()",
}


def _is_renderable_container(value: object) -> TypeGuard[_Container]:
    return type(value) in _BRACKETS


def _is_text_piece(piece: _Piece) -> TypeGuard[tuple[Literal[True], str]]:
    return piece[0]


def _pieces(value: _Container) -> Iterator[_Piece]:
    """What a container's ``repr`` holds between its brackets, in order."""
    if isinstance(value, dict):
        for index, (key, item) in enumerate(value.items()):
            if index:
                yield True, ", "
            yield False, key
            yield True, ": "
            yield False, item
        return
    for index, item in enumerate(value):
        if index:
            yield True, ", "
        yield False, item
    if type(value) is tuple and len(value) == 1:
        yield True, ","


def _leaf(value: object, limit: int, ints: dict[int, tuple[int, str]]) -> str:
    """``repr`` of a value that holds no other, or its type if too long.

    A string or binary value longer than ``limit`` renders only as the
    opening of its ``repr``: the quote and its first ``limit`` items,
    each of which shows as at least one character, so the text passes
    ``limit`` and is cut there. ``repr`` picks its quote from the whole
    value, double only when it holds a single quote and no double one,
    so a quote that keeps that choice is added to the prefix and its
    rendering and the closing quote taken off.

    Converting a long integer to decimal takes time quadratic in its
    length, and aliases let a document name one integer many times, so
    each integer's rendering is kept in ``ints``, keyed by identity, and
    reused. The integer is kept beside it, so its identity cannot pass
    to another value while ``ints`` is in use.
    """
    if type(value) is str and len(value) > limit:
        single, double = "'", '"'
        keep = double if single in value and double not in value else single
        marker = single if keep == double else double
        return repr(value[:limit] + marker)[:-2]
    if type(value) is bytes and len(value) > limit:
        single_bytes, double_bytes = b"'", b'"'
        keep_bytes = (
            double_bytes
            if single_bytes in value and double_bytes not in value
            else single_bytes
        )
        marker_bytes = single_bytes if keep_bytes == double_bytes else double_bytes
        return repr(value[:limit] + marker_bytes)[:-2]
    if type(value) is int and id(value) in ints:
        return ints[id(value)][1]
    kind = cast(type[object], type(value))
    try:
        text = repr(value)
    except ValueError:
        text = f"<{kind.__name__} too long to display>"
    if type(value) is int:
        ints[id(value)] = (value, text)
    return text


def _bounded_repr(value: object, limit: int, ints: dict[int, tuple[int, str]]) -> str:
    """Render ``value`` as ``repr`` does, stopping after ``limit`` characters.

    The walk is iterative and stops once the text passes ``limit``, so
    neither deep nesting nor an alias graph that would expand
    exponentially can exhaust the stack or memory. A container met again
    inside itself renders as its brackets around ``...``, as ``repr``
    shows it. Text cut short ends in ``...``. ``ints`` holds the integer
    renderings ``_leaf`` reuses.
    """
    out: list[str] = []
    size = 0
    path: set[int] = set()
    initial_piece: _Piece = (False, value)
    stack: list[tuple[Iterator[_Piece], str, int]] = [(iter((initial_piece,)), "", 0)]
    while stack and size <= limit:
        pieces, close, key = stack[-1]
        piece = next(pieces, None)
        if piece is None:
            stack.pop()
            path.discard(key)
            text = close
        elif _is_text_piece(piece):
            text = piece[1]
        else:
            item = piece[1]
            kind = cast(type[object], type(item))
            if not _is_renderable_container(item):
                text = _leaf(item, limit, ints)
            elif not item:
                text = _EMPTY[kind]
            elif id(item) in path:
                text = "...".join(_BRACKETS[kind])
            else:
                text, closing = _BRACKETS[kind]
                path.add(id(item))
                stack.append((_pieces(item), closing, id(item)))
        out.append(text)
        size += len(text)
    rendered = "".join(out)
    if size > limit:
        return rendered[:limit] + "..."
    return rendered


def describe_entry(
    entry: object, ints: dict[int, tuple[int, str]] | None = None
) -> str:
    """Render a declared repository entry for a finding or the report.

    A string is shown as it is and anything else as its ``repr``, cut to
    ``ENTRY_DISPLAY_LIMIT`` characters. The rendering never recurses and
    stops at that limit, so an entry nested past the interpreter's
    recursion limit, or built from aliases that expand exponentially,
    still draws a finding rather than exhausting the stack or memory.

    A caller rendering many entries passes the same ``ints`` to each, so
    an integer they share, at any depth, is converted to decimal once.
    ``ints`` holds each integer it keys, so an entry a sequence builds
    as it is iterated, such as a ``range`` value, cannot take the
    identity, and the rendering, of one already freed.
    """
    if isinstance(entry, str):
        return entry
    return _bounded_repr(entry, ENTRY_DISPLAY_LIMIT, {} if ints is None else ints)
