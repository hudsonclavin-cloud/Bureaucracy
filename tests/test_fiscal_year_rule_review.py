"""An adversarial review of the seventh change-budget rule, `anchor_fiscal_year_changes`
(CURATION.md 36), and of the plumbing that reads it: how a statement's fiscal year is
read off its record date and off the fiscal year the budget summary states, what the
rule's detail says when the previous build has no anchor, what the gate accepts for an
entry's rule set and ties to the entry's own anchors, which history entry the update
job attributes a hold to, and when a hold is a hold by design.

Every case here is pinned both ways: the input the rule must act on and the input it
must leave alone."""

from __future__ import annotations

import calendar
import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for extra in (PROJECT_ROOT, PROJECT_ROOT / "scripts"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import validate_published_graph as gate  # noqa: E402
from data_pipeline import changes as ch  # noqa: E402
from scripts import build_change_history as bch  # noqa: E402
from scripts import update_cycle as uc  # noqa: E402


def tiny(record_date, stated=None, **extra_summary):
    """The smallest graph the diff reads: a root carrying a budget summary."""
    summary = {"government_total_outlay_amount": 1000.0, **extra_summary}
    if record_date is not None:
        summary["record_date"] = record_date
    if stated is not None:
        summary["fiscal_year"] = stated
    return {"id": "root", "name": "Root", "type": "Foundation", "cost_status": "root_total", "resolved_total_amount": 1000.0,
            "__budgetSummary": summary, "children": []}


def entry_for(before_date, after_date, *, before_stated=None, after_stated=None, built_at="2026-12-10T09:20:00+00:00"):
    return ch.diff_graphs(tiny(before_date, before_stated), tiny(after_date, after_stated), built_at=built_at)


def rule_of(entry, name=ch.RULE_FISCAL_YEAR_CHANGES):
    return next(r for r in entry["budget"]["rules"] if r["rule"] == name)


FISCAL_YEAR_READINGS = {
    # a statement's fiscal year: October to December belong to the NEXT year
    "2026-09-30": 2026, "2026-10-01": 2027, "2026-10-31": 2027, "2026-12-31": 2027, "2027-01-31": 2027,
    # the leap day, and a leap year's fiscal-year boundary
    "2028-02-29": 2028, "2028-09-30": 2028, "2028-10-01": 2029,
    # a record date with a time part, in any of the shapes a feed or a stats file writes
    "2026-10-31T23:59:59-05:00": 2027, "2026-09-30 23:59:59": 2026, "2026-10-31T00:00:00Z": 2027,
    "2026-09-30T23:59:59.999999+00:00": 2026,
    # surrounding whitespace, and a bare month
    " 2026-10-31": 2027, "2026-10": 2027, "2026-09": 2026,
    # not a calendar date: no fiscal year, never a guessed one
    "2027-02-29": None, "2026-13-01": None, "2026-00-10": None, "2026-09-31": None, "2026-99": None,
    "2026-1x": None, "20261031": None, "10/31/2026": None, "bad": None, "": None, None: None, 20261031: None,
    # near misses of the shapes above, each one a lax reader (no end anchor, a prefix match, a wide digit class) would take for a date
    "2026-10-31abc": None, "2026-10-31-": None, "2026-10-310": None, "2026-10-3": None, "2026-1-31": None, "2026-10-": None,
    "2026-10-31Z": None, "26-10-31": None, "02026-10-31": None, "2026/10/31": None, "2026-10-31.5": None, "2026--10-31": None,
    # whitespace around a date is not part of it; a time part after it is
    "\t2026-10-31\n": 2027, "2026-10-31 ": 2027, "2026-10-31T23:59": 2027, "2026-09-30 00:00:00": 2026,
    # not ASCII digits: Arabic-Indic, full-width, superscript
    "\u0662\u0660\u0662\u0666-\u0661\u0660-\u0663\u0661": None,
    "\uff12\uff10\uff12\uff16-\uff11\uff10-\uff13\uff11": None,
    "2026-10-3\u00b9": None, "2026-\u0661\u0660-31": None,
    # a day or a month that does not exist, in a leap year and out of one, and a century year that is not a leap year
    "2026-10-00": None, "2026-10-32": None, "2026-02-29": None, "2028-02-30": None, "2100-02-29": None, "2000-02-29": 2000,
    "2026-00": None, "2026-13": None, "0000-01-01": None, "2026-12-31": 2027, "2026-01-01": 2026,
    # not a string at all
    True: None, False: None, 2026: None, 2026.1031: None, b"2026-10-31": None,
}


class FiscalYearReadingTests(unittest.TestCase):
    def test_a_fiscal_year_is_read_only_from_a_real_calendar_date(self):
        for text, expected in FISCAL_YEAR_READINGS.items():
            self.assertEqual(ch.fiscal_year_of(text), expected, repr(text))

    def test_the_gates_stdlib_reading_is_the_modules_for_every_input(self):
        for text in FISCAL_YEAR_READINGS:
            self.assertEqual(gate.change_fiscal_year(text), ch.fiscal_year_of(text), repr(text))
            self.assertEqual(gate.change_fiscal_year(text), FISCAL_YEAR_READINGS[text], repr(text))
        for odd in ([], {}, ["2026-10-31"], {"recordDate": "2026-10-31"}, object(), (2026, 10, 31)):
            self.assertIsNone(ch.fiscal_year_of(odd)); self.assertIsNone(gate.change_fiscal_year(odd))

    def test_the_two_readings_agree_with_the_calendar_on_a_generated_corpus(self):
        """Every month 00..13 and every day 00..32 of a non-leap year, a leap year and a century that is not one, each with the
        endings a feed or a stats file writes and the endings that are junk. The expected reading is the standard library's own
        calendar, written here separately from both readers, so a reader that drifts (an end anchor lost, a prefix match, a
        looser digit class) differs from it and from the other reader on some input."""
        junk = ("x", "-", "Z", "0", "9", "/", "-1", ".5")
        timed = ("T00:00:00Z", " 23:59:59", "T23:59:59.999999+00:00")
        checked = 0
        for year in (2027, 2028, 2100):
            for month in range(0, 14):
                for day in range(0, 33):
                    real = 1 <= month <= 12 and 1 <= day <= calendar.monthrange(year, month)[1]
                    expected = year + (1 if month >= 10 else 0) if real else None
                    base = f"{year}-{month:02d}-{day:02d}"
                    for text, want in [(base, expected)] + [(base + e, expected) for e in timed] + [(base + e, None) for e in junk]:
                        self.assertEqual(ch.fiscal_year_of(text), want, repr(text))
                        self.assertEqual(gate.change_fiscal_year(text), want, repr(text))
                        checked += 1
                bare = f"{year}-{month:02d}"
                bare_want = year + (1 if month >= 10 else 0) if 1 <= month <= 12 else None
                for text, want in [(bare, bare_want)] + [(bare + e, None) for e in junk]:
                    self.assertEqual(ch.fiscal_year_of(text), want, repr(text))
                    self.assertEqual(gate.change_fiscal_year(text), want, repr(text))
                    checked += 1
        self.assertGreater(checked, 15000)

    def test_a_stated_year_is_four_ascii_digits_in_both_readers(self):
        inputs = ("2026", 2027, " 2026 ", "2026\n", "FY2027", "2026.0", "26", "", None, True, False, 0, 999, 10000, -202, 20261, 2026.0, b"2026",
                  "202\u00b2", "\u0662\u0660\u0662\u0666", "\uff12\uff10\uff12\uff16", "20 26", "+202")
        expected = [2026, 2027, 2026, 2026] + [None] * (len(inputs) - 4)
        self.assertEqual([ch.stated_fiscal_year(v) for v in inputs], expected)
        self.assertEqual([gate.change_stated_fiscal_year(v) for v in inputs], expected)

    def test_the_statement_a_fiscal_year_is_stated_for_is_read_only_as_four_digits(self):
        self.assertEqual([ch.stated_fiscal_year(v) for v in ("2026", 2027, " 2026 ", "FY2027", "2026.0", "26", "", None, True, 20261)],
                         [2026, 2027, 2026, None, None, None, None, None, None, None])

    def test_the_rule_at_every_boundary_it_names(self):
        cases = [
            # the first statement of a fiscal year trips it; September (the year's close) does not
            ("2026-09-30", "2026-10-31", True), ("2026-08-31", "2026-09-30", False),
            # two statements in one fiscal year never trip it, across the calendar year too
            ("2026-12-31", "2027-01-31", False), ("2026-10-31", "2026-11-30", False), ("2027-01-31", "2027-02-28", False),
            # the job fetches the newest statement only, so it may skip a month: still one rollover
            ("2026-09-30", "2026-11-30", True),
            # a record date with a time part is the date it names
            ("2026-09-30T00:00:00Z", "2026-10-31T00:00:00Z", True), ("2026-10-31T23:59:59-05:00", "2026-11-30 00:00:00", False),
            # a leap day and a leap year's own boundary
            ("2028-02-29", "2028-03-31", False), ("2028-09-30", "2028-10-31", True),
            # the same statement again
            ("2026-09-30", "2026-09-30", False),
            # a statement OLDER than the one before it, across the boundary: still a change of year (the backwards rule trips too)
            ("2026-10-31", "2026-09-30", True),
        ]
        for before, after, expected in cases:
            entry = entry_for(before, after)
            self.assertEqual(rule_of(entry)["tripped"], expected, (before, after))
            self.assertEqual(entry["budget"]["held"], expected or rule_of(entry, ch.RULE_ANCHOR_BACKWARDS)["tripped"], (before, after))
        backwards = entry_for("2026-10-31", "2026-09-30")
        self.assertTrue(rule_of(backwards, ch.RULE_ANCHOR_BACKWARDS)["tripped"])

    def test_a_statement_older_than_the_one_before_is_not_called_the_first_build_of_a_year(self):
        detail = rule_of(entry_for("2026-10-31", "2026-09-30"))["detail"]
        self.assertNotIn("first build of a fiscal year", detail)
        self.assertIn("2027", detail); self.assertIn("2026", detail)
        forward = rule_of(entry_for("2026-09-30", "2026-10-31"))["detail"]
        self.assertIn("a person approves the first build of a fiscal year", forward)

    def test_a_previous_build_with_no_anchor_date_is_not_said_to_stay_in_the_same_year(self):
        entry = entry_for(None, "2026-10-31")
        rule = rule_of(entry)
        self.assertFalse(rule["tripped"], "nothing to compare: the rule cannot say the year changed")
        self.assertNotIn("stays", rule["detail"], "the previous build's year is unknown, not the same")
        self.assertIn("previous build", rule["detail"])
        self.assertIn("2027", rule["detail"])
        # and the ordinary cases keep their wording
        self.assertEqual(rule_of(entry_for("2026-10-31", "2026-11-30"))["detail"], "the anchor stays in fiscal year 2027")
        self.assertIn("no fiscal year can be read", rule_of(entry_for("2026-10-31", None))["detail"])
        self.assertTrue(rule_of(entry_for("2026-10-31", None), ch.RULE_ANCHOR_LOST)["tripped"])

    def test_an_anchor_whose_record_date_is_no_date_is_a_lost_anchor_and_no_rollover(self):
        # a non-empty record date that is not a calendar date would otherwise pass every rule: no fiscal year can be read from it,
        # so the yearly rule cannot trip, and `anchor_lost` used to trip only on an EMPTY date
        for bad in ("2026-13-45", "2027-02-29", "2026-00-01", "soon", "10/31/2026"):
            entry = entry_for("2026-09-30", bad)
            self.assertTrue(rule_of(entry, ch.RULE_ANCHOR_LOST)["tripped"], bad)
            self.assertIn("(not a date)", rule_of(entry, ch.RULE_ANCHOR_LOST)["detail"])
            self.assertFalse(rule_of(entry)["tripped"], bad)
            self.assertTrue(entry["budget"]["held"], bad)
            self.assertFalse(uc.designed_hold(True, ["anchor_lost"], ["the change budget held the build"], entry), bad)
        # a missing date is still lost, without the extra words, and every real date (time part, leap day, bare month) is kept
        missing = entry_for("2026-09-30", None)
        self.assertTrue(rule_of(missing, ch.RULE_ANCHOR_LOST)["tripped"]); self.assertNotIn("(not a date)", rule_of(missing, ch.RULE_ANCHOR_LOST)["detail"])
        for good in ("2026-10-31", "2026-10-31T00:00:00Z", "2028-02-29", "2026-11"):
            self.assertFalse(rule_of(entry_for("2026-09-30", good), ch.RULE_ANCHOR_LOST)["tripped"], good)

    def test_a_stated_fiscal_year_that_contradicts_the_record_date_holds_the_build(self):
        # the summary's fiscal_year is the publisher's record_fiscal_year; the record date is what the rule reads, and a
        # statement whose own two fields disagree is not one whose year can be read from either
        contradicted = entry_for("2026-09-30", "2026-09-30", before_stated="2026", after_stated="2027")
        rule = rule_of(contradicted)
        self.assertTrue(rule["tripped"]); self.assertTrue(contradicted["budget"]["held"])
        self.assertIn("states fiscal year 2027", rule["detail"]); self.assertIn("falls in fiscal year 2026", rule["detail"])
        self.assertEqual(contradicted["anchor"]["after"]["statedFiscalYear"], 2027)
        self.assertEqual(contradicted["anchor"]["after"]["fiscalYear"], 2026)
        # the date and the stated year agreeing (a plain rollover, a plain month) is read as before
        self.assertTrue(rule_of(entry_for("2026-09-30", "2026-10-31", before_stated="2026", after_stated="2027"))["tripped"])
        self.assertFalse(rule_of(entry_for("2026-10-31", "2026-11-30", before_stated="2027", after_stated="2027"))["tripped"])
        # a stated year the summary does not carry, or carries unreadably, is not a contradiction
        for stated in (None, "", "FY2027", "26"):
            self.assertFalse(rule_of(entry_for("2026-09-30", "2026-09-30", after_stated=stated))["tripped"], stated)
        # an OLD record that contradicts itself does not hold the build whose own anchor is consistent
        self.assertFalse(rule_of(entry_for("2026-09-30", "2026-09-30", before_stated="2027", after_stated="2026"))["tripped"])
        # a contradiction is not a change of year: the moves between two statements of one year are still queued for review
        self.assertEqual(contradicted["measuredCosts"]["forReview"], [])


class GateEntryTests(unittest.TestCase):
    """`change_history_violations` on a history built by the diff itself."""

    def violations(self, entries, *needles):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "graph.json").write_text("{}", encoding="utf-8")
            (tmp / "change_history.json").write_text(json.dumps(entries), encoding="utf-8")
            found = gate.change_history_violations({"id": "root", "children": []}, tmp / "graph.json", gate.label, tmp / "no_queue.json")
        return [v for v in found if any(n in v for n in needles)]

    @staticmethod
    def as_older_code_wrote_it(entry, rules):
        """An entry as the code of its day recorded it: fewer rules, and no `fiscalYear` in its anchors (seven-rule code added both)."""
        entry["budget"]["rules"] = [r for r in entry["budget"]["rules"] if r["rule"] in rules]
        for side in ("before", "after"):
            entry["anchor"][side].pop("fiscalYear", None); entry["anchor"][side].pop("statedFiscalYear", None)
        return entry

    def five_rule_entry(self, built_at):
        return self.as_older_code_wrote_it(entry_for("2026-08-31", "2026-08-31", built_at=built_at), ch.BUDGET_RULES_ORIGINAL)

    def six_rule_entry(self, built_at):
        return self.as_older_code_wrote_it(entry_for("2026-08-31", "2026-08-31", built_at=built_at), ch.BUDGET_RULES_SIX)

    def test_an_entry_with_no_readable_build_time_cannot_claim_to_be_old(self):
        for built_at in (None, "", "garbage", 20261201, "2026-13-45T00:00:00Z", "20261201T080000Z", [], {}):
            entry = self.five_rule_entry("2026-10-22T08:00:00Z")
            entry["builtAt"] = built_at
            self.assertTrue(self.violations([entry], "builtAt"), repr(built_at))
        # the same five rules on an entry that DOES say it was recorded before the sixth rule existed
        self.assertEqual(self.violations([self.five_rule_entry("2026-10-22T08:00:00Z")], "builtAt", "budget rule"), [])
        # and a key that is missing is still the one message it always was
        entry = self.five_rule_entry("2026-10-22T08:00:00Z"); del entry["builtAt"]
        self.assertEqual(self.violations([entry], "lacks builtAt"), ["change history entry 0 lacks builtAt"])

    def test_the_build_date_that_decides_the_rule_set_is_the_utc_date_whatever_the_offset_written(self):
        # 2026-11-30T23:30-05:00 is 2026-12-01 04:30 UTC: it is on or after the seventh rule's day and must carry all seven
        late = self.six_rule_entry("2026-11-30T23:30:00-05:00")
        self.assertTrue(self.violations([late], "budget rule"))
        # 2026-12-01T00:30+05:00 is 2026-11-30 19:30 UTC: before it, so six rules are what that entry could have carried
        early = self.six_rule_entry("2026-12-01T00:30:00+05:00")
        self.assertEqual(self.violations([early], "budget rule"), [])
        # every spelling the history holds (fractional seconds and +00:00, or Z) reads as the date it starts with
        for text in ("2026-12-01T06:58:18.621507+00:00", "2026-12-01T06:58:18Z", "2026-12-01T00:00:00+00:00", "2026-12-01"):
            self.assertEqual(gate.change_built_date(text), "2026-12-01", text)
        for text in ("2026-11-30T23:59:59.999999+00:00", "2026-11-30T23:59:59Z"):
            self.assertEqual(gate.change_built_date(text), "2026-11-30", text)
        for bad in (None, "", "x", 20261201, "2026-13-01T00:00:00Z", "20261201"):
            self.assertIsNone(gate.change_built_date(bad), repr(bad))

    def test_an_entry_written_by_the_seven_rule_code_cannot_be_dated_early_to_drop_the_rule(self):
        # the anchor's fiscalYear is written by the code that carries the seventh rule and by nothing older
        smuggled = self.six_rule_entry("2026-11-03T19:49:46.722821+00:00")
        self.assertEqual(self.violations([smuggled], "budget rule"), [], "as recorded by the code of its day")
        smuggled["anchor"]["after"]["fiscalYear"] = 2026
        self.assertTrue(self.violations([smuggled], "budget rule"), "carries a field only seven-rule code writes, so it must carry the rule")
        for side in ("before", "after"):
            for key in ("fiscalYear", "statedFiscalYear"):
                entry = self.six_rule_entry("2026-11-03T19:49:46.722821+00:00")
                entry["anchor"][side][key] = 2026
                self.assertTrue(self.violations([entry], "budget rule"), (side, key))
        # an entry of the old code with no such key is untouched, and a seven-rule entry is accepted at any date it gives itself
        old = self.six_rule_entry("2026-11-03T19:49:46.722821+00:00")
        for side in ("before", "after"):
            old["anchor"][side].pop("fiscalYear", None); old["anchor"][side].pop("statedFiscalYear", None)
        self.assertEqual(self.violations([old], "budget rule"), [])
        seven = entry_for("2026-08-31", "2026-08-31", built_at="2026-10-22T08:00:00Z")
        self.assertEqual(self.violations([seven], "budget rule", "held disagrees", "fiscal year"), [])
        # a malformed anchor is read as no anchor, by both of the gate's new readers, and is not a crash
        rules = [{"rule": ch.RULE_FISCAL_YEAR_CHANGES, "tripped": False}]
        for weird in ("x", None, [], {"before": "x", "after": 5}):
            self.assertEqual(gate.change_fiscal_year_rule_violations(0, {"anchor": weird}, rules), [], repr(weird))
            self.assertEqual(len(gate.change_fiscal_year_rule_violations(0, {"anchor": weird}, [dict(rules[0], tripped=True)])), 1, repr(weird))

    def test_the_seventh_rule_must_follow_from_the_anchors_the_entry_records(self):
        honest = entry_for("2026-09-30", "2026-10-31")
        self.assertTrue(rule_of(honest)["tripped"])
        self.assertEqual(self.violations([honest], "fiscal year"), [])
        # a rollover recorded as passing: the hold hidden by editing the flags (held follows the rules, so both are edited)
        hidden = copy.deepcopy(honest)
        rule_of(hidden)["tripped"] = False
        hidden["budget"]["held"] = any(r["tripped"] for r in hidden["budget"]["rules"])
        self.assertFalse(hidden["budget"]["held"])
        self.assertEqual(len(self.violations([hidden], "fiscal year")), 1)
        # a held build whose flags all say it was not is already refused: held disagrees with its rules
        flat = copy.deepcopy(honest)
        rule_of(flat)["tripped"] = False
        self.assertTrue(self.violations([flat], "held disagrees"))
        # the rule tripped on two statements of one year, with nothing to say why
        same_year = entry_for("2026-10-31", "2026-11-30")
        rule_of(same_year)["tripped"] = True; same_year["budget"]["held"] = True
        self.assertEqual(len(self.violations([same_year], "fiscal year")), 1)
        # a trip for the contradiction the entry records is a cause
        contradicted = entry_for("2026-09-30", "2026-09-30", after_stated="2027")
        self.assertTrue(rule_of(contradicted)["tripped"])
        self.assertEqual(self.violations([contradicted], "fiscal year"), [])
        # an entry recorded before the seventh rule existed carries no such rule and is not asked to
        six = self.six_rule_entry("2026-11-03T19:49:46.722821+00:00")
        six["anchor"]["before"]["recordDate"] = "2026-09-30"; six["anchor"]["after"]["recordDate"] = "2026-10-31"
        self.assertEqual(self.violations([six], "fiscal year", "budget rule"), [])
        # an unchanged or an unreadable anchor is not a rollover
        for before, after in (("2026-09-30", "2026-09-30"), (None, "2026-10-31"), ("2026-10-31", None)):
            self.assertEqual(self.violations([entry_for(before, after)], "fiscal year"), [], (before, after))

    def violations_on(self, graph, entries, *needles):
        """`change_history_violations` of `graph` against `entries`; every message when no needle is given."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "graph.json").write_text("{}", encoding="utf-8")
            (tmp / "change_history.json").write_text(json.dumps(entries), encoding="utf-8")
            found = gate.change_history_violations(graph, tmp / "graph.json", gate.label, tmp / "no_queue.json")
        return [v for v in found if any(n in v for n in needles)] if needles else found

    def test_the_sixth_and_seventh_rule_are_required_from_their_own_utc_day_and_not_a_second_before(self):
        # the sixth rule's day is 2026-10-25: an entry of the last second before it needs five rules, of the first second after it six
        self.assertEqual(self.violations([self.five_rule_entry("2026-10-24T23:59:59Z")], "budget rule"), [])
        self.assertTrue(self.violations([self.five_rule_entry("2026-10-25T00:00:00Z")], "budget rule"))
        self.assertTrue(self.violations([self.five_rule_entry("2026-12-01T00:00:00Z")], "budget rule"))
        self.assertEqual(self.violations([self.six_rule_entry("2026-10-25T00:00:00Z")], "budget rule"), [])
        self.assertEqual(self.violations([self.six_rule_entry("2026-11-30T23:59:59Z")], "budget rule"), [])
        # the seventh rule's day is 2026-12-01: the last second before it still needs six, the first after it seven
        self.assertTrue(self.violations([self.six_rule_entry("2026-12-01T00:00:00Z")], "budget rule"))
        seven = entry_for("2026-08-31", "2026-08-31", built_at="2026-12-01T00:00:00Z")
        self.assertEqual(self.violations([seven], "budget rule"), [])
        self.assertEqual(self.violations([entry_for("2026-08-31", "2026-08-31", built_at="2026-10-24T23:59:59Z")], "budget rule"), [],
                         "an earlier entry that carries MORE rules than its day required is not wrong")

    def test_a_statement_older_than_the_one_before_it_is_an_honest_entry_and_its_rule_cannot_be_hidden(self):
        # a change of fiscal year BACKWARDS is a change of year: the rule trips, the gate accepts the entry that says so, and an
        # entry that hides it is refused, exactly as a forward one is (the rollover is a change of year in either direction)
        backwards = entry_for("2026-10-31", "2026-09-30")
        self.assertTrue(rule_of(backwards)["tripped"]); self.assertTrue(rule_of(backwards, ch.RULE_ANCHOR_BACKWARDS)["tripped"])
        self.assertEqual(self.violations([backwards], "fiscal year", "held disagrees"), [])
        hidden = copy.deepcopy(backwards)
        rule_of(hidden)["tripped"] = False  # the backwards rule still holds the build, so `held` stays consistent
        self.assertEqual(self.violations([hidden], "held disagrees"), [])
        self.assertEqual(len(self.violations([hidden], "fiscal year")), 1)

    def test_a_statement_that_contradicts_its_own_year_cannot_be_recorded_as_passing(self):
        # the module trips the rule when the summary's stated year is not the record date's; an entry recording that contradiction
        # and a passing rule is a hold hidden (the other direction of the check above)
        honest = entry_for("2026-09-30", "2026-09-30", after_stated="2027")
        self.assertTrue(rule_of(honest)["tripped"])
        self.assertEqual(self.violations([honest], "fiscal year"), [])
        hidden = copy.deepcopy(honest)
        rule_of(hidden)["tripped"] = False; hidden["budget"]["held"] = False
        found = self.violations([hidden], "fiscal year")
        self.assertEqual(len(found), 1); self.assertIn("contradicts", found[0])
        # a rollover that is ALSO contradicted, recorded as passing, is refused once (the rollover is the plainer reason)
        both = entry_for("2026-09-30", "2026-10-31", after_stated="2026")
        self.assertTrue(rule_of(both)["tripped"])
        hidden_both = copy.deepcopy(both)
        rule_of(hidden_both)["tripped"] = False; hidden_both["budget"]["held"] = False
        self.assertEqual(len(self.violations([hidden_both], "fiscal year")), 1)
        # a statement that states the year BEFORE the one its date falls in (the likelier contradiction: a summary not rolled over),
        # inside one fiscal year, so the rollover branch is not the one that refuses it
        older_stated = entry_for("2026-10-31", "2026-11-30", before_stated="2027", after_stated="2026")
        self.assertTrue(rule_of(older_stated)["tripped"])
        self.assertEqual(self.violations([older_stated], "fiscal year"), [])
        hidden_older = copy.deepcopy(older_stated)
        rule_of(hidden_older)["tripped"] = False; hidden_older["budget"]["held"] = False
        found = self.violations([hidden_older], "fiscal year")
        self.assertEqual(len(found), 1); self.assertIn("contradicts", found[0])
        # the same when the build before it has no readable record date: there is no rollover to see, and the contradiction stands
        no_before = entry_for("soon", "2026-10-31", after_stated="2026")
        self.assertTrue(rule_of(no_before)["tripped"])
        self.assertEqual(self.violations([no_before], "fiscal year"), [], "the honest entry is accepted: the contradiction explains the trip")
        hidden_no_before = copy.deepcopy(no_before)
        rule_of(hidden_no_before)["tripped"] = False
        # an unreadable previous date also trips `anchor_period_goes_backwards` (the two dates compare as text, and "2026-10-31" sorts
        # before "soon"), so the entry stays held for that rule: only the yearly one is hidden
        hidden_no_before["budget"]["held"] = any(r["tripped"] for r in hidden_no_before["budget"]["rules"])
        found = self.violations([hidden_no_before], "fiscal year")
        self.assertEqual(len(found), 1); self.assertIn("contradicts", found[0])
        # a stated year that agrees with the date is no contradiction and needs no trip
        agreeing = entry_for("2026-10-31", "2026-11-30", before_stated="2027", after_stated="2027")
        self.assertFalse(rule_of(agreeing)["tripped"])
        self.assertEqual(self.violations([agreeing], "fiscal year", "records fiscalYear", "is not an integer"), [])

    def test_the_fiscal_years_an_anchor_records_must_be_its_own_dates_and_integers(self):
        honest = entry_for("2026-09-30", "2026-10-31", before_stated="2026", after_stated="2027")
        self.assertEqual(self.violations([honest], "records fiscalYear", "is not an integer", "fiscal year"), [])
        for side, key, value, needle in (("after", "fiscalYear", 2026, "records fiscalYear"), ("before", "fiscalYear", 2027, "records fiscalYear"),
                                         ("after", "fiscalYear", "2027", "records fiscalYear"), ("after", "fiscalYear", None, "records fiscalYear"),
                                         ("after", "statedFiscalYear", "2027", "is not an integer"), ("after", "statedFiscalYear", True, "is not an integer"),
                                         ("after", "statedFiscalYear", 2027.0, "is not an integer"), ("after", "statedFiscalYear", [2027], "is not an integer"),
                                         # 2027.0 == 2027 in Python: an equality check alone lets the float through, on either side
                                         ("after", "fiscalYear", 2027.0, "records fiscalYear"), ("before", "fiscalYear", 2026.0, "records fiscalYear"),
                                         ("after", "fiscalYear", True, "records fiscalYear"), ("before", "fiscalYear", False, "records fiscalYear"),
                                         # the before side's stated year is the previous build's, written by the same code
                                         ("before", "statedFiscalYear", "garbage", "is not an integer"), ("before", "statedFiscalYear", 2026.0, "is not an integer"),
                                         ("before", "statedFiscalYear", True, "is not an integer")):
            edited = copy.deepcopy(honest)
            edited["anchor"][side][key] = value
            self.assertTrue(self.violations([edited], needle), (side, key, value))
        # a record date that is not a date has no fiscal year, and the key may say null
        no_date = entry_for("2026-09-30", "soon")
        self.assertIsNone(no_date["anchor"]["after"]["fiscalYear"])
        self.assertEqual(self.violations([no_date], "records fiscalYear", "is not an integer"), [])
        # an entry of older code, which carries neither key, is not asked to
        older = copy.deepcopy(honest)
        for side in ("before", "after"):
            older["anchor"][side].pop("fiscalYear"); older["anchor"][side].pop("statedFiscalYear")
        self.assertEqual(self.violations([older], "records fiscalYear", "is not an integer"), [])

    def test_the_latest_entry_carries_the_fiscal_years_this_graph_states(self):
        after_graph = tiny("2026-10-31", "2027")
        entry = ch.diff_graphs(tiny("2026-09-30", "2026"), after_graph, built_at="2026-12-02T09:20:00+00:00")
        self.assertEqual(self.violations_on(after_graph, [entry]), [], "an entry written for this very graph is accepted whole")
        # the entry's year-of-date, or its stated year, is not what this graph's summary carries
        for key, value in (("fiscalYear", 2026), ("statedFiscalYear", 2026), ("statedFiscalYear", None)):
            edited = copy.deepcopy(entry)
            edited["anchor"]["after"][key] = value
            found = self.violations_on(after_graph, [edited], "anchor.after." + key)
            self.assertEqual(len(found), 1, (key, value))
        # a graph whose summary says another year than the entry recorded: the entry is another build's
        moved = tiny("2026-10-31", "2026")
        self.assertEqual(len(self.violations_on(moved, [entry], "anchor.after.statedFiscalYear")), 1)
        no_stated = tiny("2026-10-31")
        self.assertEqual(len(self.violations_on(no_stated, [entry], "anchor.after.statedFiscalYear")), 1)
        # only the LATEST entry describes this graph: an older one is not held to it
        older = ch.diff_graphs(tiny("2026-08-31", "2026"), tiny("2026-09-30", "2026"), built_at="2026-12-01T09:20:00+00:00")
        self.assertEqual(self.violations_on(after_graph, [entry, older], "anchor.after.fiscalYear", "anchor.after.statedFiscalYear"), [])
        # an entry of older code, with neither key, is not asked for them
        legacy = copy.deepcopy(entry)
        for key in ("fiscalYear", "statedFiscalYear"):
            legacy["anchor"]["after"].pop(key)
        self.assertEqual(self.violations_on(after_graph, [legacy], "anchor.after.fiscalYear", "anchor.after.statedFiscalYear"), [])

    def test_the_history_is_newest_first_with_no_two_builds_at_one_instant(self):
        def built(text):
            return entry_for("2026-08-31", "2026-08-31", built_at=text)
        a, b, c = built("2026-12-01T06:58:18.621507+00:00"), built("2026-11-03T19:49:46.722821+00:00"), built("2026-10-26T05:54:29.567687+00:00")
        self.assertEqual(self.violations([a, b, c], "newest first"), [])
        newer_tail = built("2026-12-02T08:00:00+00:00")
        for name, history in (("a swapped pair", [b, a, c]), ("the oldest first", [c, b, a]), ("a repeated build", [a, a, c]),
                              ("a newer entry left at the tail", [a, b, c, newer_tail]), ("a repeat deep in the list", [a, b, c, c])):
            self.assertTrue(self.violations(history, "newest first"), name)
        # compared as instants, not as strings: Z and +00:00 and fractions and offsets spell instants differently
        whole, fraction = built("2026-12-01T06:58:18Z"), built("2026-12-01T06:58:18.621507+00:00")
        self.assertEqual(self.violations([fraction, whole], "newest first"), [], "a fraction of a second later is newer, whatever the suffix sorts as")
        self.assertTrue(self.violations([whole, fraction], "newest first"))
        offset, utc_later = built("2026-12-01T00:30:00+05:00"), built("2026-11-30T20:00:00Z")  # 2026-11-30 19:30 UTC against 20:00 UTC
        self.assertEqual(self.violations([utc_later, offset], "newest first"), [])
        self.assertTrue(self.violations([offset, utc_later], "newest first"))
        self.assertTrue(self.violations([built("2026-12-01T00:30:00Z"), built("2026-12-01T05:30:00+05:00")], "newest first"), "one instant in two spellings")
        # an entry with no readable build time is refused by its own message and does not hide a disorder among the others
        unreadable = built("garbage")
        self.assertTrue(self.violations([a, unreadable, b], "builtAt"))
        self.assertEqual(self.violations([a, unreadable, b, c], "newest first"), [])
        self.assertTrue(self.violations([b, unreadable, a], "newest first"))
        # one entry, however it is stamped, has nothing to be ordered against
        self.assertEqual(self.violations([a], "newest first"), [])

    def test_the_committed_history_is_accepted_by_all_of_it(self):
        history_path = ch.HISTORY_PATH
        if not history_path.is_file():
            self.skipTest("no committed history")
        history = json.loads(history_path.read_text(encoding="utf-8"))
        found = self.violations(history, "builtAt", "budget rule", "fiscal year", "held disagrees", "newest first", "records fiscalYear", "is not an integer")
        self.assertEqual(found, [])
        # the committed spellings are all ones the gate reads as a date
        for entry in history:
            self.assertIsNotNone(gate.change_built_date(entry["builtAt"]), entry["builtAt"])


class AttributionTests(unittest.TestCase):
    """Which history entry the update job attributes a hold to."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "output").mkdir()
        patcher = mock.patch.object(uc, "PROJECT_ROOT", self.root)
        patcher.start(); self.addCleanup(patcher.stop); self.addCleanup(self._tmp.cleanup)

    def write_history(self, entries):
        (self.root / "output" / "change_history.json").write_text(json.dumps(entries), encoding="utf-8")

    def write_stats(self, timestamp):
        (self.root / "output" / "pipeline_stats.json").write_text(json.dumps({"timestamp": timestamp, "mode": "offline_regeneration"}), encoding="utf-8")

    def test_the_entry_read_is_this_builds_or_none_at_all(self):
        mine = entry_for("2026-09-30", "2026-10-31", built_at="2026-12-16T09:30:00+00:00")
        older = entry_for("2026-08-31", "2026-09-30", built_at="2026-12-01T06:58:18+00:00")
        self.write_history([mine, older])
        self.assertEqual(uc.tripped_budget_rules("2026-12-16T09:30:00+00:00"), [ch.RULE_FISCAL_YEAR_CHANGES])
        self.assertEqual(uc.tripped_budget_rules(), [ch.RULE_FISCAL_YEAR_CHANGES], "no timestamp asked for: the newest entry, as before")
        # the build step recorded nothing for THIS build (it was killed, or kept an older entry): the newest entry is another build's
        self.assertIsNone(uc.tripped_budget_rules("2026-12-17T09:30:00+00:00"))
        self.write_history([older, mine])
        self.assertIsNone(uc.tripped_budget_rules("2026-12-16T09:30:00+00:00"), "this build's entry is not the newest one")
        # nothing to read: not "no rule tripped"
        (self.root / "output" / "change_history.json").write_text("{not json", encoding="utf-8")
        self.assertIsNone(uc.tripped_budget_rules("2026-12-16T09:30:00+00:00"))
        self.write_history([])
        self.assertIsNone(uc.tripped_budget_rules("2026-12-16T09:30:00+00:00"))
        self.write_history({"0": mine})
        self.assertIsNone(uc.tripped_budget_rules())
        (self.root / "output" / "change_history.json").unlink()
        self.assertIsNone(uc.tripped_budget_rules())
        # an entry that tripped nothing is an empty list, which is not the same thing as None
        self.write_history([entry_for("2026-08-31", "2026-09-30")])
        self.assertEqual(uc.tripped_budget_rules(), [])

    def test_an_entry_is_this_runs_only_when_the_regenerate_step_wrote_a_new_stamp(self):
        before, after = "2026-11-16T19:37:59.619883+00:00", "2026-12-16T09:30:00.123456+00:00"
        mine = entry_for("2026-09-30", "2026-10-31", built_at=after)
        previous = entry_for("2026-08-31", "2026-09-30", built_at=before)
        # the regenerate step moved the stamp from `before` to `after`, and the history step recorded the entry under it: this run's
        self.write_history([mine, previous]); self.write_stats(after)
        self.assertEqual(uc.tripped_rules_of(uc.this_builds_entry(before)), [ch.RULE_FISCAL_YEAR_CHANGES])
        self.assertEqual(uc.tripped_rules_of(uc.this_builds_entry(None)), [ch.RULE_FISCAL_YEAR_CHANGES], "there was no stamp before: the one now is new")
        # the stamp did not move (the regenerate step failed and wrote none): whatever tops the history was recorded by an earlier
        # build, and a fresh checkout holds exactly that pair, the stats file and the entry under one stamp
        self.write_history([previous]); self.write_stats(before)
        self.assertIsNone(uc.this_builds_entry(before))
        self.assertEqual(uc.tripped_rules_of(uc.latest_budget_entry(before)), [], "the entry is real; it is only not this run's")
        # no stamp readable now, before or after: nothing ties any entry to this run
        (self.root / "output" / "pipeline_stats.json").unlink()
        self.assertIsNone(uc.this_builds_entry(None)); self.assertIsNone(uc.this_builds_entry(before))
        # a stamp that moved but whose entry was never written (the history step died) is nobody's
        self.write_history([previous]); self.write_stats(after)
        self.assertIsNone(uc.this_builds_entry(before))

    def test_the_builds_timestamp_is_read_from_the_stats_file_the_history_step_reads(self):
        self.assertIsNone(uc.build_timestamp())
        self.write_stats("2026-12-16T09:30:00.123456+00:00")
        self.assertEqual(uc.build_timestamp(), "2026-12-16T09:30:00.123456+00:00")
        (self.root / "output" / "pipeline_stats.json").write_text("[1]", encoding="utf-8")
        self.assertIsNone(uc.build_timestamp())
        (self.root / "output" / "pipeline_stats.json").write_text(json.dumps({"timestamp": 5}), encoding="utf-8")
        self.assertIsNone(uc.build_timestamp())


