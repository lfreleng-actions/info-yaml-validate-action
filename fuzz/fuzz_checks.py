# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Fuzz the INFO.yaml document checks: parsing, schema and repositories.

Run from the repository root, with Atheris installed::

    python fuzz/fuzz_checks.py -max_total_time=60

An input is the document text and the project name, separated by
``support.SEPARATOR``. The document is decoded as the validator reads a
file; the project as Python decodes ``argv``, since ``--project`` and
``INPUT_PROJECT`` arrive that way.

The contracts checked, in the code's own words:

- ``parse_yaml`` reports a document it cannot parse as ``InfoYamlError``
  and raises nothing else.
- ``validate_schema`` collects "every schema violation, not merely the
  first". With the bundled schema it returns findings, or refuses with
  ``InfoYamlError`` a document nested too deeply to check, one holding
  more than ``MAX_EXPANDED_VALUES`` values or ``MAX_EXPANDED_TEXT``
  characters of text once its aliases are expanded or containing
  itself, or one holding an integer too long to display. A document
  over either bound must be refused, not checked. The findings are
  exactly those the bundled schema draws, as ``schema_model`` restates
  them from the schema without jsonschema, and a document that is not
  a mapping has no findings at all. They are judged against the
  document the check read: see ``unchanged`` for why it is not a
  second parse of the same text. Whether the check returns or refuses,
  that document must still equal the second parse.
- ``extract_repositories`` returns "the raw ``repositories`` entries and
  any structural findings"; "Entries come back untouched, including any
  that are not strings". The declared list is read before the schema
  check, so neither check can empty it in place and pass, and the
  document must hold the same list afterwards, each entry still equal
  to the second parse, down to the values nested inside it.
- ``check_repositories`` will "Verify every declared repository is the
  project or an ancestor of it": an entry passes exactly when it is a
  string equal to the project or a ``/``-separated prefix of it. Every
  other entry, and an empty list, yields a finding. Each finding names
  its entry as ``display`` restates: an entry that is not a string by
  its ``repr``, and a string entry and the project as they are, each
  cut to 500 characters, so a finding stays short however far aliases
  expand or however long the project is.

The repository checks run on a document the schema check refused too,
as each is a function of its own, so an alias graph too large for the
schema still reaches them.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fuzz import schema_model  # noqa: E402
from fuzz.checks_seeds import SEEDS  # noqa: E402
from fuzz.display import Display  # noqa: E402
from fuzz.measure import (  # noqa: E402
    MAX_EXPANDED_TEXT,
    MAX_EXPANDED_VALUES,
    expanded_size,
    holds_undisplayable_int,
    nesting_depth,
    too_large,
)
from fuzz.support import (  # noqa: E402
    OracleFailure,
    as_file_text,
    as_os_text,
    fuzz_argv,
    require,
    split_fields,
)
from fuzz.unchanged import same_document  # noqa: E402
from info_yaml.checks import (  # noqa: E402
    check_repositories,
    extract_repositories,
    validate_schema,
)
from info_yaml.validate import BUNDLED_SCHEMA, load_yaml, parse_yaml  # noqa: E402
from info_yaml.workspace import InfoYamlError  # noqa: E402

SCHEMA = load_yaml(BUNDLED_SCHEMA, label="Schema")
INFO_PATH = Path("INFO.yaml")

# Schema validation recurses through the document as it renders a
# finding, so a deep enough document cannot be checked and is refused.
# Hundreds of levels are needed before the interpreter runs out of
# stack; a refusal of anything shallower is wrong.
MIN_REFUSED_DEPTH = 100


def check_schema_findings(document: Any, findings: Any) -> None:
    """Check the findings ``validate_schema`` returned for ``document``."""
    require(isinstance(findings, list), f"findings are not a list: {findings!r}")
    require(
        all(isinstance(item, str) for item in findings),
        "a finding is not a string",
    )
    values, text = expanded_size(document)
    require(
        values <= MAX_EXPANDED_VALUES and text <= MAX_EXPANDED_TEXT,
        f"validate_schema checked a document holding {values} value(s) and "
        f"{text} character(s) of text once expanded, past its bounds",
    )
    if not isinstance(document, dict):
        require(findings == [], "a non-mapping document drew schema findings")
        return
    schema_model.check_findings(document, findings)  # pyright: ignore[reportUnknownArgumentType]


def check_schema_refusal(document: Any) -> None:
    """Check that a document ``validate_schema`` refused had to be."""
    # The size check comes first: it measures each value once, while the
    # integer check converts digits, too slowly for an oversized graph.
    if too_large(document):
        return
    if holds_undisplayable_int(document):
        return
    depth = nesting_depth(document)
    require(
        depth >= MIN_REFUSED_DEPTH,
        f"validate_schema refused a document only {depth} level(s) deep, "
        f"holding {expanded_size(document)} value(s) and character(s)",
    )


# What a document declares under 'repositories': its shape, and for a
# list, a shallow copy that keeps each entry's identity.
Declared = tuple[str, list[Any]]


