# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""The schema conformance and declared-repository checks."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from typing import Any

import jsonschema
from jsonschema.exceptions import SchemaError, UnknownType, ValidationError
from referencing import Registry
from referencing.exceptions import NoSuchResource, Unresolvable

from info_yaml.workspace import InfoYamlError

# The most values a document may hold, counting each alias as a copy of
# what it names. A real INFO.yaml holds a few thousand at most.
MAX_EXPANDED_VALUES = 100_000
# The most text it may hold, counted the same way: the characters of each
# string, the bytes of each binary value and about the decimal digits of
# each integer (a third of its bits). A real INFO.yaml holds a few
# thousand characters.
MAX_EXPANDED_TEXT = 1_000_000
# The longest rendering of a repository entry that is not a string.
ENTRY_DISPLAY_LIMIT = 500

_CONTAINERS = (dict, list, tuple, set, frozenset)


def format_error_path(error: ValidationError) -> str:
    """Render a validation error's location as a readable path.

    ``absolute_path`` mixes mapping keys and sequence indices, so indices
    render in brackets and keys join with dots. An error at the document
    root has an empty path and reports as ``(document root)``.
    """
    parts: list[str] = []
    for element in error.absolute_path:
        if isinstance(element, int):
            parts.append(f"[{element}]")
        elif parts:
            parts.append(f".{element}")
        else:
            parts.append(str(element))
    return "".join(parts) or "(document root)"


def _refusing_registry(attempted: list[str]) -> Registry[Any]:
    """Build a registry that refuses to fetch anything, recording attempts.

    jsonschema 4.26 retrieves unresolved references over the network by
    default, emitting only a DeprecationWarning. A caller-supplied schema
    could therefore reach an arbitrary URL, or a ``file:`` path outside
    the workspace, defeating the containment applied to ``schema-path``
    and the claim that validation performs no network I/O.

    The retriever raises the protocol's own ``NoSuchResource`` rather than
    a local exception, because ``referencing`` wraps whatever it receives
    and the wrapping loses a custom type. Recording the URI instead gives
    the caller a precise message without depending on an exception chain.

    Internal pointers resolve within the document and never reach here.
    """

    def retrieve(uri: str) -> Any:
        attempted.append(uri)
        raise NoSuchResource(ref=uri)

    return Registry(retrieve=retrieve)


def validate_schema(document: Any, schema: Any) -> list[str]:
    """Collect every schema violation, not merely the first.

    Reporting all findings at once matters for a gating check: a caller
    fixing one error per run turns a five-minute correction into five
    review cycles.

    The schema is checked against the Draft 2020-12 metaschema first, so
    a defective schema fails with an error naming the defect rather than
    as a misleading document finding, or not at all: a keyword the draft
    does not recognise in that position is otherwise ignored.

    Rendering a finding recurses through the document, so one nested
    deeper than the interpreter can follow is refused with
    ``InfoYamlError``, as a defective schema is, rather than escaping as
    a ``RecursionError`` that would skip the failure outputs. Validating
    and rendering also copy whatever an alias names each time they meet
    it, so a few lines of aliases, each naming the last twice, would take
    exponential time and memory: a document holding more than
    ``MAX_EXPANDED_VALUES`` values or ``MAX_EXPANDED_TEXT`` characters of
    text once its aliases are expanded, or one that contains itself, is
    refused the same way. The text is bounded too because a few aliases
    of one long string render as that string many times over. So is one holding an
    integer too long for ``repr``, which raises ``ValueError``.
    """
    validator_class = jsonschema.Draft202012Validator
    try:
        validator_class.check_schema(schema)
    except SchemaError as exc:
        raise InfoYamlError(
            f"the schema itself is not valid at {exc.json_path}: {exc.message}"
        ) from None

    if _exceeds_expanded_size(document):
        raise InfoYamlError(
            f"the document holds more than {MAX_EXPANDED_VALUES:,} values or "
            f"{MAX_EXPANDED_TEXT:,} characters of text once its aliases are "
            "expanded, or contains itself, too much to check against the schema"
        )

    attempted: list[str] = []
    validator = validator_class(
        schema,
        format_checker=validator_class.FORMAT_CHECKER,
        registry=_refusing_registry(attempted),
    )
    try:
        errors = sorted(validator.iter_errors(document), key=str)
    except Unresolvable as exc:
        if attempted:
            raise InfoYamlError(
                f"the schema references an external resource "
                f"('{attempted[0]}'); only self-contained schemas are "
                "supported"
            ) from None
        raise InfoYamlError(
            f"the schema contains a reference that cannot be resolved: {exc}"
        ) from None
    except (UnknownType, AttributeError, TypeError, re.error) as exc:
        # A subschema under a keyword the metaschema does not know passes
        # check_schema unread, so a $ref can still lead validation into a
        # bad 'type' or an unparsable 'pattern'. Caught for the reason the
        # metaschema check exists: escaping would skip the failure outputs.
        raise InfoYamlError(f"the schema could not be applied: {exc}") from None
    except RecursionError:
        raise InfoYamlError(
            "the document nests too deeply to check against the schema"
        ) from None
    except ValueError as exc:
        raise InfoYamlError(
            f"the document holds a value that cannot be displayed: {exc}"
        ) from None

    return [f"{format_error_path(error)}: {error.message}" for error in errors]


def extract_repositories(document: Any) -> tuple[list[Any], list[str]]:
    """Return the raw ``repositories`` entries and any structural findings.

    Entries come back untouched, including any that are not strings. The
    bundled schema declares no ``repositories`` subschema at all, so the
    schema check reports nothing about their type; discarding a malformed
    entry here would leave nobody reporting it, and a document such as
    ``repositories: ['example', 42]`` would pass both checks.
    """
    if not isinstance(document, dict):
        return [], ["INFO.yaml does not contain a mapping at the top level"]
    if "repositories" not in document:
        return [], ["INFO.yaml declares no 'repositories' key"]
    raw = document["repositories"]
    if not isinstance(raw, list):
        return [], [
            f"'repositories' must be a list, found {type(raw).__name__}"  # noqa: COM812
        ]
    return list(raw), []  # pyright: ignore[reportUnknownArgumentType]


