"""The alias table is fitted to the real statement, and stays fitted.

TREASURY_ROW_ALIASES is the one place a Treasury line is pointed at a node by
hand, so it is the one place a wrong answer is stamped "measured" rather than
merely estimated. Three ways it can rot silently:

- an alias whose node id no longer exists (a rename in the base graph). The
  matcher falls through to name matching and the line quietly stops landing,
  or lands somewhere else.
- an alias key that ``canonical_name_key`` can never produce, which simply
  never fires.
- an alias added for a unit the graph does not actually carry, which is how a
  line ends up on the wrong node.

Each is checked below in both directions: the fitted table routes the lines it
was written for, and a line whose unit the graph lacks still finds nothing.
"""

from __future__ import annotations

import json
import shutil
import unittest
import unittest.mock
import uuid
from pathlib import Path

from data_pipeline.exporter.build_graph import (
    DEFAULT_BASE_GRAPH,
    TREASURY_ROW_ALIASES,
    apply_treasury_outlay_rows,
    build_graph_tree,
    canonical_name_key,
    index_tree,
    load_base_graph,
    payloads_carry_treasury_statement,
)


TEST_TMP_ROOT = Path(__file__).resolve().parent / ".tmp"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def committed_statement(summary: dict) -> dict:
    """The committed statement a published anchor was built from.

    An offline regeneration names the file on the anchor (`statement_file`); a
    `run_pipeline` build names none, and the statement is the committed fixture
    with the anchor's record date, which is what the publish gate reads too.
    """
    if summary.get("statement_file"):
        return json.loads((PROJECT_ROOT / summary["statement_file"]).read_text(encoding="utf-8"))
    for path in sorted(FIXTURES.glob("mts_table5_*.json")):
        if path.name.endswith(".meta.json"):
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("record_date") == summary.get("record_date"):
            return payload
    raise AssertionError(f"no committed statement is dated {summary.get('record_date')!r}")

# The names below are copied from the Monthly Treasury Statement fetched on
# 2026-09-03 (FYTD through 2026-07-31); "Total--" is stripped by the crawler
# before the row reaches the matcher, exactly as reproduced here.
FITTED = {
    "National Oceanic and Atmospheric Administration": "exec-dept-doc-noaa",
    "National Institute of Standards and Technology": "exec-dept-doc-nist",
    "Bureau of the Census": "exec-dept-doc-census",
    "National Telecommunications and Information Administration": "exec-dept-doc-ntia",
    "National Highway Traffic Safety Administration": "exec-dept-dot-nhtsa",
    "Federal Motor Carrier Safety Administration": "exec-dept-dot-fmcsa",
    "Substance Abuse and Mental Health Services Administration": "exec-dept-hhs-samhsa",
    "Comptroller of the Currency": "exec-dept-treasury-occ",
    "United States Attorneys": "exec-dept-doj-usao",
    "Bureau of Indian Affairs and Bureau of Indian Education": "exec-dept-doi-bia",
    "Federal Prison System": "exec-dept-doj-bop",
    "Public and Indian Housing Programs": "exec-dept-hud-pih",
    "Community Planning and Development": "exec-dept-hud-cpd",
    "Energy Efficiency and Renewable Energy": "exec-dept-doe-eere",
    "The White House": "exec-eop-who",
    "Legislative Branch": "legislative-branch",
    "Judicial Branch": "judicial-branch",
}

# Lines the statement really carries whose unit the base graph has no node for
# (the first three) or which name a Treasury grouping rather than an
# organisation (the rest). Every one of these must stay unmatched: its amount
# belongs in the remainder the cascade apportions, not on a node.
#: Lines that still land nowhere, and each for a reason that is not a gap.
#: Every one of these is a Treasury GROUPING rather than an organisation —
#: "Fish and Wildlife and Parks" is Interior's heading over two bureaus the
#: graph already carries, "Operation and Maintenance" is an object-class slice
#: of a DoD total already applied, and "Interest on the Public Debt" is not a
#: unit at all. Aliasing any of them onto a node would publish a grouping's
#: money as one member's.
UNOWNED = [
    "Fish and Wildlife and Parks",
    "Other Defense Civil Programs",
    "International Assistance Programs",
    "Operation and Maintenance",
]

