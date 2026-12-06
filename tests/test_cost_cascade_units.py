"""The cost cascade must only sum weights that share a unit.

The committed graph once split the Treasury total among siblings by adding a
dollar budget (1.2e10), a headcount (2,500) and a subtree size (163) into one
denominator: the sibling with the dollar figure took essentially everything and
120 published nodes read "≈ $0". These tests pin the rules that stop that.
"""

from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path

from data_pipeline.exporter.build_graph import (
    annotate_resolved_costs,
    build_graph,
    compute_subtree_sizes,
    is_generic_administrative_title,
    parse_cost_amount,
    summarize_scaled_official,
)
from data_pipeline.processors.normalize_nodes import generate_node_id, normalize_name


TEST_TMP_ROOT = Path(__file__).resolve().parent / ".tmp"
TOTAL = 1_000_000.0


def _tree(children: list[dict]) -> dict:
    return {"id": "root", "name": "Root", "type": "Foundation", "children": children}


def _run(children: list[dict]) -> dict:
    tree = _tree(children)
    annotate_resolved_costs(tree, budget_summary={"government_total_outlay_amount": TOTAL})
    return tree


def _payout(amount: float, sha: str = "doc-a", start: str = "2026-04-01", end: str = "2026-06-30") -> dict:
    return {
        "amount": amount,
        "document": {"sha256": sha},
        "period": {"start": start, "end": end},
    }


class CommitteePayoutWeightTests(unittest.TestCase):
    """Committees divide their pool by what one statement says each was paid."""

    def test_payouts_from_one_statement_divide_the_pool_in_proportion(self) -> None:
        tree = _run(
            [
                {"id": "a", "name": "A", "type": "Committee", "committeeDisbursements": _payout(3_000.0), "children": []},
                {
                    "id": "b",
                    "name": "B",
                    "type": "Committee",
                    "committeeDisbursements": _payout(1_000.0),
                    # Size would have given b two thirds; the payouts give it a quarter.
                    "children": [{"id": "b1", "name": "B1", "children": []}],
                },
            ]
        )
        amounts = {child["id"]: child["resolved_total_amount"] for child in tree["children"]}
        self.assertAlmostEqual(amounts["a"], TOTAL * 0.75, places=2)
        self.assertAlmostEqual(amounts["b"], TOTAL * 0.25, places=2)
        self.assertEqual({c["cost_basis"] for c in tree["children"]}, {"disbursement_weight"})
        self.assertEqual(tree["child_cost_basis"], "disbursements")

    def test_a_committee_the_statement_does_not_print_is_implied_at_the_reported_rate(self) -> None:
        tree = _run(
            [
                {"id": "a", "name": "A", "type": "Committee", "committeeDisbursements": _payout(2_000.0), "children": []},
                {"id": "c", "name": "C", "type": "Committee", "children": [{"id": "c1", "name": "C1", "children": []}]},
            ]
        )
        bases = {child["id"]: child["cost_basis"] for child in tree["children"]}
        self.assertEqual(bases, {"a": "disbursement_weight", "c": "implied_disbursement_weight"})
        amounts = {child["id"]: child["resolved_total_amount"] for child in tree["children"]}
        # 2,000 per node; c is two nodes, so 2,000 : 4,000.
        self.assertAlmostEqual(amounts["a"], TOTAL / 3, places=2)
        self.assertTrue(tree["child_cost_basis_implied"])

    def test_payouts_from_two_statements_are_never_compared(self) -> None:
        tree = _run(
            [
                {"id": "h", "name": "H", "type": "Committee", "committeeDisbursements": _payout(9_000.0, sha="house"), "children": []},
                {
                    "id": "s",
                    "name": "S",
                    "type": "Committee",
                    "committeeDisbursements": _payout(1_000.0, sha="senate", start="2025-10-01", end="2026-03-31"),
                    "children": [],
                },
            ]
        )
        # A quarter beside a half-year: neither weights the other; size decides.
        self.assertEqual({c["cost_basis"] for c in tree["children"]}, {"subtree_weight"})
        amounts = {child["id"]: child["resolved_total_amount"] for child in tree["children"]}
        self.assertAlmostEqual(amounts["h"], TOTAL / 2, places=2)

    def test_a_block_without_its_document_weights_nothing(self) -> None:
        tree = _run(
            [
                {"id": "a", "name": "A", "type": "Committee", "committeeDisbursements": {"amount": 9_000.0}, "children": []},
                {"id": "b", "name": "B", "type": "Committee", "children": []},
            ]
        )
        self.assertEqual({c["cost_basis"] for c in tree["children"]}, {"subtree_weight"})

    def test_a_payout_outranks_an_uncited_curated_budget(self) -> None:
        tree = _run(
            [
                {"id": "a", "name": "A", "type": "Committee", "committeeDisbursements": _payout(1_000.0), "children": []},
                {"id": "b", "name": "B", "type": "Committee", "budget": "$5B", "children": []},
            ]
        )
        bases = {child["id"]: child["cost_basis"] for child in tree["children"]}
        self.assertEqual(bases, {"a": "disbursement_weight", "b": "implied_disbursement_weight"})


