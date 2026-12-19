from __future__ import annotations

import json
import math
import re
import sys
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from data_pipeline.crawler.treasury_outlays import DATASET_URL as TREASURY_DATASET_URL
from data_pipeline.exporter.treasury_sections import (
    SectionTree,
    UNDISTRIBUTED_LABEL,
    is_total_row,
    plain_label,
)
from data_pipeline.processors.normalize_edges import EdgeRegistry
from data_pipeline.json_io import load_json_file, write_json_file
from data_pipeline.processors.budget_reconciliation import reconcile_nodes
from data_pipeline.processors.normalize_nodes import (
    NodeRegistry,
    load_existing_node_ids,
    merge_node,
    verify_node_sources,
)
from data_pipeline.validators.cost_validator import CostValidator
from data_pipeline.validators.node_requirements import NodeRequirements, generate_audit_report


DEFAULT_BASE_GRAPH = PROJECT_ROOT / "data" / "federal_gov_complete_1.json"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"
DEFAULT_GRAPH_OUTPUT = DEFAULT_OUTPUT_DIR / "graph.json"
DEFAULT_MIN_GRAPH_OUTPUT = DEFAULT_OUTPUT_DIR / "graph.min.json"
DEFAULT_NODES_OUTPUT = DEFAULT_OUTPUT_DIR / "expanded_nodes.json"
DEFAULT_EDGES_OUTPUT = DEFAULT_OUTPUT_DIR / "expanded_edges.json"
DEFAULT_VALIDITY_REPORT_OUTPUT = DEFAULT_OUTPUT_DIR / "node_validity_report.json"
DEFAULT_EVIDENCE_PATH = PROJECT_ROOT / "data" / "verification" / "evidence.json"
DEFAULT_SITES_PATH = PROJECT_ROOT / "data" / "verification" / "official_sites.json"
HIERARCHICAL_RELATIONSHIPS = {"reports_to", "subsidiary_of"}
# The optional suffix must end at a word boundary: without `\b`, "~2,000 total
# staff" read as 2,000 *trillion* because the "t" of "total" matched, and that
# node then took its parent's entire allocation.
COST_NUMBER_PATTERN = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s*(trillion|billion|million|thousand|tn|bn|mn|t|b|m|k)?\b", re.IGNORECASE)
YEAR_LIKE_PATTERN = re.compile(r"^(19|20)\d{2}$")
COST_EXPORT_FIELDS = (
    "resolved_total_amount",
    "cost_status",
    "cost_basis",
    "cost_validation",
    "costVerificationStatus",
    "costConfidenceScore",
    "costVerificationReason",
    "costSourceCount",
)
DERIVED_NODE_TYPE_KEYWORDS = (
    "office",
    "division",
    "position",
    "role",
    "staff",
    "employee",
    "leadership",
)


@dataclass
class BuildResult:
    nodes: list[dict[str, Any]]
    edges: list[dict[str, str]]
    graph: dict[str, Any]
    graph_path: Path
    min_graph_path: Path | None
    nodes_path: Path
    edges_path: Path
    validation: dict[str, Any]
    validity_report_path: Path | None = None


def iter_payload_items(payloads: Iterable[dict[str, Any]]) -> Iterable[dict[str, Any]]:
    for payload in payloads:
        if isinstance(payload, dict):
            yield payload


def count_payload_nodes(payloads: Iterable[dict[str, Any]]) -> int:
    total = 0
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        total += sum(1 for node in payload.get("nodes", []) if isinstance(node, dict))
    return total


def extract_budget_summary(payloads: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    selected_summary: dict[str, Any] | None = None
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        summary = payload.get("budgetSummary")
        if isinstance(summary, dict) and summary.get("government_total_outlay_amount") is not None:
            selected_summary = dict(summary)
    return selected_summary


def format_pipeline_summary(summary: dict[str, int]) -> str:
    return "\n".join(
        [
            "PIPELINE SUMMARY",
            "----------------",
            f"Initial node count: {summary['initial_node_count']}",
            f"Raw nodes loaded: {summary['raw_nodes_loaded']}",
            f"After normalization: {summary['nodes_after_normalization']}",
            f"After merge: {summary['nodes_after_merge']}",
            f"Nodes removed missing parent: {summary['nodes_removed_missing_parent']}",
            f"Nodes reattached to root: {summary['nodes_reattached_to_root']}",
            f"Nodes removed structural errors: {summary['nodes_removed_structural_errors']}",
            f"Final node count: {summary['final_node_count']}",
        ]
    )


def build_parent_index(edges: list[dict[str, str]]) -> dict[str, str]:
    parent_by_child: dict[str, str] = {}
    for edge in edges:
        if edge["type"] not in HIERARCHICAL_RELATIONSHIPS:
            continue
        parent_by_child.setdefault(edge["source"], edge["target"])
    return parent_by_child


def split_hierarchical_edges(edges: list[dict[str, str]], parent_by_child: dict[str, str]) -> list[dict[str, str]]:
    exported_edges: list[dict[str, str]] = []
    for edge in edges:
        if edge["type"] in HIERARCHICAL_RELATIONSHIPS and parent_by_child.get(edge["source"]) == edge["target"]:
            continue
        exported_edges.append(edge)
    return exported_edges


def load_base_graph(base_graph_path: str | Path) -> dict[str, Any]:
    path = Path(base_graph_path)
    if path.exists():
        payload = load_json_file(path, default_factory=dict)
        if isinstance(payload, dict):
            return payload
    return {
        "id": "root",
        "name": "Root",
        "type": "Foundation",
        "color": "#c8a84a",
        "desc": "Root of the graph.",
        "children": [],
    }


def carries_crawler_provenance(node: dict[str, Any]) -> bool:
    return bool(node.get("sourceUrls")) or node.get("rollup_total_amount") is not None or bool(node.get("budget_source"))


class UnreadablePublishedGraph(ValueError):
    """The previous graph is on disk and cannot be read back."""


def load_existing_graph_payload(graph_path: str | Path) -> dict[str, Any]:
    path = Path(graph_path)
    if not path.exists():
        return {"nodes": [], "edges": []}

    # A file that is there and cannot be parsed (truncated, conflict-marked) is
    # not an empty one: it carries the Treasury anchor and the costs, and a
    # build that skipped it would overwrite it with a graph that has neither.
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("its top level is not an object")
    except (OSError, ValueError) as error:
        raise UnreadablePublishedGraph(
            f"{path} exists but cannot be read as a graph ({error}). The graph was not rebuilt. "
            "Restore the file from version control, or move it aside to build without the previous publication."
        ) from error

    nodes: list[dict[str, Any]] = []
    for node, parent in walk_tree(payload):
        normalized = deepcopy(node)
        normalized["children"] = []
        # Tree-level fields of the root are not node fields.
        normalized.pop("relationships", None)
        normalized.pop("__budgetSummary", None)
        if parent and parent.get("id"):
            normalized["parentId"] = str(parent["id"])
        nodes.append(normalized)

    edges = list(payload.get("relationships", [])) if isinstance(payload.get("relationships"), list) else []
    result: dict[str, Any] = {"nodes": nodes, "edges": edges}
    budget_summary = payload.get("__budgetSummary") or payload.get("budgetSummary")
    if isinstance(budget_summary, dict):
        result["budgetSummary"] = budget_summary
    return result


#: Exactly the node fields `js/` reads, and nothing else.
#:
#: `graph.json` is the pipeline's own state file as well as the site's data:
#: `load_existing_graph_payload` re-feeds it on the next build, `merge_node`
#: copies forward any key it does not handle, and the Treasury family,
#: `synthetic` and the root anchor exist nowhere else on disk — so a field
#: stripped from *that* file is data lost. The release gate, `node_audit.py`
#: and `nominate.py` read it too. So it is left whole, and this is the list
#: for a separate, pruned copy the browser fetches instead (`graph.min.json`).
#:
#: The list is the frontend's actual read set, established by auditing every
#: file in `js/`. That audit is trustworthy in a way it would not be for most
#: code: `js/` contains no `Object.keys`/`for...in`/`hasOwnProperty` and no
#: bracket access with a variable key on node data, so a field is read only if
#: it is named. `normalizeNode`'s `{...DEFAULT_NODE, ...rawNode}` carries every
#: key through without naming any, so an absent key is simply absent.
#:
#: Nested objects are kept whole — the panel reads many sub-keys of each, and
#: they are small enough that pruning inside them buys little and risks much.
MINIMAL_GRAPH_FIELDS = (
    # identity, layout and label
    "id", "name", "type", "color", "children",
    # the description block: the curated prose, its provenance label, and
    # the Government Manual's own description of the unit beside it
    "desc", "descriptionSource", "descriptionOfficial",
    # the figures the panel prints beside the name
    "budget", "employees", "employeesOfficial", "employeesOfficialSource", "payrollOfficial",
    # cost badge, amount and the note explaining which of the two it is
    "cost_status", "resolved_total_amount", "cost_basis", "cost_validation",
    "costVerificationStatus", "cost_weight_dispute", "rollup_total_amount",
    "measured_net_beneath", "treasury_external_section", "treasury_section",
    "synthetic", "amount_kind", "budget_as_of",
    # a unit the statement prints lines beneath and totals nowhere: the stamp,
    # the lines by printed name and amount, and the sentence the panel prints
    # under the figure (the receipts lines carry the same component list)
    "treasury_header_sum", "treasury_component_rows", "treasury_header_sum_note",
    # a printed line that is also one of those lines, applied to a unit the
    # header-sum node does not contain: which node's figure already holds the
    # money, and the sentence saying it is kept out of the parent's arithmetic
    "treasury_counted_in_header_sum", "treasury_counted_in_header_sum_note",
    # how a measured unit's total adds up from the statement's own parts: each
    # part, where it landed in this graph, the three sums and what is not
    # attributed (treasury_sums.py)
    "treasury_sum",
    # the verification box
    "sourceUrls", "sourceTypes", "sourceCount", "lastVerified",
    "verificationStatus", "confidenceScore", "verificationMethod",
    "verificationMatchedIn", "verificationMatchRule", "verificationMatchedText",
    "verificationFailure", "verificationFailureSource", "directoryListing",
    "pageReadNotNamed", "verificationUnread",
    # a recorded reason no official document can be read for the unit: the
    # verifier's name floor, or the nomination ledger's latest decline, with
    # the note the panel quotes
    "verificationNoDocument",
    # an explained blank where no held money document prints a figure for the
    # unit: the kind, the rows that do carry the name, and the shared document
    # list (cost_no_document.py)
    "costNoDocument",
    # the pay analogue on a post no document prices: the unpriced report's
    # reason, the kind the held pay documents support, the title as a document
    # prints it, and a reference to the root's `__heldPayDocuments` list
    # (pay_no_document.py)
    "payNoDocument",
    # the alternative name a claim was reached through, and the basis the
    # reviewed table states for it; the panel quotes both names
    "verificationAliasMatch",
    # the placement line, which is evidence for the edge above the node
    "placementVerified", "placementVerifiedAt", "placementUrl", "placementMethod",
    "placementMatchedText", "placementMatchRule", "placementMatchedIn",
    "placementCheckable", "placementDirectoryDisagreement", "placementDirectoryAncestor",
    # the pages a not-listed placement read, so the negative names them
    "placementUrlsRead",
    # what a name's own stated count says, and what the tree carries
    "childrenIncomplete", "statedChildCount", "carriedChildCount", "representsPosts",
    # the three pay blocks, each a different kind of claim
    "positionListing", "positionPayRate", "positionStatutoryPay", "positionReportedPay",
    "positionSchedulePay",
    # the base-pay RANGE a salary table states for the listing's pay plan or
    # grade: a minimum and a maximum, never a rate, and never a cost
    "positionGradePay",
    # a pay-schedule TIER band, from a schedule that names the title with no
    # listing underneath it (the VA's Title 38 ranges)
    "positionTierPay",
    # a figure NO document states: a statutory parity provision names the
    # tier, the Judicial Compensation table prices the tier, and the block
    # carries both documents, the count and what that count is worth
    "positionDerivedPay",
    # a statute sets the post's pay by reference to an Executive Schedule
    # level, and OPM's table prices the level; an Inspector General's adds
    # the Act's 3 percent, arithmetic the block carries in the open
    "positionTierReferencePay",
    # a statute fixes the post's GRADE, 37 U.S.C. 201 assigns the grade a pay
    # grade, and Schedule 8 of the pay-adjustment order prices it by the
    # month; the block carries the monthly figure as printed and the twelve
    # months of arithmetic in the open
    "positionMilitaryPay",
    # OPM's CURRENT PLUM export: the listing of the post as it stands now,
    # and the rate of basic pay that export prints for the one row under the
    # title -- a second document beside the archive's listing, never a cost
    "positionCurrentListing", "positionCurrentPay",
    # USAJOBS vacancy announcements listing a title family at a pay plan and
    # grade: the listing a GS base range hangs off where no PLUM listing
    # reports the post. Not evidence the node exists, and never a salary
    "positionVacancyListing",
    # who pays the post, where committed official documents say it is not
    # the federal government: a post of one of DOE's sixteen contractor-
    # operated laboratories. Never a rate, never a cost, never a source
    "positionEmployer",
    # the Government Manual's listing of a post in its own agency's entry,
    # with the leadership table's own "updated" footer, which the panel
    # prints because some tables are years older than the edition
    "govmanListing", "govmanEntry", "govmanOfficeEntry",
    "govmanListing", "govmanEntry",
    # The title an official stated for themselves when signing one published
    # Federal Register document, with that document and its date: evidence
    # the post existed and was filled then, and never a claim about now
    "federalRegisterSignature",
    # USAspending File A gross outlays, beside the cost and never in it
    "usaspendingOutlays",
    # USAspending's FY2025 object-class breakdown: what an agency's
    # obligations were spent ON, staff pay first; never the cost
    "spendingByKind",
    # Treasury's audited Statement of Net Cost, likewise beside and never in
    "auditedNetCost",
    # OMB's budget authority and outlays for the last completed fiscal year,
    # likewise beside the cost and never in it
    "ombBudget",
    # What a chamber paid out for a committee's account over its report's
    # period, beside the estimate and never in it (committee_disbursements.py)
    "committeeDisbursements",
    # A completed year's net outlays for the reviewed accounts of the Combined
    # Statement, likewise beside the cost and never in it (combined_statement.py)
    "combinedStatementOutlays",
    # whether the government still has this unit. Absent means it does; the
    # viewer hides a superseded one unless asked, and the panel says what
    # replaced it and quotes the page that says so.
    "lifecycle", "supersededOn", "supersededBy", "supersededSource",
)

#: Root-only keys the viewer also needs: the anchor's period label, which the
#: panel applies to every figure, and the edge index.
#: `__heldPayDocuments` is the one list every `payNoDocument` block refers to
#: (pay_no_document.py): six documents, stored once on the root in both copies.
#: `__sourceRegistry` is the source registry's derived block (freshness.py):
#: each source's cycle, the copy in use and what is due, which the panel reads
#: against the reader's own date to mark a figure's source overdue.
MINIMAL_GRAPH_ROOT_FIELDS = ("__budgetSummary", "relationships", "__heldPayDocuments", "__sourceRegistry")


#: Blocks whose `documents` list is identical across many nodes. In the viewer
#: copy each such list is stored ONCE on the root, under `__sharedDocuments`,
#: and the block carries `documentsRef` instead: the employer block repeats the
#: same three documents' quotes on each of its 112 posts, about 1.9 KB a node.
#: graph.json keeps every block whole (the gate reads it there); only the
#: browser's copy is deduplicated, and the panel resolves the reference.
#: `costNoDocument` since 2026-10-22: the same seven-document list on every
#: organisation left with only an estimate, stored once.
SHARED_DOCUMENT_BLOCKS = ("positionEmployer", "costNoDocument")


def share_repeated_documents(root: dict[str, Any]) -> None:
    shared: dict[str, Any] = {}
    keys: dict[str, str] = {}
    stack = [root]
    while stack:
        node = stack.pop()
        stack.extend(child for child in node.get("children", []) if isinstance(child, dict))
        for field in SHARED_DOCUMENT_BLOCKS:
            block = node.get(field)
            if not isinstance(block, dict) or not isinstance(block.get("documents"), list):
                continue
            serial = json.dumps(block["documents"], sort_keys=True, ensure_ascii=False)
            if serial not in keys:
                keys[serial] = f"{field}-{len(keys) + 1}"
                shared[keys[serial]] = block["documents"]
            del block["documents"]
            block["documentsRef"] = keys[serial]
    if shared:
        root["__sharedDocuments"] = shared


def prune_graph_for_viewer(node: dict[str, Any], *, is_root: bool = True) -> dict[str, Any]:
    """The published tree with every field the browser never reads removed."""
    keys = MINIMAL_GRAPH_FIELDS + (MINIMAL_GRAPH_ROOT_FIELDS if is_root else ())
    result: dict[str, Any] = {key: deepcopy(node[key]) for key in keys if key in node}
    children: list[dict[str, Any]] = []
    for child in node.get("children", []):
        if isinstance(child, dict):
            children.append(prune_graph_for_viewer(child, is_root=False))
    result["children"] = children
    if is_root:
        share_repeated_documents(result)
    return result


def is_placeholder_generated_node(node: dict[str, Any], *, existing_ids: set[str]) -> bool:
    node_id = str(node.get("id") or "").strip()
    node_name = str(node.get("name") or "").strip()
    if node_id in existing_ids:
        return False
    return node_id == "unnamed-node" and node_name == "Unnamed Node"


def walk_tree(root: dict[str, Any]) -> Iterable[tuple[dict[str, Any], dict[str, Any] | None]]:
    stack: list[tuple[dict[str, Any], dict[str, Any] | None]] = [(root, None)]
    while stack:
        current, parent = stack.pop()
        yield current, parent
        children = [child for child in current.get("children", []) if isinstance(child, dict)]
        stack.extend((child, current) for child in reversed(children))


def index_tree(root: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    node_map: dict[str, dict[str, Any]] = {}
    parent_map: dict[str, str] = {}
    for node, parent in walk_tree(root):
        node_id = str(node.get("id") or "").strip()
        if not node_id:
            continue
        node_map[node_id] = node
        if parent and parent.get("id"):
            parent_map[node_id] = str(parent["id"])
    return node_map, parent_map


def safe_attach_child(
    parent: dict[str, Any],
    child: dict[str, Any],
    *,
    parent_map: dict[str, str],
) -> bool:
    parent_id = str(parent.get("id") or "").strip()
    child_id = str(child.get("id") or "").strip()
    if not parent_id or not child_id or parent_id == child_id:
        return False
    if any(str(existing.get("id") or "") == child_id for existing in parent.get("children", [])):
        parent_map[child_id] = parent_id
        return True

    if child_id in parent_map:
        # Already attached elsewhere in the tree; attaching again duplicates the subtree.
        return False

    cursor_id = parent_id
    while cursor_id:
        if cursor_id == child_id:
            return False
        cursor_id = parent_map.get(cursor_id, "")

    parent.setdefault("children", []).append(child)
    parent_map[child_id] = parent_id
    return True


def build_graph_tree(
    *,
    base_graph_path: str | Path,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, str]],
    stats: dict[str, int] | None = None,
) -> dict[str, Any]:
    root = deepcopy(load_base_graph(base_graph_path))
    node_map, parent_map = index_tree(root)
    root_id = str(root.get("id") or "root")
    curated_ids = set(node_map)
    cycle_fallback_root_attachments = 0
    unattached_missing_parent = 0

    for node in nodes:
        normalized_node = dict(node)
        normalized_node["children"] = []
        node_id = normalized_node["id"]
        existing = node_map.get(node_id)
        if existing:
            # The curated file is the authority on what a base node is called
            # and what it is. A payload copy has been through normalize_name —
            # and every real run re-feeds the previous graph.json as a payload,
            # so without this the merge rewrote "Deputy Director / COO" to
            # "Deputy Director COO" on each rebuild (the 16 names 270ac18 had
            # to restore by hand).
            curated = {key: existing.get(key) for key in ("name", "type")} if node_id in curated_ids else {}
            merge_node(existing, normalized_node)
            for key, value in curated.items():
                if value:
                    existing[key] = value
        else:
            node_map[node_id] = normalized_node

    for node in nodes:
        node_id = node["id"]
        attached_node = node_map[node_id]
        parent_id = str(node.get("parentId") or "").strip()
        if parent_id and parent_id in node_map and parent_id != node_id:
            if safe_attach_child(node_map[parent_id], attached_node, parent_map=parent_map):
                attached_node["parentId"] = parent_id
                attached_node.pop("attachToRoot", None)
            elif node_id in parent_map:
                # Node already lives in the tree; keep that placement, drop the stale hint.
                attached_node.pop("parentId", None)
                attached_node.pop("attachToRoot", None)
            elif node_id != root_id and safe_attach_child(root, attached_node, parent_map=parent_map):
                # Attaching under the named parent would create a cycle. Falling back to
                # root keeps the cluster in the tree rather than dropping it silently.
                attached_node.pop("parentId", None)
                attached_node.pop("attachToRoot", None)
                cycle_fallback_root_attachments += 1
            continue
        if node.get("attachToRoot") and node_id != root_id:
            safe_attach_child(root, attached_node, parent_map=parent_map)
            continue
        if node_id != root_id and node_id not in parent_map:
            # Its parent was itself dropped, so it names a parent no tree has.
            # Validation kept it (the parent was a known input id); here it
            # falls off silently unless counted.
            unattached_missing_parent += 1

    if stats is not None:
        stats["cycle_fallback_root_attachments"] = cycle_fallback_root_attachments
        stats["nodes_unattached_missing_parent"] = unattached_missing_parent

    root["relationships"] = list(edges)
    return root


def round_currency(value: float | None) -> float | None:
    if value is None:
        return None
    return round(float(value), 2)


def parse_cost_amount(value: Any) -> float | None:
    if value in (None, "", "null"):
        return None
    if isinstance(value, (int, float)):
        return float(value)

    text = str(value).strip()
    if not text:
        return None

    matches = COST_NUMBER_PATTERN.findall(text.replace("$", " "))
    if matches:
        parsed_values: list[float] = []
        year_like_values: list[float] = []
        for number_text, suffix in matches:
            if not number_text:
                continue
            try:
                number = float(number_text.replace(",", ""))
            except ValueError:
                continue
            normalized_suffix = str(suffix or "").strip().lower()
            if not normalized_suffix and YEAR_LIKE_PATTERN.match(number_text):
                # "1,200 (2023 est.)" carries a year, not a second figure. Keep
                # it only as a last resort, when nothing else was written.
                year_like_values.append(number)
                continue
            multiplier = {
                "k": 1e3,
                "thousand": 1e3,
                "m": 1e6,
                "mn": 1e6,
                "million": 1e6,
                "b": 1e9,
                "bn": 1e9,
                "billion": 1e9,
                "t": 1e12,
                "tn": 1e12,
                "trillion": 1e12,
            }.get(normalized_suffix, 1.0)
            parsed_values.append(number * multiplier)
        if parsed_values:
            if len(parsed_values) > 1 and re.search(r"\+|\bplus\b", text, re.IGNORECASE) and ";" not in text:
                # "~2.9 million civilian + 1.4 million active military" is a
                # headcount of 4.3M, not of 2.9M.
                return float(sum(parsed_values))
            return max(parsed_values, key=abs)
        if year_like_values:
            return max(year_like_values, key=abs)

    normalized = re.sub(r"[^0-9.\-]", "", text)
    if not normalized:
        return None
    try:
        return float(normalized)
    except ValueError:
        return None


