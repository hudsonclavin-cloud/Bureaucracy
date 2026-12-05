"""Adding a node to the curated file, and the two ways that goes wrong.

`scripts/add_curated_nodes.py` is one of the few writers of the curated file,
and a wrong row there is expensive: a node added for a unit that already exists
under another name is a duplicate this repository has had to merge before, and
a node added beside a unit the Treasury reports jointly with it silently starts
dividing a measured figure.

The `government_manual_entry` licence is the third, and the only one that
licenses the PLACEMENT as well as the name. A Treasury line and a page label
each say a unit of this name exists and neither says what it sits under, so on
those rows the parent is the row author's assertion; the Government Manual
prints a hierarchy, so it can be checked, and is.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for extra in (PROJECT_ROOT, PROJECT_ROOT / "scripts"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from add_curated_nodes import (  # noqa: E402
    LICENCE_ACCOUNT,
    LICENCE_LIST,
    LICENCE_MANUAL,
    LICENCES,
    STRUCTURE_SOURCE,
    jointly_measured_names,
    main as add_main,
    manual_chain,
    manual_entries_by_key,
    manual_files_it_under,
    refresh_descriptions,
)
from data_pipeline.verification.govman import read_manual  # noqa: E402

PUBLISHED = PROJECT_ROOT / "output" / "graph.json"


class SourceUnreachable(Exception):
    """The writer could not reach a source it re-verifies a row against.

    A `treasury_statement_line` row is re-checked against the CURRENT
    statement on every run, by design, so these tests reach the network. When
    the host does not answer, the writer exits nonzero and the row is neither
    applied nor refused -- nothing was learned. Reporting that as a failed
    rule would be the exact confusion this project refuses everywhere else:
    "the check failed" and "the check could not be made" are different
    claims. Measured on 2026-09-21, api.fiscaldata.treasury.gov answered two
    calls in two seconds and timed out on the next two.
    """


def run_table(rows, extra=()):
    """Dry-run the writer over a scratch table; returns its JSON report."""
    import contextlib
    import io

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "table.json"
        path.write_text(json.dumps({"nodes": rows}), encoding="utf-8")
        buffer = io.StringIO()
        errors = io.StringIO()
        try:
            # The "could not reach ..." line goes to stderr, so both streams
            # are captured; reading only stdout reported an unanswered host as
            # a failed rule.
            with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(errors):
                add_main(["add", "--dry-run", "--json", "--table", str(path), *extra])
        except SystemExit:
            printed = buffer.getvalue() + errors.getvalue()
            if "could not reach" in printed:
                said = [line for line in printed.strip().splitlines() if "could not reach" in line]
                raise SourceUnreachable(said[-1].strip()) from None
            raise
        # --json prints the report and then a human line after it.
        report, _end = json.JSONDecoder().raw_decode(buffer.getvalue().lstrip())
        return report


class LicenceRegistrationTests(unittest.TestCase):
    def test_the_manual_licence_is_registered_with_its_own_structure_source(self):
        self.assertIn(LICENCE_MANUAL, LICENCES)
        self.assertEqual(STRUCTURE_SOURCE[LICENCE_MANUAL], "named_in_the_us_government_manual")


class ManualPlacementTests(unittest.TestCase):
    def setUp(self):
        self.manual = read_manual()
        self.index = manual_entries_by_key(self.manual)

    def entity(self, name):
        from data_pipeline.exporter.build_graph import canonical_name_key

        hits = self.index[canonical_name_key(name)]
        self.assertEqual(len(hits), 1, name)
        return hits[0]

    def test_the_manual_prints_a_chain_above_each_entry(self):
        chain = manual_chain(self.manual, self.entity("Gallaudet University"))
        self.assertEqual(chain[:2], ["Federally Aided Corporations", "Department of Education"])

    def test_the_chain_is_what_licenses_a_parent(self):
        ok, _ = manual_files_it_under(self.manual, self.entity("Gallaudet University"),
                                      "Department of Education (ED)")
        self.assertTrue(ok, "canonical_name_key drops the parenthetical, so this must match")
        wrong, chain = manual_files_it_under(self.manual, self.entity("Gallaudet University"),
                                             "Department of Justice (DOJ)")
        self.assertFalse(wrong)
        self.assertIn("Department of Education", chain)


class WriterRefusalTests(unittest.TestCase):
    """Both directions, against the real Manual and the real curated file."""

    def row(self, **over):
        base = {"id": "test-scratch-node", "parentId": "exec-dept-ed",
                "name": "Gallaudet University", "type": "Federally Chartered Corporation",
                "licence": LICENCE_MANUAL, "basis": "a test row", "addedOn": "2026-09-20"}
        base.update(over)
        return base

    def only(self, report):
        self.assertEqual(len(report["results"]), 1)
        return report["results"][0]

    def test_a_good_row_is_added_and_cites_the_manual_entry(self):
        item = self.only(run_table([self.row()]))
        self.assertTrue(item["added"], item)
        self.assertTrue(str(item["detail"]).startswith("https://www.govinfo.gov/app/details/"))

    def test_a_parent_the_manual_does_not_support_is_refused(self):
        item = self.only(run_table([self.row(parentId="exec-dept-doj")]))
        self.assertFalse(item["added"])
        self.assertEqual(item["reason"], "manual_files_it_elsewhere")
        self.assertIn("Department of Education", item["detail"])

    def test_a_name_the_manual_does_not_carry_is_refused(self):
        item = self.only(run_table([self.row(name="Department of Widget Affairs")]))
        self.assertFalse(item["added"])
        self.assertEqual(item["reason"], "manual_does_not_name_one_such_unit")

    def test_a_more_specific_parent_inside_the_licensed_region_is_allowed(self):
        # The Manual files this under "Joint Service Schools" under "Defense
        # Agencies" under "Department of Defense". The proposed parent is the
        # graph's "Defense Agencies & Field Activities", whose name matches
        # none of those, so the walk goes up to the Department of Defense —
        # which the Manual's chain does name — and the row is allowed under the
        # looser "within" rule rather than refused.
        #
        # Run against a scratch copy of the curated file with the Defense
        # Acquisition University taken out. That unit was this test's subject
        # while CURATION.md 13.6 left it unsure; it became a node on
        # 2026-11-02 (the row is in data/curation/new_nodes.json), so the
        # committed file can no longer supply an absent unit and the test
        # removes it from a copy instead, which cannot be invalidated by the
        # unit being added, as happened to the Defense Commissary Agency.
        base = json.loads((PROJECT_ROOT / "data" / "federal_gov_complete_1.json").read_text(encoding="utf-8"))

        def drop(node):
            node["children"] = [c for c in node.get("children") or []
                                if c.get("id") != "exec-dept-defense-agency-defense-acquisition-university"]
            for c in node["children"]:
                drop(c)

        drop(base)
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp) / "base.json"
            scratch.write_text(json.dumps(base), encoding="utf-8")
            item = self.only(run_table([self.row(
                id="test-scratch-within", parentId="exec-dept-defense-agencies",
                name="Defense Acquisition University", type="Defense Agency")], extra=("--base-graph", str(scratch))))
        self.assertTrue(item["added"], item)

    def test_a_unit_the_treasury_reports_jointly_is_refused(self):
        # There is no Treasury row for the Bureau of Indian Education; there is
        # one combined row for it and the Bureau of Indian Affairs, already
        # measured on the BIA node. A separate node would take an apportioned
        # share out of a pool reported for the two of them together.
        if not PUBLISHED.exists():
            self.skipTest("output/graph.json is not built")
        item = self.only(run_table([self.row(
            id="test-scratch-bie", parentId="exec-dept-doi",
            name="Bureau of Indian Education", type="Bureau")]))
        self.assertFalse(item["added"])
        self.assertEqual(item["reason"], "treasury_reports_it_jointly_with_an_existing_node")
        self.assertIn("exec-dept-doi-bia", item["detail"])

    def test_the_committed_table_is_idempotent(self):
        try:
            report = run_table(json.loads((PROJECT_ROOT / "data" / "curation" / "new_nodes.json").read_text(encoding="utf-8"))["nodes"])
        except SourceUnreachable as unreachable:
            self.skipTest(f"a source this table is re-checked against did not answer: {unreachable}")
        self.assertEqual(report["added"], 0, "every committed row is already in the curated file")


class OfficialListEntryTests(unittest.TestCase):
    """The fifth licence: the unit's name is an entry of one committed official
    list, exactly once. Offline, both ways. It licenses the NAME only; the
    parent is always the row author's assertion."""

    def row(self, **over):
        base = {"id": "test-scratch-list-unit", "parentId": "leg-support", "name": "Denali Commission",
                "type": "Independent Agency", "licence": LICENCE_LIST, "list": "usaspending_toptier",
                "basis": "a test row", "addedOn": "2026-10-26"}
        base.update(over)
        return base

    def only(self, report):
        self.assertEqual(len(report["results"]), 1)
        return report["results"][0]

    def test_registered_with_its_own_structure_source(self):
        self.assertIn(LICENCE_LIST, LICENCES)
        self.assertEqual(STRUCTURE_SOURCE[LICENCE_LIST], "named_in_an_official_list")

    def test_a_name_the_list_prints_exactly_once_is_added_from_each_list(self):
        if not PUBLISHED.exists():
            self.skipTest("output/graph.json is not built")
        cases = (
            ("usaspending_toptier", "Southwest Border Regional Commission"),
            ("federal_register_directory", "Navajo and Hopi Indian Relocation Office"),
            ("plum_current_agencies", "Utah Reclamation Mitigation and Conservation Commission"),
            ("house_clerk_committee_list", "Committee on Ethics"),
        )
        for list_id, name in cases:
            with self.subTest(list=list_id):
                # the committed table has added these, so a scratch id under the same
                # parent with a different name key would be a sibling collision;
                # use a parent they are not under
                item = self.only(run_table([self.row(name=name, list=list_id, parentId="leg-support", id="test-scratch-" + list_id)]))
                self.assertTrue(item["added"], item)
                self.assertIn(list_id, item["detail"])

    def test_each_refusal(self):
        cases = {
            "row_names_no_known_list": {"list": "wikipedia"},
            "list_does_not_name_one_such_unit": {"name": "Imaginary Frontier Commission"},
            "row_states_no_basis": {"basis": ""},
            "no_such_parent": {"parentId": "no-such-parent"},
            "name_too_short": {"name": "Energy"},
        }
        for reason, over in cases.items():
            with self.subTest(reason=reason):
                item = self.only(run_table([self.row(**over)]))
                self.assertFalse(item["added"], item)
                self.assertEqual(item["reason"], reason)

    def test_a_name_in_a_different_list_is_not_licensed_by_this_one(self):
        # "Committee on Ethics" is the House Clerk's entry, not USAspending's
        item = self.only(run_table([self.row(name="Committee on Ethics", list="usaspending_toptier", parentId="leg-support")]))
        self.assertFalse(item["added"])
        self.assertEqual(item["reason"], "list_does_not_name_one_such_unit")


