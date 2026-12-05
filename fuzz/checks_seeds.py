# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Seed inputs for ``fuzz_checks``.

Each is the document text and the project, separated by
``support.SEPARATOR``.
"""

from __future__ import annotations

from pathlib import Path

from fuzz.support import SEPARATOR

_ROOT = Path(__file__).resolve().parent.parent

# The valid fixture, less its repositories, which each seed declares.
_FIXTURE = Path(_ROOT, "tests", "fixtures", "valid", "INFO.yaml").read_bytes()
_VALID = _FIXTURE.replace(b'repositories:\n  - "example-project"\n', b"")


def _seed(document: bytes, project: bytes) -> bytes:
    return document + SEPARATOR + project


_LONG_LADDER = b'&l0 [&s "' + b"\\0" * 20000 + b'", *s]'
for _rung in range(1, 15):
    _LONG_LADDER = b"&l%d [%s, *l%d]" % (_rung, _LONG_LADDER, _rung - 1)


SEEDS: dict[str, bytes] = {
    "valid": _seed(_VALID + b"repositories: [example]\n", b"example"),
    "ancestors": _seed(
        _VALID + b"repositories: [integration, integration/distribution]\n",
        b"integration/distribution",
    ),
    "near-miss": _seed(
        b"repositories: [integ, integration/dist, 'integration/', '']\n",
        b"integration/distribution",
    ),
    "non-string": _seed(
        b"repositories: ['example', 42, true, null, [a]]\n", b"example"
    ),
    "empty-list": _seed(b"repositories: []\n", b"example"),
    "not-a-list": _seed(b"repositories: example\n", b"example"),
    "no-key": _seed(b"project: example\n", b"example"),
    "top-level-list": _seed(b"- repositories\n- [example]\n", b"example"),
    "scalar": _seed(b"example\n", b"example"),
    "unparsable": _seed(b"repositories: [example\n", b"example"),
    "unconstructable": _seed(
        b"creation_date: 2023-02-30\nproject: !!timestamp x\n", b"example"
    ),
    "tagged-scalars": _seed(b"flag: !!bool x\ncount: !!int ''\n", b"example"),
    "float-overflow": _seed(b"ratio: !!float " + b":".join([b"1"] * 180), b"x"),
    "merge-too-deep": _seed(b"{<<: " * 2000 + b"{}" + b"}" * 2000, b"x"),
    # Hex builds an int past the digits repr() will show.
    "long-int-entry": _seed(
        _VALID + b"repositories: [example, 0x" + b"f" * 4000 + b"]\n", b"example"
    ),
    "long-int-project": _seed(b"project: 0x" + b"f" * 4000 + b"\n", b"example"),
    # Under PYTHONINTMAXSTRDIGITS=640 alone, past the digits repr() shows.
    "lowest-digit-limit": _seed(b"project: 0x" + b"f" * 1000 + b"\n", b"example"),
    # Upstream's timezone pattern searched this in quadratic time.
    "long-timezone": _seed(b"project_lead: {timezone: " + b"A" * 40000 + b"}\n", b"x"),
    "types": _seed(
        b"project_lead: !!set {a, b}\nproject: !!binary aGk=\n"
        b"committers: [{1: 2}]\nrepositories: [2026-01-01]\n",
        b"\xff\xfeexample",
    ),
    "cycle": _seed(b"repositories: &loop [*loop]\ncommitters: *loop\n", b"x"),
    # Each mapping merges the last twice: 2**40 entries copied.
    "merge-ladder": _seed(
        b"a0: &a0 {x: 1}\n"
        + b"".join(
            b"a%d: &a%d {<<: [*a%d, *a%d]}\n" % (n, n, n - 1, n - 1)
            for n in range(1, 41)
        ),
        b"example",
    ),
    # One large mapping named many times by one merge list: refused once
    # the entries copied pass the bound, not after rescanning it each time.
    "merge-fan-out": _seed(
        b"a: &a {"
        + b", ".join(b"k%d: 1" % n for n in range(2000))
        + b"}\nb: {<<: ["
        + b", ".join([b"*a"] * 2000)
        + b"]}\n",
        b"example",
    ),
    # A NaN hashes by identity, so each parse orders these sets anew.
    "nan-set": _seed(
        b"project: !!set {!!float nan: null, 0: null, 1: null, 2: null, 3: null}\n"
        b"committers: [!!set {!!float nan: null, a: null, b: null, c: null}]\n",
        b"example",
    ),
    # Each '!!float nan' key is a NaN of its own, so all twelve stay
    # extra keys that print alike.
    "repeated-nan": _seed(
        _VALID.replace(
            b'email: "ada@example.org"',
            b'email: "ada@example.org"\n'
            + b"".join(b"  !!float nan : %d\n" % n for n in range(12)),
        )
        + b"repositories: [example]\n",
        b"example",
    ),
    "invalid-properties": _seed(
        _VALID.replace(b'project: "example-project"', b"project: 42")
        .replace(b'lifecycle_state: "Incubation"', b"lifecycle_state: Retired")
        .replace(
            b'email: "ada@example.org"', b'email: "ada"\n  extra: 1\n  1: 2\n  "1": 3'
        )
        .replace(b'timezone: "Europe/London"', b'timezone: "utc"')
        # A URL with no scheme is no URI.
        .replace(b"https:", b"")
        + b"repositories: [example]\n",
        b"example",
    ),
    "invalid-types": _seed(
        b"project: [x]\nversion: 1.0\nproject_lead: lead\nprimary_contact: {name: 1}\n"
        b"issue_tracking: {key: 1}\ncommitters: [{id: [1]}, x]\nlifecycle_state: null\n",
        b"example",
    ),
    # Each rung names the last twice: 2**40 strings once expanded.
    "alias-ladder": _seed(
        _VALID
        + b"ladder:\n  - &a0 [x, x]\n"
        + b"".join(b"  - &a%d [*a%d, *a%d]\n" % (n, n - 1, n - 1) for n in range(1, 41))
        + b"repositories: [example, *a40]\n",
        b"example",
    ),
    # A long string named 2**15 times under 'project': 65,537 values,
    # under that bound, but gigabytes once rendered.
    "long-scalar-ladder": _seed(b"project: " + _LONG_LADDER + b"\n", b"example"),
    # A long string named by many entries: each finding must render a
    # bounded prefix of it, not the whole string first.
    "shared-large-scalar": _seed(
        b'a: &s ["'
        + b"\\0" * 60000
        + b'"]\nrepositories: ['
        + b", ".join([b"*s"] * 100000)
        + b"]\n",
        b"example",
    ),
    # The same string held by many sets, refused by the size bound: the
    # check that the document is unchanged must print it once, not once
    # per set.
    "shared-set-member": _seed(
        b'a: &s "'
        + b"x" * 200000
        + b'"\nb: ['
        + b", ".join([b"!!set {*s: null}"] * 20000)
        + b"]\n",
        b"example",
    ),
    # A long string named by many aliases, refused by the size bound:
    # the check that the document is unchanged must print it once.
    "shared-long-string": _seed(
        b'a: &s "' + b"x" * 200000 + b'"\nb: [' + b", ".join([b"*s"] * 20000) + b"]\n",
        b"example",
    ),
    # A long int named by many aliases, refused by the size bound: the
    # oracle must not convert it once per alias first.
    "shared-long-int": _seed(
        b"a: &i 0x" + b"f" * 3000 + b"\nb: [" + b", ".join([b"*i"] * 100000) + b"]\n",
        b"example",
    ),
    # The same int named by every repository entry: refused by the size
    # bound, then each entry draws a finding that must not convert it anew.
    "repositories-long-int": _seed(
        b"a: &i 0x"
        + b"f" * 3000
        + b"\nrepositories: ["
        + b", ".join([b"*i"] * 100000)
        + b"]\n",
        b"example",
    ),
    # Many short entries and a long project: findings repeating the whole
    # project ran to 2.4 billion characters, past the memory limit.
    "long-project-mismatch": _seed(
        b"repositories: [" + b", ".join([b"q"] * 40000) + b"]\n", b"p" * 60000
    ),
    # A string entry and a project each just past the cut.
    "long-entry-and-project": _seed(
        b"repositories: [" + b"e" * 501 + b", " + b"p" * 500 + b"]\n", b"p" * 501
    ),
    # Enough to exhaust the recursion that renders a schema finding.
    "deep-committers": _seed(
        b"committers: " + b"[" * 400 + b"]" * 400 + b"\n", b"example"
    ),
    # A valid document, so schema validation renders nothing, holding a
    # repository entry deep enough to exhaust repr().
    "deep-entry": _seed(
        _VALID + b"repositories: [example, " + b"[" * 20000 + b"]" * 20000 + b"]\n",
        b"example",
    ),
}
