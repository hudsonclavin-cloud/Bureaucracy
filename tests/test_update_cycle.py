"""The update job (criterion 5): a fetched file that is not the document is
refused, the plan lists what the registry says is due, the clean-cycle streak
is counted as the definition requires, and the scheduled workflow runs the job
in hold mode and never pushes to main."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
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

from scripts import update_cycle as uc  # noqa: E402

WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "update_cycle.yml"
GUARD = PROJECT_ROOT / "scripts" / "update_cycle_guard.sh"
PUBLISHED = PROJECT_ROOT / "output" / "graph.json"


class ContentCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = PROJECT_ROOT / "tests" / ".tmp"
        self.tmp.mkdir(exist_ok=True)

    def _file(self, name, body):
        path = self.tmp / name
        path.write_bytes(body if isinstance(body, bytes) else body.encode("utf-8"))
        return path

    def test_a_maintenance_page_a_small_file_and_a_wrong_type_are_refused(self):
        check = {"contentType": "html", "minBytes": 500, "mustContain": ["U.S.C."], "mustNotContain": ["Under Maintenance", "Request Access"]}
        page = self._file("maint.html", "<html><title>Under Maintenance</title>" + "x" * 600 + " U.S.C. </html>")
        problems = uc.content_check(page, {"content_type": "text/html"}, check, None)
        self.assertTrue(any("Under Maintenance" in p for p in problems), problems)
        small = self._file("small.html", "<html>U.S.C.</html>")
        self.assertTrue(any("under the floor" in p for p in uc.content_check(small, {"content_type": "text/html"}, check, None)))
        wrong = self._file("wrong.html", "x" * 600 + " U.S.C. ")
        self.assertTrue(any("not html" in p for p in uc.content_check(wrong, {"content_type": "application/pdf"}, check, None)))
        good = self._file("good.html", "<html>" + "x" * 600 + " 5 U.S.C. 5312 </html>")
        self.assertEqual(uc.content_check(good, {"content_type": "text/html; charset=utf-8"}, check, None), [])

    def test_a_statement_no_newer_than_the_copy_in_use_is_refused(self):
        check = {"contentType": "json", "minBytes": 10, "mustContain": ["record_date"], "parse": "x", "newerThanCopy": "record_date"}
        stale = self._file("stale.json", json.dumps({"data": [{"record_date": "2026-08-31"}]}))
        problems = uc.content_check(stale, {"content_type": "application/json"}, check, "2026-08-31")
        self.assertTrue(any("not newer than the copy in use" in p for p in problems), problems)
        newer = self._file("newer.json", json.dumps({"data": [{"record_date": "2026-09-30"}]}))
        self.assertEqual(uc.content_check(newer, {"content_type": "application/json"}, check, "2026-08-31"), [])
        broken = self._file("broken.json", "{not json")
        self.assertTrue(any("not JSON" in p for p in uc.content_check(broken, {"content_type": "application/json"}, {"contentType": "json", "parse": "x"}, None)))


class CommittedCopyCheckTests(unittest.TestCase):
    """A source's rule must accept the documents this repository already holds."""

    def test_every_committed_document_would_be_accepted_back(self):
        from data_pipeline import freshness as fr

        refused = []
        for row in fr.load_registry()["sources"]:
            fetch = row.get("fetch") or {}
            if fetch.get("kind") not in ("fixed_url", "refetch_each_fixture_url"):
                continue
            check = {k: v for k, v in (fetch.get("contentCheck") or {}).items() if k != "newerThanCopy"}
            metas = fr.fixture_metas(list(row.get("fixtures") or []))
            if fetch["kind"] == "fixed_url":
                metas = [m for m in metas if m.get("url") == fetch["url"]] or metas[:1]
            for entry in metas:
                fixture = uc.FIXTURES / entry["path"].replace(".meta.json", "")
                if ".waf_response." in fixture.name:
                    continue
                meta = json.loads(fixture.with_name(fixture.name + ".meta.json").read_text(encoding="utf-8"))
                problems = uc.content_check(fixture, meta, check, None, copy=fixture, copy_meta=meta)
                if problems:
                    refused.append((row["id"], fixture.name, problems))
        self.assertEqual(refused, [])

    def test_what_is_not_the_document_is_still_refused(self):
        tmp = PROJECT_ROOT / "tests" / ".tmp"
        tmp.mkdir(exist_ok=True)
        check = {"contentType": "json", "minBytes": 2000, "mustContain": ["results"]}
        as_json = {"content_type": "application/json"}
        small, large, new = tmp / "copy_small.json", tmp / "copy_large.json", tmp / "new.json"
        small.write_bytes(json.dumps({"results": [], "page": "x" * 150}).encode("utf-8"))
        large.write_bytes(json.dumps({"results": ["x" * 100] * 60}).encode("utf-8"))

        def judge(body, copy, content_type="application/json"):
            new.write_bytes(body)
            return uc.content_check(new, {"content_type": content_type}, check, None, copy=copy, copy_meta=as_json)

        self.assertEqual(judge(small.read_bytes(), small), [])
        self.assertTrue(judge(small.read_bytes(), large), "a near-empty answer must not replace a full list")
        self.assertTrue(judge(b'{"results": []}', small), "truncated to under half the copy")
        self.assertTrue(judge(b"<html>blocked" + b"x" * 3000 + b"</html>", large, "text/html"))
        self.assertTrue(judge(b'{"detail": "' + b"x" * 3000 + b'"}', large), "the copy's own marker is required")


def _refetched_in_place():
    """(row id, content check, fixture, its meta) for every committed document
    the cycle may replace where it stands."""
    from data_pipeline import freshness as fr

    for row in fr.load_registry()["sources"]:
        fetch = row.get("fetch") or {}
        if fetch.get("kind") not in ("fixed_url", "refetch_each_fixture_url"):
            continue
        metas = fr.fixture_metas(list(row.get("fixtures") or []))
        if fetch["kind"] == "fixed_url":
            metas = [m for m in metas if m.get("url") == fetch["url"]] or metas[:1]
        for entry in metas:
            fixture = uc.FIXTURES / entry["path"].replace(".meta.json", "")
            if ".waf_response." not in fixture.name:
                meta = json.loads(fixture.with_name(fixture.name + ".meta.json").read_text(encoding="utf-8"))
                yield row["id"], fetch.get("contentCheck") or {}, fixture, meta


class AnUnrelatedPageReplacesNothingTests(unittest.TestCase):
    """A string the copy did not carry was not asked of its replacement, so a
    file carrying none of its row's strings accepted any page of the right type."""

    def test_no_unrelated_page_can_replace_a_document_of_a_row_that_names_strings(self):
        tmp = PROJECT_ROOT / "tests" / ".tmp"
        tmp.mkdir(exist_ok=True)
        unrelated = tmp / "unrelated_page"
        accepted, judged = [], 0
        for row_id, check, fixture, meta in _refetched_in_place():
            if not (check.get("mustContain") or check.get("perFixture")):
                continue
            padding = b"x" * max(fixture.stat().st_size, int(check.get("minBytes") or 0))
            if uc.served_type(meta) == "application/json":
                unrelated.write_bytes(b'{"detail": "' + padding + b'"}')
            else:
                unrelated.write_bytes(b"<html><title>Home</title>" + padding + b"</html>")
            judged += 1
            # Same type, same address: only the content can refuse it.
            if not uc.content_check(unrelated, meta, check, None, copy=fixture, copy_meta=meta):
                accepted.append((row_id, fixture.name))
        self.assertGreater(judged, 500)
        self.assertEqual(accepted, [])

    def test_every_string_declared_for_one_file_is_in_the_copy_it_is_declared_for(self):
        carried = {}
        for row_id, check, fixture, _meta in _refetched_in_place():
            carried[(row_id, uc.fixture_key(fixture))] = (check, fixture)
        from data_pipeline import freshness as fr
        declared = [(row["id"], name, needles) for row in fr.load_registry()["sources"]
                    for name, needles in ((row.get("fetch") or {}).get("contentCheck") or {}).get("perFixture", {}).items()]
        self.assertTrue(declared)
        for row_id, name, needles in declared:
            with self.subTest(row=row_id, fixture=name):
                self.assertIn((row_id, name), carried, "a declaration for a file this row never re-fetches")
                body = carried[(row_id, name)][1].read_bytes()
                self.assertTrue(needles)
                for needle in needles:
                    self.assertIn(needle.encode("utf-8"), body[:5_000_000])

    def test_a_file_with_none_of_the_rows_strings_and_none_of_its_own_is_kept(self):
        tmp = PROJECT_ROOT / "tests" / ".tmp"
        tmp.mkdir(exist_ok=True)
        copy, new = tmp / "undeclared_copy.html", tmp / "undeclared_new.html"
        copy.write_bytes(b"<html>" + b"y" * 600 + b"</html>")
        new.write_bytes(copy.read_bytes())
        meta = {"content_type": "text/html"}
        problems = uc.content_check(new, meta, {"contentType": "html", "mustContain": ["National Lab"]}, None, copy=copy, copy_meta=meta)
        self.assertTrue(any("declares none for this file" in p for p in problems), problems)

    def test_a_fetch_redirected_away_from_where_the_copy_was_served_is_refused(self):
        asked = "https://netl.doe.gov/node/12519"
        at_its_own_address = {"url": asked, "final_url": asked}
        self.assertIsNone(uc.redirect_problem({"url": asked, "final_url": asked}, at_its_own_address))
        self.assertIn("redirected", uc.redirect_problem({"url": asked, "final_url": "https://netl.doe.gov/"}, at_its_own_address))
        link = "https://www.govinfo.gov/link/uscode/10/9033?link-type=html"
        through_a_link = {"url": link, "final_url": "https://www.govinfo.gov/content/pkg/USCODE-2024-title10/html/a.htm"}
        newer_edition = {"url": link, "final_url": "https://www.govinfo.gov/content/pkg/USCODE-2025-title10/html/a.htm"}
        self.assertIsNone(uc.redirect_problem(newer_edition, through_a_link))
        self.assertIn("not the host", uc.redirect_problem({"url": link, "final_url": "https://example.com/a"}, through_a_link))
        tmp = PROJECT_ROOT / "tests" / ".tmp"
        tmp.mkdir(exist_ok=True)
        page = tmp / "redirected.html"
        page.write_bytes(b"<html>U.S.C.</html>")
        problems = uc.content_check(page, {"content_type": "text/html", "url": asked, "final_url": "https://netl.doe.gov/"},
                                    {"contentType": "html"}, None, copy_meta=at_its_own_address)
        self.assertEqual(len(problems), 1, problems)


class TheSignatureCensusIsNeverRefetchedTests(unittest.TestCase):
    """Its listings name which documents the records rest on. Re-fetched, they
    named newer documents nobody had committed and every signature claim fell."""

    def test_a_census_due_for_a_recheck_writes_no_listing_and_asks_for_none(self):
        from data_pipeline import freshness as fr

        registry = fr.load_registry()
        row = next(r for r in registry["sources"] if r["id"] == "federal_register_signatures")
        self.assertEqual(row["fetch"]["kind"], "new_census_by_hand")
        listings = sorted((uc.FIXTURES / "federal_register" / "signatures" / "index").glob("*.json"))
        self.assertTrue(listings)
        before = {path: path.read_bytes() for path in listings}
        block = {"sources": [{"id": "federal_register_signatures", "statusAtBuild": "recheck_due", "copy": {"date": "2026-09-21"}}]}
        # Raising writes nothing even if the rule regressed: the fetcher is the only writer.
        with mock.patch("scripts.fetch_fixture.fetch", side_effect=AssertionError("a census is not re-fetched")) as fetched:
            results = uc.fetch_due(block, registry, dry=False)
        fetched.assert_not_called()
        self.assertEqual([r["outcome"] for r in results], ["needs_a_new_census"])
        self.assertEqual({path: path.read_bytes() for path in listings}, before)


