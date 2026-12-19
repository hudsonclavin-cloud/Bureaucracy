"""`placementUrlsRead`: the pages a not-listed placement read, published on the
child and mirrored by the gate against the committed evidence file.

The claim the panel makes of a `placementVerified: false` node is that the
parent's official page "was read and does not list it". This field says which
page. It is the record's own `urlsRead` (pages actually read, never one that
failed), withdrawn on every build, and never beside a listing. Each way it can
be wrong is corrupted in turn and the gate must refuse it; the good build must
pass.
"""

from __future__ import annotations

import io
import json
import shutil
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import scripts.validate_published_graph as gate
from data_pipeline.exporter.build_graph import MINIMAL_GRAPH_FIELDS, build_graph, index_tree
from data_pipeline.verification.evidence import (
    EVIDENCE_OWNED_FIELDS,
    PLACEMENT_LISTED,
    PLACEMENT_NOT_LISTED,
    PLACEMENT_ONLY,
    apply_evidence_to_tree,
)

TEST_TMP_ROOT = Path(__file__).resolve().parent / ".tmp"
PARENT_PAGE = "https://www.energy.gov/leadership-organization"
SECOND_PAGE = "https://www.energy.gov/about-us"
STAMP = "2026-09-06T12:00:00+00:00"

BASE = {
    "id": "the-constitution-of-the-united-states",
    "name": "The Constitution of the United States",
    "type": "Foundation",
    "children": [
        {"id": "legislative-branch", "name": "Legislative Branch", "type": "Branch", "employees": "30,000", "children": []},
        {"id": "executive-branch", "name": "Executive Branch", "type": "Branch", "employees": "4,000,000", "children": [
            {"id": "exec-dept-doe", "name": "Department of Energy (DOE)", "type": "Cabinet Department", "children": [
                {"id": "doe-science", "name": "Office of Science", "type": "Office", "children": []},
                {"id": "doe-nnsa", "name": "National Nuclear Security Administration", "type": "Office", "children": []},
            ]},
        ]},
        {"id": "judicial-branch", "name": "Judicial Branch", "type": "Branch", "employees": "30,000", "children": []},
    ],
}


def _not_listed(urls, parent="exec-dept-doe", **extra):
    block = {"status": PLACEMENT_NOT_LISTED, "parentId": parent, "urlsRead": list(urls), "checkedAt": STAMP}
    block.update(extra)
    return block


def _listed():
    return {"status": PLACEMENT_LISTED, "parentId": "exec-dept-doe", "url": PARENT_PAGE,
            "matchedText": "Office of Science", "checkedAt": STAMP}


def _record(block):
    return {"status": PLACEMENT_ONLY, "checkedAt": STAMP, "placement": block}


