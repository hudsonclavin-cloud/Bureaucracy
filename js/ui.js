import { createGovernmentGraph } from "./graph.js?v=20261219a";
import { loadMergedGraphData } from "./graphLoader.js?v=20261219a";
import { buildMoneyBar } from "./moneyBar.js?v=20261219a";

const shouldBootUi = (() => {
  if (typeof window === "undefined") {
    return true;
  }
  if (window.__bureaucracy_ui_loaded__) {
    console.warn("ui.js loaded twice - preventing duplicate initialization.");
    return false;
  }
  window.__bureaucracy_ui_loaded__ = true;
  return true;
})();

const dom = {
  loading: document.getElementById("loading"),
  loadStatus: document.getElementById("load-status"),
  infoPanel: document.getElementById("info-panel"),
  infoName: document.getElementById("info-name"),
  infoType: document.getElementById("info-type"),
  infoDesc: document.getElementById("info-desc"),
  infoStats: document.getElementById("info-stats"),
  childrenLabel: document.getElementById("info-children-label"),
  childrenList: document.getElementById("info-children-list"),
  breadcrumb: document.getElementById("bc-items"),
  nodeCounter: document.getElementById("node-counter"),
  statsTotal: document.getElementById("stats-total"),
  statsLoaded: document.getElementById("stats-loaded"),
  statsDepth: document.getElementById("stats-depth"),
  statsPanel: document.getElementById("stats"),
  legend: document.getElementById("legend"),
  depthCtrl: document.getElementById("depth-ctrl"),
  expandLoader: document.getElementById("expand-loader"),
  btnExpand: document.getElementById("btn-expand"),
  btnExpandAll: document.getElementById("btn-expand-all"),
  btnCancelExpand: document.getElementById("btn-cancel-expand"),
  btnFocus: document.getElementById("btn-focus"),
  btnFlyMode: document.getElementById("btn-fly-mode"),
  btnCollapse: document.getElementById("btn-collapse"),
  searchInput: document.getElementById("search-input"),
  searchResults: document.getElementById("search-results"),
  tooltip: document.getElementById("tooltip"),
  canvas: document.getElementById("canvas"),
  btnTraceOrigin: null,
  originWrap: null,
  originList: null,
  verificationWrap: null,
  verificationStatus: null,
  verificationConfidence: null,
  verificationSources: null,
  verificationLastVerified: null,
  verificationPlacement: null,
  sitsUnder: null,
  sitsUnderParent: null,
  sitsUnderType: null,
  verificationBadge: null,
  togglesWrap: null,
  toggleUnverified: null,
  toggleCandidates: null,
  toggleExactCosts: null,
  toggleSuperseded: null,
};

const state = {
  // On by default since 2026-09-09, by the owner's decision: an apportioned
  // share is not a cost this project knows, and a number nobody measured must
  // not be the thing a reader sees first. 2.6% of nodes carry a cost a record
  // names for them — those cover 98.4% of the anchor — and a position may
  // additionally show a rate of basic pay an official source reports. Every
  // other node shows no figure at all until the reader asks for the estimate
  // by name.
  exactCostsOnly: true,
  graph: null,
  searchIndex: [],
  expandCancelled: false,
  expandFrame: 0,
  loaderTimer: null,
  tracedNodeId: null,
  revealFrame: 0,
  loadFailed: false,
  // The panel is a view of the selection: closing it keeps the selection, so
  // a re-render must not reopen it. A selection the reader makes does.
  panelClosed: false,
  // The node the panel last showed, so a new one starts at the top.
  panelNodeId: null,
  // Boot selections and selections that come out of the history itself never
  // write a history entry.
  booting: true,
  historyNavigation: false,
  // The depth limit in force was set by "Expand to depth N", not chosen.
  autoDepth: false,
  // A selection was made while the Directory covered the universe.
  settleOnShow: false,
};

// Per-viewer convenience only — never a source of truth. A reload used to
// lose the depth filter, both toggles and the selected node every time,
// which is why "share this view" was never possible. localStorage can throw
// (private browsing, blocked site data) and must never break the page for
// that; every call here is wrapped so a failure degrades to "nothing was
// remembered," not a broken load.
const STORAGE_KEY = "bureaucracy-view-prefs-v1";

function readStoredPrefs() {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    return raw ? JSON.parse(raw) : {};
  } catch (error) {
    return {};
  }
}

function writeStoredPrefs(patch) {
  try {
    const current = readStoredPrefs();
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...current, ...patch }));
  } catch (error) {
    // Storage unavailable or full: the view still works, it just is not
    // remembered for next time.
  }
}

// The node id lives in the URL hash, not localStorage, because it is the
// one piece of state worth sharing with someone else, not just recalling for
// the same viewer later. Each selection of a different node is a history
// entry, so Back returns to the previous node instead of leaving the site.
function pushNodeHash(id) {
  if (getNodeIdFromHash() === id) return;
  try {
    window.history.pushState(null, "", `#node=${encodeURIComponent(id)}`);
  } catch (error) {
    // A sandboxed iframe or an unusual embed can refuse history writes;
    // the selection still works, it just will not survive a reload.
  }
}

// Drops (or corrects) a hash that names nothing, without adding an entry.
function replaceNodeHash(id) {
  try {
    const target = id ? `#node=${encodeURIComponent(id)}` : window.location.pathname + window.location.search;
    window.history.replaceState(null, "", target);
  } catch (error) {
    // As above.
  }
}

function getNodeIdFromHash() {
  const match = /^#node=(.+)$/.exec(window.location.hash);
  if (!match) return null;
  try {
    return decodeURIComponent(match[1]);
  } catch (error) {
    // A mangled escape: handed on as written, so it is reported as a node
    // this graph lacks rather than stopping the page.
    return match[1];
  }
}

function showLinkNotice(message) {
  const notice = document.getElementById("link-notice");
  if (!notice) return;
  notice.textContent = message;
  notice.hidden = !message;
}

// Narrow screens: the panel covers the whole picture there.
function isNarrowScreen() {
  return Boolean(window.matchMedia && window.matchMedia("(max-width: 900px)").matches);
}

// The side controls sit beside an open panel, so they move with it.
function setInfoPanelOpen(open) {
  dom.infoPanel.classList.toggle("open", open);
  dom.depthCtrl.classList.toggle("panel-open", open);
  // Fixed bottom-right, the key sat inside the open panel, which spans the
  // viewport's height at 1400x900; it shifts left with the depth control.
  if (dom.legend) dom.legend.classList.toggle("panel-open", open);
  document.getElementById("view-switcher")?.classList.toggle("panel-open", open);
  dom.statsPanel.classList.toggle("panel-closed", !open);
}

function closeInfoPanel() {
  state.panelClosed = true;
  if (dom.infoPanel.contains(document.activeElement)) document.activeElement.blur();
  setInfoPanelOpen(false);
}

function isDialogOpen() {
  return Boolean(document.querySelector("#reading-guide.open, #change-history.open, #download.open"));
}

// A field the reader types into. A focused checkbox is an input and takes no
// text, so it does not hold on to "/" or Escape.
function isTextEntryTarget(target) {
  if (!isTypingTarget(target)) return false;
  return !(target.tagName === "INPUT" && /^(checkbox|radio|button|range)$/.test(target.type));
}

// The controls index.html carries around the picture: the panel's close
// button, the narrow-screen rail and the provenance line's More button.
function bindShellControls() {
  document.getElementById("info-close")?.addEventListener("click", closeInfoPanel);

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || event.defaultPrevented) return;
    if (!dom.infoPanel.classList.contains("open")) return;
    // A dialog, the search list or a field being typed in takes Escape first,
    // and the Directory view has no panel of this kind on screen.
    if (isDialogOpen() || isTextEntryTarget(event.target)) return;
    if (dom.searchResults.style.display === "block") return;
    if (document.body.classList.contains("atlas-mode")) return;
    event.preventDefault();
    closeInfoPanel();
  });

  const railButton = document.getElementById("btn-rail-toggle");
  const rail = document.getElementById("left-stack");
  if (railButton && rail) {
    railButton.addEventListener("click", () => {
      const open = rail.classList.toggle("rail-open");
      railButton.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  const moreButton = document.getElementById("btn-provenance-more");
  const provenance = document.getElementById("data-provenance");
  if (moreButton && provenance) {
    moreButton.addEventListener("click", () => {
      const expanded = provenance.classList.toggle("expanded");
      moreButton.textContent = expanded ? "Less" : "More";
      moreButton.setAttribute("aria-expanded", expanded ? "true" : "false");
    });
  }
}

function setText(element, value) {
  if (element.textContent !== value) {
    element.textContent = value;
  }
}

// The breadcrumb, the children list and search results are all built as
// plain <div>/<span> elements with a click handler — real for a mouse, but
// invisible to a keyboard: nothing here got a tab stop or an Enter/Space
// handler, and none carried an accessible name beyond its own visible text
// (which a screen reader announces flatly, with no indication it is
// interactive or what clicking it does). This makes one such element behave
// like the real button it visually is, without changing how it looks.
function makeInteractiveRow(element, label, onActivate) {
  element.setAttribute("role", "button");
  element.setAttribute("tabindex", "0");
  element.setAttribute("aria-label", label);
  element.addEventListener("click", onActivate);
  element.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " " || event.key === "Spacebar") {
      event.preventDefault();
      onActivate(event);
    }
  });
}

function showLoader(label) {
  clearTimeout(state.loaderTimer);
  setText(dom.expandLoader, label);
  dom.expandLoader.style.display = "block";
}

function hideLoader(delay = 200) {
  clearTimeout(state.loaderTimer);
  state.loaderTimer = window.setTimeout(() => {
    dom.expandLoader.style.display = "none";
  }, delay);
}

function updateStats(stats) {
  const candidateCount = Number(stats.candidateNodeCount || 0);
  // With the candidate toggle on, the review queue is on screen too and the
  // denominator says so; with it off, the count is the published graph alone.
  const denominator = stats.showCandidateNodes ? stats.totalNodeCount + candidateCount : stats.totalNodeCount;
  // Loaded is not drawn: the LOD tier draws only the depths it covers and
  // the density cap hides the rest, so "5,402 / 5,402 nodes rendered" was
  // printed over a screen showing depth 3. Both numbers, each named.
  const drawn = Number.isFinite(stats.drawnNodeCount) ? stats.drawnNodeCount : null;
  setText(
    dom.nodeCounter,
    `${stats.visibleNodeCount.toLocaleString()} / ${denominator.toLocaleString()} nodes loaded` +
      (drawn === null ? "" : ` · ${drawn.toLocaleString()} drawn at this view`),
  );
  setText(
    dom.statsTotal,
    candidateCount > 0
      ? `${stats.totalNodeCount.toLocaleString()} published nodes · ${candidateCount.toLocaleString()} unreviewed candidates`
      : `${stats.totalNodeCount.toLocaleString()} total nodes`,
  );
  // Kept short: the top bar clips whatever does not fit. The title panel's
  // counter already says how many are loaded and drawn, so this slot shows
  // only the ones the crowding limit holds back, when there are any — not
  // every node that is loaded and undrawn, which "hidden" read as.
  const hidden = Number(stats.densityHiddenNodeCount || 0);
  setText(dom.statsLoaded, hidden > 0 ? `${hidden.toLocaleString()} crowded out` : "");
  dom.statsLoaded.title = "Held back by the crowding limit alone; depth, zoom and the toggles leave others undrawn too";
  dom.statsLoaded.style.display = hidden > 0 ? "" : "none";
  // "2+" where something exempt from the zoom's limit is drawn deeper. A
  // zoom tier's limit can run past the data ("to depth 20" over a tree 8
  // deep), so what is reported stops at the data's own depth.
  const limited = Number.isFinite(stats.maxVisibleDepth);
  const reported = limited && stats.maxDataDepth > 0 ? Math.min(stats.maxVisibleDepth, stats.maxDataDepth) : stats.maxVisibleDepth;
  setText(
    dom.statsDepth,
    limited ? `to depth ${reported}${stats.drawnDeeper ? "+" : ""}` : "all depths",
  );
  dom.statsDepth.title = limited && stats.drawnDeeper
    ? "The selection, its sub-units or an expanded subtree are drawn past this depth"
    : "";
  updateDepthButtonAvailability(stats.maxDataDepth);
}

// The depth buttons are a fixed HTML list (1, 2, 3, ... 12) that does not
// know how deep the loaded tree actually goes. A button past the real depth
// used to sit there offering a level that does not exist and doing nothing
// when pressed — the control claiming more than the data supports, which is
// the one thing this project's own standing rule refuses everywhere else.
// This disables any such button instead of trimming the list by hand, so it
// self-corrects if the tree's depth ever changes on a future build.
function updateDepthButtonAvailability(maxDataDepth) {
  if (!Number.isFinite(maxDataDepth) || maxDataDepth <= 0) {
    return;
  }
  document.querySelectorAll(".depth-btn, .depth-expand-btn").forEach((button) => {
    const raw = button.dataset.depth ?? button.dataset.target;
    if (raw === "all" || raw === undefined) {
      return;
    }
    const value = Number(raw);
    if (!Number.isFinite(value)) {
      return;
    }
    // The original title is captured once so repeated calls (every stats
    // update) never compound an appended note onto itself.
    if (button.dataset.baseTitle === undefined) {
      button.dataset.baseTitle = button.title;
    }
    const exceedsData = value > maxDataDepth;
    button.disabled = exceedsData;
    button.classList.toggle("depth-btn-unavailable", exceedsData);
    button.title = exceedsData
      ? `${button.dataset.baseTitle} — this graph is only ${maxDataDepth} levels deep`
      : button.dataset.baseTitle;
  });
}

// The line every visitor reads first. It used to be a hardcoded string in
// index.html saying "Structure hand-compiled · costs are estimates
// apportioned from the Treasury total". Both halves went stale: 55 costs are
// now measured from the Monthly Treasury Statement, and nothing in the
// repository records where the hierarchy or its 5,170 descriptions came
// from, so "hand-compiled" asserts more than is known. Computing it from the
// graph means it cannot drift from the data again.
// One walk of the tree, two readers. The provenance line below and the
// "How to read this" card both describe the same graph, and the card exists
// precisely because the line is too compressed to be read cold — so they must
// never be able to disagree. Counting once and formatting twice is what makes
// that structural rather than a thing to remember.
function summariseGraph(root) {
  const count = {
    nodes: 0, measured: 0, capped: 0, receipts: 0, sourced: 0,
    placed: 0, placedByPage: 0, orgEdges: 0, unreachable: 0, posts: 0, paidPosts: 0,
    allocated: 0, noFigure: 0, postsWithoutFigure: 0,
    orgs: 0, orgsSourced: 0, orgsUnread: 0, orgsHostRefuses: 0, orgsNoDocument: 0,
    sourcedFigure: 0, sourcedFigureFileA: 0, sourcedFigureCombined: 0, sourcedFigureOmb: 0, sourcedFigureAudited: 0, sourcedFigureDisbursed: 0,
    sourcedFigureWithEstimate: 0, sourcedFigureNoFigure: 0,
  };
  const stack = [root];
  while (stack.length) {
    const node = stack.pop();
    if (!node || typeof node !== "object") continue;
    count.nodes += 1;
    const status = String(node.cost_status || "");
    if (String(node.synthetic || "") === "treasury_receipts") count.receipts += 1;
    else if (status === "official" || status === "root_total") count.measured += 1;
    else if (status === "scaled_official") count.capped += 1;
    // Counted, not inferred by subtraction. "Everything that is not measured
    // is an estimate being withheld" was the old arithmetic here, and it was
    // false by a factor of seven: 650 nodes carry an apportioned share, while
    // 4,615 carry no figure at all and never will — 4,441 of them posts,
    // which have no budget to apportion, and the rest beneath a Treasury pool
    // that nets below zero. Ticking the estimates box reveals the first group
    // and does nothing for the second, so the line a visitor reads must not
    // promise 5,265 hidden numbers that do not exist.
    if (status === "allocated") count.allocated += 1;
    if (status === "unavailable" || (!status && node !== root)) count.noFigure += 1;
    if (Array.isArray(node.sourceUrls) && node.sourceUrls.length) count.sourced += 1;
    // Numerator and denominator must count the same population. The line
    // below says "organisation placements", and the denominator has always
    // excluded positions — but the numerator did not, so the 126 positions
    // the PLUM archive files under an organisation were counted in it. The
    // site published "335 of 812" where the release gate, which scopes both
    // to organisations, reported 209. Counting a position in a total
    // labelled "organisation" is the kind of quiet inflation this project
    // exists to refuse, so the type test now gates both.
    const isPost = /position/i.test(String(node.type || ""));
    if (isPost) {
      count.posts += 1;
      if (status === "unavailable" || !status) count.postsWithoutFigure += 1;
      // Every pay field, the same list the panel's headline reads: the two
      // the Code supplies (a schedule level, a rate set by reference) were
      // missing here until 2026-10-05, so the card under-counted the posts
      // that show a salary by a few hundred.
      if (costStandInOf(node)) {
        count.paidPosts += 1;
      }
    }
    // An organisation whose headline, in the default view, is a sourced
    // figure of another kind (since 2026-10-07). A group of its own, never
    // counted as measured: some carry a withheld estimate as well, the rest
    // sit beneath a negative Treasury pool and carry no cost figure at all.
    const sourced = node !== root ? sourcedFigureOf(node) : null;
    if (sourced) {
      count.sourcedFigure += 1;
      if (sourced.kind === "fileA") count.sourcedFigureFileA += 1;
      else if (sourced.kind === "combined") count.sourcedFigureCombined += 1;
      else if (sourced.kind === "omb") count.sourcedFigureOmb += 1;
      else if (sourced.kind === "audited") count.sourcedFigureAudited += 1;
      else if (sourced.kind === "disbursed") count.sourcedFigureDisbursed += 1;
      if (status === "allocated" || status === "scaled_official") count.sourcedFigureWithEstimate += 1;
      if (status === "unavailable" || !status) count.sourcedFigureNoFigure += 1;
    }
    if (node !== root && !isPost) {
      count.orgEdges += 1;
      if (String(node.synthetic || "") !== "treasury_receipts" && !/treasury accounting line/i.test(String(node.type || ""))) {
        // An organisation whose queued page went unread, and why. Counted
        // only where no method confirmed it by another route, so the card's
        // "could not be read" never overlaps its "carry a source".
        count.orgs += 1;
        if (Array.isArray(node.sourceUrls) && node.sourceUrls.length) count.orgsSourced += 1;
        const unread = node.verificationUnread;
        if (unread && typeof unread === "object" && !node.verificationMethod) {
          count.orgsUnread += 1;
          if (String(unread.kind || "") === "host_refuses_crawler") count.orgsHostRefuses += 1;
        }
        // No page was queued at all, and the record says why (the name is a
        // count label, the graph's own grouping, a site off every .gov host).
        if (node.verificationNoDocument && typeof node.verificationNoDocument === "object" && !node.verificationMethod && !(unread && typeof unread === "object")) {
          count.orgsNoDocument += 1;
        }
      }
      if (node.placementVerified === true) {
        count.placed += 1;
        if (node.placementMethod === "name_labelled_on_parent_official_page") count.placedByPage += 1;
      }
      if (node.placementCheckable === false) count.unreachable += 1;
    }
    for (const child of node.children || []) stack.push(child);
  }
  return count;
}

function describeProvenance(count) {
  return [
    `${(count.measured + count.receipts).toLocaleString()} costs measured from the Monthly Treasury Statement${
      count.receipts ? ` (${count.receipts.toLocaleString()} of them its own receipts lines, carried explicitly)` : ""
    }`,
    `${count.capped.toLocaleString()} capped to fit an estimated parent`,
    // The estimates are no longer shown by default, and the line a visitor
    // reads first must say so rather than counting them as if they were on
    // screen.
    `${count.allocated.toLocaleString()} apportioned estimates, withheld unless asked for`,
    `${count.noFigure.toLocaleString()} with no cost figure at all, ${count.postsWithoutFigure.toLocaleString()} of them posts, which have no budget to divide`,
    // Its own clause, never folded into the measured count: a figure of
    // another kind, headed as what it is.
    `${count.sourcedFigure.toLocaleString()} organisations without a measured cost headed instead by a sourced figure of another kind (${count.sourcedFigureFileA.toLocaleString()} File A gross outlays, ${count.sourcedFigureCombined.toLocaleString()} the Treasury's Combined Statement for a completed year, ${count.sourcedFigureOmb.toLocaleString()} OMB completed-year outlays, ${count.sourcedFigureAudited.toLocaleString()} audited net cost, ${count.sourcedFigureDisbursed.toLocaleString()} a chamber's payout for the unit's own account)`,
    `${count.sourced.toLocaleString()} of ${count.nodes.toLocaleString()} nodes carry a source`,
    `${count.placed.toLocaleString()} of ${count.orgEdges.toLocaleString()} organisation placements evidenced, ${count.placedByPage.toLocaleString()} by the parent's official page and ${(count.placed - count.placedByPage).toLocaleString()} by an official government list (${count.unreachable.toLocaleString()} unreachable: parent has no page)`,
    "the curated descriptions carry no citation",
  ].join(" · ");
}

// The same graph, said once in sentences. Every number is taken from
// `summariseGraph` rather than written here, so this card cannot claim a
// coverage the data does not have — the failure mode that made the old
// hardcoded provenance line ("costs are estimates apportioned from the
// Treasury total") wrong the day the first Treasury line landed.
function readingGuidePoints(count) {
  const others = Math.max(count.nodes - count.posts, 0);
  return [
    [
      "What you are looking at",
      `Every box is one piece of the U.S. federal government — a branch, a department, `
      + `an office, or a single job — drawn beneath whatever it sits under. `
      + `${count.nodes.toLocaleString()} in all, of which ${count.posts.toLocaleString()} are individual `
      + `posts rather than bodies with a budget, and ${others.toLocaleString()} are organisations, `
      + `committees and groupings. Click one to open its panel on the right.`,
    ],
    [
      "Most of it carries no dollar figure, and that is the point",
      `${(count.measured + count.receipts).toLocaleString()} figures here were measured: the Treasury's own `
      + `Monthly Treasury Statement names those units and states what they spent. `
      + `${count.allocated.toLocaleString()} more could be shown as a share worked out by splitting a `
      + `parent's total among its children — arithmetic, not a number anyone published — and those stay `
      + `hidden until you ask for them, with "Also show estimated shares of a parent's total" on the left. `
      + `The remaining ${count.noFigure.toLocaleString()} have no cost figure at all and never will; ticking `
      + `the box does not reveal a number for them, because there is none to reveal. `
      + `${count.sourcedFigure.toLocaleString()} organisations without a measured cost show, at the top of their `
      + `panel, a figure of another kind that a named source publishes for them — gross outlays from `
      + `USAspending (${count.sourcedFigureFileA.toLocaleString()}), the net outlays the Treasury's Combined `
      + `Statement prints for the unit's own accounts for a completed year (${count.sourcedFigureCombined.toLocaleString()}), the sum of OMB's budget accounts for a `
      + `completed year (${count.sourcedFigureOmb.toLocaleString()}), the Treasury's audited net cost `
      + `(${count.sourcedFigureAudited.toLocaleString()}), or, for a House or Senate committee or one of the House's officer offices, what the chamber's own report says it paid out for the unit's account (${count.sourcedFigureDisbursed.toLocaleString()}). Each is headed as what it is, with its year and `
      + `its basis, and none is the cost or counted as measured; `
      + `${count.sourcedFigureWithEstimate.toLocaleString()} of them still hold an estimate behind the box, and `
      + `${count.sourcedFigureNoFigure.toLocaleString()} are among the ones with no cost figure.`,
    ],
    [
      "A job is not a budget",
      `The Department of Defense spends money; the Secretary of Defense has no budget of their own. `
      + `So no position is given a share of an agency's outlays — that share is not a quantity that `
      + `exists, and it is why ${count.postsWithoutFigure === count.posts
        ? `none of the ${count.posts.toLocaleString()} posts shows anything under cost`
        : `${count.postsWithoutFigure.toLocaleString()} of the ${count.posts.toLocaleString()} posts show nothing under cost`}. `
      + `${count.paidPosts.toLocaleString()} show a salary instead — a rate, or a base-pay range — as the figure `
      + `at the top of their panel, and only where an official document states one. A salary is not a budget `
      + `either, and it is headed as pay, never as cost.`,
    ],
    [
      "“No source recorded” is the usual answer, not a glitch",
      `${count.sourced.toLocaleString()} of the ${count.nodes.toLocaleString()} entries carry a link to `
      + `a source. ${count.posts.toLocaleString()} of the entries are posts, and a post is confirmed only when `
      + `its own organisation's official page names it as a heading — most pages name no staff at all — so `
      + `"no source recorded" on a post is this site declining to claim what it cannot show, not a check `
      + `that was skipped. Of the ${count.orgs.toLocaleString()} organisations, ${count.orgsSourced.toLocaleString()} `
      + `carry a source and ${count.orgsUnread.toLocaleString()} have a page queued that could not be read`
      + `${count.orgsHostRefuses ? ` — for ${count.orgsHostRefuses.toLocaleString()} of them because the host refuses this crawler outright, which is a fact about the host and not about the unit` : ""}`
      + `${count.orgsNoDocument ? `, and ${count.orgsNoDocument.toLocaleString()} carry a recorded reason no page confirms them, such as that the name is this graph's own count label or grouping, a page was read and does not carry it, the site is not on a .gov host, or a page could not be fetched` : ""}; `
      + `each panel says which. The curated descriptions carry no citation at all, and are labelled that way `
      + `wherever they appear; a generated description names the document it came from.`,
    ],
    [
      "Reading a panel",
      `On a cost, a solid badge means measured and an outlined one means estimated — filled against `
      + `hollow, so the difference survives colourblindness. A box's colour is the branch it belongs `
      + `to; the key is in the left column. "Placement" is a separate line, because "this page lists it" and `
      + `"this thing exists" are different claims.`,
    ],
    [
      "Five lenses",
      `The Lens control in the left column (keys 1–5) asks the picture a different question without `
      + `changing the data. Structure is the branch-hue drawing. Money colours and sizes by measured `
      + `figure — a post never takes a size, and an estimate takes a colour only when you tick the `
      + `estimates box. Evidence colours by verification status. Pay colours the posts by the kind of `
      + `pay claim behind them, and a unit is drawn grey because a unit has no salary. Whole lays out every `
      + `node except units the government has replaced and what is filed beneath them (tick the box to `
      + `include them) as one sphere you can turn — the Constitution at the centre, posts on the surface, `
      + `each branch and the Executive's two sectors a patch of their own, and the crust in relief, the `
      + `branch with the most nodes standing farthest out; a patch's size and height are how deeply `
      + `this graph is curated, not how big the government is, which is why each is captioned with its `
      + `counts, and its measured figure where a record states one.`,
    ],
  ];
}

function renderReadingGuide(count) {
  const body = document.getElementById("reading-guide-body");
  const foot = document.getElementById("reading-guide-foot");
  if (!body) return;
  body.textContent = "";
  for (const [title, text] of readingGuidePoints(count)) {
    const block = document.createElement("div");
    block.className = "rg-point";
    const heading = document.createElement("h3");
    heading.textContent = title;
    const paragraph = document.createElement("p");
    paragraph.textContent = text;
    block.appendChild(heading);
    block.appendChild(paragraph);
    body.appendChild(block);
  }
  if (foot) {
    foot.textContent =
      "Drag to orbit · scroll to zoom · click a box to select it · search at the top. "
      + "Reopen this any time with “How to read this”, under the title.";
  }
}

// Shown on a first visit and remembered as dismissed after that. The
// remembering is a per-viewer convenience like the depth filter: if
// localStorage is unavailable the card simply appears every time, which is
// the harmless failure.
function setReadingGuideOpen(open) {
  const wrap = document.getElementById("reading-guide");
  if (!wrap) return;
  wrap.classList.toggle("open", open);
  wrap.setAttribute("aria-hidden", open ? "false" : "true");
  if (open) {
    focusDialogAtTop("btn-reading-guide-close", "reading-guide-card");
  } else {
    writeStoredPrefs({ readingGuideDismissed: true });
    const opener = document.getElementById("btn-reading-guide");
    if (opener) opener.focus();
  }
}

// The close button sits at the foot of its card, and a plain focus() scrolled
// the card down to it, so a dialog opened at its last lines.
function focusDialogAtTop(buttonId, cardId) {
  const button = document.getElementById(buttonId);
  if (button) button.focus({ preventScroll: true });
  const card = document.getElementById(cardId);
  if (card) card.scrollTop = 0;
}

function bindReadingGuide(count) {
  renderReadingGuide(count);
  const wrap = document.getElementById("reading-guide");
  const opener = document.getElementById("btn-reading-guide");
  const close = document.getElementById("btn-reading-guide-close");
  if (opener) opener.addEventListener("click", () => setReadingGuideOpen(true));
  if (close) close.addEventListener("click", () => setReadingGuideOpen(false));
  if (wrap) {
    // The backdrop closes it; a click inside the card must not.
    wrap.addEventListener("click", (event) => {
      if (event.target === wrap) setReadingGuideOpen(false);
    });
  }
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && wrap && wrap.classList.contains("open")) {
      event.preventDefault();
      setReadingGuideOpen(false);
    }
  });
  // Opened after the loading overlay is gone, not while it still covers the
  // screen: the card would otherwise take focus behind an opaque layer, and
  // a keyboard visitor would be typing into something they cannot see.
  if (!readStoredPrefs().readingGuideDismissed) {
    window.setTimeout(() => setReadingGuideOpen(true), 900);
  }
}

function hideLoadingOverlay(delay = 600) {
  if (!dom.loading || state.loadFailed) {
    return;
  }
  dom.loading.style.opacity = "0";
  window.setTimeout(() => {
    if (dom.loading?.parentElement && !state.loadFailed) {
      dom.loading.remove();
    }
  }, delay);
}

function showLoadFailure(message) {
  state.loadFailed = true;
  if (!dom.loading || !dom.loading.parentElement) {
    return;
  }
  dom.loading.style.opacity = "1";
  const loadFill = dom.loading.querySelector(".load-fill");
  if (loadFill) {
    loadFill.style.animation = "none";
    loadFill.style.background = "#c85a4a";
  }
  setText(dom.loadStatus, message);
  dom.loadStatus.style.color = "var(--signal)";

  if (!dom.loading.querySelector("[data-reload-button='true']")) {
    const reloadButton = document.createElement("button");
    reloadButton.dataset.reloadButton = "true";
    reloadButton.className = "btn btn-expand";
    reloadButton.textContent = "Reload";
    reloadButton.style.width = "auto";
    reloadButton.style.marginTop = "16px";
    reloadButton.style.padding = "8px 22px";
    reloadButton.addEventListener("click", () => window.location.reload());
    dom.loading.appendChild(reloadButton);
  }
}

function handleUiFailure(error, message = "UI failed to initialize. Open browser console for details.") {
  console.error(message, error);
  showLoadFailure(message);
}

function safeUiCall(label, callback, ...args) {
  try {
    return callback(...args);
  } catch (error) {
    console.error(`UI callback failed: ${label}`, error);
    return undefined;
  }
}

function renderBreadcrumb(nodeObj) {
  const path = [];
  let cursor = nodeObj;
  while (cursor) {
    path.unshift(cursor);
    cursor = cursor.parent;
  }

  dom.breadcrumb.replaceChildren();
  const fragment = document.createDocumentFragment();
  const marksUsed = new Map();
  path.forEach((item, index) => {
    if (index > 0) {
      const separator = document.createElement("span");
      separator.className = "bc-sep";
      separator.textContent = "›";
      fragment.appendChild(separator);
    }

    const crumb = document.createElement("span");
    crumb.className = "bc-item";
    let ariaLabel = `Go to ${item.data.name}`;
    // The mark on a hop is computed from that node's OWN fields and says only
    // what they say about its link to the parent before it. There is no mark
    // for the chain: a path is as strong as its weakest hop, and a summary
    // would read as more than any hop carries.
    if (index > 0 && !item.data.isCandidate) {
      const mark = placementMark(item.data);
      marksUsed.set(mark.label, mark.glyph);
      const badge = document.createElement("span");
      badge.className = "bc-mark";
      badge.setAttribute("role", "img");
      badge.setAttribute("aria-label", `Link to ${path[index - 1].data.name}: ${mark.label}`);
      badge.title = `Link to its parent, ${path[index - 1].data.name}: ${mark.label}`;
      badge.textContent = mark.glyph;
      crumb.appendChild(badge);
      ariaLabel += `. Link to its parent: ${mark.label}`;
    }
    crumb.appendChild(document.createTextNode(item.data.name.length > 28 ? `${item.data.name.slice(0, 26)}…` : item.data.name));
    makeInteractiveRow(crumb, ariaLabel, () => state.graph.setSelectedNode(item));
    fragment.appendChild(crumb);
  });
  dom.breadcrumb.appendChild(fragment);
  // Where the chips scroll sideways (a phone), the unit the reader is on is the last one.
  dom.breadcrumb.scrollLeft = dom.breadcrumb.scrollWidth;
  renderBreadcrumbKey(marksUsed);
}

// One line saying what each mark above means, listing only the marks on this
// path. The marks are per hop; the line says so and claims nothing for the path.
function renderBreadcrumbKey(marksUsed) {
  let wrap = document.getElementById("bc-key-wrap");
  if (!wrap) {
    wrap = document.createElement("details");
    wrap.id = "bc-key-wrap";
    const summary = document.createElement("summary");
    summary.textContent = "What the marks mean";
    const key = document.createElement("div");
    key.id = "bc-key";
    wrap.append(summary, key);
    // Open on a wide screen, closed on a phone, until the reader chooses.
    wrap.addEventListener("toggle", () => {
      if (!wrap.dataset.auto) wrap.dataset.touched = "1";
      delete wrap.dataset.auto;
    });
    dom.breadcrumb.parentElement.appendChild(wrap);
  }
  const key = document.getElementById("bc-key");
  if (!marksUsed.size) {
    key.textContent = "";
    wrap.style.display = "none";
    return;
  }
  wrap.style.display = "";
  if (!wrap.dataset.touched) {
    const wantOpen = !(window.matchMedia && window.matchMedia("(max-width: 900px)").matches);
    if (wrap.open !== wantOpen) {
      wrap.dataset.auto = "1";
      wrap.open = wantOpen;
    }
  }
  // Keyed by meaning, one glyph per meaning; "; " separates entries so no mark
  // doubles as punctuation.
  key.textContent = `Mark = that unit's own link to the one before it: ${[...marksUsed].map(([label, glyph]) => `${glyph} ${label}`).join("; ")}`;
}

// "Sits under": the parent, one click away, and the one sentence this node's
// own fields support about the link. The sentence is the placement line itself
// (renderPlacementLine), moved up here, so there is one wording for one state.
function ensureSitsUnderRow() {
  if (dom.sitsUnder) return dom.sitsUnder;
  if (!dom.infoType || !dom.verificationPlacement) return null;
  const row = document.createElement("div");
  row.id = "info-sits-under";
  row.style.display = "none";
  const head = document.createElement("div");
  head.className = "sits-under-head";
  const label = document.createElement("span");
  label.className = "sits-under-label";
  label.textContent = "Sits under";
  const parentButton = document.createElement("button");
  parentButton.type = "button";
  parentButton.id = "btn-sits-under-parent";
  parentButton.className = "sits-under-parent";
  const parentType = document.createElement("span");
  parentType.id = "sits-under-parent-type";
  parentType.className = "sits-under-type";
  head.append(label, parentButton, parentType);
  row.appendChild(head);
  dom.infoType.insertAdjacentElement("afterend", row);
  dom.sitsUnder = row;
  dom.sitsUnderParent = parentButton;
  dom.sitsUnderType = parentType;
  return row;
}

function renderSitsUnder(nodeObj) {
  const row = ensureSitsUnderRow();
  if (!row) return;
  const parent = nodeObj.parent;
  const shows = Boolean(parent && parent.data && !nodeObj.isCluster && !nodeObj.data.isCandidate);
  if (shows) {
    if (dom.verificationPlacement.parentElement !== row) row.appendChild(dom.verificationPlacement);
  } else if (dom.verificationPlacement.parentElement === row) {
    dom.verificationLastVerified.insertAdjacentElement("afterend", dom.verificationPlacement);
  }
  row.style.display = shows ? "block" : "none";
  if (!shows) return;
  const fullName = String(parent.data.name || "");
  setText(dom.sitsUnderParent, fullName);
  dom.sitsUnderParent.setAttribute("aria-label", `Select ${fullName}, the unit this one sits under`);
  dom.sitsUnderParent.title = `Select ${fullName}`;
  dom.sitsUnderParent.onclick = () => state.graph.setSelectedNode(parent);
  setText(dom.sitsUnderType, parent.data.type ? String(parent.data.type) : "");
}

function ensureOriginUi() {
  if (dom.btnTraceOrigin && dom.originWrap && dom.originList) {
    return;
  }

  const actionRow = dom.btnFocus.parentElement;
  const traceButton = document.createElement("button");
  traceButton.className = "btn btn-focus";
  traceButton.id = "btn-trace-origin";
  traceButton.textContent = "Trace Origin";
  actionRow.insertBefore(traceButton, dom.btnCollapse);

  const originWrap = document.createElement("div");
  originWrap.style.display = "none";
  originWrap.style.marginTop = "10px";

  const originLabel = document.createElement("div");
  originLabel.textContent = "ORIGIN PATH";
  originLabel.style.fontSize = "12px";
  originLabel.style.letterSpacing = "0.12em";
  originLabel.style.color = "var(--text-3)";
  originLabel.style.marginBottom = "6px";
  originWrap.appendChild(originLabel);

  const originList = document.createElement("div");
  originList.style.display = "flex";
  originList.style.flexDirection = "column";
  originList.style.gap = "4px";
  originList.style.padding = "8px 10px";
  originList.style.border = "1px solid rgba(200,168,74,0.14)";
  originList.style.background = "rgba(20,16,12,0.72)";
  originList.style.borderRadius = "10px";
  originWrap.appendChild(originList);

  // Under the buttons that open it. Below the sub-unit list it landed off the
  // screen, so pressing Trace Origin appeared to do nothing.
  originWrap.style.marginBottom = "12px";
  (document.getElementById("info-actions") || actionRow).insertAdjacentElement("afterend", originWrap);

  dom.btnTraceOrigin = traceButton;
  dom.originWrap = originWrap;
  dom.originList = originList;
}