#: Position titles that were stamped, word for word, under many unrelated
#: organisations rather than independently curated for each — the leadership
#: office every cabinet department carries beneath its Secretary, and the
#: smaller version of the same stamp under 76 sub-agencies (46 of them with
#: nothing else beneath them at all: DIA, NSA, NGA, NRO, DARPA, TVA, NCUA,
#: PBGC and 38 more). Confirmed by exact recurrence count, not guessed: six
#: of these titles occur at precisely the same 15 organisations —
#: `Executive Secretary`, `Deputy Inspector General`, `Deputy General
#: Counsel`, `Deputy CFO / Controller`, `Deputy CIO`, `Diversity & Inclusion
#: Officer` — which is exactly the federal government's 15 cabinet
#: departments and nothing else; `General Counsel` (92), `Chief Financial
#: Officer` (81), `Inspector General` (80), `Chief of Staff` (71) and `Chief
#: Information Officer` (47) are the same stamp's smaller variant, present
#: at both the departments and the 76 sub-agencies.
#:
#: A node this small is not proof of a small organisation, and a node this
#: large is not proof of a large one: the count is an artefact of how many
#: generic admin slots someone thought to write down, uncorrelated with the
#: unit's real size, and it inflates whichever sibling happens to have more
#: of them counted the same way real, individually-curated structure would.
#: BSEE and BOEM are not examples of this — checked directly: neither
#: carries any of these titles, both have bespoke ones (Regional Director —
#: Gulf of Mexico, Petroleum Engineer, ...), and both are weighted by their
#: own `employees` figure, never by subtree size. An earlier note here named
#: them as the reason for this exclusion; that was wrong, and is corrected.
#:
#: Exact string match only, never a substring: `Inspector General (DoJ IG
#: covers FBI)` and `Chief of Staff of the Air Force` are real, distinct,
#: individually-curated positions that happen to contain one of these
#: strings, and must keep counting. `Deputy Administrator` and `Director of
#: Human Resources` were checked and excluded from this list: the first
#: always pairs with a real, org-specific `Administrator` title (TTB, DEA,
#: FSA, ...) rather than standing alone as boilerplate, and the second's
#: occurrences span legislative support offices and NASA field centers with
#: no shared parent pattern — neither is evidenced as the same mechanical
#: stamp the way the titles below are.
GENERIC_ADMINISTRATIVE_TITLES = frozenset({
    "General Counsel",
    "Chief Financial Officer",
    "Inspector General",
    "Chief of Staff",
    "Chief Information Officer",
    "Deputy Director",
    "Deputy Director / Vice Chair",
    "Executive Secretary",
    "Deputy Inspector General",
    "Deputy General Counsel",
    "Deputy CFO / Controller",
    "Deputy CIO",
    "Chief Human Capital Officer",
    "Diversity & Inclusion Officer",
    "Director of Legislative Affairs",
    "Director of Public Affairs",
})


def is_generic_administrative_title(node: dict[str, Any]) -> bool:
    """A position node whose entire evidentiary content is the stamped
    admin-office boilerplate, not anything specific to this organisation."""
    if str(node.get("type") or "").casefold() != "position":
        return False
    return str(node.get("name") or "") in GENERIC_ADMINISTRATIVE_TITLES


def compute_subtree_sizes(root: dict[str, Any]) -> dict[str, int]:
    """How much weight the cost cascade's `subtree_weight` fallback (and the
    implied-weight rate it derives from dollar- or headcount-evidenced
    siblings, see `resolve_sibling_weights`) gives each node's descendants.

    Not a census: a node matching `is_generic_administrative_title`
    contributes nothing to its ancestors' counted size, because its presence
    says nothing about the size of the organisation it sits under. It still
    recurses into that node's own children (there are none, in practice —
    every instance checked is a leaf), so real structure beneath a stamped
    title, should one ever be curated, would still count.

    Nor does an appropriation account added from the Treasury's Combined
    Statement (`is_combined_statement_account_line`, since 2026-10-21): it is
    an account standing beside a unit's divisions, not structure, so adding one
    beneath the Architect of the Capitol must not grow the Legislative Branch's
    support agencies against the joint committees by subtree size. Its own size
    is still 1, so an implied weight for it stays defined. The receipts lines
    and "Interest on the Public Debt" still count; excluding every Treasury
    accounting line moves 82 nodes and is recorded as an open decision
    (CURATION.md §22.9).
    """
    sizes: dict[str, int] = {}

    def visit(node: dict[str, Any]) -> int:
        total = 0 if is_generic_administrative_title(node) else 1
        if is_superseded_node(node):
            # A unit the government has replaced contributes nothing to its
            # ancestors' counted size, and neither does anything beneath it:
            # the whole subtree is history, and counting it would make an
            # organisation's estimated share reflect units it no longer has.
            sizes[str(node.get("id") or "").strip()] = 0
            return 0
        for child in node.get("children", []):
            if isinstance(child, dict):
                total += visit(child)
        node_id = str(node.get("id") or "").strip()
        if node_id:
            sizes[node_id] = total
        return 0 if is_combined_statement_account_line(node) else total

    visit(root)
    return sizes


def normalize_type_key(value: Any) -> str:
    return str(value or "").strip().lower()


def is_derived_node_type(node: dict[str, Any]) -> bool:
    type_name = normalize_type_key(node.get("type"))
    return any(keyword in type_name for keyword in DERIVED_NODE_TYPE_KEYWORDS)


def annotate_proof_tree(
    node: dict[str, Any],
    *,
    parent_is_proven: bool,
    is_root: bool = False,
    trusted_node_ids: set[str] | None = None,
    prune_unproven: bool = True,
) -> tuple[dict[str, int], bool]:
    verify_node_sources(node)
    trusted_node_ids = trusted_node_ids or set()
    node_id = str(node.get("id") or "").strip()
    is_trusted_baseline = node_id in trusted_node_ids
    node["parentProven"] = bool(parent_is_proven)
    direct_proven = bool(node.get("existsProven"))
    proof_source_count = int(node.get("proofSourceCount") or 0)

    if is_root:
        node["existsProven"] = True
        node["parentProven"] = True
        node["proofStatus"] = "root"
        node["proofReason"] = "graph_root"
        keep_node = True
    elif direct_proven:
        node["proofStatus"] = "proven"
        node["proofReason"] = node.get("proofReason") or "official_source_recorded"
        keep_node = True
    elif is_trusted_baseline:
        node["proofStatus"] = "baseline"
        node["proofReason"] = "trusted_base_graph"
        keep_node = True
    elif parent_is_proven and is_derived_node_type(node):
        node["proofStatus"] = "derived"
        node["proofReason"] = "derived_from_proven_parent"
        keep_node = True
    else:
        node["proofStatus"] = "unproven"
        if proof_source_count == 0:
            node["proofReason"] = "no_evidence_recorded"
        else:
            node["proofReason"] = "insufficient_direct_proof"
        keep_node = False

    counts = {str(node["proofStatus"]): 1}
    kept_children: list[dict[str, Any]] = []
    for child in node.get("children", []):
        if not isinstance(child, dict):
            continue
        child_counts, child_keep = annotate_proof_tree(
            child,
            parent_is_proven=keep_node,
            is_root=False,
            trusted_node_ids=trusted_node_ids,
            prune_unproven=prune_unproven,
        )
        for key, value in child_counts.items():
            counts[key] = counts.get(key, 0) + value
        if child_keep or not prune_unproven:
            kept_children.append(child)
    node["children"] = kept_children
    return counts, keep_node if prune_unproven else True


def filter_relationships_to_kept_nodes(root: dict[str, Any]) -> None:
    kept_node_ids = {
        str(node.get("id") or "").strip()
        for node, _ in walk_tree(root)
        if str(node.get("id") or "").strip()
    }
    relationships = root.get("relationships")
    if not isinstance(relationships, list):
        root["relationships"] = []
        return
    root["relationships"] = [
        edge
        for edge in relationships
        if isinstance(edge, dict)
        and str(edge.get("source") or "").strip() in kept_node_ids
        and str(edge.get("target") or "").strip() in kept_node_ids
    ]


def get_node_official_total(node: dict[str, Any]) -> float | None:
    amount = parse_cost_amount(node.get("rollup_total_amount"))
    # A line of exactly zero is "nothing reported", not a measured $0: it
    # would publish as official/verified $0.00 and skip the sub-cent guard.
    return None if amount is None or amount == 0 else amount


# A weight only means something next to weights in the same unit. Dollars from a
# `budget` string, a headcount and a subtree node count cannot share one
# denominator: summed together, whichever sibling carried the dollar figure took
# essentially the whole parent total (the IRS at $385B beside the Secretary of the
# Treasury at $32; 120 published nodes at $0.00).
WEIGHT_BASIS_CLASSES = {
    "disbursement_weight": "disbursements",
    "implied_disbursement_weight": "disbursements",
    "combined_statement_weight": "combined_statement",
    "implied_combined_statement_weight": "combined_statement",
    "annual_budget_weight": "dollars",
    "budget_weight": "dollars",
    "direct_outlay_weight": "dollars",
    "implied_budget_weight": "dollars",
    "employee_weight": "employees",
    "implied_employee_weight": "employees",
    "subtree_weight": "subtree",
}


def get_subtree_weight(node: dict[str, Any], subtree_sizes: dict[str, int]) -> float:
    node_id = str(node.get("id") or "").strip()
    return float(max(subtree_sizes.get(node_id, 1), 1))


# Disbursements first: they are the one dollar weight a document states (the
# chamber's own statement of what it paid out for a committee's account),
# where every other dollar weight is an uncited curated figure. The Combined
# Statement's net outlays for a reviewed account are the second such weight
# (combined_statement.py); the two never meet in one sibling set.
WEIGHT_CLASS_PRIORITY = ("disbursements", "combined_statement", "dollars", "employees", "subtree")

IMPLIED_WEIGHT_BASES = {
    "disbursements": "implied_disbursement_weight",
    "combined_statement": "implied_combined_statement_weight",
    "dollars": "implied_budget_weight",
    "employees": "implied_employee_weight",
}

# The classes whose weights are dollar figures. In a sibling set split by one
# of them a post takes no weight at all (since 2026-10-21, the owner's
# decision): a post is not a budget unit, so a dollar rate implied for it
# would withhold a share of real money from every unit beside it and publish
# that share as nobody's. In a headcount or subtree-size split a post still
# counts, because there the organisation really is that many people or nodes.
DOLLAR_WEIGHT_CLASSES = frozenset({"disbursements", "combined_statement", "dollars"})
POST_UNWEIGHTED_BASIS = "post_unweighted_beside_dollar_figures"


def disbursement_document_key(node: dict[str, Any]) -> tuple[str, str, str] | None:
    """The statement and period a committee's disbursements were read from.

    Two committees' disbursements divide one pool only when one statement
    printed both for one period: a House quarter beside a Senate half-year
    would weight one chamber's committees against the other's by the length
    of the period each document happens to cover.
    """
    block = node.get("committeeDisbursements")
    if not isinstance(block, dict):
        return None
    document = block.get("document") if isinstance(block.get("document"), dict) else {}
    period = block.get("period") if isinstance(block.get("period"), dict) else {}
    key = (str(document.get("sha256") or ""), str(period.get("start") or ""), str(period.get("end") or ""))
    return key if all(key) else None


def combined_statement_document_key(node: dict[str, Any]) -> tuple[str, str] | None:
    """The chapter and fiscal year a node's Combined Statement figure was read from.

    None for a node with no block, and for one the Treasury files under another
    section than the graph's: that figure is published as printed and never
    divides a pool here, as an external-section Treasury line never does.
    """
    block = node.get("combinedStatementOutlays")
    if not isinstance(block, dict):
        return None
    section = block.get("treasurySection") if isinstance(block.get("treasurySection"), dict) else {}
    if section.get("filedInAnotherSection") is not False:
        return None
    document = block.get("document") if isinstance(block.get("document"), dict) else {}
    key = (str(document.get("xlsxSha256") or ""), str(block.get("fiscalYear") or ""))
    return key if all(key) else None


def resolve_sibling_weights(
    weighted_children: list[tuple[dict[str, Any], float, str]],
    subtree_sizes: dict[str, int],
) -> tuple[list[tuple[dict[str, Any], float, str]], str | None, bool]:
    """Put every weighted sibling on one unit before their weights are summed.

    When the siblings disagree, the best-evidenced class present wins
    (dollars, then headcount, then size) and each sibling that lacks it is
    given an implied weight: the class's rate per node among the siblings
    that report it, times the sibling's own subtree size. That states one
    assumption — an unreported unit costs what its reported siblings cost per
    node — instead of discarding every curated figure the moment one sibling
    lacks one (the earlier fallback to size alone put a $27M agency at $8.8B
    beside its own budget note). Returns the rewritten list, the class used,
    and whether any sibling was implied.
    """
    if not weighted_children:
        return weighted_children, None, False
    # Disbursements weight a sibling set only when one statement printed every
    # one of them for one period; otherwise each such sibling falls back to the
    # weight it would have carried without the block.
    documents = {
        disbursement_document_key(child)
        for child, _, basis in weighted_children
        if basis == "disbursement_weight"
    }
    if len(documents) > 1:
        weighted_children = [
            (child, *get_node_weight(child, subtree_sizes, use_disbursements=False))
            if basis == "disbursement_weight"
            else (child, weight, basis)
            for child, weight, basis in weighted_children
        ]
    # The Combined Statement's figures weight a sibling set only where EVERY
    # sibling that is a unit carries one, from one chapter for one year -- no
    # unit's share is ever implied from them. A post never carries one (a post
    # is not a budget unit); it keeps its weight as everywhere else in the
    # cascade, implied at its siblings' rate. Anything short of that and each
    # such sibling falls back to the weight it carries without the block.
    combined = [child for child, _, basis in weighted_children if basis == "combined_statement_weight"]
    if combined:
        units = [child for child, _, _ in weighted_children if not is_post_node(child)]
        keys = {combined_statement_document_key(child) for child in combined}
        every_unit = all(basis == "combined_statement_weight"
                         for child, _, basis in weighted_children if not is_post_node(child))
        if not (every_unit and len(keys) == 1 and len(units) >= 2):
            weighted_children = [
                (child, *get_node_weight(child, subtree_sizes, use_combined_statement=False))
                if basis == "combined_statement_weight"
                else (child, weight, basis)
                for child, weight, basis in weighted_children
            ]
    classes = {WEIGHT_BASIS_CLASSES.get(basis, "subtree") for _, _, basis in weighted_children}
    if len(classes) == 1:
        return weighted_children, next(iter(classes)), False
    dominant = next(cls for cls in WEIGHT_CLASS_PRIORITY if cls in classes)
    if dominant in DOLLAR_WEIGHT_CLASSES:
        # A post takes no share of a dollar split; see DOLLAR_WEIGHT_CLASSES.
        # No post carries a dollar figure of its own, so every post here is
        # one that would otherwise have been implied.
        weighted_children = [
            (child, 0.0, POST_UNWEIGHTED_BASIS)
            if is_post_node(child) and WEIGHT_BASIS_CLASSES.get(basis, "subtree") != dominant
            else (child, weight, basis)
            for child, weight, basis in weighted_children
        ]
        if all(basis == POST_UNWEIGHTED_BASIS or WEIGHT_BASIS_CLASSES.get(basis, "subtree") == dominant
               for _, _, basis in weighted_children):
            return weighted_children, dominant, False
    reported = [
        (child, weight)
        for child, weight, basis in weighted_children
        if WEIGHT_BASIS_CLASSES.get(basis, "subtree") == dominant
    ]
    # The typical per-node rate among the siblings that report one. Geometric,
    # not arithmetic: budgets span five orders of magnitude within one sibling
    # set, and an arithmetic mean would hand a one-node $1.4T agency's rate to
    # every unreported sibling.
    log_rates = [
        math.log(max(weight, 1e-9) / get_subtree_weight(child, subtree_sizes))
        for child, weight in reported
    ]
    rate_per_node = math.exp(sum(log_rates) / len(log_rates)) if log_rates else 1.0
    implied_basis = IMPLIED_WEIGHT_BASES[dominant]
    resolved: list[tuple[dict[str, Any], float, str]] = []
    for child, weight, basis in weighted_children:
        if WEIGHT_BASIS_CLASSES.get(basis, "subtree") == dominant or basis == POST_UNWEIGHTED_BASIS:
            resolved.append((child, weight, basis))
        else:
            resolved.append((child, max(rate_per_node * get_subtree_weight(child, subtree_sizes), 1e-9), implied_basis))
    return resolved, dominant, True


HEADCOUNT_DISPUTE_TOLERANCE = 0.10


def note_headcount_dispute(child: dict[str, Any], basis: str) -> bool:
    """Say when the headcount an estimate was apportioned by is contradicted
    by OPM's own count of the same unit.

    The share stays where it is. Swapping the weight to OPM's figure was
    tried and rejected: seven sibling sets have a FedScope record on every
    headcount-bearing member, but one of them is Homeland Security, where the
    Coast Guard's curated 55,000 sits beside FedScope's 9,583 — the same
    civilian-versus-uniformed mismatch CLAUDE.md already refuses for the
    Army. The curated figures are uncited, so nothing here can tell a wrong
    number from a different population, and a rule that cannot tell them
    apart would cut a uniformed service's share fivefold on a guess.

    What can be said truthfully is that the two disagree, so the node carries
    both and the panel prints them. The tolerance decides only what is worth
    mentioning, never what is true.
    """
    child.pop("cost_weight_dispute", None)
    if basis != "employee_weight":
        return False
    official = child.get("employeesOfficial")
    if not isinstance(official, (int, float)) or isinstance(official, bool) or official <= 0:
        return False
    curated = parse_cost_amount(child.get("employees"))
    if curated is None or curated <= 0:
        return False
    if abs(curated - official) / official <= HEADCOUNT_DISPUTE_TOLERANCE:
        return False
    source = child.get("employeesOfficialSource")
    source = source if isinstance(source, dict) else {}
    child["cost_weight_dispute"] = {
        "basis": basis,
        "curatedEmployees": child.get("employees"),
        "curatedEmployeesParsed": curated,
        "officialEmployees": official,
        "source": source.get("source"),
        "period": source.get("period"),
        "url": source.get("url"),
    }
    return True


def get_node_weight(
    node: dict[str, Any],
    subtree_sizes: dict[str, int],
    use_disbursements: bool = True,
    use_combined_statement: bool = True,
) -> tuple[float, str]:
    # What the chamber paid out for a committee's account over one period
    # (committee_disbursements.py). A committee carries the block, and since
    # 2026-10-20 so does one of the House's own officer offices under
    # `leg-house-admin`; resolve_sibling_weights compares it only with
    # siblings read from the same statement for the same period.
    if use_disbursements and disbursement_document_key(node) is not None:
        amount = parse_cost_amount(node["committeeDisbursements"].get("amount"))
        if amount is not None and amount > 0:
            return amount, "disbursement_weight"
    # A completed year's net outlays for the unit's reviewed accounts
    # (combined_statement.py), compared only within a set where every unit
    # carries one -- resolve_sibling_weights. A figure netting to zero or below
    # weights nothing.
    if use_combined_statement and combined_statement_document_key(node) is not None:
        amount = parse_cost_amount(node["combinedStatementOutlays"].get("amount"))
        if amount is not None and amount > 0:
            return amount, "combined_statement_weight"
    for key, basis in (
        ("annual_budget", "annual_budget_weight"),
        ("budget", "budget_weight"),
        ("direct_outlay_amount", "direct_outlay_weight"),
    ):
        amount = parse_cost_amount(node.get(key))
        if amount is not None and amount != 0:
            return max(abs(amount), 1.0), basis

    employees = parse_cost_amount(node.get("employees"))
    if employees is not None and employees > 0:
        return max(abs(employees), 1.0), "employee_weight"

    return get_subtree_weight(node, subtree_sizes), "subtree_weight"


def costs_nearly_equal(left: float | None, right: float | None, tolerance: float = 0.01) -> bool:
    if left is None or right is None:
        return False
    return abs(left - right) <= max(tolerance, max(abs(left), abs(right)) * 1e-9)


def official_rollups_exceed_total(official_sum: float, allocated_total: float | None) -> bool:
    if allocated_total is None or official_sum == 0:
        return False
    if official_sum > 0 and allocated_total >= 0:
        return official_sum > allocated_total
    if official_sum < 0 and allocated_total <= 0:
        return abs(official_sum) > abs(allocated_total)
    return False


def classify_cost_verification(
    node: dict[str, Any],
    *,
    has_budget_summary: bool,
) -> tuple[str, float, str, int]:
    cost_status = str(node.get("cost_status") or "unverified").strip().lower()
    cost_validation = str(node.get("cost_validation") or "").strip().lower()
    resolved_total = parse_cost_amount(node.get("resolved_total_amount"))
    official_total = get_node_official_total(node)
    budget_amount = parse_cost_amount(node.get("annual_budget"))
    if budget_amount is None:
        budget_amount = parse_cost_amount(node.get("budget"))

    if resolved_total is None or cost_status == "unavailable":
        return "unverified", 0.0, "missing_cost", 0
    if cost_status == "root_total":
        if has_budget_summary:
            return "verified", 1.0, "treasury_total_outlays", 1
        return "partial", 0.7, "summed_from_child_totals", 0
    if cost_status == "official":
        if official_total is not None:
            return "verified", 0.95, "matched_official_rollup", 1
        if budget_amount is not None:
            return "partial", 0.75, "matched_budget_record", 1
        return "partial", 0.7, cost_validation or "matched_official_rollup", 0
    if cost_status == "scaled_official":
        source_count = 1 if official_total is not None else 0
        return "partial", 0.72, "scaled_from_official_rollup", source_count
    if cost_status == "allocated":
        # A free-text `budget` string on the node is not a source for a figure
        # the cascade computed without it — 110 published nodes claimed one cost
        # source while carrying zero sourceUrls. Only an official rollup counts.
        source_count = 1 if official_total is not None else 0
        return "unverified", 0.35 if source_count else 0.2, "estimated_from_parent", source_count
    return "unverified", 0.0, cost_validation or "unknown_cost_verification", 0