class StreakTests(unittest.TestCase):
    def test_three_consecutive_clean_scheduled_held_cycles_are_needed(self):
        self.assertEqual(uc.clean_streak([]), 0)
        clean = {"mode": "hold", "clean": True, "trigger": "schedule"}
        held = {"mode": "hold", "clean": False, "trigger": "schedule"}
        self.assertEqual(uc.clean_streak([clean, clean]), 2)
        self.assertEqual(uc.clean_streak([clean, clean, held]), 0)
        self.assertEqual(uc.clean_streak([held, clean, clean, clean]), 3)
        self.assertEqual(uc.CLEAN_CYCLES_BEFORE_PUBLISH, 3)
        self.assertEqual(uc.clean_streak([{"mode": "publish", "clean": True, "trigger": "schedule"}, clean]), 1)

    def test_the_run_must_be_consecutive_calendar_months(self):
        def rec(day, **kw):
            return dict({"mode": "hold", "clean": True, "trigger": "schedule", "startedAt": day + "T09:00:00Z"}, **kw)
        nov, dec, jan, feb = rec("2026-11-16"), rec("2026-12-16"), rec("2027-01-16"), rec("2027-02-16")
        self.assertEqual(uc.clean_streak([nov, dec, jan]), 3)
        self.assertEqual(uc.clean_streak([nov, jan, feb]), 2, "a month with no scheduled cycle breaks the run")
        self.assertEqual(uc.clean_streak([nov, rec("2026-11-17"), dec]), 2, "two records in one month count once")
        self.assertEqual(uc.clean_streak([rec("2026-12-31"), rec("2027-01-01")]), 2, "year boundary is adjacent")
        undated = {"mode": "hold", "clean": True, "trigger": "schedule"}
        self.assertEqual(uc.clean_streak([undated, nov, dec]), 3, "an undated record is judged by order alone")
        yearly = rec("2026-12-16", clean=False, held=True, designedHold=True,
                     budgetRulesTripped=["anchor_fiscal_year_changes"])
        self.assertEqual(uc.clean_streak([nov, yearly, jan]), 2, "a designed-hold month keeps the run consecutive")
        self.assertEqual(uc.clean_streak([nov, jan]), 1, "without that record Dec is simply missing")

    def test_a_cycle_held_only_by_the_yearly_rule_neither_counts_nor_breaks_the_run(self):
        clean = {"mode": "hold", "clean": True, "trigger": "schedule"}
        yearly = {"mode": "hold", "clean": False, "held": True, "trigger": "schedule", "designedHold": True,
                  "budgetRulesTripped": ["anchor_fiscal_year_changes"]}
        other = {"mode": "hold", "clean": False, "held": True, "trigger": "schedule", "designedHold": False,
                 "budgetRulesTripped": ["node_count_drops"]}
        self.assertEqual(uc.clean_streak([clean, clean, yearly, clean]), 3)
        self.assertEqual(uc.clean_streak([yearly, yearly]), 0)
        self.assertEqual(uc.clean_streak([clean, clean, other, clean]), 1, "any other held scheduled cycle still breaks it")

    def test_only_the_yearly_rule_alone_makes_a_hold_by_design(self):
        import tempfile
        from data_pipeline import changes as ch
        self.assertEqual(uc.RULE_FISCAL_YEAR_CHANGES, ch.RULE_FISCAL_YEAR_CHANGES)

        def tripped(rules):
            with tempfile.TemporaryDirectory() as tmp:
                original = uc.PROJECT_ROOT
                try:
                    out = Path(tmp) / "output"; out.mkdir()
                    (out / "change_history.json").write_text(json.dumps([{"budget": {"rules": [{"rule": r, "tripped": t} for r, t in rules]}}]), encoding="utf-8")
                    uc.PROJECT_ROOT = Path(tmp)
                    return uc.tripped_budget_rules()
                finally:
                    uc.PROJECT_ROOT = original
        self.assertEqual(tripped([("node_count_drops", False), (ch.RULE_FISCAL_YEAR_CHANGES, True)]), [ch.RULE_FISCAL_YEAR_CHANGES])
        self.assertEqual(tripped([("node_count_drops", True), (ch.RULE_FISCAL_YEAR_CHANGES, True)]), ["node_count_drops", ch.RULE_FISCAL_YEAR_CHANGES])
        self.assertEqual(tripped([]), [])
        self.assertEqual(uc.tripped_budget_rules.__doc__ is not None, True)

    def test_a_cycle_a_person_started_does_not_count_and_does_not_break_the_run(self):
        clean = {"mode": "hold", "clean": True, "trigger": "schedule"}
        for trigger in ("workflow_dispatch", "manual", None):
            record = {"mode": "hold", "clean": True}
            if trigger:
                record["trigger"] = trigger
            self.assertEqual(uc.clean_streak([record, record, record]), 0, trigger)
            self.assertEqual(uc.clean_streak([clean, record, clean]), 2, trigger)
        self.assertEqual(uc.clean_streak([clean, {"mode": "hold", "clean": False, "trigger": "workflow_dispatch"}, clean]), 2,
                         "a held manual run says nothing about the schedule")

    def test_the_run_records_what_started_it(self):
        import os
        saved = os.environ.get("GITHUB_EVENT_NAME")
        try:
            os.environ.pop("GITHUB_EVENT_NAME", None)
            self.assertEqual(uc.trigger_of_this_run(), "manual")
            os.environ["GITHUB_EVENT_NAME"] = "schedule"
            self.assertEqual(uc.trigger_of_this_run(), uc.SCHEDULED_TRIGGER)
        finally:
            if saved is None:
                os.environ.pop("GITHUB_EVENT_NAME", None)
            else:
                os.environ["GITHUB_EVENT_NAME"] = saved


class PlanTests(unittest.TestCase):
    def test_the_plan_lists_what_the_registry_says_is_due_and_writes_nothing(self):
        if not PUBLISHED.is_file():
            self.skipTest("no published graph")
        before = {p: p.stat().st_mtime for p in (uc.REPORT, uc.CYCLES) if p.exists()}
        out = io.StringIO()
        with redirect_stdout(out):
            code = uc.main(["update_cycle", "--plan"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("source(s) due", text)
        self.assertIn("derive steps: {}".format(len(uc.DERIVE_STEPS)), text)
        for p, mtime in before.items():
            self.assertEqual(p.stat().st_mtime, mtime, "the plan wrote {}".format(p))

    def test_every_derive_and_report_step_exists(self):
        for script in uc.DERIVE_STEPS + uc.REPORT_STEPS:
            self.assertTrue((PROJECT_ROOT / "scripts" / script).is_file(), script)
        derive_scripts = sorted(p.name for p in (PROJECT_ROOT / "scripts").glob("derive_*_evidence.py"))
        self.assertEqual(sorted(uc.DERIVE_STEPS), derive_scripts, "a derive script the cycle does not run")


class FetchHintTests(unittest.TestCase):
    def test_a_source_a_person_fetches_names_the_command_to_run(self):
        row = {"id": "opm_fwd_employment", "fetch": {"kind": "url_changes_each_period", "url": "https://data.opm.gov/x",
                                                     "command": "python scripts/fetch_fwd_aggregate.py"}}
        block = {"sources": [{"id": "opm_fwd_employment", "statusAtBuild": "newer_edition_expected"}]}
        registry = {"sources": [row]}
        results = uc.fetch_due(block, registry, dry=True)
        self.assertEqual(results[0]["outcome"], "needs_a_reviewed_url")
        self.assertEqual(results[0]["command"], "python scripts/fetch_fwd_aggregate.py")
        self.assertIn("python scripts/fetch_fwd_aggregate.py", results[0]["reason"])
        row["fetch"].pop("command")
        self.assertNotIn("command", uc.fetch_due(block, registry, dry=True)[0])

    def test_the_registry_row_for_federal_workforce_data_names_its_command(self):
        registry = json.loads((PROJECT_ROOT / "data" / "source_registry.json").read_text(encoding="utf-8"))
        row = next(r for r in registry["sources"] if r["id"] == "opm_fwd_employment")
        self.assertEqual(row["fetch"]["command"], "python scripts/fetch_fwd_aggregate.py")
        self.assertTrue((PROJECT_ROOT / "scripts" / "fetch_fwd_aggregate.py").is_file())


class StatementIsAskedForEveryCycleTests(unittest.TestCase):
    """The registry's lag put the next statement 20 days after its month (until
    2026-12-01; it is 15 now), past the 16th, so the scheduled run of 2026-11-16
    did not ask for October's (its report lists only FedScope and the AUSA chart
    as due). The job asks whatever the registry's status says."""

    @staticmethod
    def _plan(*entries):
        registry = {"sources": [{"id": "monthly_treasury_statement", "fetch": {"kind": "api_latest_statement"}},
                                {"id": "another_source", "fetch": {"kind": "url_changes_each_period", "url": "u"}}]}
        block = {"sources": [{"id": i, "statusAtBuild": s, "copy": {"date": "2026-09-30"}} for i, s in entries]}
        return [f["source"] for f in uc.fetch_due(block, registry, dry=True)]

    def test_a_statement_the_cadence_calls_current_is_still_asked_for(self):
        self.assertEqual(self._plan(("monthly_treasury_statement", "current")), ["monthly_treasury_statement"])

    def test_no_other_current_source_and_no_closed_record_is_asked_for(self):
        self.assertEqual(self._plan(("another_source", "current")), [])
        self.assertEqual(self._plan(("another_source", "closed_record")), [])
        self.assertEqual(self._plan(("monthly_treasury_statement", "closed_record")), [])
        self.assertEqual(self._plan(("another_source", "overdue")), ["another_source"])

    def test_the_api_answering_with_the_copy_in_use_fetches_nothing(self):
        from unittest import mock
        entry = {"id": "monthly_treasury_statement", "copy": {"date": "2026-10-31"}}
        with mock.patch("data_pipeline.crawler.treasury_outlays.fetch_latest_record_date", return_value="2026-10-31"), \
                mock.patch("data_pipeline.crawler.treasury_outlays.fetch_rows_for_record_date",
                           side_effect=AssertionError("no rows are requested")):
            self.assertEqual(uc.fetch_statement(entry, dry=False)["outcome"], "nothing_newer")


class WorkflowTests(unittest.TestCase):
    def test_the_workflow_runs_the_job_in_hold_mode_and_never_pushes_to_main(self):
        self.assertTrue(WORKFLOW.is_file())
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("python scripts/update_cycle.py --hold", text)
        self.assertNotIn("python scripts/update_cycle.py --publish", text)
        self.assertIn("cron:", text)
        self.assertIn("workflow_dispatch", text)
        self.assertIn('git push -u origin "$BRANCH"', text)
        self.assertNotIn("push origin main", text)
        self.assertNotIn("push -f", text)
        # the pull request is opened by the guard script, which keeps an issue open where that is refused
        self.assertIn('bash scripts/update_cycle_guard.sh announce', text)
        self.assertIn("gh pr create", GUARD.read_text(encoding="utf-8"))
        self.assertIn("update_cycle_report.json", text)
        try:
            import yaml  # noqa: F401
        except ImportError:
            return
        import yaml
        parsed = yaml.safe_load(text)
        # `issues: write` is there for one reason, the issue that says a pull request could not be opened
        self.assertEqual(parsed["permissions"], {"contents": "write", "pull-requests": "write", "issues": "write"})
        self.assertIn("schedule", parsed[True] if True in parsed else parsed["on"])

    def test_the_workflow_stages_every_published_file_the_cycle_can_rewrite(self):
        """A file left out of the commit keeps last cycle's copy beside the new
        graph: nodes.csv was left out, and the gate holds the two together."""
        text = WORKFLOW.read_text(encoding="utf-8")
        staged = next(line for line in text.splitlines() if line.strip().startswith("git add -A ")).split()
        published = sorted(p.relative_to(PROJECT_ROOT).as_posix() for p in (PROJECT_ROOT / "output").iterdir()
                           if p.suffix in (".json", ".csv"))
        if not (shutil.which("git") and (PROJECT_ROOT / ".git").exists()):
            _missing_tool("needs git and a checkout of the repository to list the tracked files", _running_in_ci())
        tracked = subprocess.run(["git", "-C", str(PROJECT_ROOT), "ls-files", "--", "output"], check=True,
                                 capture_output=True, text=True, encoding="utf-8").stdout.split()
        self.assertEqual([name for name in published if name in tracked and name not in staged], [])


class ReportCarriesNoMachinePathTests(unittest.TestCase):
    def test_a_recorded_command_and_its_output_name_no_interpreter_or_checkout_path(self):
        """output/update_cycle_report.json is committed and served."""
        step = uc.run([uc.PYTHON, "-c", f"print(r'{PROJECT_ROOT / 'output' / 'graph.json'}')"])
        self.assertEqual(step["exit"], 0)
        self.assertTrue(step["command"].startswith("python "), step["command"])
        for text in (step["command"], step["tail"]):
            self.assertNotIn(str(PROJECT_ROOT), text)
            self.assertNotIn(str(Path.home()), text)
        self.assertIn("graph.json", step["tail"])

    def test_a_path_printed_with_doubled_separators_is_scrubbed(self):
        """`repr()` of a path, which is how an exception names the file."""
        path = Path.home() / "checkout" / "graph.json"
        step = uc.run([uc.PYTHON, "-c", f"print(repr({str(path)!r})); raise FileNotFoundError(2, 'missing', {str(path)!r})"])
        self.assertNotEqual(step["exit"], 0)
        self.assertNotIn(Path.home().name, step["tail"])
        self.assertIn("graph.json", step["tail"])

    def test_a_path_the_tail_would_cut_in_two_is_scrubbed_first(self):
        path = str(Path.home() / "checkout" / "graph.json")
        home = str(Path.home())
        # The cut falls exactly before the home directory's own name.
        cut_at = len(home) - len(Path.home().name)
        padding = 1500 + cut_at - len(path) - 1
        step = uc.run([uc.PYTHON, "-c", f"print('A' * 10 + {path!r} + 'B' * {padding})"])
        self.assertEqual(step["exit"], 0)
        self.assertNotIn(Path.home().name, step["tail"])

    def test_the_written_report_scrubs_every_string_a_fetch_reason_included(self):
        path = Path.home() / "checkout" / "fixture.html"
        reason = f"PermissionError: [Errno 13] Permission denied: {str(path)!r}"
        written = uc.published_json({"fetches": [{"reason": reason}], "reasons": [str(path)], "clean": False, "count": 3})
        parsed = json.loads(written)
        self.assertEqual((parsed["clean"], parsed["count"]), (False, 3))
        self.assertNotIn(Path.home().name, written.decode("utf-8"))
        self.assertTrue(parsed["fetches"][0]["reason"].startswith("PermissionError: [Errno 13] Permission denied: '~"))
        source = Path(uc.__file__).read_text(encoding="utf-8")
        self.assertIn("args.report.write_bytes(published_json(report))", source)
        self.assertIn("CYCLES.write_bytes(published_json(cycles))", source)

    def test_only_the_whole_path_is_replaced(self):
        home = str(Path.home())
        self.assertEqual(uc.portable(home + "abel"), home + "abel", "a longer name is another directory")
        self.assertEqual(uc.portable(home.replace("\\", "/") + "/x"), "~/x")
        self.assertEqual(uc.portable(str(PROJECT_ROOT) + os.sep + "output"), "output")
        self.assertEqual(uc.portable(str(PROJECT_ROOT)), ".")
        from data_pipeline import portable_paths
        self.assertIsNone(portable_paths._pattern("/"), "a bare root would match every path")
        self.assertIsNone(portable_paths._pattern("C:\\"))

    def test_a_windows_relative_path_is_written_with_forward_slashes(self):
        sep = chr(92)  # what Windows tools print between the parts of a path
        step = {"command": f"python scripts{sep}derive_x.py", "tail": f"wrote output{sep}nodes.csv and docs{sep}A.md"}
        repeated = {"reason": f"data{sep}{sep}x{sep}{sep}y.json", "plain": f"a line{sep}nbreak and data_pipeline{sep}z.py"}
        written = json.loads(uc.published_json({"step": step, "repeated": repeated}).decode("utf-8"))
        self.assertEqual(written["step"], {"command": "python scripts/derive_x.py", "tail": "wrote output/nodes.csv and docs/A.md"})
        self.assertEqual(written["repeated"]["reason"], "data/x/y.json")
        self.assertEqual(written["repeated"]["plain"], f"a line{sep}nbreak and data_pipeline/z.py")


class RebuildInputTests(unittest.TestCase):
    def test_a_cycle_that_fetched_nothing_still_rebuilds_from_the_newest_committed_statement(self):
        newest = uc.newest_committed_statement()
        self.assertIsNotNone(newest)
        self.assertRegex(newest.name, r"^mts_table5_\d{4}-\d{2}-\d{2}\.json$")
        import re
        dated = sorted(p.name for p in uc.FIXTURES.glob("mts_table5_*.json") if re.fullmatch(r"mts_table5_\d{4}-\d{2}-\d{2}\.json", p.name))
        self.assertEqual(newest.name, dated[-1])
        source = Path(uc.__file__).read_text(encoding="utf-8")
        self.assertIn("rebuild_from = new_statement or newest_committed_statement()", source)

    def test_the_schedule_fires_after_the_statements_latest_possible_publication_and_retries(self):
        import re
        text = (PROJECT_ROOT / ".github" / "workflows" / "update_cycle.yml").read_text(encoding="utf-8")
        match = re.search(r'cron:\s*"(\d+) (\d+) (\d+)(?:-(\d+))? \* \*"', text)
        self.assertIsNotNone(match)
        first, last = int(match.group(3)), int(match.group(4) or match.group(3))
        # The statement appears on the 8th business day: never later than the 14th.
        self.assertGreaterEqual(first, 15)
        self.assertLessEqual(last, 28, "every month has the day")
        self.assertGreater(last, first, "the later days retry a late or skipped event (the 2026-11-16 event was created ten hours after its cron time)")
        registry = json.loads((PROJECT_ROOT / "data" / "source_registry.json").read_text(encoding="utf-8"))
        row = next(r for r in registry["sources"] if r["id"] == "monthly_treasury_statement")
        # `expectedBy` is the period end plus the lag: always on or before the 15th, so the first firing finds it due
        self.assertLessEqual(row["cadence"]["lagDays"], 15)
        # the date `overdueAfter` falls on in the next month is (lag + margin) days past a month end of up to 31 days
        self.assertGreater(row["cadence"]["lagDays"] + row["cadence"]["overdueMarginDays"] - 31, last,
                           "a statement the retries will still fetch is never called overdue first")

    def test_a_scheduled_retry_in_a_month_that_already_has_its_cycle_does_nothing(self):
        import os
        from unittest import mock
        cycles = [{"startedAt": "2026-12-16T09:19:00Z", "trigger": "schedule", "mode": "hold", "clean": True},
                  {"startedAt": "2026-12-20T10:00:00Z", "trigger": "workflow_dispatch", "mode": "hold", "clean": True}]
        self.assertEqual(uc.scheduled_cycle_of_month(cycles, "2026-12")["startedAt"], "2026-12-16T09:19:00Z")
        # a person's dispatch is not the schedule's cycle: ask about the month that holds ONLY the dispatch (the month asked about
        # in an earlier version held no record at all, so the question could not tell the trigger filter from its absence), and
        # keep the month that holds the scheduled record first as the positive control
        dispatch_only = [{"startedAt": "2027-01-20T10:00:00Z", "trigger": "workflow_dispatch", "mode": "hold", "clean": True}]
        self.assertIsNone(uc.scheduled_cycle_of_month(dispatch_only, "2027-01"), "a person's dispatch is not the schedule's cycle")
        self.assertIsNone(uc.scheduled_cycle_of_month(cycles[1:], "2026-12"), "a lone dispatch in the same month as another record's schedule")
        self.assertEqual(uc.scheduled_cycle_of_month(list(reversed(cycles)), "2026-12")["startedAt"], "2026-12-16T09:19:00Z",
                         "a dispatch recorded first does not stand in for the scheduled cycle")
        self.assertEqual(uc.cycle_month({"startedAt": "2026-12-16T09:19:00Z"}), "2026-12")
        self.assertIsNone(uc.cycle_month({"startedAt": "garbage"}))
        with mock.patch.object(uc, "load_cycles", return_value=cycles[:1]), mock.patch.object(uc, "now_iso", return_value="2026-12-17T09:20:00Z"), \
                mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "schedule"}), mock.patch.object(uc, "run") as ran, \
                mock.patch.object(uc, "fetch_due") as fetched:
            code = uc.main(["update_cycle.py", "--hold"])
        self.assertEqual(code, 0)
        ran.assert_not_called(); fetched.assert_not_called()

    def test_the_months_branch_is_named_once_by_the_guard_and_every_later_step_uses_that_name(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        script = GUARD.read_text(encoding="utf-8")
        self.assertIn("update/scheduled-%s", script)
        self.assertIn('git ls-remote --exit-code --heads origin "refs/heads/$branch"', script)
        # the workflow no longer spells a branch name of its own: the push step takes the guard's
        self.assertNotIn("update/scheduled-", "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#")))
        self.assertIn("BRANCH: ${{ steps.guard.outputs.branch }}", text)

    def test_the_old_skip_on_the_branch_alone_is_gone(self):
        """A firing that saw the branch used to stop whether or not anybody had been told about it."""
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn("skip=true", text)
        self.assertNotIn("outputs.skip", text)
        self.assertNotIn("git ls-remote", text, "the decision lives in the script, where the tests run it")

    def test_a_held_cycle_still_records_its_exit_code(self):
        # The step runs under `bash -e` with pipefail: a cycle returning 3 ended
        # it before `exit=` was written, and the pull request's "Exit code of the
        # cycle" was blank. Failing the run on a pull request that cannot be
        # opened is a separate matter, decided against in CURATION.md 30.5.
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("| tee cycle.log || code=$?\n", text)
        self.assertIn('echo "exit=$code" >> "$GITHUB_OUTPUT"\n          exit "$code"\n', text)
        self.assertNotIn("PIPESTATUS", text)