function ensureVerificationUi() {
  if (
    dom.verificationWrap &&
    dom.verificationStatus &&
    dom.verificationConfidence &&
    dom.verificationSources &&
    dom.verificationLastVerified
  ) {
    return;
  }

  const verificationWrap = document.createElement("div");
  verificationWrap.style.marginTop = "10px";
  verificationWrap.style.padding = "10px";
  // Every other line in the panel is 8-10px; without this the status,
  // confidence and source lines inherit the browser's 16px default.
  verificationWrap.style.fontSize = "12px";
  verificationWrap.style.lineHeight = "1.6";
  verificationWrap.style.color = "var(--text-2)";
  verificationWrap.style.border = "1px solid rgba(200,168,74,0.14)";
  verificationWrap.style.background = "rgba(20,16,12,0.72)";
  verificationWrap.style.borderRadius = "10px";

  const title = document.createElement("div");
  title.textContent = "DATA VERIFICATION";
  title.style.fontSize = "12px";
  title.style.letterSpacing = "0.12em";
  title.style.color = "var(--text-3)";
  title.style.marginBottom = "8px";
  verificationWrap.appendChild(title);

  const status = document.createElement("div");
  const badge = document.createElement("span");
  badge.style.display = "inline-block";
  badge.style.padding = "2px 6px";
  badge.style.marginBottom = "6px";
  badge.style.borderRadius = "999px";
  badge.style.fontSize = "12px";
  badge.style.letterSpacing = "0.08em";
  badge.style.fontWeight = "600";
  const confidence = document.createElement("div");
  const sources = document.createElement("div");
  const lastVerified = document.createElement("div");
  sources.style.display = "flex";
  sources.style.flexDirection = "column";
  sources.style.gap = "4px";
  sources.style.marginTop = "8px";
  verificationWrap.appendChild(badge);
  verificationWrap.appendChild(status);
  verificationWrap.appendChild(confidence);
  verificationWrap.appendChild(sources);
  verificationWrap.appendChild(lastVerified);

  dom.infoPanel.appendChild(verificationWrap);
  dom.verificationWrap = verificationWrap;
  dom.verificationBadge = badge;
  dom.verificationStatus = status;
  dom.verificationConfidence = confidence;
  dom.verificationSources = sources;
  dom.verificationLastVerified = lastVerified;
  // Placement is a claim about the EDGE above this node, separate from
  // whether the node itself exists. It gets its own line so the two cannot be
  // read as one.
  const placement = lastVerified.cloneNode(false);
  placement.id = "verification-placement";
  placement.textContent = "";
  lastVerified.insertAdjacentElement("afterend", placement);
  dom.verificationPlacement = placement;
}

// A node with no sources AND no verification timestamp was never checked at all.
// That is a different claim from "checked and found wanting", and the harsher
// wording is the misleading one: every node in the hand-compiled base graph —
// the Constitution included — carries no sourceUrls, so all 5,170 of them read
// as UNVERIFIED. Overstating doubt is an accuracy problem in the same way
// overstating confidence is.
function isNeverChecked(data) {
  if (data.isCandidate) {
    return false;
  }
  // Deliberately not keyed on verificationStatus: verify_node_sources stamps
  // 'unverified' on every node it touches, so requiring the field to be absent
  // meant this could never fire after a pipeline run. A node recorded with zero
  // sources and no verification timestamp was not checked — that status string
  // is a default, not a finding.
  const sourceCount = Number(data.sourceCount || (Array.isArray(data.sourceUrls) ? data.sourceUrls.length : 0));
  return sourceCount === 0 && !data.lastVerified;
}

function getVerificationBadgeConfig(data) {
  if (data.isCandidate) {
    return { label: "CANDIDATE", bg: "rgba(155,139,189,0.18)", border: "#9b8bbd", color: "#d6caef" };
  }
  if (isNeverChecked(data)) {
    return { label: "NO SOURCE RECORDED", bg: "transparent", border: "#6a5a3a", color: "#9a8a6a" };
  }
  const status = String(data.verificationStatus || "unverified").toLowerCase();
  if (status === "verified") {
    return { label: "VERIFIED", bg: "rgba(111,207,151,0.18)", border: "#6fcf97", color: "#c8f2d7" };
  }
  if (status === "partial") {
    return { label: "PARTIAL", bg: "rgba(217,181,94,0.18)", border: "#d9b55e", color: "#f2deb3" };
  }
  return { label: "UNVERIFIED", bg: "rgba(142,125,98,0.18)", border: "#8e7d62", color: "#d6c7af" };
}

function ensureVerificationToggles() {
  if (dom.togglesWrap && dom.toggleUnverified && dom.toggleCandidates && dom.toggleSuperseded) {
    return;
  }

  // Lives inside the depth control so it flows below the buttons. A fixed
  // position at top:130px was the same coordinate the depth control occupies,
  // so the two checkboxes sat on top of the depth 1-5 buttons and hid them.
  const wrap = document.createElement("div");
  wrap.id = "verification-toggles";
  const depthExpandCtrl = document.getElementById("depth-expand-ctrl");
  if (!depthExpandCtrl) {
    wrap.style.position = "fixed";
    wrap.style.top = "180px";
    wrap.style.left = "32px";
    wrap.style.zIndex = "20";
    wrap.style.display = "flex";
    wrap.style.flexDirection = "column";
    wrap.style.gap = "6px";
  }

  const makeToggle = (labelText) => {
    const label = document.createElement("label");
    label.style.display = "flex";
    label.style.alignItems = "center";
    label.style.gap = "8px";
    label.style.fontSize = "12px";
    label.style.color = "var(--text-2)";
    label.style.pointerEvents = "auto";

    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = true;
    label.appendChild(checkbox);

    const text = document.createElement("span");
    text.textContent = labelText;
    label.appendChild(text);
    wrap.appendChild(label);
    return checkbox;
  };

  const toggleUnverified = makeToggle("Show Unverified Nodes");
  const toggleCandidates = makeToggle("Show Candidate Nodes");
  toggleCandidates.checked = false;
  // Worded as opting *in* to the estimates: the default is the honest view,
  // and turning this on is a request to see a derived number, not a setting
  // that hides something the reader was entitled to.
  const toggleExactCosts = makeToggle("Also show estimated shares of a parent's total");
  toggleExactCosts.checked = false;
  // Governments reorganise, and nothing here is ever deleted when they do: a
  // replaced unit keeps its id, its description and its sources. The default
  // view is the government as it stands, and this opts in to the ones it has
  // replaced — the same wording logic as the estimates toggle above.
  const toggleSuperseded = makeToggle("Also show units the government has replaced");
  toggleSuperseded.checked = false;

  (depthExpandCtrl || document.body).appendChild(wrap);
  dom.togglesWrap = wrap;
  dom.toggleUnverified = toggleUnverified;
  dom.toggleCandidates = toggleCandidates;
  dom.toggleExactCosts = toggleExactCosts;
  dom.toggleSuperseded = toggleSuperseded;
}

function ensureVerificationLegend() {
  if (!dom.legend || dom.legend.querySelector("[data-verification-legend='true']")) {
    return;
  }

  const title = document.createElement("div");
  title.id = "legend-verification-label";
  title.dataset.verificationLegend = "true";
  title.textContent = "Verification";
  title.style.fontSize = "12px";
  title.style.color = "var(--text-3)";
  title.style.letterSpacing = "0.2em";
  title.style.textTransform = "uppercase";
  title.style.margin = "10px 0 5px";
  dom.legend.appendChild(title);

  const items = [
    ["Verified", "#6fcf97"],
    ["Partial", "#d9b55e"],
    ["Unverified", "#8e7d62"],
    ["Candidate", "#9b8bbd"],
  ];
  // In the same grid as the branch rows, so a dot sits in the same place
  // relative to its words in both keys.
  const grid = document.createElement("div");
  grid.className = "leg-items";
  grid.dataset.verificationLegend = "true";
  items.forEach(([labelText, color]) => {
    const row = document.createElement("div");
    row.className = "leg-item";
    row.dataset.verificationLegend = "true";
    row.innerHTML = `<span>${labelText}</span><div class="leg-dot" style="background:${color}"></div>`;
    grid.appendChild(row);
  });
  dom.legend.appendChild(grid);
}

// --- Lenses. A lens is a question the picture answers (graph.js LENSES):
// Structure is the branch-hue drawing, and the other three recolour every
// node from one published field — verification status, the kind of pay
// claim, cost_status — with a key that says what each colour is. The key
// swaps with the lens; the branch key and the verification key come back
// under Structure. Only the picture changes: the panel's rules decide every
// figure as before, and the lens is remembered per browser like the toggles.
const LENS_KEYS = { Digit1: "structure", Digit2: "money", Digit3: "evidence", Digit4: "pay", Digit5: "whole" };

const LENS_LEGENDS = {
  structure: null,
  money: {
    label: "Money",
    note: "Size is the figure's magnitude (fourth root, not to scale), negative figures included. Estimates take a colour and a size only with the estimates box ticked. A negative measured figure is the Treasury's own net: receipts exceed outlays.",
    items: [
      ["Measured — a Treasury line names it", "#EDD27E"],
      ["A statement accounting line, or a negative net", "#8AA0B0"],
      ["Estimate, shown because you asked", "#8C7A44"],
      ["No figure — every post, and the estimates withheld", "#5E636E"],
    ],
  },
  evidence: {
    label: "Evidence",
    note: "Colour is the verification status. A bright edge means the parent's own page or an official list places the child; a dark edge means nothing checked it.",
    items: [
      ["Verified — two official documents", "#4FBF8C"],
      ["Partial — not enough for verified", "#E0A83C"],
      ["Checked, not found", "#E06A4F"],
      ["Page could not be read", "#9A86CF"],
      ["No page confirms it — reason recorded", "#B7A9DC"],
      ["No source recorded", "#6E7079"],
      ["Treasury accounting line", "#8AA0B0"],
    ],
  },
  // Whole keeps the branch key: the colours are Structure's. `items: null`
  // says so to applyLens.
  whole: {
    label: "Branch",
    items: null,
    note: "Every node except units the government has replaced and what is filed beneath them (tick the box to include them), laid out as one sphere: the Constitution at the centre, units inside, posts on the surface, each branch and the Executive's two sectors a patch of their own, the crust in relief so the branch with the most nodes stands farthest out. Drag to turn it; it turns itself when left alone. A patch's size and height are this graph's depth of curation, not the government's size; the caption over a patch carries its measured figure where a record states one.",
  },
  pay: {
    label: "Pay claim",
    note: "Posts only — a unit has no salary and is drawn grey. The badge under a post gives the figure with the claim it is; never a cost.",
    items: [
      ["Stated for the office (statute, Schedule)", "#EDD27E"],
      ["Stated for one incumbency (Plum, roster)", "#D4B25A"],
      ["A range, not a rate", "#A8893F"],
      ["Not on a federal pay schedule", "#7A8A99"],
      ["No pay figure — the badge says why", "#9A6F7C"],
      ["Unit — no salary", "#5E636E"],
    ],
  },
};

function ensureLensLegend() {
  if (!dom.legend || dom.legend.querySelector("[data-lens-legend='true']")) {
    return;
  }
  const grid = document.createElement("div");
  grid.className = "leg-items";
  grid.id = "legend-lens-items";
  grid.dataset.lensLegend = "true";
  setShown(grid, false);
  dom.legend.appendChild(grid);
}

// The key's rows are laid out by an author `display` rule, which beats the
// `hidden` attribute's own style, so both are set.
function setShown(element, shown) {
  element.hidden = !shown;
  element.style.display = shown ? "" : "none";
}

function applyLens(name, { persist = true } = {}) {
  const lens = name in LENS_LEGENDS ? name : "structure";
  if (state.graph && typeof state.graph.setLens === "function") {
    state.graph.setLens(lens);
  }
  document.querySelectorAll(".lens-btn").forEach((button) => {
    const active = button.dataset.lens === lens;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  });
  const note = document.getElementById("lens-note");
  const legend = LENS_LEGENDS[lens];
  if (note) {
    note.textContent = legend ? legend.note : "Branch hue, uniform size. The default drawing.";
  }
  if (dom.legend) {
    ensureLensLegend();
    const label = document.getElementById("legend-label");
    const branchItems = dom.legend.querySelector(".leg-items:not([data-lens-legend]):not([data-verification-legend])");
    const lensItems = document.getElementById("legend-lens-items");
    const verificationRows = dom.legend.querySelectorAll("[data-verification-legend='true']");
    // The lens's note is under the lens buttons (#lens-note); the key does
    // not print it a second time.
    const ownKey = Boolean(legend && legend.items);
    if (label) label.textContent = legend ? legend.label : "Branch";
    if (branchItems) setShown(branchItems, !ownKey);
    verificationRows.forEach((row) => setShown(row, !legend));
    if (lensItems) {
      if (ownKey) {
        lensItems.innerHTML = legend.items
          .map(([text, color]) => `<div class="leg-item"><span>${text}</span><div class="leg-dot" style="background:${color}"></div></div>`)
          .join("");
      }
      setShown(lensItems, ownKey);
    }
  }
  if (persist) {
    // Whole is a request to load the entire tree, not a way of reading it;
    // a reload comes back to Structure rather than expanding 5,510 nodes
    // before the reader has asked.
    writeStoredPrefs({ lens: lens === "whole" ? "structure" : lens });
  }
  // Whole asks for everything: load the rest of the tree (a no-op when it
  // is already loaded) and, when that finishes, frame all of it.
  if (lens === "whole" && state.graph && typeof state.graph.frameWhole === "function" && dom.btnExpandAll) {
    // A limit left by "Expand to depth N" would draw a few dozen nodes of it.
    releaseAutoDepth();
    expandProgressively(Infinity);
  }
}

function isTypingTarget(target) {
  if (!target || !(target instanceof Element)) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
}

function bindLensControls() {
  document.querySelectorAll(".lens-btn").forEach((button) => {
    button.addEventListener("click", () => applyLens(button.dataset.lens));
  });
  // Keys 1–4, when the reader is not typing and holds no modifier, so the
  // search box and the browser's own shortcuts keep theirs.
  document.addEventListener("keydown", (event) => {
    if (event.metaKey || event.ctrlKey || event.altKey || isTypingTarget(event.target)) return;
    const lens = LENS_KEYS[event.code];
    if (!lens) return;
    event.preventDefault();
    applyLens(lens);
  });
}

// "The parent's official page lists it" is exactly the claim, and no more:
// a page can list partner agencies too, so this never says "reports to".
// Every one of the 5,170 descriptions is prose from the base graph with no
// citation behind it. It reads as fact, so it has to say what it is — the
// same way a cost says "estimate" and a source box says "no source
// recorded". A cluster's text is written by this UI and is not a claim; a
// candidate's text came from a crawler record and is labelled there.
// What OPM's number is, and is not. The coverage sentence is the data
// dictionary's own; the disagreement line exists because the two figures are
// usually measuring different populations, not because one is wrong.
// What a chamber paid out for a committee's account, from its own report:
// the House's quarterly Statement of Disbursements or the Senate's semiannual
// Report of the Secretary. Its report's name and period head the row, because
// the two chambers' figures cover different stretches of time and neither is
// the Treasury's year to date.
function disbursementReportLabel(block) {
  return block.chamber === "senate"
    ? "Report of the Secretary of the Senate"
    : "House Statement of Disbursements";
}

function disbursementPeriodLabel(block) {
  const period = block.period || {};
  const fmt = (iso) => {
    const date = new Date(`${iso}T00:00:00Z`);
    return Number.isNaN(date.getTime())
      ? String(iso || "")
      : date.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
  };
  return `${fmt(period.start)} – ${fmt(period.end)}`;
}

// The block sits on a committee, or — since 2026-10-20 — on one of the
// House's own officer offices (`unitKind: house_officer_office`), whose
// organisation the House's statement prints under the officer's title. The
// sentence names which it is; the claim is the same shape either way.
function disbursementUnitWord(block) {
  return block.unitKind === "house_officer_office" ? "office" : "committee";
}

// The accounts a Combined Statement figure is read from, in words: one account
// the chapter prints, or the sum of the N it prints for the unit.
function combinedAccountsPhrase(block) {
  const count = Number(block.componentCount) || 0;
  return count > 1
    ? `the sum of the ${count} accounts the Treasury prints for this unit`
    : "the net outlays the Treasury prints for this unit's account";
}

// What a Combined Statement figure is, said once for the headline note and the
// provenance line (combined_statement.py, CURATION.md Sec 22.8).
function combinedStatementSentence(block) {
  const document = block.document && typeof block.document === "object" ? block.document : {};
  const components = Array.isArray(block.components) ? block.components : [];
  const parts = [];
  parts.push(`The Treasury's Combined Statement of Receipts, Outlays, and Balances (${document.edition || blockFiscalYear(block.fiscalYear)}, ${document.chapterSection || "its"} chapter) prints net outlays of `);
  parts.push(components.map((c) => `${formatSignedCents(c.amount)} for "${c.account}"`).join(" and "));
  parts.push(components.length > 1
    ? `; it prints no single figure for the unit, so ${formatSignedCents(block.amount)} is their sum, which this project added up. `
    : ". ");
  parts.push(`That is every account the chapter prints for this unit; which accounts are this unit's is a reviewed identification: ${block.matchBasis || "a reviewed row"} `);
  const scale = block.scaleReconciliation && typeof block.scaleReconciliation === "object" ? block.scaleReconciliation : {};
  if (scale.chapterTotal && scale.statementLine) {
    parts.push(`The chapter states no scale in words; its total, ${scale.chapterTotal.amountRaw}, equals the September Monthly Treasury Statement's line for the same branch to the cent, which is what establishes these figures as whole dollars. `);
  }
  const section = block.treasurySection && typeof block.treasurySection === "object" ? block.treasurySection : {};
  if (section.filedInAnotherSection && section.note) parts.push(`${section.note} `);
  parts.push(`It is a completed fiscal year's net outlays on the Treasury's own basis — not the current year this graph measures, not the estimate above, and not the cost. `);
  return parts.join("");
}

function disbursementSentence(block) {
  const chamber = block.chamber === "senate" ? "the Senate" : "the House";
  const report = block.chamber === "senate"
    ? "the Report of the Secretary of the Senate"
    : "the House's Statement of Disbursements";
  const unit = disbursementUnitWord(block);
  const names = (block.listedNames || []).map((name) => `"${name}"`).join(" and ");
  const parts = [];
  if (unit === "office") {
    parts.push(`This is what ${chamber} paid out for this officer's own organisation over ${disbursementPeriodLabel(block)}: `);
  } else {
    parts.push(`This is what ${chamber} paid out for the committee's office over ${disbursementPeriodLabel(block)}: `);
  }
  parts.push(`$${Math.round(block.amount).toLocaleString()}, from ${report}, which lists the ${unit} as ${names}. `);
  const count = Number(block.componentCount) || 0;
  if (count > 1) {
    const piece = block.chamber === "senate"
      ? "funding resolution"
      : (unit === "office" ? "office-totals line, each closing a run of programs" : "office and program");
    parts.push(`The report prints no single total for the ${unit}; the figure is the sum of the ${count} totals it prints, one per ${piece}, which this project added up. `);
  }
  if (block.matchRule === "reviewed_row" && block.matchBasis) {
    parts.push(`The report's name for the ${unit} differs from the graph's; the identification is a reviewed one: ${block.matchBasis} `);
  }
  if (block.signConvention && (block.components || []).some((c) => typeof c.amount === "number" && c.amount < 0)) {
    parts.push(`${block.signConvention} `);
  }
  if (block.caveat) parts.push(`${block.caveat} `);
  parts.push(`It is cash paid out for the ${unit}'s account over that period — not the Treasury's net outlays, not the estimate above, and not the cost. `);
  return parts.join("");
}

function renderHeadcountProvenance(data) {
  let line = document.getElementById("info-headcount-provenance");
  if (!line && dom.infoStats) {
    line = document.createElement("div");
    line.id = "info-headcount-provenance";
    line.style.fontSize = "12px";
    line.style.color = "var(--text-3)";
    line.style.letterSpacing = "0.06em";
    line.style.margin = "2px 0 8px";
    dom.infoStats.insertAdjacentElement("afterend", line);
  }
  if (!line) return;
  const source = data.employeesOfficialSource;
  const hasHeadcount = source && typeof source === "object" && typeof data.employeesOfficial === "number";
  const fileA = data.usaspendingOutlays;
  const hasFileA = fileA && typeof fileA === "object" && typeof fileA.amount === "number";
  const audited = data.auditedNetCost;
  const hasAudited = audited && typeof audited === "object" && typeof audited.netCostUsd === "number";
  const omb = data.ombBudget;
  const hasOmb = omb && typeof omb === "object"
    && (typeof omb.outlays === "number" || typeof omb.budgetAuthority === "number");
  line.replaceChildren();
  const add = (text) => line.appendChild(document.createTextNode(text));
  if (hasAudited) {
    // The only figure in this project an auditor outside the reporting agency
    // has checked — and still not this unit's cost. Accrual, for a year that
    // has ENDED, where the cost above is cash for the year to date. Both dates
    // are printed rather than one, so the two cannot be read as the same thing.
    add(`Treasury's audited Statement of Net Cost reports a net cost of $${Math.round(audited.netCostUsd).toLocaleString()} for "${audited.agencyName}" for fiscal year ${audited.fiscalYear}, ended ${audited.statementDate}`);
    if (typeof audited.grossCostUsd === "number" && typeof audited.earnedRevenueUsd === "number") {
      add(` (gross cost $${Math.round(audited.grossCostUsd).toLocaleString()} less earned revenue $${Math.round(audited.earnedRevenueUsd).toLocaleString()})`);
    }
    add(". That is accrual accounting for a completed year — what the unit's programmes cost to run — and the figure above it is cash out of the door for the year to date. Different basis, different period; neither is the other. ");
  }
  if (hasOmb) {
    // Two things a reader must know before reading these figures, and the
    // publisher says both: the year is the last one that has FINISHED (the
    // later columns of that file are the President's request, which this
    // project never publishes), and OMB's totals are only "generally
    // consistent with" the Treasury statement the cost above comes from.
    const unit = omb.level === "bureau"
      ? `"${omb.listedBureau}", the bureau OMB files under "${omb.listedAgency}"`
      : `"${omb.listedAgency}"`;
    const rows = (omb.outlayAccountRows || 0) + (omb.budgetAuthorityAccountRows || 0);
    // OMB prints NO total row in this database: every row is a budget account.
    // So this figure is not something the publisher states about the unit, it
    // is a sum over the rows it files under it, and saying so — with the row
    // count — is the difference between a citation and an attribution.
    add(`These are not figures OMB prints for ${unit}: that database has no total row, so each is the sum of the ${rows ? rows.toLocaleString() + " " : ""}account rows OMB files under it, for fiscal year ${omb.fiscalYear} — the last completed year in the package. The later years in it are the President's request and are not published here. `);
    if (omb.netQuote) add(`OMB reports these "${omb.netQuote.replace(/^Budget authority and outlay amounts are /, "")}" `);
    if (typeof omb.outlays === "number" && omb.outlays < 0) {
      add(`— which is why the figure is negative here: this unit collects more than it spends. `);
    }
    if (omb.treasuryQuote) add(`OMB says of its own totals: "${omb.treasuryQuote}", and that the two differ by reporting and classification corrections made after the Treasury published, and by conceptual differences between the two. `);
    if (omb.rowSelection) add(`The sum is over ${omb.rowSelection}. `);
    if (omb.precisionNote) add(`The figures are the publisher's thousands; OMB states that "detail below millions is not available", so they are exact to the million and no further. `);
  }
  if (hasFileA) {
    // A different measure from the cost above it, and said so in the same
    // breath: File A is gross, before the offsetting collections the Treasury
    // statement nets off, and year-to-date rather than a period the Treasury
    // line reports. The figure is the API's own, for the name it prints.
    const fetched = fileA.retrievedAt
      ? new Date(fileA.retrievedAt).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })
      : null;
    const where = fileA.level === "bureau"
      ? `bureau "${fileA.bureauId}" of toptier ${fileA.toptierCode}`
      : `toptier ${fileA.toptierCode}`;
    add(`USAspending's File A reports gross outlays of $${Math.round(fileA.amount).toLocaleString()} for "${fileA.apiName}" (${where}) for FY${fileA.fiscalYear} through ${fileA.periodAsOf}`);
    if (fetched) add(`, fetched ${fetched}`);
    add(". ");
    // When the API spells the unit differently, say so rather than leaving a
    // reader to wonder why the quoted name is not the one above it. The basis
    // is the recorded reason the two names are taken to be one unit.
    if (fileA.nameAlias && typeof fileA.nameAlias === "object") {
      add(`USAspending spells this unit differently from the graph — "${fileA.nameAlias.apiName}" against "${fileA.nameAlias.graphName}". ${fileA.nameAlias.basis} Because that match rests on a recorded alias rather than on the two names agreeing, this figure is held to the weaker grade. `);
    }
    add("This is a gross, year-to-date figure from a different system than the Treasury statement's net line; it is shown beside the cost and is not the cost. ");
  }
  const disbursed = data.committeeDisbursements;
  if (disbursed && typeof disbursed === "object" && typeof disbursed.amount === "number") {
    add(disbursementSentence(disbursed));
  }
  const combinedBlock = data.combinedStatementOutlays;
  if (combinedBlock && typeof combinedBlock === "object" && typeof combinedBlock.amount === "number") {
    add(combinedStatementSentence(combinedBlock));
  }
  if (!hasHeadcount) return;
  const on = source.checkedAt
    ? new Date(source.checkedAt).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })
    : null;
  add(`${headcountSourceSentence(source)} lists ${data.employeesOfficial.toLocaleString()} for "${source.listedName}"`);
  if (source.level === "subagency" && source.agencyCode) add(` (a sub-agency of ${source.agencyCode})`);
  if (on) add(`, fetched ${on}`);
  add(". ");
  if (source.coverage) add(`Coverage: ${source.coverage} `);
  if (source.source === "opm_fwd_employment") {
    add("OPM's Data Sources page lists what the dataset excludes, among them the U.S. Postal Service and the intelligence agencies. ");
  }
  if (source.components && source.components.length > 1) {
    add(`The figure is the sum of ${source.components.length} rows the file lists under this agency. `);
  }
  if (source.outsideStatedCoverage) {
    add(source.source === "opm_fwd_employment"
      ? "This unit sits outside the Executive Branch and OPM's Data Sources page does not list it among the legislative and judicial bodies the dataset includes, so the number may not describe it at all. "
      : "This unit sits outside the Executive Branch the file says it covers, so the number may not describe it at all. ");
  }
  if (source.listedAsIncludedOutsideExecutive) {
    add(`This unit sits outside the Executive Branch, and OPM's Data Sources page lists it ("${source.listedAsIncludedOutsideExecutive}") among the legislative and judicial bodies the dataset includes. `);
  }
  if (source.subtreeRecordsExceedIt) {
    add(`Units beneath this one already account for ${source.subtreeRecordsExceedIt.toLocaleString()} in the same file, so this figure does not cover its own subtree. `);
  }
  if (data.employees) {
    add(`The figure above it is prose from the base graph with no citation, and the two often count different populations — OPM counts the federal civilian employees its coverage sentence above describes, not uniformed members or contractors. Neither is corrected against the other.`);
  }
}

// The official headcount comes from one of two OPM tables: Federal Workforce Data (the headline since
// 2026-11-03) or, where FWD names no unit of that name, FedScope's March 2025 table. The wording follows
// the record's own source, never a constant, so a node never names one table under the other's figure.
function headcountSourceLabel(source) {
  return source && source.source === "opm_fwd_employment" ? "OPM Federal Workforce Data" : "OPM FedScope";
}

function headcountSourceSentence(source) {
  return source && source.source === "opm_fwd_employment"
    ? "OPM's Federal Workforce Data status file"
    : "OPM's FedScope employment file";
}

function renderCountProvenance(data) {
  let line = document.getElementById("info-count-provenance");
  if (!line && dom.infoStats) {
    line = document.createElement("div");
    line.id = "info-count-provenance";
    line.style.fontSize = "12px";
    line.style.color = "var(--text-3)";
    line.style.letterSpacing = "0.06em";
    line.style.margin = "2px 0 8px";
    dom.infoStats.insertAdjacentElement("afterend", line);
  }
  if (!line) return;
  line.replaceChildren();
  const add = (text) => line.appendChild(document.createTextNode(text));
  if (data.childrenIncomplete) {
    const missing = Number(data.statedChildCount) - Number(data.carriedChildCount);
    add(
      `This node's own name states ${Number(data.statedChildCount).toLocaleString()}; the graph carries ` +
      `${Number(data.carriedChildCount).toLocaleString()}. The other ${missing.toLocaleString()} are not in this graph at all, ` +
      "so every figure beneath is for the ones shown and nothing here estimates the rest.",
    );
    return;
  }
  const represents = data.representsPosts;
  if (represents && typeof represents === "object") {
    if (represents.kind === "exact") {
      add(`Its name states that it stands for ${represents.count} posts of this title, drawn as one node. `);
    } else if (represents.kind === "range") {
      add(`Its name states that it stands for ${represents.low} to ${represents.high} posts of this title, drawn as one node. `);
    } else {
      add(`Its name states that it stands for several posts of this title ("${represents.as_written}") without saying how many, and no number is invented here. `);
    }
    // What the figure above actually is decides this sentence. An apportioned
    // share or a measured total is the group's; a rate of basic pay is one
    // post's, and calling that "for the group" is false in the other
    // direction. Nine published nodes said exactly that — five State
    // department offices, the Deputy Solicitor General (×4) and two Deputy
    // Assistant Attorney General nodes — each printing a single archive
    // rate under a sentence calling it the group's.
    const perPost = showsPayInsteadOfCost(data);
    if (perPost) {
      // Only what was actually read. An earlier version of this sentence said
      // "each of the 2 to 4 would be paid separately", which the archive does
      // not state: for the Western Hemisphere Affairs Deputy Assistant
      // Secretary it carries four rows at three different figures, and the
      // rate shown is the one its standing listings agree on. What the other
      // posts are paid is not in the file.
      const listing = data.positionListing || {};
      const rows = Number(listing.incumbencies) || 0;
      const from = listing.valuesFrom === "standing_listings"
        ? "the listings still standing when it closed"
        : "a past incumbency";
      add(
        "The rate above is one post's rather than the group's: it is what " +
        `the archive reports for ${from}` +
        (rows ? ` (${rows} row${rows === 1 ? "" : "s"} under this title here)` : "") +
        ", and it does not say what the other posts of this title are paid.",
      );
    } else {
      add("Any figure above is for the group, not for one holder.");
    }
  }
}

function renderPositionListing(data) {
  let line = document.getElementById("info-position-listing");
  if (!line && dom.infoStats) {
    line = document.createElement("div");
    line.id = "info-position-listing";
    line.style.fontSize = "12px";
    line.style.color = "var(--text-3)";
    line.style.letterSpacing = "0.06em";
    line.style.margin = "2px 0 8px";
    dom.infoStats.insertAdjacentElement("afterend", line);
  }
  if (!line) return;
  const listing = data.positionListing;
  if (!listing || typeof listing !== "object") {
    line.replaceChildren();
    return;
  }
  line.replaceChildren();
  const add = (text) => line.appendChild(document.createTextNode(text));
  const on = listing.checkedAt
    ? new Date(listing.checkedAt).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })
    : null;
  add(`OPM's PLUM archive — ${listing.edition}${on ? `, fetched ${on}` : ""} — lists "${listing.listedTitle}"`);
  if (listing.listedOrganization) add(` under ${listing.listedOrganization}`);
  if (listing.status) add(`, recorded as ${String(listing.status).toLowerCase()} when the archive closed`);
  add(". ");
  if (listing.appointmentType) add(`Appointment type ${listing.appointmentType}. `);
  // Pay, as the archive states it and no further. The column it comes from
  // holds two different things — a rank ("IV", "15") and, for 983 rows, a
  // rate of basic pay ("$225,700") — so a dollar figure is never printed as
  // a level. The archive itself never converts a level into a rate; where
  // the block below shows one, it comes from a second document and says so.
  if (listing.payPlan) add(`Pay plan ${listing.payPlan}`);
  if (listing.payLevel) {
    add(`${listing.payPlan ? ", " : ""}${listing.payPlan === "EX" ? "Executive Schedule level" : "level or grade"} ${listing.payLevel}`);
    add(". The archive gives the rank, not a rate of pay. ");
  } else if (listing.payPlan) {
    add(". ");
  }
  if (typeof listing.reportedPay === "number") {
    add(`It reports basic pay of ${listing.reportedPayText || `$${listing.reportedPay.toLocaleString()}`} for that period — not this unit's cost, and not necessarily what the post pays now. `);
  }
  if (listing.valuesFrom === "past_incumbencies") {
    add("Those details come from a past incumbency, not a standing listing. ");
  }
  add("It is a record of that period and says nothing about who holds this post now.");
  // The table rate and the range hang off the document that supplied the
  // level. Where that was the current export, they are printed in its block
  // below; a node the archive never listed would otherwise lose them.
  if (!levelSourceIsCurrent(data.positionPayRate)) renderTableRate(data, add);
  if (!levelSourceIsCurrent(data.positionGradePay) && !levelSourceIsVacancy(data.positionGradePay)) renderGradePay(data, add);
  renderTierPay(data, add);
}

// A range whose grade comes from USAJOBS vacancy announcements
// (positionVacancyListing) is printed in that listing's own block.
function levelSourceIsVacancy(block) {
  if (!block || typeof block !== "object") return false;
  return Boolean(block.listingSource && block.listingSource.source === "usajobs_vacancy_announcements");
}

function levelSourceIsCurrent(block) {
  if (!block || typeof block !== "object") return false;
  const source = (block.levelSource && block.levelSource.source) || (block.listingSource && block.listingSource.source) || "";
  return source === "opm_plum_current_export";
}

// The base-pay RANGE a salary table states for the pay plan or grade the
// archive reports: a General Schedule grade's step 1 to step 10, or the SES /
// SL-ST pay system's minimum and maximum. Rendered inside the listing block,
// beside the pay plan it was looked up for, exactly as the table rate above
// is. A range is never a rate: the sentence says which grade, which year,
// that it is base pay before locality, and that it is neither the unit's
// cost nor necessarily what the post pays now.
function gradePayOf(node) {
  const pay = node.positionGradePay;
  if (!pay || typeof pay !== "object") return null;
  return typeof pay.minimum === "number" && typeof pay.maximum === "number" ? pay : null;
}

function formatGradeRange(pay) {
  return `$${Math.round(pay.minimum).toLocaleString()} – $${Math.round(pay.maximum).toLocaleString()}`;
}

// A pay-schedule TIER band. Same shape as a grade range and a different
// claim: the VA's Title 38 schedule names the job title outright and states
// the bounds within which an appointment may be set, so the sentence has to
// say "range" and has to say that the schedule publishes no rate for anyone.
function tierPayOf(node) {
  const pay = node.positionTierPay;
  if (!pay || typeof pay !== "object") return null;
  return typeof pay.minimum === "number" && typeof pay.maximum === "number" ? pay : null;
}

// The same field from a second schedule: the U.S. Attorneys' AD pay plan
// chart (doj_ad_pay.py), whose first table is headed with the title it pays.
// Its sentence names the grades, says the bounds are BEFORE locality pay, names
// the second table it does not include, and quotes the salary page.
function isAdPlanBand(pay) {
  return Boolean(pay) && pay.source === "doj_usao_ad_pay_plan";
}

function renderAdPlanBand(pay, add) {
  const range = formatGradeRange(pay);
  add(` Separately, ${pay.sourceLabel || "an official pay chart"} prints, under the table headed "${pay.table}", grades ${pay.gradeLow} to ${pay.gradeHigh}: from ${range} a year, base pay before locality pay ("${String(pay.effectiveText || "").trim()}").`);
  add(" That is a RANGE, not a rate: the chart states the bounds of each grade, the grade depends on years of experience, and it publishes no figure for any holder. It is not this unit's cost.");
  if (pay.scopeNote) add(` ${String(pay.scopeNote).trim()}`);
  add(" This post is matched to that title by a reviewed row naming this node, not by the chart naming it; the chart names the title only.");
  add(holdersSentence(pay));
  add(payDocumentsSentence(pay));
  const plan = pay.planDocument && typeof pay.planDocument === "object" ? pay.planDocument : null;
  if (plan && plan.quote) add(` The salary page's own words: "${String(plan.quote).trim()}"${plan.temporaryPromotionQuote ? ` "${String(plan.temporaryPromotionQuote).trim()}"` : ""}`);
  if (pay.quote) add(` The chart's own words: "${String(pay.quote).trim()}"`);
}

function renderTierPay(data, add) {
  const pay = tierPayOf(data);
  if (!pay) return;
  if (isAdPlanBand(pay)) {
    renderAdPlanBand(pay, add);
    return;
  }
  const range = `$${Math.round(pay.minimum).toLocaleString()} – $${Math.round(pay.maximum).toLocaleString()}`;
  add(` Separately, ${pay.sourceLabel || "an official pay schedule"} place "${pay.coverageTitle}" in tier ${pay.tier}, ${range} a year (${pay.effectiveText || pay.effective}).`);
  add(" That is a RANGE, not a rate: the schedule states the bounds within which an appointment may be set and does not publish what any holder is paid. It is not this unit's cost.");
  if (pay.matchRule === "office_scoped_to_its_own_parent") {
    add(` This post is matched to that title by its own name and the network it sits under, not by the schedule naming this node; the schedule names the title only.`);
  } else {
    add(` This post is matched to that title by its own name and the parent it sits under, not by the schedule naming this node; the schedule names the title only.`);
  }
  add(holdersSentence(pay));
  add(payDocumentsSentence(pay));
  if (pay.quote) add(` The schedule's own words: "${String(pay.quote).trim()}"`);
}

function renderGradePay(data, add) {
  const pay = gradePayOf(data);
  if (!pay) return;
  const year = pay.effective ? String(pay.effective).slice(0, 4) : "";
  if (pay.kind === "general_schedule_grade") {
    add(` Separately, OPM's ${pay.table} states ${formatGradeRange(pay)} as the base General Schedule range for grade ${pay.grade} in ${year}, before locality pay; not this unit's cost and not necessarily what the post pays now.`);
    add(" That is a range, not a rate: the table prints ten steps for the grade and does not say which step this post is at, and every General Schedule employee in the fifty states receives a locality adjustment on top of the base rate that this table does not state.");
  } else {
    const system = pay.kind === "senior_executive_service" ? "Senior Executive Service" : "Senior-Level / Scientific or Professional";
    add(` Separately, OPM's ${pay.table} states the ${system} pay system's range for ${year} as ${formatGradeRange(pay)}; not this unit's cost and not necessarily what the post pays now.`);
    const rows = Array.isArray(pay.rows) ? pay.rows : [];
    for (const row of rows) {
      if (row && typeof row.minimum === "number" && typeof row.maximum === "number") {
        add(` The table's own row: "${row.label}" — $${Math.round(row.minimum).toLocaleString()} to $${Math.round(row.maximum).toLocaleString()}.`);
      }
    }
    add(" The archive does not say which kind of agency employs the post, so both rows are shown; a band is not a rate, and the table names no post.");
  }
  const planFromCurrent = pay.listingSource && pay.listingSource.source === "opm_plum_current_export";
  if (levelSourceIsVacancy(pay)) {
    // The grade comes from USAJOBS vacancy announcements for the title
    // family, not from a report of this post; the block's own sentence says
    // how many, and that the range is nobody's pay.
    if (pay.vacancyStatement) add(` ${pay.vacancyStatement}`);
    add(" The grade is what the announcements state for vacancies of this title at other facilities; none names this post, and their own salaries, which carry a duty station's locality pay, are not shown.");
  } else {
    add(planFromCurrent
      ? " Two documents, not one: the pay plan is the current PLUM export's listing of this post as it stands, and the range is from OPM's salary table for that pay plan; the export prints no rate for this row."
      : " Two documents, not one: the pay plan is the archive's record of a period that ended, and the range is from a table that took effect afterwards.");
  }
  add(payDocumentsSentence(pay));
  const notes = Array.isArray(pay.footnotes) ? pay.footnotes.filter((n) => String(n || "").trim()) : [];
  for (const note of notes) add(` The table's own note: "${String(note).trim()}"`);
}