class DesignedHoldTests(unittest.TestCase):
    HELD = ["the change budget held the build"]
    FY = [ch.RULE_FISCAL_YEAR_CHANGES]

    def test_only_the_yearly_rule_alone_on_a_real_rollover_is_a_hold_by_design(self):
        rollover = entry_for("2026-09-30", "2026-10-31")
        self.assertTrue(uc.designed_hold(True, self.FY, self.HELD, rollover))
        # not held, or held for more than the rule, or a step failed beside it: a person must look
        self.assertFalse(uc.designed_hold(False, self.FY, self.HELD, rollover))
        self.assertFalse(uc.designed_hold(True, self.FY + ["node_count_drops"], self.HELD, rollover))
        self.assertFalse(uc.designed_hold(True, self.FY, self.HELD + ["gate exited 1"], rollover))
        self.assertFalse(uc.designed_hold(True, self.FY, ["test suite exited 1", *self.HELD], rollover))
        self.assertFalse(uc.designed_hold(True, self.FY, [], rollover))
        # the hold could not be attributed (the history was unreadable, or its newest entry was not this build's): never excused
        self.assertFalse(uc.designed_hold(True, None, self.HELD, rollover))
        self.assertFalse(uc.designed_hold(True, [], self.HELD, rollover))
        self.assertFalse(uc.designed_hold(True, self.FY, self.HELD, None))
        self.assertFalse(uc.designed_hold(True, self.FY, self.HELD, {}))
        self.assertFalse(uc.designed_hold(True, self.FY, self.HELD, {"anchor": "x"}))

    def test_a_previous_build_with_no_readable_record_date_is_never_a_designed_rollover_and_never_raises(self):
        # `before is None` is guarded: comparing a date with None would raise at the very end of a run, after everything was built
        for before in ("soon", "", None):
            entry = entry_for(before, "2026-10-31", after_stated="2027")
            self.assertFalse(uc.designed_hold(True, self.FY, self.HELD, entry), repr(before))
        # and a statement dated the very day of the one before it is not a later year
        same = entry_for("2026-10-31", "2026-10-31", after_stated="2027")
        self.assertFalse(uc.designed_hold(True, self.FY, self.HELD, same))

    def test_a_contradicted_anchor_is_not_a_designed_rollover(self):
        contradicted = entry_for("2026-09-30", "2026-09-30", after_stated="2027")
        self.assertEqual([r["rule"] for r in contradicted["budget"]["rules"] if r["tripped"]], self.FY)
        self.assertFalse(uc.designed_hold(True, self.FY, self.HELD, contradicted), "the year did not change: the anchor disagrees with itself")
        # nor is a statement older than the one before it, though the year differs
        backwards = entry_for("2026-10-31", "2026-09-30")
        self.assertFalse(uc.designed_hold(True, self.FY, self.HELD, backwards))
        self.assertFalse(uc.designed_hold(True, ["anchor_period_goes_backwards", *self.FY], self.HELD, backwards))

    def test_a_statement_whose_stated_year_contradicts_its_date_is_not_excused_though_its_dates_cross_a_year(self):
        # The real October 2026 shape: the statement of 2026-10-31 falls in fiscal year 2027 and says so, the build before it was
        # in 2026. That, and nothing else, is the hold by design.
        october = entry_for("2026-09-30", "2026-10-31", before_stated="2026", after_stated="2027")
        self.assertEqual([r["rule"] for r in october["budget"]["rules"] if r["tripped"]], self.FY)
        self.assertTrue(uc.designed_hold(True, self.FY, self.HELD, october))
        self.assertIn("a person approves the first build of a fiscal year", rule_of(october)["detail"])
        # The same dates with a summary that STATES the year just ended: the rule tripped for two reasons and one of them is that
        # the statement disagrees with itself. Not a new year, and no excuse.
        contradicted = entry_for("2026-09-30", "2026-10-31", before_stated="2026", after_stated="2026")
        self.assertEqual([r["rule"] for r in contradicted["budget"]["rules"] if r["tripped"]], self.FY)
        self.assertEqual(contradicted["anchor"]["after"]["fiscalYear"], 2027)
        self.assertEqual(contradicted["anchor"]["after"]["statedFiscalYear"], 2026)
        self.assertFalse(uc.designed_hold(True, self.FY, self.HELD, contradicted))
        # and the entry says it: the contradiction is named, and it is not called the first build of a fiscal year
        detail = rule_of(contradicted)["detail"]
        self.assertIn("states fiscal year 2026", detail); self.assertIn("falls in fiscal year 2027", detail)
        self.assertIn("a person looks", detail)
        for claim in ("a person approves the first build of a fiscal year", "restarted with the year"):
            self.assertNotIn(claim, detail)
        # a stated year that is unreadable when the diff was made (none, empty, not four digits) is not a contradiction
        for stated in (None, "", "FY2027", "27"):
            self.assertTrue(uc.designed_hold(True, self.FY, self.HELD, entry_for("2026-09-30", "2026-10-31", after_stated=stated)), repr(stated))
        # an entry edited so that its stated year is anything but the date's own integer is not excused either
        for odd in ("2027", 2027.0, True, [2027], 2026, 2028, 2100):
            edited = entry_for("2026-09-30", "2026-10-31", after_stated="2027")
            edited["anchor"]["after"]["statedFiscalYear"] = odd
            self.assertFalse(uc.designed_hold(True, self.FY, self.HELD, edited), repr(odd))
        # a statement older than the one before it AND contradicted names both, and is no more excused than before
        both = entry_for("2026-10-31", "2026-09-30", after_stated="2027")
        self.assertIn("states fiscal year 2027", rule_of(both)["detail"])
        self.assertFalse(uc.designed_hold(True, self.FY, self.HELD, both))
        self.assertNotIn("first build of a fiscal year", rule_of(both)["detail"])