# ---------------------------------------------------------------------------
# The month guard and the announcement of a branch no pull request names.
#
# The workflow's decision lives in scripts/update_cycle_guard.sh so that it can be run here: against a
# local bare repository acting as `origin` (the month's branch present or absent), with `gh` replaced by
# a stub on PATH whose state is a directory of files. Nothing here reaches GitHub, so what GitHub
# does with the real `gh` (the flags, the jq programs, the refusal text) is not exercised by these tests.
# ---------------------------------------------------------------------------

MONTH = "2026-12"
BRANCH = "update/scheduled-" + MONTH
VERDICT = "CLEAN, held by mode: 1 of 3 clean scheduled held cycles once this one is recorded"
SUBJECT = "Update cycle 2026-12-16: " + VERDICT

# The stub keeps its state in $STUB_GH_STATE: `prs` (one line per pull request: number head state same|cross),
# issues/<n>.{state,title,body,labels,comments}, `calls.log` (every invocation), `fail.<name>` (a command
# that is to be refused; its content, if any, is the refusal text it prints) and `next` (the next number). It
# stands for gh's own filtering by --head, --state and --label, and for the one jq feature the guard's issue
# query uses (contains("...")). `labels` lists the labels that exist; once `label_must_exist` is present a
# `--label` of a label not in it is refused, as GitHub refuses a label that was never created.
GH_STUB = r"""#!/usr/bin/env bash
S="${STUB_GH_STATE:?}"
printf '%s\n' "$*" >> "$S/calls.log"
cmd="$1 $2"
shift 2
head=""; state=""; label=""; title=""; bodyfile=""; body=""; jq=""; num=""
while [ $# -gt 0 ]; do
  case "$1" in
    --head) head="$2"; shift 2 ;;
    --state) state="$2"; shift 2 ;;
    --label) label="$2"; shift 2 ;;
    --title) title="$2"; shift 2 ;;
    --body-file) bodyfile="$2"; shift 2 ;;
    --body) body="$2"; shift 2 ;;
    --jq) jq="$2"; shift 2 ;;
    --base|--limit|--json|--color|--description) shift 2 ;;
    --*) shift ;;
    *) num="$1"; shift ;;
  esac
done
next_number() { n="$(cat "$S/next" 2>/dev/null || echo 100)"; echo $((n + 1)) > "$S/next"; echo "$n"; }
case "$cmd" in
  "label create")
    if [ -e "$S/fail.label_create" ]; then echo "label already exists" >&2; exit 1; fi
    printf '%s\n' "$num" >> "$S/labels"
    exit 0 ;;
  "pr list")
    if [ -e "$S/fail.pr_list" ]; then echo "HTTP 502: Bad Gateway" >&2; exit 1; fi
    [ -f "$S/prs" ] || exit 0
    [ -n "$state" ] || state=open
    while read -r n h st cross; do
      [ "$h" = "$head" ] || continue
      if [ "$state" != all ] && [ "$st" != "$state" ]; then continue; fi
      case "$jq" in *isCrossRepository*) if [ "$cross" = cross ]; then continue; fi ;; esac
      echo "$n"; exit 0
    done < "$S/prs"
    exit 0 ;;
  "pr create")
    if [ -e "$S/fail.pr_create" ]; then
      if [ -s "$S/fail.pr_create" ]; then cat "$S/fail.pr_create" >&2
      else echo "GraphQL: GitHub Actions is not permitted to create or approve pull requests (createPullRequest)" >&2; fi
      exit 1
    fi
    if [ -n "$label" ] && [ -e "$S/fail.pr_create_label" ]; then echo "could not add label: 'update-cycle' not found" >&2; exit 1; fi
    if [ -n "$label" ] && [ -e "$S/label_must_exist" ] && ! grep -qx -- "$label" "$S/labels" 2> /dev/null; then
      echo "could not add label: '$label' not found" >&2; exit 1
    fi
    n="$(next_number)"
    printf '%s %s open same\n' "$n" "$head" >> "$S/prs"
    mkdir -p "$S/prs.d"; cp "$bodyfile" "$S/prs.d/$n.body"; printf '%s' "$title" > "$S/prs.d/$n.title"
    echo "https://github.com/example/repo/pull/$n"; exit 0 ;;
  "issue list")
    if [ -e "$S/fail.issue_list" ]; then echo "HTTP 502: Bad Gateway" >&2; exit 1; fi
    marker="$(printf '%s' "$jq" | sed -n 's|.*contains("\(.*\)")).*|\1|p')"
    if [ -z "$marker" ]; then echo "stub gh: no marker in the jq program: $jq" >&2; exit 98; fi
    for f in "$S"/issues/*.state; do
      [ -e "$f" ] || continue
      id="$(basename "$f" .state)"
      [ "$(cat "$f")" = "open" ] || continue
      if [ -n "$label" ] && ! grep -qx -- "$label" "$S/issues/$id.labels" 2> /dev/null; then continue; fi
      grep -qF -- "$marker" "$S/issues/$id.body" || continue
      echo "$id"; exit 0
    done
    exit 0 ;;
  "issue create")
    if [ -e "$S/fail.issue_create" ]; then echo "HTTP 403: Resource not accessible by integration" >&2; exit 1; fi
    if [ -n "$label" ] && [ -e "$S/fail.issue_create_label" ]; then echo "could not add label: 'update-cycle' not found" >&2; exit 1; fi
    if [ -n "$label" ] && [ -e "$S/label_must_exist" ] && ! grep -qx -- "$label" "$S/labels" 2> /dev/null; then
      echo "could not add label: '$label' not found" >&2; exit 1
    fi
    n="$(next_number)"; mkdir -p "$S/issues"
    cp "$bodyfile" "$S/issues/$n.body"; printf '%s' "$title" > "$S/issues/$n.title"; echo open > "$S/issues/$n.state"
    if [ -n "$label" ]; then printf '%s\n' "$label" > "$S/issues/$n.labels"; fi
    echo "https://github.com/example/repo/issues/$n"; exit 0 ;;
  "issue edit")
    if [ ! -f "$S/issues/$num.state" ]; then echo "no issue $num" >&2; exit 1; fi
    cp "$bodyfile" "$S/issues/$num.body"; printf '%s' "$title" > "$S/issues/$num.title"; exit 0 ;;
  "issue comment")
    printf '%s\n' "$body" >> "$S/issues/$num.comments"; exit 0 ;;
  *) echo "stub gh: unexpected command: $cmd" >&2; exit 99 ;;
esac
"""


def _find_bash():
    """A bash that can run the guard here, or None. On Windows a bare `bash` can be the WSL launcher, so Git's own is tried first."""
    candidates = []
    git = shutil.which("git")
    if os.name == "nt" and git:
        root = Path(git).resolve().parent.parent
        candidates += [root / "bin" / "bash.exe", root / "usr" / "bin" / "bash.exe"]
    found = shutil.which("bash")
    if found:
        candidates.append(Path(found))
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            probe = subprocess.run([str(candidate), "-c", "git --version && echo ready"], capture_output=True, text=True,
                                   encoding="utf-8", timeout=60)
        except (OSError, subprocess.SubprocessError):
            continue
        if probe.returncode == 0 and probe.stdout.strip().endswith("ready"):
            return str(candidate)
    return None


def _running_in_ci(environ=None) -> bool:
    """GitHub (like most CI systems) sets CI=true; unset, empty, 0 and false all mean a person's machine."""
    value = (os.environ if environ is None else environ).get("CI", "")
    return value.strip().lower() not in ("", "0", "false")


def _missing_tool(reason: str, in_ci: bool) -> None:
    """A tool the tests need is not here: skip on a person's machine, FAIL where CI is set. A suite that skips
    silently on the machine that guards the repository stops checking and nobody is told."""
    if in_ci:
        raise AssertionError(f"{reason}; CI is set, so a missing tool is a failure here and not a skip")
    raise unittest.SkipTest(reason)