#: Lines that landed nowhere until 2026-09-19 because the graph had no node for
#: the unit, and now do. `scripts/add_curated_nodes.py` added the node for each,
#: licensed by this very statement naming the unit (CURATION.md §1). They are
#: pinned here so that losing one is a test failure rather than a silent
#: return to the gap.
NOW_OWNED = {
    "General Services Administration": "exec-independent-general-services-administration",
    "Railroad Retirement Board": "exec-ind-misc-railroad-retirement-board",
    "Corps of Engineers": "exec-independent-corps-of-engineers",
    # Not an organisation, and the node does not claim to be one: it is typed a
    # Treasury accounting line, like the receipts lines the exporter creates.
    # It was in the list above until 2026-09-19, left unmatched on the reasoning
    # that it is one of "Treasury's own funds and groupings" — and leaving it
    # unmatched is what caused the distortion. Its $1.267tn sat in Treasury's
    # apportionable pool and was divided among the bureaus with no line of their
    # own, BY HEADCOUNT: the Alcohol & Tobacco Tax & Trade Bureau, about 500
    # staff, was published at $287.1 BILLION, more than the measured IRS.
    # With the line carried, TTB reads $268.6m and FinCEN $188.0m.
    "Interest on the Public Debt": "exec-dept-treasury-interest-on-the-public-debt",
}


def row(name: str, amount: float, level: int = 3) -> dict:
    return {
        "name": name,
        "originalName": name,
        "rollup_total_amount": amount,
        "sequence_level": level,
        "budget_source": "Treasury MTS Table 5",
        "sourceUrls": ["https://fiscaldata.treasury.gov/datasets/monthly-treasury-statement/outlays-of-the-u-s-government"],
        "sourceTypes": ["treasury_outlays"],
    }


def base_node_ids() -> set[str]:
    ids: set[str] = set()
    stack = [load_base_graph(DEFAULT_BASE_GRAPH)]
    while stack:
        node = stack.pop()
        ids.add(str(node.get("id") or ""))
        stack.extend(child for child in node.get("children", []) if isinstance(child, dict))
    return ids


class AliasTableShapeTests(unittest.TestCase):
    def test_every_alias_points_at_a_node_the_base_graph_really_has(self) -> None:
        ids = base_node_ids()
        missing = {key: node_id for key, node_id in TREASURY_ROW_ALIASES.items() if node_id not in ids}
        self.assertEqual(missing, {}, "an alias may only name a curated node that exists")

    def test_every_alias_key_is_one_canonical_name_key_can_produce(self) -> None:
        # canonical_name_key is applied to the row name before the lookup, so
        # a key it would never emit ("U.S. Attorneys", "The White House") is
        # dead weight that silently never fires.
        unreachable = {key for key in TREASURY_ROW_ALIASES if canonical_name_key(key) != key}
        self.assertEqual(unreachable, set())

    def test_no_two_aliases_claim_the_same_node(self) -> None:
        # Two lines on one node would make the second superseded and the
        # published figure depend on row ordering.
        targets = list(TREASURY_ROW_ALIASES.values())
        self.assertEqual(len(targets), len(set(targets)))