def _children(value: Any) -> list[Any]:
    """The values a container holds, mapping keys included."""
    if isinstance(value, dict):
        return [*value.keys(), *value.values()]  # pyright: ignore[reportUnknownArgumentType]
    return list(value)


def _scalar_text(value: Any) -> int:
    """How much text a value that holds no other counts towards the bound."""
    if isinstance(value, str | bytes):
        return len(value)
    if isinstance(value, int):
        return value.bit_length() // 3
    return 0


def _exceeds_expanded_size(document: Any) -> bool:
    """Whether ``document`` holds too much once its aliases are expanded.

    That is more than ``MAX_EXPANDED_VALUES`` values or
    ``MAX_EXPANDED_TEXT`` characters of text. YAML aliases make a parsed
    document a graph that may share or even contain its own containers.
    Each container is measured once, in an iterative walk, so the cost
    follows the text rather than the expansion; one that contains itself
    has no finite size and exceeds.
    """
    if not isinstance(document, _CONTAINERS):
        return _scalar_text(document) > MAX_EXPANDED_TEXT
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
                    child_values, child_text = sizes[id(child)]
                    values += child_values
                    text += child_text
                else:
                    values += 1
                    text += _scalar_text(child)
            if values > MAX_EXPANDED_VALUES or text > MAX_EXPANDED_TEXT:
                return True
            sizes[key] = (values, text)
            continue
        if key in sizes:
            continue
        if key in entered:
            return True
        entered.add(key)
        stack.append((node, True))
        stack.extend((child, False) for child in _children(node))
    return False


_BRACKETS: dict[type, tuple[str, str]] = {
    list: ("[", "]"),
    tuple: ("(", ")"),
    dict: ("{", "}"),
    set: ("{", "}"),
    frozenset: ("frozenset({", "})"),
}
_EMPTY: dict[type, str] = {
    list: "[]",
    tuple: "()",
    dict: "{}",
    set: "set()",
    frozenset: "frozenset()",
}


def _pieces(value: Any) -> Iterator[tuple[bool, Any]]:
    """What a container's ``repr`` holds between its brackets, in order.

    Each piece is ``(True, text)`` for literal text or ``(False, value)``
    for a value still to render.
    """
    if isinstance(value, dict):
        for index, (key, item) in enumerate(value.items()):  # pyright: ignore[reportUnknownVariableType]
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
    if type(value) is tuple and len(value) == 1:  # pyright: ignore[reportUnknownArgumentType]
        yield True, ","


def _leaf(value: Any, limit: int, ints: dict[int, tuple[int, str]]) -> str:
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
    kind = type(value)
    if kind in (str, bytes) and len(value) > limit:
        single, double = ("'", '"') if kind is str else (b"'", b'"')
        keep = double if single in value and double not in value else single
        marker = single if keep == double else double
        return repr(value[:limit] + marker)[:-2]
    if kind is int and id(value) in ints:
        return ints[id(value)][1]
    try:
        text = repr(value)
    except ValueError:
        text = f"<{kind.__name__} too long to display>"
    if kind is int:
        ints[id(value)] = (value, text)
    return text


def _bounded_repr(value: Any, limit: int, ints: dict[int, tuple[int, str]]) -> str:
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
    stack: list[tuple[Iterator[tuple[bool, Any]], str, int]] = [
        (iter(((False, value),)), "", 0)
    ]
    while stack and size <= limit:
        pieces, close, key = stack[-1]
        piece = next(pieces, None)
        if piece is None:
            stack.pop()
            path.discard(key)
            text = close
        elif piece[0]:
            text = piece[1]
        else:
            item = piece[1]
            kind = type(item)
            if kind not in _BRACKETS:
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


def describe_entry(entry: Any, ints: dict[int, tuple[int, str]] | None = None) -> str:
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


def _cut(text: str) -> str:
    """``text`` cut to ``ENTRY_DISPLAY_LIMIT`` characters, marked if cut."""
    if len(text) <= ENTRY_DISPLAY_LIMIT:
        return text
    return text[:ENTRY_DISPLAY_LIMIT] + "..."


def check_repositories(entries: Sequence[Any], project: str) -> list[str]:
    """Verify every declared repository is the project or an ancestor of it.

    An ancestor is permitted so that a subproject repository such as
    ``integration/distribution`` may carry an ``INFO.yaml`` naming the
    parent project ``integration``.

    A finding for a string entry names the entry and the project, each
    cut to ``ENTRY_DISPLAY_LIMIT`` characters and marked ``...`` when
    cut, so many short entries and a long project cannot multiply into
    findings far larger than the document.
    """
    if not entries:
        return [
            "no repositories are declared; INFO.yaml must list the "
            f"repository it describes (expected '{project}')"
        ]

    findings: list[str] = []
    shown_project = _cut(project)
    # Aliases may name one long integer from every entry; render it once.
    ints: dict[int, tuple[int, str]] = {}
    for entry in entries:
        if not isinstance(entry, str):
            findings.append(
                f"declared repository entry {describe_entry(entry, ints)} "
                "is not a string; "
                "every entry must name a repository"
            )
            continue
        if entry == project or project.startswith(f"{entry}/"):
            continue
        findings.append(
            f"declared repository '{_cut(entry)}' is neither the project "
            f"'{shown_project}' nor an ancestor of it"
        )
    return findings