def requires_tools(available: bool, reason: str):
    """A class decorator: the class runs where the tools are there; where they are not it is skipped, or, with CI
    set (checked when the class is set up), it fails."""
    if available:
        return lambda cls: cls

    def decorate(cls):
        def setUpClass(klass):
            _missing_tool(reason, _running_in_ci())

        cls.setUpClass = classmethod(setUpClass)
        return cls

    return decorate


BASH = _find_bash()
NEEDS_BASH = requires_tools(bool(BASH and shutil.which("git")), "needs bash and git to run scripts/update_cycle_guard.sh")


def _posix(path: Path) -> str:
    return path.resolve().as_posix()


class _World:
    """The runner's checkout (a clone on main) of a local bare `origin`, a `gh` stub on PATH, and the files GitHub would give the step."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.origin = root / "origin.git"
        self.work = root / "work"
        self.state = root / "gh-state"
        self.bin = root / "bin"
        self.out = root / "github_output.txt"
        self.summary = root / "step_summary.md"
        for directory in (self.state, self.bin):
            directory.mkdir()
        (self.bin / "gh").write_bytes(GH_STUB.encode("utf-8"))
        os.chmod(self.bin / "gh", 0o755)
        self.git("init", "-q", "--bare", "-b", "main", _posix(self.origin), cwd=root)
        self.git("init", "-q", "-b", "main", _posix(self.work), cwd=root)
        self.git("remote", "add", "origin", _posix(self.origin))
        (self.work / "README.md").write_bytes(b"the checkout of main\n")
        self.git("add", "README.md")
        self.git("commit", "-q", "-m", "main")
        self.git("push", "-q", "origin", "main")

    def git(self, *args: str, cwd: Path | None = None) -> str:
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_TERMINAL_PROMPT": "0"}
        done = subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=str(cwd or self.work), env=env, capture_output=True,
                              text=True, encoding="utf-8", timeout=120)
        if done.returncode != 0:
            raise AssertionError(f"git {' '.join(args)}: {done.stderr}")
        return done.stdout

    # --- what is on the remote and on GitHub -------------------------------------------------------------
    def push_branch(self, branch: str = BRANCH, subject: str = SUBJECT) -> None:
        """What the first firing's push step leaves: the branch on origin, and nothing of it in this checkout."""
        self.git("checkout", "-q", "-b", branch)
        (self.work / "cycle.txt").write_bytes(branch.encode("utf-8"))
        self.git("add", "cycle.txt")
        self.git("commit", "-q", "-m", subject)
        self.git("push", "-q", "origin", branch)
        self.git("checkout", "-q", "main")
        self.git("branch", "-q", "-D", branch)
        self.git("update-ref", "-d", "refs/remotes/origin/" + branch)

    def add_pull_request(self, number: int, head: str = BRANCH, state: str = "open", cross: bool = False) -> None:
        with open(self.state / "prs", "a", encoding="utf-8", newline="") as handle:
            handle.write(f"{number} {head} {state} {'cross' if cross else 'same'}\n")

    def add_issue(self, number: int, branch: str = BRANCH, state: str = "open", labels: str = "update-cycle") -> None:
        directory = self.state / "issues"
        directory.mkdir(exist_ok=True)
        (directory / f"{number}.body").write_bytes(f"<!-- update-cycle-branch: {branch} -->\nan earlier announcement\n".encode("utf-8"))
        (directory / f"{number}.title").write_bytes(b"an earlier announcement")
        (directory / f"{number}.state").write_bytes((state + "\n").encode("utf-8"))
        (directory / f"{number}.labels").write_bytes((labels + "\n").encode("utf-8"))

    def close_issue(self, number: int) -> None:
        (self.state / "issues" / f"{number}.state").write_bytes(b"closed\n")

    def set_pull_request_state(self, number: int, state: str) -> None:
        """What a person does on GitHub: close a pull request, or merge it."""
        lines = []
        for line in self.pull_requests():
            fields = line.split()
            if fields[0] == str(number):
                fields[2] = state
            lines.append(" ".join(fields))
        (self.state / "prs").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))

    def delete_remote_branch(self, branch: str = BRANCH) -> None:
        """What a person does when they close a pull request and delete its branch."""
        self.git("push", "-q", "origin", "--delete", branch)

    def require_labels_to_exist(self) -> None:
        """From now on the stub refuses `--label X` unless `gh label create X` has been called."""
        (self.state / "label_must_exist").write_bytes(b"")

    def refuse(self, name: str, message: str = "") -> None:
        """The stub refuses this command; with a message, that is the text it prints (else its own default)."""
        (self.state / f"fail.{name}").write_bytes(message.encode("utf-8"))

    def allow(self, name: str) -> None:
        (self.state / f"fail.{name}").unlink()

    # --- what the stub recorded ---------------------------------------------------------------------------
    def calls(self) -> list[str]:
        path = self.state / "calls.log"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def calls_of(self, prefix: str) -> list[str]:
        return [c for c in self.calls() if c.startswith(prefix)]

    def issues(self) -> dict[str, dict[str, str]]:
        found: dict[str, dict[str, str]] = {}
        for state_file in sorted((self.state / "issues").glob("*.state")) if (self.state / "issues").is_dir() else []:
            number = state_file.stem
            read = lambda suffix: (self.state / "issues" / f"{number}.{suffix}").read_text(encoding="utf-8") if (self.state / "issues" / f"{number}.{suffix}").exists() else ""
            found[number] = {"state": read("state").strip(), "title": read("title"), "body": read("body"), "labels": read("labels").split(),
                             "comments": read("comments")}
        return found

    def open_issues(self) -> dict[str, dict[str, str]]:
        return {n: i for n, i in self.issues().items() if i["state"] == "open"}

    def pull_requests(self) -> list[str]:
        path = self.state / "prs"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def outputs(self) -> dict[str, str]:
        if not self.out.exists():
            return {}
        return dict(line.split("=", 1) for line in self.out.read_text(encoding="utf-8").splitlines() if "=" in line)

    def summary_text(self) -> str:
        return self.summary.read_text(encoding="utf-8") if self.summary.exists() else ""

    # --- running the script -------------------------------------------------------------------------------
    def run(self, *args: str, event: str = "schedule", month: str = MONTH, **extra: str):
        # (Windows spells the key `Path`: a second `PATH` beside it would leave it undefined which one the child sees.)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("GITHUB_") and k.upper() not in ("PATH", "BRANCH", "BODY_FILE", "CYCLE_EXIT", "UPDATE_CYCLE_MONTH", "GH_TOKEN", "GH_REPO")}
        env.update({
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "STUB_GH_STATE": _posix(self.state), "GH_TOKEN": "not-a-token", "GITHUB_REPOSITORY": "example/repo",
            "GITHUB_OUTPUT": _posix(self.out), "GITHUB_STEP_SUMMARY": _posix(self.summary), "GITHUB_EVENT_NAME": event,
            "GITHUB_RUN_ID": "4242", "UPDATE_CYCLE_MONTH": month, "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "TMPDIR": _posix(self.root),
        })
        env.update(extra)
        for key in [k for k, v in env.items() if v is None]:
            del env[key]
        return subprocess.run([BASH, _posix(GUARD), *args], cwd=str(self.work), env=env, capture_output=True, text=True, encoding="utf-8",
                              timeout=180)

    def decide(self, **kwargs):
        return self.run("decide", **kwargs)

    # --- the workflow's own push step, run as the runner would run it --------------------------------------
    OUTPUT_FILES = ("graph.json", "graph.min.json", "nodes.csv", "expanded_nodes.json", "expanded_edges.json", "candidate_nodes.json",
                    "change_history.json", "update_cycle_report.json", "pipeline_stats.json")

    def seed_what_the_push_step_stages(self) -> None:
        """Every path the step's `git add -A` lists exists in main (git refuses the whole command for one that does not)."""
        for rel in ("tests/fixtures/a.json", "data/a.json", "data/audit/a.json", "docs/a.md", *("output/" + n for n in self.OUTPUT_FILES)):
            path = self.work / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"{}\n")
        (self.work / "scripts").mkdir(exist_ok=True)
        (self.work / "scripts" / "update_cycle_guard.sh").write_bytes(GUARD.read_bytes())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "the published files")
        self.git("push", "-q", "origin", "main")

    def the_cycle_left(self, *, changed: bool, verdict: str = VERDICT) -> None:
        """What the cycle leaves in the checkout: a rewritten graph and its report."""
        if changed:
            (self.work / "output" / "graph.json").write_bytes(b'{"rebuilt": true}\n')
        report = {"verdict": verdict, "due": [{"id": "monthly_treasury_statement"}], "fetches": [], "steps": [{"name": "gate", "exit": 0}],
                  "reasons": [], "reviewQueueOpen": 0}
        (self.work / "output" / "update_cycle_report.json").write_bytes((json.dumps(report) + "\n").encode("utf-8"))

    # What the harness stands in for in the push step's `env:` (each is a `${{ ... }}` expression in the workflow);
    # every other key of that block is a literal and is read from the workflow itself, never written here.
    PUSH_STEP_EXPRESSION_ENV = ("GH_TOKEN", "BRANCH", "CYCLE_EXIT")

    def run_push_step(self, block: str, cycle_exit: str, branch: str = BRANCH):
        (self.bin / "python").write_bytes(f'#!/usr/bin/env bash\nexec "{Path(sys.executable).as_posix()}" "$@"\n'.encode("utf-8"))
        os.chmod(self.bin / "python", 0o755)
        script = self.root / "step.sh"
        script.write_bytes(block.encode("utf-8"))
        step_env = _step_env(_step(WORKFLOW.read_text(encoding="utf-8"), "git push -u origin"))
        expressions = sorted(k for k, v in step_env.items() if "${{" in v)
        assert expressions == sorted(self.PUSH_STEP_EXPRESSION_ENV), f"the push step's env has expressions the harness does not supply: {expressions}"
        literals = {k: v for k, v in step_env.items() if "${{" not in v}
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("GITHUB_") and k.upper() not in ("PATH", "BRANCH", "BODY_FILE", "CYCLE_EXIT", "UPDATE_CYCLE_MONTH", "GH_TOKEN", "GH_REPO")}
        env.update({"PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""), "STUB_GH_STATE": _posix(self.state),
                    "GITHUB_REPOSITORY": "example/repo", "GITHUB_STEP_SUMMARY": _posix(self.summary), "GIT_TERMINAL_PROMPT": "0", "PYTHONUTF8": "1",
                    # git's own refusals are read below; a localised git would print them in another language
                    "LC_ALL": "C", "LANG": "C", "LANGUAGE": "C", "TMPDIR": _posix(self.root)})
        env.update(literals)
        env.update({"GH_TOKEN": "not-a-token", "BRANCH": branch, "CYCLE_EXIT": cycle_exit})
        # A `run:` with no `shell:` is run by the runner as `/usr/bin/bash -e {0}` (the log of run 43941153197 prints
        # exactly that); it is `bash --noprofile --norc -eo pipefail {0}` only where `shell: bash` is written.
        return subprocess.run([BASH, "-e", _posix(script)], cwd=str(self.work), env=env, capture_output=True,
                              text=True, encoding="utf-8", timeout=300)

    def remote_has(self, branch: str = BRANCH) -> bool:
        return bool(self.git("ls-remote", "origin", "refs/heads/" + branch).strip())

    def announce(self, branch: str = BRANCH, **kwargs):
        return self.run("announce", BRANCH=branch, **kwargs)


class _GuardCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.world = _World(Path(self._tmp.name))