// The salary table's rate for the level the archive reports. Deliberately
// rendered here, inside the listing block, rather than only in the cost block:
// this element is drawn whatever the estimates toggle says, and the claim only
// makes sense beside the level it was looked up from. Text nodes throughout —
// the footnote is verbatim text from a fetched OPM page, and this file has no
// escaping helper (its convention is replaceChildren + createTextNode).
function renderTableRate(data, add) {
  const rate = data.positionPayRate;
  if (!rate || typeof rate !== "object" || typeof rate.amount !== "number") return;
  const printed = rate.rateText || `$${rate.amount.toLocaleString()}`;
  // Only the leading "Effective" is lowercased to join the sentence; the month
  // keeps the capitalisation the page prints, because this is quoted text.
  const when = rate.effectiveText ? `, ${String(rate.effectiveText).replace(/^Effective\b/, "effective")}` : "";
  add(` Separately, OPM's ${rate.table}${when}, pays ${printed} for ${rate.amountScope}.`);
  // The whole point of the module: two documents, and the join is weaker than
  // either. Neither half is allowed to be read as the other. Which document
  // supplied the level is the record's own `levelSource.source`: the
  // archive of a period that ended, or the current export.
  const levelFromCurrent = rate.levelSource && rate.levelSource.source === "opm_plum_current_export";
  add(levelFromCurrent
    ? " That is two documents, not one — the level is the current PLUM export's listing of this post as it stands, and the rate is from OPM's salary table for that level; the export itself prints no rate for this row, so this is a table's figure for a rank, not a figure for the post."
    : " That is two documents, not one — the level is the archive's record of a period that ended, and the rate is from a table that took effect afterwards, so neither says what this post pays whoever holds it now.");
  add(" A rate of basic pay is also not this unit's cost: it excludes benefits, and it is not a share of federal outlays, which is what every other figure in this graph means.");
  add(payDocumentsSentence(rate));
  const notes = Array.isArray(rate.footnotes) ? rate.footnotes.filter((n) => String(n || "").trim()) : [];
  for (const note of notes) add(` The table's own note: "${String(note).trim()}"`);
}

// The Executive Schedule rate CURRENT LAW sets for this post. Its own block,
// because it needs no PLUM listing to hang off: 5 U.S.C. 5312-5316 names the
// office itself, so this is published on nodes the archive never reported —
// the Secretary of State, the Attorney General, the Secretary of Defense, none
// of which carried any pay evidence before 2026-09-18.
//
// It is still two documents, and the sentence says so. What is different from
// the block above is which document supplies the level: current law naming an
// office, rather than an archive recording who held it between 2021 and 2025.
function renderSchedulePay(data) {
  let line = document.getElementById("info-schedule-pay");
  if (!line && dom.infoStats) {
    line = document.createElement("div");
    line.id = "info-schedule-pay";
    line.style.fontSize = "12px";
    line.style.color = "var(--text-3)";
    line.style.letterSpacing = "0.06em";
    line.style.margin = "2px 0 8px";
    dom.infoStats.insertAdjacentElement("afterend", line);
  }
  if (!line) return;
  const pay = data.positionSchedulePay;
  if (!pay || typeof pay !== "object" || typeof pay.amount !== "number") {
    line.replaceChildren();
    return;
  }
  line.replaceChildren();
  const add = (text) => line.appendChild(document.createTextNode(text));
  const printed = pay.rateText || `$${pay.amount.toLocaleString()}`;
  const when = pay.effectiveText ? `, ${String(pay.effectiveText).replace(/^Effective\b/, "effective")}` : "";
  add(`${pay.citation || "The United States Code"} places this post at Executive Schedule level ${pay.payLevel}, naming it "${pay.statutoryTitle}". OPM's ${pay.table}${when}, pays ${printed} for ${pay.amountScope}.`);
  // Which office in which body. Not decoration: the Code writes "General
  // Counsel of the Department of Agriculture" where this graph writes
  // "General Counsel", and 84 nodes here carry that name. The organisation is
  // half of what says which one the statute meant, so the panel prints it and
  // never lets the reader assume the title alone picked this node.
  if (pay.scopedOffice && pay.scopedOrganisation) {
    add(` The Code writes that as one title; this graph splits it, so the figure was matched to "${pay.scopedOffice}" as the post of that name directly under ${pay.scopedOrganisation} — the organisation is half of what identifies it, because that title is not unique in this graph.`);
  }
  // A reviewed identification: the Code's title is not this node's name and
  // no matcher could join them, so a second statute says why they are one
  // office. The panel prints the basis and the sentence it rests on, because
  // "Members, Board of Governors" beside a node called "Vice Chair for
  // Supervision" is otherwise a figure with no visible reason.
  const identification = pay.identification && typeof pay.identification === "object" ? pay.identification : null;
  const counted = pay.countedClass && typeof pay.countedClass === "object" ? pay.countedClass : null;
  if (counted) {
    // One office of a COUNTED class: the Code places N offices at one level
    // and names none of them, so the panel says exactly what ties this node
    // to the class — its own name and placement, reviewed — and how many of
    // the N this graph names, and whether a second statute composes the
    // class or names this office itself.
    add(` The Code places that as a class of ${counted.statedPosts} offices at one level and names none of them; this post is priced as one of them because its own name is the class's singular office, "${counted.singular}", and it sits inside ${counted.scopeName || counted.scopeId} — a reviewed membership, re-checked on every build, and this graph names ${counted.membersInGraph} of the ${counted.statedPosts} the Code counts.`);
    if (identification && identification.basisCitation) {
      add(` ${identification.basisCitation} composes the class: "${identification.basisQuote || ""}"${identification.basisCheckedAt ? ` (read ${formatFetchDate(identification.basisCheckedAt)})` : ""}.`);
      if (counted.namedAs) add(` The same section names this office itself: "${counted.namedAs}".`);
      add(" Three documents: the Code places the class and counts it, the composing statute creates the offices, and the table sets the rate.");
    } else {
      add(` No statute composing the class has been read here${identification && identification.basis ? ` (${identification.basis})` : ""}, so this rests on two documents: the Code places the class and counts it, and the table sets the rate.`);
    }
    add(" A statutory rate of basic pay, not what the holder receives: it excludes benefits, any freeze the table notes below, and it is not a share of federal outlays, which is what every other figure in this graph means.");
  } else if (identification && identification.basisInstrument && typeof identification.basisInstrument === "object") {
    // The basis is an instrument the Code prints outside its sections (a
    // Reorganization Plan), read as that one instrument and nothing around it.
    const instrument = identification.basisInstrument;
    add(` That title is not this node's name, and no name match joined them: this is a reviewed identification — ${identification.basis || "recorded without a stated basis"}. The basis is ${instrument.name || "an instrument"}, issued by ${instrument.issuer || "its issuer"} on ${instrument.date || "an unrecorded date"} and printed in ${instrument.printedIn || "the Code"} — ${instrument.kindWords || "not a section of the Code"}. It prints "${identification.basisQuote || ""}"${identification.basisCheckedAt ? ` (read ${formatFetchDate(identification.basisCheckedAt)})` : ""}; the sentence is re-found inside that one instrument on every build.`);
    add(" Three documents: the instrument says which office this post is, the Executive Schedule sets that office's level, and the table sets the rate. It does not depend on who holds the office — but it is a statutory rate of basic pay, not what the holder receives: it excludes benefits, any freeze the table notes below, and it is not a share of federal outlays, which is what every other figure in this graph means.");
  } else if (identification) {
    add(` That title is not this node's name, and no name match joined them: this is a reviewed identification — ${identification.basis || "recorded without a stated basis"}. ${identification.basisCitation || "The basis statute"} prints "${identification.basisQuote || ""}" in its operative text${identification.basisCheckedAt ? ` (read ${formatFetchDate(identification.basisCheckedAt)})` : ""}, and it is re-checked on every build.`);
    add(" Three documents: the basis statute says which office this post is, the Executive Schedule sets that office's level, and the table sets the rate. Current law names the office, so this does not depend on who holds it — but it is a statutory rate of basic pay, not what the holder receives: it excludes benefits, any freeze the table notes below, and it is not a share of federal outlays, which is what every other figure in this graph means.");
  } else {
    add(" Two documents: the statute sets the level and the table sets the rate. Current law names the office, so this does not depend on who holds it — but it is a statutory rate of basic pay, not what the holder receives: it excludes benefits, any freeze the table notes below, and it is not a share of federal outlays, which is what every other figure in this graph means.");
  }
  // Two nodes carry BOTH this block and the archive-derived one above, and
  // both agree. Printed as two silent paragraphs they read as two separate
  // figures; saying it is the same level reached twice is what they are.
  const archive = data.positionPayRate;
  if (archive && typeof archive === "object" && archive.payLevel === pay.payLevel) {
    add(` The block above reaches the same level independently: OPM's archive reported this post at level ${pay.payLevel} during the previous administration, and the Code places it there now. That is one level corroborated by two records, not two separate figures.`);
  }
  // A bench priced from the Code's class title ("Members, Federal Trade
  // Commission"): the level is every member's, and the sweep stamped
  // `holders` from the node's own "(×N)". Without this sentence a Level IV
  // rate beside "Commissioner (×4)" reads as one commissioner's pay.
  if (pay.classTitle === true) {
    add(` The Code's title here is a class title: it places every member of the body at that level, so the figure is not one appointment's.`);
  }
  add(holdersSentence(pay));
  add(payDocumentsSentence(pay));
  const notes = Array.isArray(pay.footnotes) ? pay.footnotes.filter((n) => String(n || "").trim()) : [];
  for (const note of notes) add(` The table's own note: "${String(note).trim()}"`);
}

// A single primary source that names a judicial or congressional seat
// directly and states what it pays — no PLUM-style archive to join it to,
// unlike positionPayRate above. Rendered as its own block so it appears
// whatever the estimates toggle says and whether or not the node also
// carries a PLUM listing (it never does: the archive covers the executive
// branch only).
function renderStatutoryPay(data) {
  let line = document.getElementById("info-statutory-pay");
  if (!line && dom.infoStats) {
    line = document.createElement("div");
    line.id = "info-statutory-pay";
    line.style.fontSize = "12px";
    line.style.color = "var(--text-3)";
    line.style.letterSpacing = "0.06em";
    line.style.margin = "2px 0 8px";
    dom.infoStats.insertAdjacentElement("afterend", line);
  }
  if (!line) return;
  const pay = data.positionStatutoryPay;
  if (!pay || typeof pay !== "object" || typeof pay.amount !== "number") {
    line.replaceChildren();
    return;
  }
  line.replaceChildren();
  const add = (text) => line.appendChild(document.createTextNode(text));
  const printed = pay.rateText || `$${pay.amount.toLocaleString()}`;
  const on = pay.checkedAt
    ? new Date(pay.checkedAt).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })
    : null;
  const seat = pay.memberSeat && typeof pay.memberSeat === "object" ? pay.memberSeat : null;
  if (seat) {
    // An office a Member of Congress holds -- a committee chair or ranking
    // member, a whip, a conference chair -- priced at the SEAT rate of its
    // chamber's row, never at a row naming the office. The basis is the
    // reviewed rule in the pipeline's own words, and the block says the
    // identification is a rule, not a document naming this post.
    add(`PRICED AS A MEMBER'S SEAT, NOT FOR THE OFFICE — ${pay.sourceLabel || "Schedule 6"}${on ? ` (checked ${on})` : ""} prints ${printed} ${memberSeatRowsText(seat, pay)}${pay.year ? ` for ${pay.year}` : ""}. `);
    add(seat.basis || "The holder of this office is a Member of the chamber and Schedule 6 prints no separate rate for it.");
    add(" It is not this unit's cost: basic pay excludes benefits and is not a share of federal outlays.");
  } else if (pay.statesTheOffice === true) {
    // A section of the Code that names the office itself and states its
    // salary (3 U.S.C. 102, the President). Stronger than a tier row, and
    // still a reviewed identification of which node that office is.
    add(`${pay.sourceLabel || "A section of the United States Code"}${on ? ` (checked ${on})` : ""} states that ${pay.office || pay.amountScope || "the office"} receives ${printed}.`);
    add(" The section names the office itself; which node of this graph that office is remains a reviewed identification, so the claim is graded a proxy. It is not this unit's cost: basic pay excludes benefits and is not a share of federal outlays.");
    if (pay.notPublished) add(` ${String(pay.notPublished).trim()}`);
  } else {
    add(`${pay.sourceLabel || "A primary official source"}${on ? ` (checked ${on})` : ""} states that ${pay.amountScope || "this tier"} is paid ${printed}${pay.year ? ` for ${pay.year}` : ""}.`);
    add(" That names a tier or a group of roles, not this specific post by name, so it is one source's own account of what the tier pays — not a second, independent confirmation, and not this unit's cost: basic pay excludes benefits and is not a share of federal outlays.");
  }
  add(holdersSentence(pay));
  add(payDocumentsSentence(pay));
  const quote = String(pay.quote || "").trim();
  if (quote) add(` The source's own words: "${quote}"`);
}

// A figure NO document states. A statutory parity provision names the tier
// this court's judges are paid at; the Judicial Compensation table states what
// that tier pays. Rendered as its own block, and deliberately led by the fact
// that it is a derivation rather than a quotation — every other pay block on
// this site prints a number somebody published, and this one does not.
//
// The owner asked for the level of verification as a percentage saying how
// many documents verify a claim. That is `pay.verification`, and it is printed
// beside `documentsStatingTheFigure` on purpose: two official documents score
// 80% on this project's own source arithmetic, and neither of them states the
// number, which is exactly what a bare percentage would hide.
function derivedPayOf(node) {
  const pay = node.positionDerivedPay;
  if (!pay || typeof pay !== "object" || typeof pay.amount !== "number") return null;
  return pay;
}

function tierReferencePayOf(node) {
  const pay = node.positionTierReferencePay;
  if (!pay || typeof pay !== "object" || typeof pay.amount !== "number") return null;
  return pay;
}

function militaryPayOf(node) {
  const pay = node.positionMilitaryPay;
  if (!pay || typeof pay !== "object" || typeof pay.amount !== "number") return null;
  return pay;
}

// A statute that sets the post's pay BY REFERENCE to an Executive Schedule
// level the post is not itself placed at -- 31 U.S.C. 703(f) for the GAO's
// officers, 5 U.S.C. 403(e) for an establishment's Inspector General -- joined
// to OPM's table for the level. No document states the figure for the post,
// and an Inspector General's is arithmetic on a printed one (Level III plus 3
// percent), so the block carries that arithmetic and the panel prints it as a
// computation, never as a quotation.
function renderTierReferencePay(data) {
  let line = document.getElementById("info-tier-reference-pay");
  if (!line && dom.infoStats) {
    line = document.createElement("div");
    line.id = "info-tier-reference-pay";
    line.style.fontSize = "12px";
    line.style.color = "var(--text-3)";
    line.style.letterSpacing = "0.06em";
    line.style.margin = "2px 0 8px";
    dom.infoStats.insertAdjacentElement("afterend", line);
  }
  if (!line) return;
  const pay = tierReferencePayOf(data);
  if (!pay) {
    if (line) line.replaceChildren();
    return;
  }
  line.replaceChildren();
  const add = (text) => line.appendChild(document.createTextNode(text));
  const printed = pay.rateText || `$${pay.amount.toLocaleString()}`;
  const documents = Array.isArray(pay.documents) ? pay.documents : [];
  const arithmetic = pay.arithmetic && typeof pay.arithmetic === "object" ? pay.arithmetic : null;
  const identification = pay.identification && typeof pay.identification === "object" ? pay.identification : {};
  add(`PAY SET BY REFERENCE TO A LEVEL — no document states this figure for this post. ${printed}${pay.effectiveText ? `, ${String(pay.effectiveText).replace(/^Effective\b/, "effective")}` : ""}.`);
  if (arithmetic && arithmetic.operation === "minus_dollars") {
    // A stated number of dollars below another officer whose own pay is set
    // by reference to a level (2 U.S.C. 1808(c)(3) and three more): the
    // subtraction is this project's, printed as a computation.
    const ref = pay.referencedOfficer && typeof pay.referencedOfficer === "object" ? pay.referencedOfficer : {};
    const refOffice = arithmetic.baseOffice || ref.office || "another officer";
    add(` ${pay.statute || "The statute"} sets this post's basic pay at ${arithmetic.minusDollarsText || `$${arithmetic.minusDollars}`} less than the ${refOffice}'s; ${ref.statute || "another statute"}${ref.viaStatute ? `, through ${ref.viaStatute},` : ""} sets the ${refOffice}'s at the rate for Executive Schedule ${pay.levelText || `Level ${pay.level}`}, and OPM's ${pay.table || "table"} prints ${arithmetic.baseText || pay.levelRateText} for that level. ${arithmetic.baseText || pay.levelRateText} − ${arithmetic.minusDollarsText || `$${arithmetic.minusDollars}`} = ${arithmetic.resultText || printed} — arithmetic this project performed, printed by no document. The figure is published only while the ${refOffice}'s own figure is.`);
  } else if (arithmetic) {
    add(` ${pay.statute || "The statute"} sets ${identification.kind === "reviewed_row" ? `the ${pay.office || "post"}'s` : "an Inspector General's"} basic pay at the rate for Executive Schedule ${pay.levelText || `Level ${pay.level}`} plus ${arithmetic.percent} percent; OPM's ${pay.table || "table"} prints ${arithmetic.baseText || pay.levelRateText} for that level. ${arithmetic.baseText || pay.levelRateText} + ${arithmetic.percent}% = ${arithmetic.resultText || printed} — arithmetic this project performed, printed by no document.`);
    if (identification.establishment) {
      add(` It applies here because 5 U.S.C. 401(1) lists ${identification.establishment} as an establishment whose Inspector General that section covers, and this post sits directly under it.`);
    }
  } else {
    if (pay.viaStatute) {
      add(` ${pay.statute || "The statute"} sets the ${pay.office || "post"}'s pay equal to a rate ${pay.viaStatute} sets at Executive Schedule ${pay.levelText || `Level ${pay.level}`}; OPM's ${pay.table || "table"} prints ${pay.levelRateText || printed} for that level. The post is not itself on the Schedule — its pay reaches one of the Schedule's tiers through two statutes.`);
    } else {
      add(` ${pay.statute || "The statute"} sets the ${pay.office || "post"}'s pay equal to the rate for Executive Schedule ${pay.levelText || `Level ${pay.level}`}; OPM's ${pay.table || "table"} prints ${pay.levelRateText || printed} for that level. The post is not itself on the Schedule — its pay is set by reference to one of the Schedule's tiers.`);
    }
    if (identification.statuteIdentifies) {
      add(` The graph's title for this post is a template; the same section says which office stands under it: "${String(identification.statuteIdentifies).trim()}"`);
    }
  }
  // Since 2026-10-07: an instrument the Code prints outside its sections --
  // a Reorganization Plan, or a chamber's pay order reprinted in a Statutory
  // Note -- sets the pay. Say which instrument, who issued it and when, and,
  // for a pay order, that a later order may have changed it.
  const instrument = pay.instrument && typeof pay.instrument === "object" ? pay.instrument : null;
  if (instrument) {
    add(` That is not a section of the Code: it is ${instrument.name || "an instrument"}, issued by ${instrument.issuer || "its issuer"} on ${instrument.date || "an unrecorded date"} — ${instrument.kindWords || "an instrument printed outside the Code's sections"} (${instrument.printedIn || "the Code"}). The sentence was read from that one instrument and nothing printed around it.`);
    if (identification.instrumentDefines) {
      add(` The same instrument defines the term: "${String(identification.instrumentDefines).trim()}"`);
    }
    if (instrument.laterOrderCaution) add(` ${String(instrument.laterOrderCaution).trim()}`);
  }
  add(holdersSentence(pay));
  add(payDocumentsSentence(pay));
  for (const document of documents) {
    if (!document || typeof document !== "object") continue;
    add(` ${document.citation || "A document"} — ${document.role || "supplies part of the figure"}: "${String(document.quote || "").trim()}"`);
  }
  add(" It names a level, not this post by name, so it is never a verification that the post exists. It is not this unit's cost: basic pay excludes benefits and is not a share of federal outlays.");
  const notes = Array.isArray(pay.footnotes) ? pay.footnotes.filter((n) => String(n || "").trim()) : [];
  for (const note of notes) add(` The table's own note: "${String(note).trim()}"`);
}

// Military basic pay, from Schedule 8 of the annual pay-adjustment order --
// the uniformed services' basic-pay table, which prints its rates BY THE
// MONTH -- reached two ways. A Title 10 or Title 14 section fixes the post's
// grade in so many words, 37 U.S.C. 201(a)(1) assigns that grade a pay grade,
// and the schedule's row for the pay grade prints one figure in every
// populated column; or the schedule's own enlisted footnote names the post by
// title at a stated monthly rate. Either way the annual figure is twelve
// times the monthly one, arithmetic this project performed and no document
// prints, so the block leads with the monthly figure as the schedule prints
// it and the multiplication in the open -- the treatment the Inspector
// General Act's 3 percent gets above. The officer footnote's Level II ceiling
// differs from the O-10 row by $100; it is quoted beside the figure and not
// reconciled.
function renderMilitaryPay(data) {
  let line = document.getElementById("info-military-pay");
  if (!line && dom.infoStats) {
    line = document.createElement("div");
    line.id = "info-military-pay";
    line.style.fontSize = "12px";
    line.style.color = "var(--text-3)";
    line.style.letterSpacing = "0.06em";
    line.style.margin = "2px 0 8px";
    dom.infoStats.insertAdjacentElement("afterend", line);
  }
  if (!line) return;
  const pay = militaryPayOf(data);
  if (!pay) {
    if (line) line.replaceChildren();
    return;
  }
  line.replaceChildren();
  const add = (text) => line.appendChild(document.createTextNode(text));
  const printed = pay.rateText || `$${pay.amount.toLocaleString()}`;
  const documents = Array.isArray(pay.documents) ? pay.documents : [];
  const identification = pay.identification && typeof pay.identification === "object" ? pay.identification : {};
  const monthly = pay.monthly && typeof pay.monthly === "object" ? pay.monthly : {};
  const schedule = pay.schedule && typeof pay.schedule === "object" ? pay.schedule : {};
  const scheduleRow = pay.scheduleRow && typeof pay.scheduleRow === "object" ? pay.scheduleRow : null;
  const footnote = pay.footnote && typeof pay.footnote === "object" ? pay.footnote : null;
  const capFootnote = pay.capFootnote && typeof pay.capFootnote === "object" ? pay.capFootnote : null;
  const byGrade = identification.kind === "grade_fixed_by_statute";
  const monthlyText = monthly.text || (typeof monthly.amount === "number" ? `$${monthly.amount.toLocaleString()} per month` : "a monthly rate");
  const scheduleName = `${schedule.label || "Schedule 8 — Pay of the Uniformed Services"}${schedule.effective ? ` ${schedule.effective}` : ""}`;
  const payGrade = pay.payGrade || identification.payGrade || "";
  add(`MILITARY BASIC PAY — ${scheduleName} prints ${monthlyText} for ${byGrade ? `pay grade ${payGrade || "?"}` : "the post by title"}; ${printed} a year is twelve times that, arithmetic this project performed and no document prints.`);
  if (byGrade) {
    add(` ${pay.statute || "A statute"} fixes the post's grade: "${String(pay.statuteQuote || identification.statuteQuote || "").trim()}"`);
    if (identification.officeQuote) {
      add(` The grade sentence names the office only by its title; the same section says which: "${String(identification.officeQuote).trim()}"`);
    }
    add(` ${identification.mappingCitation || "37 U.S.C. 201(a)(1)"} assigns the grade of ${pay.grade || identification.grade || "general or admiral"} to pay grade ${payGrade || "O-10"} for the purpose of computing basic pay: "${String(identification.mappingQuote || "").trim()}"`);
    if (identification.spaceForceMapping) {
      add(` 37 U.S.C. 201(a)(2), for the Space Force: "${String(identification.spaceForceMapping).trim()}"`);
    }
    if (scheduleRow && scheduleRow.note) add(` ${String(scheduleRow.note).trim()}`);
    if (capFootnote && capFootnote.note) {
      add(` ${String(capFootnote.note).trim()}`);
      if (capFootnote.text) add(` The footnote's own words: "${String(capFootnote.text).trim()}"`);
    }
  } else {
    if (footnote && footnote.text) add(` The schedule's enlisted footnote names the post: "${String(footnote.text).trim()}"`);
    if (identification.readsTwoOffices === true) {
      const item = (footnote && footnote.printedItem) || identification.printedItem || "";
      add(` The printed item "${item}" names two offices at once, and this post is one of them.`);
    }
  }
  add(holdersSentence(pay));
  add(payDocumentsSentence(pay));
  for (const document of documents) {
    if (!document || typeof document !== "object") continue;
    add(` ${document.citation || "A document"} — ${document.role || "supplies part of the figure"}: "${String(document.quote || "").trim()}"`);
  }
  add(" It is a pay schedule's figure for a grade or a title, not this post as the graph draws it, so it is never a verification that the post exists. It is not this unit's cost: basic pay excludes benefits and is not a share of federal outlays.");
}

function renderDerivedPay(data) {
  let line = document.getElementById("info-derived-pay");
  if (!line && dom.infoStats) {
    line = document.createElement("div");
    line.id = "info-derived-pay";
    line.style.fontSize = "12px";
    line.style.color = "var(--text-3)";
    line.style.letterSpacing = "0.06em";
    line.style.margin = "2px 0 8px";
    dom.infoStats.insertAdjacentElement("afterend", line);
  }
  if (!line) return;
  const pay = derivedPayOf(data);
  if (!pay) {
    if (line) line.replaceChildren();
    return;
  }
  line.replaceChildren();
  const add = (text) => line.appendChild(document.createTextNode(text));
  const printed = pay.rateText || `$${pay.amount.toLocaleString()}`;
  const documents = Array.isArray(pay.documents) ? pay.documents : [];
  const verification = (pay.verification && typeof pay.verification === "object") ? pay.verification : {};
  const count = Number(verification.documents || documents.length || 0);
  const percent = Number(verification.percent || 0);
  const stating = Number(verification.documentsStatingTheFigure || 0);

  add(`DERIVED PAY — no single document states this figure. ${printed}${pay.year ? ` for ${pay.year}` : ""}.`);
  const subject = pay.subject || `every judge of ${pay.court || "this court"}`;
  if (pay.arithmetic && typeof pay.arithmetic === "object" && pay.arithmetic.operation === "percent_of") {
    // A percentage, of the tier itself or of another office's pay that is in
    // turn set at the tier (the special trial judges, the two Deputies): the
    // chain, if any, is named, and the multiplication is printed as this
    // project's arithmetic and never as a quotation.
    const arithmetic = pay.arithmetic;
    const ofWhat = pay.percentOfWhat || `the salary of ${arithmetic.baseTier || "a judicial tier"}`;
    const via = pay.viaStatute ? ` ${pay.viaStatute} is the statute that puts that office at the rate of ${arithmetic.baseTier || "the tier"}.` : "";
    add(` ${pay.statute || "A statutory provision"} states that ${subject} is paid ${arithmetic.percent} percent of ${ofWhat}.${via} The U.S. Courts' Judicial Compensation table prints ${arithmetic.baseText || "a figure"} for ${arithmetic.baseTier || "that tier"}. ${arithmetic.baseText || "That figure"} × ${arithmetic.percent}% = ${printed} — arithmetic this project performed, printed by no document.`);
    // A statute that states a CEILING ("up to" 92 percent, 28 U.S.C. 634(a))
    // prices nothing by itself; the same compensation page prints, beneath its
    // table, the sentence saying what the Judicial Conference fixed under it,
    // and the block carries that sentence with the reading in words.
    if (pay.ceilingBasis && typeof pay.ceilingBasis === "object" && pay.ceilingBasis.quote) {
      add(` ${pay.statute || "That statute"} states a CEILING ("up to" that percentage), not a rate. The same Judicial Compensation page prints beneath its table: "${String(pay.ceilingBasis.quote).trim()}" — the document that says what the Judicial Conference fixed under the ceiling. ${pay.ceilingBasis.reading ? String(pay.ceilingBasis.reading).trim() : ""}`);
    }
  } else if (pay.viaStatute) {
    add(` ${pay.statute || "A statutory parity provision"} states that ${subject} is paid what another office is paid; ${pay.viaStatute} states that that office is paid at the rate of ${pay.amountScope || "a judicial tier"}; the U.S. Courts' Judicial Compensation table states what that tier pays. The figure is the join of the three.`);
  } else {
    add(` ${pay.statute || "A statutory parity provision"} states that ${subject} is paid at the rate of ${pay.amountScope || "another court's judges"}; the U.S. Courts' Judicial Compensation table states what that tier pays. The figure is the join of the two.`);
  }
  add(holdersSentence(pay));
  add(payDocumentsSentence(pay));
  for (const document of documents) {
    if (!document || typeof document !== "object") continue;
    add(` ${document.citation || "A document"} — ${document.role || "supplies part of the figure"}: "${String(document.quote || "").trim()}"`);
  }
  add(" It names a tier, not this post by name, so it is a reviewed identification and never a verification. It is not this unit's cost: basic pay excludes benefits and is not a share of federal outlays.");
}

// How many documents a pay figure rests on, and what that count is worth on
// this project's own source arithmetic — the same 0.4 / +0.3 / +0.1 scale the
// verification box prints for a node's own sources, so the two percentages on
// one panel mean the same thing rather than two different things wearing the
// same "%". `documentsStatingTheFigure` rides beside it because on one field
// it is ZERO — a derived rate's two documents between them imply a number
// neither prints — and a bare percentage would hide exactly that.
// A pay figure on a node that stands for several posts. The sweep keeps an
// office-rate claim on such a node -- a statutory tier rate, a parity-derived
// rate, a Title 38 band -- and stamps `holders` from the node's own stated
// multiplicity, because the figure is the tier's and holds for each holder
// alike. This sentence is what stops it reading as one person's pay or as the
// group's combined pay. A roster figure carries `holders.uniformRate` only
// when the report listed every holder at one identical rate.
// Where Schedule 6 prints the figure a Member's-seat block rests on. A seat in
// one chamber rests on that chamber's row; a joint committee's post (since
// 2026-10-08) carries `rows`, both seat rows, because Schedule 6 prints the
// same figure on each and which chamber the holder sits in is never read.
function memberSeatRowsText(seat, block) {
  if (seat && Array.isArray(seat.rows) && seat.rows.length) {
    return `on both its seat rows, ${seat.rows.map((row) => `"${row}"`).join(" and ")}`;
  }
  return `on its row "${(seat && seat.row) || (block && block.amountScope) || "Members"}"`;
}

function holdersSentence(block) {
  const holders = block && typeof block === "object" ? block.holders : null;
  if (!holders || typeof holders !== "object") return "";
  const text = String(holders.text || "").trim();
  const count = Number.isInteger(holders.count) ? holders.count : null;
  const who = count !== null ? `${count} posts` : text ? `several posts (${text})` : "several posts";
  if (holders.uniformRate === true) {
    return ` This node stands for ${who}, and the report lists every one of them at this same rate: the figure is each listed person's pay, not one person's and not the group's combined pay.`;
  }
  if (typeof block.minimum === "number" && typeof block.maximum === "number" && !("amount" in block)) {
    return ` This node stands for ${who}. The range is the band the source prints for the title and bounds each holder alike; it is not a rate any of them is paid, not one person's pay and not the group's combined pay.`;
  }
  return ` This node stands for ${who}. The figure is the rate the source states for the office or tier and applies to each holder alike; it is not one person's pay and not the group's combined pay.`;
}

function payDocumentsSentence(block) {
  const verification = block && typeof block === "object" ? block.verification : null;
  if (!verification || typeof verification !== "object") return "";
  const count = Number(verification.documents || 0);
  if (!count) return "";
  const stating = Number(verification.documentsStatingTheFigure || 0);
  const states =
    stating === 0
      ? "none of them states the figure itself"
      : stating === count
        ? count === 1
          ? "it states the figure itself"
          : "all of them state the figure itself"
        : `${stating} of them states the figure itself`;
  return ` ${count} official document${count === 1 ? " verifies" : "s verify"} this — ${Number(verification.percent || 0)}% on this project's own source scale (0.4 for the first, +0.3 for an official site, +0.1 each further one), and ${states}. That measures how much official documentation the figure rests on, not the chance that it is right.`;
}

function renderReportedPay(data) {
  let line = document.getElementById("info-reported-pay");
  if (!line && dom.infoStats) {
    line = document.createElement("div");
    line.id = "info-reported-pay";
    line.style.fontSize = "12px";
    line.style.color = "var(--text-3)";
    line.style.letterSpacing = "0.06em";
    line.style.margin = "2px 0 8px";
    dom.infoStats.insertAdjacentElement("afterend", line);
  }
  if (!line) return;
  const pay = data.positionReportedPay;
  if (!pay || typeof pay !== "object" || typeof pay.amount !== "number") {
    line.replaceChildren();
    return;
  }
  line.replaceChildren();
  const add = (text) => line.appendChild(document.createTextNode(text));
  const printed = pay.rateText || `$${pay.amount.toLocaleString()}`;
  const on = pay.checkedAt
    ? new Date(pay.checkedAt).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })
    : null;
  // The claim is deliberately about the person the roster lists, not about
  // the post: the report is person-level by statute, and two people can hold
  // one title at different salaries.
  add(
    `${pay.sourceLabel || "The White House Office's own annual report to Congress"}` +
      `${on ? ` (checked ${on})` : ""} lists ${pay.holders && pay.holders.uniformRate === true && Number.isInteger(pay.holders.count) ? `${pay.holders.count} people` : "one person"} under "${pay.reportedTitle || "this title"}"` +
      `${pay.asOf ? `, as of ${pay.asOf}` : ""}, paid ${printed}${pay.payBasis ? ` ${String(pay.payBasis).toLowerCase()}` : ""}.`,
  );
  add(pay.holders && pay.holders.uniformRate === true
    ? " That is what each person listed under this title is paid — the report states each individual's own rate, and here every one of them is the same figure — not what the post pays whoever holds it."
    : " That is what the one person listed under this title is paid, not what the post pays whoever holds it: the report states each individual's own rate, and two people can share a title at different salaries.");
  if (pay.titleFolded) {
    add(" The report spells the title with its White House rank in front; that prefix is set aside to match this unit.");
  }
  add(" It is not this unit's cost — basic pay excludes benefits and is not a share of federal outlays — and it is not evidence that this post exists as the graph draws it.");
  add(holdersSentence(pay));
  add(payDocumentsSentence(pay));
  const quote = String(pay.quote || "").trim();
  if (quote) add(` The report's own row: "${quote}"`);
}

// OPM's CURRENT PLUM export — the live counterpart of the archive above. A
// second, independent document: it says the post is listed now (Filled or
// Vacant), under which organisation, on which pay plan, and on ES rows what
// the one row under the title is paid. A row is an incumbency, so the rate
// is deliberately the row's figure and never "what the post pays". Its own
// element, drawn whatever the estimates toggle says, headed CURRENT PLUM
// BOOK so a reader can tell it from the archive's record of a period that
// ended.
function currentPayOf(node) {
  const pay = node.positionCurrentPay;
  if (!pay || typeof pay !== "object") return null;
  return typeof pay.amount === "number" && pay.amount > 0 ? pay : null;
}

function formatFetchDate(stamp) {
  return stamp
    ? new Date(stamp).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })
    : null;
}

function renderCurrentListing(data) {
  let line = document.getElementById("info-current-listing");
  if (!line && dom.infoStats) {
    line = document.createElement("div");
    line.id = "info-current-listing";
    line.style.fontSize = "12px";
    line.style.color = "var(--text-3)";
    line.style.letterSpacing = "0.06em";
    line.style.margin = "2px 0 8px";
    dom.infoStats.insertAdjacentElement("afterend", line);
  }
  if (!line) return;
  const listing = data.positionCurrentListing;
  if (!listing || typeof listing !== "object") {
    line.replaceChildren();
    return;
  }
  line.replaceChildren();
  const add = (text) => line.appendChild(document.createTextNode(text));
  const on = formatFetchDate(listing.exportFetchedAt);
  add(`CURRENT PLUM BOOK: OPM's PLUM Reporting export${on ? `, fetched ${on},` : ""} lists "${listing.listedTitle}"`);
  if (listing.organization) add(` under ${listing.organization}`);
  if (listing.agency && listing.agency !== listing.organization) add(` (${listing.agency})`);
  if (listing.scopeRule === "office_named_for_the_post") {
    // The export files the title under a unit named for the post itself —
    // "Office of the General Counsel" / "General Counsel" — that this graph
    // draws no node for; the post sits directly under the agency here.
    add(" — a unit named for this very post, which this graph has no node for; the post is drawn directly under the agency here");
  } else if (listing.scopeRule === "title_names_its_organisation") {
    // The export files the row under a sub-organisation this graph has no
    // node for; the title itself names the unit the post is drawn under.
    // No placement is claimed from it.
    add(" — a unit this graph has no node for; the title itself names the unit this post is drawn under, so the listing is matched by its title and claims nothing about where the post sits");
  } else if (listing.scopeRule === "title_names_the_office_it_is_filed_under") {
    // The export files the row under the very office its title names —
    // "Director, Bureau of Competition" under "Bureau of Competition" — and
    // this graph draws that office's head directly under the agency.
    add(" — the office this title names, which this graph has no node for; the office's head is drawn directly under the agency here");
  } else if (listing.scopeRule === "title_names_the_office_it_is_filed_under_beneath_the_agency") {
    // The same shape one level further down: this graph draws the office's
    // head beneath another unit of the agency, which the export does not
    // name. No placement is claimed from it.
    add(" — the office this title names, which this graph has no node for; the post is drawn beneath another unit of the agency here, so the listing is matched by its whole title and claims nothing about where the post sits");
  }
  if (listing.positionStatus) {
    add(`, ${String(listing.positionStatus).toLowerCase()}`);
  } else if (listing.positionStatusCounts && typeof listing.positionStatusCounts === "object") {
    // The two statuses this listing can carry are a closed set (the module
    // reads no Historical row), so they are named rather than enumerated:
    // js/ never enumerates node keys, which is what lets the viewer copy be
    // pruned safely.
    const counts = listing.positionStatusCounts;
    const parts = ["Filled", "Vacant"].filter((k) => counts[k]).map((k) => `${counts[k]} ${k.toLowerCase()}`);
    if (parts.length) add(`, ${parts.join(" and ")}`);
  }
  const rows = Number(listing.rowsListed) || 0;
  if (rows > 1) add(` (${rows} rows under this title)`);
  add(". ");
  if (listing.appointmentType) add(`Appointment type ${listing.appointmentType}. `);
  if (listing.payPlan) add(`Pay plan ${listing.payPlan}`);
  if (listing.payLevel) {
    add(`${listing.payPlan ? ", " : ""}${listing.payPlan === "EX" ? "Executive Schedule level" : "level or grade"} ${listing.payLevel}`);
    add(". The export gives the rank, not a rate of pay. ");
  } else if (listing.payPlan) {
    add(". ");
  }
  if (typeof listing.reportedPay === "number" && listing.reportedPay > 0) {
    add(`It prints basic pay of ${listing.reportedPayText || `$${listing.reportedPay.toLocaleString()}`} for the one row listed under this title — what that listing is paid, not what the post pays whoever holds it, and not this unit's cost. `);
  }
  add("A Vacant row is still a listed position. This says nothing about who holds the post: the export's name columns are never read.");
  if (levelSourceIsCurrent(data.positionPayRate)) renderTableRate(data, add);
  if (levelSourceIsCurrent(data.positionGradePay)) renderGradePay(data, add);
}

