from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path
from unittest import mock

from data_pipeline.crawler import federal_register
from data_pipeline.run_pipeline import (
    DEFAULT_OUTPUT_DIR,
    carry_unanswered_candidates,
    format_pipeline_summary,
    repo_path,
    run_pipeline,
)
from scripts.export_flat_csv import render as render_flat_csv


BASE_GRAPH = {
    "id": "root",
    "name": "Root",
    "type": "Foundation",
    "color": "#c8a84a",
    "children": [
        {
            "id": "department-of-energy",
            "name": "Department of Energy",
            "type": "Department",
            "children": [],
        }
    ],
}

TEST_TMP_ROOT = Path(__file__).resolve().parent / ".tmp"


class RunPipelineTests(unittest.TestCase):
    def test_run_pipeline_writes_graph_candidates_and_stats(self) -> None:
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            base_graph_path = tmp_path / "base.json"
            graph_output_path = tmp_path / "graph.json"
            candidate_output_path = tmp_path / "candidate_nodes.json"
            nodes_output_path = tmp_path / "expanded_nodes.json"
            edges_output_path = tmp_path / "expanded_edges.json"
            stats_output_path = tmp_path / "pipeline_stats.json"
            base_graph_path.write_text(json.dumps(BASE_GRAPH), encoding="utf-8")

            stats = run_pipeline(
                base_graph_path=base_graph_path,
                candidate_output_path=candidate_output_path,
                graph_output_path=graph_output_path,
                nodes_output_path=nodes_output_path,
                edges_output_path=edges_output_path,
                validity_report_output_path=tmp_path / "node_validity_report.json",
                enforce_export_gate=False,
                stats_output_path=stats_output_path,
                direct_payload_fetchers=[
                    lambda: {
                        "nodes": [
                            {
                                "id": "contractor-acme",
                                "name": "Acme Corp",
                                "type": "Corporation",
                                "sourceUrls": ["https://www.usaspending.gov/recipient/acme"],
                            }
                        ],
                        "edges": [
                            {
                                "source": "department-of-energy",
                                "target": "contractor-acme",
                                "type": "contracts_with",
                            }
                        ],
                    }
                ],
                discovery_fetchers={
                    "wikidata_records": lambda: [
                        {
                            "label": "Office of Grid Deployment",
                            "parentName": "Department of Energy",
                            "officialWebsite": "https://www.energy.gov/gdo/office-grid-deployment",
                            "wikidataId": "Q999",
                            "description": "Office discovered via Wikidata.",
                            "countryLabel": "United States",
                        }
                    ],
                    "official_directory_records": lambda: [],
                    "federal_register_records": lambda: [],
                },
            )

            graph = json.loads(graph_output_path.read_text(encoding="utf-8"))
            candidates = json.loads(candidate_output_path.read_text(encoding="utf-8"))
            saved_stats = json.loads(stats_output_path.read_text(encoding="utf-8"))

            self.assertTrue(graph_output_path.exists())
            self.assertTrue(candidate_output_path.exists())
            self.assertTrue(stats_output_path.exists())
            self.assertGreaterEqual(stats["new_nodes_added"], 1)
            self.assertEqual(saved_stats["nodes_after"], stats["nodes_after"])
            # Promoted into the graph, so no longer awaiting review: the queue
            # the site fetches must not carry it as a CANDIDATE stub as well.
            self.assertFalse(any(node["name"] == "Office of Grid Deployment" for node in candidates))
            self.assertGreaterEqual(stats["candidates_discovered"], 1)
            self.assertEqual(stats["candidate_nodes_written"], len(candidates))
            department = next(child for child in graph["children"] if child["id"] == "department-of-energy")
            self.assertTrue(any(child["id"] == "department-of-energy-office-of-grid-deployment" for child in department["children"]))
            self.assertIn("verification_breakdown", stats)
            self.assertFalse(stats["all_fetch_stages_failed"])
            # The flat CSV is rewritten with the graph: a stale one beside a new
            # graph is what the publish gate refuses.
            self.assertEqual((tmp_path / "nodes.csv").read_bytes(), render_flat_csv(graph).encode("utf-8"))
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)

    def test_the_committed_statistics_name_outputs_relative_to_the_repository(self) -> None:
        """pipeline_stats.json is committed and served: an absolute path in it
        publishes the machine's user folder."""
        self.assertEqual(repo_path(DEFAULT_OUTPUT_DIR / "graph.json"), "output/graph.json")
        elsewhere = Path(__file__).resolve().parent / ".tmp" / "graph.json"
        self.assertEqual(repo_path(elsewhere), str(elsewhere))

    def _gated_run(self, tmp_path: Path, gate) -> tuple[dict, dict[str, Path]]:
        base_graph_path = tmp_path / "base.json"
        base_graph_path.write_text(json.dumps(BASE_GRAPH), encoding="utf-8")
        paths = {name: tmp_path / f"{name}.json" for name in ("graph", "candidate_nodes", "expanded_nodes", "expanded_edges")}
        for path in paths.values():
            path.write_text('{"sentinel": true}', encoding="utf-8")
        stats = run_pipeline(
            base_graph_path=base_graph_path,
            candidate_output_path=paths["candidate_nodes"],
            graph_output_path=paths["graph"],
            nodes_output_path=paths["expanded_nodes"],
            edges_output_path=paths["expanded_edges"],
            validity_report_output_path=tmp_path / "node_validity_report.json",
            stats_output_path=tmp_path / "pipeline_stats.json",
            enforce_export_gate=False,
            direct_payload_fetchers=[lambda: {"nodes": [{"id": "contractor-acme", "name": "Acme", "type": "Corporation"}], "edges": []}],
            discovery_fetchers={},
            release_gate=gate,
        )
        return stats, paths

    def _assert_served_files_untouched(self, tmp_path: Path, paths: dict[str, Path]) -> None:
        for path in paths.values():
            self.assertEqual(path.read_text(encoding="utf-8"), '{"sentinel": true}', path.name)
        # Neither existed before the run, so neither may be left behind.
        self.assertFalse((tmp_path / "graph.min.json").exists())
        self.assertFalse((tmp_path / "nodes.csv").exists())

    def test_a_build_the_release_gate_refuses_leaves_the_served_files_as_they_were(self) -> None:
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            judged = []

            def refuse(graph_path: Path) -> int:
                # The gate holds the graph and the flat CSV together, so both
                # must already be the new build's when it reads them.
                graph = json.loads(graph_path.read_text(encoding="utf-8"))
                judged.append((graph.get("id"), (tmp_path / "nodes.csv").is_file()))
                return 1

            stats, paths = self._gated_run(tmp_path, refuse)
            self.assertEqual(judged, [("root", True)], "the gate judges the graph that was built, not the old one")
            self.assertTrue(stats["publication_blocked"])
            self.assertEqual(stats["stage_results"]["release_gate"], "error")
            self.assertTrue(any(error.startswith("release_gate:") for error in stats["stage_errors"]))
            saved = json.loads((tmp_path / "pipeline_stats.json").read_text(encoding="utf-8"))
            self.assertEqual((saved["mode"], saved["published_artifacts"]), ("blocked_run", "unchanged"))
            self._assert_served_files_untouched(tmp_path, paths)
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)

    def test_a_release_gate_that_raises_also_restores_the_served_files(self) -> None:
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            def crash(graph_path: Path) -> int:
                raise RuntimeError("the gate could not run")

            (tmp_path / "pipeline_stats.json").write_bytes(
                json.dumps({"mode": "offline_regeneration", "publication_blocked": False}).encode("utf-8")
            )
            with self.assertRaises(RuntimeError):
                self._gated_run(tmp_path, crash)
            # The run record must not go on describing the previous success.
            saved = json.loads((tmp_path / "pipeline_stats.json").read_text(encoding="utf-8"))
            self.assertEqual((saved["mode"], saved["publication_blocked"]), ("blocked_run", True))
            self.assertEqual(saved["stage_results"]["after_build"], "error")
            self.assertTrue(any("RuntimeError: the gate could not run" in error for error in saved["stage_errors"]))
            self.assertEqual(saved["previous_run"]["mode"], "offline_regeneration")
            self._assert_served_files_untouched(
                tmp_path, {name: tmp_path / f"{name}.json" for name in ("graph", "candidate_nodes", "expanded_nodes", "expanded_edges")}
            )
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)

    def test_a_build_the_release_gate_passes_is_published(self) -> None:
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            stats, paths = self._gated_run(tmp_path, lambda graph_path: 0)
            self.assertFalse(stats.get("publication_blocked"))
            self.assertEqual(json.loads(paths["graph"].read_text(encoding="utf-8"))["id"], "root")
            self.assertTrue((tmp_path / "nodes.csv").is_file())
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)

    def test_the_served_graph_is_held_to_the_publish_gate_and_a_scratch_build_is_not(self) -> None:
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            with mock.patch("data_pipeline.run_pipeline.run_release_gate", return_value=0) as gate:
                self._gated_run(tmp_path, None)
                gate.assert_not_called()
                with mock.patch("data_pipeline.run_pipeline.DEFAULT_GRAPH_OUTPUT", tmp_path / "graph.json"):
                    self._gated_run(tmp_path, None)
                gate.assert_called_once()
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)

    def test_run_pipeline_total_fetch_failure_preserves_outputs_and_reports(self) -> None:
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            base_graph_path = tmp_path / "base.json"
            graph_output_path = tmp_path / "graph.json"
            candidate_output_path = tmp_path / "candidate_nodes.json"
            nodes_output_path = tmp_path / "expanded_nodes.json"
            edges_output_path = tmp_path / "expanded_edges.json"
            stats_output_path = tmp_path / "pipeline_stats.json"
            base_graph_path.write_text(json.dumps(BASE_GRAPH), encoding="utf-8")

            sentinel = json.dumps({"sentinel": True})
            graph_output_path.write_text(sentinel, encoding="utf-8")
            nodes_output_path.write_text(sentinel, encoding="utf-8")
            edges_output_path.write_text(sentinel, encoding="utf-8")
            candidate_output_path.write_text(sentinel, encoding="utf-8")

            def fail() -> dict:
                raise RuntimeError("network down")

            stats = run_pipeline(
                base_graph_path=base_graph_path,
                candidate_output_path=candidate_output_path,
                graph_output_path=graph_output_path,
                nodes_output_path=nodes_output_path,
                edges_output_path=edges_output_path,
                validity_report_output_path=tmp_path / "node_validity_report.json",
                stats_output_path=stats_output_path,
                direct_payload_fetchers=[fail],
                discovery_fetchers={
                    "wikidata_records": fail,
                    "official_directory_records": fail,
                    "federal_register_records": fail,
                },
            )

            self.assertTrue(stats["all_fetch_stages_failed"])
            self.assertEqual(len(stats["stage_errors"]), 4)
            self.assertEqual(stats["nodes_after"], stats["nodes_before"])
            self.assertEqual(stats["new_nodes_added"], 0)
            # Existing outputs must not be overwritten by a base-graph-only export.
            self.assertEqual(graph_output_path.read_text(encoding="utf-8"), sentinel)
            self.assertEqual(nodes_output_path.read_text(encoding="utf-8"), sentinel)
            self.assertEqual(edges_output_path.read_text(encoding="utf-8"), sentinel)
            self.assertEqual(candidate_output_path.read_text(encoding="utf-8"), sentinel)
            self.assertTrue(stats_output_path.exists())
            # Wrappers (scheduler/nightly_update.run_once) read these nested keys.
            self.assertEqual(stats["build_validation"]["exported_edge_count"], 0)
            self.assertEqual(stats["outputs"]["graph"], str(graph_output_path))
            self.assertEqual(stats["outputs"]["expanded_nodes"], str(nodes_output_path))
            self.assertEqual(stats["outputs"]["expanded_edges"], str(edges_output_path))
            self.assertEqual(stats["outputs"]["candidate_nodes"], str(candidate_output_path))
            summary = format_pipeline_summary(stats)
            self.assertIn("stage_errors", summary)
            self.assertIn("RuntimeError", summary)
            self.assertIn("ALL FETCH STAGES FAILED", summary)
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)

    def test_a_source_that_returned_nothing_keeps_its_queued_candidates(self) -> None:
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            base_graph_path = tmp_path / "base.json"
            base_graph_path.write_text(json.dumps(BASE_GRAPH), encoding="utf-8")
            queue_path = tmp_path / "candidate_nodes.json"
            old = {"id": "candidate-old", "name": "Office of Old Notices", "discoveryMethod": "federal_register_listing_scan"}
            queue_path.write_text(json.dumps([old]), encoding="utf-8")

            def run(federal_register: list) -> list[str]:
                run_pipeline(
                    base_graph_path=base_graph_path,
                    candidate_output_path=queue_path,
                    graph_output_path=tmp_path / "graph.json",
                    nodes_output_path=tmp_path / "expanded_nodes.json",
                    edges_output_path=tmp_path / "expanded_edges.json",
                    validity_report_output_path=tmp_path / "node_validity_report.json",
                    stats_output_path=tmp_path / "pipeline_stats.json",
                    enforce_export_gate=False,
                    direct_payload_fetchers=[lambda: {"nodes": [{"id": "contractor-acme", "name": "Acme", "type": "Corporation"}], "edges": []}],
                    discovery_fetchers={"federal_register_records": lambda: federal_register},
                )
                return [record["name"] for record in json.loads(queue_path.read_text(encoding="utf-8"))]

            self.assertEqual(run([]), ["Office of Old Notices"])
            fresh = {"officeName": "Office of New Notices", "departmentName": "Department of Energy",
                     "sourceUrl": "https://www.federalregister.gov/d/example"}
            self.assertEqual(run([fresh]), ["Office of New Notices"])
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)

    def test_one_failed_federal_register_term_keeps_the_queued_notices(self) -> None:
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            base_graph_path = tmp_path / "base.json"
            base_graph_path.write_text(json.dumps(BASE_GRAPH), encoding="utf-8")
            queue_path = tmp_path / "candidate_nodes.json"
            old = {"id": "candidate-old", "name": "Office of Old Notices", "discoveryMethod": "federal_register_listing_scan"}
            queue_path.write_text(json.dumps([old]), encoding="utf-8")

            def answer(url, *, params, timeout=30):
                if params["conditions[term]"] != "office":
                    raise OSError("connection reset")
                if params["page"] > 1:
                    return {"results": []}
                return {"results": [{"title": "Office of New Notices", "html_url": "https://www.federalregister.gov/d/example",
                                     "agencies": [{"name": "Department of Energy"}]}]}

            with mock.patch.object(federal_register, "request_json", side_effect=answer), mock.patch("sys.stderr"):
                stats = run_pipeline(
                    base_graph_path=base_graph_path,
                    candidate_output_path=queue_path,
                    graph_output_path=tmp_path / "graph.json",
                    nodes_output_path=tmp_path / "expanded_nodes.json",
                    edges_output_path=tmp_path / "expanded_edges.json",
                    validity_report_output_path=tmp_path / "node_validity_report.json",
                    stats_output_path=tmp_path / "pipeline_stats.json",
                    enforce_export_gate=False,
                    direct_payload_fetchers=[lambda: {"nodes": [{"id": "contractor-acme", "name": "Acme", "type": "Corporation"}], "edges": []}],
                    discovery_fetchers={"federal_register_records": lambda: federal_register.crawl(pages=2, per_page=5, timeout=1)},
                )
            names = [record["name"] for record in json.loads(queue_path.read_text(encoding="utf-8"))]
            self.assertIn("Office of Old Notices", names)
            self.assertIn("Office of New Notices", names)
            self.assertEqual(stats["stage_results"]["federal_register_records"], "partial")
            self.assertTrue(any(w.startswith("federal_register_records: partial") for w in stats["stage_warnings"]), stats["stage_warnings"])
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)

    def test_a_blocked_run_record_names_no_path_on_this_machine(self) -> None:
        """An unreadable previous graph is reported by its full path, and the
        record that carries the message is committed and served."""
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            base_graph_path = tmp_path / "base.json"
            base_graph_path.write_text(json.dumps(BASE_GRAPH), encoding="utf-8")
            (tmp_path / "graph.json").write_bytes(b"<<<<<<< ours\n{}\n=======\n{}\n>>>>>>> theirs\n")
            with self.assertRaises(ValueError):
                run_pipeline(
                    base_graph_path=base_graph_path,
                    candidate_output_path=tmp_path / "candidate_nodes.json",
                    graph_output_path=tmp_path / "graph.json",
                    nodes_output_path=tmp_path / "expanded_nodes.json",
                    edges_output_path=tmp_path / "expanded_edges.json",
                    validity_report_output_path=tmp_path / "node_validity_report.json",
                    stats_output_path=tmp_path / "pipeline_stats.json",
                    enforce_export_gate=False,
                    direct_payload_fetchers=[lambda: {"nodes": [{"id": "contractor-acme", "name": "Acme", "type": "Corporation"}], "edges": []}],
                    discovery_fetchers={},
                )
            errors = json.loads((tmp_path / "pipeline_stats.json").read_text(encoding="utf-8"))["stage_errors"]
            self.assertTrue(any("graph.json exists but cannot be read" in error for error in errors), errors)
            for error in errors:
                for machine in (str(Path(__file__).resolve().parents[1]), str(Path.home())):
                    for form in (machine, machine.replace("\\", "/"), machine.replace("\\", "\\\\")):
                        self.assertNotIn(form, error)
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)

    def test_only_a_source_that_answered_in_full_replaces_its_queued_records(self) -> None:
        previous = [
            {"id": "fr-old", "discoveryMethod": "federal_register_listing_scan"},
            {"id": "dir-old", "discoveryMethod": "official_directory_leadership_scan"},
            {"id": "wd-old", "discoveryMethod": "wikidata_government_entity_scan"},
            {"id": "now-published", "discoveryMethod": "wikidata_government_entity_scan"},
            {"id": "unknown-method", "discoveryMethod": "leadership_template_expansion"},
        ]
        kept = carry_unanswered_candidates(
            [{"id": "fr-new"}], previous,
            stage_results={"federal_register_records": "data", "official_directory_records": "partial",
                           "wikidata_records": "error"},
            published_ids={"now-published"},
        )
        self.assertEqual([record["id"] for record in kept], ["fr-new", "dir-old", "wd-old"])

    def test_run_pipeline_silent_empty_fetches_preserve_outputs(self) -> None:
        # The real crawlers swallow network errors and return empty results
        # instead of raising, so a total outage arrives here as "no errors,
        # no data". The overwrite guard must fire on that signal too.
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            base_graph_path = tmp_path / "base.json"
            graph_output_path = tmp_path / "graph.json"
            candidate_output_path = tmp_path / "candidate_nodes.json"
            nodes_output_path = tmp_path / "expanded_nodes.json"
            edges_output_path = tmp_path / "expanded_edges.json"
            stats_output_path = tmp_path / "pipeline_stats.json"
            base_graph_path.write_text(json.dumps(BASE_GRAPH), encoding="utf-8")

            sentinel = json.dumps({"sentinel": True})
            graph_output_path.write_text(sentinel, encoding="utf-8")
            nodes_output_path.write_text(sentinel, encoding="utf-8")
            edges_output_path.write_text(sentinel, encoding="utf-8")
            candidate_output_path.write_text(sentinel, encoding="utf-8")

            stats = run_pipeline(
                base_graph_path=base_graph_path,
                candidate_output_path=candidate_output_path,
                graph_output_path=graph_output_path,
                nodes_output_path=nodes_output_path,
                edges_output_path=edges_output_path,
                validity_report_output_path=tmp_path / "node_validity_report.json",
                stats_output_path=stats_output_path,
                direct_payload_fetchers=[lambda: {"nodes": [], "edges": []}],
                discovery_fetchers={
                    "wikidata_records": lambda: [],
                    "official_directory_records": lambda: [],
                    "federal_register_records": lambda: [],
                },
            )

            self.assertTrue(stats["all_fetch_stages_failed"])
            self.assertEqual(stats["new_nodes_added"], 0)
            self.assertEqual(graph_output_path.read_text(encoding="utf-8"), sentinel)
            self.assertEqual(nodes_output_path.read_text(encoding="utf-8"), sentinel)
            self.assertEqual(edges_output_path.read_text(encoding="utf-8"), sentinel)
            self.assertEqual(candidate_output_path.read_text(encoding="utf-8"), sentinel)
            self.assertIn("ALL FETCH STAGES FAILED", format_pipeline_summary(stats))
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)

    def test_run_pipeline_partial_fetch_failure_still_writes_outputs(self) -> None:
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            base_graph_path = tmp_path / "base.json"
            graph_output_path = tmp_path / "graph.json"
            candidate_output_path = tmp_path / "candidate_nodes.json"
            nodes_output_path = tmp_path / "expanded_nodes.json"
            edges_output_path = tmp_path / "expanded_edges.json"
            stats_output_path = tmp_path / "pipeline_stats.json"
            base_graph_path.write_text(json.dumps(BASE_GRAPH), encoding="utf-8")

            def fail() -> dict:
                raise RuntimeError("network down")

            stats = run_pipeline(
                base_graph_path=base_graph_path,
                candidate_output_path=candidate_output_path,
                graph_output_path=graph_output_path,
                nodes_output_path=nodes_output_path,
                edges_output_path=edges_output_path,
                validity_report_output_path=tmp_path / "node_validity_report.json",
                enforce_export_gate=False,
                stats_output_path=stats_output_path,
                direct_payload_fetchers=[
                    fail,
                    lambda: {
                        "nodes": [
                            {
                                "id": "contractor-acme",
                                "name": "Acme Corp",
                                "type": "Corporation",
                            }
                        ],
                        "edges": [],
                    },
                ],
                discovery_fetchers={
                    "wikidata_records": lambda: [],
                    "official_directory_records": lambda: [],
                    "federal_register_records": lambda: [],
                },
            )

            self.assertFalse(stats["all_fetch_stages_failed"])
            self.assertEqual(len(stats["stage_errors"]), 1)
            self.assertIn("RuntimeError", stats["stage_errors"][0])
            self.assertTrue(graph_output_path.exists())
            self.assertIn("stage_errors", format_pipeline_summary(stats))
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)


    def test_run_pipeline_export_gate_prunes_nodes_without_cost(self) -> None:
        """With the gate on, a crawled node is pruned while the curated node
        beside it is published under the Treasury anchor.

        The crawled node is not uncosted — the cascade allocates it a share —
        but an allocated cost is never authoritative, so CostValidator rejects
        it (non_authoritative_cost_status) and, untrusted, it is pruned. Asserted
        on the written graph and the validity report rather than on
        new_nodes_added, which max(0, ...) makes zero for every outcome from
        "one crawler node pruned" to "whole tree pruned".
        """
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            base_graph_path = tmp_path / "base.json"
            graph_output_path = tmp_path / "graph.json"
            base_graph_path.write_text(json.dumps(BASE_GRAPH), encoding="utf-8")

            stats = run_pipeline(
                base_graph_path=base_graph_path,
                candidate_output_path=tmp_path / "candidate_nodes.json",
                graph_output_path=graph_output_path,
                nodes_output_path=tmp_path / "expanded_nodes.json",
                edges_output_path=tmp_path / "expanded_edges.json",
                validity_report_output_path=tmp_path / "node_validity_report.json",
                enforce_export_gate=True,
                stats_output_path=tmp_path / "pipeline_stats.json",
                direct_payload_fetchers=[
                    lambda: {
                        "nodes": [
                            {
                                "id": "contractor-acme",
                                "name": "Acme Corp",
                                "type": "Corporation",
                                "sourceUrls": ["https://www.usaspending.gov/recipient/acme"],
                            }
                        ],
                        "edges": [
                            {
                                "source": "department-of-energy",
                                "target": "contractor-acme",
                                "type": "contracts_with",
                            }
                        ],
                        "budgetSummary": {"government_total_outlay_amount": 3102409296183},
                    }
                ],
                discovery_fetchers={
                    "wikidata_records": lambda: [],
                    "official_directory_records": lambda: [],
                    "federal_register_records": lambda: [],
                },
            )

            self.assertEqual(stats["new_nodes_added"], 0)
            self.assertEqual(stats["nodes_delta"], 0)
            graph = json.loads(graph_output_path.read_text(encoding="utf-8"))
            ids = set()
            stack = [graph]
            while stack:
                node = stack.pop()
                ids.add(node["id"])
                stack.extend(node.get("children", []))
            self.assertIn("department-of-energy", ids)
            self.assertNotIn("contractor-acme", ids)
            self.assertEqual(graph["resolved_total_amount"], 3102409296183)
            self.assertEqual(graph["cost_status"], "root_total")
            report = json.loads((tmp_path / "node_validity_report.json").read_text(encoding="utf-8"))
            rejected = {item["id"]: item for item in report["cost_export_policy"]["rejected_nodes_sample"]}
            self.assertIn("contractor-acme", rejected)
            self.assertIn("non_authoritative_cost_status", rejected["contractor-acme"]["blocking_issue_codes"])
            self.assertIsNotNone(rejected["contractor-acme"]["resolved_total_amount"])
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)

    def test_run_pipeline_refuses_to_publish_without_treasury_total(self) -> None:
        """A partial outage must not overwrite a good graph with an empty one."""
        tmp_path = TEST_TMP_ROOT / f"run-pipeline-{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        try:
            base_graph_path = tmp_path / "base.json"
            graph_output_path = tmp_path / "graph.json"
            base_graph_path.write_text(json.dumps(BASE_GRAPH), encoding="utf-8")
            sentinel = "PUBLISHED-GRAPH-SENTINEL"
            graph_output_path.write_text(sentinel, encoding="utf-8")

            stats = run_pipeline(
                base_graph_path=base_graph_path,
                candidate_output_path=tmp_path / "candidate_nodes.json",
                graph_output_path=graph_output_path,
                nodes_output_path=tmp_path / "expanded_nodes.json",
                edges_output_path=tmp_path / "expanded_edges.json",
                validity_report_output_path=tmp_path / "node_validity_report.json",
                enforce_export_gate=True,
                stats_output_path=tmp_path / "pipeline_stats.json",
                direct_payload_fetchers=[
                    lambda: {
                        "nodes": [
                            {
                                "id": "contractor-acme",
                                "name": "Acme Corp",
                                "type": "Corporation",
                                "sourceUrls": ["https://www.usaspending.gov/recipient/acme"],
                            }
                        ],
                        "edges": [],
                    }
                ],
                discovery_fetchers={
                    "wikidata_records": lambda: [],
                    "official_directory_records": lambda: [],
                    "federal_register_records": lambda: [],
                },
            )

            self.assertEqual(graph_output_path.read_text(encoding="utf-8"), sentinel)
            self.assertTrue(
                any("Treasury budget summary" in error for error in stats["stage_errors"])
            )
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