class CombinedStatementAccountTests(unittest.TestCase):
    """The fourth licence: an account the chapter prints under the parent's own
    unit total, carried as a Treasury accounting line. Offline, both ways."""

    def row(self, **over):
        base = {"id": "test-scratch-account", "parentId": "leg-support-aoc",
                "name": "House Historic Buildings Revitalization Trust Fund",
                "type": "Treasury accounting line", "licence": LICENCE_ACCOUNT,
                "account": "House Historic Buildings Revitalization Trust Fund, Architect of the Capitol",
                "chapterUnit": "Architect of the Capitol", "basis": "a test row", "addedOn": "2026-10-21"}
        base.update(over)
        return base

    def only(self, report):
        self.assertEqual(len(report["results"]), 1)
        return report["results"][0]

    def test_registered_with_its_own_structure_source(self):
        self.assertIn(LICENCE_ACCOUNT, LICENCES)
        self.assertEqual(STRUCTURE_SOURCE[LICENCE_ACCOUNT], "named_in_the_treasury_combined_statement")

    def test_an_account_the_chapter_prints_under_the_parent_is_added(self):
        item = self.only(run_table([self.row()]))
        self.assertTrue(item["added"], item)
        self.assertIn("combined-statement/cs2025/c01.xlsx", item["detail"])

    def test_each_refusal(self):
        cases = {
            "an_account_is_not_an_office": {"type": "Division"},
            "name_is_not_the_accounts_title": {"name": "House Historic Buildings Trust"},
            "parent_is_not_the_chapter_unit": {"parentId": "leg-support-loc"},
            "chapter_does_not_print_one_such_account": {
                "name": "Imaginary Fund", "account": "Imaginary Fund, Architect of the Capitol"},
            "account_figure_is_zero": {
                "name": "Capitol Trust Account", "account": "Capitol Trust Account, Architect of the Capitol"},
            "row_names_no_account": {"account": ""},
        }
        for reason, over in cases.items():
            with self.subTest(reason=reason):
                item = self.only(run_table([self.row(**over)]))
                self.assertFalse(item["added"], item)
                self.assertEqual(item["reason"], reason)

    def test_the_two_committed_lines_are_already_present(self):
        rows = [r for r in json.loads((PROJECT_ROOT / "data" / "curation" / "new_nodes.json").read_text(
            encoding="utf-8"))["nodes"] if r.get("licence") == LICENCE_ACCOUNT]
        self.assertEqual(sorted(r["id"] for r in rows), [
            "leg-support-aoc-capital-construction-and-operations",
            "leg-support-aoc-capitol-police-buildings-and-grounds"])
        report = run_table(rows)
        self.assertEqual({r["reason"] for r in report["results"]}, {"already_added"})