class HistoryScriptTests(unittest.TestCase):
    """`build_change_history.py --record`: its exit code, and which entry stands at the top of the history afterwards."""

    def run_script(self, root, before, after, *extra, stamp="2026-12-16T09:30:00.123456+00:00"):
        (root / "before.json").write_text(json.dumps(before), encoding="utf-8")
        (root / "after.json").write_text(json.dumps(after), encoding="utf-8")
        (root / "stats.json").write_text(json.dumps({"timestamp": stamp}), encoding="utf-8")
        argv = ["build_change_history.py", "--before", str(root / "before.json"), "--after", str(root / "after.json"),
                "--history", str(root / "history.json"), "--queue", str(root / "queue.json"), "--out", str(root / "doc.md"),
                "--stats", str(root / "stats.json"), *extra]
        out = io.StringIO()
        with mock.patch.object(bch, "PROJECT_ROOT", root), redirect_stdout(out):
            code = bch.main(argv)
        return code, out.getvalue()

    def history(self, root):
        return json.loads((root / "history.json").read_text(encoding="utf-8"))

    def test_the_first_entry_of_an_empty_history_is_held_by_a_rollover_and_recorded_at_the_top(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code, text = self.run_script(root, tiny("2026-09-30"), tiny("2026-10-31", "2027"), "--dry-run")
            self.assertEqual(code, 3); self.assertIn("TRIPPED anchor_fiscal_year_changes", text)
            self.assertFalse((root / "history.json").exists(), "a dry run writes nothing")
            code, _ = self.run_script(root, tiny("2026-09-30"), tiny("2026-10-31", "2027"), "--record")
            self.assertEqual(code, 3, "the hold is the exit code, and the entry is on disk before it is returned")
            history = self.history(root)
            self.assertEqual(len(history), 1)
            self.assertTrue(history[0]["budget"]["held"]); self.assertEqual(history[0]["builtAt"], "2026-12-16T09:30:00.123456+00:00")
            self.assertEqual([r["rule"] for r in history[0]["budget"]["rules"] if r["tripped"]], [ch.RULE_FISCAL_YEAR_CHANGES])
            self.assertEqual(history[0]["anchor"]["after"]["statedFiscalYear"], 2027)
            self.assertTrue(any(r["kind"] == "budget_hold" for r in json.loads((root / "queue.json").read_text(encoding="utf-8"))))

    def test_a_clean_next_build_is_exit_zero_and_goes_to_the_top(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.run_script(root, tiny("2026-09-30"), tiny("2026-10-31"), "--record")
            code, _ = self.run_script(root, tiny("2026-10-31"), tiny("2026-11-30"), "--record", stamp="2026-12-17T09:30:00+00:00")
            self.assertEqual(code, 0)
            history = self.history(root)
            self.assertEqual([h["builtAt"] for h in history], ["2026-12-17T09:30:00+00:00", "2026-12-16T09:30:00.123456+00:00"])
            self.assertFalse(history[0]["budget"]["held"]); self.assertTrue(history[1]["budget"]["held"])

    def test_a_build_already_recorded_is_kept_and_is_not_the_top_entry_when_a_newer_one_exists(self):
        # the history step keeps an entry already recorded for the timestamp: nothing is written for the build it was just asked about,
        # which is why the update job asks for the entry carrying THIS build's timestamp and not just the newest one
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.run_script(root, tiny("2026-09-30"), tiny("2026-10-31"), "--record", stamp="2026-12-16T09:30:00+00:00")
            self.run_script(root, tiny("2026-10-31"), tiny("2026-11-30"), "--record", stamp="2026-12-17T09:30:00+00:00")
            code, text = self.run_script(root, tiny("2026-09-30"), tiny("2026-10-31"), "--record", stamp="2026-12-16T09:30:00+00:00")
            self.assertEqual(code, 3, "the exit code is the fresh diff's verdict")
            self.assertIn("already recorded; kept", text)
            self.assertEqual([h["builtAt"] for h in self.history(root)], ["2026-12-17T09:30:00+00:00", "2026-12-16T09:30:00+00:00"])
            with mock.patch.object(uc, "PROJECT_ROOT", root):
                (root / "output").mkdir()
                (root / "output" / "change_history.json").write_text((root / "history.json").read_text(encoding="utf-8"), encoding="utf-8")
                self.assertIsNone(uc.latest_budget_entry("2026-12-16T09:30:00+00:00"), "the entry for this build is not the newest one")
                self.assertEqual(uc.tripped_budget_rules("2026-12-17T09:30:00+00:00"), [])

    def test_replacing_an_entry_keeps_its_place_in_the_history(self):
        # --replace used to insert at the TOP, so replacing an older build's entry made it the "latest" one the gate checks
        # against the graph and the update job reads
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.run_script(root, tiny("2026-09-30"), tiny("2026-10-31"), "--record", stamp="2026-12-16T09:30:00+00:00")
            self.run_script(root, tiny("2026-10-31"), tiny("2026-11-30"), "--record", stamp="2026-12-17T09:30:00+00:00")
            self.run_script(root, tiny("2026-11-30"), tiny("2026-11-30"), "--record", stamp="2026-12-18T09:30:00+00:00")
            self.assertEqual([h["builtAt"] for h in self.history(root)], ["2026-12-18T09:30:00+00:00", "2026-12-17T09:30:00+00:00", "2026-12-16T09:30:00+00:00"])
            code, _ = self.run_script(root, tiny("2026-09-30"), tiny("2026-09-30"), "--record", "--replace", stamp="2026-12-17T09:30:00+00:00")
            self.assertEqual(code, 0)
            history = self.history(root)
            self.assertEqual([h["builtAt"] for h in history], ["2026-12-18T09:30:00+00:00", "2026-12-17T09:30:00+00:00", "2026-12-16T09:30:00+00:00"])
            self.assertEqual(history[1]["anchor"]["after"]["recordDate"], "2026-09-30", "the middle entry is the replacement")
            self.assertEqual(history[0]["anchor"]["after"]["recordDate"], "2026-11-30")
            # a replacement for the NEWEST build, and a first record, are at the top as ever
            code, _ = self.run_script(root, tiny("2026-11-30"), tiny("2026-11-30"), "--record", "--replace", stamp="2026-12-18T09:30:00+00:00")
            self.assertEqual([h["builtAt"] for h in self.history(root)][0], "2026-12-18T09:30:00+00:00")
            self.assertEqual(len(self.history(root)), 3)

    def test_a_graph_with_no_committed_baseline_is_refused_not_passed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "after.json").write_text(json.dumps(tiny("2026-10-31")), encoding="utf-8")
            out = io.StringIO()
            with mock.patch.object(bch, "PROJECT_ROOT", root), mock.patch.object(bch, "committed_graph", return_value=None), redirect_stdout(out):
                code = bch.main(["build_change_history.py", "--after", str(root / "after.json"), "--history", str(root / "h.json"), "--queue", str(root / "q.json"),
                                 "--out", str(root / "d.md"), "--stats", str(root / "s.json"), "--record"])
            self.assertEqual(code, 1); self.assertIn("refused", out.getvalue()); self.assertFalse((root / "h.json").exists())


class StreakInterplayTests(unittest.TestCase):
    clean = {"mode": "hold", "clean": True, "trigger": "schedule"}
    designed = {"mode": "hold", "clean": False, "held": True, "trigger": "schedule", "designedHold": True, "budgetRulesTripped": [ch.RULE_FISCAL_YEAR_CHANGES]}

    def test_a_designed_hold_neither_counts_nor_breaks_and_nothing_else_held_is_excused(self):
        # the newest record is last
        self.assertEqual(uc.clean_streak([self.clean, self.clean, self.designed]), 2)
        self.assertEqual(uc.clean_streak([self.designed, self.clean, self.designed, self.clean, self.designed]), 2)
        self.assertEqual(uc.clean_streak([self.designed]), 0)
        # a held scheduled cycle the yearly rule tripped and something ELSE failed in is not designed: it breaks the run
        undesigned = dict(self.designed, designedHold=False, reasons=["the change budget held the build", "gate exited 1"])
        self.assertEqual(uc.clean_streak([self.clean, self.clean, undesigned, self.clean]), 1)
        # records written before `designedHold` and before `trigger` existed are not counted and do not break the run
        old = {"mode": "hold", "clean": False, "held": True, "reasons": ["gate exited 1"]}
        self.assertEqual(uc.clean_streak([self.clean, old, self.clean]), 2)
        self.assertEqual(uc.clean_streak([self.clean, dict(old, trigger="schedule"), self.clean]), 1, "a held SCHEDULED cycle without the new field breaks it")
        # a cycle a person started that was held by design is a person's cycle: nothing about the schedule
        manual = dict(self.designed, trigger="workflow_dispatch")
        self.assertEqual(uc.clean_streak([self.clean, manual, self.clean]), 2)

    def test_a_months_retry_is_refused_after_a_designed_hold_too(self):
        cycles = [dict(self.designed, startedAt="2026-12-16T09:19:00Z")]
        self.assertIs(uc.scheduled_cycle_of_month(cycles, "2026-12"), cycles[0])
        with mock.patch.object(uc, "load_cycles", return_value=cycles), mock.patch.object(uc, "now_iso", return_value="2026-12-17T09:20:00Z"), \
                mock.patch.dict("os.environ", {"GITHUB_EVENT_NAME": "schedule"}), mock.patch.object(uc, "run") as ran, \
                mock.patch.object(uc, "fetch_due") as fetched, redirect_stdout(io.StringIO()):
            self.assertEqual(uc.main(["update_cycle.py", "--hold"]), 0)
        ran.assert_not_called(); fetched.assert_not_called()
        # a retry in the NEXT month is that month's own cycle
        self.assertIsNone(uc.scheduled_cycle_of_month(cycles, "2027-01"))
        # a person's cycle in a month is not the schedule's: asked about the month that holds ONLY a dispatch, the answer is none
        # (a retry that took it for the schedule's would stop that month's real cycle from ever running), before or after the
        # scheduled one in a month that holds both
        dispatch = {"startedAt": "2027-01-04T10:00:00Z", "trigger": "workflow_dispatch", "mode": "hold", "clean": True}
        manual = {"startedAt": "2027-01-05T10:00:00Z", "trigger": "manual", "mode": "hold", "clean": True}
        untriggered = {"startedAt": "2027-01-06T10:00:00Z", "mode": "hold", "clean": True}
        for only_a_person in ([dispatch], [manual], [untriggered], [dispatch, manual, untriggered]):
            self.assertIsNone(uc.scheduled_cycle_of_month(only_a_person, "2027-01"), only_a_person)
        scheduled = dict(self.clean, startedAt="2027-01-16T09:19:00Z")
        self.assertIs(uc.scheduled_cycle_of_month([dispatch, scheduled], "2027-01"), scheduled)
        self.assertIs(uc.scheduled_cycle_of_month([scheduled, dispatch], "2027-01"), scheduled)


class RehearsalTests(unittest.TestCase):
    """The whole of `uc.main` with every child process replaced by a stub that exits as scripted, in a temporary project root:
    what a scheduled firing records when the build is held by the yearly rule, and what it records when the held build cannot
    be tied to the entry this run wrote."""

    BUILT_AT = "2026-12-16T09:30:00.123456+00:00"
    PREVIOUS = "2026-11-16T19:37:59.619883+00:00"

    def rehearse(self, *, history, stats_timestamp, budget_exit=3, other_exits=None, trigger="schedule", stats_before=PREVIOUS):
        """`stats_before` is the stamp the checkout holds in output/pipeline_stats.json (the previous build's, committed with its history
        entry); `stats_timestamp` is the one a regenerate step that SUCCEEDS writes there. A regenerate that exits non-zero (give
        it in `other_exits`) writes nothing, as the real one does."""
        other_exits = other_exits or {}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "output").mkdir(); (root / "data" / "audit").mkdir(parents=True)
            (root / "output" / "change_history.json").write_text(json.dumps(history), encoding="utf-8")
            (root / "output" / "pipeline_stats.json").write_text(json.dumps({"timestamp": stats_before}), encoding="utf-8")

            def stub(cmd, **kwargs):
                text = " ".join(str(c) for c in cmd)
                code = budget_exit if "build_change_history.py" in text else next((v for k, v in other_exits.items() if k in text), 0)
                if "regenerate_published_graph.py" in text and code == 0:
                    (root / "output" / "pipeline_stats.json").write_text(json.dumps({"timestamp": stats_timestamp}), encoding="utf-8")
                return {"command": text[:40], "exit": code, "seconds": 0.0, "tail": ""}

            graph = {"id": "root", "name": "Root", "type": "Foundation", "__budgetSummary": {"record_date": "2026-09-30"}, "children": []}
            graph_file = root / "output" / "graph.json"
            graph_file.write_text(json.dumps(graph), encoding="utf-8")
            report_path = root / "output" / "update_cycle_report.json"
            with mock.patch.object(uc, "PROJECT_ROOT", root), mock.patch.object(uc, "GRAPH", graph_file), \
                    mock.patch.object(uc, "CYCLES", root / "data" / "audit" / "update_cycles.json"), \
                    mock.patch.object(uc, "run", side_effect=stub), mock.patch.object(uc, "fetch_due", return_value=[]), \
                    mock.patch.object(uc, "now_iso", return_value="2026-12-16T09:19:00Z"), \
                    mock.patch.dict("os.environ", {"GITHUB_EVENT_NAME": trigger}), redirect_stdout(io.StringIO()):
                code = uc.main(["update_cycle.py", "--hold", "--offline", "--no-tests", "--no-smoke", "--report", str(report_path)])
            report = json.loads(report_path.read_text(encoding="utf-8"))
            cycles = json.loads((root / "data" / "audit" / "update_cycles.json").read_text(encoding="utf-8"))
        return code, report, cycles

    def test_a_scheduled_cycle_held_by_the_yearly_rule_alone_is_recorded_as_a_hold_by_design(self):
        mine = entry_for("2026-09-30", "2026-10-31", built_at=self.BUILT_AT)
        code, report, cycles = self.rehearse(history=[mine], stats_timestamp=self.BUILT_AT)
        self.assertEqual(code, 3)
        self.assertEqual(report["budgetRulesTripped"], [ch.RULE_FISCAL_YEAR_CHANGES])
        self.assertTrue(report["designedHold"]); self.assertFalse(report["clean"])
        self.assertTrue(report["verdict"].startswith("HELD BY DESIGN"))
        self.assertEqual(len(cycles), 1)
        self.assertTrue(cycles[0]["designedHold"]); self.assertEqual(cycles[0]["trigger"], "schedule")
        self.assertEqual(uc.clean_streak(cycles), 0)

    def test_a_held_build_whose_entry_is_not_this_runs_is_never_excused_and_says_it_could_not_be_attributed(self):
        stale = entry_for("2026-09-30", "2026-10-31", built_at="2026-11-16T19:37:59.619883+00:00")
        # the history step wrote nothing for this build (it died, or kept an earlier entry) while the budget still exited 3
        code, report, cycles = self.rehearse(history=[stale], stats_timestamp=self.BUILT_AT)
        self.assertEqual(code, 3)
        self.assertIsNone(report["budgetRulesTripped"])
        self.assertFalse(report["designedHold"])
        self.assertTrue(report["verdict"].startswith("HELD: a person must look"))
        self.assertIsNone(cycles[0]["budgetRulesTripped"]); self.assertFalse(cycles[0]["designedHold"])
        self.assertEqual(uc.clean_streak([dict(StreakInterplayTests.clean), *cycles]), 0, "a held scheduled cycle nobody can excuse breaks the run")

    def test_a_failed_regeneration_leaves_the_previous_builds_entry_unattributed(self):
        # A fresh checkout holds the stats file and the top history entry of the PREVIOUS build under one stamp (the workflow commits
        # them together). The regenerate step fails and writes no new stamp, so the history step records nothing new and the entry on
        # top is still that build's: it must not be read as this one's, or this cycle would report the rules the previous build
        # tripped and the previous build's yearly hold would look like this run's.
        previous = entry_for("2026-09-30", "2026-10-31", built_at=self.PREVIOUS)  # the yearly rule alone: a hold by design if it were this run's
        code, report, cycles = self.rehearse(history=[previous], stats_timestamp=self.BUILT_AT, stats_before=self.PREVIOUS,
                                             other_exits={"regenerate_published_graph.py": 1})
        self.assertEqual(code, 3)
        self.assertIn("regenerate the graph exited 1", report["reasons"])
        self.assertIsNone(report["budgetRulesTripped"], "the entry on top is another build's")
        self.assertFalse(report["designedHold"])
        self.assertTrue(report["verdict"].startswith("HELD: a person must look"))
        self.assertIsNone(cycles[0]["budgetRulesTripped"]); self.assertFalse(cycles[0]["designedHold"])
        self.assertEqual(uc.clean_streak([dict(StreakInterplayTests.clean), *cycles]), 0)
        # the same run with a regenerate that succeeds writes a new stamp and the entry recorded under it is this run's
        mine = entry_for("2026-09-30", "2026-10-31", built_at=self.BUILT_AT)
        code, report, _ = self.rehearse(history=[mine, previous], stats_timestamp=self.BUILT_AT, stats_before=self.PREVIOUS)
        self.assertEqual(report["budgetRulesTripped"], [ch.RULE_FISCAL_YEAR_CHANGES]); self.assertTrue(report["designedHold"])

    def test_an_unreadable_history_holds_the_cycle_and_excuses_nothing(self):
        code, report, cycles = self.rehearse(history={"not": "a list"}, stats_timestamp=self.BUILT_AT)
        self.assertEqual(code, 3)
        self.assertIsNone(report["budgetRulesTripped"]); self.assertFalse(report["designedHold"])

    def test_the_yearly_rule_beside_a_failed_step_is_a_hold_for_a_person(self):
        mine = entry_for("2026-09-30", "2026-10-31", built_at=self.BUILT_AT)
        code, report, _ = self.rehearse(history=[mine], stats_timestamp=self.BUILT_AT, other_exits={"validate_published_graph.py": 1})
        self.assertEqual(code, 3)
        self.assertEqual(report["budgetRulesTripped"], [ch.RULE_FISCAL_YEAR_CHANGES])
        self.assertFalse(report["designedHold"])
        self.assertIn("gate exited 1", report["reasons"])

    def test_a_clean_build_records_an_empty_list_and_counts(self):
        mine = entry_for("2026-08-31", "2026-09-30", built_at=self.BUILT_AT)
        code, report, cycles = self.rehearse(history=[mine], stats_timestamp=self.BUILT_AT, budget_exit=0)
        self.assertEqual(code, 0)
        self.assertEqual(report["budgetRulesTripped"], []); self.assertFalse(report["designedHold"]); self.assertTrue(report["clean"])
        self.assertEqual(uc.clean_streak(cycles), 1)


if __name__ == "__main__":
    unittest.main()
