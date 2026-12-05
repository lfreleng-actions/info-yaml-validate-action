# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Input layout, seed handling and the oracle failure shared by the harnesses.

Nothing here imports the fuzzing engine: each harness does that itself,
inside its own ``main``, so the modules import wherever the tests run.
"""

from __future__ import annotations

import atexit
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

# Separates the fields of one input. Neither byte can occur in UTF-8, so
# a field never has to give up a character it could otherwise carry.
SEPARATOR = b"\xfe\xff"


class OracleFailure(AssertionError):
    """The code under test broke the contract a harness checks."""


def require(condition: bool, message: str) -> None:
    """Raise ``OracleFailure`` unless ``condition`` holds.

    An ``assert`` statement would vanish under ``python -O``.
    """
    if not condition:
        raise OracleFailure(message)


def split_fields(data: bytes, count: int) -> list[bytes]:
    """Split an input into ``count`` fields, the last taking the remainder.

    Missing fields are empty, so every input maps to a valid layout and
    no field is capped in length.
    """
    fields = data.split(SEPARATOR, count - 1)
    return fields + [b""] * (count - len(fields))


def as_file_text(raw: bytes) -> str:
    """Decode bytes as the validator decodes a file it reads.

    Files are read as strict UTF-8 and refused otherwise, so the text the
    checks see is always valid; replacement keeps every input usable.
    """
    return raw.decode("utf-8", "replace")


def as_os_text(raw: bytes) -> str:
    """Decode bytes as Python decodes ``argv`` and the environment on POSIX.

    Undecodable bytes become lone surrogates, which a strict UTF-8 writer
    refuses, so values from those sources must survive them.
    """
    return raw.decode("utf-8", "surrogateescape")


def write_seeds(seeds: Mapping[str, bytes]) -> str:
    """Write the seeds to a fresh temporary directory and return its path."""
    directory = tempfile.mkdtemp(prefix="fuzz-seeds-")
    atexit.register(shutil.rmtree, directory, True)
    for name, data in seeds.items():
        (Path(directory) / name).write_bytes(data)
    return directory


def fuzz_argv(argv: Sequence[str], seeds: Mapping[str, bytes]) -> list[str]:
    """Return ``argv`` with the seed directory appended, unless replaying.

    libFuzzer runs each named input once when an argument is an existing
    file; otherwise it fuzzes, writing new inputs to the first directory,
    so the seeds go after any directory the caller gave.
    """
    arguments = list(argv)
    if any(Path(arg).is_file() for arg in arguments[1:] if not arg.startswith("-")):
        return arguments
    return [*arguments, write_seeds(seeds)]
