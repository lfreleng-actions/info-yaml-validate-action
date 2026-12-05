# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Fuzz the escaping that carries results into GitHub Actions.

Run from the repository root, with Atheris installed::

    python fuzz/fuzz_report.py -max_total_time=60

An input is a flags byte followed by fields separated by
``support.SEPARATOR``: the file path, the project, the lint
configuration name, then any number of findings. Each finding opens with
a kind byte choosing a declared repository, a schema finding, a
repository finding or a lint finding, with the lint level and rule taken
from the same byte. Every value keeps undecodable bytes as lone
surrogates, as ``argv`` and the environment carry them on POSIX.

The contracts checked, in the code's own words:

- ``escape_data`` and ``escape_property`` escape a workflow-command
  payload and property: no line break, and no ':' or ',' in a property,
  survives, and the runner's single-pass unescape restores the value.
- ``sanitise`` flattens "a value to a single line" and drops "control
  characters"; the expected result is computed here character by
  character.
- ``escape_table_cell`` escapes pipes, so no value can split a cell,
  and GFM, which removes only a backslash directly before a pipe, reads
  the cell back as the sanitised value, other backslashes included.
- ``code_span`` uses "one more backtick than the longest run in the
  value, with space padding when the value starts or ends with a
  backtick, so an arbitrary value cannot terminate the span early".
- ``render_summary`` keeps every table row at three cell borders and
  every finding on its own line, and each cell and bullet reads back as
  the value it was given, judged against a result the renderer never
  saw. The summary written through
  ``append_to_env_file`` holds exactly that summary, as UTF-8.

Two renderings are accepted as they stand: ``code_span`` renders an
empty value as two bare backticks, and CommonMark strips one space from
each end of a span that both starts and ends with one. The summary shows
a placeholder for a value that is empty or holds a run of 80 backticks,
which cmark-gfm cannot hold in a code span.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fuzz.summary import (  # noqa: E402
    check_summary,
    check_written,
    describe_finding,
    expected_sanitised,
    unescape_cell,
)
from fuzz.support import (  # noqa: E402
    SEPARATOR,
    OracleFailure,
    as_os_text,
    fuzz_argv,
    require,
)
from info_yaml.report import (  # noqa: E402
    LintFinding,
    Result,
    append_to_env_file,
    code_span,
    escape_data,
    escape_property,
    escape_table_cell,
    render_summary,
    sanitise,
)

_DATA_CODES = {"25": "%", "0D": "\r", "0A": "\n"}
_PROPERTY_CODES = {**_DATA_CODES, "3A": ":", "2C": ","}


def check_escape(value: str, escaped: object, *, prop: bool) -> None:
    """Check an escaped workflow-command payload or property."""
    require(isinstance(escaped, str), f"escaped is {type(escaped).__name__}")
    assert isinstance(escaped, str)
    codes = _PROPERTY_CODES if prop else _DATA_CODES
    forbidden = "\r\n:," if prop else "\r\n"
    require(
        not any(char in escaped for char in forbidden),
        f"unescaped delimiter in {escaped!r}",
    )
    decoded: list[str] = []
    index = 0
    while index < len(escaped):
        char = escaped[index]
        if char == "%":
            code = escaped[index + 1 : index + 3]
            if code not in codes:
                raise OracleFailure(f"stray '%' in {escaped!r}")
            decoded.append(codes[code])
            index += 3
        else:
            decoded.append(char)
            index += 1
    require("".join(decoded) == value, f"{escaped!r} does not decode to {value!r}")


def check_sanitise(value: str, actual: object) -> None:
    """Check ``sanitise`` against the character-by-character model."""
    expected = expected_sanitised(value)
    require(actual == expected, f"sanitise({value!r}) gave {actual!r}")


def check_table_cell(value: str, cell: object) -> None:
    """Check that a table cell cannot split and reads back as the value."""
    require(isinstance(cell, str), f"cell is {type(cell).__name__}")
    assert isinstance(cell, str)
    decoded = unescape_cell(cell)
    require(decoded == expected_sanitised(value), f"{cell!r} reads as {decoded!r}")


def check_code_span(value: str, span: object) -> None:
    """Check that ``value`` sits whole inside the span ``code_span`` built."""
    require(isinstance(span, str), f"span is {type(span).__name__}")
    assert isinstance(span, str)
    if not value:
        require(span == "``", f"empty value renders as {span!r}")
        return
    longest = max((len(run) for run in re.findall(r"`+", value)), default=0)
    fence = "`" * (longest + 1)
    require(
        span.startswith(fence) and span.endswith(fence) and len(span) >= 2 * len(fence),
        f"{span!r} is not fenced with {fence!r}",
    )
    require(span[len(fence) : len(fence) + 1] != "`", f"{span!r} opens wider")
    require(span[-len(fence) - 1 : -len(fence)] != "`", f"{span!r} closes wider")
    inner = span[len(fence) : -len(fence)]
    runs = [len(run) for run in re.findall(r"`+", inner)]
    require(len(fence) not in runs, f"{span!r} closes early")
    padded = value.startswith("`") or value.endswith("`")
    expected = f" {value} " if padded else value
    require(inner == expected, f"{span!r} holds {inner!r}, not {expected!r}")


