# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Fuzz the yamllint report parser and the ``extends`` containment check.

Run from the repository root, with Atheris installed::

    python fuzz/fuzz_lint.py -max_total_time=60

An input is yamllint's standard output and an ``extends`` value,
separated by ``support.SEPARATOR``. The output is decoded as ``lint_yaml``
decodes it, with replacement; the name keeps undecodable bytes as lone
surrogates. Nothing here runs yamllint or touches the filesystem.

The contracts checked, in the code's own words:

- ``_parse_report`` splits "parsable output into findings, plus any text
  left unparsed". Each finding is a record of ``path:line:column:
  [level] message (rule)``, with ``level`` ``error`` or ``warning``; a
  syntax error "carries the literal '(syntax)'", which "is kept in the
  message" while ``rule`` is ``None``. What does not close a record "is
  reported as unreadable rather than guessed at": every non-blank line
  of the output is accounted for, by a finding or by the remainder.
  A line or column runs to at most 640 digits, as many as ``int()``
  converts under any digit limit; a longer one at the earliest location
  on a line opens no record, and is never read as part of the path.
  Findings are the records at the head of the output, blank lines
  apart, in order: each opens with the earliest location and level on
  its first line, which give its line, column and level, and runs to
  the first line where its text after the level ends in a space and a
  parenthesised rule identifier. The remainder is the record at the
  next non-blank line after them, and it is one that never closes: its
  first line holds no location and level, or no line of its text after
  them ends that way.
- ``_leaves_bundled_dir`` tells "Whether yamllint's bundled lookup for
  ``name`` lands outside ``conf_dir``". The join is lexical, so the
  answer is derived here from the separators each path flavour honours,
  and both flavours are checked on every platform.
- ``_is_builtin_lint_config`` treats any name holding a '/' as a path
  and returns ``False``; "A name whose lookup would leave that directory
  is refused outright" with ``InfoYamlError``; any other name is bundled
  exactly when it is in ``BUNDLED_LINT_CONFIGS``.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fuzz.support import (  # noqa: E402
    SEPARATOR,
    OracleFailure,
    as_file_text,
    as_os_text,
    fuzz_argv,
    require,
    split_fields,
)
from info_yaml.lint import (  # noqa: E402
    _is_builtin_lint_config,  # pyright: ignore[reportPrivateUsage]
    _leaves_bundled_dir,  # pyright: ignore[reportPrivateUsage]
    _parse_report,  # pyright: ignore[reportPrivateUsage]
)
from info_yaml.report import LintFinding  # noqa: E402
from info_yaml.workspace import InfoYamlError  # noqa: E402

# yamllint's bundled configurations that 'extends' may name, restated.
BUNDLED = ("default", "relaxed")
LEVELS = ("error", "warning")
RULE_CHARACTERS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-")
SYNTAX_SUFFIX = " (syntax)"
POSIX_CONF = PurePosixPath("yamllint", "conf")
WINDOWS_CONF = PureWindowsPath("yamllint", "conf")
# A record's location and level, after the shortest path that leads to
# them on its first line; and a line that ends in a rule identifier. A
# line or column holds at most 640 digits, as many as int() converts
# under any digit limit; a longer one at the earliest location opens no
# record, rather than passing into the path ahead of a later location.
_OPENER = re.compile(
    r"[^\n]*?:(?P<line>\d+):(?P<column>\d+): \[(?P<level>error|warning)\] "
)
_CLOSES = re.compile(r" \([a-z0-9-]+\)\Z")
MAX_DIGITS = 640


def _opener(framed: str, position: int) -> re.Match[str] | None:
    """The location and level a record at ``position`` opens with, if any."""
    match = _OPENER.match(framed, position)
    if match is None or max(len(match["line"]), len(match["column"])) > MAX_DIGITS:
        return None
    return match


def _next_record(framed: str, position: int) -> int:
    """Where the first non-blank line at or after ``position`` starts."""
    while True:
        end = framed.find("\n", position)
        if end < 0 or framed[position:end].strip():
            return position
        position = end + 1


def _non_blank(lines: list[str]) -> int:
    """How many of ``lines`` the parser would not skip as blank."""
    return sum(1 for line in lines if line.strip())


def _record_lines(finding: LintFinding) -> int:
    """Non-blank lines the record behind ``finding`` occupied.

    The first line carries the location and level, and the last the rule,
    so both are non-blank; between them sit the message's own lines.
    """
    segments = finding.message.split("\n")
    if len(segments) == 1:
        return 1
    return 2 + _non_blank(segments[1:-1])


