# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Read a rendered job summary back, as a GFM renderer would.

The report harness checks each cell and bullet against the value it was
given. This module models what a reader sees, as cmark-gfm renders it:
a table row splits on each pipe with no backslash directly before it,
and each cell then loses the backslash directly before a pipe and no
other (https://github.com/github/cmark-gfm/blob/master/extensions/table.c).
CommonMark reads a code span between matching backtick runs, stripping
one space from each end of content that starts and ends with one, and
cmark-gfm opens none with a run of more than 80 backticks (MAXBACKTICKS
in https://github.com/github/cmark-gfm/blob/master/src/inlines.c). A
row is read left to right, so a span one entry leaves open would close
on a later entry's fence. Only a table cell loses those backslashes; a
finding bullet is no table row, and CommonMark shows a backslash inside
a code span as written.
"""

from __future__ import annotations

import os
import re

from fuzz.support import OracleFailure, require
from info_yaml.report import LintFinding, Result

_DROPPED = {*range(0x00, 0x09), 0x0B, 0x0C, *range(0x0E, 0x20), 0x7F}
# The rows render_summary always writes, before any findings section.
_BASE_LINES = 13
_TABLE = range(4, 12)
# cmark-gfm's longest code span fence, and the placeholders the summary
# shows for a value that no span can hold: an empty one, whose bare '``'
# would pair with a later fence, and one needing a longer fence.
MAX_FENCE = 80
EMPTY_VALUE = "_empty_"
LONG_RUN_VALUE = "_not shown: a run of 80 or more backticks_"
# What the schema and repository rows show for a file that did not parse,
# and the repository row for a check that was turned off.
NOT_RUN = "_not run: the file is not valid YAML_"
SKIPPED = "_skipped_"
# The lines every summary holds whatever it reports, by index.
FIXED_LINES = {
    0: "## 📋 INFO.yaml Validation",
    1: "",
    3: "",
    4: "| Property | Value |",
    5: "| --- | --- |",
    12: "",
}


def expected_sanitised(value: str) -> str:
    """Sanitise ``value`` one character at a time."""
    out: list[str] = []
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\r" and value[index + 1 : index + 2] == "\n":
            out.append(" ")
            index += 2
            continue
        if char in "\r\n":
            out.append(" ")
        elif ord(char) not in _DROPPED:
            out.append(char)
        index += 1
    return "".join(out)


def describe_finding(item: LintFinding) -> str:
    """The bullet text for ``item``, restated from its fields.

    The documented form is ``line:column [level] message (rule)``, the
    rule left out when there is none. The oracle builds it here rather
    than call ``LintFinding.describe``, which the renderer uses, so a
    description that loses a field cannot pass as its own expectation.
    """
    rule = f" ({item.rule})" if item.rule else ""
    return f"{item.line}:{item.column} [{item.level}] {item.message}{rule}"


def unescape_cell(cell: str) -> str:
    """Read a cell as GFM does; refuse a pipe that would split it.

    Only a backslash directly before a pipe is removed; any other
    backslash is shown as written.
    """
    out: list[str] = []
    index = 0
    while index < len(cell):
        char = cell[index]
        if char == "\\" and cell[index + 1 : index + 2] == "|":
            out.append("|")
            index += 2
        else:
            if char == "|":
                raise OracleFailure(f"unescaped pipe in {cell!r}")
            out.append(char)
            index += 1
    return "".join(out)


def read_span(text: str, start: int) -> tuple[str, int]:
    """Read the code span at ``start`` as cmark-gfm does; return its content.

    cmark-gfm takes a run of more than ``MAX_FENCE`` backticks as text,
    so the content after it would render as Markdown.
    """
    match = re.compile(r"`+").match(text, start)
    if match is None:
        raise OracleFailure(f"no span at {start} in {text!r}")
    width = len(match.group())
    if width > MAX_FENCE:
        raise OracleFailure(f"a {width}-backtick fence at {start} opens no span")
    closer = re.compile(rf"(?<!`)`{{{width}}}(?!`)")
    close = closer.search(text, match.end())
    if close is None:
        raise OracleFailure(f"span at {start} never closes in {text!r}")
    content = text[match.end() : close.start()]
    if (
        len(content) > 1
        and content[0] == " "
        and content[-1] == " "
        and content.strip(" ")
    ):
        content = content[1:-1]
    return content, close.end()


def shown(value: str) -> str:
    """The text a reader sees for ``value`` rendered as a cell."""
    expected = expected_sanitised(value)
    if (
        len(expected) > 1
        and expected[0] == " "
        and expected[-1] == " "
        and expected.strip(" ")
        and not (expected.startswith("`") or expected.endswith("`"))
    ):
        return expected[1:-1]
    return expected


def take_cell(text: str, start: int, value: str, *, table: bool = True) -> int:
    """Check the rendered cell at ``start`` shows ``value``; return its end.

    ``table`` is false for a finding bullet, whose span content is shown
    exactly as written. A value no code span can hold whole must show
    its placeholder; every other value must be a span that closes where
    cmark-gfm, reading the line from ``start``, would close it.
    """
    expected = expected_sanitised(value)
    placeholder = None
    if not expected:
        placeholder = EMPTY_VALUE
    elif "`" * MAX_FENCE in expected:
        placeholder = LONG_RUN_VALUE
    if placeholder is not None:
        if not text.startswith(placeholder, start):
            raise OracleFailure(f"{value!r} does not show {placeholder!r}")
        return start + len(placeholder)
    content, end = read_span(text, start)
    decoded = unescape_cell(content) if table else content
    if decoded != shown(value):
        raise OracleFailure(f"span at {start} shows {decoded!r}, not {value!r}")
    return end


def _borders(line: str) -> int:
    """Count the pipes in ``line`` that a GFM table would split on."""
    return len(re.findall(r"(?<!\\)\|", line))


def check_layout(summary: str, result: Result) -> list[str]:
    """Check line count, row borders and line breaks; return the lines."""
    require("\r" not in summary, "carriage return in summary")
    counts = (
        len(result.lint_findings),
        len(result.schema_errors),
        len(result.repository_errors),
    )
    expected = _BASE_LINES + sum(count + 3 for count in counts if count)
    require(summary.count("\n") == expected, f"{summary.count(chr(10))} lines")
    lines = summary.split("\n")
    for index in _TABLE:
        require(_borders(lines[index]) == 3, f"row {index} splits: {lines[index]!r}")
    return lines


def _row(line: str, label: str) -> int:
    prefix = f"| {label} | "
    require(line.startswith(prefix) and line.endswith(" |"), f"bad row {line!r}")
    return len(prefix)


def check_summary(result: Result, info_path: str, summary: object) -> None:
    """Check the rendered summary's layout and the value of every cell."""
    require(isinstance(summary, str), f"summary is {type(summary).__name__}")
    assert isinstance(summary, str)
    lines = check_layout(summary, result)
    for number, text in FIXED_LINES.items():
        require(lines[number] == text, f"line {number} is {lines[number]!r}")
    valid = not (
        any(item.level == "error" for item in result.lint_findings)
        or result.schema_errors
        or result.repository_errors
    )
    status = "**Result:** ✅ Valid" if valid else "**Result:** ❌ Invalid"
    require(lines[2] == status, f"status {lines[2]!r} for valid={valid}")

    line = lines[6]
    require(take_cell(line, _row(line, "File"), info_path) == len(line) - 2, line)
    line = lines[7]
    if result.project:
        end = take_cell(line, _row(line, "Project"), result.project)
        require(end == len(line) - 2, line)
    else:
        require(line == "| Project | _not resolved_ |", line)
    line = lines[8]
    position = _row(line, "Declared repositories")
    if not result.repositories:
        require(line[position:] == "_none declared_ |", line)
    for index, entry in enumerate(result.repositories):
        if index:
            if not line.startswith("<br>", position):
                raise OracleFailure(f"no <br> before entry {index}")
            position += len("<br>")
        position = take_cell(line, position, entry)
    if result.repositories:
        require(position == len(line) - 2, line)
    line = lines[9]
    if result.lint_checked:
        errors = sum(item.level == "error" for item in result.lint_findings)
        lead = (
            f"| YAML lint | {errors} error(s), "
            f"{len(result.lint_findings) - errors} warning(s); config "
        )
        require(line.startswith(lead), line)
        require(take_cell(line, len(lead), result.lint_config) == len(line) - 2, line)
    else:
        require(line == "| YAML lint | _skipped_ |", line)
    schema = str(len(result.schema_errors)) if result.parsed else NOT_RUN
    require(lines[10] == f"| Schema findings | {schema} |", lines[10])
    if not result.parsed:
        repository = NOT_RUN
    elif result.repository_checked:
        repository = f"{len(result.repository_errors)} finding(s)"
    else:
        repository = SKIPPED
    require(lines[11] == f"| Repository check | {repository} |", lines[11])

    index = 13
    for heading, items in (
        ("YAML lint", [describe_finding(item) for item in result.lint_findings]),
        ("Schema", result.schema_errors),
        ("Repository", result.repository_errors),
    ):
        if not items:
            continue
        section = lines[index : index + 2]
        require(section == [f"### {heading} findings", ""], f"section {section!r}")
        index += 2
        for item in items:
            line = lines[index]
            require(line.startswith("- "), f"bullet {line!r}")
            end = take_cell(line, 2, item, table=False)
            require(end == len(line), f"bullet {line!r}")
            index += 1
        require(lines[index] == "", f"no blank line after {heading} findings")
        index += 1


def expected_written(summary: str) -> bytes:
    """The bytes the summary file must hold for ``summary``.

    The file is UTF-8, a lone surrogate written as its backslash escape,
    and opened in text mode, so each newline is the platform's.
    """
    return summary.replace("\n", os.linesep).encode("utf-8", "backslashreplace")


def check_written(summary: str, written: bytes) -> None:
    """Check the summary file holds ``summary``, and its table still splits.

    The escape written for a lone surrogate could, in principle, change
    how a row splits, so the layout is read again from the file.
    """
    try:
        text = written.decode("utf-8")
    except UnicodeDecodeError as error:
        raise OracleFailure(f"summary file is not UTF-8: {error}") from None
    if written != expected_written(summary):
        raise OracleFailure("the summary file does not hold the summary rendered")
    lines = text.replace(os.linesep, "\n").split("\n")
    for index in _TABLE:
        require(_borders(lines[index]) == 3, f"written row {index}: {lines[index]!r}")
