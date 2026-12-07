# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Fuzz harnesses for the validator's parsers, checks and report escaping.

Each ``fuzz_*.py`` module runs as a script under Atheris, and its
``test_one_input`` runs without it, so the unit suite replays every seed.
"""