def prune_tree_to_allowed_ids(
    node: dict[str, Any],
    allowed_ids: set[str],
    *,
    is_root: bool = False,
) -> list[dict[str, Any]]:
    promoted_children: list[dict[str, Any]] = []
    for child in list(node.get("children", [])):
        if isinstance(child, dict):
            promoted_children.extend(prune_tree_to_allowed_ids(child, allowed_ids, is_root=False))
    node["children"] = promoted_children

    if is_root or node.get("id") in allowed_ids:
        return [node]
    return promoted_children


NAME_KEY_PARENTHETICAL_PATTERN = re.compile(r"\([^)]*\)")
NAME_KEY_NON_ALNUM_PATTERN = re.compile(r"[^a-z0-9]+")
NAME_KEY_US_PATTERN = re.compile(r"\bu s(?: a)?\b")


def canonical_name_key(value: Any) -> str:
    """Reduce a display name to a comparison key.

    Treasury/crawler records and the curated base graph name the same entity
    differently ("U.S. Fish & Wildlife Service (FWS)" vs "United States Fish
    and Wildlife Service"), so parentheticals, punctuation, "U.S." spelling,
    and leading articles must not affect equality.
    """
    text = str(value or "").casefold()
    text = NAME_KEY_PARENTHETICAL_PATTERN.sub(" ", text)
    text = text.replace("&", " and ")
    text = NAME_KEY_NON_ALNUM_PATTERN.sub(" ", text).strip()
    text = NAME_KEY_US_PATTERN.sub("united states", text)
    for prefix in ("the ", "united states "):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text.strip()


def merge_source_provenance(target: dict[str, Any], source: dict[str, Any]) -> None:
    for field_name in ("sourceUrls", "sourceTypes"):
        merged = [str(value) for value in (target.get(field_name) or []) if str(value)]
        for value in source.get(field_name) or []:
            text = str(value)
            if text and text not in merged:
                merged.append(text)
        if merged:
            target[field_name] = merged


REJECTED_NODE_SAMPLE_LIMIT = 200


def summarize_export_policy(policy: dict[str, Any], *, sample_limit: int = REJECTED_NODE_SAMPLE_LIMIT) -> dict[str, Any]:
    """Bound the per-node rejection detail kept in the published report.

    Thousands of rejected candidates would otherwise dominate the committed
    validity report; the counts stay exact while only a sample of node-level
    detail is retained.
    """
    rejected = policy.get("rejected_nodes") or []
    return {
        "summary": deepcopy(policy.get("summary", {})),
        "rejected_node_count": len(rejected),
        "rejected_nodes_sample": deepcopy(rejected[:sample_limit]),
    }


def drop_duplicate_child_rollups(root: dict[str, Any]) -> int:
    """Clear a node's Treasury rollup when an ancestor carries the same amount.

    Name-based merging can stamp one Treasury row onto several nodes (an
    agency and its same-named leadership position, or a branch total and the
    appropriations subcommittee named after it). A cent-exact match with an
    ancestor's rollup is that same row counted twice; the duplicate would
    oversubscribe the ancestor's total and force every sibling's official
    amount to be rescaled, so the descendant's copy is dropped before
    annotation and the ancestor stays authoritative.
    """
    dropped = 0

    def recurse(node: dict[str, Any], ancestor_rollups: frozenset[float]) -> None:
        nonlocal dropped
        rollup = parse_cost_amount(node.get("rollup_total_amount"))
        if rollup is not None:
            rollup = round(rollup, 2)
            if rollup in ancestor_rollups:
                node.pop("rollup_total_amount", None)
                dropped += 1
                rollup = None
        child_ancestors = ancestor_rollups if rollup is None else ancestor_rollups | {rollup}
        for child in node.get("children", []):
            if isinstance(child, dict):
                recurse(child, child_ancestors)

    recurse(root, frozenset())
    return dropped


# Rows whose names are not the names of the nodes they belong to.
#
# Fitted on 2026-09-03 against the real statement (FYTD through 2026-07-31,
# 644 lines). Every entry below was checked three ways before it was written:
# the Treasury line's name occurs exactly once among the positive lines, so
# the ranker cannot pick a different row for it; the graph holds exactly one
# node that is that same organisation; and the build was run with and without
# the entry to confirm no sibling that publishes a measured figure today is
# turned into a scaled estimate by it. That last check is why the Office of
# Federal Student Aid ($76B inside a $53B Education total) and the Coast
# Guard ($10.9B inside DHS) are absent: each would cost its siblings their
# measured status and still publish itself at about half its own line.
#
# Lines that name a Treasury grouping rather than an organisation ("Total--
# Fish and Wildlife and Parks", "Total--Operation and Maintenance"), a trust
# fund, or an appropriation account with no single spender are deliberately
# absent: their amounts stay in the remainder the cascade apportions, which
# is the honest outcome. So are lines whose unit the graph does not carry at
# all (GSA, the Railroad Retirement Board, the Corps of Engineers) — an alias
# cannot point at a node that does not exist.
TREASURY_ROW_ALIASES = {
    "legislative branch": "legislative-branch",
    "judicial branch": "judicial-branch",
    # The graph spells these with "&", an abbreviation, or a leading acronym;
    # the statement spells them out. Same organisation either way.
    "national oceanic and atmospheric administration": "exec-dept-doc-noaa",
    "national institute of standards and technology": "exec-dept-doc-nist",
    "bureau of the census": "exec-dept-doc-census",
    "national telecommunications and information administration": "exec-dept-doc-ntia",
    "national highway traffic safety administration": "exec-dept-dot-nhtsa",
    "federal motor carrier safety administration": "exec-dept-dot-fmcsa",
    "substance abuse and mental health services administration": "exec-dept-hhs-samhsa",
    "comptroller of the currency": "exec-dept-treasury-occ",
    # "United States Attorneys" loses its leading "united states " to
    # canonical_name_key; the graph node is "U.S. Attorneys Office".
    "attorneys": "exec-dept-doj-usao",
    "bureau of indian affairs and bureau of indian education": "exec-dept-doi-bia",
    # The statement names the appropriation account; one office spends it and
    # the graph has that office.
    "federal prison system": "exec-dept-doj-bop",
    "public and indian housing programs": "exec-dept-hud-pih",
    "community planning and development": "exec-dept-hud-cpd",
    "energy efficiency and renewable energy": "exec-dept-doe-eere",
    "white house": "exec-eop-who",
    # The statement's own name for the office the graph calls "Federal Student
    # Aid (FSA)". Table 5 files it under the Department of Education, which is
    # where the graph puts it, so it passes the same-section test; the size is
    # not the test and could not be — its $76.05B sits inside Education's
    # $52.94B net figure precisely because the section's receipts are carried
    # explicitly beside it. Worth one more measured node than any other line
    # left unapplied that names a unit this graph actually has.
    "office of federal student aid": "exec-dept-ed-fsa",
    # Two renames the Treasury's account names have not caught up with, both
    # added 2026-09-18 and both filed by the statement under exactly the
    # section the node's ancestors give it, which is the test.
    #
    # The first is not an inference at all. 6 U.S.C. §652(a), committed at
    # tests/fixtures/uscode/cisa_6_usc_652.html: "The National Protection and
    # Programs Directorate of the Department shall, on and after November 16,
    # 2018, be known as the 'Cybersecurity and Infrastructure Security
    # Agency'", and — the sentence that licenses this line — "Any reference to
    # the National Protection and Programs Directorate of the Department in
    # any law, regulation, map, document, record, or other paper of the United
    # States shall be deemed to be a reference to the Cybersecurity and
    # Infrastructure Security Agency". Table 5 is such a record, and it files
    # the line under Department of Homeland Security, where the graph puts
    # CISA.
    "national protection and programs directorate": "exec-dept-dhs-cisa",
    # The second needs no outside source: the curated node is itself named
    # "Broadcasting Board of Governors / USAGM", so the graph already states
    # that the two names are one unit, and the statement files the line under
    # Independent Agencies, where the node sits.
    # The key drops the leading "united states ", as it does for
    # "United States Attorneys" above; canonical_name_key is applied to the
    # row name before this lookup, so a key it would never emit is dead weight.
    "agency for global media": "exec-ind-misc-broadcasting-board-of-governors-usagm",
    # Two more of exactly the same shape, added 2026-09-19 because CURATION.md
    # §9 renamed the nodes to the wording their own pages carry and the
    # Treasury's account names have not caught up. Both lines are filed by the
    # statement under the section the graph gives the node, which is the test;
    # neither is an inference about which unit is meant, because in both cases
    # the agency's own site states the rename.
    #
    # fns.usda.gov now labels the bureau "Food and Nutrition Administration"
    # throughout, with FNA as its abbreviation, over the same SNAP/WIC/
    # school-meals programmes; Table 5 still prints "Food and Nutrition
    # Service", under Department of Agriculture, where the node sits. Without
    # this line the next run with a fresh statement would strip a measured
    # $127.2B from the node and publish an apportioned share in its place.
    "food and nutrition service": "exec-dept-usda-fns",
    # nsf.gov/edu states "EDU was formerly the Directorate of Education"; Table
    # 5 still prints "Education and Human Resources", under National Science
    # Foundation, where the node sits.
    "education and human resources": "exec-ind-nsf-education-human-resources-ehr",
    # Added 2026-10-06. The graph's node is named for the agency's current
    # branding and the statement for its statutory name: CURATION.md §2
    # records the Corporation for National and Community Service as
    # AmeriCorps' statutory name, and data/curation/node_aliases.json already
    # carries the same identification for the name evidence, on the
    # Government Manual's own entry. Table 5 prints the line once, under
    # Independent Agencies, where the node sits (exec-independent >
    # exec-ind-misc, neither of which carries a line of its own), so it
    # passes the same-section test the rows above pass. $941,240,516.35 on
    # the 2026-08-31 statement; until this row the line reached no node and
    # AmeriCorps published an apportioned share (CLAUDE.md, "Known base-graph
    # gaps").
    "corporation for national and community service": "exec-ind-misc-americorps",
    # Added 2026-10-07. The statement prints "Community Oriented Policing
    # Services" ($462,550,050.10 on the 2026-08-31 statement) as a line beneath
    # the "Office of Justice Programs:" header, which has no Total-- line; the
    # graph's node is "Office of Community Oriented Policing Services", whose
    # name contains the line's whole, and the Government Manual's 2025-12-31
    # edition carries an entry for the office under exactly that name
    # (granule GOVMAN-2025-12-31-290). Both the line and the node sit in the
    # Department of Justice's section, so it passes the same-section test.
    # The Manual files the office beside OJP under the Department, not beneath
    # it, and the graph is NOT re-parented to follow the Treasury: the header
    # is an appropriations grouping, not an organisational placement. So the
    # same dollars are inside OJP's header sum and on this node, and the node
    # is stamped `treasury_counted_in_header_sum` and kept out of the
    # Department's arithmetic (see stamp_lines_counted_in_header_sums).
    "community oriented policing services": "exec-dept-doj-office-community-oriented-policing-services",
    # Added 2026-10-07, and the one alias that may reach a header sum (see
    # TREASURY_HEADER_SUM_ALIAS_KEYS). "Government National Mortgage
    # Association:" is a header with one line beneath it ("Guarantees of
    # Mortgage-Backed Securities", -$1,839,035,438.49 on the 2026-08-31
    # statement) and no Total-- line; the node is "Ginnie Mae". The basis:
    # 12 U.S.C. 1716b establishes the corporation under its statutory name;
    # the Government Manual's HUD entry prints "Government National Mortgage
    # Association—Ginnie Mae"; and this graph's own reviewed Schedule row
    # prices "President, Government National Mortgage Association" (12 U.S.C.
    # 1723) on a post beneath this very node. Filed by the statement under the
    # Department of Housing and Urban Development, where the node sits.
    "government national mortgage association": "exec-dept-hud-ginnie",
    # Added 2026-10-22, the owner's decision. The statement prints the VA's
    # benefits as a "Benefits Programs:" header over Compensation and Pensions,
    # Readjustment Benefits, the Veterans Housing Benefit Program Fund, the
    # insurance funds and two public enterprise funds, closed by its own
    # "Total--Benefits Programs" line ($242,849,884,236.03 on the 2026-08-31
    # statement) -- a printed line, the ordinary one-unit-reported-twice shape,
    # so no header sum is involved. The basis is the organic statute: 38 U.S.C.
    # 7701(a), committed at tests/fixtures/uscode/va_38_usc_7701_govinfo2024.html,
    # "The primary function of the Veterans Benefits Administration is the
    # administration of nonmedical benefits programs of the Department which
    # provide assistance to veterans and their dependents and survivors." Filed
    # by the statement under the Department of Veterans Affairs, where the node
    # sits. Until this row the $242.85bn was divided among the VBA, the NCA and
    # the BVA by a curated budget note and their siblings' implied rate.
    "benefits programs": "exec-dept-va-vba",
}
#: An alias is a reviewed identification of a PRINTED line, and a header sum is
#: already one step from a printed figure, so by default the two are not
#: stacked: a header reaches a node by name equality or not at all. These keys
#: are the exceptions the owner has chosen, each a row of TREASURY_ROW_ALIASES
#: whose basis names the unit outright (a statute's own name for it), and the
#: gate mirrors each by node id. Every other alias is still refused on a header.
TREASURY_HEADER_SUM_ALIAS_KEYS = frozenset({"government national mortgage association"})
# A Treasury outlay line is an organisation's spending; a committee named after
# an agency, or a position, is never the thing that spent it.
NON_ORGANISATION_TYPE_KEYWORDS = ("committee", "subcommittee", "position", "role", "caucus", "office holder")
# The people-shaped subset of the above, and the same reasoning carried from
# the measured path to the estimated one. A Treasury line was never allowed to
# land on a position because a post is not the thing that spent the money; an
# apportioned share is the same claim with an "≈" in front of it, and it was
# reaching 4,232 position nodes — 630 of them above $1B, with every one of the
# Centers for Medicare & Medicaid Services' officers priced at $194.0B each.
# A post's share of an agency's outlays is not a quantity that exists, so it
# is published as unavailable with a reason rather than as a figure.
#
# Weighting is deliberately left alone: a post still takes its weight in the
# sibling split, so no organisation's estimate moves because of this. What it
# does mean is that a parent's shown children can sum to less than the parent,
# which is the honest reading — the remainder is not apportioned to anybody.
#: A unit the government has replaced, abolished or reorganised away. The value
#: is set only by `scripts/mark_superseded_units.py`, which requires an official
#: page to say so in words it can quote, and it is never inferred from a type or
#: a name. Nothing is ever deleted: the node, its description and its evidence
#: stay exactly where they were, and the site simply does not draw it unless the
#: viewer asks for units the government has replaced.
LIFECYCLE_SUPERSEDED = "superseded"

POST_TYPE_KEYWORDS = ("position", "role", "office holder")


def is_post_node(node: Mapping[str, Any]) -> bool:
    """A node that stands for a person holding a post, not a unit of government."""
    type_text = str(node.get("type") or "").casefold()
    return any(word in type_text for word in POST_TYPE_KEYWORDS)


def is_superseded_node(node: dict[str, Any]) -> bool:
    """Has the government replaced this unit? Read off the curated file only."""
    return str((node or {}).get("lifecycle") or "") == LIFECYCLE_SUPERSEDED
TREASURY_ROW_FIELDS = ("budget_as_of", "budget_year", "amount_kind", "source_system", "allocation_basis")
#: The stamp a header-sum node carries beside its Treasury line fields, and
#: what a fresh statement clears before it re-derives them (the same
#: clear-and-replace `remove_synthetic_receipts` gives the receipts lines).
TREASURY_HEADER_SUM_FIELDS = ("treasury_header_sum", "treasury_component_rows", "treasury_header_sum_note")
#: A printed line that is one of a header sum's components, applied to a unit
#: the header-sum node does not contain: the id of the node whose figure
#: already holds the money, and the sentence the panel prints. Cleared with the
#: other Treasury fields on a build handed a statement, carried forward with
#: them otherwise.
TREASURY_COUNTED_IN_HEADER_SUM_FIELDS = ("treasury_counted_in_header_sum", "treasury_counted_in_header_sum_note")


def counted_in_header_sum_note(header_label: str, holder_name: str, parent_name: str) -> str:
    """The sentence the panel prints under a line that is also inside another
    node's header sum. One template, mirrored by the gate word for word: the
    money is measured, it is already inside the holder's published figure, and
    the parent's arithmetic leaves it out so it is never counted twice."""
    return (
        f"The statement prints this unit's line beneath the \"{header_label}\" header, and the lines beneath "
        f"that header are summed into the published figure of {holder_name}, so the same money is already inside it; "
        f"it is shown here, measured, and kept out of the arithmetic of {parent_name} so it is never counted twice."
    )


def header_sum_note(count: int) -> str:
    """The sentence the panel prints under a header-sum figure. One template,
    mirrored by the gate word for word, so the claim cannot drift: the
    statement prints no total for this unit, and the figure is this project's
    addition of the lines it does print -- never "a line the Treasury prints"."""
    noun = "line" if count == 1 else "lines"
    return (
        f"The statement prints no total line for this unit; the figure is the sum of the {count} {noun} "
        "it prints beneath the unit's header, listed below."
    )


def derive_header_sum_rows(tree: SectionTree) -> list[dict[str, Any]]:
    """One matchable row per header the statement prints lines beneath and
    totals nowhere, priced by the statement's own arithmetic.

    Table 5 prints some sub-agencies as a header with lines beneath it and no
    "Total--" line of their own -- "Veterans Health Administration:" over
    Medical Services, Medical Support and Compliance, Medical Facilities and
    two more, $100.4B in all on the 2026-08-31 statement. `collect_treasury
    _outlay_rows` drops every row whose amount is None, so such a unit never
    reached the matcher and its money was apportioned among its department's
    unlined children by headcount and subtree size -- about $151bn across
    nine units the statement reports line by line.

    Each derived row is the header's own row (its id, its parent, its period
    and source fields) with the amount filled in as the sum of the components
    `SectionTree.header_components` lists, and two fields that make the claim
    exact wherever the row lands: `treasury_header_sum` and the component
    lines by printed name and amount. `SectionTree.total_less_headers` has
    already refused a header with a "Total--" child (one unit reported twice;
    the total is the figure), a header inside a receipts-type subtree (a
    receipt of an agency, never the agency), and a header with nothing
    beneath it. A sum of exactly zero is dropped here, since zero is never
    published; a negative sum is kept and published as the statement prints
    it, the Mint's rule.
    """
    out: list[dict[str, Any]] = []
    for header in tree.total_less_headers():
        components = tree.header_components(header)
        amount = round_currency(sum(value for _, value in components))
        if amount is None or amount == 0:
            continue
        row = deepcopy(header)
        row["rollup_total_amount"] = amount
        row["treasury_header_sum"] = True
        row["treasury_component_rows"] = [
            {"name": plain_label(component), "amount": round_currency(value)} for component, value in components
        ]
        # Internal to the matcher, never copied onto a node: which printed rows
        # the sum is made of, so a component line applied to a node the
        # header-sum node does not contain can be recognised and kept out of
        # its parent's arithmetic (stamp_lines_counted_in_header_sums).
        row["treasury_component_ids"] = [str(component.get("classification_id") or "") for component, _ in components]
        out.append(row)
    return out


def payloads_carry_treasury_statement(payloads: Iterable[dict[str, Any]]) -> bool:
    """Did a crawl of Table 5 reach this build at all?

    Distinct from "did it yield usable rows": a statement that reported
    nothing for a node is a reason to clear that node's old figure, while no
    statement at all is a reason to leave every figure where it is.
    """
    return any(isinstance(payload, dict) and isinstance(payload.get("outlayRows"), list) for payload in payloads)