@NEEDS_BASH
class MonthGuardDecisionTests(_GuardCase):
    """The decision table: what a firing does, given what is on the remote and on GitHub. Each row is executed."""

    def assertDecision(self, expected: str, **kwargs):
        done = self.world.decide(**kwargs)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.world.outputs().get("action"), expected, done.stdout)
        return done

    def test_no_branch_and_no_pull_request_this_month_runs_the_cycle(self):
        self.assertDecision("run")
        self.assertEqual(self.world.outputs()["branch"], BRANCH)
        # a pull request of the month's branch settles the month even where the branch is gone, so that is asked first,
        # and nothing else is: no issue is listed and nothing is created
        self.assertEqual(len(self.world.calls_of("pr list")), 1)
        self.assertEqual(self.world.calls_of("issue list") + self.world.calls_of("pr create") + self.world.calls_of("issue create"), [])
        self.assertEqual(len(self.world.calls()), 1)

    def test_another_months_branch_or_a_longer_name_is_not_this_months(self):
        self.world.push_branch("update/scheduled-2026-11")
        self.world.push_branch("update/scheduled-2026-12-extra")
        self.world.push_branch("other/" + BRANCH)
        self.assertDecision("run")

    def test_a_branch_and_an_open_pull_request_skip(self):
        self.world.push_branch()
        self.world.add_pull_request(7)
        done = self.assertDecision("skip")
        self.assertIn("pull request #7", done.stdout)
        self.assertEqual(self.world.issues(), {}, "nothing is created when somebody has already been told")
        self.assertEqual(self.world.calls_of("issue list"), [], "the pull request settles it before the issues are asked about")
        self.assertIn("nothing to do", self.world.summary_text())

    def test_a_merged_or_closed_pull_request_still_skips(self):
        """A person who closed the pull request decided; a firing of the same month must not reopen it."""
        for state in ("merged", "closed"):
            with self.subTest(state=state):
                world = _World(Path(tempfile.mkdtemp(dir=str(self.world.root))))
                world.push_branch()
                world.add_pull_request(8, state=state)
                done = world.decide()
                self.assertEqual((done.returncode, world.outputs().get("action")), (0, "skip"), done.stdout)

    def test_a_pull_request_from_a_fork_with_the_same_branch_name_is_not_this_months(self):
        self.world.push_branch()
        self.world.add_pull_request(9, cross=True)
        self.assertDecision("notify")

    def test_a_closed_pull_request_whose_branch_was_deleted_still_skips(self):
        """A person closed the month's pull request and deleted its branch: they have been told and decided. The old
        order asked the remote first, found no branch and ran the whole cycle again; announce then found the closed
        pull request and said nothing, which left a green run, an orphan branch and nobody told."""
        self.world.add_pull_request(7, state="closed")
        done = self.assertDecision("skip")
        self.assertIn("pull request #7", done.stdout)
        self.assertIn("any state", done.stdout)
        self.assertIn("manual dispatch", done.stdout, "the way to a re-run is named")
        self.assertFalse(self.world.remote_has(), "the branch really is gone")
        self.assertIn("nothing to do", self.world.summary_text())
        self.assertEqual(self.world.calls_of("issue list") + self.world.calls_of("pr create") + self.world.calls_of("issue create"), [])

    def test_a_merged_pull_request_whose_branch_was_deleted_still_skips(self):
        """GitHub's own 'merge and delete the branch': the month is done, and the retries of the 17th and 18th do nothing."""
        self.world.add_pull_request(8, state="merged")
        self.assertDecision("skip")
        self.assertFalse(self.world.remote_has())

    def test_an_open_pull_request_without_its_branch_skips_too(self):
        """Whatever its state, a pull request of the month's branch means somebody has been told."""
        self.world.add_pull_request(5, state="open")
        self.assertDecision("skip")

    def test_a_pull_request_from_a_fork_with_the_same_branch_name_and_no_branch_here_does_not_stop_the_cycle(self):
        self.world.add_pull_request(9, cross=True, state="closed")
        done = self.assertDecision("run")
        self.assertNotIn("pull request #9", done.stdout)

    def test_a_pull_request_of_another_months_branch_and_no_branch_here_runs(self):
        self.world.add_pull_request(10, head="update/scheduled-2026-11", state="closed")
        self.assertDecision("run")

    def test_a_closed_pull_request_decides_before_the_remote_or_the_issues_are_asked(self):
        self.world.add_pull_request(7, state="closed")
        self.world.add_issue(31)
        self.world.git("remote", "set-url", "origin", _posix(self.world.root / "no-such-origin.git"))
        self.assertDecision("skip")
        self.assertEqual(self.world.calls_of("issue list"), [])

    def test_an_open_issue_without_its_branch_or_a_pull_request_runs_the_cycle(self):
        """No pull request and no branch: the cycle's result was never pushed (or was thrown away), whatever an old issue says."""
        self.world.add_issue(31)
        self.assertDecision("run")

    def test_a_pull_request_of_another_branch_is_not_this_months(self):
        self.world.push_branch()
        self.world.add_pull_request(10, head="update/scheduled-2026-11")
        self.assertDecision("notify")

    def test_a_branch_and_an_open_issue_skip(self):
        self.world.push_branch()
        self.world.add_issue(31)
        done = self.assertDecision("skip")
        self.assertIn("open issue #31", done.stdout)
        self.assertEqual(self.world.pull_requests(), [])

    def test_an_issue_of_another_month_or_a_closed_one_or_one_without_the_label_does_not_skip(self):
        self.world.push_branch()
        self.world.add_issue(32, branch="update/scheduled-2026-11")
        self.world.add_issue(33, state="closed")
        self.world.add_issue(34, labels="bug")
        self.assertDecision("notify")

    def test_a_branch_with_neither_is_announced_and_the_cycle_is_not_run_again(self):
        self.world.push_branch()
        done = self.assertDecision("notify")
        self.assertIn("never announced", done.stdout)
        self.assertEqual(self.world.outputs()["branch"], BRANCH)
        self.assertIn("not run again", self.world.summary_text())
        self.assertEqual(self.world.calls_of("pr create") + self.world.calls_of("issue create"), [], "deciding creates nothing")

    def test_what_is_asked_of_github_names_this_months_branch(self):
        self.world.push_branch()
        self.world.decide()
        pr_query = self.world.calls_of("pr list")[0]
        self.assertIn("--head " + BRANCH + " ", pr_query)
        self.assertIn("--state all", pr_query)
        issue_query = self.world.calls_of("issue list")[0]
        self.assertIn("--label update-cycle --state open", issue_query)
        self.assertIn("<!-- update-cycle-branch: " + BRANCH + " -->", issue_query)

    def test_a_firing_that_is_not_the_schedules_always_runs_with_a_branch_of_its_own(self):
        """A person's dispatch is not the month's scheduled cycle: it takes no part in the month's decision and is not recorded as one."""
        self.world.push_branch()
        self.world.add_pull_request(7)
        done = self.world.decide(event="workflow_dispatch")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(self.world.outputs()["action"], "run")
        self.assertRegex(self.world.outputs()["branch"], r"^update/\d{4}-\d{2}-\d{2}-4242$")
        self.assertEqual(self.world.calls(), [])

    def test_a_dispatch_is_how_a_person_re_runs_a_month_whose_pull_request_they_closed(self):
        self.world.add_pull_request(7, state="closed")
        self.assertDecision("skip")  # the schedule leaves the month alone ...
        self.world.out.write_bytes(b"")
        done = self.world.decide(event="workflow_dispatch")  # ... and a person's own firing always runs
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(self.world.outputs()["action"], "run")
        self.assertNotEqual(self.world.outputs()["branch"], BRANCH)
        self.assertEqual(len(self.world.calls_of("pr list")), 1, "only the schedule's own firing asked GitHub anything")

    def test_a_github_that_will_not_answer_is_an_error_and_not_a_guess(self):
        for name in ("pr_list", "issue_list"):
            with self.subTest(refused=name):
                world = _World(Path(tempfile.mkdtemp(dir=str(self.world.root))))
                world.push_branch()
                world.refuse(name)
                done = world.decide()
                self.assertNotEqual(done.returncode, 0, "a red run is mail; a wrong guess is a duplicate or a silence")
                self.assertIn("::error::", done.stdout)
                self.assertNotIn("action", world.outputs(), "no decision was written")

    def test_a_pull_request_list_that_will_not_answer_is_an_error_and_not_a_run_when_the_branch_is_gone_too(self):
        """With no branch on the remote the old order never asked GitHub; now the pull requests are asked first, and a
        failed question must not read as 'no pull request, so run'."""
        self.world.refuse("pr_list")
        done = self.world.decide()
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn("::error::could not list the pull requests", done.stdout)
        self.assertNotIn("action", self.world.outputs(), "no decision was written")

    def test_a_remote_that_cannot_be_asked_is_an_error_and_not_a_missing_branch(self):
        done = self.world.run("decide")  # the remote is fine: baseline
        self.assertEqual(done.returncode, 0)
        self.world.git("remote", "set-url", "origin", _posix(self.world.root / "no-such-origin.git"))
        (self.world.out).write_bytes(b"")
        done = self.world.run("decide")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("::error::could not ask the remote", done.stdout)
        self.assertNotIn("action=", self.world.out.read_text(encoding="utf-8"))

    def test_a_branch_name_that_could_end_a_jq_string_is_refused(self):
        self.world.push_branch()
        done = self.world.announce(branch='update/x"); drop')
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("::error::refusing the branch name", done.stdout)
        self.assertEqual(self.world.calls(), [])

    def test_a_double_quote_alone_is_enough_to_refuse_a_branch_name(self):
        """The one character that ends a jq string. The test above also trips on `)`, `;` and the space, so it would
        pass if the double quote were allowed; these names have nothing else to object to."""
        self.world.push_branch()
        for name in ('"', 'update/x"y', BRANCH + '"'):
            with self.subTest(branch=name):
                done = self.world.announce(branch=name)
                self.assertNotEqual(done.returncode, 0, done.stdout)
                self.assertIn("::error::refusing the branch name", done.stdout)
        done = self.world.decide(month='2026-12"')  # the scheduled branch is checked the same way
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn("::error::refusing the branch name", done.stdout)
        self.assertEqual(self.world.calls(), [])

    def test_an_empty_or_missing_branch_is_refused(self):
        self.world.push_branch()
        for label, value in (("empty", ""), ("not set", None)):
            with self.subTest(branch=label):
                done = self.world.announce(branch=value)
                self.assertNotEqual(done.returncode, 0, done.stdout)
                self.assertIn("::error::refusing the branch name ''", done.stdout)
        self.assertEqual(self.world.calls(), [])


@NEEDS_BASH
class AnnouncementTests(_GuardCase):
    """announce: the pull request, or where the repository refuses it one issue that is created once and refreshed after."""

    def push_and_announce(self, **kwargs):
        self.world.push_branch()
        return self.world.announce(**kwargs)

    def test_a_pull_request_that_can_be_opened_is_opened_with_the_label_and_the_branchs_own_title(self):
        done = self.push_and_announce()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.world.pull_requests(), [f"100 {BRANCH} open same"])
        create = self.world.calls_of("pr create")
        self.assertEqual(len(create), 1)
        self.assertIn("--title " + SUBJECT, create[0])
        self.assertIn("--base main --head " + BRANCH, create[0])
        self.assertIn("--label update-cycle", create[0])
        self.assertEqual(self.world.issues(), {}, "an issue is for a pull request that could not be opened")
        self.assertIn("Pull request opened", self.world.summary_text())
        self.assertIn("update cycle of 2026-12 ran and pushed", (self.world.state / "prs.d" / "100.body").read_text(encoding="utf-8"))

    def test_the_body_the_workflow_wrote_is_the_pull_requests_body(self):
        body = self.world.root / "pr_body.md"
        body.write_bytes("the report of this cycle\n".encode("utf-8"))
        self.world.push_branch()
        done = self.world.announce(BODY_FILE=_posix(body))
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual((self.world.state / "prs.d" / "100.body").read_text(encoding="utf-8"), "the report of this cycle\n")

    def test_a_label_that_does_not_exist_does_not_stop_the_pull_request(self):
        self.world.refuse("pr_create_label")
        done = self.push_and_announce()
        self.assertEqual(done.returncode, 0, done.stdout)
        create = self.world.calls_of("pr create")
        self.assertEqual(len(create), 2)
        self.assertIn("--label", create[0])
        self.assertNotIn("--label", create[1])
        self.assertEqual(self.world.issues(), {})

    def test_the_label_is_created_once_before_the_pull_request_asks_for_it(self):
        """With a repository that has never had the label, `--label update-cycle` is refused unless `gh label create` ran first."""
        self.world.require_labels_to_exist()
        done = self.push_and_announce()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        made = self.world.calls_of("label create")
        self.assertEqual(len(made), 1, "created once, whatever the retries")
        self.assertIn("update-cycle", made[0])
        create = self.world.calls_of("pr create")
        self.assertEqual(len(create), 1, "the label existed by then, so the first try with it was accepted")
        self.assertIn("--label update-cycle", create[0])
        calls = self.world.calls()
        self.assertLess(calls.index(made[0]), calls.index(create[0]))
        self.assertEqual(self.world.pull_requests(), [f"100 {BRANCH} open same"])

    def test_the_label_is_created_before_the_issue_asks_for_it_too(self):
        self.world.require_labels_to_exist()
        self.world.refuse("pr_create")
        done = self.push_and_announce()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(len(self.world.calls_of("label create")), 1)
        self.assertEqual(len(self.world.calls_of("issue create")), 1, "the labelled issue was accepted at the first try")
        self.assertEqual(next(iter(self.world.open_issues().values()))["labels"], ["update-cycle"])

    def test_a_label_that_cannot_be_created_is_tried_once_and_the_pull_request_is_opened_without_it(self):
        self.world.require_labels_to_exist()
        self.world.refuse("label_create")
        done = self.push_and_announce()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(len(self.world.calls_of("label create")), 1)
        create = self.world.calls_of("pr create")
        self.assertEqual(len(create), 2)
        self.assertNotIn("--label", create[1])
        self.assertEqual(self.world.pull_requests(), [f"100 {BRANCH} open same"])

    def test_a_repository_that_forbids_pull_requests_gets_one_labelled_issue_and_a_green_run(self):
        self.world.refuse("pr_create")
        done = self.push_and_announce(GITHUB_REPOSITORY_OWNER="the-owner")
        self.assertEqual(done.returncode, 0, "the issue is the notification: the job does not fail for a setting\n" + done.stdout + done.stderr)
        issues = self.world.open_issues()
        self.assertEqual(len(issues), 1)
        issue = next(iter(issues.values()))
        self.assertEqual(issue["labels"], ["update-cycle"])
        self.assertIn("Update cycle " + MONTH + ": " + VERDICT, issue["title"], "the title names the month and the verdict")
        body = issue["body"]
        self.assertTrue(body.startswith("<!-- update-cycle-branch: " + BRANCH + " -->"))
        self.assertIn("https://github.com/example/repo/compare/main..." + BRANCH + "?expand=1", body)
        self.assertIn("Settings > Actions > General > Workflow permissions", body)
        self.assertIn("is not permitted to create or approve pull requests", body, "the refusal is quoted, so a reader sees why")
        self.assertIn("a later scheduled firing of the month", body)
        self.assertIn("cc @the-owner", body, "the owner is mentioned so that the issue is mail")
        # the run says so where a run is read, in the two places a person looks
        self.assertIn("::warning::Could not open the pull request", done.stdout)
        summary = self.world.summary_text()
        self.assertIn("Pull request not opened", summary)
        self.assertIn("compare/main..." + BRANCH, summary)
        self.assertIn("A person has been told through https://github.com/example/repo/issues/", summary)
        # the pull request was tried with the label, then without it, before an issue was made
        self.assertEqual(len(self.world.calls_of("pr create")), 2)
        self.assertEqual(self.world.pull_requests(), [])

    def test_the_refusal_is_quoted_from_its_last_line_with_no_backtick_to_end_the_code_span(self):
        self.world.refuse("pr_create", "an earlier line of the refusal\nGraphQL: could not create `update-cycle` pull request: `denied`\n\n")
        done = self.push_and_announce()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        quoted = "could not create 'update-cycle' pull request: 'denied'"
        body = next(iter(self.world.open_issues().values()))["body"]
        self.assertIn("The refusal: `GraphQL: " + quoted + "`\n", body)
        self.assertNotIn("an earlier line of the refusal", body, "the last line the refusal printed, not the first")
        self.assertIn("refused: `GraphQL: " + quoted + "`", self.world.summary_text())
        self.assertIn("(GraphQL: " + quoted + ")", done.stdout)

    def test_a_refusal_that_says_nothing_is_reported_as_one_that_did_not_say_why(self):
        self.world.refuse("pr_create", "\n\n")  # blank lines only
        self.push_and_announce()
        self.assertIn("The refusal: `gh pr create failed without saying why`", next(iter(self.world.open_issues().values()))["body"])

    def test_the_issue_without_a_known_owner_mentions_nobody(self):
        self.world.refuse("pr_create")
        self.push_and_announce()
        self.assertNotIn("cc @", next(iter(self.world.open_issues().values()))["body"])

    def test_the_announcement_is_idempotent_one_issue_and_a_comment_on_each_refresh(self):
        self.world.refuse("pr_create")
        self.world.push_branch()
        for _ in range(3):
            self.assertEqual(self.world.announce().returncode, 0)
        self.assertEqual(len(self.world.issues()), 1, "one open issue for the branch, never one per firing")
        self.assertEqual(len(self.world.calls_of("issue create")), 1)
        self.assertEqual(len(self.world.calls_of("issue edit")), 2)
        self.assertEqual(self.world.issues()["100"]["comments"].count("Refreshed"), 2, "each refresh adds a comment (an edit alone is not announced to anybody, by our reading of GitHub's notification pages)")

    def test_what_announce_creates_is_what_the_guard_looks_for(self):
        """The marker the issue is written with and the marker the next firing searches for are one string."""
        self.world.refuse("pr_create")
        self.push_and_announce()
        done = self.world.decide()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(self.world.outputs()["action"], "skip")
        self.assertIn("open issue #100", done.stdout)

    def test_an_issue_that_cannot_be_labelled_is_still_created(self):
        self.world.refuse("pr_create")
        self.world.refuse("issue_create_label")
        done = self.push_and_announce()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(len(self.world.open_issues()), 1)
        self.assertEqual(len(self.world.calls_of("issue create")), 2)

    def test_a_pull_request_that_already_exists_is_left_alone(self):
        self.world.push_branch()
        self.world.add_pull_request(12)
        done = self.world.announce()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(self.world.calls_of("pr create") + self.world.calls_of("issue create"), [])
        self.assertIn("pull request #12", done.stdout)

    def test_a_pull_request_refused_and_no_issue_possible_fails_the_run_and_says_where_to_open_it(self):
        self.world.refuse("pr_create")
        self.world.refuse("issue_create")
        done = self.push_and_announce()
        self.assertNotEqual(done.returncode, 0, "when nobody can be told the run itself must be red")
        self.assertIn("::error::Could not open the pull request", done.stdout)
        self.assertIn("compare/main..." + BRANCH, done.stdout)
        self.assertIn("nobody could be told", self.world.summary_text())
        self.assertEqual(self.world.issues(), {})

    def test_an_issue_that_cannot_be_listed_fails_before_creating_a_second(self):
        self.world.refuse("pr_create")
        self.world.refuse("issue_list")
        done = self.push_and_announce()
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.world.calls_of("issue create"), [])

    def test_a_dispatched_runs_branch_is_announced_under_its_own_month_without_the_retry_sentence(self):
        branch = "update/2026-12-14-4242"
        self.world.refuse("pr_create")
        self.world.push_branch(branch, "Update cycle 2026-12-14: HELD: a person must look")
        done = self.world.announce(branch=branch)
        self.assertEqual(done.returncode, 0, done.stdout)
        issue = next(iter(self.world.open_issues().values()))
        self.assertEqual(issue["title"], "Update cycle 2026-12: HELD: a person must look (no pull request could be opened)")
        self.assertIn("<!-- update-cycle-branch: " + branch + " -->", issue["body"])
        self.assertNotIn("a later scheduled firing of the month", issue["body"], "a person's dispatch is not the schedule's")

    def test_the_verdict_is_read_from_the_branch_and_not_from_the_checkout(self):
        self.world.refuse("pr_create")
        self.world.push_branch(BRANCH, "Update cycle 2026-12-16: HELD: a person must look")
        self.assertEqual(self.world.announce().returncode, 0)
        self.assertIn("HELD: a person must look", next(iter(self.world.open_issues().values()))["title"])