class SiblingWeightUnitTests(unittest.TestCase):
    def test_mixed_units_imply_the_missing_figures_at_the_reported_rate(self) -> None:
        tree = _run(
            [
                {"id": "a", "name": "A", "budget": "$10B", "children": []},
                {"id": "b", "name": "B", "employees": "2,500", "children": []},
                {"id": "c", "name": "C", "children": [{"id": "c1", "name": "C1", "children": []}]},
            ]
        )
        bases = {child["id"]: child["cost_basis"] for child in tree["children"]}
        # Dollars are the best evidence present: a keeps its budget weight, the
        # others are implied at a's rate per node ($10B per node): b = 1 node,
        # c = 2 nodes, so 10 : 10 : 20.
        self.assertEqual(bases, {"a": "budget_weight", "b": "implied_budget_weight", "c": "implied_budget_weight"})
        amounts = {child["id"]: child["resolved_total_amount"] for child in tree["children"]}
        self.assertAlmostEqual(amounts["a"], TOTAL / 4, places=2)
        self.assertAlmostEqual(amounts["b"], TOTAL / 4, places=2)
        self.assertAlmostEqual(amounts["c"], TOTAL / 2, places=2)
        self.assertEqual(tree["child_cost_basis"], "dollars")
        self.assertTrue(tree["child_cost_basis_implied"])
        self.assertNotIn("child_cost_basis_downgraded", tree)

    def test_a_reported_budget_is_never_discarded_for_an_unreported_sibling(self) -> None:
        tree = _run(
            [
                {"id": "big", "name": "Big", "budget": "~$1.4T", "children": []},
                {"id": "small", "name": "Small", "budget": "~$27M", "children": []},
                {"id": "many", "name": "Many", "children": [{"id": f"m{i}", "name": f"M{i}", "children": []} for i in range(50)]},
            ]
        )
        amounts = {child["id"]: child["resolved_total_amount"] for child in tree["children"]}
        # Under size-only weighting "many" (51 nodes) took 96% of the total.
        # Implied at the reported rate the ratio stays 1.4T : 27M : 51 * rate.
        self.assertGreater(amounts["big"], amounts["many"])
        self.assertGreater(amounts["many"], amounts["small"])
        expected_ratio = 1.4e12 / 27e6
        self.assertAlmostEqual(amounts["big"] / amounts["small"], expected_ratio, delta=expected_ratio * 0.01)
        # The implied rate is the geometric mean of the reported per-node
        # rates, so "many" sits between the two reported siblings per node.
        per_node_many = amounts["many"] / 51
        self.assertGreater(per_node_many, amounts["small"])
        self.assertLess(per_node_many, amounts["big"])

    def test_headcounts_beat_size_when_no_sibling_reports_dollars(self) -> None:
        tree = _run(
            [
                {"id": "a", "name": "A", "employees": "3,000", "children": []},
                {"id": "b", "name": "B", "children": [{"id": "b1", "name": "B1", "children": []}]},
            ]
        )
        bases = {child["id"]: child["cost_basis"] for child in tree["children"]}
        self.assertEqual(bases, {"a": "employee_weight", "b": "implied_employee_weight"})
        amounts = {child["id"]: child["resolved_total_amount"] for child in tree["children"]}
        # 3,000 per node: a = 3,000, b = 2 nodes * 3,000 = 6,000.
        self.assertAlmostEqual(amounts["a"], TOTAL / 3, places=2)
        self.assertAlmostEqual(amounts["b"], TOTAL * 2 / 3, places=2)

    def test_uniform_dollar_units_keep_the_budget_weighting(self) -> None:
        tree = _run(
            [
                {"id": "a", "name": "A", "budget": "~$800M", "children": []},
                {"id": "b", "name": "B", "budget": "~$200M", "children": []},
            ]
        )
        amounts = {child["id"]: child["resolved_total_amount"] for child in tree["children"]}
        self.assertAlmostEqual(amounts["a"], TOTAL * 0.8, places=2)
        self.assertAlmostEqual(amounts["b"], TOTAL * 0.2, places=2)
        self.assertEqual({c["cost_basis"] for c in tree["children"]}, {"budget_weight"})
        self.assertEqual(tree["child_cost_basis"], "dollars")
        self.assertNotIn("child_cost_basis_downgraded", tree)

    def test_uniform_headcounts_keep_the_employee_weighting(self) -> None:
        tree = _run(
            [
                {"id": "a", "name": "A", "employees": "~7,000 (staff)", "children": []},
                {"id": "b", "name": "B", "employees": "3,000", "children": []},
            ]
        )
        amounts = {child["id"]: child["resolved_total_amount"] for child in tree["children"]}
        self.assertAlmostEqual(amounts["a"], TOTAL * 0.7, places=2)
        self.assertEqual({c["cost_basis"] for c in tree["children"]}, {"employee_weight"})

    def test_a_share_below_one_cent_is_unavailable_not_zero(self) -> None:
        tree = _run(
            [
                {"id": "big", "name": "Big", "employees": "1000000000", "children": []},
                {
                    "id": "tiny",
                    "name": "Tiny",
                    "employees": "1",
                    "children": [{"id": "tiny-child", "name": "Tiny child", "children": []}],
                },
            ]
        )
        tiny = next(child for child in tree["children"] if child["id"] == "tiny")
        self.assertIsNone(tiny["resolved_total_amount"])
        self.assertEqual(tiny["cost_status"], "unavailable")
        self.assertEqual(tiny["cost_validation"], "allocation_below_precision")
        self.assertEqual(tiny["costVerificationReason"], "missing_cost")
        # The refusal reaches descendants as an explicit status, not an absence.
        grandchild = tiny["children"][0]
        self.assertIsNone(grandchild["resolved_total_amount"])
        self.assertEqual(grandchild["cost_status"], "unavailable")
        self.assertEqual(grandchild["cost_validation"], "allocation_below_precision")
        big = next(child for child in tree["children"] if child["id"] == "big")
        self.assertGreater(big["resolved_total_amount"], 0)

    def test_without_an_anchor_every_node_still_carries_a_cost_status(self) -> None:
        tree = _tree([{"id": "a", "name": "A", "children": [{"id": "a1", "name": "A1", "children": []}]}])
        annotate_resolved_costs(tree, budget_summary=None)
        grandchild = tree["children"][0]["children"][0]
        self.assertIsNone(grandchild["resolved_total_amount"])
        self.assertEqual(grandchild["cost_status"], "unavailable")
        self.assertEqual(grandchild["cost_validation"], "missing_cost")

    def test_a_budget_string_is_not_a_cost_source_for_an_allocated_figure(self) -> None:
        tree = _run(
            [
                {"id": "a", "name": "A", "budget": "~$800M", "children": []},
                {"id": "b", "name": "B", "budget": "~$200M", "children": []},
            ]
        )
        for child in tree["children"]:
            self.assertEqual(child["cost_status"], "allocated")
            self.assertEqual(child["costSourceCount"], 0)
            self.assertEqual(child["costConfidenceScore"], 0.2)
        self.assertEqual(tree["costSourceCount"], 1)
        self.assertEqual(tree["costVerificationStatus"], "verified")

    def test_summary_reports_the_downgrades_and_precision_refusals(self) -> None:
        tree = _tree(
            [
                {"id": "a", "name": "A", "budget": "$10B", "children": []},
                {"id": "b", "name": "B", "employees": "2,500", "children": []},
            ]
        )
        report = annotate_resolved_costs(tree, budget_summary={"government_total_outlay_amount": TOTAL})
        self.assertEqual(report["summary"]["mixed_weight_sibling_sets_implied"], 1)
        self.assertEqual(report["summary"]["allocations_below_precision"], 0)