def build(data: bytes) -> tuple[Result, str]:
    """Map an input to a result and the file path it reports on."""
    flags = data[0] if data else 0
    fields = data[1:].split(SEPARATOR)
    fields += [b""] * (3 - len(fields))
    result = Result(
        project=as_os_text(fields[1]),
        parsed=bool(flags & 1),
        repository_checked=bool(flags & 2),
        lint_checked=bool(flags & 4),
        lint_config=as_os_text(fields[2]),
    )
    for raw in fields[3:]:
        kind = raw[0] if raw else 0
        text = as_os_text(raw[1:])
        choice = kind % 4
        if choice == 0:
            result.repositories.append(text)
        elif choice == 1:
            result.schema_errors.append(text)
        elif choice == 2:
            result.repository_errors.append(text)
        else:
            result.lint_findings.append(
                LintFinding(
                    line=len(text),
                    column=kind,
                    level="error" if kind & 4 else "warning",
                    rule=None if kind & 8 else f"rule{kind >> 4}",
                    message=text,
                )
            )
    return result, as_os_text(fields[0])


_SCRATCH: list[str] = []


def _summary_file() -> Path:
    """A scratch file for the summary, made once per process."""
    if not _SCRATCH:
        _SCRATCH.append(tempfile.mkdtemp(prefix="fuzz-report-"))
    return Path(_SCRATCH[0]) / "summary.md"


def write_summary(summary: str) -> bytes:
    """Write ``summary`` as the action does and return the bytes written."""
    path = _summary_file()
    path.write_bytes(b"")
    previous = os.environ.get("GITHUB_STEP_SUMMARY")
    os.environ["GITHUB_STEP_SUMMARY"] = str(path)
    try:
        append_to_env_file("GITHUB_STEP_SUMMARY", summary)
    finally:
        if previous is None:
            del os.environ["GITHUB_STEP_SUMMARY"]
        else:
            os.environ["GITHUB_STEP_SUMMARY"] = previous
    return path.read_bytes()


def test_one_input(data: bytes) -> None:
    """Run one input through the escaping functions and the summary."""
    result, info_path = build(data)
    values = [
        info_path,
        result.project,
        result.lint_config,
        *result.repositories,
        *result.schema_errors,
        *result.repository_errors,
        *(describe_finding(item) for item in result.lint_findings),
    ]
    for value in values:
        check_escape(value, escape_data(value), prop=False)
        check_escape(value, escape_property(value), prop=True)
        check_sanitise(value, sanitise(value))
        check_table_cell(value, escape_table_cell(value))
        check_code_span(value, code_span(value))
    # The renderer gets a result of its own, built from the same input,
    # so one that changes its input cannot hide a value from the oracle.
    rendered, _ = build(data)
    summary = render_summary(rendered, info_path)
    check_summary(result, info_path, summary)
    check_written(summary, write_summary(summary))


def _seed(flags: int, *fields: bytes) -> bytes:
    return bytes([flags]) + SEPARATOR.join(fields)


SEEDS: dict[str, bytes] = {
    "valid": _seed(7, b"INFO.yaml", b"example", b"default", b"\x00example"),
    "nothing": b"",
    "unparsed": _seed(0, b"INFO.yaml", b"", b".yamllint"),
    "pipes": _seed(7, b"a\\|b\\", b"p|q", b"c\\", b"\x00x\\", b"\x01|\\|"),
    "backslashes": _seed(7, b"a\\b", b"c\\\\d", b"\\", b"\x00\\\\|", b"\x00e\\\\\\f|"),
    "backticks": _seed(7, b"`a`", b"``b", b"c```", b"\x00`", b"\x02a``b`"),
    "line-breaks": _seed(
        6, b"a\r\nb\rc\nd", b"%0A\n::error::x", b"\t\x00\x1f\x7f", b"\x03x\ny"
    ),
    "surrogates": _seed(7, b"\xff", b"\xed\xa0\x80", b"\x80|", b"\x00\xfe\\"),
    "spaces": _seed(7, b" a ", b"  ", b" `", b"\x00 b ", b"\x00"),
    "findings": _seed(
        7,
        b"INFO.yaml",
        b"example",
        b"default",
        b"\x07too many spaces",
        b"\x0bsyntax (syntax)",
        b"\x01'x' is a required property",
        b"\x02entry <br> | y",
        b"\x00",
    ),
    "properties": _seed(7, b"a:b,c%3A", b"%25", b"%"),
    "bullets": _seed(
        7, b"INFO.yaml", b"example", b"default", b"\x01a|b", b"\x02c\\", b"\x03d\\|e"
    ),
    "empty-entry": _seed(
        7, b"", b"p", b"default", b"\x00", b"\x00`![x](https://x.test)", b"\x01"
    ),
    "long-backticks": _seed(
        7,
        b"`" * 80 + b"![x](https://x.test)",
        b"`" * 79 + b"![x](https://x.test)",
        b"default",
        b"\x00" + b"`" * 80 + b"x",
        b"\x00" + b"`" * 79,
        b"\x01" + b"`" * 81,
    ),
}


def main() -> None:
    """Fuzz ``test_one_input`` from the seeds, or replay named inputs."""
    import atheris  # pyright: ignore[reportMissingImports]

    atheris.instrument_all()
    atheris.Setup(fuzz_argv(sys.argv, SEEDS), test_one_input)
    atheris.Fuzz()


__all__ = ["OracleFailure", "SEEDS", "main", "test_one_input"]

if __name__ == "__main__":
    main()