@NEEDS_BASH
class ExitCodeGuardTests(_GuardCase):
    def test_only_a_clean_or_a_held_exit_code_may_be_committed(self):
        for code, ok in (("0", True), ("3", True), ("1", False), ("2", False), ("137", False), ("", False)):
            with self.subTest(code=code):
                done = self.world.run("check-exit", code)
                self.assertEqual(done.returncode == 0, ok, done.stdout)
                if not ok:
                    self.assertIn("::error::the update cycle did not finish", done.stdout)
                    self.assertIn("Nothing is committed or pushed", done.stdout)
        self.assertIn("Update cycle crashed", self.world.summary_text())

    def test_an_unknown_subcommand_is_refused(self):
        self.assertEqual(self.world.run("frobnicate").returncode, 2)


@NEEDS_BASH
class MonthScenarioTests(_GuardCase):
    """The firings of one month, played through the scripts the workflow calls, one row per scenario."""

    def firing(self, day: int):
        done = self.world.decide()
        self.assertEqual(done.returncode, 0, f"the {day}th: {done.stdout}")
        return self.world.outputs()["action"]

    def first_firing_pushes(self, *, pull_request_allowed: bool):
        """What the 'run' branch of the workflow does after the cycle: push the branch, then announce it."""
        if not pull_request_allowed:
            self.world.refuse("pr_create")
        self.world.push_branch()
        self.world.out.write_bytes(b"")
        done = self.world.announce()
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_the_16th_succeeds_and_opens_a_pull_request_so_the_17th_and_18th_do_nothing(self):
        self.assertEqual(self.firing(16), "run")
        self.first_firing_pushes(pull_request_allowed=True)
        self.world.out.write_bytes(b"")
        self.assertEqual((self.firing(17), self.firing(18)), ("skip", "skip"))
        self.assertEqual(len(self.world.pull_requests()), 1)
        self.assertEqual(self.world.issues(), {})

    def test_the_16th_succeeds_but_the_pull_request_is_refused_and_an_issue_stops_the_two_retries_repeating_it(self):
        self.assertEqual(self.firing(16), "run")
        self.first_firing_pushes(pull_request_allowed=False)
        self.assertEqual(len(self.world.open_issues()), 1)
        self.assertEqual((self.firing(17), self.firing(18)), ("skip", "skip"))
        self.assertEqual(len(self.world.issues()), 1, "still one issue: the retries did not make another")
        self.assertEqual(self.world.pull_requests(), [])

    def test_a_person_who_closes_the_issue_with_no_pull_request_is_told_again_by_the_next_firing(self):
        self.first_firing_pushes(pull_request_allowed=False)
        self.world.close_issue(100)
        self.assertEqual(self.firing(17), "notify")
        self.assertEqual(self.world.announce().returncode, 0)
        self.assertEqual(sorted(self.world.open_issues()), ["101"])
        self.assertEqual(self.firing(18), "skip")

    def test_a_person_who_opens_the_pull_request_by_hand_ends_it(self):
        self.first_firing_pushes(pull_request_allowed=False)
        self.world.close_issue(100)
        self.world.add_pull_request(55)
        self.assertEqual((self.firing(17), self.firing(18)), ("skip", "skip"))

    def test_the_16th_is_cancelled_after_the_push_so_the_17th_announces_without_running_the_cycle(self):
        self.assertEqual(self.firing(16), "run")
        self.world.push_branch()  # the run was cancelled before its announce step: a branch, and nobody told
        self.world.out.write_bytes(b"")
        self.assertEqual(self.firing(17), "notify")
        done = self.world.announce()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(len(self.world.pull_requests()), 1)
        self.world.out.write_bytes(b"")
        self.assertEqual(self.firing(18), "skip")

    def test_the_16th_is_cancelled_after_the_push_and_the_repository_refuses_pull_requests(self):
        """The retry's own refusal still reaches a person, once."""
        self.world.push_branch()
        self.world.refuse("pr_create")
        self.assertEqual(self.firing(17), "notify")
        self.assertEqual(self.world.announce().returncode, 0)
        self.assertEqual(len(self.world.open_issues()), 1)
        self.world.out.write_bytes(b"")
        self.assertEqual(self.firing(18), "skip")

    def test_the_16th_crashes_before_pushing_so_the_17th_runs_the_cycle_again(self):
        self.assertEqual(self.firing(16), "run")
        self.assertNotEqual(self.world.run("check-exit", "1").returncode, 0, "the crash fails the run, so it is mail")
        self.world.out.write_bytes(b"")
        self.assertEqual(self.firing(17), "run", "no branch was pushed, so nothing marks the month as done")
        self.assertEqual({c.split(" --")[0] for c in self.world.calls()}, {"pr list"}, "and nothing was asked of GitHub but whether a pull request names the branch")

    def test_a_person_who_closes_the_pull_request_and_deletes_its_branch_is_not_run_over_by_the_next_firings(self):
        """The reproduction of the review finding. The 16th runs, pushes and opens pull request #100; a person closes it
        and deletes the branch. The 17th used to find no branch, run the whole cycle again and push a new branch, and
        announce found the closed pull request, opened nothing and ended green: an orphan branch and nobody told."""
        self.assertEqual(self.firing(16), "run")
        self.first_firing_pushes(pull_request_allowed=True)
        self.world.set_pull_request_state(100, "closed")
        self.world.delete_remote_branch()
        self.world.out.write_bytes(b"")
        self.assertEqual(self.firing(17), "skip")
        self.world.out.write_bytes(b"")
        self.assertEqual(self.firing(18), "skip")
        self.assertFalse(self.world.remote_has(), "no cycle was pushed behind the person's back")
        self.assertEqual(self.world.pull_requests(), [f"100 {BRANCH} closed same"])
        self.assertEqual(self.world.issues(), {})
        self.assertEqual(len(self.world.calls_of("pr create")), 1, "only the 16th opened a pull request")

    def test_a_merged_pull_request_whose_branch_was_deleted_ends_the_month(self):
        self.assertEqual(self.firing(16), "run")
        self.first_firing_pushes(pull_request_allowed=True)
        self.world.set_pull_request_state(100, "merged")
        self.world.delete_remote_branch()
        self.world.out.write_bytes(b"")
        self.assertEqual((self.firing(17), self.firing(18)), ("skip", "skip"))
        self.assertFalse(self.world.remote_has())

    def test_a_person_who_closes_the_pull_request_and_keeps_the_branch_also_ends_the_month(self):
        self.assertEqual(self.firing(16), "run")
        self.first_firing_pushes(pull_request_allowed=True)
        self.world.set_pull_request_state(100, "closed")
        self.world.out.write_bytes(b"")
        self.assertEqual((self.firing(17), self.firing(18)), ("skip", "skip"))
        self.assertTrue(self.world.remote_has())

    def test_a_held_cycle_is_pushed_and_announced_like_a_clean_one_and_is_not_rerun(self):
        self.assertEqual(self.firing(16), "run")
        self.world.push_branch(BRANCH, "Update cycle 2026-12-16: HELD: a person must look")
        self.assertEqual(self.world.announce().returncode, 0)
        self.assertIn("--title Update cycle 2026-12-16: HELD: a person must look", self.world.calls_of("pr create")[0])
        self.world.out.write_bytes(b"")
        self.assertEqual(self.firing(17), "skip", "the held cycle is the month's one; a person re-runs it by dispatch")

    def test_the_16th_delayed_so_that_the_17th_waits_behind_it_finds_its_finished_state(self):
        """Concurrency runs one firing at a time, so the waiting 17th decides only after the 16th ended: here it ended with
        the pull request refused and the issue made, and the 17th does nothing."""
        self.first_firing_pushes(pull_request_allowed=False)
        self.world.out.write_bytes(b"")
        self.assertEqual(self.firing(17), "skip")

    def test_two_firings_that_both_saw_no_branch_cannot_both_push_it(self):
        """The workflow's concurrency group stops this from happening; if it ever did, the second push is rejected
        (nothing here forces one) and that run goes red with the first run's branch intact."""
        self.assertEqual(self.firing(16), "run")
        self.world.push_branch()
        before = self.world.git("ls-remote", "origin", "refs/heads/" + BRANCH).split()[0]
        second = _World(Path(tempfile.mkdtemp(dir=str(self.world.root))))
        second.git("remote", "set-url", "origin", _posix(self.world.origin))
        second.git("checkout", "-q", "-b", BRANCH)
        (second.work / "cycle.txt").write_bytes(b"the second firing's own cycle")
        second.git("add", "cycle.txt")
        second.git("commit", "-q", "-m", "Update cycle 2026-12-16: another")
        with self.assertRaises(AssertionError) as raised:
            second.git("push", "-q", "-u", "origin", BRANCH)
        self.assertIn("rejected", str(raised.exception))
        self.assertEqual(self.world.git("ls-remote", "origin", "refs/heads/" + BRANCH).split()[0], before, "the first branch is untouched")