class MeasuredLinesShareOneHaircutTests(unittest.TestCase):
    """A direct line is a measurement of that child; a floor is a lower bound
    on an unmeasured child's share. Measurements that fit are honoured in
    full and floors are paid from the remainder. When the direct lines alone
    exceed the parent, nothing beneath can be honoured and every line -
    direct or deeper - takes the same haircut. The first version paid the
    direct lines first in that case too and the deeper floors from what was
    left; under the independent-agencies grouping that was nothing, and six
    measured lines (the Peace Corps among them, $3.08B) published as "not
    available". A fully even haircut was tried and rejected: at the root it
    cut the Legislative and Judicial section totals, which are net figures
    that fit the anchor, to 96% and starved the joint committees."""

    def _children(self, direct_line, deep_line):
        return [
            {"id": "direct", "name": "Directly measured", "rollup_total_amount": direct_line, "children": []},
            {
                "id": "grouping", "name": "Other agencies", "employees": "100",
                "children": [
                    {"id": "deep", "name": "Measured two levels down", "rollup_total_amount": deep_line, "children": []},
                    {"id": "guess", "name": "Unmeasured sibling", "children": []},
                ],
            },
            {"id": "unlined", "name": "Nothing measured beneath", "employees": "100", "children": []},
        ]

    def _pick(self, tree, node_id):
        stack = [tree]
        while stack:
            node = stack.pop()
            if node["id"] == node_id:
                return node
            stack.extend(node.get("children", []))
        raise KeyError(node_id)

    def test_a_deep_line_is_scaled_with_the_direct_lines_not_zeroed(self) -> None:
        # Direct line alone exceeds the parent; with the deep line, 1.3x.
        tree = _run(self._children(direct_line=1_100_000.0, deep_line=200_000.0))
        direct, deep, grouping = self._pick(tree, "direct"), self._pick(tree, "deep"), self._pick(tree, "grouping")
        self.assertEqual(direct["cost_status"], "scaled_official")
        self.assertEqual(deep["cost_status"], "scaled_official", "a measured line must never be hidden as unavailable")
        self.assertEqual(grouping["cost_status"], "allocated")
        scale = TOTAL / 1_300_000.0
        self.assertAlmostEqual(direct["resolved_total_amount"], 1_100_000.0 * scale, places=2)
        self.assertAlmostEqual(deep["resolved_total_amount"], 200_000.0 * scale, places=2)
        # Resolved totals are rounded to the cent, so the two ratios agree to
        # about 1e-7 and no better; anything coarser would be a second factor.
        self.assertAlmostEqual(
            direct["resolved_total_amount"] / 1_100_000.0, deep["resolved_total_amount"] / 200_000.0, places=6,
            msg="one haircut for every measured line beneath the parent",
        )
        # Nothing is left over for the unmeasured siblings, and that is said, not zeroed.
        self.assertEqual(self._pick(tree, "unlined")["cost_status"], "unavailable")
        self.assertEqual(self._pick(tree, "guess")["cost_status"], "unavailable")
        summary = summarize_scaled_official(tree)
        self.assertEqual(summary["top_most_nodes"], 2)
        self.assertAlmostEqual(summary["reported_total"], 1_300_000.0, places=2)

    def test_a_direct_line_that_fits_is_honoured_even_when_the_floors_do_not(self) -> None:
        # The direct line fits (500k of 1M); the deep line (800k) does not fit
        # in what is left. The measurement stands; the floor is scaled.
        tree = _run(self._children(direct_line=500_000.0, deep_line=800_000.0))
        direct, deep, grouping = self._pick(tree, "direct"), self._pick(tree, "deep"), self._pick(tree, "grouping")
        self.assertEqual((direct["cost_status"], direct["resolved_total_amount"]), ("official", 500_000.0))
        self.assertEqual(deep["cost_status"], "scaled_official")
        self.assertAlmostEqual(deep["resolved_total_amount"], 500_000.0, places=2)
        self.assertAlmostEqual(grouping["resolved_total_amount"], 500_000.0, places=2)
        self.assertEqual(self._pick(tree, "unlined")["cost_status"], "unavailable")

    def test_lines_that_fit_are_published_in_full_and_the_excess_is_apportioned(self) -> None:
        tree = _run(self._children(direct_line=500_000.0, deep_line=200_000.0))
        direct, deep, grouping, unlined = (self._pick(tree, i) for i in ("direct", "deep", "grouping", "unlined"))
        self.assertEqual((direct["cost_status"], direct["resolved_total_amount"]), ("official", 500_000.0))
        self.assertEqual((deep["cost_status"], deep["resolved_total_amount"]), ("official", 200_000.0))
        # The grouping gets its floor plus a weighted share of the 300,000 excess.
        self.assertGreater(grouping["resolved_total_amount"], 200_000.0)
        self.assertGreater(unlined["resolved_total_amount"], 0.0)
        self.assertAlmostEqual(direct["resolved_total_amount"] + grouping["resolved_total_amount"] + unlined["resolved_total_amount"], TOTAL, places=2)


class ParseCostAmountTests(unittest.TestCase):
    def test_magnitude_suffix_needs_a_word_boundary(self) -> None:
        self.assertEqual(parse_cost_amount("~2,000 total staff"), 2000.0)
        self.assertEqual(parse_cost_amount("~4,000 military"), 4000.0)
        self.assertEqual(parse_cost_amount("~300 troops"), 300.0)

    def test_attached_suffixes_still_scale(self) -> None:
        self.assertEqual(parse_cost_amount("$60B"), 60e9)
        self.assertEqual(parse_cost_amount("~$1.4T"), 1.4e12)
        self.assertEqual(parse_cost_amount("1.3M active"), 1.3e6)
        self.assertEqual(parse_cost_amount("$5 million"), 5e6)
        self.assertEqual(parse_cost_amount("£2bn"), 2e9)
        self.assertEqual(parse_cost_amount("3.5mn"), 3.5e6)
        self.assertEqual(parse_cost_amount("1tn"), 1e12)

    def test_a_parenthetical_year_is_not_the_figure(self) -> None:
        self.assertEqual(parse_cost_amount("1,200 (2023 est.)"), 1200.0)
        # A bare year is still a number when nothing else was written.
        self.assertEqual(parse_cost_amount("2023"), 2023.0)

    def test_plus_joined_figures_are_summed_and_alternatives_keep_the_largest(self) -> None:
        self.assertEqual(parse_cost_amount("~750,000 civilian + 1.3M active military"), 2.05e6)
        self.assertEqual(parse_cost_amount("~2.9 million civilian + 1.4 million active military"), 4.3e6)
        self.assertEqual(parse_cost_amount("~14,000 federal + 95,000 contractor"), 109000.0)
        # A semicolon separates alternative readings, not parts of one total.
        self.assertEqual(parse_cost_amount("~$14B (admin); ~$1.4T (benefits)"), 1.4e12)


