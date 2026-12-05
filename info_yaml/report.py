# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Reporting layer: results, escaping, step outputs and the job summary.

Kept apart from the validation logic so that the checks stay readable as
checks. Everything here is concerned with getting a result safely across
the boundary into GitHub Actions, where values land in markdown tables,
workflow commands and ``GITHUB_OUTPUT`` records — three formats with
three different escaping rules, none of which the validator should have
to think about.
"""

from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass, field

# Control characters that would corrupt a job summary or an output record.
# Line breaks get their own handling; the rest simply go.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# cmark-gfm refuses a code span opened by more than this many backticks
# (MAXBACKTICKS in its inlines.c) and renders the text inside as Markdown.
MAX_FENCE = 80
# What the job summary shows for a value no code span can hold whole.
EMPTY_VALUE = "_empty_"
LONG_RUN_VALUE = f"_not shown: a run of {MAX_FENCE} or more backticks_"


@dataclass(frozen=True)
class LintFinding:
    """One yamllint problem, detached from yamllint's own types.

    ``rule`` is ``None`` for a syntax error, which yamllint reports
    without a rule identifier.
    """

    line: int
    column: int
    level: str
    rule: str | None
    message: str

    def describe(self) -> str:
        """Render as ``line:column [level] message (rule)``."""
        rule = f" ({self.rule})" if self.rule else ""
        return f"{self.line}:{self.column} [{self.level}] {self.message}{rule}"


@dataclass
class Result:
    """Outcome of a validation run."""

    project: str
    repositories: list[str] = field(default_factory=list)
    schema_errors: list[str] = field(default_factory=list)
    repository_errors: list[str] = field(default_factory=list)
    repository_checked: bool = True
    lint_findings: list[LintFinding] = field(default_factory=list)
    lint_checked: bool = True
    # The yamllint configuration applied: a workspace file name, or
    # 'default' when the workspace carries none.
    lint_config: str = "default"
    # False when the file did not parse, so the schema and repository
    # checks had nothing to examine.
    parsed: bool = True

    @property
    def lint_errors(self) -> list[LintFinding]:
        """Lint findings at ``error`` level; warnings do not fail a run."""
        return [item for item in self.lint_findings if item.level == "error"]

    @property
    def valid(self) -> bool:
        """True when no enabled check produced a failing finding."""
        return (
            not self.lint_errors
            and not self.schema_errors
            and not self.repository_errors
        )


def append_to_env_file(env_var: str, content: str) -> None:
    """Append content to a file named by an environment variable, if set.

    A name passed on the command line that is not valid UTF-8 reaches
    here holding lone surrogates, which strict UTF-8 cannot encode. They
    are written as backslash escapes, as the stdout report writes them,
    so the run still reports its verdict instead of a traceback.
    """
    path = os.environ.get(env_var)
    if not path:
        return
    with open(path, "a", encoding="utf-8", errors="backslashreplace") as handle:
        handle.write(content)


def escape_data(value: str) -> str:
    """Escape a GitHub Actions workflow-command message payload."""
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(value: str) -> str:
    """Escape a GitHub Actions workflow-command property value."""
    return escape_data(value).replace(":", "%3A").replace(",", "%2C")


def sanitise(value: str) -> str:
    """Flatten a value to a single line and drop control characters.

    Values reaching the job summary come from the repository under test.
    A newline inside one would end the markdown table row and let the
    remainder render as a heading, a list item or a fresh table, so the
    summary would report something the validator never found.
    """
    collapsed = value.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    return _CONTROL.sub("", collapsed)


def escape_table_cell(value: str) -> str:
    r"""Escape a value for a GFM table cell.

    GFM treats ``\|`` as an escaped pipe *even inside code spans*,
    because the table parser splits cells before inline parsing runs.
    That step removes only a backslash directly before a pipe, and a
    pipe after any backslash stays escaped, so every other backslash is
    left as written: doubling it would show doubled in the code span.
    """
    return sanitise(value).replace("|", "\\|")


def code_span(value: str) -> str:
    """Wrap a value in a CommonMark code span safe for embedded backticks.

    The delimiter uses one more backtick than the longest run in the value,
    with space padding when the value starts or ends with a backtick, so an
    arbitrary value cannot terminate the span early.
    """
    longest = max((len(run) for run in re.findall(r"`+", value)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if value.startswith("`") or value.endswith("`") else ""
    return f"{fence}{pad}{value}{pad}{fence}"


def _multiline(key: str, value: str, delimiter: str) -> list[str]:
    """Render one heredoc-delimited ``GITHUB_OUTPUT`` record."""
    return [f"{key}<<{delimiter}\n", (value + "\n") if value else "", f"{delimiter}\n"]


def write_outputs(result: Result) -> None:
    """Publish step outputs via ``GITHUB_OUTPUT`` (heredoc-safe).

    Every value derived from the repository uses the heredoc form, not
    only the list-shaped one. ``project`` can arrive from ``.gitreview``,
    whose INI syntax permits a multi-line value, and a newline in a
    single-line record would let it append further keys — ``valid`` among
    them, inverting the result a caller reads.

    The delimiter is randomised per run so no value can match it.
    """
    delimiter = f"ghadelim_info_yaml_{secrets.token_hex(16)}"
    lines = [
        f"valid={str(result.valid).lower()}\n",
        f"schema-error-count={len(result.schema_errors)}\n",
        f"lint-error-count={len(result.lint_errors)}\n",
        *_multiline("project", result.project, delimiter),
        *_multiline("repositories", "\n".join(result.repositories), delimiter),
    ]
    append_to_env_file("GITHUB_OUTPUT", "".join(lines))


def write_failure_outputs() -> None:
    """Publish outputs for a run that failed before it could evaluate.

    The documented contract says ``valid`` always carries a value. A
    caller using ``continue-on-error`` to branch on the result would
    otherwise read an empty string for a missing or malformed file, which
    is neither ``true`` nor ``false``.
    """
    delimiter = f"ghadelim_info_yaml_{secrets.token_hex(16)}"
    lines = [
        "valid=false\n",
        "schema-error-count=0\n",
        "lint-error-count=0\n",
        *_multiline("project", "", delimiter),
        *_multiline("repositories", "", delimiter),
    ]
    append_to_env_file("GITHUB_OUTPUT", "".join(lines))


def _summary_span(text: str) -> str:
    """Render escaped text as a code span, or a placeholder when none fits.

    An empty span is two bare backticks, which pair with the opening
    fence of a later span in the same cell and expose the text between
    as Markdown. A value holding a run of ``MAX_FENCE`` backticks needs
    a fence longer than cmark-gfm accepts. Neither can show as written,
    so each renders as a fixed placeholder.
    """
    if not text:
        return EMPTY_VALUE
    if "`" * MAX_FENCE in text:
        return LONG_RUN_VALUE
    return code_span(text)


def _cell(value: str) -> str:
    """Render a value as a table-safe code span."""
    return _summary_span(escape_table_cell(value))


def _finding(value: str) -> str:
    """Render a finding as a code span on its own bullet line.

    A finding quotes repository-controlled names, so rendering it as bare
    GFM would let ``![text](url)`` become an image and ``[text](url)`` a
    link in the job summary. A code span keeps it as the text it is. The
    bullet is not a table row, so no pipe or backslash is escaped: inside
    a code span CommonMark shows a backslash escape as written.
    """
    return _summary_span(sanitise(value))


def render_summary(result: Result, info_path: str) -> str:
    """Build a human-readable markdown summary block."""
    status = "✅ Valid" if result.valid else "❌ Invalid"
    repositories_cell = (
        "<br>".join(_cell(entry) for entry in result.repositories) or "_none declared_"
    )
    not_run = "_not run: the file is not valid YAML_"
    if not result.parsed:
        repository_check = not_run
    elif result.repository_checked:
        repository_check = f"{len(result.repository_errors)} finding(s)"
    else:
        repository_check = "_skipped_"
    if result.lint_checked:
        warnings = len(result.lint_findings) - len(result.lint_errors)
        lint_check = (
            f"{len(result.lint_errors)} error(s), {warnings} warning(s); "
            f"config {_cell(result.lint_config)}"
        )
    else:
        lint_check = "_skipped_"
    schema_check = str(len(result.schema_errors)) if result.parsed else not_run
    rows = [
        "## 📋 INFO.yaml Validation",
        "",
        f"**Result:** {status}",
        "",
        "| Property | Value |",
        "| --- | --- |",
        f"| File | {_cell(info_path)} |",
        f"| Project | {_cell(result.project) if result.project else '_not resolved_'} |",
        f"| Declared repositories | {repositories_cell} |",
        f"| YAML lint | {lint_check} |",
        f"| Schema findings | {schema_check} |",
        f"| Repository check | {repository_check} |",
        "",
    ]
    if result.lint_findings:
        rows.extend(["### YAML lint findings", ""])
        rows.extend(f"- {_finding(item.describe())}" for item in result.lint_findings)
        rows.append("")
    if result.schema_errors:
        rows.extend(["### Schema findings", ""])
        rows.extend(f"- {_finding(item)}" for item in result.schema_errors)
        rows.append("")
    if result.repository_errors:
        rows.extend(["### Repository findings", ""])
        rows.extend(f"- {_finding(item)}" for item in result.repository_errors)
        rows.append("")
    return "\n".join(rows) + "\n"