class JointRowTests(unittest.TestCase):
    def setUp(self):
        if not PUBLISHED.exists():
            self.skipTest("output/graph.json is not built")
        self.joint = jointly_measured_names(PUBLISHED)

    def test_the_joint_index_finds_the_indian_education_case(self):
        from data_pipeline.exporter.build_graph import canonical_name_key

        key = canonical_name_key("Bureau of Indian Education")
        self.assertIn(key, self.joint)
        row, node_id = self.joint[key]
        self.assertEqual(row, "Bureau of Indian Affairs and Bureau of Indian Education")
        self.assertEqual(node_id, "exec-dept-doi-bia")

    def test_a_units_own_name_is_never_in_its_own_joint_index(self):
        # The index is for the OTHER halves of a joint row: a node must not
        # refuse itself.
        from data_pipeline.exporter.build_graph import canonical_name_key

        graph = json.loads(PUBLISHED.read_text(encoding="utf-8"))
        stack, names = [graph], {}
        while stack:
            node = stack.pop()
            if node.get("id"):
                names[str(node["id"])] = canonical_name_key(node.get("name"))
            stack.extend([c for c in (node.get("children") or []) if isinstance(c, dict)])
        for key, (_row, node_id) in self.joint.items():
            self.assertNotEqual(key, names.get(node_id))