def declared_repositories(document: Any) -> Declared:
    """Read what ``document`` declares, before anything can change it."""
    if not isinstance(document, dict):
        return "a non-mapping document", []
    if "repositories" not in document:
        return "a missing 'repositories' key", []
    raw = document["repositories"]
    if not isinstance(raw, list):
        return "a non-list 'repositories'", []
    return "list", list(raw)  # pyright: ignore[reportUnknownArgumentType]


def _same_entries(got: Any, want: list[Any]) -> bool:
    """Whether ``got`` is a list of exactly the entries in ``want``."""
    return (
        isinstance(got, list)
        and len(got) == len(want)  # pyright: ignore[reportUnknownArgumentType]
        and all(a is b for a, b in zip(got, want, strict=True))  # pyright: ignore[reportUnknownArgumentType]
    )


def check_extraction(
    document: Any, declared: Declared, entries: Any, structural: Any
) -> None:
    """Check ``extract_repositories`` against what the document declared.

    ``declared`` was read before the schema check; ``document`` is as it
    is after the extraction.
    """
    shape, source = declared
    after_shape, after = declared_repositories(document)
    require(
        after_shape == shape and _same_entries(after, source),
        "the checks changed the document's repositories",
    )
    if shape != "list":
        require(
            isinstance(entries, list) and entries == [],
            f"{shape} returned entries {entries!r}",
        )
        require(
            isinstance(structural, list)
            and len(structural) == 1  # pyright: ignore[reportUnknownArgumentType]
            and isinstance(structural[0], str)
            and structural[0] != "",
            f"{shape} did not give one structural finding: {structural!r}",
        )
        return
    require(structural == [], f"a list drew structural findings {structural!r}")
    require(
        _same_entries(entries, source),
        "the entries are not the declared list, untouched and in order",
    )


def entry_passes(entry: Any, project: str) -> bool:
    """Whether ``entry`` names ``project`` or one of its ancestors."""
    if not isinstance(entry, str):
        return False
    if entry == project:
        return True
    size = len(entry)
    return len(project) > size and project[size] == "/" and project[:size] == entry


def check_repository_findings(entries: list[Any], project: str, findings: Any) -> None:
    """Check ``check_repositories`` gave one finding per failing entry.

    Each finding must be exactly the one ``display`` restates for its
    entry, in order.
    """
    require(isinstance(findings, list), f"findings are not a list: {findings!r}")
    require(
        all(isinstance(finding, str) for finding in findings),
        f"findings are not all strings: {findings!r}",
    )
    if not entries:
        require(
            len(findings) == 1 and f"'{project}'" in findings[0],
            "an empty list did not give exactly one finding naming the project",
        )
        return
    failing = [entry for entry in entries if not entry_passes(entry, project)]
    require(
        len(findings) == len(failing),
        f"{len(findings)} finding(s) for {len(failing)} failing entr(y/ies)",
    )
    display = Display()
    for index, (entry, finding) in enumerate(zip(failing, findings, strict=True)):
        if isinstance(entry, str):
            want = display.mismatch(entry, project)
        else:
            want = display.not_a_string(entry)
        require(
            finding == want,
            f"finding {index} is {finding[:200]!r} ({len(finding)} characters), "
            f"not {want[:200]!r}",
        )


def test_one_input(data: bytes) -> None:
    """Run one input through the checks in the order ``validate`` runs them."""
    document_bytes, project_bytes = split_fields(data, 2)
    project = as_os_text(project_bytes)
    text = as_file_text(document_bytes)
    try:
        document = parse_yaml(text, INFO_PATH, label="INFO.yaml")
    except InfoYamlError:
        return
    # A second parse of the same text, which no check has seen.
    pristine = parse_yaml(text, INFO_PATH, label="INFO.yaml")
    declared = declared_repositories(document)
    refused = False
    findings: Any = None
    try:
        findings = validate_schema(document, SCHEMA)
    except InfoYamlError:
        refused = True
    # A refusal must leave the document as it found it too, or a check
    # could rewrite a value and then refuse.
    require(
        same_document(document, pristine),
        "validate_schema changed the document it checked",
    )
    if refused:
        check_schema_refusal(pristine)
    else:
        check_schema_findings(document, findings)

    entries, structural = extract_repositories(document)
    # Entries come back untouched, and so do the values inside them.
    require(
        same_document(document, pristine),
        "extract_repositories changed the document it read",
    )
    check_extraction(document, declared, entries, structural)
    if structural:
        return
    repository_findings = check_repositories(list(entries), project)
    require(
        same_document(document, pristine),
        "check_repositories changed the entries it checked",
    )
    check_repository_findings(entries, project, repository_findings)


def main() -> None:
    """Fuzz ``test_one_input`` from the seeds, or replay named inputs."""
    import atheris  # pyright: ignore[reportMissingImports]

    atheris.instrument_all()
    atheris.Setup(fuzz_argv(sys.argv, SEEDS), test_one_input)
    atheris.Fuzz()


__all__ = ["OracleFailure", "SEEDS", "main", "test_one_input"]

if __name__ == "__main__":
    main()
