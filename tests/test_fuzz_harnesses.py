# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Replay the fuzz harnesses' seeds and check their oracles can fail.

The harnesses under ``fuzz/`` import the fuzzing engine only when run,
so this runs without it. The negative controls feed each oracle a result
the code under test must never return; an oracle that accepted one could
not catch the defect it exists for.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any
from unittest import mock

import pytest
import yaml

from fuzz import (
    display,
    fuzz_checks,
    fuzz_lint,
    fuzz_report,
    measure,
    summary,
    unchanged,
)
from fuzz.support import SEPARATOR, OracleFailure, fuzz_argv
from info_yaml.report import (
    LONG_RUN_VALUE,
    LintFinding,
    Result,
    code_span,
    render_summary,
)
from info_yaml.workspace import InfoYamlError

HARNESSES = (fuzz_checks, fuzz_lint, fuzz_report)


@pytest.mark.parametrize(
    ("harness", "name"),
    [
        pytest.param(harness, name, id=f"{harness.__name__.split('.')[-1]}-{name}")
        for harness in HARNESSES
        for name in harness.SEEDS
    ],
)
def test_seed_passes_its_harness(harness: Any, name: str) -> None:
    harness.test_one_input(harness.SEEDS[name])


_FINDING = LintFinding(line=1, column=1, level="error", rule="colons", message="m")
_REPORT = "a.yaml:1:1: [error] m (colons)\n"


def _wrong_summary() -> None:
    result = Result(project="p|q")
    summary.check_summary(result, "a", "| File | `a` |\n")


def _doubled_backslash_cell() -> None:
    result = Result(project="a\\b")
    rendered = render_summary(result, "f")
    wrong = rendered.replace("| `a\\b` |", "| `a\\\\b` |")
    assert wrong != rendered
    summary.check_summary(result, "f", wrong)


def _escaped_bullet() -> None:
    result = Result(project="p", schema_errors=["a|b"])
    rendered = render_summary(result, "a")
    wrong = rendered.replace("- `a|b`", "- `a\\|b`")
    assert wrong != rendered
    summary.check_summary(result, "a", wrong)


def _empty_entry_pairs() -> None:
    result = Result(project="p", repositories=["", "`![x](https://x.test)"])
    rendered = render_summary(result, "a")
    wrong = rendered.replace("_empty_<br>", "``<br>")
    assert wrong != rendered
    summary.check_summary(result, "a", wrong)


def _fence_too_long() -> None:
    value = "`" * 80 + "![x](https://x.test)"
    result = Result(project=value)
    rendered = render_summary(result, "a")
    wrong = rendered.replace(LONG_RUN_VALUE, code_span(value))
    assert wrong != rendered
    summary.check_summary(result, "a", wrong)


def _summary_row_changed(result: Result, row: str, wrong: str) -> None:
    """A summary whose row ``row`` shows ``wrong``, all else as rendered."""
    rendered = render_summary(result, "a")
    lines = rendered.split("\n")
    index = next(n for n, line in enumerate(lines) if line.startswith(f"| {row} | "))
    lines[index] = f"| {row} | {wrong} |"
    changed = "\n".join(lines)
    assert changed != rendered
    summary.check_summary(result, "a", changed)


def _heading_changed() -> None:
    result = Result(project="p", schema_errors=["s"])
    rendered = render_summary(result, "a")
    wrong = rendered.replace("### Schema findings", "### Repository findings")
    assert wrong != rendered
    summary.check_summary(result, "a", wrong)


# Each long enough that MAX_EXPANDED_TEXT counts it past the bound, or to it.
_PAST_TEXT = "x" * (measure.MAX_EXPANDED_TEXT + 1)
_AT_TEXT = ["x" * (measure.MAX_EXPANDED_TEXT - 1), "x"]


def _cleared_in_place() -> None:
    """An extractor that empties the declared list and reports nothing."""
    document: dict[str, Any] = {"repositories": ["a", "b"]}
    declared = fuzz_checks.declared_repositories(document)
    document["repositories"].clear()
    fuzz_checks.check_extraction(document, declared, [], [])


