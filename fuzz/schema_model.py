# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""The findings the bundled schema draws, restated without jsonschema.

Every constraint in ``schema/info-schema.yaml`` is restated here, and
``expected_findings`` derives from the document alone the findings
``validate_schema`` must return for it, as ``path: message`` strings in
jsonschema's wording. Two findings cannot be restated exactly:

- the order an ``additionalProperties`` finding lists extras that print
  alike, such as ``1`` and ``'1'``, follows string hashing, so either
  order of each such group is accepted;
- the ``uri`` format follows RFC 3986, which is not restated here. A URL
  without a ``:`` is never a URI and must be refused; one in a plainly
  valid ``scheme://host/path`` shape must not be; anything else may be.
"""

from __future__ import annotations

import re
from collections import Counter
from itertools import groupby
from typing import Any

from fuzz.support import require

REQUIRED_KEYS = (
    "project",
    "project_creation_date",
    "project_category",
    "lifecycle_state",
    "project_lead",
    "primary_contact",
    "issue_tracking",
    "mailing_list",
    "realtime_discussion",
    "repositories",
    "committers",
    "tsc",
)
STRING_KEYS = (
    "project",
    "version",
    "project_creation_date",
    "project_category",
    "lifecycle_state",
)
LIFECYCLE_STATES = [
    "Incubation",
    "Proposal",
    "Mature",
    "Core",
    "Top Level",
    "Unmaintained",
    "Archived",
    "Null",
    "Integration",
]
USER_KEYS = ("name", "email", "id", "company", "timezone")
USER_STRING_KEYS = ("name", "id", "company")
TIMEZONE = r"[A-Z][a-z]*\s*\/[A-Za-z_-]"
TRACKER_STRING_KEYS = ("type", "url", "key")
PLAIN_URI = re.compile(
    r"[a-z][a-z0-9+.-]*://[a-z0-9-]+(\.[a-z0-9-]+)*(/[A-Za-z0-9._~-]*)*"
)

# Stands for an 'additionalProperties' finding, matched on its own.
_EXTRAS = "Additional properties are not allowed ("


def _not_type(value: Any, name: str) -> str:
    return f"{value!r} is not of type '{name}'"


def _required(key: str) -> str:
    return f"'{key}' is a required property"


def _user(path: str, value: Any, out: list[str]) -> None:
    if not isinstance(value, dict):
        out.append(f"{path}: {_not_type(value, 'object')}")
        return
    for key in USER_STRING_KEYS:
        if key in value and not isinstance(value[key], str):
            out.append(f"{path}.{key}: {_not_type(value[key], 'string')}")
    email = value.get("email")
    if isinstance(email, str) and "@" not in email:
        out.append(f"{path}.email: {email!r} is not a 'email'")
    zone = value.get("timezone")
    if isinstance(zone, str) and not re.search(TIMEZONE, zone):
        out.append(f"{path}.timezone: {zone!r} does not match {TIMEZONE!r}")
    if any(key not in USER_KEYS for key in value):
        out.append(f"{path}: {_EXTRAS}")


def _tracker(value: Any, out: list[str]) -> None:
    if not isinstance(value, dict):
        out.append(f"issue_tracking: {_not_type(value, 'object')}")
        return
    out.extend(
        f"issue_tracking: {_required(key)}"
        for key in ("type", "url")
        if key not in value
    )
    for key in TRACKER_STRING_KEYS:
        if key in value and not isinstance(value[key], str):
            out.append(f"issue_tracking.{key}: {_not_type(value[key], 'string')}")


def expected_findings(document: dict[Any, Any]) -> list[str]:
    """The findings ``document`` draws, URI format findings aside."""
    out = [
        f"(document root): {_required(key)}"
        for key in REQUIRED_KEYS
        if key not in document
    ]
    for key in STRING_KEYS:
        if key in document and not isinstance(document[key], str):
            out.append(f"{key}: {_not_type(document[key], 'string')}")
    if (
        "lifecycle_state" in document
        and document["lifecycle_state"] not in LIFECYCLE_STATES
    ):
        state = document["lifecycle_state"]
        out.append(f"lifecycle_state: {state!r} is not one of {LIFECYCLE_STATES!r}")
    for key in ("project_lead", "primary_contact"):
        if key in document:
            _user(key, document[key], out)
    if "issue_tracking" in document:
        _tracker(document["issue_tracking"], out)
    if "committers" in document:
        committers = document["committers"]
        if isinstance(committers, list):
            for index, user in enumerate(committers):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
                _user(f"committers[{index}]", user, out)
        else:
            out.append(f"committers: {_not_type(committers, 'array')}")
    return out


def _group_listed(text: str, group: list[Any]) -> bool:
    """Whether ``text`` lists every entry of ``group`` once, in any order.

    Entries that print alike differ in type, and the reprs YAML keys of
    different types take (quoted strings, numbers, booleans, dates,
    bytes) never start with one another, so the one at each position is
    the only one that matches there. Counting reprs rather than trying
    orders keeps repeated NaN keys, which never compare equal, linear.
    """
    left = Counter(repr(each) for each in group)
    position = 0
    separator = ""
    for _ in group:
        if not text.startswith(separator, position):
            return False
        position += len(separator)
        separator = ", "
        shown = next((each for each in left if text.startswith(each, position)), None)
        if shown is None:
            return False
        left[shown] -= 1
        if not left[shown]:
            del left[shown]
        position += len(shown)
    return position == len(text)


def _extras_listed(text: str, extras: list[Any]) -> bool:
    """Whether ``text`` lists ``extras`` sorted as they print."""
    position = 0
    ordered = sorted(extras, key=str)
    last = len({str(each) for each in ordered}) - 1
    for index, (_, items) in enumerate(groupby(ordered, key=str)):
        group = list(items)
        size = sum(len(repr(each)) for each in group) + 2 * (len(group) - 1)
        if not _group_listed(text[position : position + size], group):
            return False
        position += size
        if index < last:
            if text[position : position + 2] != ", ":
                return False
            position += 2
    return position == len(text)


def _user_at(document: dict[Any, Any], path: str) -> Any:
    """The user object at ``path``, or ``None`` where none can be."""
    if path in ("project_lead", "primary_contact"):
        return document.get(path)
    match = re.fullmatch(r"committers\[(\d+)\]", path)
    committers = document.get("committers")
    if match and isinstance(committers, list) and int(match[1]) < len(committers):  # pyright: ignore[reportUnknownArgumentType]
        return committers[int(match[1])]  # pyright: ignore[reportUnknownVariableType]
    return None


def _is_extras(finding: str) -> bool:
    return finding.partition(": ")[2].startswith(_EXTRAS)


def _extras_finding(document: dict[Any, Any], finding: str) -> bool:
    """Whether ``finding`` correctly lists a user object's extra keys."""
    path, _, message = finding.partition(": ")
    if not message.startswith(_EXTRAS):
        return False
    user = _user_at(document, path)
    if not isinstance(user, dict):
        return False
    extras = [key for key in user if key not in USER_KEYS]
    verb = "was" if len(extras) == 1 else "were"
    body = message[len(_EXTRAS) :]
    suffix = f" {verb} unexpected)"
    return body.endswith(suffix) and _extras_listed(body[: -len(suffix)], extras)