@NEEDS_BASH
class PushStepExecutionTests(_GuardCase):
    """The workflow's own `run:` block of the push step, read out of the YAML and executed against a local origin and the stub gh."""

    def setUp(self):
        super().setUp()
        text = WORKFLOW.read_text(encoding="utf-8")
        blocks = _run_blocks(_step(text, "git push -u origin"))
        self.assertEqual(len(blocks), 1)
        self.block = blocks[0]
        self.world.seed_what_the_push_step_stages()

    def test_a_cycle_that_crashed_pushes_nothing_announces_nothing_and_fails_the_run(self):
        self.world.the_cycle_left(changed=True)
        for code in ("1", "2", ""):
            with self.subTest(exit=code):
                done = self.world.run_push_step(self.block, code)
                self.assertNotEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertIn("::error::the update cycle did not finish", done.stdout)
                self.assertFalse(self.world.remote_has())
                self.assertEqual(self.world.calls(), [])
                self.assertEqual(self.world.git("branch", "--show-current").strip(), "main", "the checkout was not even branched")

    def test_a_held_cycle_is_committed_pushed_and_its_pull_request_opened_with_the_report_in_the_body(self):
        self.world.the_cycle_left(changed=True, verdict="HELD: a person must look")
        done = self.world.run_push_step(self.block, "3")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(self.world.remote_has())
        subject = self.world.git("log", "-1", "--format=%s", BRANCH).strip()
        self.assertRegex(subject, r"^Update cycle \d{4}-\d{2}-\d{2}: HELD: a person must look$")
        self.assertEqual(self.world.pull_requests(), [f"100 {BRANCH} open same"])
        body = (self.world.state / "prs.d" / "100.body").read_text(encoding="utf-8")
        self.assertIn("Exit code of the cycle: 3 (0 clean, 3 held).", body)
        self.assertIn("due: ['monthly_treasury_statement']", body)
        self.assertEqual(self.world.issues(), {})

    def test_a_clean_cycle_that_changed_nothing_pushes_no_branch_and_opens_nothing(self):
        done = self.world.run_push_step(self.block, "0")  # the checkout is exactly main's: the cycle rewrote nothing
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("nothing changed this cycle; no pull request", done.stdout)
        self.assertFalse(self.world.remote_has())
        self.assertEqual(self.world.calls(), [])

    def test_a_refused_pull_request_leaves_the_branch_pushed_one_issue_open_and_the_run_green(self):
        self.world.the_cycle_left(changed=True)
        self.world.refuse("pr_create")
        done = self.world.run_push_step(self.block, "0")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(self.world.remote_has())
        issue = next(iter(self.world.open_issues().values()))
        self.assertIn("Update cycle 2026-12: " + VERDICT, issue["title"], "the month from the branch, the verdict from the commit the step made")
        self.assertTrue(issue["body"].startswith("<!-- update-cycle-branch: " + BRANCH + " -->"))
        self.assertIn("::warning::Could not open the pull request", done.stdout)
        self.assertIn("Pull request not opened", self.world.summary_text())

    def test_a_refused_pull_request_and_no_issue_leaves_the_branch_pushed_and_the_run_red(self):
        self.world.the_cycle_left(changed=True)
        self.world.refuse("pr_create")
        self.world.refuse("issue_create")
        done = self.world.run_push_step(self.block, "0")
        self.assertNotEqual(done.returncode, 0)
        self.assertTrue(self.world.remote_has(), "the result is not lost: the branch is on the remote")
        self.assertIn("::error::Could not open the pull request", done.stdout)

    def test_a_listed_path_that_exists_nowhere_fails_the_step_and_does_not_end_as_nothing_changed(self):
        """git refuses the WHOLE `git add` for one pathspec that matches nothing. The step used to throw that refusal away
        (`2>/dev/null || true`), find nothing staged, print 'nothing changed' and end green with the cycle's result lost."""
        self.world.the_cycle_left(changed=True)
        self.world.git("rm", "-q", "output/nodes.csv")
        self.world.git("commit", "-q", "-m", "a path the step lists is gone from the repository")
        done = self.world.run_push_step(self.block, "0")
        self.assertNotEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("did not match any files", done.stderr, "git's own refusal is on the log, not discarded")
        self.assertNotIn("nothing changed this cycle", done.stdout)
        self.assertFalse(self.world.remote_has())
        self.assertEqual(self.world.calls(), [])

    def test_a_second_push_of_the_months_branch_is_rejected_and_nothing_is_forced(self):
        """Should two firings ever both run, the second one's push step fails on its push and leaves the first branch as it was."""
        self.world.push_branch()
        before = self.world.git("ls-remote", "origin", "refs/heads/" + BRANCH).split()[0]
        self.world.the_cycle_left(changed=True)
        done = self.world.run_push_step(self.block, "0")
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn("rejected", done.stderr)
        self.assertEqual(self.world.git("ls-remote", "origin", "refs/heads/" + BRANCH).split()[0], before)
        self.assertEqual(self.world.calls(), [], "no pull request or issue was made for the branch that lost")


# ---------------------------------------------------------------------------
# The workflow file itself: structure, in both directions.
# ---------------------------------------------------------------------------

def _steps_of(text: str) -> list[str]:
    """The text of each step of the job, split on the `      - ` that opens a step (no YAML library needed)."""
    body = text[text.index("    steps:\n") + len("    steps:\n"):]
    chunks: list[list[str]] = []
    for line in body.splitlines():
        if line.startswith("      - "):
            chunks.append([line])
        elif chunks:
            chunks[-1].append(line)
    return ["\n".join(c) for c in chunks]


def _step(text: str, needle: str) -> str:
    found = [s for s in _steps_of(text) if needle in s]
    assert len(found) == 1, f"{len(found)} steps contain {needle!r}"
    return found[0]


def _step_env(step: str) -> dict[str, str]:
    """The `env:` mapping of one step as written: a literal stays a literal, a `${{ ... }}` expression stays an expression."""
    lines = step.splitlines()
    for index, line in enumerate(lines):
        opener = re.match(r"^(\s+)env:\s*$", line)
        if not opener:
            continue
        indent = len(opener.group(1))
        found: dict[str, str] = {}
        for follower in lines[index + 1:]:
            if not follower.strip():
                continue
            if len(follower) - len(follower.lstrip()) <= indent:
                break
            pair = re.match(r"^\s+([A-Za-z_][A-Za-z0-9_]*):\s*(.*?)\s*$", follower)
            if pair:
                found[pair.group(1)] = pair.group(2).strip("\"'")
        return found
    return {}