def _document_changed() -> None:
    """An extractor that returns the entries but empties the document."""
    entries = ["a", "b"]
    document: dict[str, Any] = {"repositories": entries}
    declared = fuzz_checks.declared_repositories(document)
    document["repositories"] = []
    fuzz_checks.check_extraction(document, declared, entries, [])


def _written_cell_changed() -> None:
    """A writer that corrupts a cell, keeping the layout."""
    rendered = render_summary(Result(project="original"), "a")
    wrong = rendered.replace("`original`", "`wrong`")
    assert wrong != rendered
    summary.check_written(rendered, summary.expected_written(wrong))


_VALID_PATH = Path(__file__).with_name("fixtures").joinpath("valid", "INFO.yaml")
_VALID_DOCUMENT = yaml.safe_load(_VALID_PATH.read_text())


def _validator_fixes_document() -> None:
    """A validator that makes an invalid project valid and reports nothing."""

    def fixing(document: dict[str, Any], _schema: Any) -> list[str]:
        document["project"] = "example-project"
        return []

    text = _VALID_PATH.read_bytes()
    invalid = text.replace(b'project: "example-project"', b"project: 42")
    assert invalid != text
    with mock.patch.object(fuzz_checks, "validate_schema", fixing):
        fuzz_checks.test_one_input(invalid + SEPARATOR + b"example-project")


def _validator_rewrites_project(text: bytes, replacement: Any) -> None:
    """A validator that rewrites the project and reports it as rewritten.

    Its findings agree with the document it leaves, so only the check
    that the document still equals a second parse can catch it.
    """

    def rewriting(document: dict[str, Any], _schema: Any) -> list[str]:
        document["project"] = replacement
        return [f"project: {replacement!r} is not of type 'string'"]

    with mock.patch.object(fuzz_checks, "validate_schema", rewriting):
        fuzz_checks.test_one_input(text + SEPARATOR + b"example")


def _validator_rewrites_then_refuses() -> None:
    """A validator that rewrites the project, then refuses the document.

    The document is too large to check, so the refusal is justified, and
    the repository checks read only the repositories.
    """

    def refusing(document: dict[str, Any], _schema: Any) -> list[str]:
        document["project"] = "rewritten"
        raise InfoYamlError("too large")

    data = fuzz_checks.SEEDS["alias-ladder"]
    with mock.patch.object(fuzz_checks, "validate_schema", refusing):
        fuzz_checks.test_one_input(data)


def _validator_returns_none() -> None:
    """A validator that returns nothing for a document it must refuse."""

    def silent(_document: Any, _schema: Any) -> None:
        return None

    data = fuzz_checks.SEEDS["alias-ladder"]
    with mock.patch.object(fuzz_checks, "validate_schema", silent):
        fuzz_checks.test_one_input(data)


def _extractor_changes_nested_entry() -> None:
    """An extractor that rewrites a value inside an entry it returns."""
    real = fuzz_checks.extract_repositories

    def rewriting(document: Any) -> tuple[list[Any], list[str]]:
        entries, structural = real(document)
        entries[0][0] = 43
        return entries, structural

    with mock.patch.object(fuzz_checks, "extract_repositories", rewriting):
        fuzz_checks.test_one_input(b"repositories: [[42]]\n" + SEPARATOR + b"p")


def _renderer_clears_findings() -> None:
    """A renderer that empties the result's schema findings first."""

    def clearing(result: Result, info_path: str) -> str:
        result.schema_errors.clear()
        return render_summary(result, info_path)

    data = bytes([7]) + SEPARATOR.join([b"a", b"p", b"default", b"\x01problem"])
    with mock.patch.object(fuzz_report, "render_summary", clearing):
        fuzz_report.test_one_input(data)


def _describe_drops_message() -> None:
    """A finding description that loses the message, used by the renderer."""

    def truncated(item: LintFinding) -> str:
        return f"{item.line}:{item.column} [{item.level}]"

    data = bytes([7]) + SEPARATOR.join([b"a", b"p", b"default", b"\x07message"])
    with mock.patch.object(LintFinding, "describe", truncated):
        fuzz_report.test_one_input(data)