def check_report(stdout: str, findings: object, unparsed: object) -> None:
    """Check ``_parse_report(stdout)`` returned ``(findings, unparsed)``.

    Each finding must be the whole record at the next non-blank line: its
    first line opens with the earliest location and level on that line,
    and the record ends at the first line that would close it. The
    remainder must be a record that no such line closes.
    """
    lines = stdout.splitlines()
    joined = "\n".join(lines)
    framed = f"{joined}\n"
    if not isinstance(findings, list):
        raise OracleFailure(f"findings are not a list: {findings!r}")
    position = 0
    accounted = 0
    for finding in findings:
        require(isinstance(finding, LintFinding), f"not a LintFinding: {finding!r}")
        require(finding.level in LEVELS, f"level {finding.level!r} is not known")
        require(
            type(finding.line) is int and finding.line >= 0,
            f"line {finding.line!r} is not a non-negative integer",
        )
        require(
            type(finding.column) is int and finding.column >= 0,
            f"column {finding.column!r} is not a non-negative integer",
        )
        if finding.rule is None:
            require(
                finding.message.endswith(SYNTAX_SUFFIX),
                f"a rule-less finding does not end in (syntax): {finding.message!r}",
            )
            text = finding.message
        else:
            require(
                finding.rule != "syntax"
                and bool(finding.rule)
                and set(finding.rule) <= RULE_CHARACTERS,
                f"rule {finding.rule!r} is not a rule identifier",
            )
            text = f"{finding.message} ({finding.rule})"
        position = _next_record(framed, position)
        opener = _opener(framed, position)
        require(opener is not None, f"no record opens where {text!r} should")
        assert opener is not None
        require(
            (int(opener["line"]), int(opener["column"]), opener["level"])
            == (finding.line, finding.column, finding.level),
            f"record opens {opener.group()!r}, not the location and level of "
            f"{finding!r}",
        )
        require(
            framed.startswith(f"{text}\n", opener.end()),
            f"finding {text!r} is not the rest of its record",
        )
        require(
            not any(_CLOSES.search(segment) for segment in text.split("\n")[:-1]),
            f"finding {text!r} runs past a line that closes its record",
        )
        position = opener.end() + len(text) + 1
        accounted += _record_lines(finding)
    if unparsed is not None:
        if not isinstance(unparsed, str):
            raise OracleFailure(f"remainder is not text: {unparsed!r}")
        rest = unparsed.split("\n")
        require(bool(rest[0].strip()), "the remainder starts with a blank line")
        start = len(joined) - len(unparsed)
        require(
            joined.endswith(unparsed) and start == _next_record(framed, position),
            "the remainder is not the tail of the output after the findings",
        )
        opener = _opener(framed, start)
        if opener is not None:
            require(
                not any(
                    _CLOSES.search(s)
                    for s in unparsed[opener.end() - start :].split("\n")
                ),
                f"the remainder opens a record that closes: {rest[0]!r}",
            )
        accounted += _non_blank(rest)
    require(
        accounted == _non_blank(lines),
        f"{accounted} of {_non_blank(lines)} non-blank line(s) accounted for",
    )


def leaves_posix(name: str) -> bool:
    """Whether ``conf/<name>.yaml`` leaves ``conf`` under POSIX rules."""
    target = f"{name}.yaml"
    if target.startswith("/"):
        return True
    return len([part for part in target.split("/") if part not in ("", ".")]) != 1


def leaves_windows(name: str) -> bool:
    """Whether ``conf\\<name>.yaml`` leaves ``conf`` under Windows rules.

    Either slash separates, a leading one roots the path, and a colon in
    the second place makes the first character a drive, which the
    stand-in directory lacks.
    """
    target = f"{name}.yaml"
    if target[0] in "\\/" or target[1:2] == ":":
        return True
    parts = target.replace("\\", "/").split("/")
    return len([part for part in parts if part not in ("", ".")]) != 1


def check_leaves(name: str, conf: PurePath, expected: bool, actual: object) -> None:
    """Check ``_leaves_bundled_dir(name, conf)`` against the expected answer."""
    require(
        actual is expected,
        f"_leaves_bundled_dir({name!r}, {conf!r}) gave {actual!r}, not {expected!r}",
    )