// USAJOBS vacancy announcements listing a title family at a pay plan and
// grade. A listing of the TITLE, not of this post: each announcement is one
// vacancy at one facility, none names this node, and the identification of
// the family is reviewed. It verifies nothing, and no announcement's salary
// is shown -- the range beneath it is OPM's base range for the grade.
function renderVacancyListing(data) {
  let line = document.getElementById("info-vacancy-listing");
  if (!line && dom.infoStats) {
    line = document.createElement("div");
    line.id = "info-vacancy-listing";
    line.style.fontSize = "12px";
    line.style.color = "var(--text-3)";
    line.style.letterSpacing = "0.06em";
    line.style.margin = "2px 0 8px";
    dom.infoStats.insertAdjacentElement("afterend", line);
  }
  if (!line) return;
  const listing = data.positionVacancyListing;
  if (!listing || typeof listing !== "object") {
    line.replaceChildren();
    return;
  }
  line.replaceChildren();
  const add = (text) => line.appendChild(document.createTextNode(text));
  const announcements = Array.isArray(listing.announcements) ? listing.announcements : [];
  const on = formatFetchDate(listing.checkedAt);
  add(`VACANCY ANNOUNCEMENTS: ${announcements.length} USAJOBS announcements${on ? `, fetched by ${on},` : ""} list a post of this title family at ${listing.payPlan}-${listing.payLevel}`);
  const places = announcements
    .filter((a) => a && typeof a === "object")
    .map((a) => `${a.hiringOrganization}${Array.isArray(a.locations) && a.locations.length ? ` (${a.locations.join(", ")})` : ""}, opened ${a.openDate}, "${a.title}"`);
  if (places.length) add(`: ${places.join("; ")}`);
  add(". Each states the pay plan and grade of one vacancy at one facility. None names this post; that this node is the title they advertise is a reviewed identification, so the listing says nothing about whether this post exists or who holds it. Their own salaries include a duty station's locality pay and are not shown.");
  if (levelSourceIsVacancy(data.positionGradePay)) renderGradePay(data, add);
}

function renderDescriptionProvenance(data, isClusteredView) {
  let line = document.getElementById("info-desc-provenance");
  if (!line && dom.infoDesc) {
    line = document.createElement("div");
    line.id = "info-desc-provenance";
    line.style.fontSize = "12px";
    line.style.color = "var(--text-3)";
    line.style.letterSpacing = "0.08em";
    line.style.margin = "4px 0 8px";
    dom.infoDesc.insertAdjacentElement("afterend", line);
  }
  if (!line) return;
  if (data.isCandidate) {
    const origin = data.discoveryMethod === "federal_register_listing_scan"
      ? "from the notice that surfaced this candidate"
      : "written by the discovery crawler";
    line.textContent = data.desc
      ? `DESCRIPTION: ${origin} (${data.discoveryMethod || "automated discovery"}) — not yet reviewed`
      : "";
    return;
  }
  if (isClusteredView || !data.desc) {
    line.textContent = "";
    return;
  }
  // These labels speak of the sentence, not of the unit: other evidence about
  // the unit is often read and shown further down the same panel.
  if (String(data.descriptionSource || "") === "generated_from_the_monthly_treasury_statement") {
    line.textContent = "DESCRIPTION: generated from the Monthly Treasury Statement, which names this unit — it records why the node exists, not what the unit does";
    return;
  }
  if (String(data.descriptionSource || "") === "generated_from_the_treasury_combined_statement") {
    line.textContent = "DESCRIPTION: generated from the Treasury's Combined Statement, which prints this account — it records why the node exists, not what the unit does";
    return;
  }
  if (String(data.descriptionSource || "") === "generated_from_its_official_page") {
    line.textContent = "DESCRIPTION: generated from the official page that names this unit — it records why the node exists, not what the unit does";
    return;
  }
  if (String(data.descriptionSource || "") === "generated_from_an_official_list") {
    line.textContent = "DESCRIPTION: generated from an official list that names this unit — it records why the node exists, not what the unit does";
    return;
  }
  if (String(data.descriptionSource || "") === "generated_from_treasury_lines") {
    line.textContent = "DESCRIPTION: generated from the Monthly Treasury Statement lines it names";
    return;
  }
  if (String(data.descriptionSource || "") === "generated_from_the_us_government_manual") {
    // A sourced description, not curated prose. The Manual is the government's
    // own handbook of itself and it states both the unit's name and where it
    // files it; the sentence says no more than that.
    line.textContent = "DESCRIPTION: generated from the United States Government Manual, the government's own handbook, which names this unit — it records why the node exists, not what the unit does";
    return;
  }
  if (String(data.descriptionSource || "") === "generated_from_whitehouse_staff_report") {
    line.textContent = "DESCRIPTION: generated from the White House Office's own annual report to Congress — the title and rate are the report's, the duties are not described";
    return;
  }
  line.textContent = "DESCRIPTION: uncited prose from the base graph — not checked against any source";
}

// The United States Government Manual's own description of the unit, printed
// BESIDE the curated prose and never in its place: the curated text above
// keeps its "uncited" label exactly as it was, and this block says which
// element of the Manual's entry the words came from — its mission statement,
// or the opening of its entry, cut at a sentence boundary where the record
// says so — quoted verbatim, dated by the edition and linked to the granule.
function renderOfficialDescription(data, isClusteredView) {
  let host = document.getElementById("info-desc-official");
  if (!host) {
    const anchor = document.getElementById("info-desc-provenance") || dom.infoDesc;
    if (!anchor) return;
    host = document.createElement("div");
    host.id = "info-desc-official";
    host.style.fontSize = "12px";
    host.style.color = "var(--text-2)";
    host.style.lineHeight = "1.7";
    host.style.margin = "0 0 12px";
    anchor.insertAdjacentElement("afterend", host);
  }
  host.textContent = "";
  const block = data && data.descriptionOfficial;
  if (isClusteredView || !data || data.isCandidate || !block || typeof block !== "object" || !block.text
      || String(block.source || "") !== "us_government_manual") {
    host.style.display = "none";
    return;
  }
  host.style.display = "";
  const heading = document.createElement("div");
  heading.style.fontSize = "12px";
  heading.style.color = "var(--text-3)";
  heading.style.letterSpacing = "0.08em";
  heading.style.margin = "0 0 4px";
  heading.textContent = `OFFICIAL DESCRIPTION — U.S. Government Manual, ${block.edition || "edition not stated"}`;
  host.appendChild(heading);
  const quote = document.createElement("div");
  quote.className = "info-desc-official-text";
  quote.textContent = block.text;
  host.appendChild(quote);
  const note = document.createElement("div");
  note.style.fontSize = "12px";
  note.style.color = "var(--text-3)";
  note.style.margin = "4px 0 0";
  const which = block.kind === "mission_statement"
    ? "the Manual's own mission statement for this unit"
    : block.truncated
      ? `the opening of the Manual's entry for this unit, cut at a sentence boundary after ${String(block.text).length} of ${block.fullLength || "its"} characters`
      : "the opening paragraph of the Manual's entry for this unit";
  note.appendChild(document.createTextNode(`Quoted verbatim: ${which}. The curated description above is unchanged and remains uncited. `));
  if (block.url) {
    const link = document.createElement("a");
    link.href = block.url;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = "Read the entry";
    link.setAttribute("aria-label", `Read the Government Manual entry for ${block.listedName || data.name || "this unit"}`);
    note.appendChild(link);
  }
  host.appendChild(note);
}

// A unit the government has replaced. The node is still here, with everything
// it ever earned; what the panel must not do is let a reader take it for part
// of the government as it stands. The claim is quoted, dated and linked,
// because "this no longer exists" is a positive claim like any other.
function renderSupersededNotice(data) {
  const host = dom.infoPanel && dom.infoPanel.querySelector("#info-superseded");
  const existing = host || document.createElement("div");
  existing.id = "info-superseded";
  const own = isReplacedUnit(data);
  const above = (data && data.__replacedAbove) || null;
  if (!own && !above) {
    existing.textContent = "";
    existing.style.display = "none";
    return;
  }
  const replacedUnit = own ? data : above;
  const source = replacedUnit.supersededSource || {};
  const replacements = Array.isArray(replacedUnit.supersededBy) ? replacedUnit.supersededBy : [];
  const by = replacements.length
    ? ` Its work is carried by ${replacements.length} unit${replacements.length === 1 ? "" : "s"} now in the graph.`
    : " No successor unit is recorded.";
  const quote = String(source.quote || "");
  const said = quote ? ` ${hostnameOf(source.url)} says: "${quote}"` : "";
  const asOf = String(replacedUnit.supersededOn || "an unstated date");
  // What is filed under a replaced unit carries no mark of its own, and
  // nothing records whether it continues elsewhere, so neither is claimed.
  existing.textContent = own
    ? `REPLACED — the government no longer has this unit as drawn (as of ${asOf}).` +
      by +
      said +
      " It is kept, with its sources, as a record of what the government used to be."
    : `BENEATH A REPLACED UNIT — this is filed under ${replacedUnit.name}, which the government no longer has as drawn (as of ${asOf}).` +
      said +
      " Whether this continues elsewhere is not recorded here, so nothing on this panel says it is current.";
  existing.style.display = "block";
  existing.style.fontSize = "12px";
  existing.style.lineHeight = "1.5";
  existing.style.color = "var(--estimate)";
  existing.style.margin = "6px 0";
  if (!host && dom.infoPanel && dom.infoPanel.firstChild) {
    dom.infoPanel.insertBefore(existing, dom.infoPanel.firstChild.nextSibling);
  }
}

function hostnameOf(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch (error) {
    return String(url);
  }
}

// What a link to the parent is, as that NODE's own published fields say it,
// with the parent consulted only for what kind of body it is. One classifier
// feeds the sentence, the "Sits under" row and the mark on each lineage hop,
// so the three cannot drift apart. It reads fields and decides nothing else.
const directoryPlacement = {
  listed_under_parent_in_federal_register_agency_directory: "the Federal Register's agency directory files it under its parent here",
  listed_under_parent_in_us_government_manual: "the United States Government Manual files it under its parent here",
  listed_under_organization_in_opm_plum_archive: "OPM's PLUM archive, the previous administration's reported positions, files a post of this title under its organisation here",
  listed_under_organization_in_opm_current_plum_export: "OPM's current PLUM export files a post of this title under its organisation here",
  listed_under_committee_in_senate_committee_list: "the Senate's official committee list carries it under its committee here",
  listed_under_committee_in_house_clerk_committee_list: "the House Clerk's official committee list carries it under its committee here",
};

function classifyPlacement(data) {
  if (data.isCandidate) return "candidate";
  if (String(data.synthetic || "") === "treasury_receipts") return "receipts";
  if (String(data.type || "") === "Treasury accounting line") return "accounting_line";
  if (data.placementVerified === true) {
    return directoryPlacement[String(data.placementMethod || "")] ? "verified_directory" : "verified";
  }
  if (isReplacedUnit(data)) return "superseded";
  if (data.placementVerified === false) return "not_listed";
  if (/position/i.test(String(data.type || ""))) {
    if (data.verificationMethod === "name_labelled_on_its_organisations_official_page") return "post_org_page";
    return data.verificationMethod ? "post_document" : "post_none";
  }
  if (data.placementCheckable === false) return "uncheckable";
  return "nothing";
}

// Why a parent has no page to read this link against, said only as far as the
// PARENT's own published record goes. An "editorial_grouping" record is the one
// that says the parent is this graph's own drawing. A parent with no record of
// that kind is said only as far as the fields go: no official page is on record.
// (A parent with no source and no record is NOT called a "curated grouping": 79
// such links sit under 21 parents, 16 of them real, replaced VA networks.)
function uncheckableParentKind(parentData) {
  const record = parentData && parentData.verificationNoDocument;
  const kind = record && typeof record === "object" ? String(record.kind || "") : "";
  if (kind === "editorial_grouping" || kind === "curated_count_label" || kind === "not_on_a_gov_host") return kind;
  return "other";
}

// One mark per hop: a glyph, a short phrase and the key it belongs to. The
// glyph is never the only carrier (title and aria-label say it in words).
const PLACEMENT_MARKS = {
  verified: { glyph: "✓", label: "its parent's official page lists it" },
  verified_directory: { glyph: "§", label: "an official list files it under its parent" },
  not_listed: { glyph: "○", label: "its parent's page was read and does not list it, so no claim either way" },
  uncheckable: { glyph: "◇", label: "no page of its parent was read for this link" },
  ancestor: { glyph: "↑", label: "a directory files it under a higher unit, not this parent" },
  disagreement: { glyph: "≠", label: "two sources disagree about its parent" },
  post: { glyph: "—", label: "a post: no placement is claimed from the document that names it" },
  postNone: { glyph: "∅", label: "no document names this post, so nothing is recorded for the link" },
  superseded: { glyph: "†", label: "a replaced unit" },
  accounting: { glyph: "Σ", label: "a Treasury accounting line, not an organisation" },
  nothing: { glyph: "?", label: "no check of this link is recorded" },
};

function placementMark(data) {
  const state = classifyPlacement(data);
  if (data.placementDirectoryDisagreement && typeof data.placementDirectoryDisagreement === "object") return PLACEMENT_MARKS.disagreement;
  if (state !== "verified" && state !== "verified_directory" && data.placementDirectoryAncestor && typeof data.placementDirectoryAncestor === "object") {
    return PLACEMENT_MARKS.ancestor;
  }
  if (state === "verified" || state === "verified_directory" || state === "not_listed" || state === "uncheckable" || state === "superseded") return PLACEMENT_MARKS[state];
  if (state === "receipts" || state === "accounting_line") return PLACEMENT_MARKS.accounting;
  if (state === "post_none") return PLACEMENT_MARKS.postNone;
  if (state.startsWith("post_")) return PLACEMENT_MARKS.post;
  return PLACEMENT_MARKS.nothing;
}

let placementParentData = null;

function renderPlacementLine(data, isRoot = false) {
  if (!dom.verificationPlacement) return;
  if (isRoot) {
    // There is no edge above the root to have evidence for. "No evidence
    // recorded for where this sits" read as a gap on the Constitution.
    setText(dom.verificationPlacement, "Placement: the root of the graph — nothing sits above it, so there is no edge here to evidence");
    return;
  }
  if (data.isCandidate) {
    // Not a placement claim — nothing has verified this belongs anywhere.
    // It is the discovery crawler's own guess at a parent, shown so a
    // reviewer isn't left to wonder why an unreviewed record floats near
    // the root with no visible reason: this is that reason.
    setText(
      dom.verificationPlacement,
      data.possibleParent
        ? `POSSIBLE PARENT (unverified guess, not yet placed): ${data.possibleParent}`
        : "No possible parent was identified for this candidate.",
    );
    return;
  }
  const checked = data.placementVerifiedAt
    ? new Date(data.placementVerifiedAt).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })
    : null;
  dom.verificationPlacement.replaceChildren();
  const add = (text) => dom.verificationPlacement.appendChild(document.createTextNode(text));
  const addLink = (url, label) => {
    const link = document.createElement("a");
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = label;
    dom.verificationPlacement.appendChild(link);
  };
  // The page that was read, where the record names it, so a negative can be
  // audited. Absent (an older graph), the sentence stands as it was.
  const addPagesRead = () => {
    const pages = Array.isArray(data.placementUrlsRead) ? data.placementUrlsRead.filter((url) => isHttpUrl(url)) : [];
    if (!pages.length) return;
    add(` · page${pages.length === 1 ? "" : "s"} read: `);
    pages.forEach((url, index) => {
      if (index > 0) add(", ");
      let shown = hostnameOf(url);
      try {
        const path = new URL(url).pathname.replace(/\/$/, "");
        if (path) shown += path.length > 36 ? `${path.slice(0, 34)}…` : path;
      } catch (_error) {
        /* hostname alone */
      }
      addLink(url, shown);
    });
  };
  const kind = classifyPlacement(data);
  const isPosition = /position/i.test(String(data.type || ""));
  if (kind === "receipts") {
    add("Placement: a Treasury accounting line, placed beneath the unit whose published total it reconciles; not an organisation and not checked against any page");
    return;
  }
  if (kind === "accounting_line") {
    // Whatever a parent's page does or does not list, a statement line is not
    // an organisation it could list.
    add("Placement: a Treasury accounting line, not an organisation — a parent's page listing it or not listing it says nothing about where it sits");
    return;
  }
  const disagreement = data.placementDirectoryDisagreement;
  const ancestorListing = data.placementDirectoryAncestor;
  // Which directory is speaking. The Federal Register's list and the
  // Government Manual both print a hierarchy, and a disagreement is only
  // auditable if the panel says whose it is.
  const directoryName = (source) =>
    String(source || "") === "us_government_manual" ? "The United States Government Manual" : "The Federal Register's agency directory";
  const addDisagreement = () => {
    if (ancestorListing && typeof ancestorListing === "object") {
      dom.verificationPlacement.appendChild(document.createElement("br"));
      add(`${directoryName(ancestorListing.source)} files it under "${ancestorListing.listedUnder}", an ancestor here; the grouping between is curated, and the directory says nothing about it`);
    }
    if (!disagreement || typeof disagreement !== "object") return;
    dom.verificationPlacement.appendChild(document.createElement("br"));
    add(`${directoryName(disagreement.source)} files it under "${disagreement.listedUnder}", not under its parent here — the two sources disagree, and neither is resolved`);
  };
  const directoryText = directoryPlacement[String(data.placementMethod || "")];
  if (kind === "verified_directory") {
    add(`Placement: ${directoryText}, as "${data.placementMatchedText || ""}" on `);
    if (isHttpUrl(data.placementUrl)) addLink(data.placementUrl, hostnameOf(data.placementUrl));
    if (checked) add(` · list fetched ${checked}`);
    addDisagreement();
    return;
  }
  if (kind === "verified") {
    // The claim carries its own audit trail: the page, and the label on it.
    // When it is the same page and the same read as the existence line above,
    // say so — one fetch must not read as two independent checks.
    const sameRead =
      Array.isArray(data.sourceUrls) && data.sourceUrls.includes(data.placementUrl) && data.lastVerified === data.placementVerifiedAt;
    const foldedNote =
      data.placementMatchRule === "committee_scaffolding_folded" ? ` (the graph's "Committee on" / "Subcommittee on" prefix set aside)` : "";
    const label = data.placementMatchedText ? ` as "${data.placementMatchedText}"${foldedNote}` : "";
    // A listing in the site-wide navigation (nav, header, footer) holds for
    // every page of the parent's site: real evidence, but not the page's own
    // account of itself, and the panel says which.
    const where = data.placementMatchedIn === "navigation" ? " in its site-wide navigation" : "";
    add(sameRead ? `Placement: the same page its existence check read lists it${where}${label} on ` : `Placement: its parent's official page lists it${where}${label} on `);
    if (isHttpUrl(data.placementUrl)) addLink(data.placementUrl, hostnameOf(data.placementUrl));
    else add("an official page");
    if (checked) add(` · checked ${checked}`);
  } else if (kind === "superseded") {
    const asOf = data.supersededOn ? ` as of ${data.supersededOn}` : "";
    add(`Placement: this unit is recorded as replaced${asOf}; where it sat is kept as part of the record of what the government used to be, and nothing here says the link holds now`);
    if (data.placementVerified === false) addPagesRead();
  } else if (kind === "not_listed") {
    add(`Placement: its parent's official page was read${checked ? ` ${checked}` : ""} and does not list it as a heading or link — no claim either way`);
    addPagesRead();
  } else if (isPosition && data.verificationMethod === "name_labelled_on_its_organisations_official_page") {
    // Positions ARE checked against a page now — their organisation's — but
    // that read is published as the post's existence and is never
    // repeated here as separate evidence for the edge. Saying "not checked"
    // would be false; saying it was checked would imply a second finding.
    add(
      "Placement: not claimed separately — the page that names a post is its organisation's own,"
      + " and that one reading is recorded as evidence the post exists, not a second time as evidence of where it sits",
    );
  } else if (isPosition && data.verificationMethod) {
    // Confirmed by a list or an entry, not a page: no reading of a page to
    // point back at.
    add("Placement: not claimed — the document that names it is read as evidence the post exists, not as evidence of where it sits");
  } else if (isPosition) {
    // Nothing recorded names the post, so there is no reading to refer to.
    add("Placement: no evidence recorded for where this post sits in the hierarchy");
  } else if (kind === "uncheckable") {
    const why = uncheckableParentKind(placementParentData);
    add(
      {
        editorial_grouping: "Placement: could not be checked — its parent is a grouping this graph draws, not a body a document lists, so no document is expected to state this link",
        curated_count_label: "Placement: could not be checked — its parent is a label this graph writes with a count in it, not a body a document lists, so no page was read for this link",
        not_on_a_gov_host: "Placement: could not be checked — its parent's page is not on a government host, so none was read for this link",
        other: "Placement: could not be checked — its parent has no official page on record to read this link against",
      }[why],
    );
  } else {
    add("Placement: no evidence recorded for where this sits in the hierarchy");
  }
  addDisagreement();
}

// The page queued for a node went unread, and the record says why. Said as
// a fact about the host or the page, never as a finding about the unit: 67 of
// 68 such hosts refuse the page exactly as they refuse robots.txt
// (docs/NETWORK_ACCESS.md §11), and "Not yet verified" read as though nobody
// had tried. Null where no such record exists or a method confirmed the node
// by another route.
function describeUnreadPage(data) {
  const u = data.verificationUnread;
  if (data.verificationMethod || !u || typeof u !== "object") {
    return null;
  }
  const when = u.checkedAt ? new Date(u.checkedAt).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" }) : "";
  const on = when ? ` on ${when}` : "";
  const host = u.host || hostnameOf(u.url) || "its queued page";
  const UNREAD_TEXT = {
    host_refuses_crawler: `Not verified: ${host} refuses this crawler${on} (401/403 to the project's User-Agent), so the page queued for it could not be read — a fact about the host, not about the unit`,
    robots_unreachable: `Not verified: ${host}'s robots.txt could not be reached${on}; the crawl standard treats that as a complete disallow, so the page was not read`,
    page_not_found: `Not verified: the page queued for it (${host}) answered 404${on}; it has moved or gone, and no other page has been proposed`,
    page_below_readable_floor: `Not verified: the page queued for it (${host}) served under 400 characters of readable text${on} — a script shell — so nothing could be read`,
    site_failing: `Not verified: ${host} answered a server error${on}; refused until the site recovers`,
    network_error: `Not verified: ${host} could not be reached${on} (network error); the page was not read`,
    other: `Not verified: the page queued for it (${host}) could not be read${on}`,
  };
  return UNREAD_TEXT[String(u.kind || "")] || UNREAD_TEXT.other;
}

// No page was ever queued for the unit, and the record says why: the
// verifier's own floor on the NAME (a count label, one common word), or the
// phase 1b nomination ledger's latest decline, quoted. Said as a fact about
// what this project can read, never as a finding about the unit. Null where
// a method confirmed the node or a queued page's own unread record stands.
const NO_DOCUMENT_TEXT = {
  curated_count_label: (b) => `Not verified: the name "${b.name}" is this graph's own count label, not a unit's name — no official page can carry it as a heading or link, so none was fetched`,
  name_too_generic: (b) => `Not verified: the name "${b.name}" is one common word, which a page may use without naming this unit, so no page is checked for it`,
  editorial_grouping: (b, on, host) => `Not verified: this is the graph's own grouping; the nomination pass${on} found no official page that names a unit of this name`,
  covered_by_parent: (b, on, host) => `Not verified: it has no page of its own; the nomination pass${on} found its parent's page the right place to look, and that page does not label it`,
  no_public_page_known: (b, on, host) => `Not verified: the nomination pass${on} could name no official page for it`,
  not_on_a_gov_host: (b, on, host) => `Not verified: its site is not on a .gov or .mil host, which this verifier does not read (recorded${on})`,
  // Only a "refused" probe is about the host it names. A "fetch_failed" row can
  // carry the fallback page the verifier did read, so no host is named for it.
  host_refuses_crawler: (b, on, host) => b.probe && b.probe.verdict === "refused"
    ? `Not verified: ${host} refuses this crawler (probed${on}), so no page on it can be read — a fact about the host, not about the unit`
    : `Not verified: the nomination pass${on} recorded that a page for it could not be fetched — a fact about what this crawler can read, not about the unit`,
  page_read_does_not_name_it: (b, on, host) => `Not verified: ${host} was read${on} and does not carry this graph's name for the unit as a heading or link — a question about the name, not about whether the unit exists`,
};

function describeNoDocument(data) {
  const b = data.verificationNoDocument;
  if (data.verificationMethod || !b || typeof b !== "object") {
    return null;
  }
  const when = b.recordedAt ? new Date(b.recordedAt).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" }) : "";
  const on = when ? ` on ${when}` : "";
  const host = (b.probe && hostnameOf(b.probe.url)) || "the host";
  const render = NO_DOCUMENT_TEXT[String(b.kind || "")];
  if (!render) {
    return null;
  }
  const note = b.note ? ` — the ledger's note: “${b.note}”` : "";
  return `${render(b, on, host)}${note}`;
}

// A candidate's number is the discovery crawler's own ranking score, not the
// 0.4/0.3/0.1 source scale, and nothing has checked its name: the Federal
// Register pattern cuts names short and picks up private bodies.
function candidateWarning(method) {
  if (method === "federal_register_listing_scan") {
    return "Not checked: a pattern match cut this name out of a Federal Register notice. It may be incomplete, or name a private body rather than a government unit.";
  }
  const from = method === "official_directory_leadership_scan"
    ? "read this name from an agency web page"
    : method === "wikidata_government_entity_scan"
      ? "took this name from Wikidata"
      : "proposed this name";
  return `Not checked: an automated scan ${from}. It may be incomplete, or not a government unit.`;
}

// The breakdown of the score is printed only where it adds up to the stored
// score, and never for a node with no document to break down. A published
// score can be held below the arithmetic (a match that rests on a recorded
// alternative name stays "partial"). Both the build and this line count a
// page once however many addresses it is stored under.
function confidenceLine(data, confidence, documents) {
  const counted = `${documents} official document${documents === 1 ? "" : "s"}`;
  const line = `Verification: ${Math.round(confidence * 100)}% — ${counted}`;
  const officialSite = Array.isArray(data.sourceTypes) && data.sourceTypes.includes("official_site");
  if (!documents) return line;
  const sum = Math.min(1, 0.4 + (officialSite ? 0.3 : 0) + Math.min(0.3, (documents - 1) * 0.1));
  if (Math.abs(sum - confidence) >= 0.005) return line;
  return `${line} (${confidence.toFixed(2)}: 0.4 for the first, +0.3 for an official site, +0.1 each further one)`;
}

// Two stored URLs that differ only in their #anchor, a trailing slash or
// http/https are one document. The same function as js/graph.js and
// js/atlas.js.
function documentKey(url) {
  return String(url).replace(/#(?![!/]).*$/, "").replace(/^http:/i, "https:").replace(/\/+(?=\?|$)/, "");
}

// The stored URLs grouped by document, in the order first seen.
function distinctDocuments(urls) {
  const seen = new Map();
  for (const url of urls) {
    const key = documentKey(url);
    if (!seen.has(key)) seen.set(key, []);
    seen.get(key).push(url);
  }
  return [...seen.values()];
}

function renderVerificationPanel(data, isRoot = false) {
  if (!dom.verificationWrap) {
    return;
  }

  const neverChecked = isNeverChecked(data);
  const status = data.isCandidate ? "CANDIDATE" : String(data.verificationStatus || "unverified").toUpperCase();
  const confidence = Number(data.confidenceScore || 0);
  const sourceUrls = Array.isArray(data.sourceUrls) ? data.sourceUrls : [];
  const sourceTypes = Array.isArray(data.sourceTypes) ? data.sourceTypes : [];
  // A generated:// placeholder is not a source; it must not be counted or listed.
  const linkableSources = sourceUrls.filter((url) => isHttpUrl(url));
  const documents = distinctDocuments(linkableSources);
  const badge = getVerificationBadgeConfig(data);

  setText(dom.verificationBadge, badge.label);
  dom.verificationBadge.style.background = badge.bg;
  dom.verificationBadge.style.border = `1px solid ${badge.border}`;
  dom.verificationBadge.style.color = badge.color;

  if (neverChecked) {
    setText(dom.verificationStatus, "This entry comes from the hand-compiled base graph.");
    // No confidence line: a score of 0.00 on something that was never scored is
    // a number impersonating a measurement.
    //
    // "No source URL has been attached to it yet" was flatly false on the
    // fourteen nodes that carry an OPM headcount: the provenance block
    // directly below this one shows an opm.gov URL. The two are not the same
    // claim — OPM's employment table is evidence about how many civilians
    // work in a unit of this name, not that this unit exists as the graph
    // draws it — so the panel says which one is missing rather than denying
    // the one it has.
    // A never-checked node can still have a page queued that went unread, or
    // a recorded reason no page could be named; that is the line a reader
    // most needs, and it was never printed here. Where one exists, the
    // sentence above it must not say nothing was attached "yet", which reads
    // as a check nobody got to.
    const whyUnread = describeUnreadPage(data) || describeNoDocument(data);
    setText(
      dom.verificationConfidence,
      data.employeesOfficial === undefined || data.employeesOfficial === null
        ? (whyUnread ? "No source recorded, and the reason none could be read is recorded below." : "No source URL has been attached to it yet.")
        : "No source has been attached for its existence. OPM's employment table, linked below, names a unit of this name — evidence about its staffing, not about whether it exists as drawn."
    );
    setText(dom.verificationLastVerified, whyUnread || "");
    renderPlacementLine(data, isRoot);
  } else {
    setText(dom.verificationStatus, `Verification Status: ${status}`);
    // Led by the percentage and by how many documents produced it, because
    // that is what the number actually is: verify_node_sources scores 0.4 for
    // the first official document, +0.3 where one is an official site, and
    // +0.1 for each further one. "Sources: 1" said the count and left the
    // reader to guess what turned it into 0.70. A derived pay figure prints
    // the same scale in its own block, so the two are comparable.
    setText(
      dom.verificationConfidence,
      data.isCandidate
        ? candidateWarning(data.discoveryMethod)
        : confidenceLine(data, confidence, documents.length),
    );
    // What kind of check this was, not just when. "Its own official page
    // names it" and "its parent's page lists it" are different claims, and a
    // failed check is a third; the panel must not collapse them into a date.
    const checkedOn = data.lastVerified
      ? new Date(data.lastVerified).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })
      : null;
    const METHOD_TEXT = {
      name_labelled_on_own_official_page: "Its own official page names it",
      name_labelled_on_parent_official_page: "Its parent's official page lists it",
      // Worded as what was read, not as what it proves. The page belongs to
      // the organisation that carries the post, so this is that organisation's
      // own account of its own leadership — which is evidence the post exists,
      // and is not evidence about who holds it or what it does.
      name_labelled_on_its_organisations_official_page: "Its organisation's own official page names it",
      listed_in_federal_register_agency_directory: "The Federal Register's agency directory lists it",
      // The archive is the previous administration's reported positions,
      // so this is a record of that period; the listing block below says so
      // and names the edition. The title is quoted where the archive gives
      // one, for the reason a post's page label is.
      listed_in_opm_plum_archive: "OPM's PLUM archive, the previous administration's reported positions, lists a post of this title under its organisation",
      listed_in_opm_current_plum_export: "OPM's current Plum Book export lists a post of this title",
      listed_in_us_government_manual: "The United States Government Manual carries an entry for it",
      listed_in_senate_committee_list: "The Senate's official committee list carries it",
      listed_in_house_clerk_committee_list: "The House Clerk's official committee list carries it",
      // The Manual is the government's own handbook of itself, and each
      // agency's entry carries that agency's own leadership table. Worded as
      // what was read: the entry lists a post of this name. It says nothing
      // about who holds it — the office holder's name is never read — and the
      // table's own "updated" date follows below, because some are years
      // older than the edition.
      listed_in_its_organisations_us_government_manual_entry:
        "The United States Government Manual lists it in its organisation's entry",
      // The Manual's TOP-LEVEL entry for the office itself, rather than an
      // agency's entry listing one of its officers. Two nodes carry it: the
      // President and the Vice President, neither of which any other route
      // in this project can reach.
      listed_as_its_own_entry_in_us_government_manual:
        "The United States Government Manual carries an entry for the office itself",
      // Worded as what was read and when. Every rule and notice ends with a
      // signature block naming the signing official and their title; this is
      // the title, never the name. The document and its date follow below,
      // because a signature is a fact about one moment and not about now.
      signed_a_federal_register_document:
        "An official signing a published Federal Register document stated this title",
    };
    const SOURCE_TEXT = {
      federal_register_agency_directory: "the Federal Register's agency directory",
      senate_committee_list: "the Senate's official committee list",
      house_clerk_committee_list: "the House Clerk's official committee list",
      us_government_manual: "the United States Government Manual",
    };
    let checkLine = "Not yet verified";
    const failureSource = data.verificationFailureSource;
    if (data.verificationFailure === "not_in_official_list" && failureSource && typeof failureSource === "object") {
      checkLine = `Checked${checkedOn ? ` ${checkedOn}` : ""} against ${SOURCE_TEXT[failureSource.source] || "an official list"}: it carries no unit of this name under "${failureSource.listedUnder}"`;
    } else if (data.verificationFailure === "not_found") {
      // Name the page. A negative a reader cannot check is worth no more
      // than a positive without a URL, and every positive here carries one.
      const failedOn = failureSource && typeof failureSource === "object" ? hostnameOf(failureSource.url) : "";
      const where = failedOn ? ` (${failedOn})` : "";
      checkLine = checkedOn
        ? `Checked ${checkedOn}: its official page${where} does not name it as a heading or link`
        : `Its official page${where} does not name it as a heading or link`;
    } else if (describeUnreadPage(data) || describeNoDocument(data)) {
      checkLine = describeUnreadPage(data) || describeNoDocument(data);
    } else if (checkedOn) {
      const how = METHOD_TEXT[String(data.verificationMethod || "")];
      const where = data.verificationMatchedIn === "navigation" ? " (in the site-wide navigation)" : "";
      // A committee matched with the graph's "Committee on" / "Subcommittee
      // on" prefix set aside quotes the page's own label, so the reader sees
      // what the page says and what the graph adds.
      const folded =
        data.verificationMatchRule === "committee_scaffolding_folded" && data.verificationMatchedText
          ? ` as "${data.verificationMatchedText}" (the graph's "Committee on" / "Subcommittee on" prefix set aside)`
          : "";
      // A post quotes its label unconditionally. "General Counsel" is the
      // name of 84 nodes in this graph and "Inspector General" of 72, so the
      // page and the words on it are the only things that tie a confirmation
      // to this post rather than another — showing the badge without them
      // would ask the reader to take the match on trust.
      const plumListing = data.positionListing && typeof data.positionListing === "object" ? data.positionListing : null;
      const currentListing =
        data.positionCurrentListing && typeof data.positionCurrentListing === "object" ? data.positionCurrentListing : null;
      const quoted =
        !folded
        && String(data.verificationMethod || "") === "name_labelled_on_its_organisations_official_page"
        && data.verificationMatchedText
          ? ` as "${data.verificationMatchedText}"`
          : String(data.verificationMethod || "") === "listed_in_opm_plum_archive" && plumListing && plumListing.listedTitle
            ? ` as "${plumListing.listedTitle}"${plumListing.listedOrganization ? ` under "${plumListing.listedOrganization}"` : ""}`
            : String(data.verificationMethod || "") === "listed_in_opm_current_plum_export" && currentListing && currentListing.listedTitle
              ? ` as "${currentListing.listedTitle}"${currentListing.organization ? ` under "${currentListing.organization}"` : ""}`
              : "";
      checkLine = how ? `${how}${where}${folded}${quoted} · checked ${checkedOn}` : `Last checked: ${checkedOn}`;
    }
    // A directory listing beside a page claim: a second, weaker claim, said
    // as itself, with the name and the parent exactly as the directory has them.
    const listing = data.directoryListing;
    const listingIsTheMethod = listing && typeof listing === "object" && /^listed_in_/.test(String(data.verificationMethod || ""));
    if (listing && typeof listing === "object" && !listingIsTheMethod) {
      checkLine += ` · also listed in ${SOURCE_TEXT[listing.source] || "an official directory"} as "${listing.listedName}"${
        listing.parentListedName ? ` under "${listing.parentListedName}"` : ""
      }`;
    } else if (listing && typeof listing === "object") {
      checkLine += ` as "${listing.listedName}"${listing.parentListedName ? ` under "${listing.parentListedName}"` : ""}`;
    }
    // The Government Manual, beside a page claim or as the claim itself. The
    // title it prints is quoted for the reason a post's page label is: this
    // graph carries "General Counsel" 84 times and "Inspector General" 72,
    // so the agency and the exact words are what tie the listing to this
    // post. The leadership table's own "Sources of Information were updated"
    // footer is printed verbatim where the Manual gives one — GAO's says
    // 2-2019 against a 2025-12-31 edition, and a reader is entitled to know
    // that before reading the badge as current.
    const govman = data.govmanListing;
    if (govman && typeof govman === "object") {
      const already = /government_manual/.test(String(data.verificationMethod || ""));
      const quoted = govman.listedTitle ? ` as "${govman.listedTitle}"` : "";
      const under = govman.listedUnder ? ` under "${govman.listedUnder}"` : "";
      checkLine += already
        ? `${quoted}${under}`
        : ` · also listed in the United States Government Manual${quoted}${under}`;
      if (govman.edition) checkLine += ` (${govman.edition} edition)`;
      if (govman.tableFooter) checkLine += ` — the Manual says of that table: "${govman.tableFooter}"`;
    }
    // The Manual's entry for the unit ITSELF (the organisation route), as
    // distinct from a leadership-table row naming a post. Says the name as
    // the Manual prints it and where the Manual files it, because the
    // hierarchy is the claim the placement line then checks against the tree.
    const govmanEntry = data.govmanEntry;
    if (govmanEntry && typeof govmanEntry === "object") {
      const alreadyEntry = String(data.verificationMethod || "") === "listed_in_us_government_manual";
      const asName = govmanEntry.listedName ? ` as "${govmanEntry.listedName}"` : "";
      const filed = govmanEntry.parentListedName ? `, filed under "${govmanEntry.parentListedName}"` : ", as a top-level entry";
      const edition = govmanEntry.edition ? ` (${govmanEntry.edition} edition)` : "";
      checkLine += alreadyEntry
        ? `${asName}${filed}${edition}`
        : ` · the United States Government Manual also carries an entry for it${asName}${filed}${edition}`;
    }
    // The Manual's top-level entry FOR an office. A different claim again:
    // not an agency's entry listing an officer, but an entry whose subject
    // IS the office. No placement is ever claimed from it — one entry was
    // read and it yields one observation.
    const govmanOffice = data.govmanOfficeEntry;
    if (govmanOffice && typeof govmanOffice === "object") {
      const alreadyOffice = String(data.verificationMethod || "") === "listed_as_its_own_entry_in_us_government_manual";
      const heading = govmanOffice.listedName ? ` headed "${govmanOffice.listedName}"` : "";
      const printedAs =
        govmanOffice.matchedName && govmanOffice.matchedName !== govmanOffice.listedName
          ? `, which prints the office as "${govmanOffice.matchedName}"`
          : "";
      const officeEdition = govmanOffice.edition ? ` (${govmanOffice.edition} edition)` : "";
      checkLine += alreadyOffice
        ? `${heading}${printedAs}${officeEdition}`
        : ` · the United States Government Manual also carries a top-level entry for the office${heading}${printedAs}${officeEdition}`;
    }
    // A Federal Register signature, beside any other claim or as the claim
    // itself. The document and its publication date are printed because that
    // is the whole of what a signature establishes: the post existed and was
    // filled on that day. The signer is never named — the name line of the
    // block is read only so as to be excluded — so the sentence must not read
    // as a statement about who holds the post now.
    const signature = data.federalRegisterSignature;
    if (signature && typeof signature === "object") {
      const already = String(data.verificationMethod || "") === "signed_a_federal_register_document";
      const quoted = signature.listedTitle ? ` as "${signature.listedTitle}"` : "";
      const kind = String(signature.documentType || "document").toLowerCase();
      const asDate = (value) =>
        value ? new Date(`${value}T00:00:00Z`).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" }) : "";
      // The Register states a signing date on some documents and not others.
      // Where it does not, the only date that can be cited is the day it was
      // published, and the signature is necessarily on or before it.
      const signed = asDate(signature.signingDate);
      const published = asDate(signature.publicationDate);
      const when = signed ? `, signed ${signed}` : published ? `, published ${published}` : "";
      const doc = `${kind} ${signature.documentNumber}${when}`;
      checkLine += already
        ? `${quoted} on ${doc}`
        : ` · an official signing Federal Register ${doc} stated this title${quoted}`;
      if (signature.occurrences > 1) checkLine += ` (${signature.occurrences} of the documents read carry it)`;
      checkLine += signed
        ? ` — the office was filled on that day`
        : ` — the office was filled when that document was signed, on or before the day it was published`;
      checkLine += `; the signer's name is not read, and this says nothing about who holds it now`;
    }
    // Both facts, where both are true: a directory lists it, and its own
    // page was read and did not name it. Withdrawing the badge is right —
    // the node has a source — but the read still happened.
    // The whole point of the alternative-names table, said in words: the page
    // or the entry did NOT print the name above. Both names are quoted — the
    // graph's and the source's — with the basis the reviewed table states for
    // taking them to be one unit, and the sentence says plainly when a claim
    // resting only on this is held at "partial". An organisation-scoped match
    // says whose name it was, because the post's own title matched outright
    // and only its agency needed the table.
    const aliasMatch = data.verificationAliasMatch;
    if (aliasMatch && typeof aliasMatch === "object" && aliasMatch.alias) {
      checkLine +=
        aliasMatch.scope === "organisation"
          ? ` · the source files it under its organisation by a different recorded name, "${aliasMatch.alias}", which is not what this graph calls that unit`
          : ` · the source names it "${aliasMatch.alias}", not "${data.name || ""}", and that alternative is a reviewed entry in this project's own table`;
      if (aliasMatch.basis) checkLine += ` — the reviewed basis for treating the two as one unit: ${aliasMatch.basis}`;
      if (aliasMatch.gradedAtMost === "partial") {
        checkLine += " · nothing else names this unit, so the check is graded no higher than partial";
      }
    }
    const readNotNamed = data.pageReadNotNamed;
    if (readNotNamed && typeof readNotNamed === "object" && readNotNamed.url) {
      const on = readNotNamed.checkedAt
        ? new Date(readNotNamed.checkedAt).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })
        : null;
      checkLine += ` · its own page (${hostnameOf(readNotNamed.url)}) was read${on ? ` ${on}` : ""} and does not name it`;
    }
    setText(dom.verificationLastVerified, checkLine);
  }
  renderPlacementLine(data, isRoot);
  renderSupersededNotice(data);

  dom.verificationSources.replaceChildren();
  const sourcesLabel = document.createElement("div");
  sourcesLabel.textContent = "Sources";
  sourcesLabel.style.marginTop = "6px";
  sourcesLabel.style.color = "var(--text-2)";
  dom.verificationSources.appendChild(sourcesLabel);

  if (linkableSources.length === 0) {
    const empty = document.createElement("div");
    empty.textContent = "No confirming sources recorded.";
    empty.style.color = "var(--text-3)";
    dom.verificationSources.appendChild(empty);
    return;
  }

  // One row per document: a page stored under several anchors is listed once,
  // linked at the anchor this node was placed from where it has one.
  for (const group of documents) {
    const url = group.length === 1 ? group[0] : group.includes(data.placementUrl) ? data.placementUrl : documentKey(group[0]);
    const parsed = new URL(url);
    const link = document.createElement("a");
    link.href = url;
    link.target = "_blank";
    link.rel = "noreferrer noopener";
    link.textContent = group.length === 1 ? `• ${parsed.hostname}` : `• ${parsed.hostname} (one page, stored ${group.length} times)`;
    link.style.color = "var(--text-2)";
    dom.verificationSources.appendChild(link);
  }
  // sourceTypes is a set of labels, not a list parallel to sourceUrls.
  const typeLabels = sourceTypes.filter((label) => label && label !== "candidate_discovery" && label !== "unknown");
  if (typeLabels.length > 0) {
    const types = document.createElement("div");
    types.textContent = `Source types: ${typeLabels.join(", ")}`;
    types.style.color = "var(--text-3)";
    dom.verificationSources.appendChild(types);
  }
}

