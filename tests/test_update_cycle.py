"""The update job (criterion 5): a fetched file that is not the document is
refused, the plan lists what the registry says is due, the clean-cycle streak
is counted as the definition requires, and the scheduled workflow runs the job
in hold mode and never pushes to main."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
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
    """The cadence put the next statement 20 days after its month, past the
    16th, so the run of 2026-11-16 never asked for October's."""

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
        self.assertIn("gh pr create", text)
        self.assertIn("update_cycle_report.json", text)
        try:
            import yaml  # noqa: F401
        except ImportError:
            return
        import yaml
        parsed = yaml.safe_load(text)
        self.assertEqual(parsed["permissions"], {"contents": "write", "pull-requests": "write"})
        self.assertIn("schedule", parsed[True] if True in parsed else parsed["on"])

    def test_the_workflow_stages_every_published_file_the_cycle_can_rewrite(self):
        """A file left out of the commit keeps last cycle's copy beside the new
        graph: nodes.csv was left out, and the gate holds the two together."""
        text = WORKFLOW.read_text(encoding="utf-8")
        staged = next(line for line in text.splitlines() if line.strip().startswith("git add -A ")).split()
        published = sorted(p.relative_to(PROJECT_ROOT).as_posix() for p in (PROJECT_ROOT / "output").iterdir()
                           if p.suffix in (".json", ".csv"))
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
        self.assertGreater(last, first, "the later days retry a dropped event (2026-11-16 never fired)")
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
        self.assertIsNone(uc.scheduled_cycle_of_month(cycles, "2027-01"), "a person's dispatch is not the schedule's cycle")
        self.assertEqual(uc.cycle_month({"startedAt": "2026-12-16T09:19:00Z"}), "2026-12")
        self.assertIsNone(uc.cycle_month({"startedAt": "garbage"}))
        with mock.patch.object(uc, "load_cycles", return_value=cycles[:1]), mock.patch.object(uc, "now_iso", return_value="2026-12-17T09:20:00Z"), \
                mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "schedule"}), mock.patch.object(uc, "run") as ran, \
                mock.patch.object(uc, "fetch_due") as fetched:
            code = uc.main(["update_cycle.py", "--hold"])
        self.assertEqual(code, 0)
        ran.assert_not_called(); fetched.assert_not_called()

    def test_the_workflow_stops_a_scheduled_retry_by_the_months_branch_and_names_the_branch_for_it(self):
        text = (PROJECT_ROOT / ".github" / "workflows" / "update_cycle.yml").read_text(encoding="utf-8")
        self.assertIn('git ls-remote --exit-code --heads origin "update/scheduled-$(date -u +%Y-%m)"', text)
        self.assertIn('BRANCH="update/scheduled-$(date -u +%Y-%m)"', text)
        self.assertGreaterEqual(text.count("steps.guard.outputs.skip != 'true'"), 6, "every step after the guard honours it")

    def test_the_workflow_does_not_fail_when_the_repository_forbids_opening_the_pull_request(self):
        text = (PROJECT_ROOT / ".github" / "workflows" / "update_cycle.yml").read_text(encoding="utf-8")
        self.assertIn("gh label create update-cycle", text)
        self.assertIn("compare/main...", text)
        self.assertIn("::warning::", text)

    def test_a_held_cycle_still_records_its_exit_code(self):
        # The step runs under `bash -e` with pipefail: a cycle returning 3 ended
        # it before `exit=` was written, and the pull request's "Exit code of the
        # cycle" was blank. Failing the run on a pull request that cannot be
        # opened is a separate matter, decided against in CURATION.md 30.5.
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("| tee cycle.log || code=$?\n", text)
        self.assertIn('echo "exit=$code" >> "$GITHUB_OUTPUT"\n          exit "$code"\n', text)
        self.assertNotIn("PIPESTATUS", text)


if __name__ == "__main__":
    unittest.main()