def check_builtin(name: str, leaves: bool, actual: object, refused: bool) -> None:
    """Check ``_is_builtin_lint_config(name)`` on this host.

    ``leaves`` is the expected lookup verdict for the host's flavour;
    ``refused`` is whether the call raised ``InfoYamlError``.
    """
    if "/" in name:
        require(not refused and actual is False, f"path {name!r} was not a path")
    elif leaves:
        require(refused, f"escaping name {name!r} was not refused")
    else:
        require(
            not refused and actual is (name in BUNDLED),
            f"name {name!r} gave {'a refusal' if refused else repr(actual)}",
        )


def test_one_input(data: bytes) -> None:
    """Parse one report and check one ``extends`` value."""
    report_bytes, name_bytes = split_fields(data, 2)
    stdout = as_file_text(report_bytes)
    findings, unparsed = _parse_report(stdout)
    check_report(stdout, findings, unparsed)

    name = as_os_text(name_bytes)
    check_leaves(
        name, POSIX_CONF, leaves_posix(name), _leaves_bundled_dir(name, POSIX_CONF)
    )
    check_leaves(
        name,
        WINDOWS_CONF,
        leaves_windows(name),
        _leaves_bundled_dir(name, WINDOWS_CONF),
    )
    host_leaves = leaves_windows(name) if os.name == "nt" else leaves_posix(name)
    try:
        actual: object = _is_builtin_lint_config(name)
    except InfoYamlError:
        check_builtin(name, host_leaves, None, refused=True)
    else:
        check_builtin(name, host_leaves, actual, refused=False)


def _seed(report: bytes, name: bytes) -> bytes:
    return report + SEPARATOR + name


# A record that never closes, long enough for the parser's re-matching of
# a growing record to show in the time it takes.
_UNCLOSED = b"INFO.yaml:1:1: [error] " + b"a:1:1: [error] (x" * 200 + b"\n"
_UNCLOSED += b"key: value (unclosed\n" * 2000

SEEDS: dict[str, bytes] = {
    "report": _seed(
        b'INFO.yaml:1:1: [warning] missing document start "---" (document-start)\n'
        b"INFO.yaml:3:81: [error] line too long (90 > 80 characters) (line-length)\n",
        b"default",
    ),
    "syntax": _seed(
        b"INFO.yaml:2:1: [error] syntax error: expected <block end>, but found"
        b" '-' (syntax)\n",
        b"relaxed",
    ),
    "multi-line": _seed(
        b'INFO.yaml:4:1: [error] duplication of key "a\n\n  b" in mapping'
        b" (key-duplicates)\n",
        b"../outside",
    ),
    "early-close": _seed(
        b'INFO.yaml:4:1: [error] duplication of key "a (word)\nb" in mapping'
        b" (key-duplicates)\n",
        b"/etc/passwd",
    ),
    "blank-and-crlf": _seed(
        b"\r\n\r\nINFO.yaml:1:3: [warning] too many spaces (colons)\r\n\r\n"
        b"INFO.yaml:9:1: [warning] text (syntax)\r\n",
        b"C:base",
    ),
    # The space before the rule is the one after the level, so no message
    # sits between them and the record cannot close on this line.
    "no-message": _seed(b"INFO.yaml:1:1: [error] (colons)\n", b"default"),
    "path-echo": _seed(
        b"x[error] a (b):1:1: [error] a (b)\nINFO.yaml:2:1: [error] a (b) c (d)\n",
        b"default",
    ),
    "garbage": _seed(b"Traceback (most recent call last):\n  oops\n", b"..\\up"),
    # Past the digits int() converts, a location opens no record, so it
    # and everything after it is the remainder.
    "long-location": _seed(
        b"INFO.yaml:1:" + b"9" * 640 + b": [error] at the bound (colons)\n"
        b"INFO.yaml:" + b"9" * 5000 + b":1: [error] past it (colons)\n"
        b"INFO.yaml:2:1: [error] after it (colons)\n",
        b"default",
    ),
    # The oversized location must not pass into the path, leaving the
    # warning after it to open the record.
    "long-location-path": _seed(
        b"INFO.yaml:" + b"9" * 641 + b":1: [error] b:2:1: [warning] m (colons)\n",
        b"default",
    ),
    "digits": _seed(
        b"INFO.yaml:\xd9\xa3:\xef\xbc\x91: [error] wide digits (truthy)\n",
        b"\\\\server\\share",
    ),
    "names": _seed(b"", b"./default"),
    "surrogate": _seed(b"\x00\n\x85\xff", b"\xff\xfe"),
    "unclosed": _seed(_UNCLOSED, b"a" * 4096),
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