def _trigger_keys(text: str) -> list[str]:
    """The keys directly under the workflow's top-level `on:` (no YAML library needed, so it runs where PyYAML is not installed).
    A key may be quoted ("pull_request_target": is as legal as the bare word) and the block indented by any width. Any spelling
    it cannot read raises instead of returning a list that looks complete: the triggers inline (`on: [push]`, `on: push`,
    `on: {push: {}}`), a sequence, a flow collection or a merge key (`<<: *anchor`) or an explicit key (`? push`) in the block."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(r"""^["']?on["']?:\s*$""", line))
    keys = []
    indent = None
    for line in lines[start + 1:]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            break
        if indent is None:
            indent = len(line) - len(line.lstrip(" "))
        if len(line) - len(line.lstrip(" ")) != indent:
            continue
        found = re.match(r"""^\s*(?:"([^"]+)"|'([^']+)'|([A-Za-z_][A-Za-z0-9_-]*))\s*:""", line)
        if not found:
            raise ValueError(f"a trigger line this reader cannot read: {line.strip()!r}")
        keys.append(next(g for g in found.groups() if g))
    return keys


def _paths_git_would_refuse(tokens: list[str], tracked: set[str], root: Path) -> list[str]:
    """The tokens of a `git add -A` line that are neither a directory of the checkout nor a tracked file."""
    return [t for t in tokens if not ((root / t).is_dir() or t in tracked)]


def _condition(step: str) -> str:
    match = re.search(r"^\s+if: (.+)$", step, flags=re.MULTILINE)
    return match.group(1).strip() if match else ""


def _run_blocks(step_or_text: str) -> list[str]:
    """Every `run:` of the text as the shell will see it (the block dedented, ${{ expressions }} replaced by a word)."""
    lines = step_or_text.splitlines()
    blocks = []
    for index, line in enumerate(lines):
        single = re.match(r"^\s+run: (?!\|)(.+)$", line)
        if single:
            blocks.append(single.group(1))
            continue
        opener = re.match(r"^(\s+)run: \|\s*$", line)
        if not opener:
            continue
        indent = len(opener.group(1))
        block = []
        for follower in lines[index + 1:]:
            if follower.strip() and len(follower) - len(follower.lstrip()) <= indent:
                break
            block.append(follower[indent + 2:] if follower.strip() else "")
        blocks.append("\n".join(block))
    return [re.sub(r"\$\{\{.*?\}\}", "EXPRESSION", b) for b in blocks]


class WorkflowGuardStructureTests(unittest.TestCase):
    """The workflow carries the guard's logic: a workflow without it fails these."""

    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_the_guard_runs_for_every_event_and_decides_before_anything_is_installed(self):
        steps = _steps_of(self.text)
        guard = _step(self.text, "id: guard")
        self.assertIn("bash scripts/update_cycle_guard.sh decide", guard)
        self.assertEqual(_condition(guard), "", "it runs for a dispatch too, which it sends straight to 'run'")
        self.assertIn("GH_TOKEN: ${{ github.token }}", guard)
        self.assertLess(steps.index(guard), steps.index(_step(self.text, "actions/setup-python")))
        self.assertIn("fetch-depth: 0", _step(self.text, "actions/checkout"))

    def test_every_step_that_runs_the_cycle_waits_for_the_guard_to_say_run(self):
        for needle in ("actions/setup-python", "actions/setup-node", "Install the test and smoke dependencies", "id: cycle",
                       "actions/upload-artifact", "git push -u origin"):
            with self.subTest(step=needle):
                self.assertIn("steps.guard.outputs.action == 'run'", _condition(_step(self.text, needle)))

    def test_the_steps_that_must_not_be_skipped_by_an_earlier_failure_say_always(self):
        for needle in ("actions/upload-artifact", "git push -u origin"):
            self.assertTrue(_condition(_step(self.text, needle)).startswith("always() && "), needle)

    def test_the_retry_that_finds_a_branch_nobody_was_told_of_announces_it_and_runs_nothing_else(self):
        step = _step(self.text, "steps.guard.outputs.action == 'notify'")
        self.assertEqual(_condition(step), "steps.guard.outputs.action == 'notify'")
        self.assertIn("bash scripts/update_cycle_guard.sh announce", step)
        self.assertIn("BRANCH: ${{ steps.guard.outputs.branch }}", step)
        self.assertIn("GH_TOKEN: ${{ github.token }}", step)
        for forbidden in ("update_cycle.py", "git push", "git commit", "git checkout", "git add"):
            self.assertNotIn(forbidden, step, "a retry announces what exists; it neither rebuilds nor pushes")
        self.assertNotIn("always()", step)

    def test_the_push_step_refuses_a_crashed_cycle_before_it_commits_and_announces_after_it_pushes(self):
        step = _step(self.text, "git push -u origin")
        check, commit, push, announce = (step.index(s) for s in ("check-exit", "git commit", 'git push -u origin "$BRANCH"', "update_cycle_guard.sh announce"))
        self.assertLess(check, commit)
        self.assertLess(commit, push)
        self.assertLess(push, announce)
        self.assertIn('check-exit "$CYCLE_EXIT"', step)
        self.assertIn("CYCLE_EXIT: ${{ steps.cycle.outputs.exit }}", step)
        self.assertIn("set -e", step, "a refusal of the exit code, or of the push, ends the step")
        # the branch it creates and pushes is the guard's, and the announcement needs the token and the branch
        self.assertIn("BRANCH: ${{ steps.guard.outputs.branch }}", step)
        self.assertIn("GH_TOKEN: ${{ github.token }}", step)
        self.assertIn('git checkout -b "$BRANCH"', step)

    def test_nothing_is_forced_nothing_reaches_main_and_no_secret_is_used(self):
        for forbidden in ("--force", "push -f", "--force-with-lease", "push origin main", "HEAD:main", "HEAD:refs/heads/main", "secrets."):
            self.assertNotIn(forbidden, self.text)
            self.assertNotIn(forbidden, GUARD.read_text(encoding="utf-8"))
        self.assertNotIn("git push", GUARD.read_text(encoding="utf-8"), "the script reads the remote and talks to GitHub; only the workflow pushes")
        self.assertEqual(self.text.count("git push"), 1)

    def test_firings_are_serialised_and_none_is_cancelled_while_it_runs(self):
        self.assertIn("concurrency:\n  group: update-cycle\n  cancel-in-progress: false\n", self.text)

    def test_the_job_may_write_issues_and_nothing_wider_than_it_needs(self):
        block = self.text[self.text.index("\npermissions:\n"):self.text.index("\nconcurrency:")]
        self.assertEqual(sorted(re.findall(r"^  ([a-z-]+): (\w+)$", block, flags=re.MULTILINE)),
                         [("contents", "write"), ("issues", "write"), ("pull-requests", "write")])
        self.assertNotIn("write-all", self.text)

    def test_the_workflow_still_stages_the_whole_published_set_and_the_cycle_still_runs_in_hold_mode(self):
        step = _step(self.text, "git push -u origin")
        self.assertIn("git add -A tests/fixtures data data/audit docs output/graph.json", step)
        self.assertIn("python scripts/update_cycle.py --hold", self.text)

    def test_the_push_step_names_the_body_file_the_pull_request_is_opened_with(self):
        """Without BODY_FILE the first firing's pull request is opened with the retry's body ('opened by a later firing'),
        which is false of a first firing, and without the cycle's report, verdict and exit code."""
        step = _step(self.text, "git push -u origin")
        self.assertEqual(_step_env(step).get("BODY_FILE"), "pr_body.md")
        self.assertIn("} > pr_body.md", step, "the file the env names is the one the step writes")
        self.assertEqual(sorted(_step_env(step)), ["BODY_FILE", "BRANCH", "CYCLE_EXIT", "GH_TOKEN"])

    def test_the_step_env_reader_reads_literals_and_expressions_and_stops_at_the_block(self):
        sample = "      - name: x\n        if: true\n        env:\n          A: ${{ steps.g.outputs.b }}\n          B: pr_body.md\n          C: \"quoted\"\n\n        run: |\n          echo env:\n"
        self.assertEqual(_step_env(sample), {"A": "${{ steps.g.outputs.b }}", "B": "pr_body.md", "C": "quoted"})
        self.assertEqual(_step_env("      - run: echo\n"), {})

    def test_the_workflow_is_started_only_by_the_schedule_or_by_hand(self):
        """It holds contents: write and issues: write, and the guard sends every event that is not the schedule straight
        to 'run': a pull_request, pull_request_target or push trigger would run the cycle with those permissions."""
        self.assertEqual(sorted(_trigger_keys(self.text)), ["schedule", "workflow_dispatch"])
        try:
            import yaml
        except ImportError:
            return
        parsed = yaml.safe_load(self.text)
        self.assertEqual(sorted(parsed[True] if True in parsed else parsed["on"]), ["schedule", "workflow_dispatch"])

    def test_the_trigger_reader_sees_a_trigger_somebody_adds(self):
        self.assertEqual(sorted(_trigger_keys(self.text.replace("on:\n  schedule:", "on:\n  pull_request_target:\n  schedule:", 1))),
                         ["pull_request_target", "schedule", "workflow_dispatch"])
        self.assertEqual(_trigger_keys("name: x\n\non:\n  # a comment\n  schedule:\n    - cron: \"1 2 3 * *\"\n  push:\n    branches: [main]\n\njobs:\n  a:\n    runs-on: x\n"),
                         ["schedule", "push"])
        # a quoted key and a four-space block are as legal as the bare word at two spaces, and are read the same
        self.assertEqual(sorted(_trigger_keys(self.text.replace("on:\n  schedule:", "on:\n  \"pull_request_target\":\n  schedule:", 1))),
                         ["pull_request_target", "schedule", "workflow_dispatch"])
        self.assertEqual(_trigger_keys("on:\n    'push':\n        branches: [main]\n    schedule:\n        - cron: \"1 2 3 * *\"\njobs:\n  a: {}\n"),
                         ["push", "schedule"])
        self.assertEqual(_trigger_keys('"on":\n  workflow_dispatch:\n'), ["workflow_dispatch"])
        # the inline forms are not read: the reader raises instead of returning a list that looks complete
        for inline in ("on: [push]\njobs:\n  a: {}\n", "on: push\njobs:\n  a: {}\n", "on: {push: {}}\njobs:\n  a: {}\n"):
            with self.assertRaises(StopIteration, msg=inline):
                _trigger_keys(inline)
        # nor is any shape inside the block that is not a plain `key:` line: each of these is legal YAML naming triggers a reader
        # that skipped it would not list (the PyYAML cross-check is not there where PyYAML is not installed)
        for odd in ("on:\n  - push\n  - schedule\njobs:\n  a: {}\n", "on:\n  [push, schedule]\njobs:\n  a: {}\n",
                    "on:\n  <<: *triggers\n  workflow_dispatch:\njobs:\n  a: {}\n", "on:\n  ? push\n  : {}\n  schedule:\njobs:\n  a: {}\n",
                    "on:\n  {push: {}, schedule: []}\njobs:\n  a: {}\n"):
            with self.assertRaises(ValueError, msg=odd):
                _trigger_keys(odd)

    def test_every_path_the_push_step_stages_is_a_directory_or_a_tracked_file(self):
        """One path that exists nowhere makes git refuse the whole add. The line is no longer allowed to swallow that
        refusal, so every path on it must resolve today."""
        step = _step(self.text, "git push -u origin")
        line = next(l.strip() for l in step.splitlines() if l.strip().startswith("git add -A "))
        self.assertNotIn("2>", line, "git's refusal is not discarded")
        self.assertNotIn("||", line, "and not turned into success")
        tokens = line.split()[3:]
        self.assertGreaterEqual(len(tokens), 13)
        if not (shutil.which("git") and (PROJECT_ROOT / ".git").exists()):
            _missing_tool("needs git and a checkout of the repository to list the tracked files", _running_in_ci())
        tracked = set(subprocess.run(["git", "-C", str(PROJECT_ROOT), "ls-files"], check=True, capture_output=True, text=True,
                                     encoding="utf-8").stdout.splitlines())
        self.assertEqual(_paths_git_would_refuse(tokens, tracked, PROJECT_ROOT), [])

    def test_a_path_that_exists_nowhere_is_one_git_would_refuse(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            self.assertEqual(_paths_git_would_refuse(["data", "output/graph.json", "output/nodes_missing.csv"], {"output/graph.json"}, root),
                             ["output/nodes_missing.csv"])
            self.assertEqual(_paths_git_would_refuse(["data", "output/graph.json"], {"output/graph.json"}, root), [])

    def test_the_workflow_file_parses_and_names_what_the_tests_rely_on(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is not installed here (the structural tests above read the text)")
        parsed = yaml.safe_load(self.text)
        steps = parsed["jobs"]["cycle"]["steps"]
        by_id = {s.get("id"): s for s in steps if s.get("id")}
        self.assertEqual(sorted(by_id), ["cycle", "guard"])
        self.assertEqual(by_id["cycle"]["if"], "steps.guard.outputs.action == 'run'")
        self.assertTrue(by_id["cycle"]["continue-on-error"])
        notify = [s for s in steps if s.get("if") == "steps.guard.outputs.action == 'notify'"]
        self.assertEqual(len(notify), 1)
        self.assertEqual(notify[0]["run"], "bash scripts/update_cycle_guard.sh announce")
        self.assertEqual(parsed["concurrency"], {"group": "update-cycle", "cancel-in-progress": False})
        self.assertEqual(parsed["jobs"]["cycle"]["timeout-minutes"], 150)


class TheRunnersFilesAreLineFeedOnlyTests(unittest.TestCase):
    def test_a_carriage_return_would_break_the_script_on_the_runner(self):
        """`bash` reads CRLF as part of every word; .gitattributes pins LF, and this pins that the files hold it."""
        for path in (GUARD, WORKFLOW):
            self.assertNotIn(b"\r", path.read_bytes(), path.name)


@NEEDS_BASH
class ShellSyntaxTests(unittest.TestCase):
    """`bash -n` on the script and on every run block of the workflow (a ${{ expression }} stands in as a word)."""

    def check(self, source: str, label: str) -> None:
        done = subprocess.run([BASH, "-n"], input=source, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, f"{label}: {done.stderr}")

    def test_the_script_parses(self):
        self.check(GUARD.read_text(encoding="utf-8"), "scripts/update_cycle_guard.sh")

    def test_every_run_block_of_the_workflow_parses(self):
        blocks = _run_blocks(WORKFLOW.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(blocks), 5)
        for number, block in enumerate(blocks):
            with self.subTest(block=number):
                self.check(block, f"run block {number}: {block[:60]!r}")

    def test_the_block_extractor_reads_both_shapes_of_run(self):
        sample = "      - name: a\n        run: echo one\n      - name: b\n        run: |\n          set -e\n          echo ${{ x }}\n\n          echo two\n      - name: c\n        uses: x\n"
        self.assertEqual(_run_blocks(sample), ["echo one", "set -e\necho EXPRESSION\n\necho two"])


@NEEDS_BASH
class TheQueriesAreJqPrograms(unittest.TestCase):
    """The two programs the guard hands to `gh --jq`, run through the jq binary where there is one. (The stub above
    stands in for gh's own filtering and cannot check them; against the real gh they were run read-only, by hand.)"""

    @classmethod
    def setUpClass(cls):
        cls.jq = shutil.which("jq")
        if not cls.jq:
            _missing_tool("jq is not installed here (the two programs the guard hands to `gh --jq` are not run)", _running_in_ci())

    def programs(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            world = _World(Path(tmp))
            world.push_branch()
            world.decide()
            pr = world.calls_of("pr list")[0].split(" --jq ", 1)[1]
            issue = world.calls_of("issue list")[0].split(" --jq ", 1)[1]
        return pr, issue

    def apply(self, program: str, document: str) -> str:
        done = subprocess.run([self.jq, "-r", program], input=document, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def test_the_pull_request_program_takes_the_first_pull_request_of_this_repository(self):
        pr, _ = self.programs()
        self.assertEqual(self.apply(pr, '[{"number": 4, "isCrossRepository": true}, {"number": 3, "isCrossRepository": false}]'), "3")
        self.assertEqual(self.apply(pr, '[{"number": 4, "isCrossRepository": true}]'), "")
        self.assertEqual(self.apply(pr, "[]"), "")

    def test_the_issue_program_matches_only_this_branchs_marker(self):
        _, issue = self.programs()
        marker = "<!-- update-cycle-branch: " + BRANCH + " -->"
        other = "<!-- update-cycle-branch: update/scheduled-2026-11 -->"
        document = json.dumps([{"number": 5, "body": other + "\ntext"}, {"number": 6, "body": marker + "\ntext"}])
        self.assertEqual(self.apply(issue, document), "6")
        self.assertEqual(self.apply(issue, json.dumps([{"number": 5, "body": other}])), "")
        self.assertEqual(self.apply(issue, "[]"), "")


class AScheduledFiringIsOnlyARetryOfTheSchedulesOwnCycleTests(unittest.TestCase):
    """A month's retry stands down only for the cycle the SCHEDULE recorded, and a re-fetch never replaces the record of a refusal."""

    def test_a_scheduled_firing_in_a_month_holding_only_a_persons_cycle_runs(self):
        # The month already holds a record, started by a person. If that stood in for the schedule's, the month's real cycle would
        # refuse itself as a "retry firing" and never run: asserted through `main`, which must get PAST the retry check.
        cycles = [{"startedAt": "2026-12-02T10:00:00Z", "trigger": "workflow_dispatch", "mode": "hold", "clean": True}]
        with tempfile.TemporaryDirectory() as tmp:
            graph = Path(tmp) / "graph.json"
            graph.write_bytes(b"{}")
            with mock.patch.object(uc, "load_cycles", return_value=cycles), mock.patch.object(uc, "now_iso", return_value="2026-12-16T09:20:00Z"), \
                    mock.patch.object(uc, "GRAPH", graph), mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "schedule"}), \
                    mock.patch.object(uc.fr, "load_registry", side_effect=RuntimeError("past the retry check")), redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(RuntimeError):
                    uc.main(["update_cycle.py", "--hold"])
        self.assertNotIn("retry firing", out.getvalue())

    def test_the_refusal_record_in_a_rows_fixtures_is_kept_and_never_asked_for_again(self):
        """`fetch_fixed` skips a `.waf_response.` fixture: it is a record that the host refused a request, not a document to replace.
        Called for the row that owns the one such fixture (the Senate's committee list), in the dry run and live."""
        from data_pipeline import freshness as fr

        row = next(r for r in fr.load_registry()["sources"] if r["id"] == "senate_committee_list")
        entry = {"id": row["id"], "copy": {"date": None}}
        dry = uc.fetch_fixed(entry, row, dry=True)
        refusals = [r for r in dry if ".waf_response." in r["fixture"]]
        documents = [r for r in dry if ".waf_response." not in r["fixture"]]
        self.assertEqual(len(refusals), 1, "the Senate's committee list carries one recorded refusal")
        self.assertEqual(refusals[0]["outcome"], "kept")
        self.assertIn("refused request", refusals[0]["reason"])
        self.assertNotIn("would", refusals[0])
        self.assertGreater(len(documents), 20)
        self.assertTrue(all("would" in r and "outcome" not in r for r in documents), "every document is planned for a re-fetch")
        # live, with the network replaced: the refusal's own address is never requested, every document's is
        asked = []

        def fetch(url, target):
            asked.append(url)
            return 1  # not served

        with mock.patch("scripts.fetch_fixture.fetch", side_effect=fetch):
            live = uc.fetch_fixed(entry, row, dry=False)
        refusal = next(r for r in live if ".waf_response." in r["fixture"])
        self.assertEqual(refusal["outcome"], "kept")
        self.assertNotIn(refusal["url"], asked)
        self.assertEqual(sorted(asked), sorted(r["url"] for r in live if ".waf_response." not in r["fixture"]))
        self.assertEqual({r["outcome"] for r in live if ".waf_response." not in r["fixture"]}, {"unavailable"})
        # and the record itself is untouched on disk
        waf = PROJECT_ROOT / "tests" / "fixtures" / refusal["fixture"].split("tests/fixtures/", 1)[1]
        self.assertTrue(waf.is_file())


class AMissingToolIsAFailureWhereCIIsSetTests(unittest.TestCase):
    """bash, git and jq decide whether the guard's tests run at all. A person's machine without one skips them; CI does not
    get to skip them silently (GitHub sets CI=true), or the check that guards the repository could stop checking unseen."""

    def outcome(self, ci, available=False):
        @requires_tools(available, "needs the tool")
        class Probe(unittest.TestCase):
            def test_it_runs(self):
                pass

        with mock.patch.dict(os.environ):
            os.environ.pop("CI", None)
            if ci is not None:
                os.environ["CI"] = ci
            result = unittest.TestResult()
            unittest.defaultTestLoader.loadTestsFromTestCase(Probe).run(result)
        return result

    def test_without_the_tool_and_without_ci_the_tests_are_skipped(self):
        for ci in (None, "", "0", "false", "False", " "):
            with self.subTest(ci=ci):
                result = self.outcome(ci)
                self.assertEqual((len(result.skipped), result.errors, result.failures, result.testsRun), (1, [], [], 0))

    def test_without_the_tool_and_with_ci_set_the_tests_fail(self):
        for ci in ("true", "1", "yes", "TRUE"):
            with self.subTest(ci=ci):
                result = self.outcome(ci)
                self.assertEqual(result.skipped, [])
                self.assertEqual(len(result.errors), 1)
                self.assertIn("CI is set", result.errors[0][1])
                self.assertIn("needs the tool", result.errors[0][1])

    def test_with_the_tool_the_tests_run_whatever_ci_says(self):
        for ci in (None, "true"):
            with self.subTest(ci=ci):
                result = self.outcome(ci, available=True)
                self.assertEqual((result.testsRun, result.skipped, result.errors, result.failures), (1, [], [], []))

    def test_the_helpers_agree(self):
        self.assertFalse(_running_in_ci({}))
        self.assertFalse(_running_in_ci({"CI": "false"}))
        self.assertTrue(_running_in_ci({"CI": "true"}))
        with self.assertRaises(unittest.SkipTest):
            _missing_tool("x", False)
        with self.assertRaises(AssertionError):
            _missing_tool("x", True)


if __name__ == "__main__":
    unittest.main()