def collect_treasury_outlay_rows(payloads: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for payload in payloads:
        if not isinstance(payload, dict) or not isinstance(payload.get("outlayRows"), list):
            continue
        for row in payload["outlayRows"]:
            if not isinstance(row, dict) or not str(row.get("name") or "").strip():
                continue
            amount = parse_cost_amount(row.get("rollup_total_amount"))
            if amount is None or amount == 0:
                continue
            rows.append(row)
    return rows


def collect_treasury_rows_all(payloads: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every row the statement printed, headers included, for the section tree."""
    rows: list[dict[str, Any]] = []
    for payload in payloads:
        if not isinstance(payload, dict) or not isinstance(payload.get("outlayRows"), list):
            continue
        rows.extend(row for row in payload["outlayRows"] if isinstance(row, dict) and str(row.get("name") or "").strip())
    return rows


SYNTHETIC_RECEIPTS = "treasury_receipts"
TREASURY_LINE_TYPE = "Treasury accounting line"
#: A receipts line is not an organisation and not a post, and it must not be
#: drawn as either. Left alone it took `DEFAULT_NODE["color"]`, the same
#: #666666 the 4,589 Position nodes carry -- so the page's own key, which
#: labels that swatch "Position / Office", was naming 25 Treasury accounting
#: lines as offices. Slate is its own swatch in the legend, and differs from
#: the position grey in lightness rather than hue so the distinction survives
#: colour blindness, the same reasoning as the filled-against-hollow cost badge.
TREASURY_LINE_COLOR = "#8aa0b0"
UNDISTRIBUTED_NODE_ID = "treasury-undistributed-offsetting-receipts"


def is_synthetic_receipts(node: dict[str, Any]) -> bool:
    return isinstance(node, dict) and str(node.get("synthetic") or "") == SYNTHETIC_RECEIPTS


def remove_synthetic_receipts(root: dict[str, Any]) -> int:
    """Drop every receipts line a previous statement put in the tree. The
    published graph is re-fed as a payload, so last month's lines come back
    on their own; a statement in hand replaces them, one that is absent
    leaves them (carry-forward, like every other Treasury line)."""
    removed = 0
    for node, _ in walk_tree(root):
        kids = node.get("children")
        if not isinstance(kids, list):
            continue
        kept = [k for k in kids if not is_synthetic_receipts(k)]
        removed += len(kids) - len(kept)
        node["children"] = kept
    return removed


def make_receipts_node(
    *,
    node_id: str,
    name: str,
    parent_label: str,
    components: list[dict[str, Any]],
    template: dict[str, Any],
    government_wide: bool = False,
) -> dict[str, Any]:
    """One explicit, negative, measured line: the receipts and transfers the
    Treasury nets inside a section's total. Not an organisation, and the
    node says so in every field a reader or the gate might look at."""
    amount = round_currency(sum(float(c["amount"]) for c in components))
    listed = "; ".join(f"{c['name']} ({format_money(c['amount'])})" for c in components)
    if government_wide:
        description = (
            "Not an organisation. The Monthly Treasury Statement nets these receipts against total outlays "
            "without assigning them to any agency or branch, so this line sits beside the three branches: "
            f"{listed}. Total Outlays is the branches' figures plus this line, to the cent."
        )
    else:
        description = (
            f"Not an organisation. The Monthly Treasury Statement's net figure for {parent_label} is its lines "
            f"less these receipts and transfers, which this line carries so the units above sum to the figure "
            f"the Treasury published: {listed}."
        )
    node = {
        "id": node_id,
        "name": name,
        "type": TREASURY_LINE_TYPE,
        "synthetic": SYNTHETIC_RECEIPTS,
        # The curated file's field is `desc`, and the page reads that one.
        "desc": description,
        "descriptionSource": "generated_from_treasury_lines",
        "rollup_total_amount": amount,
        "budget_source": str(template.get("budget_source") or "Treasury MTS Table 5"),
        "treasury_row_name": f"{parent_label}: offsetting receipts and intrabudgetary transactions" if not government_wide else f"Total--{UNDISTRIBUTED_LABEL}",
        "treasury_component_rows": [{"name": c["name"], "amount": round_currency(c["amount"])} for c in components],
        "sourceUrls": [TREASURY_DATASET_URL],
        "sourceTypes": ["treasury_outlays"],
        "color": TREASURY_LINE_COLOR,
        "children": [],
    }
    for field_name in TREASURY_ROW_FIELDS:
        if template.get(field_name) not in (None, ""):
            node[field_name] = deepcopy(template[field_name])
    verify_node_sources(node)
    return node


def format_money(amount: float) -> str:
    sign = "-" if amount < 0 else ""
    value = abs(float(amount))
    for unit, word in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if value >= unit:
            return f"{sign}${value / unit:,.2f}{word}"
    return f"{sign}${value:,.0f}"


def split_negative_outlay_rows(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Net outlays below zero (USPS, FDIC, Ex-Im Bank in a good year) are a
    fact about receipts, not a cost the cascade can anchor on: published, a
    negative official figure would give every descendant a negative share.
    They are set aside and reported."""
    positive = [row for row in rows if (parse_cost_amount(row.get("rollup_total_amount")) or 0) > 0]
    negative = [row for row in rows if (parse_cost_amount(row.get("rollup_total_amount")) or 0) < 0]
    return positive, negative


def treasury_row_rank(row: dict[str, Any]) -> tuple[int, int, float]:
    """Prefer the "Total--" line for a name, then the highest level, then the
    largest amount: a department's header line and its total line normalise
    to the same name."""
    original = str(row.get("originalName") or "")
    amount = parse_cost_amount(row.get("rollup_total_amount")) or 0.0
    return (0 if original.startswith("Total--") else 1, int(row.get("sequence_level") or 99), -abs(amount))


def treasury_row_keys(row: dict[str, Any]) -> list[str]:
    name = str(row.get("name") or "")
    keys = [canonical_name_key(name)]
    if "--" in name:
        keys.append(canonical_name_key(name.split("--", 1)[0]))
    return [key for key in keys if key]


def stamp_lines_counted_in_header_sums(
    chosen: dict[str, tuple[dict[str, Any], dict[str, Any]]],
    node_map: dict[str, dict[str, Any]],
    parent_map: dict[str, str],
) -> list[dict[str, Any]]:
    """A printed line that is one of a header sum's components, applied to a
    unit the header-sum node does not contain.

    "Community Oriented Policing Services" is printed beneath the "Office of
    Justice Programs:" header, which has no Total-- line, so OJP's node is
    measured as the sum of the lines beneath that header -- COPS's line among
    them. The COPS node sits beside OJP under the Department of Justice, and
    the graph is not re-parented to follow the Treasury: the header is an
    appropriations grouping, not an organisational placement. So the line is
    applied to COPS by the ordinary one-line-one-node rule and the same
    dollars are also inside OJP's figure. Such a node is stamped with the id
    of the node whose figure already holds the money and a sentence saying so,
    and the cascade keeps it out of its parent's arithmetic exactly as it
    keeps out a line the Treasury files under another section, so nothing is
    counted twice and the parent's unlined children's pool is not reduced by
    it a second time.

    A component line applied to a DESCENDANT of the header-sum node needs no
    stamp: it sits inside that node's figure in the tree too, and the ordinary
    nested arithmetic is already right. Nor does one applied to the header-sum
    node itself, or to an ancestor of it.
    """
    holders: dict[str, dict[str, Any]] = {}
    for node, row in chosen.values():
        if not row.get("treasury_header_sum"):
            continue
        for component_id in row.get("treasury_component_ids") or []:
            if component_id:
                holders[component_id] = node

    def ancestors(node_id: str) -> set[str]:
        out: set[str] = set()
        current = parent_map.get(node_id)
        while current and current not in out:
            out.add(current)
            current = parent_map.get(current)
        return out

    stamped: list[dict[str, Any]] = []
    for target_id, (node, row) in chosen.items():
        if row.get("treasury_header_sum"):
            continue
        holder = holders.get(str(row.get("classification_id") or ""))
        if holder is None or holder is node:
            continue
        holder_id = str(holder.get("id") or "")
        if holder_id in ancestors(target_id) or target_id in ancestors(holder_id):
            continue
        parent = node_map.get(parent_map.get(target_id, ""))
        node["treasury_counted_in_header_sum"] = holder_id
        node["treasury_counted_in_header_sum_note"] = counted_in_header_sum_note(
            plain_label({"originalName": holder.get("treasury_row_name")}),
            str(holder.get("name") or holder_id),
            str((parent or {}).get("name") or "its parent"),
        )
        stamped.append({"id": target_id, "holder": holder_id, "row": node.get("treasury_row_name"), "amount": node.get("rollup_total_amount")})
    return stamped


def apply_treasury_outlay_rows(
    root: dict[str, Any],
    rows: list[dict[str, Any]],
    *,
    root_id: str,
    trusted_node_ids: set[str] | None = None,
    sample_limit: int | None = None,
    statement_present: bool | None = None,
    all_rows: list[dict[str, Any]] | None = None,
    anchor: float | None = None,
) -> dict[str, Any]:
    """Stamp the Treasury per-agency outlay lines onto the nodes they name.

    The crawler has always fetched Table 5 of the Monthly Treasury Statement
    (642 lines); until now nothing consumed them, so every agency was an
    estimate apportioned from the one total even though its measured outlays
    were in the payload. A line is applied to exactly one node: an explicit
    alias, or the single organisation node whose canonical name matches. A
    name several nodes share is skipped and reported, as is a line no node
    matches (offsetting receipts, interest, programme lines) — their amounts
    stay in the remainder the cascade apportions.
    """
    trusted_node_ids = trusted_node_ids or set()
    # Whether this build was handed a Monthly Treasury Statement at all, as
    # opposed to one that named no usable line. The caller knows; a caller
    # that does not say is taken to mean the rows it passed.
    if statement_present is None:
        statement_present = bool(rows)
    # The samples are capped because these stats are embedded in
    # pipeline_stats.json, which is committed. scripts/probe_treasury_rows.py
    # raises the cap to read the whole list without publishing it.
    unmatched_cap = sample_limit if sample_limit is not None else 40
    ambiguous_cap = sample_limit if sample_limit is not None else 20
    negative_cap = sample_limit if sample_limit is not None else 20
    applied_cap = sample_limit if sample_limit is not None else 400
    # The statement's own tree, when the crawler handed it over (older
    # payloads carry no ids). With it, a negative line is matched like any
    # other — the Mint's net outlays are the Mint's — except the rows inside a
    # receipts-type subtree, which are receipts *of* an agency, not agencies,
    # and are netted into an explicit line beneath the unit whose total
    # they reduce. Without it, the old rule stands: negatives set aside.
    tree = SectionTree.from_rows(all_rows if all_rows is not None else rows)
    if tree.complete:
        components = tree.receipts_component_ids()
        undistributed = tree.undistributed_section()
        undistributed_ids = {str(k.get("classification_id") or "") for k in ([undistributed] if undistributed else [])}
        skipped_rows = [r for r in rows if str(r.get("classification_id") or "") in components | undistributed_ids]
        rows = [r for r in rows if str(r.get("classification_id") or "") not in components | undistributed_ids]
        negative_rows = [r for r in skipped_rows if (parse_cost_amount(r.get("rollup_total_amount")) or 0) < 0]
        # A header the statement prints lines beneath and totals nowhere is
        # matched like a line, priced by the statement's own arithmetic, and
        # stamped so the claim stays exact (see derive_header_sum_rows). It
        # joins the key counts below, so a name several header rows or lines
        # carry still prices nothing.
        header_sum_rows = derive_header_sum_rows(tree) if rows else []
        rows = rows + header_sum_rows
    else:
        header_sum_rows = []
        rows, negative_rows = split_negative_outlay_rows(rows)
    stats: dict[str, Any] = {
        # The statement's own amount-bearing rows; the derived header rows are
        # counted on their own line below, since the statement printed no such row.
        "rows": len(rows) - len(header_sum_rows) + len(negative_rows),
        "rows_applied": 0,
        "rows_negative_applied": 0,
        "rows_unmatched": 0,
        "rows_ambiguous": 0,
        "rows_superseded": 0,
        "rows_negative_skipped": len(negative_rows),
        "negative_sample": [str(row.get("originalName") or row.get("name")) for row in negative_rows[:negative_cap]],
        "header_sums_derived": len(header_sum_rows),
        "header_sums_applied": 0,
        "header_sums": [],
        "header_sums_by_alias": 0,
        "lines_counted_in_header_sums": [],
        "stale_rollups_cleared": 0,
        "synthetic_receipts_cleared": 0,
        "carried_forward_citations_restored": 0,
        "unmatched_sample": [],
        "ambiguous_sample": [],
        "applied": [],
        "synthetic_ids": [],
        "treasury_netting": {"applied": False, "reason": "no_statement_tree" if not tree.complete else "not_run"},
    }
    if statement_present:
        stats["synthetic_receipts_cleared"] = remove_synthetic_receipts(root)
    node_map, parent_map = index_tree(root)
    if not statement_present:
        stats["synthetic_ids"] = [str(n.get("id")) for n, _ in walk_tree(root) if is_synthetic_receipts(n)]
        if stats["synthetic_ids"]:
            stats["treasury_netting"] = {"applied": True, "reason": "carried_forward", "receipts_lines": len(stats["synthetic_ids"])}
    # Whatever statement this run carries, last run's lines are cleared first:
    # a node the Treasury no longer reports must not keep an old figure, nor
    # the period, source and URL that came with it.
    #
    # Only when there is a statement, though. scripts/regenerate_published_graph.py
    # rebuilds offline from the base graph and the published anchor and hands
    # over no outlay rows at all; clearing there stripped every measured cost
    # from the graph it republished, and the release gate passed the result
    # because a graph with no Treasury lines breaks no rule. The lines it
    # cannot re-fetch are carried forward instead.
    for node in (node_map.values() if statement_present else ()):
        if not str(node.get("budget_source") or "").startswith("Treasury"):
            continue
        stats["stale_rollups_cleared"] += 1
        for field_name in (
            "rollup_total_amount", "treasury_row_name", "budget_source", "treasury_section", "treasury_classification_id",
            *TREASURY_ROW_FIELDS, *TREASURY_HEADER_SUM_FIELDS, *TREASURY_COUNTED_IN_HEADER_SUM_FIELDS,
        ):
            node.pop(field_name, None)
        node["sourceUrls"] = [url for url in (node.get("sourceUrls") or []) if "fiscaldata.treasury.gov" not in str(url)]
        node["sourceTypes"] = [t for t in (node.get("sourceTypes") or []) if t != "treasury_outlays"]
        verify_node_sources(node)
    if not statement_present:
        # A line carried forward is carried with its citation. The verification
        # module once stripped the dataset URL from 26 measured nodes while
        # leaving the line itself (name, period, amount) in place, and an
        # offline rebuild had no row to re-stamp it from; the release gate now
        # refuses a measured cost without the URL. The URL is the one constant
        # the crawler emits for every line, so restoring it asserts nothing
        # the node's `treasury_row_name` and `budget_source` do not already.
        for node in node_map.values():
            if not str(node.get("budget_source") or "").startswith("Treasury") or node.get("rollup_total_amount") is None:
                continue
            urls = [str(u) for u in (node.get("sourceUrls") or [])]
            types = [str(t) for t in (node.get("sourceTypes") or [])]
            if any("fiscaldata.treasury.gov" in u for u in urls) and "treasury_outlays" in types:
                continue
            if not any("fiscaldata.treasury.gov" in u for u in urls):
                urls.append(TREASURY_DATASET_URL)
            if "treasury_outlays" not in types:
                types.append("treasury_outlays")
            node["sourceUrls"] = urls
            node["sourceTypes"] = types
            verify_node_sources(node)
            stats["carried_forward_citations_restored"] += 1
    if not rows:
        return stats
    by_key: dict[str, list[dict[str, Any]]] = {}
    for node_id, node in node_map.items():
        if node_id == root_id:
            continue
        type_text = str(node.get("type") or "").casefold()
        if any(keyword in type_text for keyword in NON_ORGANISATION_TYPE_KEYWORDS):
            continue
        key = canonical_name_key(node.get("name"))
        if key:
            by_key.setdefault(key, []).append(node)
    # A crawler twin of a curated node ("internal-revenue-service" beside
    # exec-dept-treasury-irs) is pruned later by the gate; it must not make
    # the curated node's line ambiguous in the meantime.
    for key, candidates in list(by_key.items()):
        trusted = [node for node in candidates if str(node.get("id") or "") in trusted_node_ids]
        if trusted and len(trusted) < len(candidates):
            by_key[key] = trusted

    # A name several lines carry usually cannot identify one organisation.
    # Table 5 repeats "Department of the Navy" under Military Personnel,
    # Operation and Maintenance, Procurement and RDT&E; every one is a slice
    # of the Navy's spending, so treasury_row_rank's tie-break (the largest)
    # would publish one slice as the Navy's measured total, on whichever node
    # answered to the name, with nothing in the output saying so.
    #
    # The exception is the shape treasury_row_rank was written for: a unit's
    # header line beside its own "Total--" line. One "Total--" line for a name
    # is that name's total and the rank already prefers it; none, or several,
    # means the lines are siblings and only an explicit alias can choose.
    key_line_counts: Counter[str] = Counter()
    key_total_line_counts: Counter[str] = Counter()
    for candidate_row in rows:
        is_total = str(candidate_row.get("originalName") or "").startswith("Total--")
        for row_key in treasury_row_keys(candidate_row):
            key_line_counts[row_key] += 1
            if is_total:
                key_total_line_counts[row_key] += 1

    chosen: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for row in sorted(rows, key=treasury_row_rank):
        target: dict[str, Any] | None = None
        ambiguous = False
        for key in treasury_row_keys(row):
            # An alias is a reviewed identification of a PRINTED line. A header
            # sum is already one step from a printed figure, so the two are not
            # stacked: a header reaches a node by name equality or not at all,
            # which is the rule the gate re-checks word for word -- except for
            # the keys TREASURY_HEADER_SUM_ALIAS_KEYS names, each mirrored by
            # node id in the gate.
            alias_allowed = not row.get("treasury_header_sum") or key in TREASURY_HEADER_SUM_ALIAS_KEYS
            alias_id = TREASURY_ROW_ALIASES.get(key) if alias_allowed else None
            if alias_id and alias_id in node_map:
                target = node_map[alias_id]
                break
            candidates = by_key.get(key) or []
            if not candidates:
                continue
            if key_line_counts[key] > 1 and key_total_line_counts[key] != 1:
                # Sibling lines sharing a name: reported, never guessed at.
                ambiguous = True
                break
            if len(candidates) == 1:
                target = candidates[0]
                break
            ambiguous = True
            break
        if target is None:
            if ambiguous:
                stats["rows_ambiguous"] += 1
                if len(stats["ambiguous_sample"]) < ambiguous_cap:
                    stats["ambiguous_sample"].append(str(row.get("originalName") or row.get("name")))
            else:
                stats["rows_unmatched"] += 1
                if len(stats["unmatched_sample"]) < unmatched_cap:
                    stats["unmatched_sample"].append(str(row.get("originalName") or row.get("name")))
            continue
        target_id = str(target.get("id") or "")
        if target_id in chosen:
            stats["rows_superseded"] += 1
            continue
        chosen[target_id] = (target, row)

    for target_id, (node, row) in chosen.items():
        node["rollup_total_amount"] = parse_cost_amount(row.get("rollup_total_amount"))
        node["budget_source"] = str(row.get("budget_source") or "Treasury MTS Table 5")
        node["treasury_row_name"] = str(row.get("originalName") or row.get("name"))
        for field_name in TREASURY_ROW_FIELDS:
            if row.get(field_name) not in (None, ""):
                node[field_name] = deepcopy(row[field_name])
        merge_source_provenance(node, row)
        if row.get("treasury_header_sum"):
            # The statement prints this unit's lines and totals them nowhere;
            # the figure is their sum, and the node says so in every field a
            # reader or the gate might look at: the stamp, the lines by printed
            # name and amount, and the sentence the panel prints verbatim.
            components = [dict(c) for c in row.get("treasury_component_rows") or []]
            node["treasury_header_sum"] = True
            node["treasury_component_rows"] = components
            node["treasury_header_sum_note"] = header_sum_note(len(components))
            stats["header_sums_applied"] += 1
            stats["header_sums"].append({
                "id": target_id, "header": node["treasury_row_name"], "amount": node["rollup_total_amount"], "lines": len(components),
            })
        if row.get("treasury_header_sum") and canonical_name_key(node.get("name")) not in treasury_row_keys(row):
            stats["header_sums_by_alias"] += 1
        verify_node_sources(node)
        stats["rows_applied"] += 1
        if (node["rollup_total_amount"] or 0) < 0:
            stats["rows_negative_applied"] += 1
        if len(stats["applied"]) < applied_cap:
            stats["applied"].append({"id": target_id, "row": node["treasury_row_name"], "amount": node["rollup_total_amount"]})

    stats["lines_counted_in_header_sums"] = stamp_lines_counted_in_header_sums(chosen, node_map, parent_map)

    # Netting: publish the true lines and carry what the Treasury nets
    # against them explicitly. Only when the statement's own identity holds
    # for the rows in hand — every top-level section total, plus the
    # government-wide receipts, summing to Total Outlays — because the
    # whole construction rests on it; when it fails, nothing is created, the
    # cap stays, and the stats say why.
    if tree.complete:
        identity = tree.identity(anchor)
        netting: dict[str, Any] = {
            "applied": False,
            "identity": identity,
            "section_mismatches": tree.section_mismatches(),
            "receipts_lines": 0,
            "receipts_total": 0.0,
            "sections_netted": [],
            "government_wide": None,
        }
        if identity["holds"]:
            for target_id, (node, row) in chosen.items():
                top = tree.top_section_of(row)
                node["treasury_section"] = plain_label(top) if top else None
                node["treasury_classification_id"] = row.get("classification_id")
                header = tree.rows.get(str(row.get("parent_id") or "")) if is_total_row(row) else row
                if header is None:
                    continue
                receipts = tree.receipts_rows(header)
                if not receipts:
                    continue
                components = [{"name": plain_label(r), "amount": tree.amount(r)} for r in receipts]
                if not any(c["amount"] for c in components):
                    continue
                child = make_receipts_node(
                    node_id=f"{target_id}--treasury-receipts",
                    name="Offsetting receipts and intrabudgetary transactions",
                    parent_label=str(node.get("name") or plain_label(header)),
                    components=components,
                    template=row,
                )
                child["parentId"] = target_id
                child["treasury_section"] = node["treasury_section"]
                node.setdefault("children", []).append(child)
                node["treasury_netted"] = True
                node["treasury_receipts_child_id"] = child["id"]
                netting["receipts_lines"] += 1
                netting["receipts_total"] += float(child["rollup_total_amount"])
                netting["sections_netted"].append({"id": target_id, "section": node["treasury_section"], "amount": child["rollup_total_amount"]})
                stats["synthetic_ids"].append(child["id"])
            undistributed = tree.undistributed_section()
            if undistributed is not None and root_id:
                components = [{"name": plain_label(r), "amount": tree.amount(r)} for r in tree.receipts_rows(undistributed)]
                template = tree.total_row(undistributed) or undistributed
                child = make_receipts_node(
                    node_id=UNDISTRIBUTED_NODE_ID,
                    name="Undistributed offsetting receipts",
                    parent_label="the United States Government",
                    components=components,
                    template=template,
                    government_wide=True,
                )
                child["attachToRoot"] = True
                child["treasury_section"] = UNDISTRIBUTED_LABEL
                root.setdefault("children", []).append(child)
                netting["government_wide"] = {"id": child["id"], "amount": child["rollup_total_amount"], "printed_total": tree.section_total(undistributed)}
                stats["synthetic_ids"].append(child["id"])
            netting["applied"] = True
            netting["receipts_total"] = round_currency(netting["receipts_total"])
        else:
            netting["reason"] = "identity_failed" if anchor is not None else "no_anchor"
        stats["treasury_netting"] = netting
    return stats


def resolve_root_orphans(
    root: dict[str, Any],
    *,
    trusted_node_ids: set[str],
) -> dict[str, Any]:
    """Fold promoted crawler orphans at the root back into the canonical tree.

    Pruning promotes children of culled nodes upward, so crawler-derived slugs
    that duplicate base-graph entities (or belong beneath them) can land as
    direct children of the root. Duplicates by canonical name are merged into
    their counterpart; unmatched orphans are reattached under the canonical
    parent inferred from their id prefix, keeping the root's children limited
    to curated top-level structure.
    """
    root_id = str(root.get("id") or "")
    orphans = [
        child
        for child in root.get("children", [])
        if isinstance(child, dict)
        and str(child.get("id") or "")
        and str(child.get("id") or "") not in trusted_node_ids
    ]
    summary = {
        "root_orphans_processed": len(orphans),
        "duplicates_removed": 0,
        "orphans_reattached": 0,
        "orphans_unplaced": 0,
    }
    result = {"summary": summary, "duplicates_removed": [], "orphans_reattached": [], "orphans_unplaced": []}
    if not orphans:
        return result

    # May anything at all be published as a child of this root? In the federal
    # graph the root's curated children are the three branches of government,
    # so a node beside them claims to be a fourth — a structural assertion no
    # crawler has the standing to make, and one that survives rebuilds because
    # the previous graph is re-fed as a payload and carries its own
    # attachToRoot back in. (That is how the Corporation for National and
    # Community Service, a real agency the base graph is missing, came to be
    # published as a peer of the Congress.) Where the curated top level is not
    # branches of government, root attachment stays available.
    curated_top = [
        child
        for child in root.get("children", [])
        if isinstance(child, dict) and str(child.get("id") or "") in trusted_node_ids
    ]
    root_is_branches = len(curated_top) >= 2 and all(
        str(child.get("type") or "").casefold() == "branch" or is_synthetic_receipts(child) for child in curated_top
    )
    orphan_ids = {str(child.get("id")) for child in orphans}
    root["children"] = [
        child
        for child in root.get("children", [])
        if not (isinstance(child, dict) and str(child.get("id") or "") in orphan_ids)
    ]

    node_map, parent_map = index_tree(root)
    name_index: dict[str, dict[str, Any]] = {}
    # 267 display names are shared by 2,216 base nodes ("General Counsel" x92,
    # "Chief of Staff" x71). A name that several nodes answer to identifies
    # none of them, so it can never be a merge target: an orphan with that
    # name falls through to its id-prefix parent, which the id does encode.
    ambiguous_name_keys: set[str] = set()
    # Orphans placed this pass are indexed so a later orphan whose id prefix
    # names them can be reattached beneath them, but they are never merge
    # targets: two crawler "Chief of Staff"s under different prefixes are two nodes.
    placed_orphan_ids: set[str] = set()
    for node_id, node in node_map.items():
        if node_id == root_id:
            continue
        name_key = canonical_name_key(node.get("name"))
        if not name_key:
            continue
        if name_key in name_index:
            ambiguous_name_keys.add(name_key)
        else:
            name_index[name_key] = node

    def find_prefix_parent(node_id: str) -> dict[str, Any] | None:
        tokens = [token for token in node_id.split("-") if token]
        for cut in range(len(tokens) - 1, 1, -1):
            prefix_key = canonical_name_key(" ".join(tokens[:cut]))
            if prefix_key in ambiguous_name_keys:
                continue
            counterpart = name_index.get(prefix_key)
            if counterpart is not None:
                return counterpart
        return None

    queue: list[tuple[dict[str, Any], dict[str, Any]]] = [(orphan, root) for orphan in orphans]
    while queue:
        node, fallback_parent = queue.pop(0)
        node_id = str(node.get("id") or "")
        name_key = canonical_name_key(node.get("name"))
        counterpart = name_index.get(name_key) if name_key and name_key not in ambiguous_name_keys else None
        if counterpart is not None and str(counterpart.get("id") or "") in placed_orphan_ids:
            counterpart = None
        if counterpart is not None and str(counterpart.get("id") or "") != node_id:
            merge_source_provenance(counterpart, node)
            # The orphan's evidence moves with its provenance. Copying URLs
            # alone left the counterpart with sourceUrls but sourceCount 0
            # (the release gate rejects that) and silently discarded the one
            # Treasury rollup the crawl had produced.
            for field_name in ("rollup_total_amount", "budget_source", "employees", "budget", "official_website"):
                if node.get(field_name) not in (None, "", []) and counterpart.get(field_name) in (None, "", []):
                    counterpart[field_name] = deepcopy(node[field_name])
            verify_node_sources(counterpart)
            for child in node.get("children", []):
                if isinstance(child, dict):
                    queue.append((child, counterpart))
            node["children"] = []
            result["duplicates_removed"].append(
                {"id": node_id, "name": node.get("name"), "merged_into": counterpart.get("id")}
            )
            continue

        parent = find_prefix_parent(node_id) or fallback_parent
        if parent is root and root_is_branches:
            # It is named in pipeline_stats.json under
            # root_orphan_resolution.unplaced, and in full in the validity
            # report: something a crawl found that the curated hierarchy has
            # no home for, and which a human should place in the base graph.
            result["orphans_unplaced"].append(
                {"id": node_id, "name": node.get("name"), "reason": "no_parent_in_curated_hierarchy"}
            )
            continue
        if not safe_attach_child(parent, node, parent_map=parent_map):
            if root_is_branches:
                result["orphans_unplaced"].append(
                    {"id": node_id, "name": node.get("name"), "reason": "no_parent_in_curated_hierarchy"}
                )
                continue
            parent = root
            safe_attach_child(root, node, parent_map=parent_map)
        parent_id = str(parent.get("id") or "")
        if parent_id == root_id:
            # Root attachment is expressed by `attachToRoot`, not by a parentId
            # pointing at the root. Setting both makes the node look like it has
            # a discovered reporting line to the Constitution.
            node.pop("parentId", None)
            node["attachToRoot"] = True
        else:
            node["parentId"] = parent_id
            node.pop("attachToRoot", None)
        node_map[node_id] = node
        placed_orphan_ids.add(node_id)
        if name_key and name_key not in name_index:
            name_index[name_key] = node
        if parent_id != root_id:
            result["orphans_reattached"].append(
                {"id": node_id, "name": node.get("name"), "attached_to": parent_id}
            )

    summary["duplicates_removed"] = len(result["duplicates_removed"])
    summary["orphans_reattached"] = len(result["orphans_reattached"])
    summary["orphans_unplaced"] = len(result["orphans_unplaced"])
    return result


def compute_official_floors(root: dict[str, Any]) -> dict[str, float]:
    """For every node, the signed sum of the top-most official totals in its
    subtree (its own line if it has one, else its children's floors).

    Signed, since 2026-09-08: a negative line (the FDIC's net receipts, the
    Mint's) is part of what its grouping's members measure. Counting it as
    zero let the grouping's estimate pool absorb the receipt — the Fed, off
    the statement entirely, was estimated at $17B out of the FDIC's −$18.6B.
    A grouping whose measured members net below zero now publishes that
    negative estimate and says why, rather than a positive one nothing
    beneath it supports."""
    floors: dict[str, float] = {}

    def visit(node: dict[str, Any]) -> float:
        own = get_node_official_total(node)
        if own is not None and own != 0:
            floor = float(own)
            for child in node.get("children", []):
                if isinstance(child, dict):
                    visit(child)
        else:
            floor = sum(visit(child) for child in node.get("children", []) if isinstance(child, dict))
        floors[str(node.get("id") or "")] = floor
        # A line already inside another node's header sum is not money its
        # ancestors' groupings measure a second time.
        if node.get("treasury_counted_in_header_sum"):
            return 0.0
        return floor

    visit(root)
    return floors


def summarize_scaled_official(root: dict[str, Any]) -> dict[str, Any]:
    """How much measured money the published graph withholds, in total.

    Each capped node already tells a visitor its own story ("the Treasury
    reported $43.0 billion for this unit ... the figure shown is that cap"),
    but nothing added them up, so a systematic haircut read as isolated caps.

    Only the top-most capped node in any branch is counted. A capped
    department and its capped bureaus describe the same dollars, and summing
    both reported $1.01T withheld where the real figure is $259B — an
    overstatement four times the size of the thing being reported.

    The cause is structural rather than a bug in the cascade: Table 5's
    negative rows (152 of 644 — proprietary receipts, intrabudgetary
    transactions, offsetting governmental receipts) are set aside, so the
    positive lines that remain sum past the net anchor, and every measured
    figure beneath a weighted parent is scaled to fit inside an estimate.
    """
    reported = published = 0.0
    nodes = 0

    def visit(node: dict[str, Any], inside_capped: bool) -> None:
        nonlocal reported, published, nodes
        capped = str(node.get("cost_status") or "") == "scaled_official"
        if capped and not inside_capped:
            line = parse_cost_amount(node.get("rollup_total_amount"))
            shown = parse_cost_amount(node.get("resolved_total_amount"))
            if line and line > 0:
                nodes += 1
                reported += float(line)
                published += float(shown or 0.0)
        for child in node.get("children", []):
            if isinstance(child, dict):
                visit(child, inside_capped or capped)

    visit(root, False)
    return {
        "top_most_nodes": nodes,
        "reported_total": round_currency(reported),
        "published_total": round_currency(published),
        "withheld_total": round_currency(reported - published),
        "published_share_of_reported": round(published / reported, 6) if reported else None,
    }


# A curated name that states how many things it stands for.
#   "Individual Senator Offices (100)"        — a grouping, 100 offices
#   "Senior Legislative Assistant (\u00d73)"       — one node, three posts
#   "Deputy Assistant Secretary (\u00d72-4)"       — one node, two to four
#   "Cybersecurity Advisor (\u00d7multiple)"       — one node, an unstated number
STATED_GROUP_COUNT = re.compile(r"\(\s*(\d+)\s*\)\s*$")
STATED_MULTIPLICITY = re.compile(r"\(\s*[\u00d7x]\s*([^)]+?)\s*\)", re.IGNORECASE)
MULTIPLICITY_RANGE = re.compile(r"^(\d+)\s*[-\u2013]\s*(\d+)$")


COMBINED_STATEMENT_ACCOUNT_STRUCTURE_SOURCE = "named_in_the_treasury_combined_statement"


def is_combined_statement_account_line(node: dict[str, Any]) -> bool:
    """A curated Treasury accounting line `scripts/add_curated_nodes.py` added
    under its `combined_statement_account` licence: one appropriation account
    the Combined Statement prints under a unit, carried beside its divisions."""
    return (isinstance(node, dict)
            and str(node.get("type") or "") == TREASURY_LINE_TYPE
            and not node.get("synthetic")
            and str(node.get("structureSource") or "") == COMBINED_STATEMENT_ACCOUNT_STRUCTURE_SOURCE)


def is_treasury_line(node: dict[str, Any]) -> bool:
    """A Treasury accounting line rather than a unit of government.

    Two kinds qualify and both must be drawn as lines rather than as offices:
    the receipts lines `make_receipts_node` creates, marked `synthetic`, and a
    line a curator added because the statement reports money under a heading
    that names no organisation — "Interest on the Public Debt". Keying on the
    TYPE as well as on `synthetic` is what makes the second kind work; keying
    on `synthetic` alone is the defect that drew all 25 receipts lines as
    Position/Office nodes until 2026-09-18.
    """
    if not isinstance(node, dict):
        return False
    return (str(node.get("synthetic") or "") == SYNTHETIC_RECEIPTS
            or str(node.get("type") or "") == TREASURY_LINE_TYPE)


def colour_treasury_lines(root: dict[str, Any]) -> int:
    """Give every Treasury accounting line its own colour, however it got here.

    `make_receipts_node` stamps it on a fresh build, but a build handed no
    statement carries the published lines forward as payload nodes, and those
    arrive with whatever colour the file holds -- which, for every line
    published before this existed, is the position grey. A curated line added
    to the base file arrives with whatever colour that file gives it. One sweep
    after the tree is final covers all three routes and is idempotent.
    """
    changed = 0
    stack = [root]
    while stack:
        node = stack.pop()
        if is_treasury_line(node) and node.get("color") != TREASURY_LINE_COLOR:
            node["color"] = TREASURY_LINE_COLOR
            changed += 1
        stack.extend(node.get("children") or [])
    return changed


def mark_government_wide_receipts_attached(root: dict[str, Any]) -> int:
    """Say that the government-wide receipts line hangs off the root, however it got here.

    A build handed the statement creates the line with `attachToRoot` on the
    tree node. A build handed none carries the published line forward as a
    payload node, and the mark landed on the exported node list instead of the
    tree, so the same checkout produced two different graphs depending on
    whether a statement happened to be fetched that day (the first run on GitHub's
    runner, started by hand on 2026-10-22, found it: 62 nodes differing, no new
    data). The line is attached to the root
    by construction, so one sweep after the tree is final makes both routes the
    same graph. Idempotent.
    """
    changed = 0
    for child in root.get("children") or []:
        if child.get("id") == UNDISTRIBUTED_NODE_ID and not child.get("attachToRoot"):
            child["attachToRoot"] = True
            changed += 1
    return changed


def annotate_stated_counts(root: dict[str, Any]) -> dict[str, Any]:
    """Say when a node's own name states that it stands for more than it shows.

    Seven curated groupings state a count (eight until "National Laboratories
    (17)" was renamed on 2026-09-19): three carry exactly what they claim
    ("Mission Teams (15)" has fifteen children), and four do not — "Individual
    Senator Offices (100)" carries eighteen, "Individual Representative
    Offices (435)" fifteen, "District Offices (68)" four, "Federal Public
    Defender Offices (82)" seven. A reader who expands one sees what is there
    and nothing says the rest are absent, while every figure beneath is for
    the ones shown.

    742 position nodes carry a multiplicity in the name instead — 35 an exact
    count, 23 a range, 684 an unstated "multiple" — and each is drawn as one
    node, typed Position, with one apportioned figure.

    Neither is corrected here, because the correction is curation and this
    file is not the curator: what is published is the count the name states
    beside the count the graph carries. Where the name gives no number
    ("multiple") none is invented. Every field is recomputed on each build and
    cleared first, so a rename or a filled-in grouping withdraws the claim.
    """
    stats = {"groupings_stating_a_count": 0, "groupings_short_of_it": 0,
             "positions_standing_for_several": 0, "multiplicity_unstated": 0}
    for node, _ in walk_tree(root):
        for field in ("statedChildCount", "carriedChildCount", "childrenIncomplete", "representsPosts"):
            node.pop(field, None)
        name = str(node.get("name") or "")
        is_position = "position" in str(node.get("type") or "").casefold()

        if not is_position:
            match = STATED_GROUP_COUNT.search(name)
            if match:
                stated = int(match.group(1))
                # Synthetic Treasury lines are the exporter's own bookkeeping,
                # not members of the group the name counts.
                carried = sum(1 for c in (node.get("children") or []) if not c.get("synthetic"))
                node["statedChildCount"] = stated
                node["carriedChildCount"] = carried
                stats["groupings_stating_a_count"] += 1
                if carried < stated:
                    node["childrenIncomplete"] = True
                    stats["groupings_short_of_it"] += 1
            continue

        match = STATED_MULTIPLICITY.search(name)
        if not match:
            continue
        text = match.group(1).strip()
        represents: dict[str, Any] = {"text": match.group(0).strip("() ")}
        span = MULTIPLICITY_RANGE.match(text)
        if text.isdigit():
            represents.update({"kind": "exact", "count": int(text)})
        elif span:
            low, high = int(span.group(1)), int(span.group(2))
            represents.update({"kind": "range", "low": min(low, high), "high": max(low, high)})
        else:
            # "multiple", "several", "20 Border Patrol Sectors" — the name
            # says there is more than one and does not say how many. Guessing
            # a number here would be the graph inventing a figure nobody wrote.
            represents.update({"kind": "unstated", "as_written": text})
            stats["multiplicity_unstated"] += 1
        node["representsPosts"] = represents
        stats["positions_standing_for_several"] += 1
    return stats


def annotate_resolved_costs(
    root: dict[str, Any],
    *,
    budget_summary: dict[str, Any] | None,
) -> dict[str, Any]:
    subtree_sizes = compute_subtree_sizes(root)
    budget_total = parse_cost_amount((budget_summary or {}).get("government_total_outlay_amount"))

    # The previous graph.json comes back through as a payload, so a dispute
    # noted on the last build would otherwise outlive the figures that
    # produced it. It is recomputed below for every node it can apply to;
    # clearing it here is what makes a withdrawn OPM record actually withdraw.
    for _node, _ in walk_tree(root):
        _node.pop("cost_weight_dispute", None)

    if budget_total is None:
        child_totals = [amount for amount in (get_node_official_total(child) for child in root.get("children", [])) if amount is not None]
        budget_total = sum(child_totals) if child_totals else None

    counters = {
        "mixed_weight_sibling_sets_implied": 0,
        "headcount_weights_disputed_by_opm": 0,
        "allocations_below_precision": 0,
        "posts_not_apportioned": 0,
        "posts_unweighted_in_dollar_splits": 0,
        "superseded_units_not_apportioned": 0,
        "sibling_sets_scaled_to_official_floors": 0,
        "treasury_pools_negative": 0,
        "treasury_external_lines": 0,
        "treasury_lines_counted_in_header_sums": 0,
    }
    official_floors = compute_official_floors(root)

    def recurse(
        node: dict[str, Any],
        allocated_total: float | None,
        *,
        inherited_basis: str | None,
        inherited_validation: str | None,
        is_root: bool = False,
        section: str | None = None,
    ) -> None:
        official_total = get_node_official_total(node)
        node["resolved_total_amount"] = round_currency(allocated_total)
        # The Table 5 section this node's figures come from: its own line's
        # section, else the nearest lined ancestor's.
        current_section = str(node.get("treasury_section") or "") or section

        if is_root:
            node["cost_status"] = "root_total" if allocated_total is not None else "unavailable"
            node["cost_basis"] = "treasury_total_outlays" if budget_summary else "summed_child_official_totals"
            node["cost_validation"] = "verified_with_treasury_total" if budget_summary else "summed_from_child_totals"
        elif allocated_total is None:
            node["cost_status"] = "unavailable"
            node["cost_basis"] = inherited_basis
            node["cost_validation"] = inherited_validation or "missing_cost"
        elif official_total is not None and costs_nearly_equal(allocated_total, official_total):
            node["cost_status"] = "official"
            node["cost_basis"] = "treasury_rollup"
            node["cost_validation"] = "matched_official_rollup"
        elif official_total is not None:
            node["cost_status"] = "scaled_official"
            node["cost_basis"] = "treasury_rollup"
            node["cost_validation"] = inherited_validation or "scaled_to_parent_total"
            # How far below its own Treasury line this unit is published. The
            # panel already tells a visitor per node ("the Treasury reported
            # $43.0 billion ... the figure shown is that cap"), but nothing
            # aggregated it, so a systematic haircut looked like 41 isolated
            # caps. The cause is structural: Table 5's negative rows (152 of
            # 644 - proprietary receipts, intrabudgetary transactions,
            # offsetting governmental receipts) are set aside, so the positive
            # lines that remain sum past the net anchor and every measured
            # figure beneath a weighted parent is scaled to fit.

        else:
            node["cost_status"] = "allocated"
            node["cost_basis"] = inherited_basis or "equal_split"
            node["cost_validation"] = inherited_validation or "estimated_from_parent"

        children = [child for child in node.get("children", []) if isinstance(child, dict)]
        if not children:
            return
        if allocated_total is None:
            # Nothing to apportion, but every published node still carries an
            # explicit cost status rather than silently lacking the fields.
            for child in children:
                recurse(
                    child,
                    None,
                    inherited_basis=None if is_root else inherited_basis,
                    inherited_validation="missing_cost" if is_root else node.get("cost_validation"),
                    section=current_section,
                )
            return

        anchored_children: list[tuple[dict[str, Any], float]] = []
        weighted_children: list[tuple[dict[str, Any], float, str]] = []
        # A line the Treasury files under a different section from this
        # node's (the Tax Court, printed under the Legislative Branch and
        # curated under the judiciary) is measured — it is that unit's
        # outlay — but it is not part of this node's total, so it is
        # published exactly and left out of the arithmetic here, flagged.
        external_children: list[tuple[dict[str, Any], float]] = []
        # A printed line that is also one of another node's header-sum
        # components (COPS's line, inside OJP's sum, on a COPS node beside OJP)
        # is measured -- it is that unit's line -- but its money is already in
        # a sibling's or cousin's figure, so it is left out of the arithmetic
        # here by the same path as an external-section line, unflagged as one.
        counted_children: list[tuple[dict[str, Any], float]] = []
        # A unit the government has replaced is not a claimant on this year's
        # money. It is taken out of the weights entirely rather than merely
        # denied a share: left in the denominator it would divide a real pool
        # by a phantom and quietly shrink every living sibling's estimate. This
        # is where it differs from the post rule deliberately — a post keeps its
        # weight because the organisation it sits in really is that size, and a
        # superseded unit is not there at all.
        superseded_children: list[dict[str, Any]] = []
        for child in children:
            if is_superseded_node(child):
                superseded_children.append(child)
                continue
            official_child_total = get_node_official_total(child)
            child_section = str(child.get("treasury_section") or "")
            if official_child_total is not None and child_section and current_section and child_section != current_section:
                external_children.append((child, official_child_total))
                continue
            if official_child_total is not None and child.get("treasury_counted_in_header_sum"):
                counted_children.append((child, official_child_total))
                continue
            if official_child_total is not None:
                anchored_children.append((child, official_child_total))
            else:
                weight, weight_basis = get_node_weight(child, subtree_sizes)
                weighted_children.append((child, weight, weight_basis))
        weighted_children, weight_class, implied = resolve_sibling_weights(weighted_children, subtree_sizes)
        for weighted_child, _, weighted_basis in weighted_children:
            if note_headcount_dispute(weighted_child, weighted_basis):
                counters["headcount_weights_disputed_by_opm"] += 1
        if weight_class is not None:
            node["child_cost_basis"] = weight_class
            node.pop("child_cost_basis_downgraded", None)
            node.pop("child_cost_basis_implied", None)
            if implied:
                node["child_cost_basis_implied"] = True
                counters["mixed_weight_sibling_sets_implied"] += 1

        official_child_sum = sum(amount for _, amount in anchored_children)
        # A Treasury line somewhere beneath a weighted child is a floor on
        # that child's share: fifteen department lines under an unlined
        # "Cabinet" grouping must not be rescaled to fit a subtree-size
        # guess. Floors are paid first and only the excess is apportioned by
        # weight.
        floors = [official_floors.get(str(child.get("id") or ""), 0.0) for child, _, _ in weighted_children]
        floor_sum = sum(floors)
        # A direct line is a measurement of that child; a floor is only a
        # lower bound on an unmeasured child's share. Measurements that fit
        # are honoured in full and the floors are paid from what is left,
        # scaled if they do not fit (the Legislative and Judicial section
        # totals fit the net anchor exactly and publish as measured; the
        # executive floor, a sum of positive lines with the receipts set
        # aside, takes the whole cap). When the direct lines alone exceed the
        # parent, no measurement beneath can be honoured and nothing is
        # privileged: every line, direct or deeper, takes one haircut. The
        # first version paid the direct lines first in that case too and the
        # deeper floors from what was left, which under the independent-
        # agencies grouping was nothing: SSA, OPM and NASA took the whole
        # allocation, and six measured lines two levels down (PBGC, EEOC, the
        # Peace Corps ...) published as "not available" — $3.08B measured and
        # shown to nobody, uncounted by the cap summary because they were
        # never scaled_official, although the grouping's own allocation had
        # been computed from a floor that included them.
        anchor_scale = 1.0
        scaled_to_fit_parent = False
        # A netted node's lines are exact by the statement's own identity;
        # if they still exceed its total, the difference is a negative line
        # the graph has no node for, and no line is cut to hide that.
        netted = bool(node.get("treasury_netted")) or bool(node.get("treasury_section"))
        # Signed, since the lines can be negative: the measured money beneath
        # this node exceeds its allocation when it sums past it, not when its
        # magnitude does — a grouping whose lines net −$16.8B inside an
        # allocation of −$12.7B has $4.1B left for its unlined members, not a
        # shortfall. A haircut is only meaningful between two positive figures;
        # anything else that overruns is a negative pool, declared below.
        measured_sum = official_child_sum + floor_sum
        if (
            anchored_children
            and not netted
            and official_child_sum > allocated_total + 0.005
            and allocated_total > 0
            and measured_sum > 0
        ):
            anchor_scale = allocated_total / measured_sum
            scaled_to_fit_parent = True

        assigned_anchor_total = sum(amount * anchor_scale for _, amount in anchored_children)
        remainder_total = allocated_total - assigned_anchor_total

        total_weight = sum(weight for _, weight, _ in weighted_children) or float(len(weighted_children) or 1)
        if scaled_to_fit_parent:
            floor_scale = anchor_scale
            if floor_sum > 0:
                counters["sibling_sets_scaled_to_official_floors"] += 1
        else:
            floor_scale = 1.0
            if floor_sum > 0 and remainder_total >= 0 and floor_sum > remainder_total + 0.005:
                floor_scale = remainder_total / floor_sum
                counters["sibling_sets_scaled_to_official_floors"] += 1
        excess_total = max(remainder_total - floor_sum * floor_scale, 0.0)
        # The last child takes what is left, so the shares sum to the pool to
        # the cent -- the last child with a weight, since a post in a dollar
        # split takes none and must not be handed the remainder.
        weighted_remaining = max(
            (index + 1 for index, (_, weight, _) in enumerate(weighted_children) if weight > 0),
            default=len(weighted_children),
        )
        remainder_left = remainder_total
        # Nothing left for the unlined children — or less than nothing: the
        # measured lines under this unit exceed its net total, which after
        # netting means a negative line the graph has no node for. No share
        # can be apportioned from a negative pool, and the unit says so.
        pool_negative = remainder_total < -0.005 and bool(weighted_children)
        node.pop("treasury_pool_negative", None)
        node.pop("treasury_unapportioned", None)
        if not weighted_children and abs(remainder_total) > 0.005 and node.get("treasury_section"):
            # A netted unit with no unlined child: the statement's lines this
            # graph has no node for go nowhere, and the panel can say how much.
            node["treasury_unapportioned"] = round_currency(remainder_total)
        if pool_negative:
            node["treasury_pool_negative"] = round_currency(remainder_total)
            counters["treasury_pools_negative"] += 1
        for (child, weight, weight_basis), floor in zip(weighted_children, floors):
            weighted_remaining -= 1
            # A grouping whose measured members net below zero publishes a
            # negative estimate; the stamp is what the gate and the panel
            # read to know that figure is what the lines beneath support.
            child.pop("measured_net_beneath", None)
            if floor < 0:
                child["measured_net_beneath"] = round_currency(floor)
            if pool_negative:
                recurse(child, None, inherited_basis=weight_basis, inherited_validation="treasury_pool_negative", section=current_section)
                continue
            if weighted_remaining <= 0:
                child_total = remainder_left
                remainder_left = 0.0
            else:
                child_total = floor * floor_scale + excess_total * (weight / total_weight)
                remainder_left -= child_total
            if is_post_node(child):
                # A post is not a budget unit. See POST_TYPE_KEYWORDS. Checked
                # before the precision rule: a post given no weight in a dollar
                # split has a share of exactly zero, and that is this rule, not
                # a figure too small to print.
                counters["posts_not_apportioned"] += 1
                if weight_basis == POST_UNWEIGHTED_BASIS:
                    counters["posts_unweighted_in_dollar_splits"] += 1
                recurse(
                    child,
                    None,
                    inherited_basis=weight_basis,
                    inherited_validation="post_is_not_a_budget_unit",
                    section=current_section,
                )
                continue
            if allocated_total != 0 and abs(child_total) < 0.005:
                # A share that rounds to $0.00 is not a cost of zero; publishing
                # it as one asserts the Peace Corps is free. Say "not available".
                counters["allocations_below_precision"] += 1
                recurse(
                    child,
                    None,
                    inherited_basis=weight_basis,
                    inherited_validation="allocation_below_precision",
                    section=current_section,
                )
                continue
            recurse(
                child,
                child_total,
                inherited_basis=weight_basis,
                inherited_validation="estimated_from_parent",
                section=current_section,
            )

        for child, official_child_total in anchored_children:
            recurse(
                child,
                official_child_total * anchor_scale,
                inherited_basis="treasury_rollup",
                inherited_validation="scaled_to_parent_total" if scaled_to_fit_parent else "matched_official_rollup",
                section=current_section,
            )
        for child in superseded_children:
            counters["superseded_units_not_apportioned"] += 1
            recurse(
                child,
                None,
                inherited_basis="superseded_unit",
                inherited_validation="unit_superseded",
                section=current_section,
            )
        for child, official_child_total in counted_children:
            counters["treasury_lines_counted_in_header_sums"] += 1
            recurse(
                child,
                official_child_total,
                inherited_basis="treasury_rollup",
                inherited_validation="matched_official_rollup",
                section=current_section,
            )
        for child, official_child_total in external_children:
            child["treasury_external_section"] = True
            counters["treasury_external_lines"] += 1
            recurse(
                child,
                official_child_total,
                inherited_basis="treasury_rollup",
                inherited_validation="matched_official_rollup",
                section=str(child.get("treasury_section") or ""),
            )

    recurse(
        root,
        budget_total,
        inherited_basis="treasury_total_outlays",
        inherited_validation="verified_with_treasury_total",
        is_root=True,
    )

    # A dispute is about an estimate, and four EOP offices have none: the
    # Treasury nets the Executive Office of the President to −$1.24B, so
    # nothing is apportioned to its unlined children and they publish as
    # unavailable. Noting "the headcount this share was divided by is
    # contradicted" on a node with no share is a caveat about nothing. The
    # weight is only known to have been used once the recursion has finished
    # with the node, so the withdrawal happens here rather than at the stamp.
    for _node, _ in walk_tree(root):
        if _node.get("cost_weight_dispute") is not None and str(_node.get("cost_status") or "") != "allocated":
            _node.pop("cost_weight_dispute", None)
            counters["headcount_weights_disputed_by_opm"] -= 1

    validity_nodes: list[dict[str, Any]] = []
    verification_status_counts: dict[str, int] = {}
    cost_status_counts: dict[str, int] = {}
    cost_validation_counts: dict[str, int] = {}
    cost_verification_status_counts: dict[str, int] = {}
    nodes_with_sources = 0
    nodes_without_sources = 0
    resolved_cost_node_count = 0
    unresolved_cost_node_count = 0
    estimated_cost_node_count = 0
    official_cost_node_count = 0
    verified_cost_node_count = 0
    partial_cost_node_count = 0
    unverified_cost_node_count = 0
    proof_status_counts: dict[str, int] = {}

    for node, parent in walk_tree(root):
        verification_status = str(node.get("verificationStatus") or "unverified")
        cost_status = str(node.get("cost_status") or "unavailable")
        cost_validation = str(node.get("cost_validation") or "missing_cost")
        proof_status = str(node.get("proofStatus") or "unproven")
        cost_verification_status, cost_confidence_score, cost_verification_reason, cost_source_count = classify_cost_verification(
            node,
            has_budget_summary=budget_summary is not None,
        )
        node["costVerificationStatus"] = cost_verification_status
        node["costConfidenceScore"] = cost_confidence_score
        node["costVerificationReason"] = cost_verification_reason
        node["costSourceCount"] = cost_source_count
        verification_status_counts[verification_status] = verification_status_counts.get(verification_status, 0) + 1
        cost_status_counts[cost_status] = cost_status_counts.get(cost_status, 0) + 1
        cost_validation_counts[cost_validation] = cost_validation_counts.get(cost_validation, 0) + 1
        cost_verification_status_counts[cost_verification_status] = cost_verification_status_counts.get(cost_verification_status, 0) + 1
        proof_status_counts[proof_status] = proof_status_counts.get(proof_status, 0) + 1

        source_count = int(node.get("sourceCount") or 0)
        if source_count > 0:
            nodes_with_sources += 1
        else:
            nodes_without_sources += 1

        resolved_total = node.get("resolved_total_amount")
        if resolved_total is not None:
            resolved_cost_node_count += 1
        else:
            unresolved_cost_node_count += 1

        if cost_status in {"allocated", "scaled_official"}:
            estimated_cost_node_count += 1
        if cost_status in {"official", "root_total"}:
            official_cost_node_count += 1
        if cost_verification_status == "verified":
            verified_cost_node_count += 1
        elif cost_verification_status == "partial":
            partial_cost_node_count += 1
        else:
            unverified_cost_node_count += 1

        issues: list[str] = []
        if source_count == 0:
            issues.append("no_sources")
        if verification_status == "unverified":
            issues.append("unverified")
        if proof_status == "unproven":
            issues.append("unsupported_node")
        if cost_status == "unavailable":
            issues.append("missing_cost")
        elif cost_status != "official" and cost_status != "root_total":
            issues.append("estimated_cost")
        if cost_verification_status == "partial":
            issues.append("cost_partially_verified")
        elif cost_verification_status == "unverified" and resolved_total is not None:
            issues.append("cost_unverified")

        validity_nodes.append(
            {
                "id": node.get("id"),
                "name": node.get("name"),
                "type": node.get("type"),
                "parentId": parent.get("id") if isinstance(parent, dict) else None,
                "verificationStatus": verification_status,
                "confidenceScore": node.get("confidenceScore"),
                "sourceCount": source_count,
                "proofStatus": proof_status,
                "proofReason": node.get("proofReason"),
                "proofSourceCount": node.get("proofSourceCount"),
                "resolved_total_amount": resolved_total,
                "rollup_total_amount": node.get("rollup_total_amount"),
                "cost_status": cost_status,
                "cost_basis": node.get("cost_basis"),
                "cost_validation": cost_validation,
                "costVerificationStatus": cost_verification_status,
                "costConfidenceScore": cost_confidence_score,
                "costVerificationReason": cost_verification_reason,
                "costSourceCount": cost_source_count,
                "issues": issues,
            }
        )

    return {
        "summary": {
            "verified_treasury_total": round_currency(budget_total),
            "verification_status_counts": verification_status_counts,
            "cost_status_counts": cost_status_counts,
            "cost_validation_counts": cost_validation_counts,
            "cost_verification_status_counts": cost_verification_status_counts,
            "proof_status_counts": proof_status_counts,
            "nodes_with_sources": nodes_with_sources,
            "nodes_without_sources": nodes_without_sources,
            "resolved_cost_node_count": resolved_cost_node_count,
            "unresolved_cost_node_count": unresolved_cost_node_count,
            "estimated_cost_node_count": estimated_cost_node_count,
            "official_cost_node_count": official_cost_node_count,
            "verified_cost_node_count": verified_cost_node_count,
            "partial_cost_node_count": partial_cost_node_count,
            "unverified_cost_node_count": unverified_cost_node_count,
            "mixed_weight_sibling_sets_implied": counters["mixed_weight_sibling_sets_implied"],
            "headcount_weights_disputed_by_opm": counters["headcount_weights_disputed_by_opm"],
            "allocations_below_precision": counters["allocations_below_precision"],
            "posts_not_apportioned": counters["posts_not_apportioned"],
            "posts_unweighted_in_dollar_splits": counters["posts_unweighted_in_dollar_splits"],
            "superseded_units_not_apportioned": counters["superseded_units_not_apportioned"],
            "sibling_sets_scaled_to_official_floors": counters["sibling_sets_scaled_to_official_floors"],
            "treasury_lines_counted_in_header_sums": counters["treasury_lines_counted_in_header_sums"],
            "treasury_lines_scaled": summarize_scaled_official(root),
        },
        "nodes": validity_nodes,
    }


def validate_and_prepare_graph(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, str]],
    *,
    existing_ids: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, str]], dict[str, Any]]:
    node_ids = {node["id"] for node in nodes}
    all_known_ids = node_ids | set(existing_ids)
    kept_nodes: list[dict[str, Any]] = []
    kept_edges: list[dict[str, str]] = []

    relationship_counts: dict[str, int] = {}
    related_node_ids: set[str] = set()
    orphaned_parent_ids = 0
    orphan_nodes_detected = 0
    dropped_edges_missing_source = 0
    dropped_edges_missing_target = 0
    verification_status_counts: dict[str, int] = {}
    structural_error_nodes_removed = 0
    assigned_parent_by_child: dict[str, str] = {}

    for edge in edges:
        relationship_counts[edge["type"]] = relationship_counts.get(edge["type"], 0) + 1
        source_known = edge["source"] in all_known_ids
        target_known = edge["target"] in all_known_ids
        if not source_known:
            dropped_edges_missing_source += 1
            continue
        if not target_known:
            dropped_edges_missing_target += 1
            continue
        kept_edges.append(edge)
        related_node_ids.add(edge["source"])
        related_node_ids.add(edge["target"])

    parent_by_child = build_parent_index(kept_edges)
    root_attached_missing_parent_nodes = 0
    explicitly_root_attached_nodes = 0

    for node in nodes:
        prepared = verify_node_sources(dict(node))
        if is_placeholder_generated_node(prepared, existing_ids=existing_ids):
            structural_error_nodes_removed += 1
            continue

        node_already_in_tree = prepared["id"] in existing_ids
        parent_id = prepared.get("parentId") or parent_by_child.get(prepared["id"])
        # A node that names a parent we have not discovered yet is a frontier
        # node: the reporting line is evidenced, the target simply is not in the
        # graph. That is materially different from a node that references
        # nothing at all, and the two must not share a fate.
        had_unresolvable_parent_reference = False

        if node_already_in_tree:
            prepared.pop("parentId", None)
        elif parent_id:
            if parent_id == prepared["id"] or parent_id not in all_known_ids:
                orphaned_parent_ids += 1
                orphan_nodes_detected += 1
                had_unresolvable_parent_reference = True
                prepared.pop("parentId", None)
                fallback_parent = parent_by_child.get(prepared["id"])
                if (
                    fallback_parent
                    and fallback_parent != parent_id
                    and fallback_parent != prepared["id"]
                ):
                    prepared["parentId"] = fallback_parent
                    assigned_parent_by_child[prepared["id"]] = fallback_parent
            else:
                prepared["parentId"] = parent_id
                assigned_parent_by_child[prepared["id"]] = parent_id
        else:
            prepared.pop("parentId", None)

        explicitly_attached_to_root = False
        if "attachToRoot" in prepared:
            prepared["attachToRoot"] = bool(prepared["attachToRoot"])
            explicitly_attached_to_root = prepared["attachToRoot"]
            if explicitly_attached_to_root:
                explicitly_root_attached_nodes += 1

        if node_already_in_tree:
            prepared.pop("attachToRoot", None)
        elif "parentId" not in prepared:
            if (
                prepared["id"] in related_node_ids
                or explicitly_attached_to_root
                or had_unresolvable_parent_reference
            ):
                prepared["attachToRoot"] = True
            else:
                # A node whose parent cannot be resolved is not evidence of an
                # organisational unit hanging off the Constitution — it is a node
                # we failed to place. Bolting it to the root produces a
                # meaningless orphan pile and asserts a reporting line no source
                # supports. Drop it and count it; the count is published.
                root_attached_missing_parent_nodes += 1
                continue

        kept_nodes.append(prepared)
        status = prepared.get("verificationStatus", "unverified")
        verification_status_counts[status] = verification_status_counts.get(status, 0) + 1

    # Primary hierarchical edges become parentId fields; split them out only after
    # they have been counted and endpoint-validated above.
    kept_edges = split_hierarchical_edges(kept_edges, assigned_parent_by_child)

    validation = {
        "initial_node_count": len(nodes),
        "input_node_count": len(nodes),
        "input_edge_count": len(edges),
        "exported_node_count": len(kept_nodes),
        "exported_edge_count": len(kept_edges),
        "nodes_removed_missing_parent": 0,
        "nodes_reattached_to_root": sum(1 for node in kept_nodes if node.get("attachToRoot")),
        "nodes_removed_structural_errors": structural_error_nodes_removed,
        "final_node_count": len(kept_nodes),
        "orphan_nodes_detected": orphan_nodes_detected,
        "recovered_orphan_nodes": root_attached_missing_parent_nodes,
        "root_attached_missing_parent_nodes": root_attached_missing_parent_nodes,
        "dropped_edges_missing_source": dropped_edges_missing_source,
        "dropped_edges_missing_target": dropped_edges_missing_target,
        "orphaned_parent_ids": orphaned_parent_ids,
        "attached_to_root": sum(1 for node in kept_nodes if node.get("attachToRoot")),
        "explicitly_root_attached_nodes": explicitly_root_attached_nodes,
        "relationship_counts": relationship_counts,
        "verification_status_counts": verification_status_counts,
        "verified_node_count": verification_status_counts.get("verified", 0),
        "dropped_placeholder_nodes": structural_error_nodes_removed,
        "average_confidence_score": round(
            sum(float(node.get("confidenceScore") or 0.0) for node in kept_nodes) / max(len(kept_nodes), 1),
            2,
        ),
    }
    return kept_nodes, kept_edges, validation