class ApplyTests(unittest.TestCase):
    def _apply(self, records):
        tree = json.loads(json.dumps(BASE))
        stats = apply_evidence_to_tree(tree, records)
        return index_tree(tree)[0], stats

    def test_the_field_is_the_records_own_pages_in_order(self) -> None:
        nodes, stats = self._apply({"doe-nnsa": _record(_not_listed([PARENT_PAGE, SECOND_PAGE]))})
        self.assertIs(nodes["doe-nnsa"]["placementVerified"], False)
        self.assertEqual(nodes["doe-nnsa"]["placementUrlsRead"], [PARENT_PAGE, SECOND_PAGE])
        self.assertEqual(stats["placements_not_listed_with_urls"], 1)

    def test_a_page_that_failed_is_never_named(self) -> None:
        block = _not_listed([PARENT_PAGE], failures=[{"url": SECOND_PAGE, "reason": "HTTPError: 404"}])
        nodes, _ = self._apply({"doe-nnsa": _record(block)})
        self.assertEqual(nodes["doe-nnsa"]["placementUrlsRead"], [PARENT_PAGE])

    def test_a_non_government_host_and_a_repeat_are_not_published(self) -> None:
        block = _not_listed([PARENT_PAGE, "https://example.com/about", PARENT_PAGE])
        nodes, _ = self._apply({"doe-nnsa": _record(block)})
        self.assertEqual(nodes["doe-nnsa"]["placementUrlsRead"], [PARENT_PAGE])

    def test_a_record_with_no_pages_publishes_the_negative_without_the_field_and_counts_it(self) -> None:
        nodes, stats = self._apply({"doe-nnsa": _record(_not_listed([]))})
        self.assertIs(nodes["doe-nnsa"]["placementVerified"], False)
        self.assertNotIn("placementUrlsRead", nodes["doe-nnsa"])
        self.assertEqual(stats["placements_not_listed_without_urls"], 1)

    def test_a_listing_publishes_no_pages_read(self) -> None:
        nodes, _ = self._apply({"doe-science": _record(_listed())})
        self.assertIs(nodes["doe-science"]["placementVerified"], True)
        self.assertNotIn("placementUrlsRead", nodes["doe-science"])

    def test_a_block_for_another_parent_publishes_nothing(self) -> None:
        nodes, _ = self._apply({"doe-nnsa": _record(_not_listed([PARENT_PAGE], parent="legislative-branch"))})
        self.assertNotIn("placementVerified", nodes["doe-nnsa"])
        self.assertNotIn("placementUrlsRead", nodes["doe-nnsa"])

    def test_it_is_withdrawn_when_the_record_goes(self) -> None:
        tree = json.loads(json.dumps(BASE))
        apply_evidence_to_tree(tree, {"doe-nnsa": _record(_not_listed([PARENT_PAGE]))})
        self.assertIn("placementUrlsRead", index_tree(tree)[0]["doe-nnsa"])
        apply_evidence_to_tree(tree, {})
        self.assertNotIn("placementUrlsRead", index_tree(tree)[0]["doe-nnsa"])

    def test_it_is_registered_where_every_evidence_field_is(self) -> None:
        self.assertIn("placementUrlsRead", EVIDENCE_OWNED_FIELDS)
        self.assertIn("placementUrlsRead", MINIMAL_GRAPH_FIELDS)


class GateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TEST_TMP_ROOT / f"urls-read-{uuid.uuid4().hex}"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        base = self.tmp / "base.json"
        base.write_text(json.dumps(BASE), encoding="utf-8")
        self.records = {
            "doe-science": _record(_listed()),
            "doe-nnsa": _record(_not_listed([PARENT_PAGE, SECOND_PAGE])),
        }
        self.evidence = self.tmp / "evidence.json"
        self.evidence.write_text(json.dumps({"nodes": self.records}), encoding="utf-8")
        sites = self.tmp / "sites.json"
        sites.write_text(json.dumps({"exec-dept-doe": [PARENT_PAGE]}), encoding="utf-8")
        result = build_graph(
            [{"nodes": [], "edges": [], "budgetSummary": {"government_total_outlay_amount": 1_000_000, "record_date": "2026-06-30"}}],
            base_graph_path=base, graph_output_path=self.tmp / "graph.json", nodes_output_path=self.tmp / "n.json",
            edges_output_path=self.tmp / "e.json", validity_report_output_path=self.tmp / "v.json",
            reuse_existing_graph_payload=False, enforce_export_gate=True, evidence_path=self.evidence, sites_path=sites,
        )
        self.graph = json.loads(result.graph_path.read_text(encoding="utf-8"))
        patcher = mock.patch.object(gate, "PLACEMENT_EVIDENCE_PATH", self.evidence)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _gate(self, graph, evidence=None):
        path = self.tmp / f"{uuid.uuid4().hex}.json"
        path.write_text(json.dumps(graph), encoding="utf-8")
        out = io.StringIO()
        with mock.patch.object(gate, "PLACEMENT_EVIDENCE_PATH", evidence or self.evidence), redirect_stdout(out):
            code = gate.main(["gate", str(path)])
        return code, out.getvalue()

    def test_the_good_build_passes_and_carries_the_pages(self) -> None:
        nnsa = index_tree(self.graph)[0]["doe-nnsa"]
        self.assertEqual(nnsa["placementUrlsRead"], [PARENT_PAGE, SECOND_PAGE])
        code, out = self._gate(self.graph)
        self.assertEqual(code, 0, out)

    def test_each_corruption_is_refused_by_this_rule(self) -> None:
        def node(g, node_id):
            return index_tree(g)[0][node_id]

        cases = {
            "beside a listing": ("doe-science", lambda n: n.__setitem__("placementUrlsRead", [PARENT_PAGE]), "beside placementVerified"),
            "a page the record does not carry": ("doe-nnsa", lambda n: n.__setitem__("placementUrlsRead", [PARENT_PAGE, "https://www.energy.gov/other"]), "does not carry as read"),
            "not a .gov page": ("doe-nnsa", lambda n: n.__setitem__("placementUrlsRead", ["https://example.com/about"]), "not a .gov/.mil page"),
            "an empty list": ("doe-nnsa", lambda n: n.__setitem__("placementUrlsRead", []), "non-empty list"),
            "not a list": ("doe-nnsa", lambda n: n.__setitem__("placementUrlsRead", PARENT_PAGE), "non-empty list"),
            "a non-string member": ("doe-nnsa", lambda n: n.__setitem__("placementUrlsRead", [PARENT_PAGE, 7]), "non-empty list"),
            "a repeated page": ("doe-nnsa", lambda n: n.__setitem__("placementUrlsRead", [PARENT_PAGE, PARENT_PAGE]), "repeats a page"),
            "withheld though the record carries it": ("doe-nnsa", lambda n: n.pop("placementUrlsRead"), "does not publish them"),
            "beside a node with no placement result": ("doe-nnsa", lambda n: (n.pop("placementVerified"), n.pop("placementVerifiedAt"), n.pop("placementParentId")), "beside placementVerified None"),
        }
        for name, (node_id, mutate, expected) in cases.items():
            with self.subTest(case=name):
                corrupted = json.loads(json.dumps(self.graph))
                mutate(node(corrupted, node_id))
                code, out = self._gate(corrupted)
                self.assertEqual(code, 1, f"{name}:\n{out}")
                self.assertIn(expected, out, name)

    def test_a_record_for_a_different_parent_does_not_license_the_field(self) -> None:
        other = json.loads(json.dumps(self.records))
        other["doe-nnsa"]["placement"]["parentId"] = "legislative-branch"
        path = self.tmp / "other-evidence.json"
        path.write_text(json.dumps({"nodes": other}), encoding="utf-8")
        code, out = self._gate(self.graph, evidence=path)
        self.assertEqual(code, 1, out)
        self.assertIn("no not-listed record for the parent the tree gives it", out)

    def test_a_record_that_says_listed_does_not_license_the_field(self) -> None:
        other = json.loads(json.dumps(self.records))
        other["doe-nnsa"]["placement"] = {"status": PLACEMENT_LISTED, "parentId": "exec-dept-doe", "url": PARENT_PAGE,
                                         "matchedText": "x", "checkedAt": STAMP, "urlsRead": [PARENT_PAGE, SECOND_PAGE]}
        path = self.tmp / "listed-evidence.json"
        path.write_text(json.dumps({"nodes": other}), encoding="utf-8")
        code, out = self._gate(self.graph, evidence=path)
        self.assertEqual(code, 1, out)

    def test_the_field_on_a_node_whose_record_is_for_a_moved_node_is_refused(self) -> None:
        # The tree gives doe-nnsa a different parent than the record names:
        # the record's pages say nothing about this edge.
        moved = json.loads(json.dumps(self.graph))
        nnsa = index_tree(moved)[0]["doe-nnsa"]
        exec_branch = index_tree(moved)[0]["executive-branch"]
        science_parent = index_tree(moved)[0]["exec-dept-doe"]
        science_parent["children"] = [c for c in science_parent["children"] if c["id"] != "doe-nnsa"]
        exec_branch["children"].append(nnsa)
        code, out = self._gate(moved)
        self.assertEqual(code, 1, out)
        self.assertIn("placementUrlsRead", out)


if __name__ == "__main__":
    unittest.main()