function isHttpUrl(value) {
  try {
    const parsed = new URL(String(value));
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch (_error) {
    return false;
  }
}

function renderOriginTrace(nodeObj) {
  const originTrace = state.graph?.getOriginTrace?.() || [];
  const traceMatchesSelected =
    originTrace.length > 0 && originTrace[originTrace.length - 1]?.data?.id === nodeObj.data.id;

  if (!traceMatchesSelected && state.tracedNodeId && state.tracedNodeId !== nodeObj.data.id) {
    state.graph.clearOriginTrace();
    state.tracedNodeId = null;
  }

  if (!traceMatchesSelected) {
    dom.originWrap.style.display = "none";
    dom.originList.replaceChildren();
    setText(dom.btnTraceOrigin, "Trace Origin");
    dom.btnTraceOrigin.disabled = Boolean(nodeObj.isCluster);
    return;
  }

  state.tracedNodeId = nodeObj.data.id;
  dom.originWrap.style.display = "block";
  dom.originList.replaceChildren();

  // The full root-to-node path, every step by its whole name, each row a
  // real button. This list was once removed as a duplicate of the breadcrumb;
  // the owner asked for it back (2026-09-23), and the breadcrumb is not the
  // same thing: it truncates any name past 28 characters, so on a deep post
  // ("Chief — Environmental Management" under a VISN under the VHA) the
  // breadcrumb shows six ellipses and this list shows six names. The glowing
  // path through the 3D scene (graph.js's pathGlowPool) is what the button
  // also switches on, and the line beneath the list says so.
  const fragment = document.createDocumentFragment();
  originTrace.forEach((item, index) => {
    const row = document.createElement("div");
    row.style.display = "flex";
    row.style.alignItems = "flex-start";
    row.style.gap = "8px";
    row.style.color = item.data.color || "#d4c4a1";
    row.style.paddingLeft = `${index * 10}px`;
    row.style.lineHeight = "1.4";

    const marker = document.createElement("span");
    marker.textContent = index === 0 ? "•" : "→";
    marker.style.color = "rgba(220, 210, 180, 0.75)";
    marker.style.flex = "0 0 auto";
    row.appendChild(marker);

    const label = document.createElement("span");
    label.textContent = item.data.name;
    row.appendChild(label);

    if (index === originTrace.length - 1) {
      const here = document.createElement("span");
      here.textContent = "(this node)";
      here.style.color = "var(--text-2)";
      here.style.fontSize = "12px";
      here.style.marginLeft = "4px";
      row.appendChild(here);
    }

    makeInteractiveRow(row, `Go to ${item.data.name}`, () => state.graph.setSelectedNode(item));
    fragment.appendChild(row);
  });
  dom.originList.appendChild(fragment);

  const confirmation = document.createElement("div");
  confirmation.style.color = "var(--text-2)";
  confirmation.style.fontSize = "12px";
  confirmation.style.lineHeight = "1.5";
  confirmation.style.marginTop = "4px";
  confirmation.textContent = `${originTrace.length} step${originTrace.length === 1 ? "" : "s"} from the root; the same path is highlighted in the scene above.`;
  dom.originList.appendChild(confirmation);

  setText(dom.btnTraceOrigin, "Hide Origin");
  dom.btnTraceOrigin.disabled = false;
}

const COST_MAGNITUDES = [
  [1e12, "trillion"],
  [1e9, "billion"],
  [1e6, "million"],
  [1e3, "thousand"],
];

const COST_BASIS_PHRASES = {
  subtree_weight: "how many units sit beneath it",
  employee_weight: "staff count",
  budget_weight: "reported budget",
  annual_budget_weight: "reported annual budget",
  direct_outlay_weight: "reported outlays",
  implied_budget_weight: "a budget implied from its siblings' reported budgets and its size",
  implied_employee_weight: "a staff count implied from its siblings' reported staff and its size",
  disbursement_weight: "what the chamber's own statement says it paid out for each committee over one period",
  implied_disbursement_weight: "a payout implied from its sibling committees' reported payouts and its size",
  combined_statement_weight: "each unit's net outlays for the last completed fiscal year, as the Treasury's Combined Statement prints them for its accounts",
  implied_combined_statement_weight: "a figure implied from its sibling units' Combined Statement net outlays and its size",
  post_unweighted_beside_dollar_figures: "no weight: a post takes none in a split by dollar figures",
};

const COST_STATUS_COPY = {
  root_total: {
    label: "Measured",
    tone: "measured",
    // Deliberately does not name a period: the anchor may be year-to-date, and
    // the period line above this carries the actual timeframe.
    note: "U.S. Treasury outlays, from the Monthly Treasury Statement.",
  },
  official: {
    label: "Measured",
    tone: "measured",
    note: "U.S. Treasury outlays reported for this unit in the Monthly Treasury Statement (Table 5).",
  },
  scaled_official: {
    // The figure shown is the parent's cap, not the Treasury figure, so it is
    // an estimate; the note carries the measured number.
    label: "Estimate (Treasury line capped)",
    tone: "estimate",
    note: "The Treasury reported more than fits within the parent's estimated share; the figure shown is that cap.",
  },
  allocated: { label: "Estimate", tone: "estimate", note: "" },
  unavailable: {
    label: "Not available",
    tone: "none",
    note: "No cost figure could be traced to a source.",
  },
};

// The Treasury anchor's period lives on the graph root's __budgetSummary, not on
// each node — but every figure below the root is apportioned from that same
// total, so the period applies to all of them.
let graphBudgetSummary = null;
// Documents the viewer copy stores once on the root (`__sharedDocuments`) and
// a block names by `documentsRef`; graph.json keeps each block whole.
let graphSharedDocuments = {};
function setGraphSharedDocuments(shared, heldPayDocuments) {
  graphSharedDocuments = shared && typeof shared === "object" ? { ...shared } : {};
  // The pay blanks' one list (pay_no_document.py) sits on the root as
  // `__heldPayDocuments` in both copies and every block refers to it by name.
  if (Array.isArray(heldPayDocuments)) graphSharedDocuments.heldPayDocuments = heldPayDocuments;
}
function documentsOfBlock(block) {
  if (!block || typeof block !== "object") return [];
  if (Array.isArray(block.documents)) return block.documents;
  const shared = block.documentsRef ? graphSharedDocuments[block.documentsRef] : null;
  return Array.isArray(shared) ? shared : [];
}

function setGraphBudgetSummary(summary) {
  graphBudgetSummary = summary && typeof summary === "object" ? summary : null;
}

// The source registry (data/source_registry.json, derived by freshness.py onto
// the root as `__sourceRegistry`): each source's cycle, the copy in use and
// the dates by which the next copy was expected. The status is recomputed
// here against the READER's date, not copied from the build, so a figure's
// source reads "overdue" the day it becomes so and not on the next build.
let graphSourceRegistry = null;
function setGraphSourceRegistry(block) {
  graphSourceRegistry = block && typeof block === "object" && Array.isArray(block.sources) ? block : null;
}
function isoToday() {
  return new Date().toISOString().slice(0, 10);
}
function daysBetween(fromIso, toIso) {
  return Math.round((Date.parse(`${toIso}T00:00:00Z`) - Date.parse(`${fromIso}T00:00:00Z`)) / 86400000);
}
function dottedValue(value, path) {
  let cursor = value;
  for (const part of String(path).split(".")) {
    if (!cursor || typeof cursor !== "object") return undefined;
    cursor = cursor[part];
  }
  return cursor;
}
// `where` is a list of [path, wanted] pairs (freshness.where_matches): a
// list, so nothing here enumerates an object's keys.
function whereMatches(block, where) {
  if (!Array.isArray(where)) return true;
  for (const [path, wanted] of where) {
    const actual = dottedValue(block, path);
    if (wanted && typeof wanted === "object" && "prefix" in wanted) {
      if (!String(actual == null ? "" : actual).startsWith(String(wanted.prefix))) return false;
    } else if (String(actual == null ? "" : actual) !== String(wanted)) {
      return false;
    }
  }
  return true;
}
// Mirrors freshness.node_uses_source: a string names a block field, {field,
// where} scopes it, {costStatus} names a measured cost, {nodeWhere} tests
// node-level keys.
function nodeUsesSource(node, graphFields) {
  for (const spec of Array.isArray(graphFields) ? graphFields : []) {
    if (typeof spec === "string") {
      if (node[spec] && typeof node[spec] === "object") return true;
    } else if (spec && typeof spec === "object") {
      if (Array.isArray(spec.costStatus)) {
        if (spec.costStatus.includes(String(node.cost_status || ""))) return true;
      } else if (spec.nodeWhere) {
        if (whereMatches(node, spec.nodeWhere)) return true;
      } else if (spec.field) {
        const block = node[spec.field];
        if (block && typeof block === "object" && whereMatches(block, spec.where)) return true;
      }
    }
  }
  return false;
}
// The status as of `today` (ISO), mirroring freshness.status_at; a per-node
// date (a page's own lastVerified) replaces the registry's copy date for a
// source read node by node.
function sourceStatusToday(entry, today, nodeDate) {
  const kind = String((entry.cadence || {}).kind || "");
  const copyDate = nodeDate || (entry.copy || {}).date || null;
  const expected = entry.expected || {};
  if (kind === "closed_record") return { status: "closed_record", copyDate };
  if (kind === "on_republication") {
    let due = expected.recheckDue || null;
    if (nodeDate && entry.cadence && entry.cadence.recheckDays) {
      const base = new Date(`${nodeDate}T00:00:00Z`);
      base.setUTCDate(base.getUTCDate() + Number(entry.cadence.recheckDays));
      due = base.toISOString().slice(0, 10);
    }
    if (!due) return { status: "copy_date_unknown", copyDate };
    return { status: today > due ? "recheck_due" : "current", copyDate, recheckDue: due };
  }
  if (!copyDate || !expected.expectedBy) return { status: "copy_date_unknown", copyDate };
  if (today <= expected.expectedBy) return { status: "current", copyDate, expectedBy: expected.expectedBy, next: expected.next };
  if (today <= expected.overdueAfter) return { status: "newer_edition_expected", copyDate, expectedBy: expected.expectedBy, overdueAfter: expected.overdueAfter, next: expected.next };
  return { status: "overdue", copyDate, expectedBy: expected.expectedBy, overdueAfter: expected.overdueAfter, next: expected.next, daysLate: daysBetween(expected.expectedBy, today) };
}
function freshnessSentence(entry, verdict) {
  const copy = entry.copy || {};
  const read = copy.fetchedAt && copy.fetchedAt !== verdict.copyDate ? `, last read ${copy.fetchedAt}` : "";
  switch (verdict.status) {
    case "closed_record":
      return `${entry.label}: a closed record (${copy.basis || copy.meaning}); nothing newer is expected.`;
    case "recheck_due":
      return `${entry.label}: no fixed publication cycle; the copy in use was read ${verdict.copyDate}, and a re-check was due after ${verdict.recheckDue} and has not been made.`;
    case "newer_edition_expected":
      return `${entry.label}: a newer edition was expected by ${verdict.expectedBy} and is not yet in use here; the copy in use is dated ${verdict.copyDate}${read}. Counted overdue after ${verdict.overdueAfter}.`;
    case "overdue":
      return `OVERDUE — ${entry.label}: the edition for ${verdict.next} was expected by ${verdict.expectedBy}, ${verdict.daysLate} days ago; the copy in use is dated ${verdict.copyDate}${read}.`;
    case "copy_date_unknown":
      return `${entry.label}: the date of the copy in use could not be read.`;
    default:
      if (String((entry.cadence || {}).kind || "") === "on_republication") {
        return `${entry.label}: no fixed publication cycle; the copy in use was read ${verdict.copyDate}; a re-check is due after ${verdict.recheckDue}.`;
      }
      return `${entry.label}: the copy in use is dated ${verdict.copyDate} (${copy.meaning}); the next edition is expected by ${verdict.expectedBy}.`;
  }
}
// What the last build changed (output/change_history.json, written by
// scripts/build_change_history.py against the graph published before it).
// Loaded once at boot; the card renders the latest entry and the panel says,
// per node, what changed for it. A missing file disables both quietly: the
// record is a reader feature, never a claim about the data.
let graphChangeHistory = [];
function changeHistoryUrl() {
  const sources = window.GRAPH_DATA_SOURCES || {};
  return "changeHistory" in sources ? sources.changeHistory : "./output/change_history.json";
}
async function loadChangeHistory() {
  const url = changeHistoryUrl();
  if (!url) return;
  try {
    const response = await fetch(url, { cache: "no-store" });
    if (!response.ok) return;
    const data = await response.json();
    if (Array.isArray(data)) graphChangeHistory = data.filter((e) => e && typeof e === "object" && typeof e.summary === "string");
  } catch (error) {
    graphChangeHistory = [];
  }
  renderChangeHistory(0);
}
function latestChangeEntry() {
  return graphChangeHistory.length ? graphChangeHistory[0] : null;
}
function exactMoney(value) {
  const amount = toFiniteAmount(value);
  return amount === null ? "amount not stated" : `${amount < 0 ? "-" : ""}$${Math.round(Math.abs(amount)).toLocaleString("en-US")}`;
}
// The record names rules, fields, methods and sources by their internal ids.
// A reader gets words; an id with no entry here is spelled out, never hidden.
// A rule's label names what was checked, never the passing result: the same
// label prints after "TRIPPED", where an asserted pass would be false.
const CHANGE_RULE_LABELS = {
  node_count_drops: "Node count",
  anchor_lost: "Government-wide total",
  anchor_period_goes_backwards: "Statement date order",
  measured_cost_moved_without_a_new_statement: "Measured costs against the statement",
  pay_claims_withdrawn_above_5_percent: "Pay claims withdrawn (limit 5%)",
  rebuilt_without_a_statement: "Treasury statement reading",
};
const CHANGE_FIELD_LABELS = {
  positionStatutoryPay: "statutory rate of pay",
  positionSchedulePay: "Executive Schedule rate",
  positionPayRate: "rate for the level a PLUM listing reports",
  positionGradePay: "base pay range",
  positionCurrentPay: "rate in OPM's current Plum Book export",
  positionReportedPay: "salary in the White House staff report",
  positionDerivedPay: "pay derived from a statute",
  positionTierPay: "pay range for a tier",
  positionTierReferencePay: "pay set by reference to an Executive Schedule level",
  positionMilitaryPay: "military basic pay",
  usaspendingOutlays: "USAspending gross outlays",
  ombBudget: "OMB budget figures",
  auditedNetCost: "Treasury audited net cost",
  committeeDisbursements: "chamber disbursements",
  combinedStatementOutlays: "Treasury Combined Statement outlays",
  spendingByKind: "obligations by object class",
  payrollOfficial: "OPM FedScope civilian pay",
  verificationMethod: "existence check",
  placementMethod: "placement check",
};
const CHANGE_STATUS_LABELS = {
  official: "measured",
  root_total: "measured",
  allocated: "an estimate",
  scaled_official: "an estimate",
  unavailable: "no figure",
};

function spellOutId(id) {
  return String(id || "")
    .replace(/_/g, " ")
    .replace(/\bopm\b/g, "OPM")
    .replace(/\bus\b/g, "U.S.")
    .replace(/\bplum\b/g, "PLUM")
    .replace(/\bfederal register\b/g, "Federal Register")
    .replace(/\bhouse clerk\b/g, "House Clerk")
    .replace(/\bsenate\b/g, "Senate")
    .replace(/\bgovernment manual\b/g, "Government Manual");
}

function changeFieldLabel(field) {
  return CHANGE_FIELD_LABELS[field] || spellOutId(field);
}

function changeStatusLabel(status) {
  return CHANGE_STATUS_LABELS[status] || spellOutId(status);
}

function changeSourceLabel(id) {
  const entry = graphSourceRegistry?.sources.find((source) => source.id === id);
  return entry?.label || spellOutId(id);
}

// A pay record's figure is a list: one rate, or a range's two bounds.
function changePayFigure(value) {
  return Array.isArray(value) ? value.map(exactMoney).join(" – ") : exactMoney(value);
}

function changeList(items, format, limit = 15) {
  const list = document.createElement("ul");
  list.className = "ch-list";
  for (const item of items.slice(0, limit)) {
    const li = document.createElement("li");
    li.textContent = format(item);
    list.appendChild(li);
  }
  if (items.length > limit) {
    const li = document.createElement("li");
    li.textContent = `… and ${items.length - limit} more, in the full record (see Download)`;
    list.appendChild(li);
  }
  return list;
}
function renderChangeHistory(index) {
  const body = document.getElementById("change-history-body");
  const sub = document.getElementById("change-history-sub");
  const foot = document.getElementById("change-history-foot");
  if (!body) return;
  body.textContent = "";
  const entry = graphChangeHistory[index] || null;
  if (!entry) {
    sub.textContent = "No build has recorded what it changed yet";
    body.textContent = "The record each build writes of what it changed is not available, so nothing can be said here about what moved since the last update.";
    if (foot) foot.textContent = "";
    return;
  }
  sub.textContent = `Build of ${String(entry.builtAt || "").slice(0, 16).replace("T", " ")} UTC, against the graph published before it`;
  if (graphChangeHistory.length > 1) {
    const select = document.createElement("select");
    select.id = "change-history-builds";
    select.setAttribute("aria-label", "Choose which build to read");
    graphChangeHistory.forEach((e, i) => {
      const option = document.createElement("option");
      option.value = String(i);
      option.textContent = `${String(e.builtAt || "").slice(0, 16).replace("T", " ")} — ${e.budget && e.budget.held ? "HELD" : "within the budget"}`;
      if (i === index) option.selected = true;
      select.appendChild(option);
    });
    select.addEventListener("change", () => renderChangeHistory(Number(select.value)));
    body.appendChild(select);
  }
  const verdict = document.createElement("p");
  verdict.className = entry.budget && entry.budget.held ? "ch-held" : "ch-ok";
  verdict.textContent = entry.budget && entry.budget.held
    ? "HELD by the change budget: this build was not to be published until a person had looked at the review queue."
    : "Within the change budget.";
  body.appendChild(verdict);
  const summary = document.createElement("p");
  summary.className = "ch-summary";
  summary.textContent = entry.summary;
  body.appendChild(summary);
  const section = (title, items, format, limit) => {
    if (!Array.isArray(items) || !items.length) return;
    const block = document.createElement("div");
    block.className = "rg-point";
    const h = document.createElement("h3");
    h.textContent = `${title} (${items.length})`;
    block.appendChild(h);
    block.appendChild(changeList(items, format, limit));
    body.appendChild(block);
  };
  if (entry.budget && Array.isArray(entry.budget.rules)) {
    section("The budget, rule by rule", entry.budget.rules, (r) => `${r.tripped ? "TRIPPED" : "ok"} — ${CHANGE_RULE_LABELS[r.rule] || spellOutId(r.rule)}: ${r.detail}`, 10);
  }
  if (!entry.trimmed) {
    const m = entry.measuredCosts || {};
    section("Measured costs that moved", m.moved || [], (x) => `${x.name}: ${exactMoney(x.before)} → ${exactMoney(x.after)}${x.percent === null || x.percent === undefined ? "" : ` (${x.percent}%)`}`);
    section("Units that gained a measured figure", m.gained || [], (x) => `${x.name}: ${exactMoney(x.after)} (was ${changeStatusLabel(x.before_status)})`);
    section("Units that lost a measured figure", m.lost || [], (x) => `${x.name}: was ${exactMoney(x.before)} (now ${changeStatusLabel(x.after_status)})`);
    const n = entry.nodes || {};
    section("Nodes added", n.added || [], (x) => `${x.name} (${x.type})`);
    section("Nodes removed", n.removed || [], (x) => `${x.name} (${x.type})`);
    section("Units newly marked as replaced", n.newlySuperseded || [], (x) => `${x.name}${x.supersededOn ? `, as of ${x.supersededOn}` : ""}`);
    section("Nodes renamed", n.renamed || [], (x) => `${x.before} → ${x.after}`);
    const p = entry.pay || {};
    section("Pay claims added", p.added || [], (x) => `${x.name}: ${changeFieldLabel(x.field)}`);
    section("Pay claims withdrawn, and why", p.withdrawn || [], (x) => `${x.name}: ${changeFieldLabel(x.field)} — ${x.why}`);
    section("Pay figures that changed", p.moved || [], (x) => `${x.name}: ${changeFieldLabel(x.field)} ${changePayFigure(x.before)} → ${changePayFigure(x.after)}`);
    const e = entry.evidence || {};
    section("Evidence withdrawn, and why", e.withdrawn || [], (x) => `${x.name}: ${changeFieldLabel(x.field)}, ${spellOutId(x.method)} — ${x.why}`);
    section("Evidence added", e.added || [], (x) => `${x.name}: ${changeFieldLabel(x.field)}, ${spellOutId(x.method)}`);
    section("Sources whose copy changed", (entry.sources || {}).changed || [], (x) => `${changeSourceLabel(x.id)}: ${x.before || "—"} → ${x.after} (${spellOutId(x.status)})`, 30);
  }
  if (foot) {
    foot.textContent = `The full record is in the Download card (change_history.json). The review queue holds ${typeof entry.reviewQueueOpen === "number" ? entry.reviewQueueOpen : "its"} open items, and is the one thing a person is asked to look at between builds.`;
  }
}
function setChangeHistoryOpen(open) {
  const wrap = document.getElementById("change-history");
  if (!wrap) return;
  wrap.classList.toggle("open", open);
  wrap.setAttribute("aria-hidden", open ? "false" : "true");
  if (open) focusDialogAtTop("btn-change-history-close", "change-history-card");
  else document.getElementById("btn-change-history")?.focus();
}
function bindChangeHistory() {
  const wrap = document.getElementById("change-history");
  const opener = document.getElementById("btn-change-history");
  const close = document.getElementById("btn-change-history-close");
  if (opener) opener.addEventListener("click", () => setChangeHistoryOpen(true));
  if (close) close.addEventListener("click", () => setChangeHistoryOpen(false));
  if (wrap) wrap.addEventListener("click", (event) => { if (event.target === wrap) setChangeHistoryOpen(false); });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && wrap && wrap.classList.contains("open")) {
      event.preventDefault();
      setChangeHistoryOpen(false);
    }
  });
  loadChangeHistory();
}
// What the last build changed for THIS node, under the cost block
// (`#info-changes`), read off the latest entry's own lists by node id.
function buildChangeLines(node) {
  const entry = latestChangeEntry();
  if (!entry || entry.trimmed || !node || !Array.isArray(entry.touched) || !entry.touched.includes(node.id)) return null;
  const lines = [];
  const byId = (items) => (Array.isArray(items) ? items.filter((x) => x.id === node.id) : []);
  for (const x of byId((entry.measuredCosts || {}).moved)) lines.push(`measured cost ${exactMoney(x.before)} → ${exactMoney(x.after)} (statement ${entry.anchor.before.recordDate} → ${entry.anchor.after.recordDate})`);
  for (const x of byId((entry.measuredCosts || {}).gained)) lines.push(`gained a measured figure, ${exactMoney(x.after)}; it was ${changeStatusLabel(x.before_status)}`);
  for (const x of byId((entry.measuredCosts || {}).lost)) lines.push(`lost its measured figure of ${exactMoney(x.before)}; it is now ${changeStatusLabel(x.after_status)}`);
  for (const x of byId((entry.nodes || {}).added)) lines.push("added in this build");
  for (const x of byId((entry.nodes || {}).newlySuperseded)) lines.push(`marked as replaced${x.supersededOn ? ` as of ${x.supersededOn}` : ""}`);
  for (const x of byId((entry.nodes || {}).renamed)) lines.push(`renamed from "${x.before}"`);
  for (const x of byId((entry.nodes || {}).reparented)) lines.push(`moved from under ${x.before} to under ${x.after}`);
  for (const x of byId((entry.pay || {}).added)) lines.push(`pay claim added: ${changeFieldLabel(x.field)}`);
  for (const x of byId((entry.pay || {}).withdrawn)) lines.push(`pay claim withdrawn: ${changeFieldLabel(x.field)} — ${x.why}`);
  for (const x of byId((entry.pay || {}).moved)) lines.push(`pay figure changed: ${changeFieldLabel(x.field)} ${changePayFigure(x.before)} → ${changePayFigure(x.after)}`);
  for (const x of byId((entry.evidence || {}).added)) lines.push(`evidence added: ${changeFieldLabel(x.field)}, ${spellOutId(x.method)}`);
  for (const x of byId((entry.evidence || {}).withdrawn)) lines.push(`evidence withdrawn: ${changeFieldLabel(x.field)}, ${spellOutId(x.method)} — ${x.why}`);
  for (const x of byId((entry.evidence || {}).changed)) lines.push(`${changeFieldLabel(x.field)} changed: ${spellOutId(x.before)} → ${spellOutId(x.after)}`);
  const sourced = entry.sourcedFigures || {};
  for (const field of ["usaspendingOutlays", "ombBudget", "auditedNetCost", "committeeDisbursements", "combinedStatementOutlays", "spendingByKind", "payrollOfficial"]) {
    const changes = sourced[field];
    if (!changes) continue;
    for (const x of byId(changes.added)) lines.push(`${changeFieldLabel(field)} added`);
    for (const x of byId(changes.withdrawn)) lines.push(`${changeFieldLabel(field)} withdrawn — ${x.why}`);
    for (const x of byId(changes.moved)) lines.push(`${changeFieldLabel(field)} ${exactMoney(x.before)} → ${exactMoney(x.after)}`);
  }
  // An official headcount is a count of people, not dollars, and names the table and period it came from.
  const headcount = sourced.employeesOfficial;
  if (headcount) {
    for (const x of byId(headcount.added)) lines.push("official headcount added");
    for (const x of byId(headcount.withdrawn)) lines.push(`official headcount withdrawn — ${x.why}`);
    for (const x of byId(headcount.moved)) {
      lines.push(`official headcount ${Number(x.before).toLocaleString("en-US")} (${x.sourceBefore}) → ${Number(x.after).toLocaleString("en-US")} (${x.sourceAfter})`);
    }
  }
  if (!lines.length) return null;
  const host = document.createElement("div");
  host.id = "info-changes";
  host.className = "info-cost-note";
  const head = document.createElement("strong");
  head.textContent = `Changed in the build of ${String(entry.builtAt || "").slice(0, 10)}:`;
  host.appendChild(head);
  const list = document.createElement("ul");
  list.className = "info-cost-components";
  list.setAttribute("aria-label", "What the last build changed for this node");
  list.style.listStyle = "none";
  list.style.margin = "4px 0 0";
  list.style.padding = "0 0 0 10px";
  for (const line of lines) {
    const li = document.createElement("li");
    li.textContent = line;
    list.appendChild(li);
  }
  host.appendChild(list);
  return host;
}

// The downloads card (Part 2, "Export / download"): the files the site
// serves, each with what it is and its size as the server reports it when the
// card opens. The list lives in index.html's GRAPH_DATA_SOURCES.downloads so
// the page names its own files; nothing here invents a path.
function downloadList() {
  const sources = window.GRAPH_DATA_SOURCES || {};
  return Array.isArray(sources.downloads) ? sources.downloads.filter((d) => Array.isArray(d) && d.length >= 3) : [];
}
function formatBytes(n) {
  if (!Number.isFinite(n)) return "size unknown";
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}
async function renderDownloads() {
  const body = document.getElementById("download-body");
  const foot = document.getElementById("download-foot");
  if (!body) return;
  body.textContent = "";
  const items = downloadList();
  if (!items.length) {
    body.textContent = "This page names no files to download.";
    return;
  }
  for (const [href, name, what] of items) {
    const item = document.createElement("div");
    item.className = "dl-item";
    const link = document.createElement("a");
    link.href = href;
    link.download = name;
    link.textContent = name;
    link.setAttribute("aria-label", `Download ${name}`);
    item.appendChild(link);
    const size = document.createElement("span");
    size.className = "dl-size";
    size.textContent = "…";
    item.appendChild(size);
    const p = document.createElement("p");
    p.textContent = what;
    item.appendChild(p);
    body.appendChild(item);
    fetch(href, { method: "HEAD", cache: "no-store" })
      .then((r) => { size.textContent = r.ok ? formatBytes(Number(r.headers.get("content-length"))) : "not served"; })
      .catch(() => { size.textContent = "size unknown"; });
  }
  if (foot) {
    foot.textContent = "Every figure in these files carries its status, period and source as the panel shows them: an estimate is marked allocated, a measured cost official, and a blank is a blank. The CSV is regenerated with the graph by scripts/export_flat_csv.py.";
  }
}
function setDownloadOpen(open) {
  const wrap = document.getElementById("download");
  if (!wrap) return;
  wrap.classList.toggle("open", open);
  wrap.setAttribute("aria-hidden", open ? "false" : "true");
  if (open) {
    renderDownloads();
    focusDialogAtTop("btn-download-close", "download-card");
  } else {
    document.getElementById("btn-download")?.focus();
  }
}
function bindDownloads() {
  const wrap = document.getElementById("download");
  const opener = document.getElementById("btn-download");
  const close = document.getElementById("btn-download-close");
  if (opener) opener.addEventListener("click", () => setDownloadOpen(true));
  if (close) close.addEventListener("click", () => setDownloadOpen(false));
  if (wrap) wrap.addEventListener("click", (event) => { if (event.target === wrap) setDownloadOpen(false); });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && wrap && wrap.classList.contains("open")) {
      event.preventDefault();
      setDownloadOpen(false);
    }
  });
}

// The sources behind this node and how fresh each is: one line per registry
// source whose fields the node carries, status as of today. `#info-freshness`.
function buildFreshnessLines(node) {
  if (!graphSourceRegistry || !node) return null;
  const today = isoToday();
  const used = graphSourceRegistry.sources.filter((entry) => nodeUsesSource(node, entry.graphFields));
  if (!used.length) return null;
  const host = document.createElement("div");
  host.id = "info-freshness";
  host.className = "info-cost-note";
  const verdicts = used.map((entry) => {
    const nodeDate = entry.perNodeDate && typeof node[entry.perNodeDate] === "string" ? String(node[entry.perNodeDate]).slice(0, 10) : null;
    return { entry, verdict: sourceStatusToday(entry, today, nodeDate) };
  });
  const overdue = verdicts.filter((v) => v.verdict.status === "overdue").length;
  const head = document.createElement("strong");
  head.textContent = overdue
    ? `Freshness of the sources behind this node — ${overdue} of ${used.length} overdue:`
    : `Freshness of the sources behind this node (${used.length}):`;
  host.appendChild(head);
  const list = document.createElement("ul");
  list.className = "info-cost-components";
  list.setAttribute("aria-label", "Each source behind this node, the copy in use and whether a newer one is overdue");
  list.style.listStyle = "none";
  list.style.margin = "4px 0 0";
  list.style.padding = "0 0 0 10px";
  for (const { entry, verdict } of verdicts) {
    const item = document.createElement("li");
    item.dataset.source = entry.id;
    item.dataset.status = verdict.status;
    if (verdict.status === "overdue") item.className = "info-freshness-overdue";
    item.textContent = freshnessSentence(entry, verdict);
    list.appendChild(item);
  }
  host.appendChild(list);
  const foot = document.createElement("div");
  foot.style.marginTop = "4px";
  foot.textContent = `Cycles are the registry's statements of each publisher's schedule (data/source_registry.json), checked against the reader's date, ${today}.`;
  host.appendChild(foot);
  return host;
}

function getCostPeriod(node) {
  const source =
    (node && typeof node.__budgetSummary === "object" && node.__budgetSummary) ||
    (node && (node.amount_kind || node.label || node.record_date) ? node : null) ||
    graphBudgetSummary;
  if (!source) {
    return { label: "", amountKind: "" };
  }
  // A Treasury line stamped on a node carries budget_as_of rather than a
  // record_date; without this fallback a measured agency showed no period.
  const asOf = source.record_date || source.budget_as_of;
  const label =
    String(source.label || "").trim() ||
    (asOf ? `As of ${String(asOf).trim()}` : "") ||
    (graphBudgetSummary && graphBudgetSummary !== source ? String(graphBudgetSummary.label || "").trim() : "");
  return { label, amountKind: String(source.amount_kind || "").trim().toLowerCase() };
}

// Full-year only when nothing says otherwise, or when it says so explicitly.
// Anything year-to-date is not a year, whatever else the string contains.
function coversFullYear(amountKind) {
  if (!amountKind) {
    return true;
  }
  if (/ytd/.test(amountKind)) {
    return false;
  }
  return /annual|full[_\s-]?year|fiscal[_\s-]?year[_\s-]?total|fy[_\s-]?total/.test(amountKind);
}

function toFiniteAmount(value) {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  const amount = Number(value);
  return Number.isFinite(amount) ? amount : null;
}

function roundToSignificant(value, digits) {
  if (!value) {
    return 0;
  }
  const magnitude = Math.floor(Math.log10(Math.abs(value)));
  const factor = 10 ** (digits - 1 - magnitude);
  return Math.round(value * factor) / factor;
}

// Rounded before the unit is chosen, so 999.9 million reads as $1.00 billion
// rather than $1000 million.
function formatApproximateCost(amount) {
  const rounded = roundToSignificant(amount, 3);
  const sign = rounded < 0 ? "-" : "";
  const size = Math.abs(rounded);
  for (const [unit, word] of COST_MAGNITUDES) {
    if (size >= unit) {
      const scaled = size / unit;
      const decimals = scaled >= 100 ? 0 : scaled >= 10 ? 1 : 2;
      return `${sign}$${scaled.toFixed(decimals)} ${word}`;
    }
  }
  return `${sign}$${Math.round(size).toLocaleString()}`;
}

// Only a verified figure is printed in full. Everything else is a division
// result, so it is rounded and marked approximate — printing it to the cent
// would claim ten significant figures for a number that has about one.
// Is this figure the node's own, or its share of an ancestor's total? Only a
// Treasury line naming the node, and the root's anchor, are the node's own.
function isCostIdentifiedForTheNode(node) {
  return ["official", "root_total"].includes(String(node.cost_status || "").toLowerCase());
}