class AliasRoutingTests(unittest.TestCase):
    """Good evidence lands, absent evidence does not."""

    def setUp(self) -> None:
        self.root = build_graph_tree(base_graph_path=DEFAULT_BASE_GRAPH, nodes=[], edges=[])
        self.trusted = base_node_ids()

    def apply(self, rows: list[dict]) -> dict:
        return apply_treasury_outlay_rows(
            self.root,
            rows,
            root_id=str(self.root.get("id") or ""),
            trusted_node_ids=self.trusted,
            sample_limit=len(rows) + 1,
        )

    def test_the_fitted_lines_land_on_the_nodes_they_were_fitted_to(self) -> None:
        amounts = {name: 1_000_000.0 + index for index, name in enumerate(FITTED)}
        stats = self.apply([row(name, amount) for name, amount in amounts.items()])
        landed = {hit["row"]: hit["id"] for hit in stats["applied"]}
        self.assertEqual(landed, FITTED)
        self.assertEqual(stats["rows_applied"], len(FITTED))
        self.assertEqual(stats["rows_unmatched"], 0)
        self.assertEqual(stats["rows_ambiguous"], 0)

        node_map, _ = index_tree(self.root)
        for name, node_id in FITTED.items():
            node = node_map[node_id]
            self.assertEqual(node["rollup_total_amount"], amounts[name])
            self.assertEqual(node["treasury_row_name"], name)
            # The measured figure has to arrive carrying its provenance;
            # annotate_resolved_costs reads these to mark the node verified.
            self.assertEqual(node["budget_source"], "Treasury MTS Table 5")
            self.assertIn("treasury_outlays", node["sourceTypes"])
            self.assertTrue(any("fiscaldata.treasury.gov" in url for url in node["sourceUrls"]))

    def test_a_treasury_grouping_still_lands_nowhere(self) -> None:
        stats = self.apply([row(name, 9_000_000_000.0) for name in UNOWNED])
        self.assertEqual(stats["rows_applied"], 0)
        self.assertEqual(stats["rows_unmatched"], len(UNOWNED))
        self.assertEqual(sorted(stats["unmatched_sample"]), sorted(UNOWNED))

    def test_the_units_added_for_their_own_lines_now_carry_them(self) -> None:
        """The other direction, and the point of adding the nodes at all: a
        line that reached nothing now reaches the unit the statement names."""
        amounts = {name: 9_000_000_000.0 + index for index, name in enumerate(NOW_OWNED)}
        stats = self.apply([row(name, amount) for name, amount in amounts.items()])
        landed = {hit["row"]: hit["id"] for hit in stats["applied"]}
        self.assertEqual(landed, NOW_OWNED)
        self.assertEqual(stats["rows_unmatched"], 0)
        self.assertEqual(stats["rows_ambiguous"], 0)
        node_map, _ = index_tree(self.root)
        for name, node_id in NOW_OWNED.items():
            node = node_map[node_id]
            self.assertEqual(node["rollup_total_amount"], amounts[name])
            self.assertEqual(node["treasury_row_name"], name)
            self.assertTrue(any("fiscaldata.treasury.gov" in url for url in node["sourceUrls"]))

    def test_the_department_grouping_lines_do_not_double_count_their_bureaus(self) -> None:
        # "Fish and Wildlife and Parks" is the Interior grouping that contains
        # both bureaus below it. If it were aliased onto either one, that
        # bureau would carry its siblings' spending as its own.
        stats = self.apply(
            [
                row("Fish and Wildlife and Parks", 6_934_000_000.0),
                row("National Park Service", 4_030_000_000.0),
                row("United States Fish and Wildlife Service", 2_910_000_000.0),
            ]
        )
        landed = {hit["row"]: hit["id"] for hit in stats["applied"]}
        self.assertEqual(
            landed,
            {"National Park Service": "exec-dept-doi-nps", "United States Fish and Wildlife Service": "exec-dept-doi-fws"},
        )
        self.assertEqual(stats["unmatched_sample"], ["Fish and Wildlife and Parks"])