_NOT_A_STRING = (
    "declared repository entry {} is not a string; every entry must name a repository"
)
_MISMATCH = "declared repository '{}' is neither the project '{}' nor an ancestor of it"


def _entry_in_itself_misshown() -> None:
    """``repr`` shows a list met again inside itself as ``[...]``."""
    entry: list[Any] = []
    entry.append(entry)
    fuzz_checks.check_repository_findings([entry], "p", [_NOT_A_STRING.format("[[]]")])


def _schema_findings(changes: dict[str, Any], findings: list[str]) -> None:
    """Check ``findings`` for the valid fixture with ``changes`` made."""
    fuzz_checks.check_schema_findings({**_VALID_DOCUMENT, **changes}, findings)


def _lead(**changes: Any) -> dict[str, Any]:
    return {"project_lead": {**_VALID_DOCUMENT["project_lead"], **changes}}


def _tracker(url: str) -> dict[str, Any]:
    return {"issue_tracking": {**_VALID_DOCUMENT["issue_tracking"], "url": url}}


NEGATIVE_CONTROLS: dict[str, Callable[[], None]] = {
    "property-type-finding-dropped": lambda: _schema_findings({"project": 42}, []),
    "enum-finding-dropped": lambda: _schema_findings(
        {"lifecycle_state": "Retired"}, []
    ),
    "user-type-finding-dropped": lambda: _schema_findings({"project_lead": "x"}, []),
    "nested-type-finding-dropped": lambda: _schema_findings(_lead(name=1), []),
    "email-finding-dropped": lambda: _schema_findings(_lead(email="ada"), []),
    "timezone-finding-dropped": lambda: _schema_findings(_lead(timezone="utc"), []),
    "committer-finding-dropped": lambda: _schema_findings({"committers": [1]}, []),
    "valid-property-refused": lambda: _schema_findings(
        {}, ["project: 'example-project' is not of type 'string'"]
    ),
    "extra-key-unlisted": lambda: _schema_findings(
        _lead(extra=1, other=2),
        [
            "project_lead: Additional properties are not allowed ('extra' was unexpected)"
        ],
    ),
    "extras-at-wrong-path": lambda: _schema_findings(
        _lead(extra=1),
        ["tsc: Additional properties are not allowed ('extra' was unexpected)"],
    ),
    "repeated-nan-extra-added": lambda: _schema_findings(
        {
            "project_lead": {
                **_VALID_DOCUMENT["project_lead"],
                float("nan"): 1,
                float("nan"): 2,
            }
        },
        [
            "project_lead: Additional properties are not allowed "
            "(nan, nan, nan were unexpected)"
        ],
    ),
    "url-without-scheme-accepted": lambda: _schema_findings(_tracker("jira"), []),
    "plain-uri-refused": lambda: _schema_findings(
        _tracker("https://a.example/b"),
        ["issue_tracking.url: 'https://a.example/b' is not a 'uri'"],
    ),
    "schema-findings-not-a-list": lambda: fuzz_checks.check_schema_findings({}, None),
    "schema-findings-miss-a-key": lambda: fuzz_checks.check_schema_findings({}, []),
    "scalar-drew-findings": lambda: fuzz_checks.check_schema_findings(1, ["x"]),
    "shallow-document-refused": lambda: fuzz_checks.check_schema_refusal([[1]]),
    "shallow-small-document-refused": lambda: fuzz_checks.check_schema_refusal(
        [[1]] * 1000
    ),
    "long-text-checked": lambda: fuzz_checks.check_schema_findings([_PAST_TEXT], []),
    "long-int-text-checked": lambda: fuzz_checks.check_schema_findings(
        [1 << (3 * measure.MAX_EXPANDED_TEXT + 3)], []
    ),
    "text-at-bound-refused": lambda: fuzz_checks.check_schema_refusal(_AT_TEXT),
    "entries-altered": lambda: fuzz_checks.check_extraction(
        {"repositories": ["a"]}, ("list", ["a"]), ["b"], []
    ),
    "list-drew-structural": lambda: fuzz_checks.check_extraction(
        {"repositories": []}, ("list", []), [], ["x"]
    ),
    "structural-finding-not-a-list": lambda: fuzz_checks.check_extraction(
        {"repositories": 42}, ("a non-list 'repositories'", []), [], "x"
    ),
    "structural-finding-not-a-string": lambda: fuzz_checks.check_extraction(
        {"repositories": 42}, ("a non-list 'repositories'", []), [], [None]
    ),
    "entries-cleared-in-place": _cleared_in_place,
    "document-changed": _document_changed,
    "validator-fixes-document": _validator_fixes_document,
    "validator-rewrites-then-refuses": _validator_rewrites_then_refuses,
    "validator-returns-none": _validator_returns_none,
    "extractor-changes-nested-entry": _extractor_changes_nested_entry,
    "validator-swaps-set-member": lambda: _validator_rewrites_project(
        b"project: !!set {!!float nan: null, 0: null}\n", {float("nan"), 1}
    ),
    "validator-retypes-member": lambda: _validator_rewrites_project(
        b"project: [true]\n", [1]
    ),
    "passing-entry-reported": lambda: fuzz_checks.check_repository_findings(
        ["p"], "p", ["'p' is neither"]
    ),
    "failing-entry-missed": lambda: fuzz_checks.check_repository_findings(
        ["q"], "p", []
    ),
    "non-string-named": lambda: fuzz_checks.check_repository_findings(
        [1], "p", ["'1' is neither"]
    ),
    "non-string-finding-unbounded": lambda: fuzz_checks.check_repository_findings(
        [[1]], "p", ["entry " + "[1, " * 1000 + " is not a string"]
    ),
    "finding-not-a-string": lambda: fuzz_checks.check_repository_findings(
        [42], "p", [["is not a string"]]
    ),
    "empty-list-finding-not-a-string": lambda: fuzz_checks.check_repository_findings(
        [], "p", [{"'p'": None}]
    ),
    "non-string-entry-misnamed": lambda: fuzz_checks.check_repository_findings(
        [42], "p", [_NOT_A_STRING.format("43")]
    ),
    "non-string-entries-swapped": lambda: fuzz_checks.check_repository_findings(
        [1, 2], "p", [_NOT_A_STRING.format("2"), _NOT_A_STRING.format("1")]
    ),
    "non-string-entry-uncut": lambda: fuzz_checks.check_repository_findings(
        [["x" * 600]], "p", [_NOT_A_STRING.format(repr(["x" * 600]))]
    ),
    "undisplayable-int-misshown": lambda: fuzz_checks.check_repository_findings(
        [16**5000], "p", [_NOT_A_STRING.format("<int>")]
    ),
    "entry-in-itself-misshown": _entry_in_itself_misshown,
    "mismatch-entry-misnamed": lambda: fuzz_checks.check_repository_findings(
        ["q"], "p", [_MISMATCH.format("r", "p")]
    ),
    "mismatch-project-uncut": lambda: fuzz_checks.check_repository_findings(
        ["q"], "p" * 600, [_MISMATCH.format("q", "p" * 600)]
    ),
    "mismatch-entry-uncut": lambda: fuzz_checks.check_repository_findings(
        ["q" * 600], "p", [_MISMATCH.format("q" * 600, "p")]
    ),
    "report-finding-invented": lambda: fuzz_lint.check_report("", [_FINDING], None),
    "report-line-dropped": lambda: fuzz_lint.check_report(_REPORT, [], None),
    "report-bad-level": lambda: fuzz_lint.check_report(
        _REPORT.replace("error", "fatal"),
        [LintFinding(1, 1, "fatal", "colons", "m")],
        None,
    ),
    "report-finding-truncated": lambda: fuzz_lint.check_report(
        "a.yaml:1:1: [error] m (colons) extra (truthy)\n", [_FINDING], None
    ),
    "report-level-downgraded": lambda: fuzz_lint.check_report(
        "a.yaml:1:1: [error] prefix [warning] m (colons)\n",
        [LintFinding(1, 1, "warning", "colons", "m")],
        None,
    ),
    "report-location-wrong": lambda: fuzz_lint.check_report(
        _REPORT, [LintFinding(2, 1, "error", "colons", "m")], None
    ),
    "report-records-merged": lambda: fuzz_lint.check_report(
        _REPORT + "a.yaml:2:1: [error] n (truthy)\n",
        [LintFinding(1, 1, "error", "truthy", "m (colons)\na.yaml:2:1: [error] n")],
        None,
    ),
    "report-remainder-not-tail": lambda: fuzz_lint.check_report(
        _REPORT, [_FINDING], "elsewhere"
    ),
    "report-record-left-unparsed": lambda: fuzz_lint.check_report(
        _REPORT, [], _REPORT.rstrip("\n")
    ),
    "report-closed-record-left-unparsed": lambda: fuzz_lint.check_report(
        "a.yaml:1:1: [error] (x)\nb (colons)\n",
        [],
        "a.yaml:1:1: [error] (x)\nb (colons)",
    ),
    "report-long-location-parsed": lambda: fuzz_lint.check_report(
        "a.yaml:" + "9" * 641 + ":1: [error] m (colons)\n",
        [LintFinding(1, 1, "error", "colons", "m")],
        None,
    ),
    "report-long-location-in-path": lambda: fuzz_lint.check_report(
        "a.yaml:" + "9" * 641 + ":1: [error] b:2:1: [warning] m (colons)\n",
        [LintFinding(2, 1, "warning", "colons", "m")],
        None,
    ),
    "leaves-wrong": lambda: fuzz_lint.check_leaves(
        "../x", PurePosixPath("conf"), True, False
    ),
    "escaping-name-accepted": lambda: fuzz_lint.check_builtin("..", True, False, False),
    "bundled-name-denied": lambda: fuzz_lint.check_builtin(
        "default", False, False, False
    ),
    "newline-in-data": lambda: fuzz_report.check_escape("\n", "\n", prop=False),
    "colon-in-property": lambda: fuzz_report.check_escape(":", ":", prop=True),
    "percent-unescaped": lambda: fuzz_report.check_escape("%0A", "%0A", prop=False),
    "data-escaped-to-a-list": lambda: fuzz_report.check_escape(
        "abc", ["a", "b", "c"], prop=False
    ),
    "property-escaped-to-a-list": lambda: fuzz_report.check_escape(
        "abc", ["a", "b", "c"], prop=True
    ),
    "control-kept": lambda: fuzz_report.check_sanitise("a\x00", "a\x00"),
    "pipe-unescaped": lambda: fuzz_report.check_table_cell("a|", "a|"),
    "backslash-doubled": lambda: fuzz_report.check_table_cell("a\\b", "a\\\\b"),
    "backslash-dropped": lambda: fuzz_report.check_table_cell("a\\|", "a\\|"),
    "span-closes-early": lambda: fuzz_report.check_code_span("a`b", "`a`b`"),
    "span-unpadded": lambda: fuzz_report.check_code_span("`a", "```a``"),
    "summary-truncated": _wrong_summary,
    "cell-backslash-doubled": _doubled_backslash_cell,
    "bullet-table-escaped": _escaped_bullet,
    "empty-entry-pairs": _empty_entry_pairs,
    "fence-too-long": _fence_too_long,
    "schema-count-wrong": lambda: _summary_row_changed(
        Result(project="p", schema_errors=["s"]), "Schema findings", "0"
    ),
    "schema-not-run-shown-as-count": lambda: _summary_row_changed(
        Result(project="p", parsed=False), "Schema findings", "0"
    ),
    "repository-count-wrong": lambda: _summary_row_changed(
        Result(project="p", repository_errors=["r"]), "Repository check", "0 finding(s)"
    ),
    "repository-skipped-shown-as-count": lambda: _summary_row_changed(
        Result(project="p", repository_checked=False),
        "Repository check",
        "0 finding(s)",
    ),
    "repository-not-run-shown-as-skipped": lambda: _summary_row_changed(
        Result(project="p", parsed=False), "Repository check", "_skipped_"
    ),
    "section-heading-wrong": _heading_changed,
    "written-not-utf8": lambda: summary.check_written("a\n", b"\xff\n"),
    "written-cell-changed": _written_cell_changed,
    "renderer-clears-findings": _renderer_clears_findings,
    "describe-drops-message": _describe_drops_message,
}


