#!/usr/bin/env python3
"""Nominations: agents propose what to check, the machine decides what is true.

305 of the graph's 788 organisations have no candidate page in
`official_sites.json`, so the verifier has nothing to fetch for them and they
can never earn a source however long it runs. `status --kind source` computes
that from the graph and the sites file rather than from this sentence; it read
611 when this module was written, and 483 organisations now have a page. The bottleneck is not fetching;
it is *knowing which URL to fetch*. That is a job an agent can do and a script
cannot, so this harness lets many agents nominate — in parallel, without
colliding — and keeps the adjudication where it belongs.

**A nomination is not a claim.** `official_sites.json` has always said so:
"A URL here is something to check, not evidence." An agent proposing
`https://www.nist.gov/` for NIST is proposing a fetch, and
`scripts/verify_base_graph.py` decides by reading the page and testing
label equality. The worst a wrong nomination can do is waste one request.
That division — agents nominate from what they know, the machine confirms
from what it read — is what makes it safe to run this at the scale of the
whole tree.

    python scripts/nominate.py status --kind source
    python scripts/nominate.py next --kind source --shard 1/8 --count 25 > batch.json
    python scripts/nominate.py record --kind source --file proposals.json --run agent-1
    python scripts/nominate.py report --kind source
    python scripts/nominate.py promote --kind source --dry-run

Parallelism. `--shard k/N` partitions the work deterministically, and each
agent writes its own ledger under `data/audit/nominations/`, so N agents never
touch the same file and git merges their branches without conflict.

`promote` is the only command that writes outside `data/audit/`, and it writes
one file — `official_sites.json`, the fetch queue — recording every promoted
URL in `official_sites_provenance.json` exactly as `seed_official_sites.py`
does. Nothing here ever writes evidence, a cost, or the curated graph.

See docs/SOURCE_NOMINATION_RUNBOOK.md (kind=source) and
docs/COST_NOMINATION_RUNBOOK.md (kind=cost) for the agent's instructions.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GRAPH = PROJECT_ROOT / "output" / "graph.json"
EVIDENCE_DIR = PROJECT_ROOT / "data" / "verification"
SITES = EVIDENCE_DIR / "official_sites.json"
PROVENANCE = EVIDENCE_DIR / "official_sites_provenance.json"
LEDGER_DIR = PROJECT_ROOT / "data" / "audit" / "nominations"

# Run as a script, the repository root is not on sys.path.
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
# Imported under a distinct name on purpose. This module already defines its
# own `is_organisation` further down, and the two tests are deliberately
# different: for PAGE nomination a committee is an organisation (the Senate's
# committees have real pages and the repo has nominated them), while for a
# MEASURED COST the release gate refuses a committee outright. Importing the
# stricter one as `is_organisation` silently shadowed it — the guard below
# then ran the looser local test and let a committee through.
from data_pipeline.verification.financial_evidence import (  # noqa: E402
    BASES as FINANCIAL_BASES,
    SOURCE_TYPES as FINANCIAL_SOURCE_TYPES,
    NON_MONETARY_BASES as FINANCIAL_NON_MONETARY_BASES,
    POSITION_ONLY_BASES as FINANCIAL_POSITION_ONLY_BASES,
    is_organisation as may_carry_a_measured_cost,
)

KINDS = ("source", "cost")

# A page nomination must be somewhere the verifier will agree to fetch and
# that could be an organisation's own site. Dataset hosts are excluded for the
# same reason classify_source_url stopped calling them official sites: a
# FiscalData URL is a record about a unit, never the unit's page.
DATASET_HOSTS = ("fiscaldata.treasury.gov", "api.fiscaldata.treasury.gov", "api.usaspending.gov")
SOURCE_ROLES = ("own_site", "parent_listing", "official_list")

# What a cost nomination may name. Each is a different measurement and the
# graph must never let one stand in for another.
#
# One vocabulary, defined once. This list used to be five names written here
# and a different, longer list written in the evidence module — two spellings
# of one concept, which is how a nomination for a Congressional Justification
# (which reports a budget *request*) became inexpressible while the evidence
# side could record it happily. Nothing is lost by widening it: every one of
# the 5,195 cost nominations on file is a noCandidate carrying no metric at
# all, so there is no stored value to migrate.
COST_METRICS = tuple(sorted(FINANCIAL_BASES))
#: One vocabulary with the evidence side, by construction rather than by
#: copying: a figure `financial_evidence` can record must be a figure this
#: side can name. The hand-kept list this replaced had drifted twice -- it
#: spelled the AFR system `agency_afr` where the evidence side records
#: `agency_financial_report`, and it had no entry for the White House staff
#: report, so the 166 posts that report already prices could not be written
#: down as a crosswalk entry at all, and were refused on that ground.
COST_SYSTEMS = tuple(sorted(FINANCIAL_SOURCE_TYPES))

CONFIDENCES = ("likely", "speculative")
NO_CANDIDATE_REASONS = (
    "not_an_organisation",          # a position, role or accounting line
    "editorial_grouping",           # a curated grouping the government does not name
    "covered_by_parent",            # no page of its own; the parent's page is the right check
    "no_public_page_known",         # a real unit with nothing this agent can name
    "not_on_a_gov_host",            # usps.com, si.edu — real, but the verifier will refuse them
    # The two below were measured, not guessed, and they exist because the
    # first pass with a working network found that "no_public_page_known" was
    # carrying three different facts. A unit whose page nobody can name, a
    # unit whose page this project refuses to fetch, and a unit whose page was
    # read and does not carry the graph's name for it are three different
    # problems with three different fixes — widen the allowlist, change the
    # robots policy, or correct the curated name — and one reason string hid
    # which. Both REQUIRE a probe block, because each asserts something about
    # a specific page rather than about the agent's ignorance.
    "host_refuses_crawler",         # a .gov/.mil page exists; the host will not serve robots.txt
    "page_read_does_not_name_it",   # the page was read; the curated name is not a label on it
)

#: The reasons above that are a claim about a page rather than an admission of
#: ignorance, and so may not be given without the reading that supports them.
REASONS_REQUIRING_A_PROBE = ("host_refuses_crawler", "page_read_does_not_name_it")
PROBE_VERDICTS = ("refused", "fetch_failed", "read_not_labelled", "read_labelled_in_navigation")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {} if default is None else default


def walk(node, parent=None):
    yield node, parent
    for child in node.get("children") or []:
        if isinstance(child, dict):
            yield from walk(child, node)


def load_graph():
    graph = load_json(GRAPH)
    if not graph:
        raise SystemExit(f"{GRAPH} is missing. Run scripts/regenerate_published_graph.py first.")
    order, parents, by_id = [], {}, {}
    for node, parent in walk(graph):
        node_id = str(node.get("id") or "")
        if not node_id:
            continue
        order.append(node_id)
        by_id[node_id] = node
        parents[node_id] = str((parent or {}).get("id") or "") or None
    return graph, order, parents, by_id


def ledger_paths(kind):
    return sorted(LEDGER_DIR.glob(f"{kind}-*.jsonl"))


def read_ledger(kind) -> dict[str, dict]:
    """Every agent's file, merged. The LATEST record wins — by nominatedAt,
    not by file name — which is what makes a re-nomination after a failed
    fetch work. The first version let the alphabetically last file win:
    source-brute1.jsonl sorted before source-pass1.jsonl, so 371 live-fetched
    records were shadowed by the blind declines they were written to replace,
    and promote queued one page of the 160."""
    records: dict[str, dict] = {}
    stamps: dict[str, tuple[str, int]] = {}
    for order, path in enumerate(ledger_paths(kind)):
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("id"):
                node_id = str(record["id"])
                stamp = (str(record.get("nominatedAt") or ""), order)
                if node_id not in stamps or stamp >= stamps[node_id]:
                    stamps[node_id] = stamp
                    records[node_id] = record
    return records


def read_ledger_history(kind) -> dict[str, list[dict]]:
    """Every record of every node, oldest first (by nominatedAt, then file order).

    `read_ledger` keeps only the latest record per node, which is right for
    what a node's nomination IS; a correction needs the earlier ones too, to
    know where a URL may still sit because of what an agent once said."""
    stamped: dict[str, list[tuple[tuple[str, int, int], dict]]] = {}
    for order, path in enumerate(ledger_paths(kind)):
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("id"):
                stamped.setdefault(str(record["id"]), []).append(
                    ((str(record.get("nominatedAt") or ""), order, line_no), record))
    return {node_id: [r for _, r in sorted(items, key=lambda x: x[0])] for node_id, items in stamped.items()}


def is_organisation(node) -> bool:
    type_text = str(node.get("type") or "").casefold()
    return not node.get("synthetic") and not any(
        word in type_text for word in ("position", "role", "caucus", "office holder")
    )


def urls_tried_for(evidence: dict, node_id: str) -> set[str]:
    """The URLs the verifier has read or failed on for THIS node."""
    record = evidence.get(node_id) or {}
    out: set[str] = set()
    for source in record.get("sources") or []:
        if url := str(source.get("url") or ""):
            out.add(url)
    for failure in record.get("failures") or []:
        if url := str(failure.get("url") or ""):
            out.add(url)
    return out


def urls_already_tried(evidence: dict) -> dict[str, str]:
    """Every URL the verifier has already read or failed on, and what happened.

    Re-nominating a URL that 404ed last week wastes the one thing this whole
    exercise is short of, so the harness refuses it and the dossier shows why.
    """
    tried: dict[str, str] = {}
    for record in evidence.values():
        for source in record.get("sources") or []:
            if url := str(source.get("url") or ""):
                tried[url] = "read and the name was found"
        for failure in record.get("failures") or []:
            if url := str(failure.get("url") or ""):
                tried.setdefault(url, str(failure.get("reason") or "failed"))
        placement = record.get("placement") if isinstance(record.get("placement"), dict) else {}
        for url in placement.get("urlsRead") or []:
            tried.setdefault(str(url), "read")
    return tried


# --------------------------------------------------------------------------
# next


def cmd_next(args):
    _, order, parents, by_id = load_graph()
    evidence = load_json(EVIDENCE_DIR / "evidence.json").get("nodes") or {}
    directory = load_json(EVIDENCE_DIR / "directory_evidence.json").get("nodes") or {}
    sites = {k: v for k, v in load_json(SITES).items() if not k.startswith("_")}
    tried = urls_already_tried(evidence)
    done = set(read_ledger(args.kind))

    pending = []
    for node_id in order:
        node = by_id[node_id]
        if node_id in done:
            continue
        if args.kind == "source":
            # Positions and accounting lines have no page of their own, and
            # asking 4,382 times produces 4,382 identical refusals.
            if not is_organisation(node):
                continue
            if node_id in sites and not args.include_covered:
                continue
        pending.append(node_id)

    if args.shard:
        index, total = (int(part) for part in args.shard.split("/"))
        if not 1 <= index <= total:
            raise SystemExit(f"--shard {args.shard} is out of range")
        pending = [node_id for position, node_id in enumerate(pending) if position % total == index - 1]

    batch = pending[: args.count]
    nodes = []
    for node_id in batch:
        node = by_id[node_id]
        chain, current, seen = [], parents.get(node_id), set()
        while current and current not in seen:
            seen.add(current)
            if parent := by_id.get(current):
                chain.append({"id": current, "name": parent.get("name"),
                              "candidatePages": sites.get(current) or []})
            current = parents.get(current)
        entry = {
            "id": node_id,
            "name": node.get("name"),
            "type": node.get("type"),
            "description": node.get("desc"),
            "ancestors": chain,
            "existingCandidatePages": sites.get(node_id) or [],
            "urlsAlreadyTried": {u: why for u, why in tried.items() if u in (sites.get(node_id) or [])},
            "directoryListing": (directory.get(node_id) or {}).get("listedUrl")
            or (directory.get(node_id) or {}).get("url"),
            "verificationState": {
                key: node.get(key) for key in
                ("sourceUrls", "sourceTypes", "verificationMethod", "verificationFailure", "placementCheckable")
                if node.get(key) not in (None, [], "")
            },
        }
        if args.kind == "cost":
            entry["cost"] = {key: node.get(key) for key in
                             ("cost_status", "resolved_total_amount", "treasury_row_name", "cost_basis")}
            entry["positionListing"] = node.get("positionListing")
        nodes.append(entry)

    print(json.dumps({
        "kind": args.kind, "run": args.run, "shard": args.shard, "generated": now(),
        "remaining_in_shard_after_this_batch": max(len(pending) - len(batch), 0),
        "nodes": nodes,
    }, indent=1, ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------
# record


class Rejected(Exception):
    pass


def validate_url(url: str) -> None:
    if not url.startswith("https://"):
        raise Rejected(f"a nominated page must be https: {url!r}")
    host = urlparse(url).netloc.lower()
    if not host:
        raise Rejected(f"a nominated page has no host: {url!r}")
    if not (host.endswith(".gov") or host.endswith(".mil")):
        raise Rejected(
            f"the verifier only fetches .gov and .mil hosts, so {host} would be refused: {url!r}. "
            "If that is genuinely the unit's home, say noCandidate with reason not_on_a_gov_host."
        )
    if any(host == dataset or host.endswith("." + dataset) for dataset in DATASET_HOSTS):
        raise Rejected(f"{host} is a data service, not any unit's own page: {url!r}")
    if re.search(r"\s", url):
        raise Rejected(f"a nominated page contains whitespace: {url!r}")


def validate_probe(node_id, reason, probe):
    """A decline that names a page must carry the reading that page gave.

    `no_public_page_known` says "I could not name a page", which needs no
    evidence beyond the agent's honesty. `host_refuses_crawler` and
    `page_read_does_not_name_it` say something about a URL somebody fetched,
    and a claim about a fetch that carries no fetch is exactly the shape of
    finding the audit harness rejects everywhere else.
    """
    if not isinstance(probe, dict):
        raise Rejected(
            f"{node_id}: reason {reason!r} asserts something about a page, so it needs a probe block "
            '{"url": ..., "verdict": ...} from scripts/probe_candidate_pages.py'
        )
    validate_url(str(probe.get("url") or ""))
    if probe.get("verdict") not in PROBE_VERDICTS:
        raise Rejected(f"{node_id}: probe verdict {probe.get('verdict')!r} is not one of {PROBE_VERDICTS}")
    if reason == "host_refuses_crawler" and probe["verdict"] not in ("refused", "fetch_failed"):
        raise Rejected(
            f"{node_id}: {reason!r} needs a probe whose verdict is 'refused' or 'fetch_failed'; "
            f"this one says {probe['verdict']!r}, which means the page WAS read"
        )
    if reason == "page_read_does_not_name_it" and probe["verdict"] not in (
        "read_not_labelled", "read_labelled_in_navigation"
    ):
        raise Rejected(
            f"{node_id}: {reason!r} claims the page was read; a probe verdict of {probe['verdict']!r} "
            "says it was not"
        )
    if not str(probe.get("detail") or "").strip():
        raise Rejected(f"{node_id}: a probe needs a detail saying what the reading actually was")


def validate_source(record, node, sites, tried, tried_for_node=None, earlier_records=None):
    node_id = record["id"]
    if not is_organisation(node):
        # Still the right refusal, and since 2026-09-15 no longer a dead end:
        # a post has no page of its own, but it IS checked against its
        # organisation's page, so nominating a page for the organisation
        # above it reaches every post beneath it in the same fetch.
        raise Rejected(
            f"{node_id} is a {node.get('type')!r}; pages are nominated for organisations only. "
            "A post is checked against its organisation's page — nominate one for its parent instead."
        )
    nominations = record.get("nominations") or []
    if record.get("noCandidate"):
        if nominations:
            raise Rejected(f"{node_id}: noCandidate is set but nominations were given")
        if record.get("reason") not in NO_CANDIDATE_REASONS:
            raise Rejected(f"{node_id}: reason {record.get('reason')!r} is not one of {NO_CANDIDATE_REASONS}")
        if record.get("reason") in REASONS_REQUIRING_A_PROBE:
            validate_probe(node_id, record.get("reason"), record.get("probe"))
        return
    if not nominations:
        raise Rejected(f"{node_id}: no nominations and noCandidate is not set")
    seen = set()
    existing = set(sites.get(node_id) or [])
    # What this node's ledger records, taken oldest to newest, last said about each URL. The
    # same URL re-nominated under a DIFFERENT role is a correction (the agent
    # that filed it was wrong about what the page is), accepted whichever way
    # it goes; the same URL under the same role is a repeat, refused as ever.
    said = {}
    for earlier_record in (earlier_records or []):
        for earlier in (earlier_record.get("nominations") or []):
            if isinstance(earlier, dict) and earlier.get("url"):
                said[str(earlier["url"])] = earlier.get("role")
    for nomination in nominations:
        if not isinstance(nomination, dict):
            raise Rejected(f"{node_id}: a nomination is not an object")
        url = str(nomination.get("url") or "")
        validate_url(url)
        if url in seen:
            raise Rejected(f"{node_id}: {url} nominated twice")
        seen.add(url)
        correction = url in said and said[url] != nomination.get("role")
        if url in existing and nomination.get("role") == "own_site" and not correction:
            raise Rejected(f"{node_id}: {url} is already a candidate for this node")
        # A URL already queued under this node's OWN key, re-nominated under a
        # role that files it elsewhere, is a REFILING -- the one input
        # `promote --refile-misplaced` acts on -- and not a wasted fetch. The
        # 2026-09-20 adversarial pass found 35 subcommittees carrying their
        # committee's index page as their own, published as verified on it.
        if nomination.get("role") == "own_site" and url in tried and url in (tried_for_node or ()) and not correction:
            # Only a page already read FOR THIS NODE is a wasted nomination. The
            # first version refused any URL the verifier had ever fetched, so
            # senate.gov — read once to confirm the Senate — could never be
            # nominated as the page that labels the Secretary of the Senate,
            # which it does: a parent's page is exactly the page that lists
            # many children, and the brute-force pass lost three such
            # nominations to it.
            raise Rejected(
                f"{node_id}: {url} has already been fetched for this node — {tried[url]}. "
                "Nominate a different page rather than the one that failed."
            )
        if nomination.get("role") not in SOURCE_ROLES:
            raise Rejected(f"{node_id}: role {nomination.get('role')!r} is not one of {SOURCE_ROLES}")
        if nomination.get("confidence") not in CONFIDENCES:
            raise Rejected(f"{node_id}: confidence {nomination.get('confidence')!r} is not one of {CONFIDENCES}")
        if not str(nomination.get("basis") or "").strip():
            raise Rejected(f"{node_id}: a nomination has no basis")


def validate_cost(record, node):
    node_id = record["id"]
    if record.get("noCandidate"):
        if record.get("identifiers"):
            raise Rejected(f"{node_id}: noCandidate is set but identifiers were given")
        if not str(record.get("reason") or "").strip():
            raise Rejected(f"{node_id}: noCandidate needs a reason")
        return
    identifiers = record.get("identifiers") or []
    if not identifiers:
        raise Rejected(f"{node_id}: no identifiers and noCandidate is not set")
    if record.get("metric") not in COST_METRICS:
        raise Rejected(f"{node_id}: metric {record.get('metric')!r} is not one of {COST_METRICS}")
    # The same node-kind rule the release gate and the evidence validator both
    # apply. It was missing here before the vocabulary was widened and the
    # widening made it reachable in more ways: a rate of pay is a fact about a
    # post, an organisation's money is not, and a headcount is not a cost at
    # all. A nomination is only a proposal, but proposing to look up a
    # department's "rate of basic pay" wastes the fetch it earns.
    node_is_org = may_carry_a_measured_cost(node)
    metric = record["metric"]
    if metric in FINANCIAL_POSITION_ONLY_BASES and node_is_org:
        raise Rejected(f"{node_id}: {metric!r} is one post's pay and cannot be nominated for an organisation")
    if metric not in FINANCIAL_POSITION_ONLY_BASES and not node_is_org:
        raise Rejected(f"{node_id}: {metric!r} is an organisation's measure and cannot be nominated for a {node.get('type')!r}")
    if metric in FINANCIAL_NON_MONETARY_BASES:
        raise Rejected(
            f"{node_id}: {metric!r} is a headcount, not a cost. It is a valid financial-evidence "
            "basis but not something to nominate as a node's cost identifier."
        )
    for identifier in identifiers:
        if not isinstance(identifier, dict):
            raise Rejected(f"{node_id}: an identifier is not an object")
        if identifier.get("system") not in COST_SYSTEMS:
            raise Rejected(f"{node_id}: system {identifier.get('system')!r} is not one of {COST_SYSTEMS}")
        if not str(identifier.get("key") or "").strip():
            raise Rejected(f"{node_id}: an identifier has no key")
        if not str(identifier.get("basis") or "").strip():
            raise Rejected(f"{node_id}: an identifier has no basis")
        if identifier.get("confidence") not in CONFIDENCES:
            raise Rejected(f"{node_id}: confidence {identifier.get('confidence')!r} is not one of {CONFIDENCES}")


def cmd_record(args):
    _, _, _, by_id = load_graph()
    evidence = load_json(EVIDENCE_DIR / "evidence.json").get("nodes") or {}
    sites = {k: v for k, v in load_json(SITES).items() if not k.startswith("_")}
    tried = urls_already_tried(evidence)
    history_records = read_ledger_history(args.kind) if args.kind == "source" else {}
    payload = load_json(Path(args.file))
    records = payload.get("records") if isinstance(payload, dict) else payload
    if not isinstance(records, list) or not records:
        raise SystemExit(f"{args.file} carries no records list")

    validated, problems = [], []
    for raw in records:
        record = dict(raw)
        try:
            node_id = str(record.get("id") or "")
            if node_id not in by_id:
                raise Rejected(f"{node_id!r} is not a node in the published graph")
            if args.kind == "source":
                validate_source(record, by_id[node_id], sites, tried, urls_tried_for(evidence, node_id), history_records.get(node_id))
            else:
                validate_cost(record, by_id[node_id])
            record["kind"] = args.kind
            record["run"] = args.run
            record["nominatedAt"] = record.get("nominatedAt") or now()
            validated.append(record)
        except Rejected as error:
            problems.append(str(error))

    if problems:
        print(f"REJECTED: {len(problems)} of {len(records)} records failed. Nothing was written.\n")
        for line in problems[:40]:
            print(f"  - {line}")
        if len(problems) > 40:
            print(f"  … and {len(problems) - 40} more")
        return 1

    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    # One file per agent run: N agents in parallel never touch the same file,
    # and two branches of this repository merge without a conflict.
    path = LEDGER_DIR / f"{args.kind}-{re.sub(r'[^A-Za-z0-9_.-]', '-', args.run)}.jsonl"
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        for record in validated:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"recorded {len(validated)} nodes -> {path.relative_to(PROJECT_ROOT)}")
    print(f"{args.kind} ledger now holds {len(read_ledger(args.kind)):,} nodes across {len(ledger_paths(args.kind))} agent file(s)")
    return 0


# --------------------------------------------------------------------------
# promote / status / report


def filing_id_for_role(node_id, role, parents):
    """Which node's queue entry a nominated URL belongs in.

    This is the whole of the fix made on 2026-09-18, and why it was needed is
    worth keeping. `official_sites.json` is keyed by node, and
    `evidence.candidate_urls` returns `distance == 0` for any URL under a
    node's OWN key, which `verify_node` turns into
    `name_labelled_on_own_official_page`. The role was written to
    `official_sites_provenance.json` and then never read again — so a URL
    nominated as `parent_listing`, meaning the parent's index page, published
    the claim that it was the unit's own page.

    Not hypothetical: 20 confirmations were live on the site under it, among
    them nine Department of Energy national laboratories each citing
    `energy.gov/national-laboratories` as *its own* official page.

    - `own_site` files under the node. The claim is then true.
    - `parent_listing` files under the node's PARENT, so the verifier finds it
      one level up, `is_own_page` is False, and it publishes
      `name_labelled_on_parent_official_page` — "the parent's official page
      lists it", which is exactly what the runbook has always said this role
      means.
    - `official_list` files nowhere. A government directory is neither the
      unit's page nor its parent's, and both available methods would
      misdescribe it. Structured directories have their own modules here (the
      Federal Register's, the Senate's, the House Clerk's), which is where
      such a source belongs; promoting one into the page queue would buy a
      confirmation by mislabelling it.
    """
    if role == "own_site":
        return node_id, None
    if role == "parent_listing":
        parent = parents.get(node_id)
        if not parent:
            return None, "parent_listing_but_the_node_has_no_parent"
        return parent, None
    if role == "official_list":
        return None, "official_list_has_no_truthful_verifier_method"
    return None, "unknown_role_{!r}".format(role)


def refile_misplaced(sites, records, parents, by_id, provenance=None):
    """Repair a queue written before `filing_id_for_role` existed.

    Only touches a URL the ledger says was nominated for THIS node under a
    role that does not file it here. A seeded or hand-added URL with no ledger
    nomination is left exactly where it is, because nothing here knows what it
    was meant to be.
    """
    moved, dropped = [], []
    for node_id, record in sorted(records.items()):
        if record.get("noCandidate") or node_id not in by_id:
            continue
        for nomination in record.get("nominations") or []:
            url = str(nomination.get("url") or "")
            role = nomination.get("role")
            if role == "own_site" or not url:
                continue
            here = list(sites.get(node_id) or [])
            if url not in here:
                continue
            here.remove(url)
            if here:
                sites[node_id] = here
            else:
                sites.pop(node_id, None)
            destination, why = filing_id_for_role(node_id, role, parents)
            # The provenance file is keyed by the same id as the queue, and a
            # committed test asserts the two agree — so a URL that moves takes
            # its provenance record with it, and a URL that is dropped takes
            # its record out. Leaving it behind would point a reader at a node
            # whose queue no longer holds the URL the record describes.
            record_here = (provenance or {}).get(node_id)
            if isinstance(record_here, dict) and record_here.get("url") == url:
                (provenance or {}).pop(node_id, None)
                if destination is not None:
                    provenance[destination] = dict(record_here, nominatedFor=node_id)
            if destination is None:
                dropped.append((node_id, url, role, why))
                continue
            there = list(sites.get(destination) or [])
            if url not in there:
                there.append(url)
                sites[destination] = there
            moved.append((node_id, url, role, destination))
    return moved, dropped


def refile_superseded(sites, history, parents, by_id, provenance=None):
    """Move a URL the LATEST record of a node files elsewhere than an earlier one did.

    For each (node, URL) the latest ledger record's role decides the one key
    the URL belongs under. If the URL sits under another key only because an
    EARLIER record of the same node's role files it there, it moves (its
    provenance record with it) or, where the latest role files nowhere, is
    dropped. Never moved: a URL whose latest record does not mention it, a URL
    some OTHER node's latest record still files under that key, a URL whose
    provenance record is tied to another node, or one no record of the node
    ever nominated (seeded). Idempotent. Returns (moved, dropped), each entry a
    dict naming the url, both keys, the node, and both records' roles and dates.
    """
    provenance = provenance if provenance is not None else {}
    latest_of = {n: recs[-1] for n, recs in history.items() if recs}
    filed_by_latest = {}
    for node_id, record in latest_of.items():
        if record.get("noCandidate") or node_id not in by_id:
            continue
        for nomination in record.get("nominations") or []:
            key, _ = filing_id_for_role(node_id, nomination.get("role"), parents)
            if key is not None and nomination.get("url"):
                filed_by_latest.setdefault((key, str(nomination["url"])), set()).add(node_id)
    moved, dropped = [], []
    for node_id in sorted(history):
        records = history[node_id]
        latest = records[-1] if records else None
        if not latest or latest.get("noCandidate") or node_id not in by_id:
            continue
        latest_said = {str(n.get("url")): n for n in latest.get("nominations") or [] if n.get("url")}
        done = set()
        for earlier in records[:-1]:
            if earlier.get("noCandidate"):
                continue
            for old in earlier.get("nominations") or []:
                url = str(old.get("url") or "")
                new = latest_said.get(url)
                if not url or new is None:
                    continue
                old_key, _ = filing_id_for_role(node_id, old.get("role"), parents)
                new_key, why = filing_id_for_role(node_id, new.get("role"), parents)
                if old_key is None or old_key == new_key or (old_key, url) in done:
                    continue
                if url not in (sites.get(old_key) or []):
                    continue
                if filed_by_latest.get((old_key, url), set()) - {node_id}:
                    continue
                record_here = provenance.get(old_key)
                if (isinstance(record_here, dict) and record_here.get("url") == url
                        and record_here.get("nominatedFor", node_id) != node_id):
                    continue
                done.add((old_key, url))
                here = [u for u in sites[old_key] if u != url]
                if here:
                    sites[old_key] = here
                else:
                    sites.pop(old_key, None)
                tied = isinstance(record_here, dict) and record_here.get("url") == url
                if tied:
                    provenance.pop(old_key, None)
                detail = {
                    "url": url, "from": old_key, "to": new_key, "node": node_id,
                    "earlierRole": old.get("role"), "earlierDate": str(earlier.get("nominatedAt") or ""),
                    "latestRole": new.get("role"), "latestDate": str(latest.get("nominatedAt") or ""),
                    "why": why,
                }
                if new_key is None:
                    dropped.append(detail)
                    continue
                there = list(sites.get(new_key) or [])
                if url not in there:
                    there.append(url)
                    sites[new_key] = there
                # One provenance record per key: write the destination's only where it holds
                # none, or holds this same URL's. A record for a different URL still queued
                # there is not this move's to overwrite.
                held = provenance.get(new_key)
                if held is None or (isinstance(held, dict) and held.get("url") == url
                                    and held.get("nominatedFor", node_id) == node_id):
                    provenance[new_key] = {
                        "url": url, "source": "agent_nomination", "role": new.get("role"), "nominatedFor": node_id,
                        "basis": new.get("basis"), "confidence": new.get("confidence"),
                        "run": latest.get("run"), "nominatedAt": latest.get("nominatedAt"),
                        "note": "A candidate page to fetch. Not evidence: the verifier decides by reading it.",
                    }
                moved.append(detail)
    return moved, dropped


def cmd_promote(args):
    """Move accepted page nominations into the verifier's fetch queue.

    The queue is a list of things to check. Promoting a URL asserts nothing
    about the unit — only that the verifier should read that page and see.
    Which key it is filed under, though, decides what the verifier will
    CLAIM about it: see `filing_id_for_role`.
    """
    if args.kind != "source":
        raise SystemExit("promote applies to page nominations only")
    _, _, parents, by_id = load_graph()
    sites = load_json(SITES)
    provenance = load_json(PROVENANCE)
    records = read_ledger("source")
    added, skipped, refused = [], [], []
    if args.refile_misplaced:
        moved, dropped = refile_misplaced(sites, records, parents, by_id, provenance)
        for node_id, url, role, destination in moved:
            print("  REFILED  {:15s} {}\n             from {}  ->  {}".format(role, url[:62], node_id, destination))
        for node_id, url, role, why in dropped:
            print("  DROPPED  {:15s} {}\n             from {}  ({})".format(role, url[:62], node_id, why))
        print("  refiled {}, dropped {}: each sat under a key that made the verifier "
              "call it the node's own page\n".format(len(moved), len(dropped)))
        moved2, dropped2 = refile_superseded(sites, read_ledger_history("source"), parents, by_id, provenance)
        for d in moved2 + dropped2:
            print("  {}: {}: from {} (earlier record: {}, {}, {}) to {} (latest record: {}, {})".format(
                "REFILED" if d["to"] else "DROPPED", d["url"], d["from"], d["node"], d["earlierRole"],
                d["earlierDate"][:10], d["to"] or "nowhere", d["latestRole"], d["latestDate"][:10]))
        print("  corrected by a later record: refiled {}, dropped {}\n".format(len(moved2), len(dropped2)))
    for node_id, record in sorted(records.items()):
        if record.get("noCandidate") or node_id not in by_id:
            continue
        for nomination in record.get("nominations") or []:
            url = str(nomination.get("url") or "")
            role = nomination.get("role")
            if args.only_role and role != args.only_role:
                continue
            filing_id, why = filing_id_for_role(node_id, role, parents)
            if filing_id is None:
                refused.append((node_id, url, role, why))
                continue
            existing = list(sites.get(filing_id) or [])
            if not url or url in existing:
                skipped.append(url)
                continue
            existing.append(url)
            sites[filing_id] = existing
            added.append((node_id, url, role))
            provenance.setdefault(filing_id, {})
            provenance[filing_id] = {
                "url": url,
                "source": "agent_nomination",
                "role": role,
                # Which node it was nominated FOR, which is no longer the same
                # as the key it is filed under whenever the role is not own_site.
                "nominatedFor": node_id,
                "basis": nomination.get("basis"),
                "confidence": nomination.get("confidence"),
                "run": record.get("run"),
                "nominatedAt": record.get("nominatedAt"),
                "note": "A candidate page to fetch. Not evidence: the verifier decides by reading it.",
            }

    if refused:
        print(f"  refused {len(refused)} nomination(s) that no verifier method could describe truthfully:")
        for node_id, url, role, why in refused[: args.limit]:
            print(f"    {node_id} <- {url}  [{role}: {why}]")
        if len(refused) > args.limit:
            print(f"    … and {len(refused) - args.limit} more")
        print()
    print(f"  would add {len(added)} candidate page(s) across {len({n for n, _, _ in added})} node(s)")
    for node_id, url, role in added[: args.limit]:
        print(f"    {node_id} <- {url}  [{role}]")
    if len(added) > args.limit:
        print(f"    … and {len(added) - args.limit} more")
    if args.dry_run:
        print("\n  --dry-run: nothing written")
        return 0
    SITES.write_bytes((json.dumps(sites, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))
    PROVENANCE.write_bytes((json.dumps(provenance, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))
    print(f"\n  wrote {SITES.relative_to(PROJECT_ROOT)} and {PROVENANCE.relative_to(PROJECT_ROOT)}")
    print("  next: python scripts/verify_base_graph.py   (needs the .gov hosts reachable)")
    return 0


def cmd_status(args):
    _, order, _, by_id = load_graph()
    sites = {k: v for k, v in load_json(SITES).items() if not k.startswith("_")}
    done = read_ledger(args.kind)
    if args.kind == "source":
        eligible = [i for i in order if is_organisation(by_id[i])]
        without = [i for i in eligible if i not in sites]
        print(f"  organisations           : {len(eligible):,}")
        print(f"  already have a page     : {len(eligible) - len(without):,}")
        print(f"  need one nominated      : {len(without):,}")
    else:
        eligible = order
        print(f"  nodes                   : {len(eligible):,}")
    print(f"  nominated so far        : {len(done):,}")
    print(f"  agent files             : {len(ledger_paths(args.kind))}")
    return 0


def cmd_report(args):
    done = read_ledger(args.kind)
    if not done:
        print("nothing nominated yet")
        return 0
    if args.kind == "source":
        roles, confidences, hosts = Counter(), Counter(), Counter()
        no_candidate = Counter()
        pages = 0
        for record in done.values():
            if record.get("noCandidate"):
                no_candidate[record.get("reason")] += 1
                continue
            for nomination in record.get("nominations") or []:
                pages += 1
                roles[nomination.get("role")] += 1
                confidences[nomination.get("confidence")] += 1
                hosts[urlparse(str(nomination.get("url") or "")).netloc.lower()] += 1
        print(f"  nodes nominated     : {len(done):,}")
        print(f"  candidate pages     : {pages:,}")
        print(f"    by role           : {dict(roles.most_common())}")
        print(f"    by confidence     : {dict(confidences.most_common())}")
        print(f"  no candidate        : {sum(no_candidate.values()):,} {dict(no_candidate.most_common())}")
        print(f"  distinct hosts      : {len(hosts):,}")
    else:
        metrics, systems = Counter(), Counter()
        no_candidate = 0
        for record in done.values():
            if record.get("noCandidate"):
                no_candidate += 1
                continue
            metrics[record.get("metric")] += 1
            for identifier in record.get("identifiers") or []:
                systems[identifier.get("system")] += 1
        print(f"  nodes nominated     : {len(done):,}")
        print(f"    by metric         : {dict(metrics.most_common())}")
        print(f"    by system         : {dict(systems.most_common())}")
        print(f"  no candidate        : {no_candidate:,}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    # Accepted before or after the subcommand. An agent will type it both
    # ways, and a usage error is a batch of work not done.
    parser.add_argument("--kind", choices=KINDS, default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    def add_kind(subparser):
        subparser.add_argument("--kind", choices=KINDS, default=None, dest="sub_kind")
        return subparser

    p = add_kind(sub.add_parser("next", help="emit the next batch of nodes needing a nomination"))
    p.add_argument("--count", type=int, default=25)
    p.add_argument("--shard", help="k/N — take every Nth node, so N agents can run without colliding")
    p.add_argument("--include-covered", action="store_true", help="include nodes that already have a candidate page")
    p.add_argument("--run", default=f"run-{datetime.now(timezone.utc):%Y%m%d}")
    p.set_defaults(func=cmd_next)

    p = add_kind(sub.add_parser("record", help="validate nominations and append them to this run's ledger"))
    p.add_argument("--file", required=True)
    p.add_argument("--run", required=True, help="this agent's name; becomes its own ledger file")
    p.set_defaults(func=cmd_record)

    p = add_kind(sub.add_parser("promote", help="move accepted page nominations into the verifier's fetch queue"))
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--only-role", choices=SOURCE_ROLES)
    p.add_argument("--refile-misplaced", action="store_true",
                   help="first move any already-queued URL whose role does not file it where it sits "
                        "(see filing_id_for_role); repairs a queue written before 2026-09-18")
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(func=cmd_promote)

    p = add_kind(sub.add_parser("status", help="how much is nominated"))
    p.set_defaults(func=cmd_status)

    p = add_kind(sub.add_parser("report", help="what has been nominated"))
    p.set_defaults(func=cmd_report)

    args = parser.parse_args(argv)
    args.kind = getattr(args, "sub_kind", None) or args.kind or "source"
    return args.func(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:
        try:
            sys.stdout.close()
        finally:
            sys.exit(0)
    except KeyboardInterrupt:
        sys.exit(130)