// True only where a figure exists to withhold: an apportioned share (or a
// capped Treasury line, which is an estimate too) that the exact-costs view
// keeps back. This used to fire for every node whose cost was not measured —
// posts and the units beneath a negative Treasury pool included — so 4,441
// posts were told to tick "Also show estimated shares" to see a figure the
// data does not hold for them. Those nodes have no estimate, and describeCost
// routes them to their own copy instead.
function hasWithheldEstimate(node) {
  if (!state.exactCostsOnly || isCostIdentifiedForTheNode(node)) {
    return false;
  }
  const status = String(node.cost_status || "").toLowerCase();
  if (status !== "allocated" && status !== "scaled_official") {
    return false;
  }
  return toFiniteAmount(node.resolved_total_amount) !== null && !isBelowPrecision(node);
}

// What stands in for the cost wherever the node has no measured cost of its
// own and no estimate is on show — the estimate withheld, or, for a post, no
// figure at all: the pay an official document states for the post. Ten
// fields can carry one (nine until Schedule 8's military basic pay landed on
// 2026-10-06), and until 2026-10-05 only three of them reached this
// headline (the current export's printed rate, the archive's, a table's
// range): a post priced from the Executive Schedule, from a statute, from the
// White House roster or from a parity provision read "No cost known for this
// node" above a nine-pixel line stating its salary — which is how the
// President of the United States was published at "Not available" with
// $400,000 a year printed beneath. Every field reaches it now, in the order
// below: a figure a document states for the OFFICE first, then one it states
// for an incumbency, then a figure this project derived from two documents,
// then a range. Each is headed as the claim it is, never as COST, and the
// block beneath says what the figure is and is not. Never beside a measured
// cost, and null where there is nothing to stand in.
const PAY_STAND_IN_ORDER = [
  ["statutory", (node) => positiveAmountBlock(node.positionStatutoryPay)],
  ["schedule", (node) => positiveAmountBlock(node.positionSchedulePay)],
  ["tierReference", (node) => tierReferencePayOf(node)],
  ["derived", (node) => derivedPayOf(node)],
  ["military", (node) => militaryPayOf(node)],
  ["reported", (node) => positiveAmountBlock(node.positionReportedPay)],
  ["current", (node) => currentPayOf(node)],
  ["pay", (node) => reportedPayOf(node)],
  ["tableRate", (node) => positiveAmountBlock(node.positionPayRate)],
  ["range", (node) => gradePayOf(node)],
  ["tier", (node) => tierPayOf(node)],
];

// A post whose employer committed documents say is not the federal
// government (employment_status.py, since 2026-10-07): a post of one of
// DOE's sixteen contractor-operated laboratories. Only where no pay document
// prices the post and no cost is measured for it; the gate refuses the block
// beside either, and this reads it the same way so a stale copy never wins.
function employerOf(node) {
  const block = node && node.positionEmployer;
  if (!block || typeof block !== "object") return null;
  if (block.federallyPaid !== false || block.kind !== "contractor_operated_laboratory") return null;
  if (isCostIdentifiedForTheNode(node)) return null;
  for (const [, read] of PAY_STAND_IN_ORDER) {
    if (read(node)) return null;
  }
  return block;
}

function buildEmployerLines(block) {
  const host = document.createElement("div");
  host.id = "info-employer";
  host.className = "info-cost-note";
  const head = document.createElement("strong");
  head.textContent = String(block.headline || "");
  host.appendChild(head);
  host.appendChild(document.createTextNode(` ${String(block.notEstablished || "").trim()}`));
  // What the documents establish, in their own words rather than a
  // paraphrase: each one linked, then its quotes verbatim (a CFR quote with
  // the section it sits in).
  const docs = documentsOfBlock(block).filter((d) => d && typeof d.url === "string" && /^https:\/\//.test(d.url));
  if (docs.length) {
    host.appendChild(document.createTextNode(` The ${docs.length} documents, in their own words:`));
    for (const doc of docs) {
      host.appendChild(document.createTextNode(" "));
      const link = document.createElement("a");
      link.href = doc.url;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = `${doc.title || doc.url}${doc.dated ? ` (${doc.dated})` : ""}`;
      host.appendChild(link);
      const quotes = Array.isArray(doc.quotes) ? doc.quotes.filter((q) => q && typeof q.text === "string") : [];
      host.appendChild(document.createTextNode(`: ${quotes.map((q) => `${q.section ? `§${q.section} ` : ""}"${q.text}"`).join("; ")}.`));
    }
    host.appendChild(document.createTextNode(" None of them names this post, and none is a source of its existence."));
  }
  return host;
}

// How a measured unit's total adds up, from the statement itself
// (treasury_sums.py, since 2026-10-22): every part Table 5 prints beneath the
// unit's header, where it landed in this graph, what no node carries and is
// divided among the estimated children, what is measured under a unit drawn
// elsewhere, and what is not attributed. Rendered only where the block is
// present; the gate re-derived every figure in it from the committed statement.
function buildTreasurySumLines(node) {
  const block = node && node.treasury_sum;
  if (!block || typeof block !== "object" || !Array.isArray(block.parts) || !block.parts.length) return null;
  const exact = (value) => {
    const amount = toFiniteAmount(value);
    return amount === null ? "amount not stated" : `${amount < 0 ? "-" : ""}$${Math.round(Math.abs(amount)).toLocaleString("en-US")}`;
  };
  const host = document.createElement("div");
  host.id = "info-cost-sum";
  host.className = "info-cost-note";
  const head = document.createElement("strong");
  head.textContent = `How the total adds up — Table 5, statement of ${String(block.statementDate || "")}:`;
  host.appendChild(head);
  // The same parts as one bar (js/moneyBar.js, shared with the Directory): a
  // segment per printed part, negatives left of the zero line, the net total
  // marked, a part that landed on a node a control that selects it.
  const bar = buildMoneyBar(node, {
    select: (id) => { revealAndSelect(id); },
    canSelect: () => Boolean(state.graph),
    listBelow: true,
  });
  if (bar) host.appendChild(bar);
  const list = document.createElement("ul");
  list.className = "info-cost-components";
  list.setAttribute("aria-label", "The parts the statement prints beneath this unit's header, and where each landed");
  list.style.listStyle = "none";
  list.style.margin = "4px 0 0";
  list.style.padding = "0 0 0 10px";
  list.style.borderLeft = "1px solid var(--line-strong)";
  list.style.fontSize = "12px";
  list.style.lineHeight = "1.6";
  list.style.color = "var(--text-2)";
  const estimated = Array.isArray(block.estimatedChildren) ? block.estimatedChildren : [];
  for (const part of block.parts) {
    const item = document.createElement("li");
    let landing;
    if (part.where === "child") landing = `→ ${part.nodeName || part.nodeId}`;
    else if (part.where === "descendant") landing = `→ ${part.nodeName || part.nodeId}, deeper in this unit`;
    else if (part.where === "elsewhere") landing = `→ measured as ${part.nodeName || part.nodeId}, drawn outside this unit; the money stays in this total`;
    else landing = estimated.length ? "→ no node here" : "→ no node here (one of this unit's own lines, not subdivided further in this graph)";
    item.textContent = `${String(part.name || "unnamed part")}${part.kind === "receipts" ? " (receipts)" : part.kind === "header" ? " (a header, at the sum of its lines)" : ""} — ${exact(part.amount)} ${landing}`;
    list.appendChild(item);
  }
  host.appendChild(list);
  const summary = document.createElement("div");
  const noNode = toFiniteAmount(block.toNoNode) || 0;
  const elsewhere = toFiniteAmount(block.appliedElsewhere) || 0;
  const notAttributed = toFiniteAmount(block.notAttributed) || 0;
  const sentences = [`Children account for ${exact(block.landedOnChildren)} of the ${exact(block.total)}.`];
  if (noNode !== 0) {
    sentences.push(estimated.length
      ? `${exact(noNode)} printed beneath this unit reaches no node here and is divided among its ${estimated.length} estimated ${estimated.length === 1 ? "child" : "children"} (${estimated.map((c) => c.name).join("; ")}) by weight — an apportionment, not a measurement, and the default view withholds those estimates.`
      : `${exact(noNode)} printed beneath this unit reaches no node here: these are the unit's own lines, not subdivided further in this graph, and nothing is apportioned from them.`);
  }
  if (elsewhere !== 0) sentences.push(`${exact(elsewhere)} is measured under a unit drawn elsewhere in this graph and stays inside this total.`);
  sentences.push(Math.abs(notAttributed) > 0.005
    ? `Not attributed: ${exact(notAttributed)} — the parts the statement prints do not sum to its total by this amount.`
    : "The parts sum to the total exactly.");
  summary.textContent = sentences.join(" ");
  host.appendChild(summary);
  return host;
}

// A post no pay document prices and no employer block explains says which
// held title-listing pay documents were checked for its title and whether any
// prints it (pay_no_document.py, since 2026-10-22). The reason is the unpriced
// report's own; the kind is what the documents print. It is an explained
// blank, not a terminal reason: the sentence says so.
const PAY_BLANK_REASONS = {
  unreached: "no pay document this project has read names this title under this organisation, so nothing could have reached it",
  multiplicity: "this node stands for several holders, and no claim that holds for every holder by its own terms (a tier, a statutory rate, a roster listing each holder at one figure) has reached it; one appointment's figure is refused on such a node",
  listed_no_rate: "OPM lists this post under its organisation and the row prints no rate — a rank or an empty cell — and no salary table this project has read prices that pay plan",
  beneath_replaced_unit: "the post sits beneath a unit the government has replaced; research on it is paused until a VA document maps medical centres to the five current networks",
};
function payNoDocumentOf(node) {
  const block = node && node.payNoDocument;
  if (!block || typeof block !== "object" || !isPostType(node)) return null;
  if (employerOf(node)) return null;
  for (const [, read] of PAY_STAND_IN_ORDER) {
    if (read(node)) return null;
  }
  return block;
}
function describePayNoDocument(block) {
  const docs = documentsOfBlock(block);
  const reason = PAY_BLANK_REASONS[String(block.reason)] || "no pay claim an official document supports has reached this post";
  const checked = docs.length
    ? ` The ${docs.length} title-listing pay documents this project holds were checked for the title: ${docs.map((d) => `${d.document}${d.version ? ` (${d.version})` : ""}`).join("; ")}.`
    : "";
  const named = Array.isArray(block.namedIn) ? block.namedIn.filter((h) => h && typeof h.printed === "string") : [];
  let verdict;
  if (String(block.kind) === "title_printed_in_a_held_pay_document_without_a_row_reaching_this_post" && named.length) {
    const where = named.map((h) => `"${h.printed}" in ${String(h.document).replace(/_/g, " ")}`).join("; ");
    verdict = String(block.reason) === "listed_no_rate"
      ? ` A held document does print this title — ${where} — and the row OPM files under this organisation is the listing above, which prints no rate, so no figure is shown.`
      : ` A held document does print this title — ${where} — under a filing no reviewed rule ties to this post (a title filed under another organisation, or refused by a rule recorded in CLAUDE.md), so no figure is shown.`;
  } else {
    verdict = " None of them prints this title.";
  }
  return `Why no pay figure: ${reason}.${checked}${verdict} This is an explained blank, not a document saying the post is unpaid or paid off every federal schedule.`;
}
function buildPayNoDocumentLines(block) {
  const host = document.createElement("div");
  host.id = "info-pay-blank";
  host.className = "info-cost-note";
  const head = document.createElement("strong");
  head.textContent = "Why no pay figure:";
  host.appendChild(head);
  host.appendChild(document.createTextNode(describePayNoDocument(block).replace(/^Why no pay figure:/, "")));
  return host;
}

// Where an agency's money goes (object_class.py, since 2026-10-08): the
// publisher's own major object classes for FY2025 obligations, each a bar with
// its figure and share, staff pay called out first. Never headed COST: it is a
// completed year's obligations, not the Treasury's net outlays.
function buildSpendingByKind(node) {
  const block = node && node.spendingByKind;
  if (!block || typeof block !== "object" || isPostType(node)) return null;
  const total = Number(block.totalObligations);
  const staff = block.staffPay && typeof block.staffPay === "object" ? Number(block.staffPay.amount) : NaN;
  const groups = Array.isArray(block.groups) ? block.groups.filter((g) => g && typeof g.obligations === "number") : [];
  if (!(total > 0) || !(staff > 0) || !groups.length) return null;
  const money = (v) => `${v < 0 ? "−" : ""}$${Math.round(Math.abs(v)).toLocaleString("en-US")}`;
  const pct = (v) => `${((v / total) * 100).toFixed(1)}%`;
  const host = document.createElement("div");
  host.id = "info-spending-by-kind";
  host.className = "info-spend";
  const head = document.createElement("div");
  head.className = "info-cost-label";
  head.textContent = `WHERE THE MONEY GOES — FY${block.fiscalYear}`;
  host.appendChild(head);
  const staffLine = document.createElement("div");
  staffLine.className = "info-spend-staff";
  staffLine.textContent = `Pay and benefits of staff: ${money(staff)} (${pct(staff)} of obligations)`;
  host.appendChild(staffLine);
  for (const group of groups) {
    // A group the publisher prints at zero is not a place the money goes.
    if (!(Number(group.obligations) > 0)) continue;
    const row = document.createElement("div");
    row.className = "info-spend-row";
    const label = document.createElement("div");
    label.className = "info-spend-label";
    label.textContent = `${group.name} — ${money(group.obligations)} (${pct(group.obligations)})`;
    const track = document.createElement("div");
    track.className = "info-spend-track";
    const bar = document.createElement("div");
    bar.className = `info-spend-bar${group.code === "10" ? " is-staff" : ""}`;
    bar.style.width = `${Math.max(0, Math.min(100, (group.obligations / total) * 100)).toFixed(1)}%`;
    track.appendChild(bar);
    row.append(label, track);
    host.appendChild(row);
  }
  const caveat = document.createElement("div");
  caveat.className = "info-cost-note";
  const classes = Array.isArray(block.staffPay.classes) ? block.staffPay.classes.map((c) => `${c[0]} ${c[1]}`).join(", ") : "";
  caveat.textContent = `Obligations by object class for FY${block.fiscalYear}, a completed year, as USAspending reports them (total ${money(total)}) — not the Treasury's net outlays shown as cost. Staff pay is object classes ${classes}; benefits for former personnel are not included.`;
  host.appendChild(caveat);
  const docs = block.documents && typeof block.documents === "object" ? block.documents : {};
  if (docs.major && /^https:\/\//.test(String(docs.major.url || ""))) {
    const link = document.createElement("a");
    link.href = docs.major.url;
    link.target = "_blank";
    link.rel = "noopener";
    link.className = "info-cost-note";
    link.textContent = "USAspending, major object classes";
    host.appendChild(link);
  }
  return host;
}

function positiveAmountBlock(block) {
  return block && typeof block === "object" && typeof block.amount === "number" && block.amount > 0 ? block : null;
}

// The same mechanism one level up, by the owner's decision of 2026-10-07: an
// ORGANISATION with no measured cost of its own may carry a sourced figure of
// another kind under its own heading below the cost block — USAspending's
// File A gross outlays, the sum of OMB's account rows for a completed year,
// Treasury's audited net cost — and until now its headline read "Not
// available" above them. Where it carries one, that figure is the headline
// instead, headed as the kind of figure it is and never as COST.
//
// The order is declared, and it is the anchor's two coordinates. The anchor
// is the Monthly Treasury Statement's NET OUTLAYS for the CURRENT fiscal year
// TO DATE (`__budgetSummary.amount_kind: fytd_net_outlays`), so the figure
// that stands in for it should sit as near as possible on both clocks:
//
//   1. File A gross outlays — the same fiscal year, to date (as of a date
//      weeks from the anchor's), and cash out of the door like the anchor;
//      the basis differs only in being GROSS, before the offsetting
//      collections the statement nets off.
//   2. OMB's outlays — the same basis as the anchor (net of offsetting
//      collections; OMB's guide calls its totals "generally consistent with"
//      the statement), but for a COMPLETED year, and a sum of account rows
//      OMB never totals itself.
//   3. Audited net cost — a completed year AND an accrual basis, gross cost
//      less earned revenue: the furthest from net outlays on both counts.
//
// Between the first two the trade is clock against basis, and it was
// measured rather than argued: on the 9 measured nodes that carry both File A
// and OMB beside their Treasury line, File A's figure sits a median 7.7% from
// the measured one and OMB's 18.4% (6 of 9 within 10% against 3 of 9). Same
// year beats same basis here, because a unit's year-on-year change is usually
// larger than its offsetting collections. A sample of nine is small, so the
// reason is the clock and the measurement only agrees with it.
//
// A post never uses this path (the pay order above is its headline), nor a
// measured node, a Treasury accounting line or a replaced unit. A unit beneath
// a negative Treasury pool may: it has no estimate, and these figures are
// about it rather than apportioned to it. Zero is never a headline.
const SOURCED_FIGURE_STAND_IN_ORDER = [
  ["fileA", (node) => nonZeroBlock(node.usaspendingOutlays, "amount")],
  // The Treasury's Combined Statement for the unit's reviewed accounts (since
  // 2026-10-21): a completed year, like OMB's, but on the Treasury's own net
  // basis, so it goes before OMB; after File A by the clock rule above. None
  // of the fifteen units carrying it carries File A or OMB today, so the order
  // decides nothing yet.
  ["combined", (node) => nonZeroBlock(node.combinedStatementOutlays, "amount")],
  ["omb", (node) => nonZeroBlock(node.ombBudget, "outlays")],
  ["audited", (node) => nonZeroBlock(node.auditedNetCost, "netCostUsd")],
  // Last, and only ever alone: a committee or one of the House's officer
  // offices carries no File A, OMB or audited figure, so the order among the
  // four never decides anything today. It is a chamber's own report of what it
  // paid out for the unit's account over a quarter or a half-year (since
  // 2026-10-20, the owner's decision) -- cash, not the Treasury's net outlays.
  ["disbursed", (node) => nonZeroBlock(node.committeeDisbursements, "amount")],
];

const SOURCED_FIGURE_KINDS = new Set(SOURCED_FIGURE_STAND_IN_ORDER.map(([name]) => name));

// A figure below zero is published as the source prints it (OMB's FDIC,
// Treasury's audited FDIC); only zero, which no source here publishes as a
// measurement, and a missing figure are refused.
function nonZeroBlock(block, field) {
  if (!block || typeof block !== "object") return null;
  const amount = block[field];
  return typeof amount === "number" && Number.isFinite(amount) && amount !== 0 ? block : null;
}

// The pipeline's own POST_TYPE_KEYWORDS (position, role, office holder): a
// post is not a budget unit and never takes an organisation's figure.
function isPostType(node) {
  return /position|\brole\b|office holder/i.test(String(node.type || ""));
}

// A curated Treasury accounting line added from the Combined Statement (since
// 2026-10-21) IS one account, so the chapter's figure for it is the line's own
// and may head it; no other sourced kind names an account, so none may.
function isCuratedAccountLine(node) {
  return !String(node.synthetic || "") && /treasury accounting line/i.test(String(node.type || ""));
}

function canTakeSourcedFigure(node) {
  if (isPostType(node)) return false;
  if (String(node.synthetic || "")) return false;
  if (isCuratedAccountLine(node)) return Boolean(nonZeroBlock(node.combinedStatementOutlays, "amount"));
  if (String(node.lifecycle || "") === "superseded" || String(node.cost_validation || "") === "unit_superseded") return false;
  return true;
}

// Which sourced figure this organisation's headline would show when no
// estimate is on screen, by the declared order — independent of the
// estimates toggle, so the reading guide can count the same thing the panel
// shows in the default view.
function sourcedFigureOf(node) {
  if (isCostIdentifiedForTheNode(node) || !canTakeSourcedFigure(node)) return null;
  for (const [name, read] of SOURCED_FIGURE_STAND_IN_ORDER) {
    if (isCuratedAccountLine(node) && name !== "combined") continue;
    const block = read(node);
    if (block) return { kind: name, block };
  }
  return null;
}

function costStandInOf(node) {
  if (isCostIdentifiedForTheNode(node)) {
    return null;
  }
  let kind = null;
  let block = null;
  for (const [name, read] of PAY_STAND_IN_ORDER) {
    block = read(node);
    if (block) {
      kind = name;
      break;
    }
  }
  if (!block) {
    const sourced = sourcedFigureOf(node);
    if (sourced) {
      ({ kind, block } = sourced);
    }
  }
  if (!block) {
    return null;
  }
  const status = String(node.cost_status || "").toLowerCase();
  const nothingElse = !status || status === "unavailable" || toFiniteAmount(node.resolved_total_amount) === null || isBelowPrecision(node);
  if (!(hasWithheldEstimate(node) || nothingElse)) {
    return null;
  }
  // The three named keys are kept for the callers that read them: the
  // multi-post sentence asks whether the archive's one-post rate is what is
  // shown, and nothing else should start asking by kind through them.
  return {
    kind,
    block,
    sourced: SOURCED_FIGURE_KINDS.has(kind),
    current: kind === "current" ? block : null,
    pay: kind === "pay" ? block : null,
    range: kind === "range" ? block : null,
  };
}

function showsCurrentPayInsteadOfCost(node) {
  const standIn = costStandInOf(node);
  return Boolean(standIn && standIn.current);
}

function showsPayInsteadOfCost(node) {
  const standIn = costStandInOf(node);
  return Boolean(standIn && standIn.pay);
}

function showsRangeInsteadOfCost(node) {
  const standIn = costStandInOf(node);
  return Boolean(standIn && standIn.range);
}

function lowerEffective(text) {
  return String(text || "").replace(/^Effective\b/, "effective");
}

// The figure as the document prints it: a rate's own text, a range's two
// bounds. Never one figure for a range.
function standInAmountText(standIn) {
  const block = standIn.block;
  switch (standIn.kind) {
    case "pay":
      return block.reportedPayText || `$${Math.round(block.reportedPay).toLocaleString()}`;
    case "range":
    case "tier":
      return formatGradeRange(block);
    case "fileA":
      return formatSignedWholeDollars(block.amount);
    case "combined":
      return formatSignedWholeDollars(block.amount);
    case "omb":
      return formatSignedWholeDollars(block.outlays);
    case "audited":
      return formatSignedWholeDollars(block.netCostUsd);
    case "disbursed":
      return formatSignedWholeDollars(block.amount);
    default:
      return block.rateText || `$${Math.round(block.amount).toLocaleString()}`;
  }
}

// A sourced figure as the block carries it, to the dollar, the sign leading:
// OMB's FDIC nets below zero and is printed so, not as "$-31…".
function formatSignedCents(amount) {
  return `${amount < 0 ? "-" : ""}$${Math.abs(amount).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function formatSignedWholeDollars(amount) {
  return `${amount < 0 ? "-" : ""}$${Math.round(Math.abs(amount)).toLocaleString()}`;
}

// The year a block names, or words saying it names none — never a year this
// code supplies.
function blockFiscalYear(value) {
  const text = String(value ?? "").trim();
  return text ? `FY${text}` : "a fiscal year the record does not state";
}

// The heading drawn where COST would be, and the line beneath it that says
// which document and that it is not a cost. The heading is the first thing a
// reader takes as the claim, so none of them is the word COST and each names
// the kind of claim: a statute's rate, a schedule level, a roster's figure, a
// derivation, a range.
function standInHeading(standIn) {
  const block = standIn.block;
  const fetched = formatFetchDate(block.exportFetchedAt);
  switch (standIn.kind) {
    case "statutory": {
      const seat = block.memberSeat && typeof block.memberSeat === "object";
      return {
        label: seat ? "PAY — A MEMBER'S SEAT, NOT THE OFFICE" : block.statesTheOffice === true ? "PAY — STATED BY THE U.S. CODE" : "PAY — STATUTORY RATE",
        period: `${block.sourceLabel || "a primary official source"}${block.year ? `, ${block.year}` : ""} — a rate of basic pay, not a cost`,
      };
    }
    case "schedule":
      return {
        label: "PAY — EXECUTIVE SCHEDULE",
        period: `${block.citation || "5 U.S.C. 5312–5316"} sets the level; OPM's ${block.table || "salary table"}${block.effectiveText ? `, ${lowerEffective(block.effectiveText)}` : ""}, prices it — a rate of basic pay, not a cost`,
      };
    case "tierReference":
      return {
        label: "PAY — SET BY REFERENCE TO A LEVEL",
        period: `${block.statute || "a statute"} names Executive Schedule ${block.levelText || `level ${block.level}`}${block.percent ? ` plus ${block.percent} percent` : ""}; no document states this figure for the post`,
      };
    case "derived":
      return {
        label: "PAY — DERIVED, STATED BY NO DOCUMENT",
        period: `${block.statute || "a statutory provision"} joined to the U.S. Courts' compensation table${block.year ? `, ${block.year}` : ""} — a rate of basic pay, not a cost`,
      };
    case "military": {
      const schedule = block.schedule && typeof block.schedule === "object" ? block.schedule : {};
      const byGrade = block.identification && typeof block.identification === "object" && block.identification.kind === "grade_fixed_by_statute";
      return {
        label: "PAY — MILITARY BASIC PAY, 12 × THE MONTHLY RATE",
        period: `${schedule.label || "Schedule 8 — Pay of the Uniformed Services"}${schedule.effective ? `, ${lowerEffective(String(schedule.effective).replace(/^\(|\)$/g, ""))}` : ""}; ${byGrade ? `${block.statute || "a statute"} fixes the grade` : "its own footnote names the post"} — a rate of basic pay, not a cost`,
      };
    }
    case "reported":
      return {
        label: "PAY — WHITE HOUSE STAFF REPORT",
        period: `the White House Office's annual report to Congress${block.asOf ? `, as of ${block.asOf}` : ""} — the listed person's rate of basic pay, not a cost`,
      };
    case "current":
      return {
        label: "PAY — CURRENT PLUM BOOK",
        period: `OPM's current Plum Book export${fetched ? `, fetched ${fetched}` : ""} — one row's rate of basic pay, not a cost`,
      };
    case "pay":
      return { label: "REPORTED RATE OF BASIC PAY", period: null };
    case "tableRate":
      return {
        label: "PAY — RATE FOR THE LISTED LEVEL",
        period: `OPM's ${block.table || "salary table"}${block.effectiveText ? `, ${lowerEffective(block.effectiveText)}` : ""}, for ${block.amountScope || "the level"} a PLUM listing reports — a table's rate for a rank, not a cost`,
      };
    case "range":
      return { label: block.kind === "general_schedule_grade" ? "BASE PAY RANGE, BEFORE LOCALITY" : "PAY SYSTEM RANGE", period: null };
    case "tier":
      if (isAdPlanBand(block)) {
        return {
          label: "AD PAY PLAN RANGE, BEFORE LOCALITY — NOT A RATE",
          period: `the U.S. Attorneys' AD pay plan chart, grades ${block.gradeLow || "?"} to ${block.gradeHigh || "?"}, tables for ${String(block.effective || "").slice(0, 4) || "an unstated year"} — bounds for a grade, not a rate and not a cost`,
        };
      }
      return {
        label: "TITLE 38 PAY RANGE, NOT A RATE",
        period: `the VA's ${block.table || "Title 38 pay table"}${block.effectiveText ? `, ${lowerEffective(block.effectiveText)}` : ""} — bounds for an appointment, not a rate and not a cost`,
      };
    // An organisation's sourced figure of another kind. The label names the
    // measure and the publisher; the period line, read off the block, says
    // which year and in what sense, and that it is not the cost. The audited
    // statement's measure is called "net cost" by its publisher, and its
    // label keeps that name rather than renaming the figure — the period line
    // says it is accrual and not outlays.
    case "fileA":
      return {
        label: "GROSS OUTLAYS — USASPENDING FILE A",
        period: `${blockFiscalYear(block.fiscalYear)} to ${block.periodAsOf || "an unstated date"}, fiscal year to date — gross, before offsetting collections; not the cost`,
      };
    case "combined":
      return {
        label: "NET OUTLAYS — TREASURY COMBINED STATEMENT",
        period: `${blockFiscalYear(block.fiscalYear)}, a completed year — ${combinedAccountsPhrase(block)}; not this year's, and not the cost`,
      };
    case "omb":
      return {
        label: "OUTLAYS — OMB PUBLIC BUDGET DATABASE",
        period: `${blockFiscalYear(block.fiscalYear)}, a completed year — the sum of ${Number.isInteger(block.outlayAccountRows) ? `${block.outlayAccountRows.toLocaleString()} account rows` : "the account rows"} OMB files under this unit, not a figure OMB prints, and not the cost`,
      };
    case "disbursed":
      return {
        label: block.chamber === "senate" ? "PAID OUT — SENATE SECRETARY'S REPORT" : "PAID OUT — HOUSE STATEMENT OF DISBURSEMENTS",
        period: `${disbursementPeriodLabel(block)} — cash paid out for this ${disbursementUnitWord(block)}'s account; not the Treasury's net outlays, and not the cost`,
      };
    case "audited":
      return {
        label: "AUDITED NET COST — TREASURY STATEMENT OF NET COST",
        period: `${blockFiscalYear(block.fiscalYear)}${block.statementDate ? `, ended ${block.statementDate}` : ""} — accrual, not outlays; not the cost`,
      };
    default:
      return { label: "PAY", period: null };
  }
}

function standInBadgeLabel(standIn) {
  switch (standIn.kind) {
    case "statutory":
      return standIn.block.memberSeat ? "No cost known; the Member's seat rate is shown" : "No cost known; the statutory rate of pay is shown";
    case "schedule":
      return "No cost known; the Executive Schedule rate is shown";
    case "tierReference":
      return "No cost known; a rate set by reference to a level is shown";
    case "derived":
      return "No cost known; a derived rate of pay is shown";
    case "military":
      return "No cost known; twelve months of the schedule's monthly basic pay are shown";
    case "reported":
      return "No cost known; the staff report's rate of pay is shown";
    case "current":
      return "No cost known; the current Plum Book's rate of pay is shown";
    case "pay":
      return "No cost known; a reported rate of pay is shown";
    case "tableRate":
      return "No cost known; the table's rate for the listed level is shown";
    case "range":
      return "No cost known; a base-pay range is shown";
    case "tier":
      return isAdPlanBand(standIn.block)
        ? "No cost known; an AD pay plan range is shown"
        : "No cost known; a Title 38 pay range is shown";
    case "fileA":
    case "combined":
    case "omb":
    case "audited":
    case "disbursed":
      return "No measured cost; a sourced figure of another kind is shown";
    default:
      return "No cost known; a rate of pay is shown";
  }
}

// The sentence appended to the cost note saying what the headline figure IS,
// per kind — the detailed block each pay field renders below carries the
// documents, the quote and the document count; this says only enough that a
// reader who stops at the badge is not misled about what the number means.
function standInNote(standIn) {
  const block = standIn.block;
  const printed = standInAmountText(standIn);
  let note = "";
  switch (standIn.kind) {
    case "statutory": {
      const seat = block.memberSeat && typeof block.memberSeat === "object" ? block.memberSeat : null;
      note = seat
        ? ` What is shown instead is a Member's pay: ${block.sourceLabel || "Schedule 6"} prints ${printed} ${memberSeatRowsText(seat, block)}${block.year ? ` for ${block.year}` : ""}, and the holder of this office is ${Array.isArray(seat.rows) && seat.rows.length ? "a Member of one chamber or the other — the figure is the same for both, and which chamber is never read —" : "a Member of the chamber,"} for whom no separate rate is printed. That is a salary, not what this unit costs.`
        : block.statesTheOffice === true
          ? ` What is shown instead is the salary ${block.sourceLabel || "a section of the United States Code"} states for ${block.office || block.amountScope || "the office"}: ${printed}. A salary is not what this unit costs.`
          : ` What is shown instead is a statutory rate of basic pay: ${block.sourceLabel || "a primary official source"} states ${printed} for ${block.amountScope || "this tier"}${block.year ? ` for ${block.year}` : ""}. It names a tier or a group of roles rather than this post by name, and a salary is not what this unit costs.`;
      break;
    }
    case "schedule":
      note = ` What is shown instead is the Executive Schedule rate: ${block.citation || "the United States Code"} places "${block.statutoryTitle || "this office"}" at level ${block.payLevel || "?"}, and OPM's ${block.table || "salary table"} pays ${printed} for that level. A statutory rate of basic pay, not what the holder receives and not what this unit costs.`;
      break;
    case "tierReference": {
      const minus = block.arithmetic && typeof block.arithmetic === "object" && block.arithmetic.operation === "minus_dollars" ? block.arithmetic : null;
      note = minus
        ? ` What is shown instead is pay a statute sets by reference: ${block.statute || "a statute"} pays this post ${minus.minusDollarsText || `$${minus.minusDollars}`} less than the ${minus.baseOffice || "officer it names"}, whose pay is tied to Executive Schedule ${block.levelText || `level ${block.level}`}, and OPM's table prices that level; the subtraction is arithmetic this project performed. No document states ${printed} for the post itself, and it is not what this unit costs.`
        : ` What is shown instead is pay a statute sets by reference: ${block.statute || "a statute"} ties this post${block.viaStatute ? `, through ${block.viaStatute},` : ""} to Executive Schedule ${block.levelText || `level ${block.level}`}${block.percent ? ` plus ${block.percent} percent` : ""}, and OPM's table prices that level${block.percent ? "; the result is arithmetic this project performed" : ""}. No document states ${printed} for the post itself, and it is not what this unit costs.`;
      break;
    }
    case "derived":
      note = ` What is shown instead is a figure no document states: ${block.statute || "a statutory provision"} sets the pay at ${block.amountScope || "another tier's rate"}, the U.S. Courts' Judicial Compensation table prices that tier, and ${printed} is the join${block.arithmetic && typeof block.arithmetic === "object" ? ", with the statute's percentage applied" : ""}. Not what this unit costs.`;
      break;
    case "military": {
      const monthly = block.monthly && typeof block.monthly === "object" ? block.monthly : {};
      const schedule = block.schedule && typeof block.schedule === "object" ? block.schedule : {};
      const byGrade = block.identification && typeof block.identification === "object" && block.identification.kind === "grade_fixed_by_statute";
      note = ` What is shown instead is twelve months of military basic pay: ${schedule.label || "Schedule 8 — Pay of the Uniformed Services"} prints ${monthly.text || "a monthly rate"} for ${byGrade ? `pay grade ${block.payGrade || "?"}, the grade ${block.statute || "a statute"} fixes for this post` : "this post, which its own footnote names by title"}, and ${printed} is twelve times that — arithmetic this project performed, which no document prints, and not what this unit costs.`;
      break;
    }
    case "reported":
      note = ` What is shown instead is the rate the White House Office's own annual report to Congress lists under "${block.reportedTitle || "this title"}"${block.asOf ? ` (as of ${block.asOf})` : ""}: ${printed}. That is what the listed person is paid, not what the post pays whoever holds it, and not what this unit costs.`;
      break;
    case "current":
      note = ` What is shown instead is a rate of basic pay: OPM's current PLUM Reporting export` +
        `${formatFetchDate(block.exportFetchedAt) ? ` (fetched ${formatFetchDate(block.exportFetchedAt)})` : ""}` +
        ` prints ${block.rateText} for the one row listed under "${block.listedTitle}". That is what that listing is paid, a row being an incumbency; not what the post pays whoever holds it, and not what this unit costs.` +
        payDocumentsSentence(block);
      break;
    case "pay":
      note = ` What is shown instead is a rate of basic pay: OPM's PLUM archive reports ${block.reportedPayText} for this post` +
        `${block.edition ? ` (${block.edition})` : ""}. That is compensation for one post, not what this unit costs.`;
      break;
    case "tableRate": {
      const levelFromCurrent = block.levelSource && block.levelSource.source === "opm_plum_current_export";
      note = ` What is shown instead is OPM's ${block.table || "salary table"} rate for ${block.amountScope || "the level"} ${levelFromCurrent ? "the current PLUM export" : "OPM's PLUM archive"} lists this post at: two documents, a rank and a table, and neither says what this post pays whoever holds it now. Not what this unit costs.`;
      break;
    }
    case "range":
      note = block.kind === "general_schedule_grade"
        ? ` What is shown instead is the base General Schedule range for grade ${block.grade} in ${String(block.effective || "").slice(0, 4)}, before locality pay, from OPM's ${block.table}; not this unit's cost and not necessarily what the post pays now.`
        : ` What is shown instead is the range OPM's ${block.table} states for the pay system the listing files this post on; not this unit's cost and not necessarily what the post pays now.`;
      break;
    case "tier":
      if (isAdPlanBand(block)) {
        note = ` What is shown instead is a pay RANGE: the U.S. Attorneys' AD pay plan chart prints, under the table headed "${block.table}", grades ${block.gradeLow} to ${block.gradeHigh} from ${printed}, base pay before locality, for ${String(block.effective || "").slice(0, 4)}. The chart publishes no rate for anybody, and the range is not what this unit costs.`;
        break;
      }
      note = ` What is shown instead is a Title 38 pay RANGE: the VA's ${block.table || "pay table"}${block.effectiveText ? ` (${lowerEffective(block.effectiveText)})` : ""} names "${block.coverageTitle || "this title"}" at Tier ${block.tier} and bounds an appointment between ${printed}. The schedule publishes no rate for anybody, and the range is not what this unit costs.`;
      break;
    case "fileA": {
      const alias = block.nameAlias && typeof block.nameAlias === "object" ? block.nameAlias : null;
      note = ` What is shown instead is a sourced figure of another kind: USAspending's File A reports gross outlays of ${printed} for "${block.apiName || block.toptierName || "this unit"}", ${blockFiscalYear(block.fiscalYear)} to date as of ${block.periodAsOf || "an unstated date"}.` +
        " Gross outlays are counted before the offsetting collections the Monthly Treasury Statement nets off, and they come from the agencies' DATA Act submissions rather than from the statement, so the figure is not this unit's net outlays and not its cost." +
        (alias ? ` USAspending names the unit "${alias.apiName || block.apiName}"; that the two names denote one unit is a recorded alias, so the figure is held to the weaker grade.` : "");
      break;
    }
    case "omb": {
      const listed = block.level === "bureau" && block.listedBureau
        ? `"${block.listedBureau}", which OMB files under "${block.listedAgency}"`
        : `"${block.listedAgency || "this unit"}"`;
      const rows = Number.isInteger(block.outlayAccountRows) ? `${block.outlayAccountRows.toLocaleString()} account rows` : "account rows";
      const precision = String(block.precisionNote || "").includes("detail below millions is not available")
        ? ` The file is in thousands of dollars and, in OMB's words, "detail below millions is not available".`
        : "";
      note = ` What is shown instead is a sourced figure of another kind: OMB's outlays for ${listed}, ${blockFiscalYear(block.fiscalYear)}, a year that has ended — ${printed}, the sum this project performed over the ${rows} OMB's Public Budget Database files under the unit; OMB prints no total for it.` +
        (block.outlays < 0
          ? ` The figure is below zero as the database gives it: "${String(block.netQuote || "").trim()}" A unit that collects more than it spends nets below zero.`
          : (block.netQuote ? ` "${String(block.netQuote).trim()}"` : "")) +
        (block.treasuryQuote ? ` OMB's guide: "${String(block.treasuryQuote).trim()}" — generally consistent, not the same, and for a completed year where this graph measures the current one to date.` : " It is for a completed year where this graph measures the current one to date.") +
        precision +
        " Not this unit's cost.";
      break;
    }
    case "audited": {
      const parts = typeof block.grossCostUsd === "number" && typeof block.earnedRevenueUsd === "number"
        ? ` (gross cost ${formatSignedWholeDollars(block.grossCostUsd)} less earned revenue ${formatSignedWholeDollars(block.earnedRevenueUsd)})`
        : "";
      note = ` What is shown instead is a sourced figure of another kind: Treasury's audited Statement of Net Cost reports a net cost of ${printed} for "${block.agencyName || "this unit"}", ${blockFiscalYear(block.fiscalYear)}${block.statementDate ? `, ended ${block.statementDate}` : ""}${parts}.` +
        (block.netCostUsd < 0 ? " A net cost below zero means the unit's earned revenue exceeded its gross cost for the year." : "") +
        (block.basisNote ? ` ${String(block.basisNote).trim()}` : " It is accrual accounting for a completed year, not outlays, and not this unit's cost.");
      break;
    }
    case "disbursed":
      note = ` What is shown instead is a sourced figure of another kind. ${disbursementSentence(block)}`.trimEnd();
      break;
    case "combined":
      note = ` What is shown instead is a sourced figure of another kind. ${combinedStatementSentence(block)}`.trimEnd();
      break;
    default:
      note = "";
  }
  // A figure kept on a node that stands for several posts is each holder's,
  // by the statute's or the roster's own words; the sweep that stamps
  // `holders` has already refused the incumbency-shaped claims, so what is
  // here is a rate for each, and never the group's total.
  const holders = block.holders && typeof block.holders === "object" ? block.holders : null;
  if (holders) {
    note += Number.isInteger(holders.count)
      ? ` The figure is for each of the ${holders.count} holders this node stands for, not the group's total.`
      : ` The figure is for each holder this node stands for (${String(holders.text || "several").trim()}), not the group's total.`;
  }
  return note;
}