class RepeatedLineNameTests(unittest.TestCase):
    """A name several lines carry is reported, never guessed at.

    Table 5 lists "Department of the Navy" eight times — the Navy's slice of
    Military Personnel, of Operation and Maintenance, of Procurement, of
    RDT&E. Each is a fragment. Before this rule the ranker's tie-break took
    the largest and published $73B as the Navy's measured total, on whichever
    node answered to the name; nothing in the output said it was a fragment.
    """

    def base(self, payload: dict) -> Path:
        path = TEST_TMP_ROOT / f"repeat-{uuid.uuid4().hex}"
        path.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, path, True)
        target = path / "base.json"
        target.write_text(json.dumps(payload), encoding="utf-8")
        return target

    GRAPH = {
        "id": "root",
        "name": "Root",
        "type": "Foundation",
        "children": [
            {"id": "navy", "name": "Department of the Navy", "type": "Military Branch", "children": []},
            {"id": "solo", "name": "Bureau of One Line", "type": "Bureau", "children": []},
        ],
    }

    def apply(self, rows: list[dict]) -> tuple[dict, dict]:
        root = build_graph_tree(base_graph_path=self.base(self.GRAPH), nodes=[], edges=[])
        stats = apply_treasury_outlay_rows(root, rows, root_id="root", sample_limit=20)
        node_map, _ = index_tree(root)
        return stats, node_map

    def test_a_name_carried_by_several_lines_lands_on_no_node(self) -> None:
        stats, node_map = self.apply(
            [
                row("Department of the Navy", 73_356_816_090.14),
                row("Department of the Navy", 61_288_000_000.0),
                row("Department of the Navy", 22_946_000_000.0),
                row("Bureau of One Line", 1_000_000.0),
            ]
        )
        self.assertNotIn("rollup_total_amount", node_map["navy"])
        self.assertEqual(stats["rows_ambiguous"], 3)
        self.assertEqual(stats["ambiguous_sample"], ["Department of the Navy"] * 3)
        # The other direction: a name only one line carries still lands.
        self.assertEqual(node_map["solo"]["rollup_total_amount"], 1_000_000.0)
        self.assertEqual(stats["rows_applied"], 1)

    def test_one_line_with_that_name_is_still_applied(self) -> None:
        stats, node_map = self.apply([row("Department of the Navy", 73_356_816_090.14)])
        self.assertEqual(node_map["navy"]["rollup_total_amount"], 73_356_816_090.14)
        self.assertEqual(stats["rows_applied"], 1)
        self.assertEqual(stats["rows_ambiguous"], 0)

    def test_a_header_line_beside_its_own_total_line_still_resolves(self) -> None:
        # The shape treasury_row_rank was written for: a department prints a
        # header line and a "Total--" line under the same name. That is one
        # unit reported twice, not two siblings, and the total wins.
        header = row("Bureau of One Line", 100.0, level=2)
        total = row("Bureau of One Line", 900_000_000.0, level=2)
        total["originalName"] = "Total--Bureau of One Line"
        stats, node_map = self.apply([header, total])
        self.assertEqual(node_map["solo"]["rollup_total_amount"], 900_000_000.0)
        self.assertEqual(stats["rows_applied"], 1)
        self.assertEqual(stats["rows_ambiguous"], 0)
        self.assertEqual(stats["rows_superseded"], 1)

    def test_two_total_lines_under_one_name_are_not_guessed_between(self) -> None:
        first = row("Bureau of One Line", 900_000_000.0, level=2)
        first["originalName"] = "Total--Bureau of One Line"
        second = row("Bureau of One Line", 400_000_000.0, level=3)
        second["originalName"] = "Total--Bureau of One Line"
        stats, node_map = self.apply([first, second])
        self.assertNotIn("rollup_total_amount", node_map["solo"])
        self.assertEqual(stats["rows_applied"], 0)
        self.assertEqual(stats["rows_ambiguous"], 2)

    def test_an_alias_still_resolves_a_repeated_name(self) -> None:
        # The rule refuses to guess; it does not refuse an answer that was
        # given explicitly.
        with unittest.mock.patch.dict(TREASURY_ROW_ALIASES, {"department of the navy": "navy"}, clear=False):
            stats, node_map = self.apply(
                [row("Department of the Navy", 73_356_816_090.14), row("Department of the Navy", 61_288_000_000.0)]
            )
        self.assertEqual(node_map["navy"]["rollup_total_amount"], 73_356_816_090.14)
        self.assertEqual(stats["rows_applied"], 1)
        self.assertEqual(stats["rows_superseded"], 1)