@pytest.mark.parametrize("control", NEGATIVE_CONTROLS)
def test_oracle_rejects_a_wrong_result(control: str) -> None:
    with pytest.raises(OracleFailure):
        NEGATIVE_CONTROLS[control]()


def test_fuzz_argv_adds_seeds_unless_replaying(tmp_path: Path) -> None:
    seeds = {"one": b"1"}
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    fuzzing = fuzz_argv(["harness", "-runs=1", str(corpus)], seeds)
    assert fuzzing[:3] == ["harness", "-runs=1", str(corpus)]
    assert (Path(fuzzing[3]) / "one").read_bytes() == b"1"

    crash = tmp_path / "crash"
    crash.write_bytes(b"")
    assert fuzz_argv(["harness", str(crash)], seeds) == ["harness", str(crash)]


def test_checks_seed_passes_under_the_lowest_digit_limit() -> None:
    """PYTHONINTMAXSTRDIGITS may lower the limit repr() enforces to 640."""
    previous = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(sys.int_info.str_digits_check_threshold)
    try:
        fuzz_checks.test_one_input(fuzz_checks.SEEDS["lowest-digit-limit"])
    finally:
        sys.set_int_max_str_digits(previous)


def test_checks_judges_the_sets_the_validator_read() -> None:
    """Each parse orders a set holding a NaN anew; one replay may not show it."""
    for _ in range(32):
        fuzz_checks.test_one_input(fuzz_checks.SEEDS["nan-set"])


