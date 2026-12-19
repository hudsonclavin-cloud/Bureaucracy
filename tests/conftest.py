"""The gate reads the committed `official_sites.json` for its placement checks.

Tests that build a small synthetic graph and hand it to the gate carry none of
the committed graph's ids, so those checks (which compare a graph against the
committed sites file) are pointed at no file for every test by default: with no
sites file the gate has nothing to compare against and skips them. A test that
exercises them points `PLACEMENT_SITES_PATH` at a file of its own, or at the
committed one (`tests/test_placement_urls_read.py` does both).
"""

from __future__ import annotations

from pathlib import Path

import pytest

import scripts.validate_published_graph as gate


@pytest.fixture(autouse=True)
def _gate_reads_no_committed_sites_file_unless_a_test_says_so(monkeypatch):
    monkeypatch.setattr(gate, "PLACEMENT_SITES_PATH", Path(__file__).resolve().parent / ".tmp" / "no-sites-file.json")
    yield