class CarryForwardTests(unittest.TestCase):
    """A rebuild that fetched no statement must not un-measure the graph.

    scripts/regenerate_published_graph.py rebuilds output/ offline from the
    base graph and the anchor already in the published graph; it hands the
    exporter no outlay rows. The stale-rollup sweep ran anyway and stripped
    every measured cost, and the release gate passed the result — a graph with
    no Treasury lines breaks no rule it checks. Both directions below: no
    statement carries the lines forward, a statement replaces them.
    """

    GRAPH = {
        "id": "root",
        "name": "Root",
        "type": "Foundation",
        "children": [{"id": "agency", "name": "Bureau of One Line", "type": "Bureau", "children": []}],
    }

    def tree(self) -> dict:
        path = TEST_TMP_ROOT / f"carry-{uuid.uuid4().hex}"
        path.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, path, True)
        base = path / "base.json"
        base.write_text(json.dumps(self.GRAPH), encoding="utf-8")
        root = build_graph_tree(base_graph_path=base, nodes=[], edges=[])
        node_map, _ = index_tree(root)
        node_map["agency"].update(
            {
                "rollup_total_amount": 900_000_000.0,
                "budget_source": "Treasury MTS Table 5",
                "treasury_row_name": "Bureau of One Line",
                "sourceUrls": ["https://fiscaldata.treasury.gov/datasets/monthly-treasury-statement/outlays-of-the-u-s-government"],
                "sourceTypes": ["treasury_outlays"],
            }
        )
        return root, node_map

    def test_no_statement_leaves_the_published_lines_alone(self) -> None:
        root, node_map = self.tree()
        stats = apply_treasury_outlay_rows(root, [], root_id="root", statement_present=False)
        self.assertEqual(node_map["agency"]["rollup_total_amount"], 900_000_000.0)
        self.assertEqual(node_map["agency"]["budget_source"], "Treasury MTS Table 5")
        self.assertEqual(stats["stale_rollups_cleared"], 0)

    def test_a_line_carried_forward_is_carried_with_its_citation(self) -> None:
        """The evidence module once stripped the FiscalData URL from 26 measured
        nodes and left the line itself; offline, nothing could put it back."""
        root, node_map = self.tree()
        node_map["agency"]["sourceUrls"] = ["https://www.example.gov/about"]
        node_map["agency"]["sourceTypes"] = ["official_site"]
        stats = apply_treasury_outlay_rows(root, [], root_id="root", statement_present=False)
        agency = node_map["agency"]
        self.assertEqual(stats["carried_forward_citations_restored"], 1)
        self.assertIn("https://fiscaldata.treasury.gov/datasets/monthly-treasury-statement/outlays-of-the-u-s-government", agency["sourceUrls"])
        self.assertIn("https://www.example.gov/about", agency["sourceUrls"], "the other source is not this pass's to touch")
        self.assertIn("treasury_outlays", agency["sourceTypes"])
        self.assertEqual(agency["sourceCount"], 2)
        # A node with the citation already, and one with no line, are left alone.
        stats = apply_treasury_outlay_rows(root, [], root_id="root", statement_present=False)
        self.assertEqual(stats["carried_forward_citations_restored"], 0)
        self.assertEqual(agency["sourceCount"], 2)
        node_map["root"].pop("budget_source", None)
        self.assertFalse(node_map["root"].get("sourceUrls"))
        # And a real statement is still authoritative: it clears, never restores.
        stats = apply_treasury_outlay_rows(root, [row("Some Other Bureau", 5_000.0)], root_id="root", statement_present=True)
        self.assertEqual(stats["carried_forward_citations_restored"], 0)
        self.assertEqual(agency["sourceUrls"], ["https://www.example.gov/about"])

    def test_a_statement_that_no_longer_names_the_node_clears_it(self) -> None:
        # The other direction: a real statement is authoritative, so a node it
        # has stopped reporting must not keep last month's figure.
        root, node_map = self.tree()
        stats = apply_treasury_outlay_rows(
            root, [row("Some Other Bureau", 5_000.0)], root_id="root", statement_present=True
        )
        self.assertNotIn("rollup_total_amount", node_map["agency"])
        self.assertNotIn("budget_source", node_map["agency"])
        self.assertEqual(stats["stale_rollups_cleared"], 1)

    def test_the_default_reads_the_rows_it_was_given(self) -> None:
        root, node_map = self.tree()
        apply_treasury_outlay_rows(root, [], root_id="root")
        self.assertEqual(node_map["agency"]["rollup_total_amount"], 900_000_000.0)

    def test_a_payload_declaring_an_empty_statement_still_counts_as_one(self) -> None:
        self.assertTrue(payloads_carry_treasury_statement([{"outlayRows": []}]))
        self.assertFalse(payloads_carry_treasury_statement([{"nodes": [], "budgetSummary": {}}]))
        self.assertFalse(payloads_carry_treasury_statement([]))


class DeadAliasTests(unittest.TestCase):
    """An alias that names nothing must not become a wildcard."""

    def base(self, payload: dict) -> Path:
        path = TEST_TMP_ROOT / f"alias-{uuid.uuid4().hex}"
        path.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, path, True)
        target = path / "base.json"
        target.write_text(json.dumps(payload), encoding="utf-8")
        return target

    def test_an_alias_naming_a_missing_node_stamps_no_node_at_all(self) -> None:
        graph = {
            "id": "root",
            "name": "Root",
            "type": "Foundation",
            "children": [{"id": "kept", "name": "Bureau of Kept Things", "type": "Bureau", "children": []}],
        }
        root = build_graph_tree(base_graph_path=self.base(graph), nodes=[], edges=[])
        with unittest.mock.patch.dict(TREASURY_ROW_ALIASES, {"vanished bureau": "no-such-node"}, clear=False):
            stats = apply_treasury_outlay_rows(
                root, [row("Vanished Bureau", 1_000.0)], root_id="root", sample_limit=10
            )
        self.assertEqual(stats["rows_applied"], 0)
        self.assertEqual(stats["rows_unmatched"], 1)
        node_map, _ = index_tree(root)
        self.assertNotIn("rollup_total_amount", node_map["kept"])