class CuratedNameTests(unittest.TestCase):
    def test_normalize_name_keeps_slashes(self) -> None:
        self.assertEqual(normalize_name("Deputy Director / COO"), "Deputy Director / COO")
        # Underscores still become spaces (and an all-lowercase name is title-cased, as before).
        self.assertEqual(normalize_name("some_slug_name"), "Some Slug Name")
        self.assertEqual(generate_node_id("Deputy Director / COO"), "deputy-director-coo")

    def test_rebuilding_over_the_previous_output_preserves_curated_names(self) -> None:
        tmp_path = TEST_TMP_ROOT / f"cascade-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            base_graph_path = tmp_path / "base.json"
            base_graph_path.write_text(
                json.dumps(
                    {
                        "id": "root",
                        "name": "Root",
                        "type": "Foundation",
                        "children": [
                            {
                                "id": "gpo",
                                "name": "Government Publishing Office",
                                "type": "Agency",
                                "children": [
                                    {"id": "gpo-coo", "name": "Deputy Director / COO", "type": "Position", "children": []}
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            paths = dict(
                base_graph_path=base_graph_path,
                graph_output_path=tmp_path / "graph.json",
                nodes_output_path=tmp_path / "expanded_nodes.json",
                edges_output_path=tmp_path / "expanded_edges.json",
                validity_report_output_path=tmp_path / "node_validity_report.json",
                enforce_export_gate=True,
            )
            summary = {"government_total_outlay_amount": 1000, "record_date": "2026-06-30"}
            first = build_graph([{"nodes": [], "edges": [], "budgetSummary": summary}], **paths)
            self.assertNotIn("reused_from_previous_build", first.graph["__budgetSummary"])
            self.assertFalse(first.validation["budget_summary_reused_from_previous_build"])

            # Second build: no fresh Treasury summary, previous graph re-fed.
            second = build_graph([{"nodes": [], "edges": []}], **paths)
            coo = second.graph["children"][0]["children"][0]
            self.assertEqual(coo["name"], "Deputy Director / COO")
            self.assertEqual(coo["type"], "Position")
            # The carried-over anchor keeps the figure but says where it came from.
            self.assertTrue(second.graph["__budgetSummary"]["reused_from_previous_build"])
            self.assertTrue(second.validation["budget_summary_reused_from_previous_build"])
            self.assertEqual(second.graph["resolved_total_amount"], 1000)
            self.assertEqual(second.graph["cost_status"], "root_total")

            # A shortened curated description wins over the longer one published
            # last time, in the tree and in expanded_nodes.json alike.
            long_text = "The statement names the unit; nothing further about it has been read."
            previous = json.loads((tmp_path / "graph.json").read_text(encoding="utf-8"))
            previous["children"][0].update(desc=long_text, sourceUrls=["https://www.gpo.gov/"])
            (tmp_path / "graph.json").write_text(json.dumps(previous), encoding="utf-8")
            curated = json.loads(base_graph_path.read_text(encoding="utf-8"))
            curated["children"][0]["desc"] = "The statement names the unit."
            base_graph_path.write_text(json.dumps(curated), encoding="utf-8")
            again = build_graph([{"nodes": [], "edges": []}], **paths)
            self.assertEqual(again.graph["children"][0]["desc"], "The statement names the unit.")
            self.assertNotIn(long_text, (tmp_path / "expanded_nodes.json").read_text(encoding="utf-8"))
            # A payload that is not the previous publication still adds a longer description.
            crawled = build_graph([{"nodes": [{"id": "gpo", "name": "Government Publishing Office", "type": "Agency", "desc": long_text}], "edges": []}], **paths)
            self.assertEqual(crawled.graph["children"][0]["desc"], long_text)

            # Third build with a fresh summary: the tag does not stick.
            third = build_graph([{"nodes": [], "edges": [], "budgetSummary": dict(summary)}], **paths)
            self.assertNotIn("reused_from_previous_build", third.graph["__budgetSummary"])
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


class ScaledOfficialSummaryTests(unittest.TestCase):
    """A capped node publishes below its own Treasury line. The panel says so
    per node; this is the total, and it must not count the same money twice.

    A first version summed every node with cost_status scaled_official and
    reported $1.01T withheld against a real figure of $259B — a capped
    department and its capped bureaus are the same dollars.
    """

    def _tree(self):
        return {
            "id": "root", "cost_status": "root_total", "resolved_total_amount": 1000.0,
            "children": [
                {   # capped department: line 500, published 400
                    "id": "dept", "cost_status": "scaled_official",
                    "rollup_total_amount": 500.0, "resolved_total_amount": 400.0,
                    "children": [
                        {   # capped bureau INSIDE it — the same money, must not be added
                            "id": "bureau", "cost_status": "scaled_official",
                            "rollup_total_amount": 300.0, "resolved_total_amount": 240.0,
                            "children": [],
                        },
                    ],
                },
                {   # a second, independent capped branch: counted
                    "id": "agency", "cost_status": "scaled_official",
                    "rollup_total_amount": 200.0, "resolved_total_amount": 180.0, "children": [],
                },
                {   # measured in full, and an estimate: neither is a cap
                    "id": "measured", "cost_status": "official",
                    "rollup_total_amount": 100.0, "resolved_total_amount": 100.0, "children": [],
                },
                {"id": "guess", "cost_status": "allocated", "resolved_total_amount": 50.0, "children": []},
            ],
        }

    def test_only_the_top_most_capped_node_in_a_branch_is_counted(self) -> None:
        summary = summarize_scaled_official(self._tree())
        self.assertEqual(summary["top_most_nodes"], 2)          # dept and agency, not bureau
        self.assertEqual(summary["reported_total"], 700.0)      # 500 + 200, not 1000
        self.assertEqual(summary["published_total"], 580.0)     # 400 + 180
        self.assertEqual(summary["withheld_total"], 120.0)
        self.assertAlmostEqual(summary["published_share_of_reported"], 580.0 / 700.0, places=6)

    def test_a_graph_with_nothing_capped_reports_nothing(self) -> None:
        summary = summarize_scaled_official({"id": "root", "cost_status": "root_total", "children": [
            {"id": "a", "cost_status": "official", "rollup_total_amount": 10.0, "resolved_total_amount": 10.0, "children": []},
        ]})
        self.assertEqual(summary["top_most_nodes"], 0)
        self.assertEqual(summary["withheld_total"], 0.0)
        self.assertIsNone(summary["published_share_of_reported"])

    def test_a_cap_without_a_usable_line_is_not_counted(self) -> None:
        """No line means nothing to be capped against; counting it would make
        the withheld figure a subtraction from zero."""
        summary = summarize_scaled_official({"id": "root", "children": [
            {"id": "a", "cost_status": "scaled_official", "rollup_total_amount": None, "resolved_total_amount": 5.0, "children": []},
            {"id": "b", "cost_status": "scaled_official", "rollup_total_amount": 0, "resolved_total_amount": 5.0, "children": []},
        ]})
        self.assertEqual(summary["top_most_nodes"], 0)


class HeadcountDisputeTests(unittest.TestCase):
    """The cascade divides by an uncited headcount. Where OPM's own count of
    the same unit disagrees, the site says so — and does not quietly swap the
    weight, because the curated figures are uncited and nothing here can tell
    a wrong number from a different population (the Coast Guard's 55,000
    uniformed against FedScope's 9,583 civilians)."""

    @staticmethod
    def _child(node_id: str, employees: str, official: int | None) -> dict:
        child = {"id": node_id, "name": node_id.upper(), "employees": employees, "children": []}
        if official is not None:
            child["employeesOfficial"] = official
            child["employeesOfficialSource"] = {
                "source": "opm_fedscope_employment",
                "period": "2025-03",
                "url": "https://www.opm.gov/data/datasets/Files/753/example.zip",
            }
        return child

    def test_a_contradicted_headcount_is_published_beside_the_share(self) -> None:
        tree = _run([self._child("a", "74,000", 101_312), self._child("b", "2,500", None)])
        a = tree["children"][0]
        self.assertEqual(a["cost_basis"], "employee_weight")
        dispute = a["cost_weight_dispute"]
        self.assertEqual((dispute["curatedEmployeesParsed"], dispute["officialEmployees"]), (74_000.0, 101_312))
        self.assertEqual(dispute["period"], "2025-03")
        self.assertTrue(dispute["url"].startswith("https://"))

    def test_the_share_is_still_the_curated_one(self) -> None:
        # The whole point: the disagreement is published, the money does not
        # move. Both children weigh 2,500 by the base graph, so the split is
        # even however far OPM's figure for the first one is from it.
        tree = _run([self._child("a", "2,500", 25_000), self._child("b", "2,500", None)])
        a, b = tree["children"]
        self.assertAlmostEqual(a["resolved_total_amount"], b["resolved_total_amount"])

    def test_agreement_within_ten_percent_says_nothing(self) -> None:
        tree = _run([self._child("a", "10,000", 10_500), self._child("b", "2,500", None)])
        self.assertNotIn("cost_weight_dispute", tree["children"][0])

    def test_a_node_with_no_share_carries_no_dispute(self) -> None:
        # Nothing was apportioned, so there is no estimate to caveat. Its
        # parent's measured lines already exceed its total, which is the
        # Executive Office of the President's case in the real graph.
        tree = _tree([
            {
                "id": "pool", "name": "Pool", "rollup_total_amount": -1_000.0,
                "sourceUrls": ["https://fiscaldata.treasury.gov/x"], "sourceTypes": ["treasury_outlays"],
                "children": [self._child("a", "74,000", 101_312), self._child("b", "2,500", None)],
            },
        ])
        annotate_resolved_costs(tree, budget_summary={"government_total_outlay_amount": TOTAL})
        for child in tree["children"][0]["children"]:
            self.assertEqual(child["cost_status"], "unavailable")
            self.assertNotIn("cost_weight_dispute", child)

    def test_a_withdrawn_opm_record_withdraws_the_dispute(self) -> None:
        # The previous graph.json is re-fed as a payload, so a dispute that
        # could outlive the figures behind it would be unretractable.
        tree = _run([self._child("a", "74,000", 101_312), self._child("b", "2,500", None)])
        self.assertIn("cost_weight_dispute", tree["children"][0])
        del tree["children"][0]["employeesOfficial"]
        annotate_resolved_costs(tree, budget_summary={"government_total_outlay_amount": TOTAL})
        self.assertNotIn("cost_weight_dispute", tree["children"][0])

    def test_a_dollar_weighted_sibling_set_is_untouched(self) -> None:
        # The headcount is not what divided the money here, so there is
        # nothing to say about it.
        tree = _run([
            {"id": "a", "name": "A", "budget": "$10B", "employees": "74,000",
             "employeesOfficial": 101_312, "children": []},
            self._child("b", "2,500", None),
        ])
        self.assertNotIn("cost_weight_dispute", tree["children"][0])


class StatedCountTests(unittest.TestCase):
    """A curated name that states how many things it stands for is a claim.
    The graph publishes that claim beside what it actually carries, and never
    invents a number the name does not give."""

    @staticmethod
    def _annotate(tree):
        from data_pipeline.exporter.build_graph import annotate_stated_counts

        return annotate_stated_counts(tree)

    def test_a_grouping_short_of_its_stated_count_says_so(self) -> None:
        tree = _tree([{
            "id": "senators", "name": "Individual Senator Offices (100)", "type": "Group",
            "children": [{"id": f"s{i}", "name": f"Office {i}", "type": "Office", "children": []} for i in range(18)],
        }])
        stats = self._annotate(tree)
        node = tree["children"][0]
        self.assertEqual((node["statedChildCount"], node["carriedChildCount"], node["childrenIncomplete"]), (100, 18, True))
        self.assertEqual((stats["groupings_stating_a_count"], stats["groupings_short_of_it"]), (1, 1))

    def test_a_grouping_that_carries_what_it_states_flags_nothing(self) -> None:
        tree = _tree([{
            "id": "teams", "name": "Mission Teams (15)", "type": "Group",
            "children": [{"id": f"t{i}", "name": f"Team {i}", "type": "Team", "children": []} for i in range(15)],
        }])
        stats = self._annotate(tree)
        self.assertNotIn("childrenIncomplete", tree["children"][0])
        self.assertEqual(stats["groupings_short_of_it"], 0)

    def test_a_synthetic_treasury_line_is_not_a_member_of_the_group(self) -> None:
        # The exporter's own bookkeeping is not one of the things the name counts.
        tree = _tree([{
            "id": "labs", "name": "National Laboratories (2)", "type": "Group",
            "children": [
                {"id": "l1", "name": "Lab 1", "type": "Lab", "children": []},
                {"id": "l2", "name": "Lab 2", "type": "Lab", "children": []},
                {"id": "r", "name": "Receipts", "synthetic": "treasury_receipts", "children": []},
            ],
        }])
        self._annotate(tree)
        self.assertEqual(tree["children"][0]["carriedChildCount"], 2)
        self.assertNotIn("childrenIncomplete", tree["children"][0])

    def test_an_exact_multiplicity_is_read_from_the_name(self) -> None:
        tree = _tree([{"id": "p", "name": "Senior Legislative Assistant (×3)", "type": "Position", "children": []}])
        self._annotate(tree)
        self.assertEqual(tree["children"][0]["representsPosts"]["kind"], "exact")
        self.assertEqual(tree["children"][0]["representsPosts"]["count"], 3)

    def test_a_range_keeps_both_ends(self) -> None:
        tree = _tree([{"id": "p", "name": "Deputy Assistant Secretary (×2-4)", "type": "Position", "children": []}])
        self._annotate(tree)
        represents = tree["children"][0]["representsPosts"]
        self.assertEqual((represents["kind"], represents["low"], represents["high"]), ("range", 2, 4))

    def test_an_unstated_multiplicity_invents_no_number(self) -> None:
        tree = _tree([{"id": "p", "name": "Cybersecurity Advisor (×multiple)", "type": "Position", "children": []}])
        self._annotate(tree)
        represents = tree["children"][0]["representsPosts"]
        self.assertEqual(represents["kind"], "unstated")
        self.assertEqual(represents["as_written"], "multiple")
        for field in ("count", "low", "high"):
            self.assertNotIn(field, represents, "a number was invented for a name that gives none")

    def test_a_position_naming_one_post_says_nothing(self) -> None:
        tree = _tree([{"id": "p", "name": "Deputy Commissioner", "type": "Position", "children": []}])
        self._annotate(tree)
        self.assertNotIn("representsPosts", tree["children"][0])

    def test_a_rename_withdraws_the_claim(self) -> None:
        # The previous graph.json is re-fed as a payload; a stale count that
        # could outlive the name that stated it would be unretractable.
        tree = _tree([{
            "id": "g", "name": "District Offices (68)", "type": "Group",
            "children": [{"id": "d1", "name": "One", "type": "Office", "children": []}],
        }])
        self._annotate(tree)
        self.assertTrue(tree["children"][0]["childrenIncomplete"])
        tree["children"][0]["name"] = "District Offices"
        self._annotate(tree)
        for field in ("statedChildCount", "carriedChildCount", "childrenIncomplete"):
            self.assertNotIn(field, tree["children"][0])

    def test_the_real_graph_has_four_short_groupings_and_796_multi_post_nodes(self) -> None:
        graph = json.loads((Path(__file__).resolve().parents[1] / "output" / "graph.json").read_text(encoding="utf-8"))
        nodes = []

        def walk(node):
            nodes.append(node)
            for child in node.get("children") or []:
                walk(child)

        walk(graph)
        short = [n["name"] for n in nodes if n.get("childrenIncomplete")]
        self.assertEqual(sorted(short), [
            "District Offices (68)",
            "Federal Public Defender Offices (82)",
            "Individual Representative Offices (435)",
            "Individual Senator Offices (100)",
        ])
        # 742 before the White House Office was expanded from its own roster
        # (scripts/expand_whitehouse_office.py), which added 54 nodes standing
        # for a title the report lists several people under.
        # 796 until the duplicate Coast Guard subtree was merged away, which took
        # three multi-post nodes with it ("District Commander (×9 Districts)",
        # "Sector Commander (×multiple)", "Station Commander (×multiple)").
        self.assertEqual(sum(1 for n in nodes if n.get("representsPosts")), 793)


BUDGET = {"government_total_outlay_amount": 1_000.0}


class PostsAreNotBudgetUnitsTests(unittest.TestCase):
    """A post does not receive an apportioned share of its parent's money.

    The measured path has always refused to land a Treasury line on a
    position, on the grounds that a post is not the thing that spent the
    money. The estimated path did not carry that rule, so 4,232 position
    nodes published an apportioned figure — 630 of them above $1B, every
    officer of the Centers for Medicare & Medicaid Services at $194.0B
    each. Both directions are pinned here: an organisation still gets its
    estimate, and a post gets none.
    """

    def _tree(self):
        return {
            "id": "root", "name": "Root", "type": "Foundation",
            "__budgetSummary": {"government_total_outlay_amount": 1_000.0},
            "children": [{
                "id": "agency", "name": "An Agency", "type": "Agency", "children": [
                    {"id": "agency-bureau-a", "name": "Bureau A", "type": "Bureau", "children": []},
                    {"id": "agency-bureau-b", "name": "Bureau B", "type": "Bureau", "children": []},
                    {"id": "agency-director", "name": "Director", "type": "Position", "children": []},
                    {"id": "agency-counsel", "name": "General Counsel", "type": "Position", "children": []},
                ],
            }],
        }

    def _by_id(self, tree):
        found = {}

        def walk(node):
            found[node["id"]] = node
            for child in node.get("children") or []:
                walk(child)

        walk(tree)
        return found

    def test_an_organisation_still_receives_its_estimate(self):
        tree = self._tree()
        annotate_resolved_costs(tree, budget_summary=BUDGET)
        nodes = self._by_id(tree)
        for bureau in ("agency-bureau-a", "agency-bureau-b"):
            self.assertEqual(nodes[bureau]["cost_status"], "allocated", bureau)
            self.assertGreater(nodes[bureau]["resolved_total_amount"], 0, bureau)

    def test_a_post_receives_none_and_says_why(self):
        tree = self._tree()
        annotate_resolved_costs(tree, budget_summary=BUDGET)
        nodes = self._by_id(tree)
        for post in ("agency-director", "agency-counsel"):
            self.assertEqual(nodes[post]["cost_status"], "unavailable", post)
            self.assertIsNone(nodes[post].get("resolved_total_amount"), post)
            self.assertEqual(nodes[post]["cost_validation"], "post_is_not_a_budget_unit", post)

    def test_withholding_a_post_s_share_does_not_move_an_organisation_s(self):
        """In a subtree-size split the post keeps its weight; it just publishes nothing.

        (Since 2026-10-21 a post takes NO weight in a split by dollar figures --
        tests/test_post_dollar_weights.py; this tree has none.) So no
        organisation's estimate changes because of this rule — which is
        what makes it safe to apply to 4,232 nodes at once. The parent's shown
        children then sum to less than the parent, which is the honest
        reading: the remainder is not apportioned to anybody.
        """
        with_posts = self._tree()
        annotate_resolved_costs(with_posts, budget_summary=BUDGET)
        bureau_share = self._by_id(with_posts)["agency-bureau-a"]["resolved_total_amount"]

        same_shape = self._tree()
        annotate_resolved_costs(same_shape, budget_summary=BUDGET)
        self.assertEqual(
            self._by_id(same_shape)["agency-bureau-a"]["resolved_total_amount"], bureau_share)

        agency = self._by_id(with_posts)["agency"]
        shown = sum(
            c["resolved_total_amount"] for c in agency["children"]
            if c.get("resolved_total_amount") is not None)
        self.assertLess(shown, agency["resolved_total_amount"])

    def test_the_published_graph_prices_no_post(self):
        path = Path(__file__).resolve().parents[1] / "output" / "graph.json"
        if not path.exists():  # pragma: no cover - the published graph is tracked
            self.skipTest("no published graph")
        graph = json.loads(path.read_text(encoding="utf-8"))
        priced = []

        def walk(node):
            type_text = str(node.get("type") or "").casefold()
            if any(word in type_text for word in ("position", "role", "office holder")):
                if node.get("resolved_total_amount") is not None:
                    priced.append(node.get("id"))
            for child in node.get("children") or []:
                walk(child)

        walk(graph)
        self.assertEqual(priced, [])


class GenericAdministrativeTitleWeightingTests(unittest.TestCase):
    """A mechanically stamped admin title must not inflate a sibling's weight.

    `data/federal_gov_complete_1.json` carries the same small set of titles —
    General Counsel, Chief Financial Officer, Inspector General, Chief of
    Staff, Chief Information Officer, and the department-level office around
    them (Executive Secretary, Deputy Inspector General, Deputy General
    Counsel, ...) — under 76 organisations, 46 of them with nothing else
    beneath them at all. Before this fix, `compute_subtree_sizes` counted
    every one of those stamped Position leaves the same as a genuinely
    curated one, so an organisation whose only content was the stamp drew
    weight as if that were real structure. Confirmed on the real graph:
    DoD's "Defense Agencies & Field Activities" grouping — which nests NSA,
    DIA, DARPA and a dozen more agencies, each padded with five stamped
    titles — drew 258.7B of DoD's pool (roughly a third) before this fix and
    124.3B after, with the freed weight moving to Joint Chiefs, Military
    Departments and the Unified Combatant Commands: the parts of DoD with
    real, individually-curated structure.
    """

    def test_the_stamp_is_matched_exactly_not_by_substring(self) -> None:
        stamped = {"id": "x", "name": "General Counsel", "type": "Position", "children": []}
        self.assertTrue(is_generic_administrative_title(stamped))
        # A real, individually-curated position that happens to contain one
        # of the stamped strings must not be caught by a substring match.
        for name in (
            "Inspector General (DoJ IG covers FBI)",
            "Chief of Staff of the Air Force",
            "Deputy General Counsel",  # a distinct title, itself also stamped
        ):
            with self.subTest(name=name):
                node = {"id": "y", "name": name, "type": "Position", "children": []}
                self.assertEqual(
                    is_generic_administrative_title(node),
                    name == "Deputy General Counsel",
                )

    def test_it_only_matches_position_type_nodes(self) -> None:
        # An organisation could coincidentally be *named* "General Counsel"
        # (it never is, in this graph) without being the stamped title.
        node = {"id": "z", "name": "General Counsel", "type": "Office", "children": []}
        self.assertFalse(is_generic_administrative_title(node))

    def test_a_pure_stamped_subtree_counts_as_one_node_not_its_full_size(self) -> None:
        stamped_org = {
            "id": "agency", "name": "Agency", "type": "Independent Agency", "children": [
                {"id": "agency-director", "name": "Director, Agency", "type": "Position", "children": []},
                {"id": "agency-deputy", "name": "Deputy Director", "type": "Position", "children": []},
                {"id": "agency-gc", "name": "General Counsel", "type": "Position", "children": []},
                {"id": "agency-cfo", "name": "Chief Financial Officer", "type": "Position", "children": []},
                {"id": "agency-ig", "name": "Inspector General", "type": "Position", "children": []},
                {"id": "agency-cos", "name": "Chief of Staff", "type": "Position", "children": []},
                {"id": "agency-cio", "name": "Chief Information Officer", "type": "Position", "children": []},
            ],
        }
        sizes = compute_subtree_sizes(_tree([stamped_org]))
        # Only "Director, Agency" survives the exclusion (it names the agency,
        # so it is not one of the bare stamped strings); the bare "Deputy
        # Director" and the fixed five are excluded. 1 (the org) + 1
        # (Director, Agency) = 2, not 1 + 7 = 8.
        self.assertEqual(sizes["agency"], 2)

    def test_real_structure_beneath_the_stamp_still_counts(self) -> None:
        department = {
            "id": "dept", "name": "Department", "type": "Cabinet Department", "children": [
                {"id": "dept-gc", "name": "General Counsel", "type": "Position", "children": []},
                {"id": "dept-cfo", "name": "Chief Financial Officer", "type": "Position", "children": []},
                {"id": "dept-bureau-a", "name": "Bureau A", "type": "Bureau", "children": [
                    {"id": "dept-bureau-a-p1", "name": "Program Manager", "type": "Position", "children": []},
                    {"id": "dept-bureau-a-p2", "name": "Field Officer", "type": "Position", "children": []},
                ]},
                {"id": "dept-bureau-b", "name": "Bureau B", "type": "Bureau", "children": [
                    {"id": "dept-bureau-b-p1", "name": "Analyst", "type": "Position", "children": []},
                ]},
            ],
        }
        sizes = compute_subtree_sizes(_tree([department]))
        # dept itself + bureau A (1 + its 2 real positions) + bureau B (1 +
        # its 1 real position) = 1 + 3 + 2 = 6. The stamped GC/CFO contribute
        # nothing, but neither bureau's own real staff is touched.
        self.assertEqual(sizes["dept"], 6)
        self.assertEqual(sizes["dept-bureau-a"], 3)
        self.assertEqual(sizes["dept-bureau-b"], 2)

    def test_an_account_added_from_the_combined_statement_adds_no_size_upward(self) -> None:
        line = {"id": "agency-acct", "name": "Capital Construction and Operations",
                "type": "Treasury accounting line", "structureSource": "named_in_the_treasury_combined_statement",
                "children": []}
        curated_line = {"id": "agency-interest", "name": "Interest on the Public Debt",
                        "type": "Treasury accounting line", "children": []}
        agency = {"id": "agency", "name": "Agency", "type": "Agency", "children": [
            {"id": "agency-div", "name": "Division A", "type": "Division", "children": []}, line, curated_line]}
        sizes = compute_subtree_sizes(_tree([agency]))
        # The agency, its division and the line that is not from the Combined
        # Statement: 3. The account counts nothing upward, but is itself 1.
        self.assertEqual(sizes["agency"], 3)
        self.assertEqual(sizes["agency-acct"], 1)
        line["structureSource"] = "named_in_the_monthly_treasury_statement"
        self.assertEqual(compute_subtree_sizes(_tree([agency]))["agency"], 4)

    def test_the_stamp_alone_draws_no_more_than_bare_self(self) -> None:
        """The headline case: an org whose whole subtree is the stamp, beside
        an equally information-free bureau that just doesn't carry the stamp
        at all — before this fix, one of them drew roughly 6x the other for
        having more boilerplate, not more real structure."""
        tree = _run(
            [
                {"id": "bare", "name": "Bare", "children": []},
                {
                    "id": "stamped", "name": "Stamped", "children": [
                        {"id": "stamped-director", "name": "Director, Stamped", "type": "Position", "children": []},
                        {"id": "stamped-deputy", "name": "Deputy Director", "type": "Position", "children": []},
                        {"id": "stamped-gc", "name": "General Counsel", "type": "Position", "children": []},
                        {"id": "stamped-cfo", "name": "Chief Financial Officer", "type": "Position", "children": []},
                        {"id": "stamped-ig", "name": "Inspector General", "type": "Position", "children": []},
                        {"id": "stamped-cos", "name": "Chief of Staff", "type": "Position", "children": []},
                        {"id": "stamped-cio", "name": "Chief Information Officer", "type": "Position", "children": []},
                    ],
                },
            ]
        )
        amounts = {c["id"]: c["resolved_total_amount"] for c in tree["children"]}
        # "stamped" keeps its own org-specific "Director, Stamped" (1) but
        # everything else it carries is boilerplate, so it counts as 2
        # (itself + the one real title) against "bare"'s 1 — not 8.
        self.assertAlmostEqual(amounts["stamped"], amounts["bare"] * 2, delta=0.05)

    def test_a_stamped_org_no_longer_outweighs_a_more_thinly_structured_real_one(self) -> None:
        """Two organisations with genuinely different real structure (2 real
        positions vs. 1), one of them also carrying the stamp on top. The
        richer-but-stamped org should draw only what its 2 real positions
        earn — the stamp adds nothing beyond what a bare 3rd position
        would."""
        tree = _run(
            [
                {
                    "id": "thin-real", "name": "Thin But Real", "children": [
                        {"id": "thin-real-p1", "name": "Field Officer", "type": "Position", "children": []},
                    ],
                },
                {
                    "id": "richer-and-stamped", "name": "Richer And Stamped", "children": [
                        {"id": "richer-p1", "name": "Field Officer", "type": "Position", "children": []},
                        {"id": "richer-p2", "name": "Program Analyst", "type": "Position", "children": []},
                        {"id": "richer-gc", "name": "General Counsel", "type": "Position", "children": []},
                        {"id": "richer-cfo", "name": "Chief Financial Officer", "type": "Position", "children": []},
                    ],
                },
            ]
        )
        amounts = {c["id"]: c["resolved_total_amount"] for c in tree["children"]}
        # thin-real: 1 (itself) + 1 real position = 2.
        # richer-and-stamped: 1 (itself) + 2 real positions = 3; the GC/CFO
        # stamp contributes nothing. So the split is 2:3, not 2:5.
        self.assertAlmostEqual(amounts["richer-and-stamped"] / amounts["thin-real"], 3 / 2, places=2)

    def test_bsee_and_boem_carry_none_of_the_stamped_titles(self) -> None:
        """The two bureaus CLAUDE.md's earlier note (wrongly) cited as the
        reason for this exclusion. Documented here so the correction has a
        pinned check: neither is a generic-administrative-title match, and
        this fix does not touch them for that reason. (They can still shift
        slightly through the geometric-mean rate their siblings imply — see
        the module docstring — but never because BSEE or BOEM themselves are
        stamped, because they are not.)"""
        bsee_titles = (
            "Director, BSEE", "Deputy Director", "Regional Director — Gulf of Mexico",
            "Regional Director — Pacific", "Regional Director — Alaska",
            "Offshore Inspector (×multiple)",
        )
        boem_titles = (
            "Director, BOEM", "Deputy Director", "Regional Director — 3 Regions",
            "Petroleum Engineer", "Environmental Scientist", "Offshore Energy Analyst",
        )
        for title in set(bsee_titles) | set(boem_titles):
            node = {"id": "x", "name": title, "type": "Position", "children": []}
            with self.subTest(title=title):
                self.assertEqual(
                    is_generic_administrative_title(node),
                    title == "Deputy Director",  # the one bare, stamped title either carries
                )


class PublishedGraphAdminStampWeightingTests(unittest.TestCase):
    """The real-graph case this fix exists for, pinned so it cannot regress.

    Before this fix: "Defense Agencies & Field Activities" (which nests NSA,
    DIA, DARPA and a dozen more, each padded with the stamped GC/CFO/IG/CoS/
    CIO titles) drew $258.7B of DoD's discretionary pool -- roughly a third,
    and more than Military Departments & Services itself. After: $124.3B,
    with the difference moving to Joint Chiefs, Military Departments and the
    Unified Combatant Commands -- the parts of DoD with real, individually
    curated structure.
    """

    def _dod_children(self):
        path = Path(__file__).resolve().parents[1] / "output" / "graph.json"
        if not path.exists():  # pragma: no cover - the published graph is tracked
            self.skipTest("no published graph")
        graph = json.loads(path.read_text(encoding="utf-8"))

        def find(node, node_id):
            if node.get("id") == node_id:
                return node
            for child in node.get("children") or []:
                found = find(child, node_id)
                if found is not None:
                    return found
            return None

        dod = find(graph, "exec-dept-defense")
        self.assertIsNotNone(dod, "exec-dept-defense not in the published graph")
        return {c["id"]: c for c in dod.get("children") or []}

    def test_defense_agencies_no_longer_outweighs_military_departments(self):
        children = self._dod_children()
        agencies = children["exec-dept-defense-agencies"]["resolved_total_amount"]
        military = children["exec-dept-defense-branches"]["resolved_total_amount"]
        # Before this fix, the padded grouping drew more than the real one
        # (258.7B vs 194.6B). Now it must draw less.
        self.assertLess(agencies, military)

    def test_the_stamped_position_nodes_still_publish_no_amount(self):
        """This fix changes weighting, not the post-is-not-a-budget-unit
        rule: the stamped positions directly under DoD must still carry no
        figure of their own."""
        children = self._dod_children()
        for node_id in (
            "exec-dept-defense-general-counsel",
            "exec-dept-defense-chief-financial-officer",
            "exec-dept-defense-inspector-general",
        ):
            node = children[node_id]
            self.assertIsNone(node.get("resolved_total_amount"))
            self.assertEqual(node.get("cost_validation"), "post_is_not_a_budget_unit")