// A rate of basic pay an official source reports for this post. Not the
// node's cost and never presented as one — it is what the archive says the
// post was paid, and it is the one figure a position node can honestly show
// when its apportioned share is withheld.
function reportedPayOf(node) {
  const listing = node.positionListing;
  if (!listing || typeof listing !== "object") return null;
  const pay = listing.reportedPay;
  return typeof pay === "number" && pay > 0 ? listing : null;
}

function formatCostAmount(node) {
  const standIn = costStandInOf(node);
  if (standIn) {
    // The estimate is withheld, or there is none; a real salary or a stated
    // range is shown, headed as pay rather than as a cost by the head drawn
    // beside it, in the order PAY_STAND_IN_ORDER sets.
    return standInAmountText(standIn);
  }
  if (hasWithheldEstimate(node)) {
    return null;
  }
  const amount = toFiniteAmount(node.resolved_total_amount);
  if (amount === null || isBelowPrecision(node)) {
    return null;
  }
  if (String(node.costVerificationStatus || "").toLowerCase() === "verified") {
    // A Treasury line can be below zero (net receipts); the sign leads.
    const whole = Math.round(Math.abs(amount)).toLocaleString();
    return `${amount < 0 ? "-" : ""}$${whole}`;
  }
  return `≈ ${formatApproximateCost(amount)}`;
}

function isBelowPrecision(node) {
  const amount = toFiniteAmount(node.resolved_total_amount);
  const status = String(node.cost_status || "").toLowerCase();
  return (
    String(node.cost_validation || "").toLowerCase() === "allocation_below_precision" ||
    (status === "allocated" && amount !== null && Math.abs(amount) < 0.5)
  );
}

// The sentence the pipeline generated for a header-sum node, with a leading
// space so it can follow another sentence, or "" where the node carries none.
// Only the stamp AND the sentence together count: a sentence without the
// stamp is nothing the gate accepted.
function headerSumSentence(node) {
  if (node.treasury_header_sum !== true) return "";
  const sentence = String(node.treasury_header_sum_note || "").trim();
  return sentence ? ` ${sentence}` : "";
}

// The sentence the pipeline generated for a printed line that is also one of
// another node's header-sum lines (COPS's, inside the Office of Justice
// Programs' sum): the money is measured, already inside that node's figure,
// and kept out of the parent's arithmetic. Stamp and sentence together, as
// for the header sum itself; "" otherwise.
function countedInHeaderSumSentence(node) {
  if (!String(node.treasury_counted_in_header_sum || "").trim()) return "";
  const sentence = String(node.treasury_counted_in_header_sum_note || "").trim();
  return sentence ? ` ${sentence}` : "";
}

// The lines the statement prints beneath a header-sum unit, by printed name
// and exact amount, in the statement's print order. Rendered only where the
// stamp is present; the receipts lines carry the same field and keep their
// description instead.
function buildHeaderSumLines(node) {
  if (node.treasury_header_sum !== true || !Array.isArray(node.treasury_component_rows) || !node.treasury_component_rows.length) {
    return null;
  }
  const list = document.createElement("ul");
  list.id = "info-cost-components";
  list.className = "info-cost-components";
  list.setAttribute("aria-label", "The lines the statement prints beneath this unit's header");
  list.style.listStyle = "none";
  list.style.margin = "4px 0 0";
  list.style.padding = "0 0 0 10px";
  list.style.borderLeft = "1px solid var(--line-strong)";
  list.style.fontSize = "12px";
  list.style.lineHeight = "1.6";
  list.style.color = "var(--text-2)";
  for (const component of node.treasury_component_rows) {
    const item = document.createElement("li");
    const amount = toFiniteAmount(component.amount);
    const exact = amount === null ? "amount not stated" : `${amount < 0 ? "-" : ""}$${Math.round(Math.abs(amount)).toLocaleString("en-US")}`;
    item.textContent = `${String(component.name || "unnamed line")} — ${exact}`;
    list.appendChild(item);
  }
  return list;
}

// An organisation left with only an estimate says which held money documents
// were checked for its name (cost_no_document.py): none prints a figure for
// it, or one prints the name under a heading no reviewed rule has turned into
// a figure. The document list is shared across nodes in the viewer copy.
function describeCostNoDocument(node) {
  const block = node && node.costNoDocument;
  if (!block || typeof block !== "object") return "";
  const docs = documentsOfBlock(block);
  const named = docs.map((d) => `${d.document}${d.version ? ` (${d.version})` : ""}`).join("; ");
  const checked = docs.length
    ? ` The ${docs.length} documents checked for a row carrying this unit's name: ${named}.`
    : "";
  if (String(block.kind) === "named_in_a_held_document_without_a_licensed_figure" && Array.isArray(block.namedIn) && block.namedIn.length) {
    const where = block.namedIn.map((h) => `"${h.printed}" in ${h.document.replace(/_/g, " ")}`).join("; ");
    return ` A held document does print this unit's name — ${where} — under a heading no reviewed rule has yet turned into a figure for this unit, so no sourced figure is shown.${checked}`;
  }
  return ` No document this project holds prints a figure for this unit: none of them carries a row, account, bureau or entity of this name.${checked}`;
}

// A subcommittee is funded through its committee: neither chamber's
// disbursement document prints one by name (the owner's decision of
// 2026-10-07), so the blank is the structure's, not a gap in the documents.
function describeSubcommitteeFunding(node) {
  return /subcommittee/i.test(String(node && node.type || ""))
    ? " A subcommittee is funded through its committee: neither chamber's statement of disbursements prints a subcommittee by name, so no document can state its own figure."
    : "";
}

function describeCost(node) {
  const standIn = costStandInOf(node);
  const payNote = standIn ? standInNote(standIn) : "";
  const payLabel = standIn ? standInBadgeLabel(standIn) : null;
  // Only a node that actually holds an apportioned share is told the box
  // would reveal one. A post, or a unit beneath a negative Treasury pool,
  // has nothing to reveal, and "tick to see it" about a figure that does not
  // exist is a promise the data cannot keep.
  if (hasWithheldEstimate(node)) {
    return {
      label: payLabel || "No cost known for this node",
      // A sourced figure of another kind is drawn hollow and dashed, the
      // badge every unmeasured figure wears: never the filled measured one.
      tone: standIn && standIn.sourced ? "none" : "unavailable",
      note:
        "No record names this node's own cost. The figure this graph could otherwise show is its share of an ancestor's " +
        "measured total, divided among siblings by budget, headcount or subtree size — a number nobody measured, so it is " +
        "not shown here. Tick \u201cAlso show estimated shares of a parent's total\u201d to see it, labelled as the estimate it is." +
        describeCostNoDocument(node) +
        describeSubcommitteeFunding(node) +
        payNote,
    };
  }
  const status = String(node.cost_status || "").toLowerCase();
  const amount = toFiniteAmount(node.resolved_total_amount);
  const validation = String(node.cost_validation || "").toLowerCase();
  if (!status || status === "unavailable" || amount === null || isBelowPrecision(node)) {
    const unavailable = { ...COST_STATUS_COPY.unavailable, label: payLabel || COST_STATUS_COPY.unavailable.label };
    if (isBelowPrecision(node)) {
      return {
        ...unavailable,
        note: "Its share of the estimate above it rounds to less than one cent (or an ancestor's did), so no figure is shown rather than $0." + payNote,
      };
    }
    if (validation === "treasury_pool_negative") {
      return {
        ...unavailable,
        note:
          "The unit above it publishes the Treasury's net figure, and the measured lines beneath that unit already reach or exceed it \u2014 its net outlays are negative, or a line this graph has no node for is. Nothing remains to apportion to its unmeasured parts, so no estimate is shown rather than a guess. There is no estimate for this node to reveal, whatever the estimates box says." +
          payNote,
      };
    }
    if (validation === "post_is_not_a_budget_unit" && employerOf(node)) {
      return {
        ...unavailable,
        label: "No cost known; not on a federal pay schedule",
        note:
          "This is a post, not a unit of government, so no budget figure is shown for it. No federal pay document prices it either, and the documents below say why: the laboratory it sits in is operated by a contractor.",
      };
    }
    if (validation === "post_is_not_a_budget_unit") {
      return {
        ...unavailable,
        note:
          "This is a post, not a unit of government. No federal financial system reports spending for an individual post, and a share of the organisation's budget above it would not be a cost this post incurred \u2014 so no figure is shown, and there is no estimate to reveal." +
          (payNote
            || " Where an official document states what the post is paid, that rate appears below instead, and a salary is not the same thing as a budget."),
      };
    }
    return { ...unavailable, note: COST_STATUS_COPY.unavailable.note + payNote };
  }
  if (String(node.synthetic || "") === "treasury_receipts") {
    return {
      label: "Measured (Treasury accounting line)",
      tone: "measured",
      note: "Not an organisation. The receipts and transfers the Treasury nets inside the published total above, carried here as the statement prints them so the units above sum to that figure to the cent.",
    };
  }
  // A unit the statement prints lines beneath and totals nowhere. The figure
  // is the sum of those lines — the statement's own arithmetic, performed
  // here — and the sentence saying so is the pipeline's own, printed
  // verbatim, so the panel never calls it a line the Treasury prints. The
  // lines themselves are listed under the note by buildCostBlock.
  const headerSumNote = headerSumSentence(node);
  const countedNote = countedInHeaderSumSentence(node);
  if (status === "official" && amount < 0) {
    return {
      ...COST_STATUS_COPY.official,
      note: `Net outlays below zero for the period: the Monthly Treasury Statement (Table 5) reports more receipts than spending for this unit.${headerSumNote}${
        node.treasury_external_section ? ` The Treasury files this line under its "${node.treasury_section}" section, so it is measured but not part of its parent's total here.` : ""
      }${countedNote}`,
    };
  }
  if (status === "official" && node.treasury_external_section) {
    return {
      ...COST_STATUS_COPY.official,
      note: `${headerSumNote ? `U.S. Treasury outlays, from the Monthly Treasury Statement (Table 5).${headerSumNote}` : COST_STATUS_COPY.official.note} The Treasury files this line under its "${node.treasury_section}" section, so it is measured but not part of its parent's total here.${countedNote}`,
    };
  }
  if (status === "official" && countedNote) {
    return {
      ...COST_STATUS_COPY.official,
      note: `${COST_STATUS_COPY.official.note}${countedNote}`,
    };
  }
  if (status === "official" && headerSumNote) {
    return {
      ...COST_STATUS_COPY.official,
      note: `U.S. Treasury outlays, from the Monthly Treasury Statement (Table 5).${headerSumNote}`,
    };
  }
  if (status === "allocated" && amount < 0) {
    const net = toFiniteAmount(node.measured_net_beneath);
    return {
      ...COST_STATUS_COPY.allocated,
      note: `Its measured members' Treasury lines net below zero (${net === null ? "receipts exceeded spending" : formatApproximateCost(net)}); the estimate for its unmeasured members is added to that, and the total stays negative.`,
    };
  }

  const copy = COST_STATUS_COPY[status];
  if (!copy) {
    // An enum the pipeline grew and this map never learned. Show it rather than
    // falling back to something reassuring and wrong.
    return {
      label: status,
      tone: "estimate",
      note: `Unrecognised cost basis reported by the pipeline: ${status}.`,
    };
  }

  if (status === "scaled_official") {
    const reported = toFiniteAmount(node.rollup_total_amount);
    return {
      ...copy,
      note: reported === null
        ? copy.note
        : `The Treasury reported ${formatApproximateCost(reported)} for this unit, more than fits within the parent's estimated share; the figure shown is that cap.`,
    };
  }
  if (status === "allocated") {
    const basis = String(node.cost_basis || "").toLowerCase();
    const phrase =
      COST_BASIS_PHRASES[basis] || (node.cost_basis ? String(node.cost_basis) : "an unspecified weighting");
    // A reader looking at the money has no way to see that the headcount it
    // was divided by is contradicted by OPM's own count of the same unit.
    // The share is not moved — the curated figures are uncited, so nothing
    // here can tell a wrong number from a different population (the Coast
    // Guard's 55,000 uniformed against FedScope's 9,583 civilians) — but the
    // disagreement is a fact and belongs beside the figure it produced.
    const dispute = node.cost_weight_dispute;
    let caveat = "";
    if (dispute && typeof dispute === "object" && typeof dispute.officialEmployees === "number") {
      const period = dispute.period ? ` (${dispute.period})` : "";
      caveat =
        ` The headcount used is the base graph's uncited ${Number(dispute.curatedEmployeesParsed).toLocaleString()};` +
        ` OPM's employment file${period} reports ${dispute.officialEmployees.toLocaleString()} for the same unit.` +
        " The share was not recomputed from OPM's number: the two can count different populations, and neither figure is corrected against the other.";
    }
    // The payouts decide how the siblings divide their pool, not how large
    // the pool is: that is still the group's share of the chamber, which the
    // cascade divides by subtree size. The group is the chamber's committees
    // or, since 2026-10-20, the House's officer offices under its
    // administrative grouping.
    if (basis === "disbursement_weight" || basis === "implied_disbursement_weight") {
      // Keyed on the node's type: only a committee or one of the House's
      // officer offices (typed Office) can carry or be implied from a payout,
      // and an implied one carries no block to read the kind off.
      const group = String(node.type || "").toLowerCase() === "office"
        ? "the House's officer offices"
        : "the committees";
      caveat +=
        ` The payouts set how ${group} divide their pool; the pool itself is still that group's share of the chamber, divided by how many units sit beneath each part.`;
    }
    // The Combined Statement's figures are a completed year's; the pool they
    // divide is this year's, so they set the proportions and nothing else.
    if (basis === "combined_statement_weight") {
      caveat +=
        " Every unit beside it carries the Combined Statement's figure for the last completed fiscal year, and those figures set how the units divide this year's pool; they are not this year's figures for any of them.";
    }
    // The one unmeasured child of a parent whose other children are all
    // measured is not "divided" at all: it takes the whole remainder. The
    // Executive Branch is that case, and its remainder exceeds the root's
    // net total because the government-wide offsetting receipts (a negative
    // line) sit beside it — a sentence about staff-count weighting there
    // was false, and a reader who saw $7.15T under a $6.81T root with it
    // had every right to call the arithmetic wrong.
    // Where a sourced figure of another kind exists and disagrees with the
    // estimate by more than threefold, say so beside the estimate: the
    // Election Assistance Commission's apportioned share is ≈$550M, a
    // subtree-size slice of the independent agencies' pool, and OMB's
    // completed-year outlays for it are a twentieth of that. The estimate
    // is still the cascade's honest arithmetic; the reader should know
    // which figure to believe.
    caveat += sourcedDisagreementNote(node);
    const remainder = soleRemainderNote(node);
    if (remainder) {
      return { ...copy, note: remainder + caveat };
    }
    return {
      ...copy,
      note: `Not a measured budget. Derived by dividing the parent's total, weighted by ${phrase}.${caveat}`,
    };
  }
  return copy;
}

let costParentData = null;

function sourcedDisagreementNote(node) {
  const estimate = toFiniteAmount(node.resolved_total_amount);
  if (estimate === null || estimate <= 0) return "";
  const candidates = [];
  const combined = node.combinedStatementOutlays;
  if (combined && typeof combined === "object" && typeof combined.amount === "number" && combined.amount > 0) {
    candidates.push([`The Treasury's Combined Statement net outlays for this unit's accounts, FY${combined.fiscalYear}`, combined.amount]);
  }
  const omb = node.ombBudget;
  if (omb && typeof omb === "object" && typeof omb.outlays === "number" && omb.outlays > 0) {
    candidates.push([`OMB's FY${omb.fiscalYear} outlays for this unit`, omb.outlays]);
  }
  const fileA = node.usaspendingOutlays;
  if (fileA && typeof fileA === "object" && typeof fileA.amount === "number" && fileA.amount > 0) {
    candidates.push(["USAspending's gross outlays for this unit, fiscal year to date", fileA.amount]);
  }
  if (!candidates.length) return "";
  const [label, figure] = candidates[0];
  const ratio = estimate / figure;
  if (ratio < 3 && ratio > 1 / 3) return "";
  const times = ratio >= 1 ? `${ratio.toFixed(ratio >= 10 ? 0 : 1)}× larger` : `${(1 / ratio).toFixed(1 / ratio >= 10 ? 0 : 1)}× smaller`;
  return ` A sourced figure disagrees: ${label} are ${formatApproximateCost(figure)}, and this estimate is ${times}. The estimate is a share of a pool divided among siblings; where the two differ this much, the sourced figure below is the one to read.`;
}

function soleRemainderNote(node) {
  const parent = costParentData;
  if (!parent || !Array.isArray(parent.children)) return null;
  const siblings = parent.children.filter((c) => c && c.id !== node.id);
  if (!siblings.length) return null;
  const measured = siblings.filter((c) => ["official", "root_total"].includes(String(c.cost_status || "").toLowerCase()));
  if (measured.length !== siblings.length) return null;
  const parentAmount = toFiniteAmount(parent.resolved_total_amount);
  const own = toFiniteAmount(node.resolved_total_amount);
  if (parentAmount === null || own === null) return null;
  const negatives = measured.filter((c) => (toFiniteAmount(c.resolved_total_amount) || 0) < 0);
  let note =
    `Not a measured budget: no Treasury line names this unit. It is the remainder of the parent's measured total after its measured siblings' lines are subtracted, and it is the only unmeasured sibling, so it takes the whole remainder.`;
  if (own > parentAmount && negatives.length) {
    note += ` It exceeds the parent's total because ${negatives.map((c) => `${c.name} (${formatApproximateCost(toFiniteAmount(c.resolved_total_amount))})`).join(", ")} ${negatives.length === 1 ? "is a negative line" : "are negative lines"} beside it: the parent's figure is net of those receipts, and this remainder is not.`;
  }
  return note;
}

function buildCostBlock(node) {
  const block = document.createElement("div");
  block.className = "info-cost";

  const head = document.createElement("div");
  head.className = "info-cost-head";

  // When the estimate is withheld and a salary is shown in its place, the
  // heading must not read COST: a rate of basic pay for one post is not what
  // a unit costs, and the label is the first thing a reader takes as the
  // claim. The period line below is the Treasury anchor's and is replaced for
  // the same reason by a line naming the pay document, where there is one.
  const standIn = costStandInOf(node);
  const heading = standIn ? standInHeading(standIn) : null;
  // A post DOE's documents say a contractor's laboratory employs: no pay
  // document prices it and none ever will, so the headline says why rather
  // than "Not available", and the heading is PAY because that is the claim.
  const employer = standIn ? null : employerOf(node);
  const period = heading ? { label: heading.period, amountKind: null } : getCostPeriod(node);
  const label = document.createElement("span");
  label.className = "info-cost-label";
  label.textContent = heading ? heading.label : employer ? "PAY" : coversFullYear(period.amountKind) ? "ANNUAL COST" : "COST";
  head.appendChild(label);

  const amountText = formatCostAmount(node);
  const amount = document.createElement("span");
  amount.className = "info-cost-amount";
  amount.textContent = amountText === null ? (employer ? "Not on a federal pay schedule" : "Not available") : amountText;
  // A measured figure is printed exact — sixteen digits for the root — and
  // that stays the primary reading. Above a billion dollars a compact form is
  // set beneath it so the magnitude can be read at a glance: the same number
  // to three figures, never a different claim. Estimates are untouched; they
  // were always rounded and marked ≈.
  const exactAmount = toFiniteAmount(node.resolved_total_amount);
  if (amountText !== null && !standIn && isCostIdentifiedForTheNode(node) && exactAmount !== null && Math.abs(exactAmount) >= 1e9) {
    const compact = document.createElement("span");
    compact.className = "info-cost-compact";
    compact.textContent = `${formatApproximateCost(exactAmount)}, to three figures`;
    compact.title = "The same measured figure, rounded for reading; the exact figure above it is the claim.";
    amount.appendChild(compact);
  }
  // A sourced figure of another kind gets the same reading aid: its own
  // number, to three figures, never a different claim.
  const sourcedAmount = standIn && standIn.sourced ? toFiniteAmount(standIn.block[{ fileA: "amount", combined: "amount", omb: "outlays", audited: "netCostUsd", disbursed: "amount" }[standIn.kind]]) : null;
  if (sourcedAmount !== null && Math.abs(sourcedAmount) >= 1e9) {
    const compact = document.createElement("span");
    compact.className = "info-cost-compact";
    compact.textContent = `${formatApproximateCost(sourcedAmount)}, to three figures`;
    compact.title = "The same sourced figure, rounded for reading; the exact figure above it is what the source gives.";
    amount.appendChild(compact);
  }
  head.appendChild(amount);
  block.appendChild(head);

  // Rendered verbatim, including a label this code does not recognise: an
  // unmapped period must be visible rather than quietly dropped.
  if (period.label && amountText !== null) {
    const periodLine = document.createElement("div");
    periodLine.className = "info-cost-period";
    periodLine.style.fontSize = "12px";
    periodLine.style.color = "var(--text-2)";
    periodLine.style.lineHeight = "1.6";
    periodLine.style.marginTop = "3px";
    periodLine.textContent = period.label;
    block.appendChild(periodLine);
  }

  const copy = describeCost(node);
  const badge = document.createElement("span");
  badge.className = `info-cost-badge is-${copy.tone}`;
  badge.textContent = copy.label;
  block.appendChild(badge);

  const note = document.createElement("div");
  note.className = "info-cost-note";
  note.textContent = copy.note;
  block.appendChild(note);

  // "listed below" in the header-sum sentence means here: every line the
  // statement prints beneath the unit's header, by printed name and amount.
  const headerSumLines = buildHeaderSumLines(node);
  if (headerSumLines) block.appendChild(headerSumLines);
  const sumLines = buildTreasurySumLines(node);
  if (sumLines) block.appendChild(sumLines);
  if (employer && amountText === null) block.appendChild(buildEmployerLines(employer));
  const payBlank = standIn || employer || amountText !== null ? null : payNoDocumentOf(node);
  if (payBlank) block.appendChild(buildPayNoDocumentLines(payBlank));
  const spending = buildSpendingByKind(node);
  if (spending) block.appendChild(spending);
  const freshness = buildFreshnessLines(node);
  if (freshness) block.appendChild(freshness);
  const changed = buildChangeLines(node);
  if (changed) block.appendChild(changed);

  // The estimate was always one tick away, and since 2026-10-05 the tick is
  // here too. The owner read "the costs have been disappearing" off a panel
  // whose figure sat behind a checkbox in the other column; the data had not
  // changed — 693 nodes carry an apportioned share and the default view has
  // withheld every one of them since 2026-09-09, by the owner's own decision
  // — so the control that reveals it now sits beside the sentence saying it
  // is withheld. It is the same checkbox: one click here turns the estimates
  // on for every node, and the box in the column reflects it.
  if (hasWithheldEstimate(node) && dom.toggleExactCosts) {
    const reveal = document.createElement("button");
    reveal.type = "button";
    reveal.className = "info-cost-reveal";
    reveal.textContent = "Show the estimate";
    reveal.title = "Turns on \u201cAlso show estimated shares of a parent's total\u201d for every node";
    reveal.addEventListener("click", () => {
      if (!dom.toggleExactCosts.checked) dom.toggleExactCosts.click();
    });
    block.appendChild(reveal);
  }

  return block;
}

// The first eight children, then a row that opens the rest. The old "+ 241
// more" was a dead div: the White House Office carries 249 children and 241
// of them could not be reached from the panel at all. The list scrolls.
const CHILD_LIST_PREVIEW = 8;

// What a sourced figure of another kind is, in the few words a list row has.
// Unlabelled, in the pay grey, a unit's gross outlays or a committee's payout
// read as a cost or a salary.
const SOURCED_ROW_KINDS = {
  // "To date" alone read as current: the file's own last day is named.
  fileA: ["amount", (block) => `${blockFiscalYear(block.fiscalYear)} gross outlays ${block.periodAsOf ? `to ${block.periodAsOf}` : "to a date not recorded"}`],
  combined: ["amount", (block) => `${blockFiscalYear(block.fiscalYear)} net outlays`],
  omb: ["outlays", (block) => `${blockFiscalYear(block.fiscalYear)} OMB outlays`],
  audited: ["netCostUsd", (block) => `${blockFiscalYear(block.fiscalYear)} audited net cost`],
  disbursed: ["amount", (block) => `paid out ${rowMonths(block.period)}`],
};

// "Apr–Jun 2026" from the period's own ISO dates. No Date object: a time zone
// must not move a month.
function rowMonths(period) {
  const names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const parts = [period?.start, period?.end].map((iso) => /^(\d{4})-(\d{2})-\d{2}$/.exec(String(iso || "")));
  if (parts.some((part) => !part)) return "over a period not recorded";
  const [[, fromYear, fromMonth], [, toYear, toMonth]] = parts;
  const from = names[Number(fromMonth) - 1];
  const to = names[Number(toMonth) - 1];
  return fromYear === toYear ? `${from}–${to} ${toYear}` : `${from} ${fromYear}–${to} ${toYear}`;
}

// A short figure for a list row: the same honest rule the panel's headline
// follows (formatCostAmount: a measured line in full, an estimate only when
// the reader asked for estimates, a salary where a post has one, nothing
// otherwise), compressed to three figures so forty rows scan as a column.
function rowFigure(child) {
  const text = formatCostAmount(child);
  if (!text) return null;
  const compactDollars = (amount) => formatApproximateCost(amount)
    .replace(" trillion", "T").replace(" billion", "B").replace(" million", "M").replace(" thousand", "K");
  // A range is two bounds and no rate: shown as one figure it read as the
  // salary, and it was the minimum.
  const standIn = costStandInOf(child);
  if (standIn && (standIn.kind === "range" || standIn.kind === "tier")) {
    return { text: `${compactDollars(standIn.block.minimum)} – ${compactDollars(standIn.block.maximum)} range`, kind: "pay" };
  }
  if (standIn && standIn.sourced && SOURCED_ROW_KINDS[standIn.kind]) {
    const [field, describe] = SOURCED_ROW_KINDS[standIn.kind];
    const heading = standInHeading(standIn);
    return {
      text: compactDollars(standIn.block[field]),
      kind: "sourced",
      note: describe(standIn.block),
      title: `${heading.label} — ${heading.period}`,
    };
  }
  const approx = text.startsWith("≈");
  // An estimate is printed in words ("≈ $1.27 billion"), so the magnitude
  // word is part of the figure: read without it, $1.27 billion was $1.
  const money = /(-?\$[\d,]+(?:\.\d+)?)(?:\s+(trillion|billion|million|thousand))?/.exec(text);
  if (!money) return { text, kind: "pay" };
  const magnitude = { trillion: 1e12, billion: 1e9, million: 1e6, thousand: 1e3 }[money[2] || ""] || 1;
  const amount = Number(money[1].replace(/[$,]/g, "")) * magnitude;
  if (!Number.isFinite(amount)) return { text, kind: "pay" };
  const compact = compactDollars(amount);
  if (approx) return { text: `${compact} ~`, kind: "estimate" };
  if (standIn) return { text: compact, kind: "pay" };
  return { text: compact, kind: "measured" };
}

function isReplacedUnit(data) {
  return String(data?.lifecycle || "") === "superseded";
}

// Replaced itself, or filed under a unit that is (graph.js marks the latter).
function isReplacedOrBeneath(data) {
  return isReplacedUnit(data) || Boolean(data?.__replacedAbove);
}

// The sub-units a list or a count may name: replaced ones, and what sits
// beneath one, only when asked for, as the 3D scene draws them.
function listedChildren(parent, children) {
  const listed = dom.toggleSuperseded?.checked ? children : children.filter((child) => !isReplacedOrBeneath(child));
  const hidden = children.length - listed.length;
  const why = isReplacedOrBeneath(parent) ? "beneath a replaced unit" : "replaced";
  return { listed, note: hidden ? ` (${hidden.toLocaleString()} ${why}, hidden)` : "" };
}

function renderChildrenList(nodeObj, children, showAll) {
  dom.childrenList.replaceChildren();
  if (children.length === 0) {
    dom.childrenLabel.style.display = "none";
    return;
  }
  dom.childrenLabel.style.display = "block";
  // Offices and agencies first, then posts, each group in the curated order:
  // a department lists its sixteen officers before its five bureaus, so the
  // eight-row preview used to show only posts and never the units with money.
  const { listed, note: hiddenNote } = listedChildren(nodeObj.data, children);
  const units = listed.filter((child) => !isPostType(child));
  const posts = listed.filter((child) => isPostType(child));
  const ordered = [...units, ...posts];
  setText(
    dom.childrenLabel,
    (units.length && posts.length
      ? `Sub-units — ${units.length.toLocaleString()} ${units.length === 1 ? "unit" : "units"}, ${posts.length.toLocaleString()} ${posts.length === 1 ? "post" : "posts"}`
      : posts.length ? `Positions — ${posts.length.toLocaleString()}` : listed.length ? "Sub-units" : "Sub-units — none shown") + hiddenNote,
  );
  const fragment = document.createDocumentFragment();
  const shown = showAll ? ordered : ordered.slice(0, CHILD_LIST_PREVIEW);
  let firstPostDrawn = false;
  for (const child of shown) {
    const item = document.createElement("div");
    item.className = "child-item";
    const isPost = isPostType(child);
    if (isPost) {
      item.classList.add("is-post");
      if (!firstPostDrawn && units.length > 0) {
        item.classList.add("child-group-start");
        firstPostDrawn = true;
      }
    }

    const dot = document.createElement("div");
    dot.className = "child-dot";
    dot.style.background = child.color || "#666";
    item.appendChild(dot);

    const label = document.createElement("span");
    label.className = "child-name";
    label.textContent = isReplacedUnit(child)
      ? `${child.name} · replaced`
      : child.__replacedAbove ? `${child.name} · under a replaced unit` : child.name;
    item.appendChild(label);

    const figure = rowFigure(child);
    if (figure) {
      const amount = document.createElement("span");
      amount.className = `child-figure is-${figure.kind}`;
      amount.textContent = figure.text;
      if (figure.note) {
        const note = document.createElement("span");
        note.className = "child-figure-kind";
        note.textContent = figure.note;
        amount.append(" ", note);
        amount.title = figure.title;
      }
      item.appendChild(amount);
    }
    const grandchildren = listedChildren(child, child.children || []).listed.length;
    if (grandchildren > 0) {
      const count = document.createElement("span");
      count.className = "child-count";
      count.textContent = `${grandchildren.toLocaleString()} ›`;
      item.appendChild(count);
    }

    makeInteractiveRow(item, `Open ${child.name}`, () => {
      const childObj = state.graph.getNodeById(child.id);
      if (childObj) {
        selectAndFocus(childObj);
        return;
      }
      state.graph.expandNode(nodeObj, true);
      pollForRevealedNode(child.id);
    });

    fragment.appendChild(item);
  }

  if (!showAll && ordered.length > CHILD_LIST_PREVIEW) {
    const more = document.createElement("div");
    more.className = "child-item child-item-more";
    more.id = "info-children-more";
    const dot = document.createElement("div");
    dot.className = "child-dot";
    dot.style.background = "#555";
    more.appendChild(dot);
    const label = document.createElement("span");
    label.className = "child-name";
    const rest = ordered.length - CHILD_LIST_PREVIEW;
    label.textContent = `+ ${rest.toLocaleString()} more — show all ${ordered.length.toLocaleString()}`;
    more.appendChild(label);
    makeInteractiveRow(more, `Show all ${ordered.length} sub-units`, () => {
      renderChildrenList(nodeObj, children, true);
      const first = dom.childrenList.children[CHILD_LIST_PREVIEW];
      if (first && typeof first.focus === "function") first.focus();
    });
    fragment.appendChild(more);
  }

  dom.childrenList.appendChild(fragment);
}

// OPM FedScope payroll: the civilian staff's total annualized adjusted basic
// pay (this repository's sum of the table's printed rows) on an organisation,
// and, on an UNPRICED post, one context line read off the parent's block,
// never a figure for the post itself. Nothing here writes to the data.
function payrollStatRows(nodeObj) {
  const rows = [];
  const data = nodeObj?.data || {};
  const fmt = (n) => `$${Math.round(n).toLocaleString()}`;
  const block = data.payrollOfficial;
  if (block && typeof block === "object" && typeof block.totalAnnualPay === "number") {
    const range = Array.isArray(block.rowAverageRange)
      ? `; sub-agency averages ${fmt(block.rowAverageRange[0])}–${fmt(block.rowAverageRange[1])}`
      : "";
    rows.push([
      `PAY OF CIVILIAN STAFF — OPM FedScope (${block.period}; annualized adjusted basic pay, not the cost)`,
      `${fmt(block.totalAnnualPay)} for ${block.employees.toLocaleString()} staff, average ${fmt(block.average)}${range}. ` +
        "Civilians in an active pay status only; USPS and intelligence agencies excluded; sum of OPM's printed row averages.",
    ]);
  }
  const parentBlock = nodeObj?.parent?.data?.payrollOfficial;
  if (isPostType(data) && !costStandInOf(data) && !data.positionEmployer &&
      parentBlock && typeof parentBlock.average === "number") {
    rows.push([
      "STAFF PAY CONTEXT",
      `Staff of ${nodeObj.parent.data.name} earn on average ${fmt(parentBlock.average)} (OPM FedScope, ${parentBlock.period}); this is not this post's pay.`,
    ]);
  }
  return rows;
}

