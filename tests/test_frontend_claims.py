"""Claims the 3D page and the Directory must not make, pinned from the source.

Static contracts over js/, css/ and index.html, read against the published
viewer graph where a claim depends on what the data holds. Two checks run a
small function of js/ui.js under node when node is installed.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
INDEX = (ROOT / "index.html").read_text(encoding="utf-8")
UI = (ROOT / "js" / "ui.js").read_text(encoding="utf-8")
GRAPH_JS = (ROOT / "js" / "graph.js").read_text(encoding="utf-8")
ATLAS = (ROOT / "js" / "atlas.js").read_text(encoding="utf-8")
VIEWER = json.loads((ROOT / "output" / "graph.min.json").read_text(encoding="utf-8"))


def _walk(node):
    yield node
    for child in node.get("children") or []:
        yield from _walk(child)


NODES = list(_walk(VIEWER))


def _function(source: str, name: str) -> str:
    """The text of a top-level or nested `function name(...) {...}`."""
    start = source.index(f"function {name}(")
    depth = 0
    for index in range(source.index("{", start), len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError(f"unterminated function {name}")


def _run_node(script: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout


# 1. Units and posts beneath a replaced unit are not shown as current.


def test_the_published_graph_has_something_beneath_a_replaced_unit():
    # Otherwise every check below would pass about nothing.
    replaced = [n for n in NODES if n.get("lifecycle") == "superseded"]
    assert replaced
    assert any(n.get("children") for n in replaced)


def test_what_sits_beneath_a_replaced_unit_is_hidden_with_it_and_labelled():
    # The mark is handed down from a replaced unit to everything filed under it.
    assert 'const isReplaced = String(node.lifecycle || "") === "superseded";' in GRAPH_JS
    assert "isReplaced ? node : replacedAbove" in GRAPH_JS
    hidden = _function(GRAPH_JS, "isHiddenAsReplaced")
    assert "!state.showSupersededNodes" in hidden and "__replacedAbove" in hidden
    shown = _function(GRAPH_JS, "shouldDisplayNodeByVerification")
    assert re.search(r"if \(isHiddenAsReplaced\(data\)\) \{\s*return false;", shown)
    # Search, the panel's list and the panel itself all follow.
    assert "if (entry.item.replaced && !showReplaced) continue;" in UI
    listed = _function(UI, "listedChildren")
    assert '"beneath a replaced unit" : "replaced"' in listed and "${why}, hidden)" in listed
    assert "dom.toggleSuperseded?.checked ? children : children.filter" in listed
    assert "BENEATH A REPLACED UNIT — this is filed under" in UI
    assert "Whether this continues elsewhere is not recorded here" in UI


def test_a_replaced_badge_in_the_picture_says_so():
    mark = _function(GRAPH_JS, "replacedMark")
    assert '"replaced · "' in mark and '"under a replaced unit · "' in mark
    subtitle = _function(GRAPH_JS, "broodSubtitle")
    assert "const mark = replacedMark(data);" in subtitle and "return mark + verdict.text;" in subtitle
    assert "`${replacedMark(nodeObj.data)}selected`" in GRAPH_JS


def test_counts_leave_out_what_is_hidden():
    for name in ("shownChildCount", "shownDescendantCount"):
        assert name in GRAPH_JS
    caption = _function(GRAPH_JS, "wholeCaption")
    assert "isHiddenAsReplaced(child)" in caption
    assert "hidden with replaced units" in caption


# 2. No WebGL: the Directory still opens, and the connection is not blamed.


def test_without_webgl_the_directory_opens_and_says_why():
    body = _function(UI, "initGraphApp")
    assert body.index("if (!hasWebGL())") < body.index("createGovernmentGraph(")
    fallback = _function(UI, "showDirectoryOnly")
    assert '.view-switch[data-view="atlas"]' in fallback
    message = re.search(r'const NO_WEBGL_MESSAGE =\s*"([^"]+)"', UI).group(1)
    assert "WebGL" in message and "Directory" in message
    assert "connection" not in message.lower()


# 3. A malformed #node= link never stops the page.


@pytest.mark.parametrize("source", [UI, ATLAS], ids=["ui", "atlas"])
def test_every_hash_decode_is_guarded(source):
    positions = [m.start() for m in re.finditer(r"decodeURIComponent\(", source)]
    assert positions
    for position in positions:
        assert re.search(r"try \{\s*(?:return |id = )?$", source[max(0, position - 60) : position])


def test_a_mangled_hash_is_handed_on_rather_than_thrown():
    function = _function(UI, "getNodeIdFromHash")
    script = (
        "const window = { location: { hash: '' } };\n"
        f"{function}\n"
        "const out = [];\n"
        "for (const hash of ['#node=%', '#node=exec-%E0%A4', '#node=a%20b', '#other']) {\n"
        "  window.location.hash = hash; out.push(getNodeIdFromHash());\n"
        "}\n"
        "console.log(JSON.stringify(out));\n"
    )
    assert json.loads(_run_node(script)) == ["%", "exec-%E0%A4", "a b", None]


# 4. The root's verification box is filled on first load.


def test_the_first_panel_is_rendered_after_the_saved_view_is_restored():
    body = _function(UI, "initGraphApp")
    restored = body.index("restorePersistedState")
    assert body.index('"renderInfoPanel", renderInfoPanel, state.graph.getSelectedNode()', restored) > restored


# 5. The scoring breakdown is printed only where it reproduces the score.


def test_the_printed_arithmetic_reproduces_the_printed_score():
    function = _function(UI, "confidenceLine")
    cases = [
        ({"sourceTypes": ["official_site"]}, 0.7, 1),
        ({"sourceTypes": ["official_site"]}, 0.8, 2),
        ({"sourceTypes": []}, 0.4, 1),
        # Held down by a cap (an alias-only match): no breakdown.
        ({"sourceTypes": ["official_site"]}, 0.4, 2),
        # A discovery-style score on no document.
        ({"sourceTypes": []}, 0.61, 0),
        # Nothing to break down.
        ({"sourceTypes": []}, 0.0, 0),
    ]
    script = (
        f"{function}\n"
        f"const cases = {json.dumps(cases)};\n"
        "console.log(JSON.stringify(cases.map(([d, c, n]) => confidenceLine(d, c, n))));\n"
    )
    lines = json.loads(_run_node(script))
    assert [("0.4 for the first" in line) for line in lines] == [True, True, True, False, False, False]
    assert lines[3] == "Verification: 40% — 2 official documents"


# 6. Choosing a card in the Directory keeps keyboard focus on it.


def test_a_chosen_card_gets_focus_back_after_the_redraw():
    assert 'const hadFocus = target.classList.contains("entity-card") && document.activeElement === target;' in ATLAS
    assert '.entity-card[data-node-id="${CSS.escape(node.id)}"]`)?.focus({ preventScroll: true })' in ATLAS


# 7. Space leaves fly mode; held keys are released when focus is lost.


def test_fly_mode_stops_on_space_and_lets_go_on_blur():
    assert "event.preventDefault();" in GRAPH_JS
    assert 'window.addEventListener("blur", releaseFlyKeys);' in GRAPH_JS
    assert '"visibilitychange"' in GRAPH_JS
    assert "stopFlyMovement();" in GRAPH_JS


# 8. A host is said to refuse the crawler only where that is what was recorded.


@pytest.mark.parametrize("source", [UI, ATLAS], ids=["ui", "atlas"])
def test_a_refusal_names_the_host_only_where_the_probe_was_refused(source):
    assert 'probe.verdict === "refused"' in source
    assert "could not be fetched" in source


# 9. A placement read from a list or an export is not called a page listing.


def _placement_methods():
    return {n["placementMethod"] for n in NODES if n.get("placementMethod")}


@pytest.mark.parametrize("source", [UI, ATLAS], ids=["ui", "atlas"])
def test_every_published_placement_method_has_its_own_words(source):
    table = re.search(r"const directoryPlacement = \{(.*?)\n\s*\}[;\[]", source, re.S).group(1)
    named = set(re.findall(r"^\s*(\w+):", table, re.M))
    # The parent's-page methods are the default sentence, and are the only
    # ones that may be.
    unnamed = {m for m in _placement_methods() if m not in named}
    assert all("official_page" in method for method in unnamed), unnamed
    assert "listed_under_organization_in_opm_current_plum_export" in named


# 10. A description label claims nothing about verification.


def test_description_labels_say_what_the_description_is_not_what_was_read():
    ui_labels = re.findall(r'"DESCRIPTION: ([^"]+)"', UI)
    table = re.search(r"const DESCRIPTION_SOURCE_TEXT = \{(.*?)\n\};", ATLAS, re.S).group(1)
    atlas_labels = re.findall(r':\s*"([^"]+)"', table)
    assert ui_labels and atlas_labels
    for label in ui_labels + atlas_labels:
        assert "nothing further" not in label.lower(), label


def test_every_published_description_source_is_labelled():
    kinds = {n["descriptionSource"] for n in NODES if n.get("descriptionSource")}
    for kind in kinds:
        assert f'=== "{kind}"' in UI, kind
        assert f"{kind}:" in ATLAS, kind


# 11. The summary line counts page and list placements apart.


def test_the_summary_does_not_call_a_list_placement_a_page_listing():
    described = _function(UI, "describeProvenance")
    assert "organisation placements evidenced" in described
    assert "by the parent's official page" in described
    assert "by an official government list" in described
    assert "evidenced by the parent's official page" not in described


# 12. A candidate is an unchecked scan result, with no scoring arithmetic.


def test_candidate_records_are_labelled_unreviewed_and_unchecked():
    warning = _function(UI, "candidateWarning")
    assert warning.count("Not checked:") == 2
    assert "private body" in warning and "may be incomplete" in warning.lower()
    assert "Unreviewed candidate record — type guessed" in UI
    verification = _function(UI, "renderVerificationPanel")
    assert re.search(r"data\.isCandidate\s*\?\s*candidateWarning\(data\.discoveryMethod\)", verification)
    # Search rows and the badges in the picture do not state the guessed type
    # as a kind of government office either.
    assert 'match.isCandidate ? `${match.type} (guessed)` : match.type' in _function(UI, "renderSearchResults")
    assert 'return "unreviewed candidate";' in _function(GRAPH_JS, "broodSubtitle")
    assert re.search(r'nodeObj\.data\.isCandidate\s*\?\s*"unreviewed candidate"', GRAPH_JS)


# 13. A sourced figure of another kind is labelled where sub-units are listed.


def test_every_sourced_kind_has_its_own_row_label():
    order = re.search(r"const SOURCED_FIGURE_STAND_IN_ORDER = \[(.*?)\n\];", UI, re.S).group(1)
    kinds = set(re.findall(r'(?:kind: |^\s*\[?)"(\w+)"', order, re.M))
    rows = re.search(r"const SOURCED_ROW_KINDS = \{(.*?)\n\};", UI, re.S).group(1)
    labelled = set(re.findall(r"^\s*(\w+):", rows, re.M))
    for kind in ("fileA", "combined", "omb", "audited", "disbursed"):
        assert kind in labelled
    assert kinds <= labelled, kinds - labelled
    assert 'figure.kind === "sourced"' in UI or "child-figure-kind" in UI


# 14. A unit under the Pay lens is drawn like a node with no figure.


def test_pay_lens_units_are_as_visible_as_money_lens_blanks():
    pay = re.search(r"const PAY_COLORS = \{(.*?)\};", GRAPH_JS, re.S).group(1)
    money = re.search(r"const MONEY_COLORS = \{(.*?)\};", GRAPH_JS, re.S).group(1)
    unit = re.search(r'unit:\s*"(#\w+)"', pay).group(1)
    assert unit == re.search(r'none:\s*"(#\w+)"', money).group(1)
    assert f'["Unit — no salary", "{unit}"]' in UI
    unpriced = re.search(r'unpriced:\s*"(#\w+)"', pay).group(1)
    assert f'["No pay figure — the badge says why", "{unpriced}"]' in UI


# 15. The Whole sphere can be zoomed out far enough for a narrow screen.


def test_the_whole_view_may_pull_back_as_far_as_it_must_to_fit():
    assert "state.wholeFitZoom = fitZoom;" in GRAPH_JS
    assert "Math.min(WHOLE_MIN_ZOOM, state.wholeFitZoom || WHOLE_MIN_ZOOM)" in GRAPH_JS


# 16. The top bar never reports more depth than the data has.


def test_the_reported_depth_is_capped_at_the_datas_depth():
    assert "Math.min(stats.maxVisibleDepth, stats.maxDataDepth)" in _function(UI, "updateStats")


# 17. A post with nothing "shown above" is not told something is.


def _atlas_placement(nodes):
    parts = [
        _function(ATLAS, name)
        for name in ("formatDate", "escapeHtml", "isHttpUrl", "hostnameOf", "link", "isPost", "isReceiptsLine", "describePlacement")
    ]
    script = "\n".join(parts) + f"\nconsole.log(JSON.stringify({json.dumps(nodes)}.map(describePlacement)));\n"
    return json.loads(_run_node(script))


def test_only_a_page_confirmed_post_is_told_its_reading_is_shown_above():
    page, manual, nothing = _atlas_placement(
        [
            {"type": "Position", "verificationMethod": "name_labelled_on_its_organisations_official_page"},
            {"type": "Position", "verificationMethod": "listed_in_its_organisations_us_government_manual_entry"},
            {"type": "Position"},
        ]
    )
    assert "that one reading is recorded as evidence the post exists" in page
    assert "page" not in manual and "the document that names it" in manual
    assert nothing == "No evidence recorded for where this post sits in the hierarchy"
    panel = _function(UI, "renderPlacementLine")
    assert 'isPosition && data.verificationMethod === "name_labelled_on_its_organisations_official_page"' in panel
    assert panel.count("recorded as evidence the post exists") == 1
    assert "no evidence recorded for where this post sits in the hierarchy" in panel


# 18. The Whole lens does not say it shows what it leaves out.


def test_the_whole_lens_says_what_it_leaves_out_and_when_a_caption_has_a_figure():
    assert "Every node this graph carries" not in UI
    assert "Whole lays every `" not in UI
    # The reading guide and the key under the lens buttons.
    assert UI.count("except units the government has replaced and what is filed beneath them") == 2
    assert "except units the government has replaced and what is filed beneath them (tick the box to include them)" in UI
    assert "replaced units left out unless ticked" in INDEX
    assert "how big each branch is" not in INDEX
    assert "captioned with its `\n      + `counts, and its measured figure where a record states one." in UI
    assert "carries its measured figure where a record states one" in UI


# 19. A generated Manual description claims the name, not the placement.


def test_the_manual_description_label_does_not_claim_the_graphs_placement():
    for source in (UI, ATLAS):
        assert "files it where the graph puts it" not in source
        assert "the government's own handbook, which names this unit — it records why" in source


# 20. The Evidence badge says what the record says.


def _evidence_verdicts(nodes):
    start = GRAPH_JS.index("  function documentKey(url) {")
    end = GRAPH_JS.index("  // Pay: the claim the panel heads")
    script = (
        "const isTreasuryLineData = (d) => Boolean(d?.synthetic);\n"
        + GRAPH_JS[start:end]
        + "\nconst nodes = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        + "console.log(JSON.stringify(nodes.map(evidenceVerdict)));\n"
    )
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    done = subprocess.run(
        [node, "-e", script], input=json.dumps(nodes), capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_a_badge_names_a_refusal_or_no_page_only_where_that_was_recorded():
    keys = (
        "sourceUrls", "sourceCount", "verificationStatus", "verificationMethod",
        "verificationUnread", "verificationNoDocument", "lastVerified", "synthetic",
    )
    nodes = [{key: n[key] for key in keys if key in n} for n in NODES]
    verdicts = _evidence_verdicts(nodes)
    other_unread = refused_blank = named_blank = 0
    for node, verdict in zip(nodes, verdicts):
        if verdict["key"] == "unread":
            kind = node["verificationUnread"]["kind"]
            assert (verdict["text"] == "host refuses the crawler") == (kind == "host_refuses_crawler"), (kind, verdict)
            other_unread += kind != "host_refuses_crawler"
        if verdict["key"] == "noDocument":
            block = node["verificationNoDocument"]
            refused = block["kind"] == "host_refuses_crawler" and (block.get("probe") or {}).get("verdict") == "refused"
            assert (verdict["text"] == "host refuses the crawler") == refused, (block["kind"], verdict)
            refused_blank += refused
            if block["kind"] in ("page_read_does_not_name_it", "host_refuses_crawler"):
                assert "no page could be named" not in verdict["text"]
                named_blank += 1
        if verdict["key"] == "partial" and verdict["text"].startswith("partial ·"):
            count = int(verdict["text"].split("·")[1].split()[0])
            assert ("one official source" not in verdict["text"]) and count >= 1
    # Otherwise the checks above passed about nothing.
    assert other_unread and refused_blank and named_blank
    assert any(v["text"] == "partial · 2 official sources" for v in verdicts)
    assert '"Host refuses the crawler"' not in UI and '"Page could not be read"' in UI
    assert "No page could be named — reason recorded" not in UI
    assert '"Partial — one document"' not in UI


def test_the_directory_cards_use_the_badges_own_words():
    def table(source):
        body = re.search(r"const NO_DOCUMENT_BADGES = \{(.*?)\n\s*\};", source, re.S).group(1)
        return dict(re.findall(r'(\w+):\s*"([^"]*)"', body))

    assert table(ATLAS) == table(GRAPH_JS) and table(ATLAS)
    assert 'short: noDocumentShort(noDocument)' in ATLAS
    kinds = {n["verificationNoDocument"]["kind"] for n in NODES if n.get("verificationNoDocument")}
    assert kinds <= set(table(ATLAS)) | {"host_refuses_crawler"}, kinds


# 21. A row's short figure keeps its period.


def test_sub_unit_rows_say_which_period_a_figure_covers():
    start = UI.index("const SOURCED_ROW_KINDS = {")
    block = UI[start : UI.index("\n};", start) + 3]
    disbursed = [n["committeeDisbursements"] for n in NODES if n.get("committeeDisbursements")]
    file_a = next(n["usaspendingOutlays"] for n in NODES if n.get("usaspendingOutlays"))
    periods = {b["period"]["start"]: b for b in disbursed}
    script = (
        "const blockFiscalYear = (v) => `FY${v}`;\n"
        f"{block}\n{_function(UI, 'rowMonths')}\n"
        f"const paid = {json.dumps([periods[key] for key in sorted(periods)])};\n"
        f"console.log(JSON.stringify([SOURCED_ROW_KINDS.fileA[1]({json.dumps(file_a)}), ...paid.map(SOURCED_ROW_KINDS.disbursed[1]), rowMonths(undefined)]));\n"
    )
    out = json.loads(_run_node(script))
    assert out[0] == f"FY{file_a['fiscalYear']} gross outlays to {file_a['periodAsOf']}"
    assert out[1:] == ["paid out Oct 2025–Mar 2026", "paid out Apr–Jun 2026", "over a period not recorded"]


# 22. Keys and labels that overclaimed.


def test_the_money_key_says_size_is_magnitude():
    assert "Larger = more measured money" not in UI
    assert "Size is the figure's magnitude (fourth root, not to scale), negative figures included." in UI


def test_a_listed_levels_rate_is_not_credited_to_the_archive():
    assert 'positionPayRate: "rate for the level a PLUM listing reports"' in UI
    sources = {
        (n["positionPayRate"].get("levelSource") or {}).get("source") for n in NODES if n.get("positionPayRate")
    }
    assert "opm_plum_current_export" in sources


def test_a_cluster_ring_over_a_replaced_unit_is_marked():
    assert "`${replacedMark(nodeObj.data)}${getClusterCountLabel(clusterObj)}`" in _function(GRAPH_JS, "createHierarchyCluster")


# 23. One page stored under several addresses is one document.


def test_every_file_counts_documents_the_same_way():
    assert len({re.sub(r"\s+", " ", _function(s, "documentKey")) for s in (UI, ATLAS, GRAPH_JS)}) == 1
    assert len({re.sub(r"\s+", " ", _function(s, "distinctDocuments")) for s in (UI, ATLAS)}) == 1


def test_a_page_stored_under_several_addresses_is_listed_once():
    node = next(
        n for n in NODES
        if n.get("id") == "leg-senate-cmte-banking-housing-urban-affairs-sub-economic-policy"
    )
    urls = node["sourceUrls"]
    script = "\n".join([
        _function(UI, "documentKey"),
        _function(UI, "distinctDocuments"),
        _function(UI, "confidenceLine"),
        f"const urls = {json.dumps(urls)};",
        "const n = distinctDocuments(urls).length;",
        "const official = { sourceTypes: ['official_site'] };",
        f"console.log(JSON.stringify([n, confidenceLine(official, {node['confidenceScore']}, n),"
        " documentKey('http://a.gov/x/#y'), documentKey('https://a.gov/x')]));",
    ])
    count, line, first, second = json.loads(_run_node(script))
    assert count == len({u.split("#")[0] for u in urls}) < len(urls)
    # The stored score is the score of the distinct documents, so the breakdown adds up.
    assert line.startswith(f"Verification: {round(node['confidenceScore'] * 100)}% — {count} official documents (")
    assert first == second


# 24. The Directory's history, its notice, and the rest.


def test_a_choice_in_the_directory_is_a_history_entry_and_back_reaches_the_top():
    announce = _function(ATLAS, "announceSelection")
    assert "pushState" in announce and "replaceState" not in announce
    assert "hashNodeId() !== node.id" in announce
    follow = ATLAS[ATLAS.index("const followHashInDirectory") : ATLAS.index('window.addEventListener("popstate", followHashInDirectory)')]
    assert "showTop()" in follow and "applyHashSelection()" in follow
    assert 'detail.classList.remove("open")' in _function(ATLAS, "showTop")


def test_a_link_the_directory_cannot_open_is_said_so():
    reason = _function(ATLAS, "unopenedReason")
    for words in ("is not in the published graph", "deeper than the directory's six generations", "replaced unit"):
        assert words in reason, words
    applied = _function(ATLAS, "applyHashSelection")
    assert "showAtlasNotice(why);" in applied
    assert 'notice.setAttribute("role", "status");' in _function(ATLAS, "showAtlasNotice")


def test_sub_unit_rows_do_not_shrink_under_their_labels():
    css = (ROOT / "css" / "shell.css").read_text(encoding="utf-8")
    rule = re.search(r"\n\.child-item \{(.*?)\n\}", css, re.S).group(1)
    assert "flex-shrink: 0;" in rule


def test_the_top_bar_hears_of_a_new_depth_limit():
    assert "state.maxVisibleDepth !== state.reportedMaxVisibleDepth" in _function(GRAPH_JS, "applyRenderVisibility")
    assert "state.reportedMaxVisibleDepth = state.maxVisibleDepth;" in _function(GRAPH_JS, "notifyCounts")


@pytest.mark.parametrize("source", [UI, ATLAS], ids=["ui", "atlas"])
def test_every_printed_date_is_the_records_own_calendar_day(source):
    calls = re.findall(r"toLocaleDateString\([^)]*\)", source)
    assert calls
    assert all('timeZone: "UTC"' in call for call in calls), calls


def test_one_cache_version_everywhere():
    versions = set()
    for path in ("index.html", "js/ui.js", "js/graph.js", "js/atlas.js", "js/graphLoader.js"):
        versions |= set(re.findall(r"\?v=([0-9a-z]+)", (ROOT / path).read_text(encoding="utf-8")))
    assert len(versions) == 1, versions