def check_uri(document: dict[Any, Any], findings: list[str]) -> None:
    """Check the ``issue_tracking.url`` format finding, as far as stated."""
    tracker = document.get("issue_tracking")
    url = tracker.get("url") if isinstance(tracker, dict) else None
    if not isinstance(url, str):
        require(findings == [], f"a URI finding for a non-string URL: {findings!r}")
        return
    require(
        findings in ([], [f"issue_tracking.url: {url!r} is not a 'uri'"]),
        f"URI findings {findings!r} for {url!r} are not one refusal of it",
    )
    if ":" not in url:
        require(findings != [], f"URL {url!r} has no scheme but was accepted")
    if PLAIN_URI.fullmatch(url):
        require(findings == [], f"URL {url!r} is a plain URI but was refused")


def check_findings(document: dict[Any, Any], findings: list[str]) -> None:
    """Check ``findings`` are exactly those the bundled schema draws."""
    uri: list[str] = []
    got: Counter[str] = Counter()
    for item in findings:
        if item.startswith("issue_tracking.url: ") and item.endswith(" is not a 'uri'"):
            uri.append(item)
        elif _is_extras(item):
            require(
                _extras_finding(document, item),
                f"finding {item[:200]!r} does not list the extra keys",
            )
            got[f"{item.partition(': ')[0]}: {_EXTRAS}"] += 1
        else:
            got[item] += 1
    check_uri(document, uri)
    want = Counter(expected_findings(document))
    require(
        got == want,
        f"schema findings differ from the bundled schema's: unexpected "
        f"{list((got - want).elements())[:5]!r}, missing "
        f"{list((want - got).elements())[:5]!r}",
    )