def test_refusal_oracle_measures_size_before_converting_ints() -> None:
    """Converting each alias of a long int first ran past the time limit."""
    oversized = [16**3000] * (measure.MAX_EXPANDED_VALUES + 1)
    with mock.patch.object(
        fuzz_checks, "holds_undisplayable_int", side_effect=AssertionError
    ):
        fuzz_checks.check_schema_refusal(oversized)


def test_undisplayable_int_measure_converts_a_shared_int_once() -> None:
    shared = 16**3000
    with mock.patch.object(measure, "repr", create=True, side_effect=repr) as spy:
        assert not measure.holds_undisplayable_int([shared] * 1000)
    assert spy.call_count == 1


def test_unchanged_prints_a_member_shared_by_many_sets_once() -> None:
    """Printing a long string once per set holding it ran past the time limit."""
    # Two equal strings, one per document, each held by many sets.
    left_member, right_member = "".join(["x"] * 10), "".join(["x"] * 10)
    assert left_member is not right_member
    left = [{left_member} for _ in range(1000)]
    right = [{right_member} for _ in range(1000)]
    with mock.patch.object(unchanged, "repr", create=True, side_effect=repr) as spy:
        assert unchanged.same_document(left, right)
    assert spy.call_count == 2


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param([1, "a", None, b"b", 1.5], id="list"),
        pytest.param({"k": (1,), 2: frozenset({3})}, id="mapping"),
        pytest.param((), id="empty-tuple"),
        pytest.param(
            [
                set[object](),
                frozenset[object](),
                dict[object, object](),
                list[object](),
            ],
            id="empties",
        ),
        pytest.param({1, 2}, id="set"),
        pytest.param(["x" * 600], id="cut"),
    ],
)
def test_display_restates_repr(entry: Any) -> None:
    """The oracle's own rendering must agree with ``repr`` where it can run."""
    whole = repr(entry)
    want = whole if len(whole) <= 500 else whole[:500] + "..."
    assert display.Display().entry(entry) == want