class StoredDescriptionTests(unittest.TestCase):
    """A stored sentence outlives the run that wrote it."""

    def test_refresh_drops_the_dated_claims_from_generated_text_only(self):
        treasury = ("The Monthly Treasury Statement reports outlays for A under B (FYTD net outlays through 2026-08-31). "
                    "This node exists because the statement names the unit; nothing further about it has been read.")
        prose = "Curated: nothing further about it has been read; (FYTD net outlays through 2026-08-31)."
        root = {"id": "r", "desc": prose, "children": [
            {"id": "t", "descriptionSource": "generated_from_the_monthly_treasury_statement", "desc": treasury},
            {"id": "l", "descriptionSource": "generated_from_an_official_list",
             "desc": "A is listed. No list states it, and nothing further about it has been read."},
        ]}
        self.assertEqual(refresh_descriptions(root), 2)
        self.assertEqual(root["children"][0]["desc"], "The Monthly Treasury Statement reports outlays for A under B. This node exists because the statement names the unit.")
        self.assertEqual(root["children"][1]["desc"], "A is listed. No list states it.")
        self.assertEqual(root["desc"], prose, "prose this writer did not generate is left alone")
        self.assertEqual(refresh_descriptions(root), 0)

    def test_the_committed_curated_file_carries_neither_claim(self):
        root = json.loads((PROJECT_ROOT / "data" / "federal_gov_complete_1.json").read_text(encoding="utf-8"))
        self.assertEqual(refresh_descriptions(root), 0)


if __name__ == "__main__":
    unittest.main()
