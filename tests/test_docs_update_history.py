"""The prose says what the update job's own record says about the 2026-11-16 scheduled run.

Four documents and a workflow comment once said that run "never fired" and that GitHub had dropped it. It ran: GitHub
created the `schedule` event ten hours after its cron time and the cycle finished clean (`data/audit/update_cycles.json`
holds the record, `trigger` `schedule`). These tests pin the fact the prose rests on, refuse the false sentence anywhere
except where it is quoted as the earlier mistake, and pin the registry numbers the texts cite, so a later edit cannot
bring the claim back or let the numbers drift from the registry.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "scripts"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from data_pipeline import changes as ch  # noqa: E402
from scripts import update_cycle as uc  # noqa: E402
PROSE = ("CURATION.md", "CLAUDE.md", "HANDOFF.md", "docs/DEFINITION_OF_DONE.md", ".github/workflows/update_cycle.yml")

# a sentence that says the run did not happen or was dropped by GitHub
FALSE_CLAIMS = re.compile(
    r"never fired|did not fire|no scheduled event|GitHub dropped|GitHub had dropped|0 scheduled cycles counted"
    r"|did not run: GitHub|was due and did not run",
    re.IGNORECASE,
)
# a mention is allowed only where the text says it is the earlier, wrong wording
CORRECTION = re.compile(r"wrong|earlier version|earlier versions|an earlier|corrected", re.IGNORECASE)


def uncorrected_false_claims(text: str, window: int = 300) -> list[str]:
    """Every place the text says the 2026-11-16 run never happened, with no correction of that sentence beside it."""
    text = re.sub(r"\s+", " ", text)  # the prose is hard-wrapped; a phrase may span a line break
    found = []
    for match in FALSE_CLAIMS.finditer(text):
        around = text[max(0, match.start() - window): match.end() + window]
        if not CORRECTION.search(around):
            found.append(around.strip().replace("\n", " "))
    return found


class ScheduledRunFactTests(unittest.TestCase):
    def test_the_record_the_prose_cites_is_in_the_committed_cycle_log(self):
        cycles = json.loads((ROOT / "data" / "audit" / "update_cycles.json").read_text(encoding="utf-8"))
        scheduled = [c for c in cycles if c.get("trigger") == "schedule"]
        self.assertTrue(scheduled, "the 2026-11-16 scheduled cycle's record is in the tree the prose describes")
        first = scheduled[0]
        self.assertTrue(first["startedAt"].startswith("2026-11-16"), first["startedAt"])
        # created ten hours after its 09:17 UTC cron time
        self.assertGreaterEqual(first["startedAt"][11:13], "19")
        self.assertTrue(first["clean"])
        self.assertFalse(first["held"])

    def test_no_text_says_the_run_never_fired_unless_it_is_quoting_the_mistake(self):
        for name in PROSE:
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertEqual(uncorrected_false_claims(text), [], f"{name} says the 2026-11-16 run did not happen")

    def test_the_detector_flags_the_old_wording_and_passes_the_correction(self):
        old = "The 2026-11-16 scheduled update cycle never fired; a rehearsal on that day showed the change budget."
        self.assertEqual(len(uncorrected_false_claims(old)), 1)
        self.assertEqual(len(uncorrected_false_claims("The workflow fires on the 16th to 18th, because GitHub dropped the event of 2026-11-16.")), 1)
        corrected = "An earlier version of this paragraph said it never fired; that was wrong."
        self.assertEqual(uncorrected_false_claims(corrected), [])

    def test_the_texts_that_say_the_record_is_not_on_main_say_so_and_the_streak_rule_is_named(self):
        for name in ("CURATION.md", "CLAUDE.md", "HANDOFF.md", "docs/DEFINITION_OF_DONE.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("update/2026-11-16-43941153197", text, name)
            self.assertNotRegex(text, r"reached `main` only (when|by)", name)
        workflow = (ROOT / ".github" / "workflows" / "update_cycle.yml").read_text(encoding="utf-8")
        self.assertIn("about ten hours late", workflow)
        self.assertIn("only once a", workflow)


def section(text: str, start: str, end: str) -> str:
    """The text from one heading up to the next named heading."""
    return text[text.index(start): text.index(end)]


class WhatTheCycleHistoryHoldsTests(unittest.TestCase):
    """CURATION.md 36.1 says what `data/audit/update_cycles.json` records and where the verdict sentence lives."""

    def test_the_history_records_the_flags_and_not_the_verdict_sentence(self):
        cycles = json.loads((ROOT / "data" / "audit" / "update_cycles.json").read_text(encoding="utf-8"))
        first = next(c for c in cycles if c.get("trigger") == "schedule")
        self.assertIn("clean", first)
        self.assertIn("held", first)
        self.assertNotIn("verdict", first, "the verdict sentence is the report's, so a text must not cite the history for it")
        self.assertEqual(first["mode"], "hold")
        self.assertEqual(first["reasons"], [])

    def test_the_texts_cite_the_report_and_the_commit_for_the_verdict_and_the_history_for_the_flags(self):
        curation = (ROOT / "CURATION.md").read_text(encoding="utf-8")
        found = section(curation, "### 36.1 What was found", "### 36.2 What was built")
        self.assertIn("not the verdict sentence", found)
        verdict = found.index("1 of 3 clean scheduled held cycles once this one is recorded")
        near = re.sub(r"\s+", " ", found[max(0, verdict - 300): verdict + 400])
        self.assertIn("output/update_cycle_report.json", near)
        self.assertIn("cb54ac1", near)
        # the other texts that say it finished clean say where that is recorded
        for name in ("CLAUDE.md", "docs/DEFINITION_OF_DONE.md"):
            text = re.sub(r"\s+", " ", (ROOT / name).read_text(encoding="utf-8"))
            self.assertIn("`clean` true and `held` false", text, name)
            self.assertIn("output/update_cycle_report.json", text, name)

    def test_the_list_of_documents_that_said_it_never_fired_names_claude_md_and_the_guard_covers_it(self):
        self.assertIn("CLAUDE.md", PROSE)
        found = section((ROOT / "CURATION.md").read_text(encoding="utf-8"), "### 36.1 What was found", "### 36.2 What was built")
        self.assertIn("Earlier versions of this section, of CLAUDE.md, of HANDOFF.md", re.sub(r"\s+", " ", found))


class TheStreakTheTextsDescribeTests(unittest.TestCase):
    """The expected dates and the January condition in CURATION.md 36.4 are read off the code, so they are pinned to it."""

    clean = {"mode": "hold", "clean": True, "held": False, "trigger": "schedule"}
    designed = {"mode": "hold", "clean": False, "held": True, "trigger": "schedule", "designedHold": True,
                "budgetRulesTripped": [ch.RULE_FISCAL_YEAR_CHANGES]}
    held_otherwise = dict(designed, designedHold=False, reasons=["the change budget held the build", "test suite exited 1"])

    def test_with_december_held_by_design_january_is_the_second_clean_cycle_and_february_the_third(self):
        nov, dec, jan, feb = self.clean, self.designed, self.clean, self.clean
        self.assertEqual(uc.clean_streak([nov]), 1)
        self.assertEqual(uc.clean_streak([nov, dec]), 1, "a designed hold neither counts nor breaks the run")
        self.assertEqual(uc.clean_streak([nov, dec, jan]), 2)
        self.assertEqual(uc.clean_streak([nov, dec, jan, feb]), 3)
        # 2027-01-16 would be the third only if December were a clean cycle
        self.assertEqual(uc.clean_streak([nov, self.clean, jan]), 3)
        # a December held for anything but the yearly rule alone ends the count
        self.assertEqual(uc.clean_streak([nov, self.held_otherwise]), 0)
        self.assertEqual(uc.clean_streak([nov, self.held_otherwise, jan]), 1)
        # a record that is not on main is not in the file the next run reads: nothing counts, nothing breaks
        self.assertEqual(uc.clean_streak([]), 0)
        self.assertEqual(uc.clean_streak([dec, jan, feb]), 2)
        # January's branch not merged: February reads the file [nov, dec], a streak of 1, and its verdict says "2 of 3"
        self.assertEqual(uc.clean_streak([nov, dec]) + 1, 2)
        self.assertEqual(uc.clean_streak([nov, dec, jan]) + 1, 3, "with January merged, February is the third")

    def test_the_budget_compares_a_build_with_the_committed_graph_so_an_unmerged_december_leaves_january_a_rollover(self):
        def tiny(record_date):
            return {"id": "root", "name": "Root", "type": "Foundation", "cost_status": "root_total", "resolved_total_amount": 1000.0,
                    "__budgetSummary": {"government_total_outlay_amount": 1000.0, "record_date": record_date}, "children": []}

        def trips(before, after):
            entry = ch.diff_graphs(tiny(before), tiny(after), built_at="2027-01-16T09:20:00+00:00")
            return next(r for r in entry["budget"]["rules"] if r["rule"] == ch.RULE_FISCAL_YEAR_CHANGES)["tripped"]

        # December's statement against main's graph when December's branch was merged: the year did not change
        self.assertFalse(trips("2026-11-30", "2026-12-31"))
        # against main's graph when it was not (still the September anchor): the same rollover again
        self.assertTrue(trips("2026-09-30", "2026-12-31"))
        # the BEFORE graph is the committed one at the checked-out ref, which on a runner is main's
        build = (ROOT / "scripts" / "build_change_history.py").read_text(encoding="utf-8")
        self.assertRegex(build, r'"--before-ref",\s*default="HEAD"')
        self.assertRegex(build, r'def committed_graph\(ref: str = "HEAD"\)')
        cycle = (ROOT / "scripts" / "update_cycle.py").read_text(encoding="utf-8")
        self.assertIn('"build_change_history.py"), "--record"]', cycle)
        self.assertNotIn('"--before"', cycle)

    def test_the_texts_say_what_the_streak_gives(self):
        curation = (ROOT / "CURATION.md").read_text(encoding="utf-8")
        when = re.sub(r"\s+", " ", section(curation, "### 36.4 What would change this", "### 36.5 "))
        self.assertIn("2027-02-16", when)
        self.assertIn("**January needs December's branch merged.**", when)
        self.assertIn("2027-01-16 would be the third only if December were a clean cycle", when)
        # February's date needs January's branch merged as well, and the verdict the text quotes is the code's own
        self.assertIn("January's branch has to be on `main` before February's firing", when)
        self.assertIn("its verdict reads \"CLEAN, held by mode: 3 of 3 clean scheduled held cycles once this one is recorded\"", when)
        code = (ROOT / "scripts" / "update_cycle.py").read_text(encoding="utf-8")
        self.assertIn('f"CLEAN, held by mode: {streak + 1} of {CLEAN_CYCLES_BEFORE_PUBLISH} clean scheduled held cycles once this one is recorded"', code)
        self.assertIn("If GitHub is late or skips the 16th again", when)
        self.assertNotIn("drops the 16th again", when)
        self.assertNotIn("if December's is held the count stays at one", when)
        # the rehearsals used October's statement; the cycle of 2026-12-16 will most likely fetch November's
        self.assertIn("OCTOBER 2026's statement", when)
        self.assertIn("will most likely fetch NOVEMBER's", when)
        self.assertIn("2026-10-31", when)
        dod = (ROOT / "docs" / "DEFINITION_OF_DONE.md").read_text(encoding="utf-8")
        row = next(line for line in dod.splitlines() if line.startswith("| 5 | Self-update"))
        self.assertIn("expected 2027-02-16", row)
        self.assertNotIn("earliest 2027-01-16", row)

    def test_the_two_tests_36_3_names_no_longer_pin_a_figure_of_the_september_statement(self):
        aliases = (ROOT / "tests" / "test_treasury_row_aliases.py").read_text(encoding="utf-8")
        self.assertIn("def committed_statement", aliases)
        self.assertNotIn("92_903_788_398", aliases)
        weights = (ROOT / "tests" / "test_post_dollar_weights.py").read_text(encoding="utf-8")
        self.assertIn('dol.get("treasury_pool_negative")', weights)
        self.assertNotIn("statement_file", weights, "it reads the graph's own sums, which is what 36.3 says")
        curation = re.sub(r"\s+", " ", section((ROOT / "CURATION.md").read_text(encoding="utf-8"), "### 36.3 ", "### 36.4 "))
        self.assertIn("neither of the two this paragraph used to name is pinned to September's figures now", curation)


class WhereTheOldDesignIsStillDescribedTests(unittest.TestCase):
    """The 2026-10-22 design (the workflow opens the pull request; no scheduled cycle has run) is kept where it was
    written and marked superseded, and the owner's open items are listed in one place."""

    def test_the_sections_written_on_2026_10_22_say_what_replaced_them(self):
        curation = re.sub(r"\s+", " ", (ROOT / "CURATION.md").read_text(encoding="utf-8"))
        self.assertIn("*Superseded 2026-12-06 by §36.1–§36.2 on one point: the workflow cannot open the pull request while the repository forbids Actions to.*", curation)
        self.assertIn("Superseded by §36.1: the schedule's first cycle ran on 2026-11-16, ten hours after its cron time", curation)
        handoff = re.sub(r"\s+", " ", (ROOT / "HANDOFF.md").read_text(encoding="utf-8"))
        self.assertIn("*Superseded 2026-12-06 (CURATION.md §36.1–§36.2): the workflow cannot open the pull request", handoff)
        self.assertIn("ten hours late, and its record is not on `main`.*", handoff)

    def test_the_owner_s_list_names_each_thing_the_text_and_the_reviews_found(self):
        handoff = re.sub(r"\s+", " ", (ROOT / "HANDOFF.md").read_text(encoding="utf-8"))
        owner = handoff[handoff.index("What the owner must do or decide (2026-12-06"): handoff.index("**Updated 2026-11-03.**")]
        for needle in ("Merge pull request 15 before 2026-12-16", "2026-11-16 record", "Allow GitHub Actions to create and approve pull requests",
                       "does not trigger `tests.yml`", "documented behaviour", "the alternative is built first (§36.3)", "before the January firing",
                       "2027-02-16", "MARINE MINERALS ADMINISTRATION", "75 open pay leads"):
            self.assertIn(needle, owner)

    def test_what_github_does_with_a_notification_is_stated_as_read_from_its_pages_and_not_observed(self):
        pay_leads = re.sub(r"[#\s]+", " ", (ROOT / ".github" / "workflows" / "pay_leads.yml").read_text(encoding="utf-8"))
        self.assertIn("By our reading of GitHub's notification pages (not observed here)", pay_leads)
        self.assertNotIn("(which notifies the owner)", pay_leads)
        claude = re.sub(r"\s+", " ", (ROOT / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("by our reading of GitHub's notification pages, not observed here, a new issue notifies and an edited body does not", claude)
        self.assertNotIn("so the issue is the mail", claude)
        curation = re.sub(r"\s+", " ", (ROOT / "CURATION.md").read_text(encoding="utf-8"))
        self.assertIn("by our reading of GitHub's notification pages, not observed here, a new issue is what puts it in a person's mail", curation)
        self.assertIn("by our reading of GitHub's notification pages (not observed here: the pages list a new issue, a comment, an assignment and an @mention and say nothing of an edit), editing a body notifies nobody", curation)


class UnitsFwdFilesUnderAnotherNameTests(unittest.TestCase):
    """CURATION.md 35.3 states six figures about three units; they are read off the committed fixtures, not remembered."""

    def test_the_figures_the_text_cites_are_the_committed_files(self):
        fwd = json.loads((ROOT / "tests" / "fixtures" / "opm" / "fwd" / "fwd_employment_agency_subelement_2026-08.json").read_text(encoding="utf-8"))
        rows = {r["subelement_code"]: r for r in fwd["rows"]}
        self.assertEqual((rows["IN26"]["subelement_name"], rows["IN26"]["records"]), ("MARINE MINERALS ADMINISTRATION", 527))
        self.assertEqual((rows["DD81"]["subelement_name"], rows["DD81"]["records"]), ("WARFIGHTING ACQUISITION UNIVERSITY", 547))
        self.assertNotIn("IN27", rows, "FWD prints nothing under BOEM's code")
        from data_pipeline.verification import headcounts
        table = headcounts.load_fedscope_agency_subagency(ROOT / "tests" / "fixtures" / "opm" / "fedscope" / "fedscope_employment_summary_2025-03.zip")
        march = {r["subagency_code"]: r for r in table["2025-03"]}
        self.assertEqual((march["IN26"]["subagency_name"], march["IN26"]["employees"]), ("BUREAU OF SAFETY AND ENVIRONMENTAL ENFORCEMENT", 876))
        self.assertEqual((march["DD81"]["subagency_name"], march["DD81"]["employees"]), ("DEFENSE ACQUISITION UNIVERSITY", 657))
        self.assertEqual((march["IN27"]["subagency_name"], march["IN27"]["employees"]), ("BUREAU OF OCEAN ENERGY MANAGEMENT", 623))
        section = re.sub(r"\s+", " ", (ROOT / "CURATION.md").read_text(encoding="utf-8"))
        for needle in ('code `IN26` as "MARINE MINERALS ADMINISTRATION" (527 records)', '`DD81` as "WARFIGHTING ACQUISITION UNIVERSITY" (547)',
                       "prints no row under `IN27`", "Safety and Environmental Enforcement (876)", "the Defense Acquisition University (657)",
                       "Bureau of Ocean Energy Management (623)"):
            self.assertIn(needle, section)


class RegistryNumbersTheProseCitesTests(unittest.TestCase):
    def test_the_statement_lag_and_margin_are_the_ones_the_texts_state(self):
        registry = json.loads((ROOT / "data" / "source_registry.json").read_text(encoding="utf-8"))
        row = next(r for r in registry["sources"] if r["id"] == "monthly_treasury_statement")
        self.assertEqual((row["cadence"]["lagDays"], row["cadence"]["overdueMarginDays"]), (15, 35))
        curation = (ROOT / "CURATION.md").read_text(encoding="utf-8")
        self.assertIn("`lagDays 15`, `overdueMarginDays 35`", curation)
        claude = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("registry lag is 15 days", claude)
        self.assertNotIn("its 20-day lag estimate fell after the 16th", claude)


if __name__ == "__main__":
    unittest.main()