function renderInfoPanel(nodeObj) {
  if (!nodeObj) {
    return;
  }

  const data = nodeObj.data;
  const activeCluster = nodeObj.isCluster ? nodeObj : nodeObj.clusterRef || null;
  const clusterCount =
    activeCluster?.count ||
    activeCluster?.data?.count ||
    Math.max(0, (data.__meta?.subtreeCount || 1) - 1);
  const isClusteredView = Boolean(activeCluster);
  const clusterReason = activeCluster?.data?.clusterReason || "";
  const clusterTierLabel = activeCluster?.data?.clusterTierLabel || "Current View";
  const loadedBranchCount = activeCluster?.data?.loadedBranchCount || 0;
  setText(dom.infoName, data.name);
  setText(dom.infoType, data.type || "—");
  setText(dom.infoDesc, data.desc || "—");
  renderDescriptionProvenance(data, isClusteredView);
  renderOfficialDescription(data, isClusteredView);
  renderHeadcountProvenance(data);
  renderPositionListing(data);
  renderCurrentListing(data);
  renderVacancyListing(data);
  renderStatutoryPay(data);
  renderDerivedPay(data);
  renderTierReferencePay(data);
  renderMilitaryPay(data);
  renderSchedulePay(data);
  renderReportedPay(data);
  renderCountProvenance(data);

  if (isClusteredView) {
    setText(dom.infoType, `${data.type || "Group"} Cluster`);
    setText(
      dom.infoDesc,
      `${clusterReason} Represents ${clusterCount.toLocaleString()} descendants across ${loadedBranchCount.toLocaleString()} loaded sub-branches.`,
    );
  }
  if (data.isCandidate) {
    // Not "Office Candidate": the type is the scan's guess about a name that
    // may not be a government body at all.
    setText(dom.infoType, `Unreviewed candidate record — type guessed${data.type ? `: ${data.type}` : ""}`);
  }

  const statsFragment = document.createDocumentFragment();
  // The parent's data, for the one estimate sentence that needs the
  // siblings (soleRemainderNote). Read off the render node and never
  // stored on the data, which the viewer copy would then carry.
  costParentData = nodeObj && nodeObj.parent && nodeObj.parent.data ? nodeObj.parent.data : null;
  statsFragment.appendChild(buildCostBlock(data));
  costParentData = null;
  const statRows = [];
  // The curated figure is uncited and mixes populations (civilians, uniformed
  // members, contractors); OPM's is sourced, dated, and civilians only. Both
  // are shown, each labelled for what it is, and where they disagree the panel
  // says so rather than picking one.
  const official = data.employeesOfficialSource;
  if (data.employees) {
    statRows.push([official ? "EMPLOYEES (uncited, from the base graph)" : "EMPLOYEES", data.employees]);
  }
  if (typeof data.employeesOfficial === "number" && official && typeof official === "object") {
    const period = official.period ? ` (${official.period})` : "";
    statRows.push([`EMPLOYEES — ${headcountSourceLabel(official)}${period}`, data.employeesOfficial.toLocaleString()]);
  }
  statRows.push(...payrollStatRows(nodeObj));
  // USAspending File A, under its own heading so it can never read as the
  // cost: gross outlays, fiscal-year-to-date, from a different system.
  const auditedRow = data.auditedNetCost;
  if (auditedRow && typeof auditedRow === "object" && typeof auditedRow.netCostUsd === "number") {
    statRows.push([
      `AUDITED NET COST — Treasury Statement of Net Cost (FY${auditedRow.fiscalYear}, ended ${auditedRow.statementDate}; not the cost)`,
      `$${Math.round(auditedRow.netCostUsd).toLocaleString()}`,
    ]);
  }
  const fileA = data.usaspendingOutlays;
  if (fileA && typeof fileA === "object" && typeof fileA.amount === "number") {
    statRows.push([
      `GROSS OUTLAYS — USAspending File A (FY${fileA.fiscalYear} to ${fileA.periodAsOf}; not the cost)`,
      `$${Math.round(fileA.amount).toLocaleString()}`,
    ]);
  }
  // The Treasury's Combined Statement for the unit's reviewed accounts, under
  // its own heading: a completed year on the Treasury's own net basis.
  const combinedRow = data.combinedStatementOutlays;
  if (combinedRow && typeof combinedRow === "object" && typeof combinedRow.amount === "number") {
    statRows.push([
      `NET OUTLAYS — Treasury Combined Statement (FY${combinedRow.fiscalYear}, a completed year; not the cost)`,
      formatSignedWholeDollars(combinedRow.amount),
    ]);
  }
  // OMB's Public Budget Database, under its own heading for the same reason:
  // a COMPLETED fiscal year on OMB's basis, where the cost above is the
  // current year to date on the Treasury's. Both figures the package reports
  // are shown, because budget authority and outlays are different quantities
  // and showing one alone invites the reader to treat it as the other.
  const omb = data.ombBudget;
  if (omb && typeof omb === "object") {
    if (typeof omb.outlays === "number") {
      statRows.push([
        `OUTLAYS — OMB Public Budget Database (FY${omb.fiscalYear} actual; not the cost)`,
        formatSignedWholeDollars(omb.outlays),
      ]);
    }
    if (typeof omb.budgetAuthority === "number") {
      statRows.push([
        `BUDGET AUTHORITY — OMB Public Budget Database (FY${omb.fiscalYear} actual)`,
        formatSignedWholeDollars(omb.budgetAuthority),
      ]);
    }
  }
  // What the chamber paid out for the committee's account, under its own
  // heading: the chamber's report and its period, never the word COST alone.
  const disbursedRow = data.committeeDisbursements;
  if (disbursedRow && typeof disbursedRow === "object" && typeof disbursedRow.amount === "number") {
    statRows.push([
      `DISBURSEMENTS — ${disbursementReportLabel(disbursedRow)}, ${disbursementPeriodLabel(disbursedRow)} (not the cost)`,
      `$${Math.round(disbursedRow.amount).toLocaleString()}`,
    ]);
  }
  if (data.budget) {
    // A hand-typed note in the curated file, not a sourced figure. Unlabelled it
    // read as a second, contradictory cost beneath the estimate.
    statRows.push(["BUDGET NOTE (hand-compiled)", data.budget]);
  }
  if ((data.children || []).length > 0) {
    const { listed, note } = listedChildren(data, data.children);
    // A name that states a count is a claim about how many there are. Where
    // the graph carries fewer, the row says so: "Individual Senator Offices
    // (100)" carries eighteen, and a reader who expands it would otherwise
    // have nothing telling them the other eighty-two are absent.
    statRows.push([
      data.childrenIncomplete ? `SUB-UNITS (of the ${data.statedChildCount} its name states)` : "SUB-UNITS",
      `${listed.length}${note}`,
    ]);
  }
  // A position node whose name stands for several posts is drawn as one.
  const represents = data.representsPosts;
  if (represents && typeof represents === "object") {
    const value =
      represents.kind === "exact"
        ? String(represents.count)
        : represents.kind === "range"
          ? `${represents.low}–${represents.high}`
          : `unstated (\u201c${represents.as_written}\u201d)`;
    statRows.push(["POSTS THIS NODE STANDS FOR", value]);
  }
  if (isClusteredView) {
    statRows.push(["CLUSTER SIZE", clusterCount.toLocaleString()]);
    statRows.push(["CLUSTER TIER", clusterTierLabel]);
    statRows.push(["LOADED BRANCHES", loadedBranchCount.toLocaleString()]);
  }
  statRows.push(["DEPTH", String(nodeObj.depth)]);

  for (const [label, value] of statRows) {
    const row = document.createElement("div");
    row.className = "info-stat";

    const labelSpan = document.createElement("span");
    labelSpan.className = "info-stat-label";
    labelSpan.textContent = label;
    row.appendChild(labelSpan);

    const valueSpan = document.createElement("span");
    valueSpan.className = "info-stat-val";
    valueSpan.textContent = value;
    row.appendChild(valueSpan);

    statsFragment.appendChild(row);
  }
  dom.infoStats.replaceChildren(statsFragment);

  const children = data.children || [];
  renderChildrenList(nodeObj, children, false);
  const shownCount = listedChildren(data, children).listed.length;

  if (children.length > 0 && shownCount === 0) {
    // Not "No Sub-nodes": there are some, and the box that shows them is named.
    // Expanded or not, there is nothing to expand or collapse on screen.
    dom.btnExpand.disabled = true;
    dom.btnExpand.style.display = "block";
    setText(dom.btnExpand, "Sub-nodes hidden — see replaced units");
    dom.btnExpandAll.style.display = "none";
    dom.btnCollapse.style.display = "none";
  } else if (children.length > 0 && !nodeObj.expanded) {
    dom.btnExpand.disabled = false;
    dom.btnExpand.style.display = "block";
    setText(dom.btnExpand, `Expand — ${shownCount} nodes`);
    dom.btnExpandAll.disabled = false;
    dom.btnExpandAll.style.display = "block";
    setText(dom.btnExpandAll, "Expand All Below");
    if (isClusteredView) {
      setText(dom.btnExpand, `Open Cluster - ${shownCount} nodes`);
      setText(dom.btnExpandAll, "Open Full Branch");
    }
    dom.btnCollapse.style.display = "none";
  } else if (nodeObj.expanded) {
    dom.btnExpand.disabled = true;
    dom.btnExpand.style.display = "block";
    setText(dom.btnExpand, "Already Expanded");
    dom.btnExpandAll.disabled = false;
    dom.btnExpandAll.style.display = "block";
    setText(dom.btnExpandAll, "Expand All Below");
    dom.btnCollapse.style.display = "block";
  } else {
    // A leaf carries nothing "Expand All Below" would add beyond what
    // "No Sub-nodes" already says, so it is hidden rather than shown a
    // second time disabled with identical text.
    dom.btnExpand.disabled = true;
    dom.btnExpand.style.display = "block";
    setText(dom.btnExpand, "No Sub-nodes");
    dom.btnExpandAll.style.display = "none";
    dom.btnCollapse.style.display = "none";
  }

  setInfoPanelOpen(!state.panelClosed);
  setText(dom.btnFlyMode, state.graph?.isFlyMode() ? "Disable Fly Mode" : "Enable Fly Mode");
  if (dom.btnTraceOrigin) {
    renderOriginTrace(nodeObj);
  }
  placementParentData = nodeObj.parent && nodeObj.parent.data ? nodeObj.parent.data : null;
  renderVerificationPanel(data, !nodeObj.isCluster && !data.isCandidate && nodeObj === state.graph.getRootNode());
  renderSitsUnder(nodeObj);
  renderBreadcrumb(nodeObj);
  // A different node starts at the top; a re-render of the same one keeps
  // the reader's place.
  if (state.panelNodeId !== data.id) {
    state.panelNodeId = data.id;
    dom.infoPanel.scrollTop = 0;
    dom.childrenList.scrollTop = 0;
  }
}

function updateTooltip(payload) {
  if (!payload) {
    dom.tooltip.style.display = "none";
    return;
  }

  dom.tooltip.style.display = "block";
  dom.tooltip.style.left = `${payload.x + 14}px`;
  dom.tooltip.style.top = `${payload.y - 10}px`;
  setText(dom.tooltip, payload.node.data.name);
}

function closeSearch() {
  dom.searchResults.style.display = "none";
  dom.searchResults.replaceChildren();
}

// --- Search ranking: the exact name; then an acronym the name declares in
// brackets, or its initials; then a word in the name starting with the query;
// then the query anywhere in the name; then the type or the path. Ties go to
// the published graph over candidates, then to the node nearer the root.
const SEARCH_LIMIT = 12;

function foldSearchText(value) {
  return String(value || "").toLowerCase().replace(/[‘’]/g, "'").replace(/\s+/g, " ").trim();
}

// Both ways initials are written: "EPA" skips "of", "DoD" keeps it.
function initialsOf(words, skipped) {
  return words.filter((word) => !skipped.includes(word.toLowerCase())).map((word) => word[0]).join("").toLowerCase();
}

function prepareSearchIndex(items) {
  return items.map((item, order) => {
    const name = String(item.name || "");
    const unbracketed = name.replace(/\s*\([^()]*\)/g, "");
    const acronyms = [];
    for (const group of name.matchAll(/\(([^()]*)\)/g)) {
      for (const part of group[1].split(/[\/,]/)) {
        const token = part.trim();
        if (/^[A-Za-z0-9&.-]{2,10}$/.test(token) && (token.match(/[A-Z]/g) || []).length >= 2) {
          acronyms.push(token.toLowerCase());
        }
      }
    }
    const words = unbracketed.split(/[^A-Za-z0-9&]+/).filter(Boolean);
    return {
      item,
      order,
      name: foldSearchText(name),
      bare: foldSearchText(unbracketed).replace(/^the /, ""),
      acronyms,
      // A post's title is not abbreviated this way.
      initials: /position/i.test(item.type)
        ? []
        : [initialsOf(words, ["of", "the", "and", "for", "&"]), initialsOf(words, ["the", "and", "&"])],
      type: foldSearchText(item.type),
      path: foldSearchText(item.pathStr),
      depth: item.pathStr ? item.pathStr.split(" › ").length : 0,
    };
  });
}

function startsAWord(text, query) {
  for (let at = text.indexOf(query); at !== -1; at = text.indexOf(query, at + 1)) {
    if (at === 0 || !/[a-z0-9]/.test(text[at - 1])) return true;
  }
  return false;
}

function searchTier(entry, query) {
  if (entry.name === query || entry.bare === query.replace(/^the /, "")) return 0;
  if (entry.acronyms.includes(query)) return 1;
  if (/^[a-z]{3,6}$/.test(query) && entry.initials.includes(query)) return 2;
  if (startsAWord(entry.name, query)) return 3;
  if (entry.name.includes(query)) return 4;
  if (entry.type.includes(query) || entry.path.includes(query)) return 5;
  return -1;
}

function searchNodes(query, showCandidates, showReplaced) {
  const hits = [];
  for (const entry of state.searchIndex) {
    if (entry.item.isCandidate && !showCandidates) continue;
    if (entry.item.replaced && !showReplaced) continue;
    const tier = searchTier(entry, query);
    if (tier >= 0) hits.push({ tier, entry });
  }
  hits.sort((a, b) =>
    a.tier - b.tier ||
    Number(Boolean(a.entry.item.isCandidate)) - Number(Boolean(b.entry.item.isCandidate)) ||
    a.entry.depth - b.entry.depth ||
    a.entry.order - b.entry.order);
  return hits.slice(0, SEARCH_LIMIT).map((hit) => hit.entry.item);
}

function runSearch() {
  const query = foldSearchText(dom.searchInput.value);
  if (query.length < 2) {
    closeSearch();
    return;
  }
  renderSearchResults(searchNodes(query, Boolean(dom.toggleCandidates?.checked), Boolean(dom.toggleSuperseded?.checked)));
}

// Moves the highlighted result up or down, wrapping. Focus follows it when
// it is already on a row, and stays in the box otherwise.
function moveSearchHighlight(step) {
  const rows = [...dom.searchResults.querySelectorAll(".sr-item")];
  if (!rows.length) return;
  const current = rows.findIndex((row) => row.classList.contains("active"));
  const next = current === -1
    ? (step > 0 ? 0 : rows.length - 1)
    : (current + step + rows.length) % rows.length;
  rows.forEach((row, index) => row.classList.toggle("active", index === next));
  rows[next].scrollIntoView({ block: "nearest" });
  if (document.activeElement !== dom.searchInput) rows[next].focus();
}

// "/" reaches the box; the arrows, Enter and Escape work the list.
function bindSearchKeys() {
  document.addEventListener("keydown", (event) => {
    if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey || event.defaultPrevented) return;
    if (isTextEntryTarget(event.target) || isDialogOpen()) return;
    // The Directory hides this search and has its own.
    const field = document.body.classList.contains("atlas-mode") ? document.getElementById("atlas-search") : dom.searchInput;
    if (!field) return;
    event.preventDefault();
    field.focus();
    field.select();
  });

  const wrap = document.getElementById("search-wrap");
  if (!wrap) return;
  wrap.addEventListener("keydown", (event) => {
    if (event.isComposing) return;
    const open = dom.searchResults.style.display === "block";
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        runSearch();
        return;
      }
      moveSearchHighlight(event.key === "ArrowDown" ? 1 : -1);
    } else if (event.key === "Enter" && event.target === dom.searchInput && open) {
      // A focused row handles its own Enter (makeInteractiveRow).
      const row = dom.searchResults.querySelector(".sr-item.active") || dom.searchResults.querySelector(".sr-item");
      if (!row) return;
      event.preventDefault();
      dom.searchInput.blur();
      row.click();
    } else if (event.key === "Escape") {
      event.preventDefault();
      if (open) {
        closeSearch();
        dom.searchInput.focus();
      } else if (dom.searchInput.value) {
        dom.searchInput.value = "";
      } else {
        dom.searchInput.blur();
      }
    }
  });
}

function renderSearchResults(matches) {
  dom.searchResults.replaceChildren();
  if (matches.length === 0) {
    const empty = document.createElement("div");
    empty.className = "sr-empty";
    empty.setAttribute("role", "status");
    empty.textContent = "No matches";
    dom.searchResults.appendChild(empty);
    dom.searchResults.style.display = "block";
    return;
  }

  const fragment = document.createDocumentFragment();
  for (const match of matches) {
    const row = document.createElement("div");
    row.className = "sr-item";

    const name = document.createElement("span");
    name.className = "sr-name";
    name.textContent = match.name;
    row.appendChild(name);

    if (match.pathStr) {
      const path = document.createElement("span");
      path.className = "sr-path";
      path.textContent = match.pathStr;
      row.appendChild(path);
    }

    const type = document.createElement("span");
    type.className = "sr-type";
    const status = getVerificationBadgeConfig(match).label;
    const replaced = match.replaced === "unit" ? " · replaced" : match.replaced ? " · under a replaced unit" : "";
    // A candidate's type is the crawler's guess, never a recorded kind.
    const kind = match.isCandidate ? `${match.type} (guessed)` : match.type;
    type.textContent = `${kind} — ${status}${replaced}`;
    type.style.color = match.color || "#666";
    type.style.borderColor = `${match.color || "#666"}40`;
    row.appendChild(type);

    makeInteractiveRow(row, `${match.name}${match.pathStr ? `, ${match.pathStr}` : ""}`, () => {
      closeSearch();
      dom.searchInput.value = "";
      revealAndSelect(match.id);
    });

    fragment.appendChild(row);
  }

  dom.searchResults.appendChild(fragment);
  dom.searchResults.style.display = "block";
}

const REVEAL_TIMEOUT_MS = 2000;

function cancelRevealLoop() {
  if (state.revealFrame) {
    window.cancelAnimationFrame(state.revealFrame);
    state.revealFrame = 0;
  }
}

function pollForRevealedNode(id, timeoutMs = REVEAL_TIMEOUT_MS) {
  cancelRevealLoop();
  const deadline = performance.now() + timeoutMs;
  const settle = () => {
    state.revealFrame = 0;
    const revealed = state.graph.getNodeById(id);
    if (revealed) {
      selectAndFocus(revealed);
      return;
    }
    if (performance.now() >= deadline) {
      console.warn(`Reveal timed out for node "${id}".`);
      return;
    }
    if (!state.graph.hasPendingExpansions()) {
      console.warn(`Node "${id}" never materialized - abandoning reveal.`);
      return;
    }
    state.revealFrame = window.requestAnimationFrame(settle);
  };
  state.revealFrame = window.requestAnimationFrame(settle);
}

// A manual depth filter below the node's own depth would draw the node
// alone — it is exempt as the selection — with every ancestor above it
// hidden. Revealing a node is an explicit request to see it, so the filter
// is lifted to "all", through the same button a hand would press, so the
// control and the stored preference agree with what is on screen.
function ensureDepthFilterCovers(depth) {
  const active = document.querySelector(".depth-btn.active");
  const current = active && active.dataset.depth !== "all" ? Number(active.dataset.depth) : Infinity;
  if (Number.isFinite(current) && current < depth) {
    // A limit nobody chose is lifted without writing a choice over theirs.
    if (state.autoDepth) {
      releaseAutoDepth();
      return;
    }
    const all = document.querySelector('.depth-btn[data-depth="all"]');
    if (all) all.click();
  }
}

// "Expand to depth N" limits the picture for itself. Asking for something
// deeper (Expand, Expand All Below, Whole, a deeper node) lifts that limit,
// which otherwise loaded the nodes and drew none of them. A limit the reader
// chose with a depth button stands, and nothing here is remembered.
function releaseAutoDepth() {
  if (!state.autoDepth) return;
  state.autoDepth = false;
  document.querySelectorAll(".depth-btn").forEach((item) => item.classList.toggle("active", item.dataset.depth === "all"));
  state.graph.setDepthFilter(Infinity);
  updateStats(state.graph.getStats());
}

// Select the node and fly the camera to it, close enough that its LOD tier
// draws its level (graph.focusNode) — selection alone re-centred the camera
// at whatever distance it was, so a depth-8 node reached by search sat at
// "Agency View | depth 3" with its ancestors between depths 4 and 7 undrawn.
function selectAndFocus(nodeObj) {
  if (!nodeObj) return;
  ensureDepthFilterCovers(nodeObj.depth);
  state.graph.setSelectedNode(nodeObj);
  state.graph.focusNode(nodeObj);
  // Nobody is watching the flight while the Directory covers the picture;
  // it is settled when the universe is shown again.
  if (document.body.classList.contains("atlas-mode")) state.settleOnShow = true;
}

function revealAndSelect(id) {
  cancelRevealLoop();
  const revealed = state.graph.revealNodeById(id, true);
  if (!revealed) {
    // graph.js contract: a falsy return is deterministic failure (unknown id or
    // unbuildable ancestor) - never retry it.
    console.warn(`Node "${id}" could not be revealed.`);
    return false;
  }
  selectAndFocus(revealed);
  return true;
}

// Select what the URL or the directory already names: its history entry
// exists, so none is written.
function selectWithoutHistory(id) {
  state.historyNavigation = true;
  try {
    return revealAndSelect(id);
  } finally {
    state.historyNavigation = false;
  }
}

function describeUnopenedLink(id) {
  const entry = state.searchIndex.find((candidate) => candidate.item.id === id);
  if (entry?.item.isCandidate) {
    return `This link names an unreviewed candidate record (“${id}”), which is not in the published graph.`;
  }
  if (entry) return `This link names “${id}”, which could not be opened here.`;
  return `This link names “${id}”, which is not a node in the published graph.`;
}

function stopProgressiveExpansion() {
  state.expandCancelled = true;
  if (state.expandFrame) {
    window.cancelAnimationFrame(state.expandFrame);
    state.expandFrame = 0;
  }
  dom.btnCancelExpand.style.display = "none";
  dom.btnExpandAll.disabled = false;
  setText(dom.btnExpandAll, "Expand All Below");
  hideLoader(0);
}

function progressiveRender(frontierNodes, addNode, onComplete) {
  let index = 0;
  const BATCH = 200;

  function step() {
    let count = 0;
    while (index < frontierNodes.length && count < BATCH) {
      addNode(frontierNodes[index]);
      index += 1;
      count += 1;
    }

    updateStats(state.graph.getStats());

    if (index < frontierNodes.length) {
      state.expandFrame = window.requestAnimationFrame(step);
    } else if (onComplete) {
      onComplete();
    }
  }

  step();
}

function waitForExpansionDrain(onDone) {
  if (state.expandCancelled) {
    return;
  }

  updateStats(state.graph.getStats());
  if (state.graph.hasPendingExpansions()) {
    showLoader("Loading queued nodes…");
    state.expandFrame = window.requestAnimationFrame(() => waitForExpansionDrain(onDone));
    return;
  }

  onDone();
}

// "Expand to depth N" also limits the picture to that depth, or the zoom's
// own limit left most of what it loaded undrawn, then pulls back to hold it.
// Not remembered: only the depth buttons set the stored preference.
function showExpandedDepth(depth) {
  // Whole asked for everything; a limit would take most of it off screen.
  if (state.graph.getLens && state.graph.getLens() === "whole") {
    state.graph.frameWhole();
    return;
  }
  const button = document.querySelector(`.depth-btn[data-depth="${depth}"]`);
  document.querySelectorAll(".depth-btn").forEach((item) => item.classList.toggle("active", item === button));
  state.graph.setDepthFilter(depth);
  state.autoDepth = true;
  updateStats(state.graph.getStats());
  state.graph.frameSubtreeOf(state.graph.getRootNode());
}

// `scopeObj` confines the expansion to one node's subtree — what "Expand All
// Below" promises. Without it the frontier was every loaded node, and the
// button on the Department of the Interior opened all 5,402. The depth
// buttons pass no scope, because they are about the whole graph, and pass
// `showDepth` so the finished picture is limited and framed to it.
function expandProgressively(targetDepth, scopeObj = null, { showDepth = false, onDone = null } = {}) {
  state.expandCancelled = false;
  dom.btnExpandAll.disabled = true;
  setText(dom.btnExpandAll, "Expanding…");
  dom.btnCancelExpand.style.display = "block";

  const totalLevels = Math.min(
    Number.isFinite(targetDepth) ? targetDepth : state.graph.getMaxDataDepth(),
    state.graph.getConfig().MAX_DEPTH,
  );

  const tick = () => {
    if (state.expandCancelled) {
      hideLoader(0);
      return;
    }

    const frontier = state.graph.getFrontier(targetDepth, scopeObj);
    if (frontier.nodes.length === 0) {
      if (state.graph.hasPendingExpansions()) {
        showLoader("Loading queued nodes…");
        state.expandFrame = window.requestAnimationFrame(tick);
        return;
      }
      dom.btnCancelExpand.style.display = "none";
      dom.btnExpandAll.disabled = false;
      setText(dom.btnExpandAll, "Expand All Below");
      hideLoader();
      renderInfoPanel(state.graph.getSelectedNode());
      if (onDone) onDone();
      if (scopeObj) {
        // The whole expanded subtree, not the first generation alone: the
        // deeper shells were landing outside a frame fitted to the brood.
        state.graph.frameSubtreeOf(scopeObj);
      } else if (showDepth) {
        showExpandedDepth(targetDepth);
      } else if (state.graph.getLens && state.graph.getLens() === "whole") {
        state.graph.frameWhole();
      }
      return;
    }

    const nextCount = state.graph.estimateExpansionSize(frontier.nodes);
    const stats = state.graph.getStats();
    if (stats.visibleNodeCount + nextCount > stats.maxNodes) {
      state.graph.pruneDistantNodes();
    }

    const refreshedStats = state.graph.getStats();
    if (refreshedStats.visibleNodeCount + nextCount > refreshedStats.maxNodes) {
      showLoader(`Node cap reached at level ${frontier.depth + 1}`);
      dom.btnCancelExpand.style.display = "none";
      dom.btnExpandAll.disabled = false;
      setText(dom.btnExpandAll, "Expand All Below");
      hideLoader(900);
      renderInfoPanel(state.graph.getSelectedNode());
      return;
    }

    showLoader(`Loading level ${frontier.depth + 1} of ${totalLevels}…`);
    progressiveRender(frontier.nodes, (nodeObj) => {
      state.graph.expandNodesBatch([nodeObj], true);
    }, () => {
      waitForExpansionDrain(() => {
        renderInfoPanel(state.graph.getSelectedNode());
        state.expandFrame = window.requestAnimationFrame(tick);
      });
    });
  };

  showLoader("Starting expansion…");
  state.expandFrame = window.requestAnimationFrame(tick);
}

function bindControls() {
  if (dom.toggleUnverified) {
    dom.toggleUnverified.addEventListener("change", () => {
      state.graph.setShowUnverifiedNodes(dom.toggleUnverified.checked);
      updateStats(state.graph.getStats());
      writeStoredPrefs({ showUnverified: dom.toggleUnverified.checked });
    });
  }

  if (dom.toggleSuperseded) {
    dom.toggleSuperseded.addEventListener("change", () => {
      // An open results list may hold rows the toggle now hides.
      closeSearch();
      state.graph.setShowSupersededNodes(dom.toggleSuperseded.checked);
      updateStats(state.graph.getStats());
      // The open panel's sub-unit list and counts follow the box.
      const selected = state.graph.getSelectedNode();
      if (selected) {
        renderInfoPanel(selected);
      }
      writeStoredPrefs({ showSuperseded: dom.toggleSuperseded.checked });
    });
  }

  if (dom.toggleExactCosts) {
    dom.toggleExactCosts.addEventListener("change", () => {
      state.exactCostsOnly = !dom.toggleExactCosts.checked;
      if (typeof state.graph.setShowEstimateFigures === "function") {
        state.graph.setShowEstimateFigures(dom.toggleExactCosts.checked);
      }
      // Re-render the open panel so the figure changes with the switch.
      const selected = state.graph.getSelectedNode();
      if (selected) {
        renderInfoPanel(selected);
      }
      writeStoredPrefs({ showEstimates: dom.toggleExactCosts.checked });
    });
  }

  if (dom.toggleCandidates) {
    dom.toggleCandidates.addEventListener("change", () => {
    // An open results list may hold candidate rows the toggle now hides.
    closeSearch();
      state.graph.setShowCandidateNodes(dom.toggleCandidates.checked);
      updateStats(state.graph.getStats());
      writeStoredPrefs({ showCandidates: dom.toggleCandidates.checked });
    });
  }

  dom.btnTraceOrigin.addEventListener("click", () => {
    const selected = state.graph.getSelectedNode();
    if (!selected || selected.isCluster) {
      return;
    }

    const currentTrace = state.graph.getOriginTrace();
    const traceMatchesSelected =
      currentTrace.length > 0 && currentTrace[currentTrace.length - 1]?.data?.id === selected.data.id;

    if (traceMatchesSelected) {
      state.graph.clearOriginTrace();
      state.tracedNodeId = null;
    } else {
      const originPath = state.graph.traceOrigin(selected);
      state.graph.setOriginTrace(originPath);
      state.tracedNodeId = selected.data.id;
    }

    renderInfoPanel(selected);
    // The panel may be scrolled well down; show the list that was asked for.
    if (dom.originWrap.style.display !== "none") dom.originWrap.scrollIntoView({ block: "nearest" });
  });

  // On a phone the panel is the whole screen, so what a button did to the
  // picture was out of sight behind it. The selection is kept.
  const uncoverPicture = () => {
    if (isNarrowScreen()) closeInfoPanel();
  };

  dom.btnExpand.addEventListener("click", () => {
    const selected = state.graph.getSelectedNode();
    if (!selected) {
      return;
    }
    releaseAutoDepth();
    uncoverPicture();
    showLoader("Loading branch…");
    state.graph.expandNode(selected, true);
    const settle = () => {
      if (state.graph.hasPendingExpansions()) {
        window.requestAnimationFrame(settle);
        return;
      }
      hideLoader();
      renderInfoPanel(selected);
      // Pressing Expand is a request to SEE the children, so the camera is
      // allowed to pull back far enough to hold them -- which plain
      // selection is not. Without this the White House Office's 249
      // children were placed on a shell 374 units across and drawn as a fan
      // of edges leaving the frame on every side.
      state.graph.frameBroodOf(selected);
    };
    window.requestAnimationFrame(settle);
  });

  dom.btnExpandAll.addEventListener("click", () => {
    const selected = state.graph.getSelectedNode();
    if (!selected) {
      return;
    }
    // A cluster stands for its source node's hidden descendants; "below" it
    // means below that node.
    releaseAutoDepth();
    // The panel stays while the expansion runs: Cancel Expand is in it.
    expandProgressively(Infinity, selected.isCluster ? selected.sourceNode || null : selected, { onDone: uncoverPicture });
  });

  dom.btnCancelExpand.addEventListener("click", stopProgressiveExpansion);

  dom.btnFocus.addEventListener("click", () => {
    uncoverPicture();
    state.graph.focusSelectedNode();
  });

  dom.btnFlyMode.addEventListener("click", () => {
    const enabled = state.graph.setFlyMode(!state.graph.isFlyMode());
    setText(dom.btnFlyMode, enabled ? "Disable Fly Mode" : "Enable Fly Mode");
  });

  dom.btnCollapse.addEventListener("click", () => {
    const selected = state.graph.getSelectedNode();
    if (!selected) {
      return;
    }
    state.graph.collapseNode(selected);
    renderInfoPanel(selected);
  });

  document.querySelectorAll(".depth-btn").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelectorAll(".depth-btn").forEach((item) => item.classList.remove("active"));
      button.classList.add("active");
      const depth = button.dataset.depth === "all" ? Infinity : Number(button.dataset.depth);
      state.autoDepth = false;
      state.graph.setDepthFilter(depth);
      updateStats(state.graph.getStats());
      writeStoredPrefs({ depthFilter: button.dataset.depth });
    });
  });

  document.querySelectorAll(".depth-expand-btn").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelectorAll(".depth-expand-btn").forEach((item) => item.classList.remove("active"));
      button.classList.add("active");
      expandProgressively(Number(button.dataset.target), null, { showDepth: true });
    });
  });

  dom.searchInput.addEventListener("input", runSearch);
  bindSearchKeys();

  document.addEventListener("click", (event) => {
    if (!event.target.closest("#search-wrap")) {
      closeSearch();
    }
  });
}

function initUI() {
  ensureOriginUi();
  ensureVerificationUi();
  ensureVerificationToggles();
  ensureVerificationLegend();
  ensureLensLegend();
  bindControls();
  bindLensControls();
  safeUiCall("updateStats", updateStats, state.graph.getStats());
}

function safeInitUI() {
  try {
    initUI();
  } catch (error) {
    handleUiFailure(error);
  }
}

// Applies whatever a previous visit (or the URL someone shared) left behind.
// Runs after safeInitUI, since that is what creates the toggle checkboxes
// and binds the depth buttons in the first place — nothing here exists to
// restore state into until that has run. Setting a checkbox's `.checked`
// does not fire its own `change` handler, so each restored toggle calls the
// same graph method its handler would rather than relying on that event.
function restorePersistedState(requestedNodeId) {
  const prefs = readStoredPrefs();

  if (typeof prefs.showSuperseded === "boolean" && dom.toggleSuperseded) {
    dom.toggleSuperseded.checked = prefs.showSuperseded;
    state.graph.setShowSupersededNodes(prefs.showSuperseded);
  }
  if (typeof prefs.showUnverified === "boolean" && dom.toggleUnverified) {
    dom.toggleUnverified.checked = prefs.showUnverified;
    state.graph.setShowUnverifiedNodes(prefs.showUnverified);
  }
  if (typeof prefs.showEstimates === "boolean" && dom.toggleExactCosts) {
    dom.toggleExactCosts.checked = prefs.showEstimates;
    state.exactCostsOnly = !prefs.showEstimates;
    if (typeof state.graph.setShowEstimateFigures === "function") {
      state.graph.setShowEstimateFigures(prefs.showEstimates);
    }
  }
  if (typeof prefs.lens === "string" && prefs.lens !== "structure") {
    applyLens(prefs.lens, { persist: false });
  }
  if (typeof prefs.showCandidates === "boolean" && dom.toggleCandidates) {
    dom.toggleCandidates.checked = prefs.showCandidates;
    state.graph.setShowCandidateNodes(prefs.showCandidates);
  }
  if (prefs.depthFilter) {
    const button = document.querySelector(`.depth-btn[data-depth="${prefs.depthFilter}"]`);
    if (button && !button.disabled) {
      document.querySelectorAll(".depth-btn").forEach((item) => item.classList.remove("active"));
      button.classList.add("active");
      state.graph.setDepthFilter(prefs.depthFilter === "all" ? Infinity : Number(prefs.depthFilter));
    }
  }
  updateStats(state.graph.getStats());

  // Boot never writes the hash, so it still holds what the page was opened
  // with — or what the reader typed while it was loading.
  const target = getNodeIdFromHash() || requestedNodeId;
  state.booting = false;
  if (target && !revealAndSelect(target)) {
    showLinkNotice(`${describeUnopenedLink(target)} Showing the top of the tree instead.`);
    replaceNodeHash(null);
  }
}

function isSelected(id) {
  const selected = state.graph.getSelectedNode();
  return Boolean(selected && !selected.isCluster && selected.data?.id === id);
}

// Back, Forward, a hand-edited hash and a card picked in the Directory view
// are all requests for a node whose history entry already exists. None of
// them writes another; replaceState and pushState fire neither event, so the
// selection's own writes never loop back in.
function bindHashNavigation() {
  const followHash = () => {
    if (!state.graph) return;
    const hash = window.location.hash;
    let id = getNodeIdFromHash();
    if (!id) {
      // An empty hash is the entry before the first selection: the top of
      // the tree. Any other fragment is not this page's selection.
      if (hash && hash !== "#") return;
      id = state.graph.getRootNode()?.data?.id;
    }
    if (!id || isSelected(id)) return;
    if (!selectWithoutHistory(id)) {
      showLinkNotice(`${describeUnopenedLink(id)} The selection is unchanged.`);
      const selected = state.graph.getSelectedNode();
      replaceNodeHash(selected && !selected.isCluster ? selected.data?.id : null);
      return;
    }
    // As on first load, a narrow screen shows the picture for the root.
    if (!hash && isNarrowScreen()) closeInfoPanel();
  };
  window.addEventListener("popstate", followHash);
  window.addEventListener("hashchange", followHash);
  window.addEventListener("bureaucracy:select", (event) => {
    const id = event.detail?.id;
    if (!state.graph || !id || isSelected(id)) return;
    selectWithoutHistory(id);
  });
  // js/atlas.js says when the universe is on screen again.
  window.addEventListener("bureaucracy:universe", () => {
    if (!state.graph || !state.settleOnShow) return;
    state.settleOnShow = false;
    state.graph.settleSelection?.();
    updateStats(state.graph.getStats());
  });
}

// Without WebGL there is no universe to draw. The Directory needs none of it
// (js/atlas.js reads the graph itself), so show that rather than leave it
// behind the loading screen with a message about the connection.
function hasWebGL() {
  const probe = document.createElement("canvas");
  const context = probe.getContext("webgl2") || probe.getContext("webgl");
  context?.getExtension("WEBGL_lose_context")?.loseContext();
  return Boolean(context);
}

const NO_WEBGL_MESSAGE =
  "The 3D view needs WebGL, which this browser is not providing. The Directory below reads the same published graph, to six generations.";

function showDirectoryOnly() {
  dom.loading?.remove();
  document.querySelector('.view-switch[data-view="atlas"]')?.click();
  const universe = document.querySelector('.view-switch[data-view="universe"]');
  if (universe) {
    universe.disabled = true;
    universe.title = NO_WEBGL_MESSAGE;
  }
  const notice = document.createElement("p");
  notice.id = "webgl-notice";
  notice.setAttribute("role", "status");
  notice.textContent = NO_WEBGL_MESSAGE;
  document.getElementById("atlas")?.prepend(notice);
}

async function initGraphApp() {
  const requestedNodeId = getNodeIdFromHash();
  // The renderer's drawn-node set, for the regression check that a still
  // camera draws a still picture. Read-only, and nothing in the page uses it.
  window.__bureaucracy_drawn_node_ids__ = () => state.graph?.getDrawnNodeIds?.() || [];
  // The lens verdict the renderer drew a node from, so the smoke check can
  // compare the picture with the published field it claims to show.
  window.__bureaucracy_lens_verdict__ = (nodeId) => state.graph?.lensVerdictFor?.(nodeId) || null;
  // How many expansions are still queued, so a check can wait for the boot
  // expansion to finish before it measures what a button added.
  window.__bureaucracy_node_screen__ = (nodeId) => state.graph?.nodeScreenPosition?.(nodeId) || null;
  window.__bureaucracy_loaded_node_ids__ = () => state.graph?.getLoadedNodeIds?.() || [];
  window.__bureaucracy_camera__ = () => { const st = state.graph?.getStats?.() || {}; return { zoom: st.zoom, targetZoom: st.targetZoom, lodLabel: st.lodLabel, drawn: st.drawnNodeCount }; };
  window.__bureaucracy_pending_expansions__ = () => Number(state.graph?.getStats?.().pendingExpansions || 0);
  window.__bureaucracy_visibility_probe__ = () => state.graph?.getVisibilityProbe?.() || null;
  window.__bureaucracy_lineage_drawn__ = (nodeId) => state.graph?.lineageDrawnFor?.(nodeId) || [];
  window.__bureaucracy_label_probe__ = () => state.graph?.getLabelProbe?.() || null;
  // On a narrow screen the root's panel would cover the picture the page
  // opened to show; a link to a node still opens its panel.
  state.panelClosed = isNarrowScreen();
  safeUiCall("bindShellControls", bindShellControls);
  if (!hasWebGL()) {
    showDirectoryOnly();
    return;
  }
  state.graph = createGovernmentGraph({
    canvas: dom.canvas,
    onSelect: (nodeObj) => {
      cancelRevealLoop();
      if (!state.booting) {
        state.panelClosed = false;
        showLinkNotice("");
      }
      safeUiCall("renderInfoPanel", renderInfoPanel, nodeObj);
      // A cluster's id is a stand-in for "whatever the LOD collapsed right
      // now", not a fixed target — reloading later with the LOD in a
      // different state would not resolve it to the same thing, so only a
      // real node's selection is written into the shareable URL.
      if (!state.booting && !state.historyNavigation && !nodeObj?.isCluster && nodeObj?.data?.id) {
        pushNodeHash(nodeObj.data.id);
      }
    },
    onHover: (payload) => safeUiCall("updateTooltip", updateTooltip, payload),
    onCountsChange: (stats) => safeUiCall("updateStats", updateStats, stats),
  });

  const data = await loadMergedGraphData({
    baseUrl:
      window.GRAPH_DATA_SOURCES?.primary ||
      window.GRAPH_DATA_SOURCES?.base ||
      "./data/federal_gov_complete_1.json",
    fallbackBaseUrl: window.GRAPH_DATA_SOURCES?.base || "./data/federal_gov_complete_1.json",
    // null means "no overlay"; only an undefined key falls back to the default path.
    corporateUrl:
      window.GRAPH_DATA_SOURCES && "corporate" in window.GRAPH_DATA_SOURCES
        ? window.GRAPH_DATA_SOURCES.corporate
        : "./data_expansion/corporate_expansion.json",
    expandedNodesUrl:
      window.GRAPH_DATA_SOURCES && "expandedNodes" in window.GRAPH_DATA_SOURCES
        ? window.GRAPH_DATA_SOURCES.expandedNodes
        : "./output/expanded_nodes.json",
    expandedEdgesUrl:
      window.GRAPH_DATA_SOURCES && "expandedEdges" in window.GRAPH_DATA_SOURCES
        ? window.GRAPH_DATA_SOURCES.expandedEdges
        : "./output/expanded_edges.json",
    onStatus: (message) => setText(dom.loadStatus, message),
  });
  setGraphBudgetSummary(data && data.__budgetSummary);
  setGraphSharedDocuments(data && data.__sharedDocuments, data && data.__heldPayDocuments);
  setGraphSourceRegistry(data && data.__sourceRegistry);
  const summary = summariseGraph(data);
  const provenance = document.getElementById("data-provenance");
  if (provenance) {
    provenance.textContent =
      data && data.__loadSource === "fallback"
        ? "Pipeline graph unavailable — showing the uncited hierarchy, with no cost data at all"
        : describeProvenance(summary);
  }
  safeUiCall("bindReadingGuide", bindReadingGuide, summary);
  safeUiCall("bindChangeHistory", bindChangeHistory);
  safeUiCall("bindDownloads", bindDownloads);
  state.graph.loadData(data);
  state.searchIndex = prepareSearchIndex(state.graph.getSearchIndex());
  safeInitUI();
  safeUiCall("restorePersistedState", restorePersistedState, requestedNodeId);
  // loadData selected the root before initUI had built the verification and
  // origin blocks, so that first render left them empty.
  safeUiCall("renderInfoPanel", renderInfoPanel, state.graph.getSelectedNode());
  state.booting = false;
  safeUiCall("bindHashNavigation", bindHashNavigation);
  hideLoadingOverlay();
}

if (shouldBootUi) {
  initGraphApp().catch((error) => {
    console.error(error);
    showLoadFailure("Failed to load explorer data. Check your connection, then reload.");
  });
}
