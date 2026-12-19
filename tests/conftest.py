"""The gate reads the committed `official_sites.json` for its placement checks.

Tests that build a small synthetic graph and hand it to the gate carry none of
the committed graph's ids, so those checks (which compare a graph against the
committed sites file) are switched off for every test by default, explicitly:
`PLACEMENT_SITES_PATH = None` is the gate's one way of being told not to compare.
A path that cannot be read is NOT that: the gate refuses it, so a renamed or
corrupt sites file can never switch the checks off by accident. A test that
exercises them points `PLACEMENT_SITES_PATH` at a file of its own, or at the
committed one (`tests/test_placement_urls_read.py` does both, and pins the
refusal of an unreadable file).
"""

from __future__ import annotations

import pytest

import scripts.validate_published_graph as gate


@pytest.fixture(autouse=True)
def _gate_reads_no_committed_sites_file_unless_a_test_says_so(monkeypatch):
    monkeypatch.setattr(gate, "PLACEMENT_SITES_PATH", None)
    yield