class StudentAidAliasTests(unittest.TestCase):
    """The one line added on 2026-09-09, pinned in both directions.

    The statement calls Education's largest office "Office of Federal Student
    Aid" and reports $76.05B for it; the graph calls it "Federal Student Aid
    (FSA)" and was publishing a $13.37B share of its parent. The size is not
    what makes the alias legal — $76.05B is larger than Education's own
    $52.94B net figure, which is only possible because the section's receipts
    are carried explicitly beside it — the section is: Table 5 files the row
    under the Department of Education and the graph puts the node there.
    """

    def test_the_alias_is_present_and_points_at_the_curated_office(self) -> None:
        self.assertEqual(TREASURY_ROW_ALIASES.get("office of federal student aid"), "exec-dept-ed-fsa")

    def test_the_published_graph_carries_the_measured_figure(self) -> None:
        graph = json.loads((Path(__file__).resolve().parents[1] / "output" / "graph.json").read_text(encoding="utf-8"))

        def find(node):
            if node.get("id") == "exec-dept-ed-fsa":
                return node
            for child in node.get("children") or []:
                hit = find(child)
                if hit:
                    return hit
            return None

        fsa = find(graph)
        self.assertIsNotNone(fsa, "the curated office is not in the published graph")
        self.assertEqual(fsa["cost_status"], "official")
        self.assertEqual(fsa["costVerificationStatus"], "verified")
        # The statement's own figure, read from the statement the graph says it
        # was built from, so a newer statement moves both together. A literal
        # here failed every cycle that read a new statement, and the update job
        # holds a cycle whose suite fails. What is pinned is that the measured
        # line reaches this node at all (an apportioned share was $13.37B
        # against a printed $76.05B when the alias was added).
        summary = graph["__budgetSummary"]
        statement = committed_statement(summary)
        self.assertEqual(statement["record_date"], summary["record_date"])
        printed = [r for r in statement["rows"] if r.get("classification_desc") == "Total--Office of Federal Student Aid"]
        self.assertEqual(len(printed), 1)
        self.assertEqual(round(fsa["resolved_total_amount"]), round(float(printed[0]["current_fytd_net_outly_amt"])))
        self.assertEqual(fsa["treasury_row_name"], "Total--Office of Federal Student Aid")
        self.assertTrue(any("fiscaldata.treasury.gov" in str(u) for u in fsa["sourceUrls"]))

    def test_the_statement_is_found_whether_or_not_the_anchor_names_its_file(self) -> None:
        named = {"statement_file": "tests/fixtures/mts_table5_2026-09-30.json", "record_date": "2026-09-30"}
        unnamed = {"record_date": "2026-09-30"}
        self.assertEqual(committed_statement(named), committed_statement(unnamed))
        self.assertEqual(committed_statement(unnamed)["record_date"], "2026-09-30")
        self.assertEqual(committed_statement({"record_date": "2026-07-31"})["record_date"], "2026-07-31")
        with self.assertRaises(AssertionError):
            committed_statement({"record_date": "1999-12-31"})
        with self.assertRaises(FileNotFoundError):
            committed_statement({"statement_file": "tests/fixtures/mts_table5_1999-12-31.json", "record_date": "1999-12-31"})

    def test_the_node_is_under_education_where_the_statement_files_the_row(self) -> None:
        # The same-section rule is what licenses this alias, so a re-parenting
        # of the office in the curated file must break this test rather than
        # quietly leave a line applied across sections.
        root = load_base_graph(DEFAULT_BASE_GRAPH)
        _, parent_map = index_tree(root)
        self.assertEqual(parent_map.get("exec-dept-ed-fsa"), "exec-dept-ed")


if __name__ == "__main__":
    unittest.main()
