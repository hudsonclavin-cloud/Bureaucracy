"""One page stored twice is one document.

A confidence score counts distinct documents, so an #anchor, a trailing slash
or http beside https never turns one page into two sources. Pinned for the
build's rule, the publish gate's mirror of it and the site's own copy.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import validate_published_graph as gate  # noqa: E402
from data_pipeline.processors.normalize_nodes import document_key, verify_node_sources  # noqa: E402

SAME_PAGE = [
    ["https://www.cia.gov/about/organization", "https://www.cia.gov/about/organization/"],
    ["https://x.senate.gov/subcommittees#one", "https://x.senate.gov/subcommittees#two"],
    ["http://www.ncua.gov", "https://www.ncua.gov/"],
]
TWO_PAGES = [
    ["https://www.cia.gov/about", "https://www.cia.gov/about/organization"],
    ["https://x.gov/#/agency/a", "https://x.gov/#/agency/b"],
    ["https://x.gov/page?id=1", "https://x.gov/page?id=2"],
]


def _scored(urls):
    return verify_node_sources({"id": "n", "name": "N", "sourceUrls": list(urls)})


@pytest.mark.parametrize("urls", SAME_PAGE)
def test_one_page_under_two_spellings_scores_as_one(urls):
    node = _scored(urls)
    assert node["confidenceScore"] == 0.7
    assert node["verificationStatus"] == "partial"
    # Every URL read is still published and counted.
    assert node["sourceUrls"] == urls
    assert node["sourceCount"] == 2


@pytest.mark.parametrize("urls", TWO_PAGES)
def test_two_documents_still_score_as_two(urls):
    node = _scored(urls)
    assert node["confidenceScore"] == 0.8
    assert node["verificationStatus"] == "verified"


@pytest.mark.parametrize("urls", SAME_PAGE)
def test_the_gate_refuses_a_page_counted_twice(urls):
    node = _scored(urls)
    assert gate.repeated_page_violations(node, "N") == []
    inflated = {**node, "confidenceScore": 0.8}
    assert gate.repeated_page_violations(inflated, "N")
    badge_only = {**node, "verificationStatus": "verified"}
    assert gate.repeated_page_violations(badge_only, "N")


@pytest.mark.parametrize("urls", TWO_PAGES)
def test_the_gate_accepts_two_documents(urls):
    assert gate.repeated_page_violations(_scored(urls), "N") == []


def _site_keys(path, urls):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source = (ROOT / path).read_text(encoding="utf-8")
    start = source.index("function documentKey(url) {")
    end = source.index("}", start) + 1
    script = source[start:end] + (
        "\nconst urls = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
        "\nprocess.stdout.write(JSON.stringify(urls.map(documentKey)));"
    )
    done = subprocess.run(
        [node, "-e", script], input=json.dumps(urls), capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_build_and_the_gate_name_documents_alike():
    for urls in SAME_PAGE + TWO_PAGES:
        assert [document_key(u) for u in urls] == [gate.document_key(u) for u in urls]


@pytest.mark.parametrize("path", ["js/ui.js", "js/atlas.js", "js/graph.js"])
def test_the_site_names_documents_as_the_build_does(path):
    urls = [u for pair in SAME_PAGE + TWO_PAGES for u in pair]
    assert _site_keys(path, urls) == [document_key(u) for u in urls]