def build_graph(
    payloads: Iterable[dict[str, Any]],
    *,
    base_graph_path: str | Path = DEFAULT_BASE_GRAPH,
    graph_output_path: str | Path = DEFAULT_GRAPH_OUTPUT,
    min_graph_output_path: str | Path | None = "default",
    nodes_output_path: str | Path = DEFAULT_NODES_OUTPUT,
    edges_output_path: str | Path = DEFAULT_EDGES_OUTPUT,
    validity_report_output_path: str | Path = DEFAULT_VALIDITY_REPORT_OUTPUT,
    reuse_existing_graph_payload: bool = True,
    existing_graph_payload_path: str | Path | None = None,
    enforce_export_gate: bool = True,
    evidence_path: str | Path | None = DEFAULT_EVIDENCE_PATH,
    sites_path: str | Path | None = DEFAULT_SITES_PATH,
    directory_evidence_path: str | Path | None = "default",
    headcount_evidence_path: str | Path | None = "default",
    fedscope_headcount_evidence_path: str | Path | None = "default",
    position_evidence_path: str | Path | None = "default",
    pay_evidence_path: str | Path | None = "default",
    grade_pay_evidence_path: str | Path | None = "default",
    plum_current_evidence_path: str | Path | None = "default",
    vacancy_listing_evidence_path: str | Path | None = "default",
    schedule_pay_evidence_path: str | Path | None = "default",
    judicial_pay_evidence_path: str | Path | None = "default",
    congressional_pay_evidence_path: str | Path | None = "default",
    us_code_pay_schedule_evidence_path: str | Path | None = "default",
    us_code_stated_pay_evidence_path: str | Path | None = "default",
    va_title38_pay_evidence_path: str | Path | None = "default",
    doj_ad_pay_evidence_path: str | Path | None = "default",
    derived_pay_evidence_path: str | Path | None = "default",
    tier_reference_pay_evidence_path: str | Path | None = "default",
    no_document_ledger_dir: str | Path | None = "default",
    cost_no_document: bool = True,
    pay_no_document: bool = True,
    military_pay_evidence_path: str | Path | None = "default",
    whitehouse_pay_evidence_path: str | Path | None = "default",
    usaspending_evidence_path: str | Path | None = "default",
    object_class_evidence_path: str | Path | None = "default",
    net_cost_evidence_path: str | Path | None = "default",
    govman_evidence_path: str | Path | None = "default",
    fr_signature_evidence_path: str | Path | None = "default",
    omb_budget_evidence_path: str | Path | None = "default",
    committee_disbursements_evidence_path: str | Path | None = "default",
    combined_statement_evidence_path: str | Path | None = "default",
    employment_status_evidence_path: str | Path | None = "default",
) -> BuildResult:
    payload_list = list(iter_payload_items(payloads))
    fresh_budget_summary = extract_budget_summary(payload_list)
    existing_ids = load_existing_node_ids(base_graph_path)
    reused_budget_summary: dict[str, Any] | None = None
    if reuse_existing_graph_payload:
        existing_graph_payload = load_existing_graph_payload(existing_graph_payload_path or graph_output_path)
        # The curated file already supplies every base node. Re-importing
        # them from the previous output only republished 5,170 copies of the
        # tree into expanded_nodes.json (5 MB the site then merged into itself).
        # A base node that gained crawler provenance is kept: that evidence
        # lives nowhere else.
        # Its description is the curated one, not last publication's copy of it:
        # merge_node keeps the LONGER of the two, so a sentence shortened in the
        # curated file would otherwise never arrive.
        curated_desc = {
            node_id: node["desc"]
            for node_id, node in index_tree(load_base_graph(base_graph_path))[0].items()
            if node.get("desc")
        }
        existing_graph_payload["nodes"] = [
            {**node, "desc": curated_desc[str(node.get("id"))]} if str(node.get("id") or "") in curated_desc else node
            for node in existing_graph_payload["nodes"]
            if str(node.get("id") or "") not in existing_ids or carries_crawler_provenance(node)
        ]
        if existing_graph_payload["nodes"] or existing_graph_payload["edges"]:
            payload_list.insert(0, existing_graph_payload)
        reused_budget_summary = extract_budget_summary([existing_graph_payload])
    raw_nodes_loaded = count_payload_nodes(payload_list)
    node_registry = NodeRegistry(existing_ids=set(existing_ids))
    edge_registry = EdgeRegistry()
    normalized_node_count = 0

    for payload in payload_list:
        normalized_nodes = node_registry.add_many(payload.get("nodes", []))
        normalized_node_count += len(normalized_nodes)
        edge_registry.add_many(payload.get("edges", []))

    raw_edges = edge_registry.values()
    parent_by_child = build_parent_index(raw_edges)
    nodes = node_registry.values()
    merged_node_count = len(nodes)
    for node in nodes:
        parent_id = parent_by_child.get(node["id"])
        # A node that already names its parent keeps it. The re-fed previous
        # graph contributes its NON-primary hierarchical edges first, so
        # overriding here made a node with two reports_to targets swap parent
        # on every rerun and lose the second edge by the third.
        if parent_id and parent_id != node["id"] and not node.get("parentId"):
            node["parentId"] = parent_id

    # Hand validate_and_prepare_graph the RAW edges. Splitting the primary
    # hierarchical edges out here — before validation — means they are never
    # counted in input_edge_count, never endpoint-checked, and unavailable as a
    # fallback when a node's own parentId turns out to be unusable.
    export_nodes, export_edges, validation = validate_and_prepare_graph(
        nodes,
        raw_edges,
        existing_ids=existing_ids,
    )
    pipeline_summary = {
        "initial_node_count": raw_nodes_loaded,
        "raw_nodes_loaded": raw_nodes_loaded,
        "nodes_after_normalization": normalized_node_count,
        "nodes_after_merge": merged_node_count,
        "nodes_removed_missing_parent": validation["nodes_removed_missing_parent"],
        "nodes_reattached_to_root": validation["nodes_reattached_to_root"],
        "nodes_removed_structural_errors": validation["nodes_removed_structural_errors"],
        "final_node_count": len(export_nodes),
    }
    validation["pipeline_summary"] = pipeline_summary

    graph_path = Path(graph_output_path)
    # The browser's copy goes beside whichever graph this build is writing, so
    # a test writing to a temp directory never touches the published one.
    # `None` is still honoured, for a caller that wants no viewer copy at all.
    min_graph_path = (
        graph_path.with_name("graph.min.json")
        if min_graph_output_path == "default"
        else (Path(min_graph_output_path) if min_graph_output_path is not None else None)
    )
    nodes_path = Path(nodes_output_path)
    edges_path = Path(edges_output_path)
    validity_report_path = Path(validity_report_output_path)
    graph_path.parent.mkdir(parents=True, exist_ok=True)
    nodes_path.parent.mkdir(parents=True, exist_ok=True)
    edges_path.parent.mkdir(parents=True, exist_ok=True)
    validity_report_path.parent.mkdir(parents=True, exist_ok=True)
    if min_graph_path is not None:
        min_graph_path.parent.mkdir(parents=True, exist_ok=True)

    tree_stats: dict[str, int] = {}
    graph = build_graph_tree(
        base_graph_path=base_graph_path,
        nodes=export_nodes,
        edges=export_edges,
        stats=tree_stats,
    )
    validation["cycle_fallback_root_attachments"] = tree_stats.get("cycle_fallback_root_attachments", 0)
    validation["nodes_removed_missing_parent"] = tree_stats.get("nodes_unattached_missing_parent", 0)
    validation["pipeline_summary"]["nodes_removed_missing_parent"] = validation["nodes_removed_missing_parent"]
    outlay_stats = apply_treasury_outlay_rows(
        graph,
        collect_treasury_outlay_rows(payload_list),
        statement_present=payloads_carry_treasury_statement(payload_list),
        root_id=str(graph.get("id") or ""),
        trusted_node_ids=set(existing_ids),
        all_rows=collect_treasury_rows_all(payload_list),
        anchor=parse_cost_amount((fresh_budget_summary or {}).get("government_total_outlay_amount")),
    )
    # The receipts lines the statement nets are this build's, and trusted by
    # id exactly as curated nodes are: the gate keeps them, and the root
    # guard below knows the government-wide one is not a fourth branch.
    existing_ids = set(existing_ids) | {str(i) for i in outlay_stats.pop("synthetic_ids", [])}
    validation["treasury_outlay_rows"] = {key: value for key, value in outlay_stats.items() if key != "applied"}
    # Existence evidence gathered by scripts/verify_base_graph.py: an official
    # page read on a date that names the node as a label of its own. It is the
    # only way a curated node gets a source besides a Treasury line, and it
    # runs AFTER them: the Treasury pass rewrites sourceUrls on the nodes it
    # stamps, and "this node has no source, so record the failed check"
    # has to read the final list rather than one about to change under it.
    from data_pipeline.verification.evidence import (  # noqa: E402 — evidence imports this module
        apply_evidence_to_tree,
        load_evidence,
        load_official_sites,
    )

    validation["verification_evidence"] = apply_evidence_to_tree(
        graph,
        load_evidence(evidence_path) if evidence_path else {},
        index_tree=index_tree,
        sites=load_official_sites(sites_path) if sites_path else None,
    )
    # The government's own directories, applied after the page evidence has
    # withdrawn and re-applied its claims: a listing is added beside a page
    # claim, never over it, and withdrawn with it on the next build.
    from data_pipeline.verification.directories import (  # noqa: E402 — directories imports this module
        DEFAULT_DIRECTORY_EVIDENCE_PATH,
        apply_directory_evidence,
        load_directory_evidence,
    )

    resolved_directory_path = DEFAULT_DIRECTORY_EVIDENCE_PATH if directory_evidence_path == "default" else directory_evidence_path
    validation["directory_evidence"] = apply_directory_evidence(
        graph,
        load_directory_evidence(resolved_directory_path) if resolved_directory_path else {},
        index_tree=index_tree,
    )
    # OPM's own numbers, last and beside everything else: a headcount is
    # stamped next to the curated figure and never over it, and a position
    # listing is the archive's record of a period, never a claim about who
    # holds a post now.
    from data_pipeline.verification.headcounts import (  # noqa: E402 — headcounts imports this module
        DEFAULT_FEDSCOPE_EVIDENCE_PATH,
        DEFAULT_HEADCOUNT_EVIDENCE_PATH,
        apply_headcount_evidence,
        load_headcount_evidence,
    )
    from data_pipeline.verification.positions import (  # noqa: E402 — positions imports this module
        DEFAULT_POSITION_EVIDENCE_PATH,
        apply_position_evidence,
        load_position_evidence,
    )

    resolved_headcount_path = DEFAULT_HEADCOUNT_EVIDENCE_PATH if headcount_evidence_path == "default" else headcount_evidence_path
    # FedScope's March 2025 records are applied first and OPM's Federal Workforce Data over them: a node FWD names
    # takes FWD's count (the headline), a node only FedScope names keeps FedScope's, dated as it is. A build asked
    # for no headcount evidence (headcount_evidence_path=None) gets neither.
    if fedscope_headcount_evidence_path == "default":
        resolved_fedscope_path = DEFAULT_FEDSCOPE_EVIDENCE_PATH if resolved_headcount_path else None
    else:
        resolved_fedscope_path = fedscope_headcount_evidence_path
    fedscope_records = load_headcount_evidence(resolved_fedscope_path) if resolved_fedscope_path else {}
    validation["headcount_evidence_fedscope"] = apply_headcount_evidence(graph, fedscope_records, index_tree=index_tree)
    validation["headcount_evidence"] = apply_headcount_evidence(
        graph, load_headcount_evidence(resolved_headcount_path) if resolved_headcount_path else {}, index_tree=index_tree,
    )
    # What FedScope's civilians are paid, off FedScope's own rows and records: a March 2025 payroll that sits beside
    # whichever headcount is the headline, with its own count and period.
    from data_pipeline.verification.fedscope_payroll import apply_payroll_evidence  # noqa: E402

    validation["payroll_evidence"] = apply_payroll_evidence(graph, fedscope_records, index_tree=index_tree)
    resolved_position_path = DEFAULT_POSITION_EVIDENCE_PATH if position_evidence_path == "default" else position_evidence_path
    validation["position_evidence"] = apply_position_evidence(
        graph, load_position_evidence(resolved_position_path) if resolved_position_path else {}, index_tree=index_tree,
    )
    # OPM's CURRENT PLUM export, beside the archive's listing and never over
    # it: a second, independent document listing the post as it stands now.
    # Applied right after the archive so the salary-table joins below can
    # read either listing back through positions.LISTING_FIELD_BY_SOURCE.
    from data_pipeline.verification.plum_current import (  # noqa: E402 — plum_current imports this module
        DEFAULT_EVIDENCE_PATH as DEFAULT_PLUM_CURRENT_EVIDENCE_PATH,
        apply_current_listing,
        apply_current_pay,
        load_evidence as load_plum_current_evidence,
    )

    resolved_plum_current_path = (
        DEFAULT_PLUM_CURRENT_EVIDENCE_PATH if plum_current_evidence_path == "default" else plum_current_evidence_path
    )
    plum_current_evidence = load_plum_current_evidence(resolved_plum_current_path) if resolved_plum_current_path else {"nodes": {}, "pay": {}}
    validation["plum_current_evidence"] = apply_current_listing(graph, plum_current_evidence["nodes"], index_tree=index_tree)
    # USAJOBS vacancy announcements, where every committed announcement for a
    # reviewed title family states the same pay plan and grade (usajobs.py,
    # since 2026-10-07). A listing of the title family and nothing more: it
    # writes no source URL, no verification method and no placement. Applied
    # before the salary-table range below, which hangs off it exactly as it
    # hangs off a PLUM listing and is withdrawn with it.
    from data_pipeline.verification.usajobs import (  # noqa: E402 — usajobs imports this module
        DEFAULT_EVIDENCE_PATH as DEFAULT_VACANCY_EVIDENCE_PATH,
        apply_vacancy_listing,
        load_evidence as load_vacancy_evidence,
    )

    resolved_vacancy_path = (
        DEFAULT_VACANCY_EVIDENCE_PATH if vacancy_listing_evidence_path == "default" else vacancy_listing_evidence_path
    )
    validation["vacancy_listing_evidence"] = apply_vacancy_listing(
        graph, load_vacancy_evidence(resolved_vacancy_path) if resolved_vacancy_path else {}, index_tree=index_tree,
    )
    # The salary table last of all, because it is a gloss on the listing above
    # and is published only where that listing still reports the same level.
    from data_pipeline.verification.pay_tables import (  # noqa: E402 — pay_tables imports this module
        DEFAULT_PAY_EVIDENCE_PATH,
        apply_pay_evidence,
        load_pay_evidence,
        withdraw_pay_from_multi_post_nodes,
    )

    resolved_pay_path = DEFAULT_PAY_EVIDENCE_PATH if pay_evidence_path == "default" else pay_evidence_path
    validation["pay_evidence"] = apply_pay_evidence(
        graph, load_pay_evidence(resolved_pay_path) if resolved_pay_path else {}, index_tree=index_tree,
    )
    # The RANGE a salary table states for the listing's pay plan or grade --
    # a General Schedule grade's step 1 to step 10, or a pay system's minimum
    # and maximum. Its own field because it is a different shape of claim
    # from a rate: two bounds, no figure for the post, and for the General
    # Schedule base pay before locality. Tied to positionListing exactly as
    # positionPayRate is, and applied right after it for the same reason.
    from data_pipeline.verification.gs_pay import (  # noqa: E402 — gs_pay imports this module
        DEFAULT_EVIDENCE_PATH as DEFAULT_GRADE_PAY_EVIDENCE_PATH,
        apply_grade_pay,
        load_evidence as load_grade_pay_evidence,
    )

    resolved_grade_pay_path = (
        DEFAULT_GRADE_PAY_EVIDENCE_PATH if grade_pay_evidence_path == "default" else grade_pay_evidence_path
    )
    validation["grade_pay_evidence"] = apply_grade_pay(
        graph, load_grade_pay_evidence(resolved_grade_pay_path) if resolved_grade_pay_path else {}, index_tree=index_tree,
    )
    # The rate the current export itself prints for the one row under the
    # title, validated by financial_evidence and tied to the current listing
    # above exactly as positionPayRate is tied to the archive's: published
    # only while that listing still reports the same figure.
    validation["plum_current_pay"] = apply_current_pay(graph, plum_current_evidence["pay"], index_tree=index_tree)
    # The same Executive Schedule rate, from the other direction: the level
    # comes from 5 U.S.C. 5312-5316 rather than from the previous
    # administration's archive, so it needs no positionListing and survives a
    # build in which the archive says nothing. A fourth field, because the two
    # claims carry different dates and different withdrawal rules and folding
    # them together would have meant loosening a gate check that already
    # guards 29 published records.
    from data_pipeline.verification.statutory_schedule import (  # noqa: E402 — imports this module
        DEFAULT_EVIDENCE_PATH as DEFAULT_SCHEDULE_PAY_EVIDENCE_PATH,
        apply_schedule_pay,
        load_evidence as load_schedule_pay_evidence,
    )

    resolved_schedule_pay_path = (
        DEFAULT_SCHEDULE_PAY_EVIDENCE_PATH if schedule_pay_evidence_path == "default" else schedule_pay_evidence_path
    )
    validation["schedule_pay_evidence"] = apply_schedule_pay(
        graph, load_schedule_pay_evidence(resolved_schedule_pay_path) if resolved_schedule_pay_path else {},
        index_tree=index_tree,
    )
    # Two more single-source statutory-pay claims, one per branch — a
    # different field (positionStatutoryPay) from the Executive Schedule's
    # two-source join above, because the two claims are checked by different
    # rules and folding them together would let one source's rules be
    # satisfied by the other's fields.
    from data_pipeline.verification.judicial_pay import (  # noqa: E402 — judicial_pay imports this module
        DEFAULT_PAY_EVIDENCE_PATH as DEFAULT_JUDICIAL_PAY_EVIDENCE_PATH,
        apply_pay_evidence as apply_judicial_pay_evidence,
        load_pay_evidence as load_judicial_pay_evidence,
    )
    from data_pipeline.verification.congressional_pay import (  # noqa: E402 — congressional_pay imports this module
        DEFAULT_PAY_EVIDENCE_PATH as DEFAULT_CONGRESSIONAL_PAY_EVIDENCE_PATH,
        apply_pay_evidence as apply_congressional_pay_evidence,
        load_pay_evidence as load_congressional_pay_evidence,
    )

    resolved_judicial_pay_path = (
        DEFAULT_JUDICIAL_PAY_EVIDENCE_PATH if judicial_pay_evidence_path == "default" else judicial_pay_evidence_path
    )
    validation["judicial_pay_evidence"] = apply_judicial_pay_evidence(
        graph, load_judicial_pay_evidence(resolved_judicial_pay_path) if resolved_judicial_pay_path else {}, index_tree=index_tree,
    )
    resolved_congressional_pay_path = (
        DEFAULT_CONGRESSIONAL_PAY_EVIDENCE_PATH if congressional_pay_evidence_path == "default" else congressional_pay_evidence_path
    )
    validation["congressional_pay_evidence"] = apply_congressional_pay_evidence(
        graph, load_congressional_pay_evidence(resolved_congressional_pay_path) if resolved_congressional_pay_path else {}, index_tree=index_tree,
    )
    # After the Senate's own schedule, deliberately: Schedule 6 names the
    # three Senate leadership roles too, and `apply_pay_evidence` leaves a
    # node another source has already priced alone. Running it first would
    # swap one source's claim for another's and add no evidence.
    from data_pipeline.verification.us_code_pay_schedules import (  # noqa: E402 — imports this module
        DEFAULT_PAY_EVIDENCE_PATH as DEFAULT_US_CODE_PAY_SCHEDULE_EVIDENCE_PATH,
        apply_pay_evidence as apply_us_code_pay_schedule_evidence,
        load_pay_evidence as load_us_code_pay_schedule_evidence,
    )

    resolved_us_code_pay_schedule_path = (
        DEFAULT_US_CODE_PAY_SCHEDULE_EVIDENCE_PATH
        if us_code_pay_schedule_evidence_path == "default"
        else us_code_pay_schedule_evidence_path
    )
    validation["us_code_pay_schedule_evidence"] = apply_us_code_pay_schedule_evidence(
        graph,
        load_us_code_pay_schedule_evidence(resolved_us_code_pay_schedule_path) if resolved_us_code_pay_schedule_path else {},
        index_tree=index_tree,
    )
    # A section of the Code that states an office's salary outright -- 3
    # U.S.C. 102, the President -- in the same field, after every other
    # single-document source so the leave-alone rule holds in one direction.
    from data_pipeline.verification.us_code_stated_pay import (  # noqa: E402 — imports this module
        DEFAULT_PAY_EVIDENCE_PATH as DEFAULT_US_CODE_STATED_PAY_EVIDENCE_PATH,
        apply_pay_evidence as apply_us_code_stated_pay_evidence,
        load_pay_evidence as load_us_code_stated_pay_evidence,
    )

    resolved_us_code_stated_pay_path = (
        DEFAULT_US_CODE_STATED_PAY_EVIDENCE_PATH
        if us_code_stated_pay_evidence_path == "default"
        else us_code_stated_pay_evidence_path
    )
    validation["us_code_stated_pay_evidence"] = apply_us_code_stated_pay_evidence(
        graph,
        load_us_code_stated_pay_evidence(resolved_us_code_stated_pay_path) if resolved_us_code_stated_pay_path else {},
        index_tree=index_tree,
    )
    # A BAND rather than a rate, in its own field: see
    # `va_title38_pay.apply_pay_evidence` for why it cannot share one with a
    # claim whose withdrawal depends on a PLUM listing.
    from data_pipeline.verification.va_title38_pay import (  # noqa: E402 — imports this module
        DEFAULT_PAY_EVIDENCE_PATH as DEFAULT_VA_TITLE38_PAY_EVIDENCE_PATH,
        apply_pay_evidence as apply_va_title38_pay_evidence,
        load_pay_evidence as load_va_title38_pay_evidence,
    )

    resolved_va_title38_pay_path = (
        DEFAULT_VA_TITLE38_PAY_EVIDENCE_PATH
        if va_title38_pay_evidence_path == "default"
        else va_title38_pay_evidence_path
    )
    validation["va_title38_pay_evidence"] = apply_va_title38_pay_evidence(
        graph,
        load_va_title38_pay_evidence(resolved_va_title38_pay_path) if resolved_va_title38_pay_path else {},
        index_tree=index_tree,
    )
    # The same field from a second schedule: the U.S. Attorneys' AD pay plan
    # chart, whose first table is headed with the title it pays (doj_ad_pay.py,
    # since 2026-10-08). A band for the title, so it may sit on a node that
    # stands for several posts; the multi-post sweep stamps `holders` on it.
    from data_pipeline.verification.doj_ad_pay import (  # noqa: E402 — imports this module
        DEFAULT_PAY_EVIDENCE_PATH as DEFAULT_DOJ_AD_PAY_EVIDENCE_PATH,
        apply_pay_evidence as apply_doj_ad_pay_evidence,
        load_pay_evidence as load_doj_ad_pay_evidence,
    )

    resolved_doj_ad_pay_path = (
        DEFAULT_DOJ_AD_PAY_EVIDENCE_PATH if doj_ad_pay_evidence_path == "default" else doj_ad_pay_evidence_path
    )
    validation["doj_ad_pay_evidence"] = apply_doj_ad_pay_evidence(
        graph,
        load_doj_ad_pay_evidence(resolved_doj_ad_pay_path) if resolved_doj_ad_pay_path else {},
        index_tree=index_tree,
    )
    # Last of the judicial pay passes, deliberately: this is the only source
    # here whose figure no document states, and `apply_pay_evidence` leaves a
    # node another source has already priced alone. Running it after the
    # printed-rate sources is what makes that rule mean something.
    from data_pipeline.verification.derived_pay import (  # noqa: E402 — imports this module
        DEFAULT_PAY_EVIDENCE_PATH as DEFAULT_DERIVED_PAY_EVIDENCE_PATH,
        apply_pay_evidence as apply_derived_pay_evidence,
        load_pay_evidence as load_derived_pay_evidence,
    )

    resolved_derived_pay_path = (
        DEFAULT_DERIVED_PAY_EVIDENCE_PATH
        if derived_pay_evidence_path == "default"
        else derived_pay_evidence_path
    )
    validation["derived_pay_evidence"] = apply_derived_pay_evidence(
        graph,
        load_derived_pay_evidence(resolved_derived_pay_path) if resolved_derived_pay_path else {},
        index_tree=index_tree,
    )
    # After every printed-rate source and after the Executive Schedule's own
    # route, because it leaves a node any of those already priced alone: a
    # figure set by reference to a level never displaces one the level's
    # own list or a printed table gives the post directly.
    from data_pipeline.verification.tier_reference_pay import (  # noqa: E402 — imports this module
        DEFAULT_PAY_EVIDENCE_PATH as DEFAULT_TIER_REFERENCE_PAY_EVIDENCE_PATH,
        apply_pay_evidence as apply_tier_reference_pay_evidence,
        load_pay_evidence as load_tier_reference_pay_evidence,
    )

    resolved_tier_reference_pay_path = (
        DEFAULT_TIER_REFERENCE_PAY_EVIDENCE_PATH
        if tier_reference_pay_evidence_path == "default"
        else tier_reference_pay_evidence_path
    )
    validation["tier_reference_pay_evidence"] = apply_tier_reference_pay_evidence(
        graph,
        load_tier_reference_pay_evidence(resolved_tier_reference_pay_path) if resolved_tier_reference_pay_path else {},
        index_tree=index_tree,
    )
    # The uniformed services: a grade a statute fixes, joined to 37 U.S.C. 201
    # and Schedule 8 of the pay-adjustment order; the senior enlisted advisers
    # from the schedule's own footnote. After every other route for the same
    # reason the tier-reference pass is: it leaves a priced node alone.
    from data_pipeline.verification.military_pay import (  # noqa: E402 — imports this module
        DEFAULT_PAY_EVIDENCE_PATH as DEFAULT_MILITARY_PAY_EVIDENCE_PATH,
        apply_pay_evidence as apply_military_pay_evidence,
        load_pay_evidence as load_military_pay_evidence,
    )

    resolved_military_pay_path = (
        DEFAULT_MILITARY_PAY_EVIDENCE_PATH
        if military_pay_evidence_path == "default"
        else military_pay_evidence_path
    )
    validation["military_pay_evidence"] = apply_military_pay_evidence(
        graph,
        load_military_pay_evidence(resolved_military_pay_path) if resolved_military_pay_path else {},
        index_tree=index_tree,
    )
    from data_pipeline.verification.whitehouse_pay import (  # noqa: E402 — whitehouse_pay imports this module
        DEFAULT_PAY_EVIDENCE_PATH as DEFAULT_WHITEHOUSE_PAY_EVIDENCE_PATH,
        apply_pay_evidence as apply_whitehouse_pay_evidence,
        load_pay_evidence as load_whitehouse_pay_evidence,
    )

    resolved_whitehouse_pay_path = (
        DEFAULT_WHITEHOUSE_PAY_EVIDENCE_PATH if whitehouse_pay_evidence_path == "default" else whitehouse_pay_evidence_path
    )
    validation["whitehouse_pay_evidence"] = apply_whitehouse_pay_evidence(
        graph, load_whitehouse_pay_evidence(resolved_whitehouse_pay_path) if resolved_whitehouse_pay_path else {}, index_tree=index_tree,
    )
    # USAspending File A, last: a gross fiscal-year-to-date outlay stamped in
    # its own block beside the Treasury figure. It reads no cost field and
    # writes none; the panel prints it under its own heading and the gate
    # refuses it anywhere it could pass for the cost.
    from data_pipeline.verification.usaspending import (  # noqa: E402 — usaspending imports this module
        DEFAULT_EVIDENCE_PATH as DEFAULT_USASPENDING_EVIDENCE_PATH,
        apply_usaspending_evidence,
        load_usaspending_evidence,
    )

    resolved_usaspending_path = (
        DEFAULT_USASPENDING_EVIDENCE_PATH if usaspending_evidence_path == "default" else usaspending_evidence_path
    )
    from data_pipeline.verification.net_cost import (  # noqa: E402 — same late-import shape as usaspending
        apply_net_cost_evidence,
        load_net_cost_evidence,
    )

    default_net_cost_path = PROJECT_ROOT / "data" / "verification" / "net_cost_evidence.json"
    resolved_net_cost_path = (
        default_net_cost_path if net_cost_evidence_path == "default" else net_cost_evidence_path
    )
    validation["net_cost_evidence"] = apply_net_cost_evidence(
        graph, load_net_cost_evidence(resolved_net_cost_path) if resolved_net_cost_path else {}, index_tree=index_tree,
    )
    # The United States Government Manual, applied last of the evidence
    # modules and never over a page claim: a post confirmed on its own
    # organisation's website keeps that method and gains this as a second
    # source, which the confidence arithmetic rewards without relabelling
    # what was read.
    from data_pipeline.verification.govman import (  # noqa: E402 — same late-import shape as net_cost
        apply_govman_evidence,
        apply_govman_office_evidence,
        apply_govman_org_evidence,
        load_govman_evidence,
        load_govman_office_evidence,
        load_govman_org_evidence,
    )

    default_govman_path = PROJECT_ROOT / "data" / "verification" / "govman_evidence.json"
    resolved_govman_path = (
        default_govman_path if govman_evidence_path == "default" else govman_evidence_path
    )
    validation["govman_evidence"] = apply_govman_evidence(
        graph, load_govman_evidence(resolved_govman_path) if resolved_govman_path else {}, index_tree=index_tree,
    )
    # The organisation route from the same document: an entry for the unit
    # itself, and where the Manual files it. Beside a page claim, never over
    # it; the one route to evidence for units on the 67 walled hosts.
    validation["govman_org_evidence"] = apply_govman_org_evidence(
        graph, load_govman_org_evidence(resolved_govman_path) if resolved_govman_path else {}, index_tree=index_tree,
    )
    # The narrow third route from the same document: a top-level Manual entry
    # that IS an office rather than an agency. Two nodes carry it -- the
    # President and the Vice President -- and neither could be reached by
    # either route above, because `match_organisations` skips every post and
    # the post route needs the post's own parent to have an entry.
    validation["govman_office_evidence"] = apply_govman_office_evidence(
        graph, load_govman_office_evidence(resolved_govman_path) if resolved_govman_path else {}, index_tree=index_tree,
    )
    # The signature blocks of published Federal Register documents: the title
    # an official stated for themselves on the day they signed. Beside a page
    # or Manual claim, never over it, and never a placement -- one document is
    # one observation.
    from data_pipeline.verification.federal_register_signatures import (  # noqa: E402 — same late-import shape as govman
        DEFAULT_EVIDENCE_PATH as DEFAULT_FR_SIGNATURE_EVIDENCE_PATH,
        apply_signature_evidence,
        load_signature_evidence,
    )

    resolved_fr_signature_path = (
        DEFAULT_FR_SIGNATURE_EVIDENCE_PATH if fr_signature_evidence_path == "default" else fr_signature_evidence_path
    )
    validation["fr_signature_evidence"] = apply_signature_evidence(
        graph, load_signature_evidence(resolved_fr_signature_path) if resolved_fr_signature_path else {},
        index_tree=index_tree,
    )
    # OMB's Public Budget Database, beside the cost and never in it. Applied
    # after the evidence sweep has withdrawn the field, so a package whose
    # actual/estimate boundary has moved cannot leave a stale actual behind.
    from data_pipeline.verification.omb_budget import (  # noqa: E402 — same late-import shape as net_cost
        apply_omb_budget_evidence,
        load_omb_budget_evidence,
    )

    default_omb_path = PROJECT_ROOT / "data" / "verification" / "omb_budget_evidence.json"
    resolved_omb_path = (
        default_omb_path if omb_budget_evidence_path == "default" else omb_budget_evidence_path
    )
    validation["omb_budget_evidence"] = apply_omb_budget_evidence(
        graph, load_omb_budget_evidence(resolved_omb_path) if resolved_omb_path else {}, index_tree=index_tree,
    )
    # What each chamber paid out for a committee's account, from the House's
    # Statement of Disbursements and the Senate's Report of the Secretary.
    # Beside the estimate and never in it, on a node typed Committee only.
    from data_pipeline.verification.committee_disbursements import (  # noqa: E402 — same late-import shape as omb_budget
        DEFAULT_EVIDENCE_PATH as DEFAULT_COMMITTEE_DISBURSEMENTS_PATH,
        apply_committee_disbursements_evidence,
        load_committee_disbursements_evidence,
    )

    resolved_disbursements_path = (
        DEFAULT_COMMITTEE_DISBURSEMENTS_PATH
        if committee_disbursements_evidence_path == "default" else committee_disbursements_evidence_path
    )
    validation["committee_disbursements_evidence"] = apply_committee_disbursements_evidence(
        graph,
        load_committee_disbursements_evidence(resolved_disbursements_path) if resolved_disbursements_path else {},
        index_tree=index_tree,
    )
    # A completed year's net outlays for the reviewed accounts of the Combined
    # Statement's Legislative Branch chapter (CURATION.md Sec 22.8). Beside the
    # estimate and never in it; read as a split weight only where every
    # sibling that is a unit carries a record (resolve_sibling_weights).
    from data_pipeline.verification.combined_statement import (  # noqa: E402 — same late-import shape as omb_budget
        DEFAULT_EVIDENCE_PATH as DEFAULT_COMBINED_STATEMENT_PATH,
        apply_combined_statement_evidence,
        load_combined_statement_evidence,
    )

    resolved_combined_path = (
        DEFAULT_COMBINED_STATEMENT_PATH
        if combined_statement_evidence_path == "default" else combined_statement_evidence_path
    )
    validation["combined_statement_evidence"] = apply_combined_statement_evidence(
        graph,
        load_combined_statement_evidence(resolved_combined_path) if resolved_combined_path else {},
        index_tree=index_tree,
    )
    validation["usaspending_evidence"] = apply_usaspending_evidence(
        graph, load_usaspending_evidence(resolved_usaspending_path) if resolved_usaspending_path else {}, index_tree=index_tree,
    )
    # USAspending's object-class breakdown for the same toptier agencies:
    # where the money goes, staff pay first, beside the cost and never in it.
    from data_pipeline.verification.object_class import (  # noqa: E402 — imports usaspending, which imports this module
        DEFAULT_EVIDENCE_PATH as DEFAULT_OBJECT_CLASS_EVIDENCE_PATH,
        apply_evidence as apply_object_class_evidence,
        load_evidence as load_object_class_evidence,
    )

    resolved_object_class_path = (
        DEFAULT_OBJECT_CLASS_EVIDENCE_PATH if object_class_evidence_path == "default" else object_class_evidence_path
    )
    validation["object_class_evidence"] = apply_object_class_evidence(
        graph, load_object_class_evidence(resolved_object_class_path) if resolved_object_class_path else {},
        index_tree=index_tree,
    )
    proof_status_counts, _ = annotate_proof_tree(
        graph,
        parent_is_proven=True,
        is_root=True,
        trusted_node_ids=set(existing_ids),
        prune_unproven=enforce_export_gate,
    )
    filter_relationships_to_kept_nodes(graph)
    # The anchor comes from this run's payloads. The previous graph.json is
    # re-fed as a payload too, and its copy used to be indistinguishable from a
    # fresh fetch: a build with the Treasury stage down republished the old
    # total as if fetched today. A carried-over anchor is still the Treasury
    # measurement for its record_date, so it keeps its status — but it says so.
    budget_summary = fresh_budget_summary
    budget_summary_reused = False
    if budget_summary is None and reused_budget_summary is not None:
        budget_summary = dict(reused_budget_summary)
        budget_summary["reused_from_previous_build"] = True
        budget_summary_reused = True
    validation["budget_summary_reused_from_previous_build"] = budget_summary_reused
    if budget_summary:
        graph["__budgetSummary"] = budget_summary
        validation["budget_summary"] = budget_summary

    duplicate_child_rollups_dropped = drop_duplicate_child_rollups(graph)
    annotate_resolved_costs(graph, budget_summary=budget_summary)
    pre_export_graph_node_map, _ = index_tree(graph)
    audit_report = generate_audit_report(pre_export_graph_node_map.values())
    node_export_policy = NodeRequirements().evaluate_export_nodes(
        pre_export_graph_node_map.values(),
        trusted_node_ids=set(existing_ids),
    )
    cost_export_policy = CostValidator().evaluate_nodes(
        pre_export_graph_node_map.values(),
        trusted_node_ids=set(existing_ids),
    )
    if enforce_export_gate:
        allowed_graph_ids = (
            set(cost_export_policy["allowed_ids"])
            & set(node_export_policy["allowed_ids"])
        )
        pruned_roots = prune_tree_to_allowed_ids(graph, allowed_graph_ids, is_root=True)
        graph = pruned_roots[0] if pruned_roots else graph
    orphan_resolution = resolve_root_orphans(graph, trusted_node_ids=set(existing_ids))
    filter_relationships_to_kept_nodes(graph)
    validity_report = annotate_resolved_costs(graph, budget_summary=budget_summary)
    # After the tree is final and pruned: the count a name states is only
    # comparable with the children the published graph actually carries.
    validity_report["stated_counts"] = annotate_stated_counts(graph)
    validity_report["treasury_lines_recoloured"] = colour_treasury_lines(graph)
    validity_report["government_wide_receipts_attached_to_root"] = mark_government_wide_receipts_attached(graph)
    # How each measured unit's total adds up, part by part, from the committed
    # statement the graph was built from: which part lands on which child,
    # which is drawn elsewhere, which no node carries, and what is not
    # attributed (treasury_sums.py). After the cascade, since it reads the
    # final statuses and the estimated children the no-node money is divided
    # among.
    from data_pipeline.exporter.treasury_sums import annotate_treasury_sums  # noqa: E402 — imports this module

    validity_report["treasury_sums"] = annotate_treasury_sums(graph)
    # And only now can a rate of basic pay be taken off a node that stands for
    # several posts: `representsPosts` does not exist until the line above
    # computes it, so the guard inside apply_pay_evidence (which runs at 2329,
    # before the tree is even pruned) never sees it on a fresh build. One
    # generic sweep for all three fields it can write — positionPayRate,
    # judicial_pay's/congressional_pay's positionStatutoryPay and
    # whitehouse_pay's positionReportedPay — since the multi-post rule is the
    # same rule on each.
    multi_post_withdrawn = withdraw_pay_from_multi_post_nodes(graph)
    # The grading cap, and it has to be HERE rather than beside the evidence
    # passes: every `apply_*` ends in `verify_node_sources`, and so does
    # `annotate_proof_tree`, both of which recompute the status from the URL
    # count and silently undid a cap applied earlier -- the gate caught it.
    # A node every one of whose `official_site` sources was reached through a
    # recorded alternative name is held at `partial`; `verified` is what two
    # documents naming the unit outright earn, and writing an identification
    # down is not that.
    from data_pipeline.verification.aliases import cap_alias_only_confirmations  # noqa: E402

    validation["alias_matches"] = cap_alias_only_confirmations(graph, index_tree=index_tree)
    # A recorded reason no official document can be read for a unit, where
    # every route above left an organisation with no method and no queued page
    # that went unread: the verifier's own name floor, or the phase 1b
    # nomination ledger's latest decline, quoted and never invented. It runs
    # after every evidence pass because it must read the FINAL method.
    from data_pipeline.verification.no_document import (  # noqa: E402 — no_document imports evidence, which imports this module
        DEFAULT_LEDGER_DIR as DEFAULT_NO_DOCUMENT_LEDGER_DIR,
        apply_no_document_evidence,
        read_source_ledger,
    )

    resolved_ledger_dir = DEFAULT_NO_DOCUMENT_LEDGER_DIR if no_document_ledger_dir == "default" else no_document_ledger_dir
    validation["no_document_evidence"] = apply_no_document_evidence(
        graph,
        ledger=read_source_ledger(resolved_ledger_dir) if resolved_ledger_dir else {},
        index_tree=index_tree,
    )
    # The money analogue, after every sourced-figure pass: an organisation
    # left with only an apportioned estimate says which held money documents
    # were checked for its name and found none, or which one prints the name
    # under a heading no reviewed rule has turned into a figure.
    from data_pipeline.verification.cost_no_document import apply_cost_no_document  # noqa: E402

    validation["cost_no_document"] = apply_cost_no_document(graph, index_tree=index_tree) if cost_no_document else {"skipped": True}
    validation["pay_evidence"]["stands_for_many_posts"] = multi_post_withdrawn
    validation["grade_pay_evidence"]["stands_for_many_posts_after_pruning"] = multi_post_withdrawn
    validation["judicial_pay_evidence"]["stands_for_many_posts_after_pruning"] = multi_post_withdrawn
    validation["congressional_pay_evidence"]["stands_for_many_posts_after_pruning"] = multi_post_withdrawn
    validation["us_code_pay_schedule_evidence"]["stands_for_many_posts_after_pruning"] = multi_post_withdrawn
    validation["va_title38_pay_evidence"]["stands_for_many_posts_after_pruning"] = multi_post_withdrawn
    validation["derived_pay_evidence"]["stands_for_many_posts_after_pruning"] = multi_post_withdrawn
    validation["tier_reference_pay_evidence"]["stands_for_many_posts_after_pruning"] = multi_post_withdrawn
    validation["military_pay_evidence"]["stands_for_many_posts_after_pruning"] = multi_post_withdrawn
    # How many documents each pay figure rests on, and what that count is
    # worth on this project's own source arithmetic. Last, deliberately: it
    # counts the URLs a block actually ends up carrying, so it must run after
    # every pay pass and after the multi-post sweep has withdrawn what it
    # withdraws.
    from data_pipeline.verification.pay_documents import (  # noqa: E402 — imports this module
        annotate_pay_documents,
    )

    validation["pay_documents"] = annotate_pay_documents(graph)
    # Who pays a post, where committed official documents say it is not the
    # federal government: the posts of DOE's sixteen contractor-operated
    # laboratories (employment_status.py, since 2026-10-07). After every pay
    # pass and the multi-post sweep, because it leaves a post any pay
    # document has priced alone and must read that off the final tree.
    from data_pipeline.verification.employment_status import (  # noqa: E402 — imports this module
        DEFAULT_EVIDENCE_PATH as DEFAULT_EMPLOYMENT_STATUS_EVIDENCE_PATH,
        apply_employment_status,
        load_evidence as load_employment_status_evidence,
    )

    resolved_employment_status_path = (
        DEFAULT_EMPLOYMENT_STATUS_EVIDENCE_PATH
        if employment_status_evidence_path == "default"
        else employment_status_evidence_path
    )
    validation["employment_status_evidence"] = apply_employment_status(
        graph,
        load_employment_status_evidence(resolved_employment_status_path) if resolved_employment_status_path else {},
        index_tree=index_tree,
    )
    validation["whitehouse_pay_evidence"]["stands_for_many_posts_after_pruning"] = multi_post_withdrawn
    # The pay analogue of the explained blank, last of all: a post no pay
    # document prices and no employer block explains says which held
    # title-listing pay documents were checked for its title and whether any
    # prints it. It must read the FINAL pay fields and the employer block, so it
    # runs after every pay pass, the multi-post sweep and the employer pass.
    from data_pipeline.verification.pay_no_document import apply_pay_no_document  # noqa: E402 — imports this module

    validation["pay_no_document"] = apply_pay_no_document(graph) if pay_no_document else {"skipped": True}
    # The source registry, last of all: each source's copy date is read off the
    # FINAL blocks on the nodes, so it runs after every pass that stamps one.
    from data_pipeline.freshness import annotate_source_registry  # noqa: E402

    validation["source_registry"] = annotate_source_registry(graph)
    validity_report["audit_report"] = {"summary": deepcopy(audit_report.get("summary", {}))}
    validity_report["root_orphan_resolution"] = orphan_resolution
    validity_report["treasury_outlay_rows"] = outlay_stats
    # Budget vs actual (GitHub issue #1): the curated budget notes against the
    # Treasury lines now on the nodes. Full rows go to their own file beside
    # the validity report; the summary travels with the stats.
    reconciliation = reconcile_nodes(list(index_tree(graph)[0].values()), amount_parser=parse_cost_amount)
    validity_report["budget_reconciliation"] = reconciliation["summary"]
    validation["budget_reconciliation"] = reconciliation["summary"]
    reconciliation_path = Path(validity_report_output_path).parent / "budget_reconciliation.json"
    validity_report["cost_export_policy"] = summarize_export_policy(cost_export_policy)
    validity_report["node_export_policy"] = summarize_export_policy(node_export_policy)
    graph_node_map, graph_parent_map = index_tree(graph)
    kept_graph_ids = set(graph_node_map)
    export_nodes = [node for node in export_nodes if node["id"] in kept_graph_ids]
    published_root_id = str(graph.get("id") or "")
    export_edges = [
        edge
        for edge in export_edges
        if edge["source"] in kept_graph_ids and edge["target"] in kept_graph_ids
    ]
    for node in export_nodes:
        graph_node = graph_node_map.get(node["id"])
        if not graph_node:
            continue
        # Pruning promotes a rejected node's children upward; the parentId they
        # carried pointed at the node that is no longer published. The tree is
        # the truth about placement, so both artefacts read it from there.
        tree_parent_id = graph_parent_map.get(node["id"])
        if tree_parent_id and tree_parent_id != published_root_id:
            node["parentId"] = tree_parent_id
            node.pop("attachToRoot", None)
            if graph_node.get("parentId") and graph_node["parentId"] != tree_parent_id:
                graph_node["parentId"] = tree_parent_id
            graph_node.pop("attachToRoot", None)
        else:
            node.pop("parentId", None)
            graph_node.pop("parentId", None)
        # The tree is the authority on evidence too: the fields the evidence
        # module owns, and the source fields it edits, are synced from the tree
        # node and dropped when the tree node lacks them, so a claim withdrawn
        # from the tree is not left standing in this file.
        #
        # This used to say expanded_nodes.json "is re-fed as a payload on the
        # next run", which was never true — `load_existing_graph_payload` reads
        # graph.json and nothing anywhere reads this file back. The sync is
        # still right, for the reason above; the justification was wrong.
        # Since 2026-09-14 the site does not fetch this file either: all 546
        # of its nodes are already in the tree, and merging it overwrote the
        # curated `employees` text with a bare integer on 151 of them.
        from data_pipeline.verification.evidence import EVIDENCE_OWNED_FIELDS  # noqa: E402 — evidence imports this module

        for field_name in (*EVIDENCE_OWNED_FIELDS, "sourceUrls", "sourceTypes", "sourceCount", "lastVerified",
                           "verificationStatus", "confidenceScore", "existsProven", "proofSourceCount", "proofSourceTypes"):
            if field_name in graph_node:
                node[field_name] = deepcopy(graph_node[field_name])
            else:
                node.pop(field_name, None)
        # The tree is the authority on what the node is called (a curated name
        # survives the merge there; the payload copy went through normalize_name).
        for field_name in ("name", "type"):
            if graph_node.get(field_name):
                node[field_name] = deepcopy(graph_node[field_name])
        for field_name in COST_EXPORT_FIELDS:
            node[field_name] = deepcopy(graph_node.get(field_name))
        node["proofStatus"] = deepcopy(graph_node.get("proofStatus"))
        node["proofReason"] = deepcopy(graph_node.get("proofReason"))
        node["proofSourceCount"] = deepcopy(graph_node.get("proofSourceCount"))
        node["existsProven"] = deepcopy(graph_node.get("existsProven"))
        node["parentProven"] = deepcopy(graph_node.get("parentProven"))
    # The run record describes what is published. These were first counted before
    # the evidence passes and the alias cap, so count them again here.
    published_statuses: dict[str, int] = {}
    for published_node, _ in walk_tree(graph):
        status = str(published_node.get("verificationStatus") or "unverified")
        published_statuses[status] = published_statuses.get(status, 0) + 1
    validity_report["summary"]["verification_status_counts"] = published_statuses
    validation["verified_node_count"] = published_statuses.get("verified", 0)
    validation["average_confidence_score"] = round(
        sum(float(node.get("confidenceScore") or 0.0) for node in export_nodes) / max(len(export_nodes), 1), 2
    )
    validation.update(validity_report["summary"])
    validation["graph_summary"] = deepcopy(validity_report["summary"])
    validation["audit_report"] = deepcopy(audit_report)
    validation["node_export_policy"] = deepcopy(node_export_policy["summary"])
    validation["export_verification_status_counts"] = deepcopy(validity_report["summary"].get("verification_status_counts", {}))
    validation["export_verified_node_count"] = int(validity_report["summary"].get("verification_status_counts", {}).get("verified", 0))
    validation["export_average_confidence_score"] = validation.get("average_confidence_score")
    validation["pre_export_audit_summary"] = deepcopy(audit_report["summary"])
    validation["cost_export_policy"] = deepcopy(cost_export_policy["summary"])
    validation["node_validation_rejected_nodes"] = int(node_export_policy["summary"].get("nodes_rejected", 0))
    validation["cost_validation_rejected_nodes"] = int(cost_export_policy["summary"].get("nodes_rejected", 0))
    validation["root_orphan_resolution"] = deepcopy(orphan_resolution["summary"])
    # The names, not just the count. An unplaced orphan is usually a real
    # federal body the curated hierarchy is missing (the Corporation for
    # National and Community Service was the first), and this is the committed
    # run record — the list belongs where a human will see it.
    validation["root_orphan_resolution"]["unplaced"] = [
        entry.get("name") for entry in orphan_resolution.get("orphans_unplaced", [])
    ][:50]
    validation["duplicate_child_rollups_dropped"] = duplicate_child_rollups_dropped
    validation["proof_status_counts_before_cull"] = proof_status_counts
    validation["exported_node_count"] = len(export_nodes)
    validation["exported_edge_count"] = len(export_edges)
    validation["pipeline_summary"]["final_node_count"] = len(export_nodes)
    validation["pipeline_summary"]["nodes_removed_cost_validation"] = int(cost_export_policy["summary"].get("nodes_rejected", 0))

    write_json_file(graph_path, graph)
    if min_graph_path is not None:
        write_json_file(min_graph_path, prune_graph_for_viewer(graph), compact=True)
    write_json_file(nodes_path, export_nodes)
    write_json_file(edges_path, export_edges)
    write_json_file(validity_report_path, validity_report)
    write_json_file(reconciliation_path, reconciliation)

    return BuildResult(
        nodes=export_nodes,
        edges=export_edges,
        graph=graph,
        graph_path=graph_path,
        min_graph_path=min_graph_path,
        nodes_path=nodes_path,
        edges_path=edges_path,
        validation=validation,
        validity_report_path=validity_report_path,
    )


def main() -> int:
    try:
        result = build_graph(payloads=[])
    except UnreadablePublishedGraph as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    print(format_pipeline_summary(result.validation["pipeline_summary"]))
    print(f"Wrote graph to {result.graph_path}")
    print(f"Wrote {len(result.nodes)} nodes to {result.nodes_path}")
    print(f"Wrote {len(result.edges)} edges to {result.edges_path}")
    print(json.dumps(result.validation, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
