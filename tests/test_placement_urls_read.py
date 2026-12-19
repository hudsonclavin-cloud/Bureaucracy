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
        sites.write_text(json.dumps({"exec-dept-doe": [PARENT_PAGE, SECOND_PAGE + "/"]}), encoding="utf-8")
        self.sites = sites
        result = build_graph(
            [{"nodes": [], "edges": [], "budgetSummary": {"government_total_outlay_amount": 1_000_000, "record_date": "2026-06-30"}}],
            base_graph_path=base, graph_output_path=self.tmp / "graph.json", nodes_output_path=self.tmp / "n.json",
            edges_output_path=self.tmp / "e.json", validity_report_output_path=self.tmp / "v.json",
            reuse_existing_graph_payload=False, enforce_export_gate=True, evidence_path=self.evidence, sites_path=sites,
        )
        self.graph = json.loads(result.graph_path.read_text(encoding="utf-8"))
        for name, value in (("PLACEMENT_EVIDENCE_PATH", self.evidence), ("PLACEMENT_SITES_PATH", self.sites)):
            patcher = mock.patch.object(gate, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _gate(self, graph, evidence=None, sites=None):
        path = self.tmp / f"{uuid.uuid4().hex}.json"
        path.write_text(json.dumps(graph), encoding="utf-8")
        out = io.StringIO()
        with mock.patch.object(gate, "PLACEMENT_EVIDENCE_PATH", evidence or self.evidence), \
                mock.patch.object(gate, "PLACEMENT_SITES_PATH", sites or self.sites), redirect_stdout(out):
            code = gate.main(["gate", str(path)])
        return code, out.getvalue()

    def _gate_with_sites_path(self, sites_path):
        path = self.tmp / f"{uuid.uuid4().hex}.json"
        path.write_text(json.dumps(self.graph), encoding="utf-8")
        out = io.StringIO()
        with mock.patch.object(gate, "PLACEMENT_SITES_PATH", sites_path), redirect_stdout(out):
            code = gate.main(["gate", str(path)])
        return code, out.getvalue()

    def test_a_sites_file_that_cannot_be_read_is_refused_not_skipped(self) -> None:
        missing = self.tmp / "renamed-away.json"
        code, out = self._gate_with_sites_path(missing)
        self.assertNotEqual(code, 0, out)
        self.assertIn("could not be read, so no placement claim was checked", out)
        corrupt = self.tmp / "corrupt.json"
        corrupt.write_text("{not json", encoding="utf-8")
        code, out = self._gate_with_sites_path(corrupt)
        self.assertNotEqual(code, 0, out)
        self.assertIn("could not be read, so no placement claim was checked", out)
        a_list = self.tmp / "list.json"
        a_list.write_text("[]", encoding="utf-8")
        code, out = self._gate_with_sites_path(a_list)
        self.assertNotEqual(code, 0, out)
        self.assertIn("is not an object keyed by node id", out)

    def test_only_an_explicit_none_switches_the_comparison_off(self) -> None:
        code, out = self._gate_with_sites_path(None)
        self.assertEqual(code, 0, out)
        code, out = self._gate_with_sites_path(self.sites)
        self.assertEqual(code, 0, out)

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
            "not a .gov page": ("doe-nnsa", lambda n: n.__setitem__("placementUrlsRead", ["https://example.com/about"]), "does not publish as an official page"),
            "only some of the pages": ("doe-nnsa", lambda n: n.__setitem__("placementUrlsRead", [PARENT_PAGE]), "leaves out 1 of the page"),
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

    def test_the_exporter_and_the_gate_classify_a_page_alike(self) -> None:
        from data_pipeline.processors.normalize_nodes import classify_source_url
        for url in (PARENT_PAGE, "https://www.federalregister.gov/agencies/x", "https://api.usaspending.gov/x",
                    "https://www.energy.gov:8080/about", "https://www.energy.gov@evil.com/", "https://evil.com@x.gov/",
                    "https://example.com/about", "http://www.defense.mil/", "https://x.gov?a=.com"):
            with self.subTest(url=url):
                self.assertEqual(gate.placement_exporter_official(url), classify_source_url(url) == "official_site")

    def test_a_federal_register_page_is_neither_published_nor_accepted(self) -> None:
        fr = "https://www.federalregister.gov/agencies/energy-department"
        records = json.loads(json.dumps(self.records))
        records["doe-nnsa"]["placement"]["urlsRead"] = [PARENT_PAGE, fr]
        ev = self.tmp / "fr-evidence.json"
        ev.write_text(json.dumps({"nodes": records}), encoding="utf-8")
        sites = self.tmp / "fr-sites.json"
        sites.write_text(json.dumps({"exec-dept-doe": [PARENT_PAGE, fr]}), encoding="utf-8")
        good = json.loads(json.dumps(self.graph))
        index_tree(good)[0]["doe-nnsa"]["placementUrlsRead"] = [PARENT_PAGE]
        code, out = self._gate(good, evidence=ev, sites=sites)
        self.assertEqual(code, 0, out)
        bad = json.loads(json.dumps(self.graph))
        index_tree(bad)[0]["doe-nnsa"]["placementUrlsRead"] = [PARENT_PAGE, fr]
        code, out = self._gate(bad, evidence=ev, sites=sites)
        self.assertEqual(code, 1, out)
        self.assertIn("does not publish as an official page", out)

    def test_a_page_the_parent_no_longer_files_is_refused_in_the_gate(self) -> None:
        # The build published both pages; the parent's entry now holds one.
        sites = self.tmp / "narrow-sites.json"
        sites.write_text(json.dumps({"exec-dept-doe": [PARENT_PAGE]}), encoding="utf-8")
        code, out = self._gate(self.graph, sites=sites)
        self.assertEqual(code, 1, out)
        self.assertIn("is not on record under its parent", out)

    def test_a_negative_with_no_page_left_on_record_is_refused_in_the_gate(self) -> None:
        sites = self.tmp / "gone-sites.json"
        sites.write_text(json.dumps({"exec-dept-other": [PARENT_PAGE]}), encoding="utf-8")
        graph = json.loads(json.dumps(self.graph))
        index_tree(graph)[0]["doe-nnsa"].pop("placementUrlsRead")
        code, out = self._gate(graph, sites=sites)
        self.assertEqual(code, 1, out)
        self.assertIn("no page its record read is on record under its parent", out)

    def test_a_listing_whose_page_is_off_record_is_refused_in_the_gate(self) -> None:
        graph = json.loads(json.dumps(self.graph))
        science = index_tree(graph)[0]["doe-science"]
        self.assertEqual(science["placementMethod"], "name_labelled_on_parent_official_page")
        sites = self.tmp / "science-sites.json"
        sites.write_text(json.dumps({"exec-dept-doe": [SECOND_PAGE]}), encoding="utf-8")
        code, out = self._gate(graph, sites=sites)
        self.assertEqual(code, 1, out)
        self.assertIn("placementUrl", out)
        self.assertIn("not a page on record under its parent", out)

    def test_placement_checkable_false_beside_a_parent_with_pages_is_refused(self) -> None:
        graph = json.loads(json.dumps(self.graph))
        nodes = index_tree(graph)[0]
        nodes["exec-dept-doe"]["placementCheckable"] = False   # its parent (executive-branch) has no entry: expected
        code, out = self._gate(graph)
        self.assertEqual(code, 0, out)
        bad = json.loads(json.dumps(self.graph))
        index_tree(bad)[0]["doe-science"].pop("placementVerified")
        index_tree(bad)[0]["doe-science"]["placementCheckable"] = False   # parent has pages
        code, out = self._gate(bad)
        self.assertEqual(code, 1, out)
        self.assertIn("though its parent has pages on record", out)

    def test_a_node_with_no_claim_and_no_parent_page_must_carry_the_stamp(self) -> None:
        graph = json.loads(json.dumps(self.graph))
        index_tree(graph)[0]["exec-dept-doe"].pop("placementCheckable", None)
        code, out = self._gate(graph)
        self.assertEqual(code, 1, out)
        self.assertIn("not marked placement-uncheckable", out)

    def test_the_stamp_beside_a_placement_claim_is_refused(self) -> None:
        graph = json.loads(json.dumps(self.graph))
        index_tree(graph)[0]["doe-nnsa"]["placementCheckable"] = False
        code, out = self._gate(graph)
        self.assertEqual(code, 1, out)
        self.assertIn("though it carries a placement claim", out)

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


class OffRecordApplyTests(unittest.TestCase):
    """The exporter: a placement claim needs its page still filed under the tree parent."""

    def _apply(self, records, sites):
        tree = json.loads(json.dumps(BASE))
        stats = apply_evidence_to_tree(tree, records, sites=sites)
        return index_tree(tree)[0], stats

    def test_a_negative_publishes_only_the_pages_still_on_record(self) -> None:
        nodes, stats = self._apply({"doe-nnsa": _record(_not_listed([PARENT_PAGE, SECOND_PAGE]))}, {"exec-dept-doe": [PARENT_PAGE]})
        self.assertEqual(nodes["doe-nnsa"]["placementUrlsRead"], [PARENT_PAGE])
        self.assertEqual(stats["placements_not_listed_pages_dropped_off_record"], 1)

    def test_a_trailing_slash_or_an_anchor_is_the_same_page(self) -> None:
        nodes, _ = self._apply({"doe-nnsa": _record(_not_listed([PARENT_PAGE]))}, {"exec-dept-doe": [PARENT_PAGE + "/#top"]})
        self.assertEqual(nodes["doe-nnsa"]["placementUrlsRead"], [PARENT_PAGE])

    def test_a_negative_with_nothing_left_is_not_published_and_falls_back(self) -> None:
        sites = {"somewhere-else": [PARENT_PAGE]}
        nodes, stats = self._apply({"doe-nnsa": _record(_not_listed([PARENT_PAGE]))}, sites)
        self.assertNotIn("placementVerified", nodes["doe-nnsa"])
        self.assertNotIn("placementUrlsRead", nodes["doe-nnsa"])
        self.assertIs(nodes["doe-nnsa"]["placementCheckable"], False)
        self.assertEqual(stats["placements_not_listed_page_off_record"], 1)

    def test_a_listing_whose_page_is_off_record_is_not_published(self) -> None:
        nodes, stats = self._apply({"doe-science": _record(_listed())}, {"exec-dept-doe": [SECOND_PAGE]})
        self.assertNotIn("placementVerified", nodes["doe-science"])
        self.assertEqual(stats["placements_page_off_record"], 1)
        nodes, _ = self._apply({"doe-science": _record(_listed())}, {"exec-dept-doe": [PARENT_PAGE]})
        self.assertIs(nodes["doe-science"]["placementVerified"], True)


class PublishedGraphPlacementTests(unittest.TestCase):
    """The committed graph against the committed sites file, not the synthetic fixtures'."""

    def test_the_committed_graph_satisfies_the_sites_mirrors(self) -> None:
        graph_path = Path(__file__).resolve().parents[1] / "output" / "graph.json"
        if not graph_path.exists():
            self.skipTest("no published graph")
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
        nodes, parents = [], {}
        stack = [(graph, None)]
        while stack:
            node, parent = stack.pop()
            nodes.append(node)
            parents[str(node.get("id"))] = parent
            stack.extend((c, str(node.get("id"))) for c in node.get("children") or [])
        sites = gate.official_sites_for_placement(gate.PROJECT_ROOT / "data" / "verification" / "official_sites.json")
        self.assertTrue(sites)
        label = lambda n: str(n.get("id"))
        self.assertEqual(gate.placement_checkable_violations(nodes, parents, label, sites=sites), [])
        self.assertEqual(gate.placement_page_on_record_violations(nodes, parents, label, sites=sites), [])
        self.assertEqual(gate.placement_urls_read_violations(nodes, parents, label, sites=sites), [])
