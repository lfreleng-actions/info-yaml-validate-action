# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Restate the findings ``check_repositories`` draws, without its renderer.

From ``info_yaml/checks.py``: a repository entry that is not a string
"is shown as its ``repr``, cut to ``ENTRY_DISPLAY_LIMIT`` characters";
"Text cut short ends in ``...``"; an integer ``repr`` refuses shows as
``<int too long to display>``; and a finding for a string entry "names
the entry and the project, each cut to ``ENTRY_DISPLAY_LIMIT``
characters and marked ``...`` when cut".

The expected rendering here is built from Python's own ``repr`` of each
value that holds no other, in an iterative walk of its own that stops
once the text passes the limit, so an entry nested past the recursion
limit or expanding exponentially through aliases costs no more than
its cut. Each rendering is kept by identity, beside the value it
renders, so a value many entries share is rendered once.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

# ENTRY_DISPLAY_LIMIT, restated from info_yaml/checks.py.
DISPLAY_LIMIT = 500

_OPEN: dict[type, str] = {
    list: "[",
    tuple: "(",
    dict: "{",
    set: "{",
    frozenset: "frozenset({",
}
_CLOSE: dict[type, str] = {
    list: "]",
    tuple: ")",
    dict: "}",
    set: "}",
    frozenset: "})",
}
_EMPTY: dict[type, str] = {
    list: "[]",
    tuple: "()",
    dict: "{}",
    set: "set()",
    frozenset: "frozenset()",
}


def cut(text: str) -> str:
    """``text`` cut to the limit, marked ``...`` when cut."""
    if len(text) > DISPLAY_LIMIT:
        return text[:DISPLAY_LIMIT] + "..."
    return text


def _between(value: Any) -> Iterator[tuple[str, Any]]:
    """What ``repr`` shows inside a container's brackets.

    Yields ``("text", str)`` for literal text and ``("value", item)``
    for a value to render in its place.
    """
    if type(value) is dict:
        first = True
        for key, item in value.items():  # pyright: ignore[reportUnknownVariableType]
            if not first:
                yield "text", ", "
            first = False
            yield "value", key
            yield "text", ": "
            yield "value", item
        return
    first = True
    for item in value:
        if not first:
            yield "text", ", "
        first = False
        yield "value", item
    if type(value) is tuple and len(value) == 1:  # pyright: ignore[reportUnknownArgumentType]
        yield "text", ","


class Display:
    """The expected text of each repository finding, for one input."""

    def __init__(self) -> None:
        """Start with nothing rendered."""
        self._leaves: dict[int, tuple[Any, str]] = {}
        self._entries: dict[int, tuple[Any, str]] = {}

    def _leaf(self, value: Any) -> str:
        """``repr`` of a value holding no other, kept by identity."""
        known = self._leaves.get(id(value))
        if known is not None:
            return known[1]
        try:
            text = repr(value)
        except ValueError:
            text = f"<{type(value).__name__} too long to display>"
        self._leaves[id(value)] = (value, text)
        return text

    def entry(self, entry: Any) -> str:
        """``repr(entry)`` cut to the limit, as a finding shows it."""
        known = self._entries.get(id(entry))
        if known is not None:
            return known[1]
        out: list[str] = []
        size = 0
        inside: set[int] = set()
        walks: list[tuple[Iterator[tuple[str, Any]], Any]] = [
            (iter([("value", entry)]), None)
        ]
        while walks and size <= DISPLAY_LIMIT:
            walk, container = walks[-1]
            step = next(walk, None)
            if step is None:
                walks.pop()
                if container is not None:
                    inside.discard(id(container))
                    text = _CLOSE[type(container)]
                else:
                    text = ""
            elif step[0] == "text":
                text = step[1]
            else:
                text = self._open(step[1], inside, walks)
            out.append(text)
            size += len(text)
        text = cut("".join(out))
        self._entries[id(entry)] = (entry, text)
        return text

    def _open(
        self,
        value: Any,
        inside: set[int],
        walks: list[tuple[Iterator[tuple[str, Any]], Any]],
    ) -> str:
        """The text that starts ``value``, entering it if it holds more."""
        kind = type(value)
        if kind not in _OPEN:
            return self._leaf(value)
        if not value:
            return _EMPTY[kind]
        if id(value) in inside:
            return f"{_OPEN[kind]}...{_CLOSE[kind]}"
        inside.add(id(value))
        walks.append((_between(value), value))
        return _OPEN[kind]

    def mismatch(self, entry: str, project: str) -> str:
        """The finding for a string entry that is not the project's."""
        return (
            f"declared repository '{cut(entry)}' is neither the project "
            f"'{cut(project)}' nor an ancestor of it"
        )

    def not_a_string(self, entry: Any) -> str:
        """The finding for an entry that is not a string."""
        return (
            f"declared repository entry {self.entry(entry)} is not a string; "
            "every entry must name a repository"
        )
