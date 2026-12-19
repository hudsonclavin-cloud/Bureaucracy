// The directory view: the same published graph the 3D universe draws, laid
// out as six generations of cards. It makes no claim the info panel in
// ui.js does not make, and it words each claim the same way — the evidence
// line, the description label, the placement line, the cost and the pay
// block are each ported from the panel rather than paraphrased, because a
// second view that hedges less is a second site that claims more.
import { buildMoneyBar } from "./moneyBar.js?v=20261206a";

const MAX_GENERATION = 6;

const atlas = document.getElementById("atlas");
const columns = document.getElementById("atlas-columns");
const detail = document.getElementById("atlas-detail");
const search = document.getElementById("atlas-search");
const results = document.getElementById("atlas-search-results");
const title = document.getElementById("atlas-path-title");
const coverage = document.getElementById("atlas-coverage");
const supersededToggle = document.getElementById("atlas-show-superseded");

const state = {
  root: null,
  nodes: new Map(),
  parents: new Map(),
  depths: new Map(),
  path: [],
  maxGeneration: MAX_GENERATION,
  // The default view is the government as it stands: a unit the government
  // has replaced is kept in the data with everything it earned, and hidden
  // here until the reader asks for it — the rule the 3D view follows.
  showSuperseded: false,
  budgetSummary: null,
};

// OPM FedScope payroll of an organisation's civilian staff: this repository's
// sum of the table's printed row averages times counts. Never the cost.
function payrollText(node) {
  const block = node && node.payrollOfficial;
  if (!block || typeof block !== "object" || typeof block.totalAnnualPay !== "number") return "";
  const fmt = (n) => `$${Math.round(n).toLocaleString("en-US")}`;
  const range = Array.isArray(block.rowAverageRange) ? `; sub-agency averages ${fmt(block.rowAverageRange[0])}–${fmt(block.rowAverageRange[1])}` : "";
  return `${fmt(block.totalAnnualPay)} annualized adjusted basic pay for ${block.employees.toLocaleString("en-US")} civilian staff, average ${fmt(block.average)}${range} (OPM FedScope, ${block.period}). Civilians in an active pay status only, USPS and intelligence agencies excluded; the sum of OPM's printed row averages, not the cost.`;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>'"]/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;",
  })[character]);
}

function formatDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  // The record's own calendar day: a bare date is midnight UTC, which a US
  // time zone would otherwise print a day early.
  return date.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
}

function isHttpUrl(value) {
  try {
    const parsed = new URL(String(value));
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch (_error) {
    return false;
  }
}

function hostnameOf(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch (_error) {
    return String(url || "");
  }
}

function link(url, label) {
  if (!isHttpUrl(url)) return escapeHtml(label || url || "");
  return `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(label || hostnameOf(url))} ↗</a>`;
}

// Two stored URLs that differ only in their #anchor, a trailing slash or
// http/https are one document. The same function as js/ui.js and js/graph.js.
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

function sourceLink(group, node) {
  if (group.length === 1) return link(group[0]);
  const url = group.includes(node.placementUrl) ? node.placementUrl : documentKey(group[0]);
  return link(url, `${hostnameOf(url)} (one page, stored ${group.length} times)`);
}

function isPost(node) {
  return /position/i.test(String(node?.type || ""));
}

function isReceiptsLine(node) {
  return String(node?.synthetic || "") === "treasury_receipts";
}

function isSuperseded(node) {
  return String(node?.lifecycle || "") === "superseded";
}

function isVisible(node) {
  return state.showSuperseded || !isSuperseded(node);
}

function visibleChildren(node) {
  return (node?.children || []).filter(isVisible);
}

function walk(node, parent = null, depth = 0) {
  if (!node || typeof node !== "object") return;
  state.nodes.set(node.id, node);
  state.depths.set(node.id, depth);
  if (parent) state.parents.set(node.id, parent.id);
  for (const child of node.children || []) walk(child, node, depth + 1);
}

function pathTo(node) {
  const path = [];
  let current = node;
  while (current) {
    path.unshift(current);
    current = state.nodes.get(state.parents.get(current.id));
  }
  return path;
}

// ---------------------------------------------------------------------------
// Existence evidence. The same distinctions the panel draws: checked and
// confirmed (by which method, on which page), checked and failed (against
// which page or list), a page that could not be read (and why: a fact about
// the host, never about the unit), and never checked at all. Only the last
// is "no source recorded".
// ---------------------------------------------------------------------------

const METHOD_TEXT = {
  name_labelled_on_own_official_page: "Its own official page names it",
  name_labelled_on_parent_official_page: "Its parent's official page lists it",
  name_labelled_on_its_organisations_official_page: "Its organisation's own official page names it",
  listed_in_federal_register_agency_directory: "The Federal Register's agency directory lists it",
  listed_in_opm_current_plum_export: "OPM's current Plum Book export lists a post of this title",
  listed_in_us_government_manual: "The United States Government Manual carries an entry for it",
  listed_in_senate_committee_list: "The Senate's official committee list carries it",
  listed_in_house_clerk_committee_list: "The House Clerk's official committee list carries it",
  listed_in_its_organisations_us_government_manual_entry: "The United States Government Manual lists it in its organisation's entry",
  // The panel prints this one from the listing block rather than the method
  // map; the claim is the same, and it is the previous administration's
  // archive, which says nothing about who holds the post now.
  listed_in_opm_plum_archive: "OPM's PLUM archive, the previous administration's reported positions, lists a post of this title under its organisation",
  // A top-level Manual entry whose subject IS the office, rather than an
  // agency's entry listing one of its officers.
  listed_as_its_own_entry_in_us_government_manual: "The United States Government Manual carries an entry for the office itself",
  signed_a_federal_register_document: "An official signing a published Federal Register document stated this title",
};

const SOURCE_TEXT = {
  federal_register_agency_directory: "the Federal Register's agency directory",
  senate_committee_list: "the Senate's official committee list",
  house_clerk_committee_list: "the House Clerk's official committee list",
  us_government_manual: "the United States Government Manual",
};

function unreadText(unread) {
  const when = formatDate(unread.checkedAt);
  const on = when ? ` on ${when}` : "";
  const host = unread.host || hostnameOf(unread.url) || "its queued page";
  const UNREAD_TEXT = {
    host_refuses_crawler: `Not verified: ${host} refuses this crawler${on} (401/403 to the project's User-Agent), so the page queued for it could not be read — a fact about the host, not about the unit`,
    robots_unreachable: `Not verified: ${host}'s robots.txt could not be reached${on}; the crawl standard treats that as a complete disallow, so the page was not read`,
    page_not_found: `Not verified: the page queued for it (${host}) answered 404${on}; it has moved or gone, and no other page has been proposed`,
    page_below_readable_floor: `Not verified: the page queued for it (${host}) served under 400 characters of readable text${on} — a script shell — so nothing could be read`,
    site_failing: `Not verified: ${host} answered a server error${on}; refused until the site recovers`,
    network_error: `Not verified: ${host} could not be reached${on} (network error); the page was not read`,
    other: `Not verified: the page queued for it (${host}) could not be read${on}`,
  };
  return UNREAD_TEXT[String(unread.kind || "")] || UNREAD_TEXT.other;
}

// No page was ever queued for the unit, and the record says why: the panel's
// own vocabulary (ui.js NO_DOCUMENT_TEXT), a fact about what this project can
// read and never a finding about the unit.
function noDocumentText(b) {
  const when = formatDate(b.recordedAt);
  const on = when ? ` on ${when}` : "";
  const host = (b.probe && hostnameOf(b.probe.url)) || "the host";
  const TEXT = {
    curated_count_label: `Not verified: the name "${b.name}" is this graph's own count label, not a unit's name — no official page can carry it as a heading or link, so none was fetched`,
    name_too_generic: `Not verified: the name "${b.name}" is one common word, which a page may use without naming this unit, so no page is checked for it`,
    editorial_grouping: `Not verified: this is the graph's own grouping; the nomination pass${on} found no official page that names a unit of this name`,
    covered_by_parent: `Not verified: it has no page of its own; the nomination pass${on} found its parent's page the right place to look, and that page does not label it`,
    no_public_page_known: `Not verified: the nomination pass${on} could name no official page for it`,
    not_on_a_gov_host: `Not verified: its site is not on a .gov or .mil host, which this verifier does not read (recorded${on})`,
    // Only a "refused" probe is about the host it names. A "fetch_failed" row can
    // carry the fallback page the verifier did read, so no host is named for it.
    host_refuses_crawler: b.probe && b.probe.verdict === "refused"
      ? `Not verified: ${host} refuses this crawler (probed${on}), so no page on it can be read — a fact about the host, not about the unit`
      : `Not verified: the nomination pass${on} recorded that a page for it could not be fetched — a fact about what this crawler can read, not about the unit`,
    page_read_does_not_name_it: `Not verified: ${host} was read${on} and does not carry this graph's name for the unit as a heading or link — a question about the name, not about whether the unit exists`,
  };
  const note = b.note ? ` — the ledger's note: “${b.note}”` : "";
  return `${TEXT[String(b.kind || "")] || `Not verified: no official page could be named for it${on}`}${note}`;
}

// The card's few words, by what was recorded: the 3D badge's table
// (js/graph.js). Several kinds name a page that was read or refused.
const NO_DOCUMENT_BADGES = {
  curated_count_label: "name is a count label",
  name_too_generic: "name too generic to check",
  editorial_grouping: "graph's own grouping, no page",
  covered_by_parent: "parent's page does not name it",
  no_public_page_known: "no page could be named",
  not_on_a_gov_host: "site not on .gov or .mil",
  page_read_does_not_name_it: "page read, name not found",
};

function noDocumentShort(block) {
  const kind = String(block?.kind || "");
  if (kind === "host_refuses_crawler") {
    return block.probe && block.probe.verdict === "refused" ? "host refuses the crawler" : "page could not be fetched";
  }
  return NO_DOCUMENT_BADGES[kind] || "not confirmed, reason recorded";
}

// The panel's rule, not keyed on verificationStatus: that string is stamped
// "unverified" on every node the normaliser touches, so it is a default, not
// a finding. Zero sources and no timestamp means nothing was checked.
function isNeverChecked(node) {
  const sourceCount = Number(node.sourceCount || (Array.isArray(node.sourceUrls) ? node.sourceUrls.length : 0));
  return sourceCount === 0 && !node.lastVerified;
}

// Which of the node's URLs is the cost's, not the existence claim's. The
// FiscalData URL is stamped by the Treasury stage beside the measured cost;
// it says the statement names the unit's outlays, not that the unit exists
// as drawn, and the two rows below keep them apart.
function isCostSourceUrl(url) {
  return /fiscaldata\.treasury\.gov/i.test(String(url || ""));
}

function describeEvidence(node) {
  const checkedOn = formatDate(node.lastVerified);
  const failureSource = node.verificationFailureSource;
  const status = String(node.verificationStatus || "unverified").toLowerCase();
  if (node.verificationFailure === "not_in_official_list" && failureSource && typeof failureSource === "object") {
    return {
      status: "failed",
      short: "checked · not in the official list",
      text: `Checked${checkedOn ? ` ${checkedOn}` : ""} against ${SOURCE_TEXT[failureSource.source] || "an official list"}: it carries no unit of this name under "${failureSource.listedUnder}"`,
    };
  }
  if (node.verificationFailure === "not_found") {
    const failedOn = failureSource && typeof failureSource === "object" ? hostnameOf(failureSource.url) : "";
    const where = failedOn ? ` (${failedOn})` : "";
    return {
      status: "failed",
      short: "checked · page does not name it",
      text: checkedOn
        ? `Checked ${checkedOn}: its official page${where} does not name it as a heading or link`
        : `Its official page${where} does not name it as a heading or link`,
    };
  }
  const unread = node.verificationUnread;
  if (!node.verificationMethod && unread && typeof unread === "object") {
    return { status: "unread", short: "page could not be read", text: unreadText(unread) };
  }
  const noDocument = node.verificationNoDocument;
  if (!node.verificationMethod && noDocument && typeof noDocument === "object") {
    return { status: "nodocument", short: noDocumentShort(noDocument), text: noDocumentText(noDocument) };
  }
  if (isNeverChecked(node)) {
    const headcount = node.employeesOfficial !== undefined && node.employeesOfficial !== null;
    return {
      status: "none",
      short: "no source recorded",
      text: headcount
        ? "No source recorded for its existence. This entry comes from the hand-compiled base graph; OPM's employment table names a unit of this name — evidence about its staffing, not about whether it exists as drawn."
        : "No source recorded. This entry comes from the hand-compiled base graph, and no source URL has been attached to it yet.",
    };
  }
  let text = "Not yet verified";
  const how = METHOD_TEXT[String(node.verificationMethod || "")];
  if (how) {
    const where = node.verificationMatchedIn === "navigation" ? " (in the site-wide navigation)" : "";
    const folded =
      node.verificationMatchRule === "committee_scaffolding_folded" && node.verificationMatchedText
        ? ` as "${node.verificationMatchedText}" (the graph's "Committee on" / "Subcommittee on" prefix set aside)`
        : "";
    const quoted =
      !folded && String(node.verificationMethod || "") === "name_labelled_on_its_organisations_official_page" && node.verificationMatchedText
        ? ` as "${node.verificationMatchedText}"`
        : "";
    text = `${how}${where}${folded}${quoted}${checkedOn ? ` · checked ${checkedOn}` : ""}`;
  } else if (checkedOn) {
    text = `Last checked: ${checkedOn}`;
  }
  const listing = node.directoryListing;
  const listingIsTheMethod = listing && typeof listing === "object" && /^listed_in_/.test(String(node.verificationMethod || ""));
  if (listing && typeof listing === "object" && !listingIsTheMethod) {
    text += ` · also listed in ${SOURCE_TEXT[listing.source] || "an official directory"} as "${listing.listedName}"${listing.parentListedName ? ` under "${listing.parentListedName}"` : ""}`;
  } else if (listing && typeof listing === "object") {
    text += ` as "${listing.listedName}"${listing.parentListedName ? ` under "${listing.parentListedName}"` : ""}`;
  }
  const govman = node.govmanListing;
  if (govman && typeof govman === "object") {
    const already = /government_manual/.test(String(node.verificationMethod || ""));
    const quoted = govman.listedTitle ? ` as "${govman.listedTitle}"` : "";
    const under = govman.listedUnder ? ` under "${govman.listedUnder}"` : "";
    text += already ? `${quoted}${under}` : ` · also listed in the United States Government Manual${quoted}${under}`;
    if (govman.edition) text += ` (${govman.edition} edition)`;
    if (govman.tableFooter) text += ` — the Manual says of that table: "${govman.tableFooter}"`;
  }
  const entry = node.govmanEntry;
  if (entry && typeof entry === "object") {
    const alreadyEntry = String(node.verificationMethod || "") === "listed_in_us_government_manual";
    const asName = entry.listedName ? ` as "${entry.listedName}"` : "";
    const filed = entry.parentListedName ? `, filed under "${entry.parentListedName}"` : ", as a top-level entry";
    const edition = entry.edition ? ` (${entry.edition} edition)` : "";
    text += alreadyEntry ? `${asName}${filed}${edition}` : ` · the United States Government Manual also carries an entry for it${asName}${filed}${edition}`;
  }
  // The Manual's top-level entry FOR an office (the President, the Vice
  // President): not an agency's entry listing an officer, and never a
  // placement. Same block as the panel's.
  const office = node.govmanOfficeEntry;
  if (office && typeof office === "object") {
    const alreadyOffice = String(node.verificationMethod || "") === "listed_as_its_own_entry_in_us_government_manual";
    const heading = office.listedName ? ` headed "${office.listedName}"` : "";
    const printedAs =
      office.matchedName && office.matchedName !== office.listedName
        ? `, which prints the office as "${office.matchedName}"`
        : "";
    const officeEdition = office.edition ? ` (${office.edition} edition)` : "";
    text += alreadyOffice
      ? `${heading}${printedAs}${officeEdition}`
      : ` · the United States Government Manual also carries a top-level entry for the office${heading}${printedAs}${officeEdition}`;
  }
  // A claim reached through the reviewed alternative-names table, said as
  // the weaker claim it is: both names quoted, the basis printed, and the
  // grading cap stated where nothing else names the unit. The same block as
  // the panel's.
  const aliasMatch = node.verificationAliasMatch;
  if (aliasMatch && typeof aliasMatch === "object" && aliasMatch.alias) {
    text +=
      aliasMatch.scope === "organisation"
        ? ` · the source files it under its organisation by a different recorded name, "${aliasMatch.alias}", which is not what this graph calls that unit`
        : ` · the source names it "${aliasMatch.alias}", not "${node.name || ""}", and that alternative is a reviewed entry in this project's own table`;
    if (aliasMatch.basis) text += ` — the reviewed basis for treating the two as one unit: ${aliasMatch.basis}`;
    if (aliasMatch.gradedAtMost === "partial") {
      text += " · nothing else names this unit, so the check is graded no higher than partial";
    }
  }
  // The same signature sentence the panel prints: the document, its date,
  // and that the office was filled when it was signed. The signer's name is
  // never read, so this can never be a statement about who holds it now.
  const signature = node.federalRegisterSignature;
  if (signature && typeof signature === "object") {
    const already = String(node.verificationMethod || "") === "signed_a_federal_register_document";
    const quoted = signature.listedTitle ? ` as "${signature.listedTitle}"` : "";
    const kind = String(signature.documentType || "document").toLowerCase();
    const signed = formatDate(signature.signingDate);
    const published = formatDate(signature.publicationDate);
    const when = signed ? `, signed ${signed}` : published ? `, published ${published}` : "";
    const doc = `${kind} ${signature.documentNumber}${when}`;
    text += already
      ? `${quoted} on ${doc}`
      : ` · an official signing Federal Register ${doc} stated this title${quoted}`;
    if (signature.occurrences > 1) text += ` (${signature.occurrences} of the documents read carry it)`;
    text += signed
      ? ` — the office was filled on that day`
      : ` — the office was filled when that document was signed, on or before the day it was published`;
    text += `; the signer's name is not read, and this says nothing about who holds it now`;
  }
  const readNotNamed = node.pageReadNotNamed;
  if (readNotNamed && typeof readNotNamed === "object" && readNotNamed.url) {
    const on = formatDate(readNotNamed.checkedAt);
    text += ` · its own page (${hostnameOf(readNotNamed.url)}) was read${on ? ` ${on}` : ""} and does not name it`;
  }
  const short = status === "verified" ? "verified" : status === "partial" ? "partial" : "unverified";
  return { status: short, short, text };
}

// ---------------------------------------------------------------------------
// Placement: evidence for the edge above the node, which is a different
// claim from the node existing. The tree path is shown as "Filed under" —
// what this graph says — and the placement line says what, if anything,
// supports it. Ported from the panel's renderPlacementLine.
// ---------------------------------------------------------------------------

function describePlacement(node) {
  const checked = formatDate(node.placementVerifiedAt);
  if (isReceiptsLine(node)) {
    return "A Treasury accounting line, placed beneath the unit whose published total it reconciles; not an organisation and not checked against any page";
  }
  const directoryName = (source) =>
    String(source || "") === "us_government_manual" ? "The United States Government Manual" : "The Federal Register's agency directory";
  const extras = [];
  const ancestorListing = node.placementDirectoryAncestor;
  if (ancestorListing && typeof ancestorListing === "object") {
    extras.push(`${directoryName(ancestorListing.source)} files it under "${ancestorListing.listedUnder}", an ancestor here; the grouping between is curated, and the directory says nothing about it`);
  }
  const disagreement = node.placementDirectoryDisagreement;
  if (disagreement && typeof disagreement === "object") {
    extras.push(`${directoryName(disagreement.source)} files it under "${disagreement.listedUnder}", not under its parent here — the two sources disagree, and neither is resolved`);
  }
  const directoryPlacement = {
    listed_under_parent_in_federal_register_agency_directory: "the Federal Register's agency directory files it under its parent here",
    listed_under_parent_in_us_government_manual: "the United States Government Manual files it under its parent here",
    listed_under_committee_in_senate_committee_list: "the Senate's official committee list carries it under its committee here",
    listed_under_committee_in_house_clerk_committee_list: "the House Clerk's official committee list carries it under its committee here",
    listed_under_organization_in_opm_plum_archive: "OPM's PLUM archive, the previous administration's reported positions, files a post of this title under its organisation here",
    listed_under_organization_in_opm_current_plum_export: "OPM's current PLUM export files a post of this title under its organisation here",
  }[String(node.placementMethod || "")];
  // The page(s) a negative rests on, where the record names them; the panel's
  // own sentence, so the two views cannot say different things.
  const pagesRead = () => {
    const pages = Array.isArray(node.placementUrlsRead) ? node.placementUrlsRead.filter((url) => isHttpUrl(url)) : [];
    if (!pages.length) return "";
    const links = pages.map((url) => {
      let shown = hostnameOf(url);
      try {
        const urlPath = new URL(url).pathname.replace(/\/$/, "");
        if (urlPath) shown += urlPath.length > 36 ? `${urlPath.slice(0, 34)}…` : urlPath;
      } catch (_error) {
        /* hostname alone */
      }
      return link(url, shown);
    });
    return ` · page${pages.length === 1 ? "" : "s"} read: ${links.join(", ")}`;
  };
  // Why a parent has no page to read this link against, said only as far as the
  // parent's own record goes (the panel's uncheckableParentKind).
  const parentNode = typeof state !== "undefined" && state.nodes ? state.nodes.get(state.parents.get(node.id)) : null;
  const noDocument = parentNode && parentNode.verificationNoDocument;
  const parentKind = noDocument && typeof noDocument === "object" ? String(noDocument.kind || "") : "";
  const uncheckableText = {
    editorial_grouping: "Could not be checked — its parent is a grouping this graph draws, not a body a document lists, so no document is expected to state this link",
    curated_count_label: "Could not be checked — its parent is a label this graph writes with a count in it, not a body a document lists, so no page was read for this link",
    not_on_a_gov_host: "Could not be checked — its parent's page is not on a government host, so none was read for this link",
  }[parentKind] || "Could not be checked — its parent has no official page on record to read this link against";
  const replaced = String(node.lifecycle || "") === "superseded";
  let main;
  if (String(node.type || "") === "Treasury accounting line") {
    main = escapeHtml("A Treasury accounting line, not an organisation — a parent's page listing it or not listing it says nothing about where it sits");
  } else if (node.placementVerified === true && directoryPlacement) {
    main = `${escapeHtml(directoryPlacement.charAt(0).toUpperCase() + directoryPlacement.slice(1))}${node.placementMatchedText ? escapeHtml(`, as "${node.placementMatchedText}"`) : ""}${isHttpUrl(node.placementUrl) ? ` on ${link(node.placementUrl)}` : ""}${checked ? escapeHtml(` · list fetched ${checked}`) : ""}`;
  } else if (node.placementVerified === true) {
    const sameRead = Array.isArray(node.sourceUrls) && node.sourceUrls.includes(node.placementUrl) && node.lastVerified === node.placementVerifiedAt;
    const foldedNote = node.placementMatchRule === "committee_scaffolding_folded" ? ` (the graph's "Committee on" / "Subcommittee on" prefix set aside)` : "";
    const label = node.placementMatchedText ? ` as "${node.placementMatchedText}"${foldedNote}` : "";
    const where = node.placementMatchedIn === "navigation" ? " in its site-wide navigation" : "";
    main = `${escapeHtml(sameRead ? `The same page its existence check read lists it${where}${label}` : `Its parent's official page lists it${where}${label}`)} on ${isHttpUrl(node.placementUrl) ? link(node.placementUrl) : "an official page"}${checked ? escapeHtml(` · checked ${checked}`) : ""}`;
  } else if (replaced) {
    main = `${escapeHtml(`This unit is recorded as replaced${node.supersededOn ? ` as of ${node.supersededOn}` : ""}; where it sat is kept as part of the record of what the government used to be, and nothing here says the link holds now`)}${node.placementVerified === false ? pagesRead() : ""}`;
  } else if (node.placementVerified === false) {
    main = `${escapeHtml(`Its parent's official page was read${checked ? ` ${checked}` : ""} and does not list it as a heading or link — no claim either way`)}${pagesRead()}`;
  } else if (isPost(node) && node.verificationMethod === "name_labelled_on_its_organisations_official_page") {
    main = escapeHtml("Not claimed separately — the page that names a post is its organisation's own, and that one reading is recorded as evidence the post exists, not a second time as evidence of where it sits");
  } else if (isPost(node) && node.verificationMethod) {
    main = escapeHtml("Not claimed — the document that names it is read as evidence the post exists, not as evidence of where it sits");
  } else if (isPost(node)) {
    main = escapeHtml("No evidence recorded for where this post sits in the hierarchy");
  } else if (node.placementCheckable === false) {
    main = escapeHtml(uncheckableText);
  } else {
    main = escapeHtml("No evidence recorded for where this sits in the hierarchy");
  }
  return [main, ...extras.map(escapeHtml)].join("<br>");
}

// ---------------------------------------------------------------------------
// Descriptions. Every one of the base graph's descriptions reads as fact and
// carries no citation, so the label says what it is; the generated ones say
// which document they were generated from. Same strings as the panel.
// ---------------------------------------------------------------------------

const DESCRIPTION_SOURCE_TEXT = {
  generated_from_the_monthly_treasury_statement: "generated from the Monthly Treasury Statement, which names this unit — it records why the node exists, not what the unit does",
  generated_from_its_official_page: "generated from the official page that names this unit — it records why the node exists, not what the unit does",
  generated_from_the_treasury_combined_statement: "generated from the Treasury's Combined Statement, which prints this account — it records why the node exists, not what the unit does",
  generated_from_an_official_list: "generated from an official list that names this unit — it records why the node exists, not what the unit does",
  generated_from_treasury_lines: "generated from the Monthly Treasury Statement lines it names",
  generated_from_the_us_government_manual: "generated from the United States Government Manual, the government's own handbook, which names this unit — it records why the node exists, not what the unit does",
  generated_from_whitehouse_staff_report: "generated from the White House Office's own annual report to Congress — the title and rate are the report's, the duties are not described",
};

function describeDescription(node) {
  if (!node.desc) return { text: "No description has been recorded for this entity.", label: "" };
  const label = DESCRIPTION_SOURCE_TEXT[String(node.descriptionSource || "")] || "uncited prose from the base graph — not checked against any source";
  return { text: String(node.desc), label: `Description: ${label}` };
}

// ---------------------------------------------------------------------------
// Cost. Measured means the Treasury names the node — cost_status official
// or root_total with the cost verified — and only that is printed as a
// figure. An apportioned share is never shown here: it is a number nobody
// measured, and the panel withholds it until asked. A post has no budget
// to divide and says so in the panel's words.
// ---------------------------------------------------------------------------

// An organisation left with only an estimate says which held money documents
// were checked for its name (cost_no_document.py; ui.js describeCostNoDocument
// is the panel's copy). The document list is shared across nodes in the viewer
// copy and resolved off the root.
function costNoDocumentText(node) {
  const block = node && node.costNoDocument;
  if (!block || typeof block !== "object") return "";
  const shared = state.root && state.root.__sharedDocuments && block.documentsRef
    ? state.root.__sharedDocuments[block.documentsRef] : null;
  const docs = Array.isArray(block.documents) ? block.documents : (Array.isArray(shared) ? shared : []);
  const named = docs.map((d) => `${d.document}${d.version ? ` (${d.version})` : ""}`).join("; ");
  const checked = docs.length ? ` The ${docs.length} documents checked for a row carrying this unit's name: ${named}.` : "";
  if (String(block.kind) === "named_in_a_held_document_without_a_licensed_figure" && Array.isArray(block.namedIn) && block.namedIn.length) {
    const where = block.namedIn.map((h) => `"${h.printed}" in ${String(h.document).replace(/_/g, " ")}`).join("; ");
    return ` A held document does print this unit's name — ${where} — under a heading no reviewed rule has yet turned into a figure for this unit, so no sourced figure is shown.${checked}`;
  }
  return ` No document this project holds prints a figure for this unit: none of them carries a row, account, bureau or entity of this name.${checked}`;
}

const ESTIMATE_WITHHELD_NOTE =
  "No record names this node's own cost. The figure this graph could otherwise show is its share of an ancestor's measured total, " +
  "divided among siblings by budget, headcount or subtree size — a number nobody measured, so it is not shown here. " +
  "The 3D universe can show it on request, labelled as the estimate it is.";

const POST_NOTE =
  "This is a post, not a unit of government. No federal financial system reports spending for an individual post, and a share of the " +
  "organisation's budget above it would not be a cost this post incurred — so no figure is shown. Where an official document states " +
  "what the post is paid, that rate appears below instead, and a salary is not the same thing as a budget.";

function toFiniteAmount(value) {
  if (value === null || value === undefined || value === "") return null;
  const amount = Number(value);
  return Number.isFinite(amount) ? amount : null;
}

function formatExactMoney(amount) {
  const whole = Math.round(Math.abs(amount)).toLocaleString("en-US");
  return `${amount < 0 ? "−" : ""}$${whole}`;
}

function isMeasured(node) {
  const status = String(node.cost_status || "").toLowerCase();
  return (status === "official" || status === "root_total") && String(node.costVerificationStatus || "").toLowerCase() === "verified";
}

function costPeriodLabel(node) {
  const summary = state.budgetSummary;
  const asOf = node.budget_as_of;
  return String(summary?.label || "").trim() || (asOf ? `As of ${String(asOf).trim()}` : "");
}

// The lines beneath a header-sum unit, as one sentence for the directory's
// cost note: " Lines: Medical Services ($81,819,094,954); …" or "".
function headerSumLinesText(node) {
  const lines = Array.isArray(node.treasury_component_rows) ? node.treasury_component_rows : [];
  if (!lines.length) return "";
  const parts = lines.map((component) => {
    const amount = toFiniteAmount(component.amount);
    return `${String(component.name || "unnamed line")} (${amount === null ? "amount not stated" : formatExactMoney(amount)})`;
  });
  return ` Lines: ${parts.join("; ")}.`;
}

// How a measured unit's total adds up, as one sentence for the directory
// (treasury_sums.py; ui.js buildTreasurySumLines is the panel's copy).
// The directory's one-line copy of the panel's freshness block, for the
// sources behind a measured figure: status as of the reader's date, from the
// root's __sourceRegistry (freshness.py).
function freshnessText(node) {
  const registry = state.root && state.root.__sourceRegistry;
  if (!registry || !Array.isArray(registry.sources)) return "";
  const today = new Date().toISOString().slice(0, 10);
  const uses = (spec) => {
    if (typeof spec === "string") return Boolean(node[spec] && typeof node[spec] === "object");
    if (!spec || typeof spec !== "object") return false;
    if (Array.isArray(spec.costStatus)) return spec.costStatus.includes(String(node.cost_status || ""));
    const matches = (block, where) => (Array.isArray(where) ? where : []).every(([path, wanted]) => {
      const actual = String(path).split(".").reduce((c, p) => (c && typeof c === "object" ? c[p] : undefined), block);
      return wanted && typeof wanted === "object" && "prefix" in wanted
        ? String(actual == null ? "" : actual).startsWith(String(wanted.prefix))
        : String(actual == null ? "" : actual) === String(wanted);
    });
    if (spec.nodeWhere) return matches(node, spec.nodeWhere);
    return Boolean(spec.field && node[spec.field] && typeof node[spec.field] === "object" && matches(node[spec.field], spec.where));
  };
  const parts = [];
  for (const entry of registry.sources) {
    if (!(entry.graphFields || []).some(uses)) continue;
    const kind = String((entry.cadence || {}).kind || "");
    const copyDate = (entry.copy || {}).date;
    const expected = entry.expected || {};
    if (kind === "closed_record") parts.push(`${entry.label} is a closed record`);
    else if (kind === "on_republication") parts.push(`${entry.label} read ${copyDate}${expected.recheckDue && today > expected.recheckDue ? ", a re-check due since " + expected.recheckDue : ""}`);
    else if (!expected.expectedBy) parts.push(`${entry.label}: copy date not read`);
    else if (today <= expected.expectedBy) parts.push(`${entry.label} dated ${copyDate}, current`);
    else if (today <= expected.overdueAfter) parts.push(`${entry.label} dated ${copyDate}; a newer edition was expected by ${expected.expectedBy}`);
    else parts.push(`OVERDUE: ${entry.label} dated ${copyDate}; the next edition was expected by ${expected.expectedBy}`);
  }
  return parts.length ? ` Source freshness as of ${today}: ${parts.join("; ")}.` : "";
}

function treasurySumText(node) {
  const block = node && node.treasury_sum;
  if (!block || typeof block !== "object" || !Array.isArray(block.parts) || !block.parts.length) return "";
  const estimated = Array.isArray(block.estimatedChildren) ? block.estimatedChildren : [];
  const noNode = toFiniteAmount(block.toNoNode) || 0;
  const elsewhere = toFiniteAmount(block.appliedElsewhere) || 0;
  const notAttributed = toFiniteAmount(block.notAttributed) || 0;
  let text = ` How the total adds up (Table 5, statement of ${block.statementDate}): ${block.parts.length} parts; children account for ${formatExactMoney(toFiniteAmount(block.landedOnChildren) || 0)}`;
  if (noNode !== 0) text += `; ${formatExactMoney(noNode)} reaches no node here${estimated.length ? ` and is divided among ${estimated.length} estimated children (${estimated.map((c) => c.name).join("; ")}) by weight, an apportionment the default view withholds` : ", the unit's own lines not subdivided further in this graph"}`;
  if (elsewhere !== 0) text += `; ${formatExactMoney(elsewhere)} is measured under a unit drawn elsewhere`;
  text += Math.abs(notAttributed) > 0.005 ? `; not attributed: ${formatExactMoney(notAttributed)}.` : "; the parts sum to the total exactly.";
  return text;
}

function describeCost(node) {
  const status = String(node.cost_status || "").toLowerCase();
  const validation = String(node.cost_validation || "").toLowerCase();
  const amount = toFiniteAmount(node.resolved_total_amount);
  if (isMeasured(node) && amount !== null) {
    const sourceUrl = (node.sourceUrls || []).find(isCostSourceUrl) || (status === "root_total" ? state.budgetSummary?.source_url : null);
    let label = "Measured";
    let note = status === "root_total"
      ? "U.S. Treasury outlays, from the Monthly Treasury Statement."
      : "U.S. Treasury outlays reported for this unit in the Monthly Treasury Statement (Table 5).";
    // A unit the statement prints lines beneath and totals nowhere: the
    // pipeline's own sentence, verbatim, and the lines it adds up, so the
    // directory never calls the figure a line the Treasury prints.
    const headerSum = node.treasury_header_sum === true && String(node.treasury_header_sum_note || "").trim()
      ? ` ${String(node.treasury_header_sum_note).trim()}${headerSumLinesText(node)}`
      : "";
    // A printed line that is also one of another node's header-sum lines
    // (COPS's, inside the Office of Justice Programs' sum): the pipeline's
    // own sentence, verbatim, saying the money is already in that figure and
    // is kept out of the parent's arithmetic. Stamp and sentence together.
    const counted = String(node.treasury_counted_in_header_sum || "").trim() && String(node.treasury_counted_in_header_sum_note || "").trim()
      ? ` ${String(node.treasury_counted_in_header_sum_note).trim()}`
      : "";
    if (isReceiptsLine(node)) {
      label = "Measured (Treasury accounting line)";
      note = "Not an organisation. The receipts and transfers the Treasury nets inside the published total above, carried here as the statement prints them so the units above sum to that figure to the cent.";
    } else if (amount < 0) {
      note = `Net outlays below zero for the period: the Monthly Treasury Statement (Table 5) reports more receipts than spending for this unit.${headerSum}${
        node.treasury_external_section ? ` The Treasury files this line under its "${node.treasury_section}" section, so it is measured but not part of its parent's total here.` : ""
      }`;
    } else if (node.treasury_external_section) {
      if (headerSum) note = `U.S. Treasury outlays, from the Monthly Treasury Statement (Table 5).${headerSum}`;
      note += ` The Treasury files this line under its "${node.treasury_section}" section, so it is measured but not part of its parent's total here.`;
    } else if (headerSum) {
      note = `U.S. Treasury outlays, from the Monthly Treasury Statement (Table 5).${headerSum}`;
    }
    if (counted && !isReceiptsLine(node)) note += counted;
    note += treasurySumText(node);
    note += freshnessText(node);
    return { amount: formatExactMoney(amount), label, note, period: costPeriodLabel(node), sourceUrl };
  }
  if (validation === "post_is_not_a_budget_unit" && employerOf(node)) {
    return {
      amount: null,
      label: "Not on a federal pay schedule",
      note: "This is a post, not a unit of government, so no budget figure is shown for it. No federal pay document prices it either; the pay row below says why.",
      period: "",
      sourceUrl: null,
    };
  }
  if (validation === "post_is_not_a_budget_unit") {
    return { amount: null, label: "Not available", note: POST_NOTE, period: "", sourceUrl: null };
  }
  // An organisation with no measured cost that carries a sourced figure of
  // another kind is headed by it, in the panel's declared order and under its
  // own term, never "Cost" (since 2026-10-07). The estimate behind it, where
  // there is one, stays withheld and the note still says so.
  const sourced = describeSourcedFigure(node);
  if (sourced) {
    const withheld = status === "allocated" || status === "scaled_official"
      ? ` ${ESTIMATE_WITHHELD_NOTE}`
      : validation === "treasury_pool_negative"
        ? " The unit above it publishes the Treasury's net figure and its measured lines already reach or exceed it, so no estimate is apportioned to this unit."
        : "";
    return { ...sourced, note: `${sourced.note}${withheld}`, sourceUrl: null };
  }
  if (status === "allocated") {
    return { amount: null, label: "Estimate withheld", note: `${ESTIMATE_WITHHELD_NOTE}${costNoDocumentText(node)}`, period: "", sourceUrl: null };
  }
  if (validation === "allocation_below_precision") {
    return { amount: null, label: "Not available", note: "Its share of the estimate above it rounds to less than one cent (or an ancestor's did), so no figure is shown rather than $0.", period: "", sourceUrl: null };
  }
  if (validation === "treasury_pool_negative") {
    return {
      amount: null,
      label: "Not available",
      note: "The unit above it publishes the Treasury's net figure, and the measured lines beneath that unit already reach or exceed it — its net outlays are negative, or a line this graph has no node for is. Nothing remains to apportion to its unmeasured parts, so no figure is shown rather than a guess.",
      period: "",
      sourceUrl: null,
    };
  }
  if (status === "scaled_official") {
    // The figure is the parent's cap, not the Treasury's, so it is an
    // estimate and is withheld with the others.
    return { amount: null, label: "Estimate withheld (Treasury line capped)", note: `The Treasury reported more than fits within the parent's estimated share. ${ESTIMATE_WITHHELD_NOTE}`, period: "", sourceUrl: null };
  }
  return { amount: null, label: "Not available", note: "No cost figure could be traced to a source.", period: "", sourceUrl: null };
}

// The panel's SOURCED_FIGURE_STAND_IN_ORDER (js/ui.js), mirrored: File A's
// gross outlays first (the anchor's own fiscal year, to date), then OMB's
// completed-year outlays (the anchor's basis, a year earlier), then audited
// net cost (a year earlier and accrual). The reason is written there once.
const SOURCED_FIGURE_ORDER = [
  ["fileA", "usaspendingOutlays", "amount"],
  // The Treasury's Combined Statement for a unit's reviewed accounts, a
  // completed year on the Treasury's own net basis (since 2026-10-21).
  ["combined", "combinedStatementOutlays", "amount"],
  ["omb", "ombBudget", "outlays"],
  ["audited", "auditedNetCost", "netCostUsd"],
  // Last, and alone on every node that carries it (a committee or one of the
  // House's officer offices): what the chamber's own report says it paid out
  // for the unit's account, since 2026-10-20.
  ["disbursed", "committeeDisbursements", "amount"],
];

// The period a disbursement block covers, as the panel prints it.
function disbursedPeriodLabel(block) {
  const period = block.period || {};
  const fmt = (iso) => {
    const date = new Date(`${iso}T00:00:00Z`);
    return Number.isNaN(date.getTime())
      ? String(iso || "")
      : date.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
  };
  return `${fmt(period.start)} – ${fmt(period.end)}`;
}

function blockFiscalYear(value) {
  const text = String(value ?? "").trim();
  return text ? `FY${text}` : "a fiscal year the record does not state";
}

// A sourced figure of another kind, to the dollar with the sign leading —
// its own formatter, so the exact one stays reachable from the measured
// branch alone, and this one only from the three blocks' own figures.
function formatSourcedFigure(amount) {
  const whole = Math.round(Math.abs(amount)).toLocaleString("en-US");
  return `${amount < 0 ? "−" : ""}$${whole}`;
}

function describeSourcedFigure(node) {
  // A curated accounting line from the Combined Statement takes the chapter's
  // figure for its own account and nothing else (the panel's rule).
  const accountLine = !isReceiptsLine(node) && /treasury accounting line/i.test(String(node.type || ""));
  if (isPost(node) || /\brole\b|office holder/i.test(String(node.type || "")) || isReceiptsLine(node)
    || (accountLine && !node.combinedStatementOutlays) || isSuperseded(node)
    || String(node.cost_validation || "") === "unit_superseded") {
    return null;
  }
  for (const [kind, field, amountField] of SOURCED_FIGURE_ORDER) {
    if (accountLine && kind !== "combined") continue;
    const block = node[field];
    const amount = block && typeof block === "object" ? block[amountField] : null;
    if (typeof amount !== "number" || !Number.isFinite(amount) || amount === 0) continue;
    const printed = formatSourcedFigure(amount);
    const badge = "No measured cost; a sourced figure of another kind is shown";
    if (kind === "fileA") {
      return {
        kind, amount: printed, label: badge, term: "Gross outlays — USAspending File A",
        period: `${blockFiscalYear(block.fiscalYear)} to ${block.periodAsOf || "an unstated date"}, fiscal year to date — gross, before offsetting collections; not the cost`,
        note: `USAspending's File A reports gross outlays of ${printed} for "${block.apiName || block.toptierName || "this unit"}". Gross outlays are counted before the offsetting collections the Monthly Treasury Statement nets off and come from the agencies' DATA Act submissions, so the figure is not this unit's net outlays and not its cost.${block.nameAlias && typeof block.nameAlias === "object" ? ` USAspending names the unit "${block.nameAlias.apiName || block.apiName}"; that the two names denote one unit is a recorded alias, so the figure is held to the weaker grade.` : ""}`,
        figureSource: { url: block.url, label: "USAspending API (api.usaspending.gov)" },
      };
    }
    if (kind === "omb") {
      const listed = block.level === "bureau" && block.listedBureau
        ? `"${block.listedBureau}", which OMB files under "${block.listedAgency}"`
        : `"${block.listedAgency || "this unit"}"`;
      const rows = Number.isInteger(block.outlayAccountRows) ? `${block.outlayAccountRows.toLocaleString("en-US")} account rows` : "the account rows";
      return {
        kind, amount: printed, label: badge, term: "Outlays — OMB Public Budget Database",
        period: `${blockFiscalYear(block.fiscalYear)}, a completed year — the sum of ${rows} OMB files under this unit, not a figure OMB prints, and not the cost`,
        note: `OMB's outlays for ${listed}, ${blockFiscalYear(block.fiscalYear)}, a year that has ended: the sum this project performed over ${rows}; OMB prints no total for the unit.${
          amount < 0 ? ` The figure is below zero as the database gives it: "${String(block.netQuote || "").trim()}" A unit that collects more than it spends nets below zero.` : block.netQuote ? ` "${String(block.netQuote).trim()}"` : ""
        }${block.treasuryQuote ? ` OMB's guide: "${String(block.treasuryQuote).trim()}" — generally consistent, not the same, and for a completed year where this graph measures the current one to date.` : ""}${
          String(block.precisionNote || "").includes("detail below millions is not available") ? ` The file is in thousands of dollars and, in OMB's words, "detail below millions is not available".` : ""
        } Not this unit's cost.`,
        figureSource: { url: block.url, label: "OMB Public Budget Database (govinfo.gov)" },
      };
    }
    if (kind === "combined") {
      const components = Array.isArray(block.components) ? block.components : [];
      const section = block.treasurySection && typeof block.treasurySection === "object" ? block.treasurySection : {};
      const document = block.document && typeof block.document === "object" ? block.document : {};
      return {
        kind, amount: printed, label: badge, term: "Net outlays — Treasury Combined Statement",
        period: `${blockFiscalYear(block.fiscalYear)}, a completed year — ${components.length > 1 ? `the sum of the ${components.length} accounts the Treasury prints for this unit` : "the net outlays the Treasury prints for this unit's account"}; not this year's, and not the cost`,
        note: `The Treasury's Combined Statement of Receipts, Outlays, and Balances (${document.edition || blockFiscalYear(block.fiscalYear)}, ${document.chapterSection || "its"} chapter) prints ${components.map((c) => `${c.printed} for "${c.account}"`).join(" and ")}${
          components.length > 1 ? "; it prints no single figure for the unit, and the figure shown is their sum, which this project added up" : ""
        }. That is every account the chapter prints for this unit; which accounts are this unit's is a reviewed identification: ${block.matchBasis || "a reviewed row"}${
          section.filedInAnotherSection && section.note ? ` ${section.note}` : ""
        } It is a completed fiscal year's net outlays — not the current year this graph measures, not the estimate, and not the cost.`,
        figureSource: { url: document.pdfUrl || block.sourceUrl, label: "Combined Statement, Part Three (fiscal.treasury.gov)" },
      };
    }
    if (kind === "disbursed") {
      const senate = block.chamber === "senate";
      const unit = block.unitKind === "house_officer_office" ? "office" : "committee";
      const names = (block.listedNames || []).map((name) => `"${name}"`).join(" and ");
      const count = Number(block.componentCount) || 0;
      return {
        kind, amount: printed, label: badge,
        term: senate ? "Paid out — Senate Secretary's report" : "Paid out — House Statement of Disbursements",
        period: `${disbursedPeriodLabel(block)} — cash paid out for this ${unit}'s account; not the Treasury's net outlays, and not the cost`,
        note: `${senate ? "The Senate" : "The House"} paid out ${printed} for this ${unit === "office" ? "officer's own organisation" : "committee's office"} over ${disbursedPeriodLabel(block)}, from ${senate ? "the Report of the Secretary of the Senate" : "the House's Statement of Disbursements"}, which lists the ${unit} as ${names}.${
          count > 1 ? ` The report prints no single total; the figure is the sum of the ${count} totals it prints, which this project added up.` : ""
        }${block.caveat ? ` ${String(block.caveat).trim()}` : ""} It is cash paid out for the ${unit}'s account over that period — not the Treasury's net outlays, not the estimate, and not the cost.`,
        figureSource: { url: (block.document && block.document.url) || block.url, label: senate ? "Report of the Secretary of the Senate (govinfo.gov)" : "House Statement of Disbursements (house.gov)" },
      };
    }
    return {
      kind, amount: printed, label: badge, term: "Audited net cost — Treasury Statement of Net Cost",
      period: `${blockFiscalYear(block.fiscalYear)}${block.statementDate ? `, ended ${block.statementDate}` : ""} — accrual, not outlays; not the cost`,
      note: `Treasury's audited Statement of Net Cost reports a net cost of ${printed} for "${block.agencyName || "this unit"}"${
        typeof block.grossCostUsd === "number" && typeof block.earnedRevenueUsd === "number" ? ` (gross cost ${formatSourcedFigure(block.grossCostUsd)} less earned revenue ${formatSourcedFigure(block.earnedRevenueUsd)})` : ""
      }.${amount < 0 ? " A net cost below zero means the unit's earned revenue exceeded its gross cost for the year." : ""} ${String(block.basisNote || "It is accrual accounting for a completed year, not outlays, and not this unit's cost.").trim()}`,
      figureSource: { url: block.url, label: "Treasury Statement of Net Cost (fiscaldata.treasury.gov)" },
    };
  }
  return null;
}

// ---------------------------------------------------------------------------
// Pay. A rate of basic pay an official document states for a post — under
// its own heading, never under COST: it excludes benefits and is not a share
// of federal outlays, which is what every other figure in this graph means.
// Each block is the panel's, shortened to its claim and its caveat.
// ---------------------------------------------------------------------------

// The ten fields a pay document writes on a post. A post carrying any of them
// never shows the employer sentence: the gate refuses the two together.
const PAY_FIELDS = [
  "positionPayRate", "positionGradePay", "positionCurrentPay", "positionSchedulePay",
  "positionStatutoryPay", "positionDerivedPay", "positionTierPay", "positionTierReferencePay",
  "positionMilitaryPay", "positionReportedPay",
];

// A post whose employer committed documents say is not the federal
// government: a post of one of DOE's sixteen contractor-operated
// laboratories (employment_status.py, since 2026-10-07).
function employerOf(node) {
  const block = node && node.positionEmployer;
  if (!block || typeof block !== "object") return null;
  if (block.federallyPaid !== false || block.kind !== "contractor_operated_laboratory") return null;
  if (isMeasured(node) || PAY_FIELDS.some((field) => node[field])) return null;
  return block;
}

function describePay(node) {
  const employer = employerOf(node);
  if (employer) {
    // The viewer copy stores repeated documents once on the root and the block
    // names them by `documentsRef` (build_graph.share_repeated_documents).
    const shared = state.root && state.root.__sharedDocuments && employer.documentsRef
      ? state.root.__sharedDocuments[employer.documentsRef] : null;
    const docList = Array.isArray(employer.documents) ? employer.documents : (Array.isArray(shared) ? shared : []);
    const docs = docList.filter((d) => d && isHttpUrl(d.url));
    return [{
      heading: "Not on a federal pay schedule",
      notARate: true,
      text: `${String(employer.headline || "").trim()} ${String(employer.notEstablished || "").trim()}${
        docs.length
          ? ` The ${docs.length} documents, in their own words: ${docs.map((d) => `${d.title || d.url}${d.dated ? ` (${d.dated})` : ""}: ${
            (Array.isArray(d.quotes) ? d.quotes : []).filter((q) => q && typeof q.text === "string").map((q) => `${q.section ? `§${q.section} ` : ""}"${q.text}"`).join("; ")
          }`).join(". ")}. None of them names this post.`
          : ""
      }`,
    }];
  }
  const blocks = [];
  // A post no pay document prices says which held title-listing pay documents
  // were checked for its title (pay_no_document.py; ui.js describePayNoDocument
  // is the panel's copy). The list sits once on the root as __heldPayDocuments.
  const blank = node.payNoDocument;
  if (blank && typeof blank === "object" && !isMeasured(node) && !PAY_FIELDS.some((field) => node[field])) {
    const docs = state.root && Array.isArray(state.root.__heldPayDocuments) ? state.root.__heldPayDocuments : [];
    const reasons = {
      unreached: "no pay document this project has read names this title under this organisation",
      multiplicity: "this node stands for several holders and no claim that holds for every holder has reached it",
      listed_no_rate: "OPM lists the post and the row prints no rate",
      beneath_replaced_unit: "the post sits beneath a unit the government has replaced; research on it is paused",
    };
    const named = Array.isArray(blank.namedIn) ? blank.namedIn.filter((h) => h && typeof h.printed === "string") : [];
    const where = named.map((h) => `"${h.printed}" in ${String(h.document).replace(/_/g, " ")}`).join("; ");
    const verdict = blank.kind === "title_printed_in_a_held_pay_document_without_a_row_reaching_this_post" && named.length
      ? (String(blank.reason) === "listed_no_rate"
        ? ` A held document does print this title — ${where} — and the row OPM files under this organisation is the listing above, which prints no rate.`
        : ` A held document does print this title — ${where} — under a filing no reviewed rule ties to this post.`)
      : " None of them prints this title.";
    blocks.push({
      heading: "No pay figure",
      notARate: true,
      text: `${reasons[String(blank.reason)] || "no pay claim an official document supports has reached this post"}.${
        docs.length ? ` The ${docs.length} title-listing pay documents this project holds were checked for the title: ${docs.map((d) => `${d.document}${d.version ? ` (${d.version})` : ""}`).join("; ")}.` : ""
      }${verdict} An explained blank, not a document saying the post is unpaid.`,
    });
    return blocks;
  }
  const listing = node.positionListing;
  if (listing && typeof listing === "object" && typeof listing.reportedPay === "number" && listing.reportedPay > 0) {
    blocks.push({
      heading: "Reported rate of basic pay",
      text: `OPM's PLUM archive${listing.edition ? ` (${listing.edition})` : ""} reports basic pay of ${listing.reportedPayText || `$${listing.reportedPay.toLocaleString("en-US")}`} for this post — not this unit's cost, not necessarily what the post pays now, and a record of that period that says nothing about who holds it now.`,
    });
  }
  // The current Plum Book's own printed rate: the panel's sentence, and
  // the same caveat — a row is an incumbency, so this is one listing's
  // figure, headed as pay and never as cost.
  const current = node.positionCurrentPay;
  if (current && typeof current === "object" && typeof current.amount === "number" && current.amount > 0) {
    const printed = current.rateText || `$${current.amount.toLocaleString("en-US")}`;
    const on = formatDate(current.exportFetchedAt);
    blocks.push({
      heading: "Pay — current Plum Book",
      text: `OPM's current PLUM Reporting export${on ? ` (fetched ${on})` : ""} prints ${printed} for the one row listed under "${current.listedTitle || "this title"}". That is what that listing is paid, a row being an incumbency; not what the post pays whoever holds it, and not this unit's cost.${payDocuments(current)}`,
    });
  }
  const rate = node.positionPayRate;
  if (rate && typeof rate === "object" && typeof rate.amount === "number") {
    const printed = rate.rateText || `$${rate.amount.toLocaleString("en-US")}`;
    const when = rate.effectiveText ? `, ${String(rate.effectiveText).replace(/^Effective\b/, "effective")}` : "";
    const levelFromCurrent = rate.levelSource && rate.levelSource.source === "opm_plum_current_export";
    blocks.push({
      heading: levelFromCurrent ? "Rate for the current export's level" : "Rate for the archive's level",
      text: levelFromCurrent
        ? `OPM's ${rate.table}${when}, pays ${printed} for ${rate.amountScope}. That is two documents, not one — the level is the current PLUM export's listing of this post, and the rate is a table's figure for that rank; the export prints no rate for this row, so this is not a figure for the post.`
        : `OPM's ${rate.table}${when}, pays ${printed} for ${rate.amountScope}. That is two documents, not one — the level is the archive's record of a period that ended, and the rate is from a table that took effect afterwards, so neither says what this post pays whoever holds it now.`,
    });
    blocks[blocks.length - 1].text += payDocuments(rate);
  }
  const schedule = node.positionSchedulePay;
  if (schedule && typeof schedule === "object" && typeof schedule.amount === "number") {
    const printed = schedule.rateText || `$${schedule.amount.toLocaleString("en-US")}`;
    const when = schedule.effectiveText ? `, ${String(schedule.effectiveText).replace(/^Effective\b/, "effective")}` : "";
    blocks.push({
      heading: "Executive Schedule rate",
      text: `${schedule.citation || "The United States Code"} places this post at Executive Schedule level ${schedule.payLevel}, naming it "${schedule.statutoryTitle}". OPM's ${schedule.table}${when}, pays ${printed} for ${schedule.amountScope}.${
        schedule.scopedOffice && schedule.scopedOrganisation ? ` Matched to "${schedule.scopedOffice}" as the post of that name directly under ${schedule.scopedOrganisation}.` : ""
      }${
        schedule.countedClass && typeof schedule.countedClass === "object"
          ? ` That is a counted class of ${schedule.countedClass.statedPosts} offices the Code names none of; this post is priced as one of them on its own name ("${schedule.countedClass.singular}") and its place inside ${schedule.countedClass.scopeName || schedule.countedClass.scopeId}, a reviewed membership (${schedule.countedClass.membersInGraph} of the ${schedule.countedClass.statedPosts} are in this graph).${schedule.identification && schedule.identification.basisCitation ? ` ${schedule.identification.basisCitation} composes the class: "${schedule.identification.basisQuote || ""}".` : " No statute composing the class has been read here."}${schedule.countedClass.namedAs ? ` It also names this office: "${schedule.countedClass.namedAs}".` : ""}`
          : schedule.identification && typeof schedule.identification === "object"
          ? ` That title is not this node's name: a reviewed identification — ${schedule.identification.basis || "no stated basis"}; ${schedule.identification.basisCitation || "the basis statute"} prints "${schedule.identification.basisQuote || ""}".${instrumentNote({ instrument: schedule.identification.basisInstrument })}`
          : ""
      }${schedule.classTitle === true ? " The Code's title is a class title placing every member of the body at that level." : ""} A statutory rate of basic pay, not what the holder receives.${holdersNote(schedule)}${payDocuments(schedule)}`,
    });
  }
  const statutory = node.positionStatutoryPay;
  if (statutory && typeof statutory === "object" && typeof statutory.amount === "number") {
    const printed = statutory.rateText || `$${statutory.amount.toLocaleString("en-US")}`;
    const on = formatDate(statutory.checkedAt);
    const seat = statutory.memberSeat && typeof statutory.memberSeat === "object" ? statutory.memberSeat : null;
    blocks.push({
      heading: seat ? "Statutory pay — a Member's seat, not the office" : statutory.statesTheOffice === true ? "Statutory pay — the section names the office" : "Statutory pay",
      text: seat
        ? `${statutory.sourceLabel || "Schedule 6"}${on ? ` (checked ${on})` : ""} prints ${printed} ${Array.isArray(seat.rows) && seat.rows.length ? `on both its seat rows, ${seat.rows.map((row) => `"${row}"`).join(" and ")}` : `on its row "${seat.row || statutory.amountScope || "Members"}"`}${statutory.year ? ` for ${statutory.year}` : ""}. ${seat.basis || "The holder of this office is a Member of the chamber and Schedule 6 prints no separate rate for it."}${holdersNote(statutory)}${payDocuments(statutory)}`
        : statutory.statesTheOffice === true
          ? `${statutory.sourceLabel || "A section of the United States Code"}${on ? ` (checked ${on})` : ""} states that ${statutory.office || statutory.amountScope || "the office"} receives ${printed}. The section names the office itself; which node of this graph that office is remains a reviewed identification, so the claim is graded a proxy.${statutory.notPublished ? ` ${String(statutory.notPublished).trim()}` : ""}${holdersNote(statutory)}${payDocuments(statutory)}`
          : `${statutory.sourceLabel || "A primary official source"}${on ? ` (checked ${on})` : ""} states that ${statutory.amountScope || "this tier"} is paid ${printed}${statutory.year ? ` for ${statutory.year}` : ""}. That names a tier or a group of roles, not this specific post by name.${holdersNote(statutory)}${payDocuments(statutory)}`,
    });
  }
  const derived = node.positionDerivedPay;
  if (derived && typeof derived === "object" && typeof derived.amount === "number") {
    const printed = derived.rateText || `$${derived.amount.toLocaleString("en-US")}`;
    const verification = (derived.verification && typeof derived.verification === "object") ? derived.verification : {};
    const documents = Array.isArray(derived.documents) ? derived.documents : [];
    const count = Number(verification.documents || documents.length || 0);
    const stating = Number(verification.documentsStatingTheFigure || 0);
    const arithmetic = derived.arithmetic && typeof derived.arithmetic === "object" && derived.arithmetic.operation === "percent_of" ? derived.arithmetic : null;
    const subject = derived.subject || `every judge of ${derived.court || "this court"}`;
    const basis = arithmetic
      ? `${derived.statute || "A statutory provision"} states that ${subject} is paid ${arithmetic.percent} percent of ${derived.percentOfWhat || `the salary of ${arithmetic.baseTier || "a judicial tier"}`}${derived.viaStatute ? `; ${derived.viaStatute} puts that office at the rate of ${arithmetic.baseTier || "the tier"}` : ""}; the U.S. Courts' Judicial Compensation table prints ${arithmetic.baseText || "a figure"} for ${arithmetic.baseTier || "that tier"}${derived.year ? ` for ${derived.year}` : ""}. ${arithmetic.baseText || "That figure"} × ${arithmetic.percent}% = ${printed}, arithmetic this project performed and no document prints.`
      : `${derived.statute || "A statutory parity provision"} states that ${subject} is paid ${derived.viaStatute ? `what another office is paid, and ${derived.viaStatute} states that that office is paid` : ""} at the rate of ${derived.amountScope || "another court's judges"}; the U.S. Courts' Judicial Compensation table states that tier pays ${printed}${derived.year ? ` for ${derived.year}` : ""}.`;
    // A statutory CEILING (28 U.S.C. 634(a), "up to" 92 percent) is read
    // through the sentence the same compensation page prints beneath its table.
    const ceiling = derived.ceilingBasis && typeof derived.ceilingBasis === "object" && derived.ceilingBasis.quote
      ? ` ${derived.statute || "That statute"} states a ceiling ("up to"), not a rate; the same page prints beneath its table: "${String(derived.ceilingBasis.quote).trim()}" — the document saying what the Judicial Conference fixed under it.`
      : "";
    blocks.push({
      heading: "Derived pay — no single document states it",
      text: `${basis}${ceiling} ${count} official document${count === 1 ? " verifies" : "s verify"} it — ${Number(verification.percent || 0)}% on this project's own source scale — and ${stating === 0 ? "neither states the figure" : `${stating} state${stating === 1 ? "s" : ""} the figure`}. The percentage measures how much official documentation the claim rests on, not the chance that it is right.${holdersNote(derived)}`,
    });
  }
  const reference = node.positionTierReferencePay;
  if (reference && typeof reference === "object" && typeof reference.amount === "number") {
    const printed = reference.rateText || `$${reference.amount.toLocaleString("en-US")}`;
    const arithmetic = reference.arithmetic && typeof reference.arithmetic === "object" ? reference.arithmetic : null;
    const identification = reference.identification && typeof reference.identification === "object" ? reference.identification : {};
    const minus = arithmetic && arithmetic.operation === "minus_dollars" ? arithmetic : null;
    const refOfficer = reference.referencedOfficer && typeof reference.referencedOfficer === "object" ? reference.referencedOfficer : {};
    blocks.push({
      heading: "Pay set by reference to a level — no document states it",
      text: minus
        ? `${reference.statute || "The statute"} sets this post's basic pay at ${minus.minusDollarsText || `$${minus.minusDollars}`} less than the ${minus.baseOffice || refOfficer.office || "officer it names"}'s; ${refOfficer.statute || "another statute"}${refOfficer.viaStatute ? `, through ${refOfficer.viaStatute},` : ""} sets that officer's at the rate for Executive Schedule ${reference.levelText || `Level ${reference.level}`}, and OPM's ${reference.table || "table"} prints ${minus.baseText || reference.levelRateText} for that level. ${minus.baseText || reference.levelRateText} − ${minus.minusDollarsText || `$${minus.minusDollars}`} = ${printed}, arithmetic this project performed and no document prints.${holdersNote(reference)}${payDocuments(reference)}`
        : arithmetic
        ? `${reference.statute || "The statute"} sets ${identification.kind === "reviewed_row" ? `the ${reference.office || "post"}'s` : "an Inspector General's"} basic pay at the rate for Executive Schedule ${reference.levelText || `Level ${reference.level}`} plus ${arithmetic.percent} percent; OPM's ${reference.table || "table"} prints ${arithmetic.baseText || reference.levelRateText} for that level. ${arithmetic.baseText || reference.levelRateText} + ${arithmetic.percent}% = ${printed}, arithmetic this project performed and no document prints.${identification.establishment ? ` 5 U.S.C. 401(1) lists ${identification.establishment} as an establishment whose Inspector General that section covers.` : ""}${holdersNote(reference)}${payDocuments(reference)}`
        : `${reference.statute || "The statute"} sets the ${reference.office || "post"}'s pay equal to ${reference.viaStatute ? `a rate ${reference.viaStatute} sets at` : "the rate for"} Executive Schedule ${reference.levelText || `Level ${reference.level}`}; OPM's ${reference.table || "table"} prints ${printed} for that level. The post is not itself on the Schedule.${identification.statuteIdentifies ? ` The graph's title is a template; the same section names the office under it: "${String(identification.statuteIdentifies).trim()}"` : ""}${holdersNote(reference)}${payDocuments(reference)}`,
    });
  }
  // Schedule 8 of the pay-adjustment order prints the uniformed services'
  // basic pay BY THE MONTH; a statute fixes the post's grade (or the
  // schedule's own footnote names the post), and the annual figure is twelve
  // times the printed monthly one -- arithmetic this project performed, said
  // so in the one paragraph, with the officer footnote's $100 discrepancy
  // recorded where the grade route carries it.
  const military = node.positionMilitaryPay;
  if (military && typeof military === "object" && typeof military.amount === "number") {
    const printed = military.rateText || `$${military.amount.toLocaleString("en-US")}`;
    const identification = military.identification && typeof military.identification === "object" ? military.identification : {};
    const monthly = military.monthly && typeof military.monthly === "object" ? military.monthly : {};
    const schedule = military.schedule && typeof military.schedule === "object" ? military.schedule : {};
    const scheduleRow = military.scheduleRow && typeof military.scheduleRow === "object" ? military.scheduleRow : null;
    const footnote = military.footnote && typeof military.footnote === "object" ? military.footnote : null;
    const capFootnote = military.capFootnote && typeof military.capFootnote === "object" ? military.capFootnote : null;
    const byGrade = identification.kind === "grade_fixed_by_statute";
    const payGrade = military.payGrade || identification.payGrade || "";
    blocks.push({
      heading: "Military basic pay — twelve months of a printed monthly rate",
      text: `${schedule.label || "Schedule 8 — Pay of the Uniformed Services"}${schedule.effective ? ` ${schedule.effective}` : ""} prints ${monthly.text || "a monthly rate"} for ${byGrade ? `pay grade ${payGrade || "?"}` : "the post by title"}; ${printed} a year is twelve times that, arithmetic this project performed and no document prints.${
        byGrade
          ? ` ${military.statute || "A statute"} fixes the post's grade: "${String(military.statuteQuote || identification.statuteQuote || "").trim()}"${identification.officeQuote ? ` The same section says which office: "${String(identification.officeQuote).trim()}"` : ""} ${identification.mappingCitation || "37 U.S.C. 201(a)(1)"} assigns the grade of ${military.grade || identification.grade || "general or admiral"} to pay grade ${payGrade || "O-10"}: "${String(identification.mappingQuote || "").trim()}"${identification.spaceForceMapping ? ` 37 U.S.C. 201(a)(2), for the Space Force: "${String(identification.spaceForceMapping).trim()}"` : ""}${scheduleRow && scheduleRow.note ? ` ${String(scheduleRow.note).trim()}` : ""}${capFootnote && capFootnote.note ? ` ${String(capFootnote.note).trim()}` : ""}`
          : `${footnote && footnote.text ? ` The schedule's enlisted footnote names the post: "${String(footnote.text).trim()}"` : ""}${identification.readsTwoOffices === true ? ` The printed item "${(footnote && footnote.printedItem) || identification.printedItem || ""}" names two offices at once, and this post is one of them.` : ""}`
      }${holdersNote(military)}${payDocuments(military)}`,
    });
  }
  // A band a pay schedule prints beside a title it names: the VA's Title 38
  // ranges, or the U.S. Attorneys' AD pay plan chart (doj_ad_pay.py). Headed
  // as a RANGE, never as pay received and never as a cost.
  const tier = node.positionTierPay;
  if (tier && typeof tier === "object" && typeof tier.minimum === "number" && typeof tier.maximum === "number") {
    const range = `$${Math.round(tier.minimum).toLocaleString("en-US")} – $${Math.round(tier.maximum).toLocaleString("en-US")}`;
    const adPlan = tier.source === "doj_usao_ad_pay_plan";
    blocks.push({
      heading: adPlan ? "Pay range — AD pay plan, before locality, not a rate" : "Pay range — Title 38, not a rate",
      notARate: true,
      text: adPlan
        ? `${tier.sourceLabel || "The U.S. Attorneys' AD pay plan chart"} prints, under the table headed "${tier.table}", grades ${tier.gradeLow} to ${tier.gradeHigh}: from ${range} a year, base pay before locality pay ("${String(tier.effectiveText || "").trim()}"). A range, not a rate: the chart publishes no figure for any holder, and this node is matched to the title by a reviewed row. ${String(tier.scopeNote || "").trim()}${holdersNote(tier)}${payDocuments(tier)}`
        : `${tier.sourceLabel || "An official pay schedule"} places "${tier.coverageTitle || "this title"}" in tier ${tier.tier}, ${range} a year (${tier.effectiveText || tier.effective || "undated"}). A range, not a rate: the schedule publishes no figure for any holder.${holdersNote(tier)}${payDocuments(tier)}`,
    });
  }
  const reported = node.positionReportedPay;
  if (reported && typeof reported === "object" && typeof reported.amount === "number") {
    const printed = reported.rateText || `$${reported.amount.toLocaleString("en-US")}`;
    const on = formatDate(reported.checkedAt);
    blocks.push({
      heading: "Reported pay",
      text: `${reported.sourceLabel || "The White House Office's own annual report to Congress"}${on ? ` (checked ${on})` : ""} lists ${reported.holders && reported.holders.uniformRate === true && Number.isInteger(reported.holders.count) ? `${reported.holders.count} people` : "one person"} under "${reported.reportedTitle || "this title"}"${reported.asOf ? `, as of ${reported.asOf}` : ""}, paid ${printed}${reported.payBasis ? ` ${String(reported.payBasis).toLowerCase()}` : ""}.${
        reported.holders && reported.holders.uniformRate === true
          ? " That is what each person listed under this title is paid — the report states each individual's own rate, and here every one of them is the same figure — not what the post pays whoever holds it."
          : " That is what the one person listed is paid, not what the post pays whoever holds it."
      }${holdersNote(reported)}${payDocuments(reported)}`,
    });
  }
  return blocks;
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

// The document count and what it is worth, appended to every pay block here
// as `ui.js` appends it to every pay block in the panel. One sentence, the
// same scale, so a reader comparing two rows in this view is comparing the
// same thing.
// Since 2026-10-07: an instrument the Code prints outside its sections (a
// Reorganization Plan, a chamber's pay order) is named with its issuer and
// date, and a pay order's later-order caution is printed beside the figure.
function instrumentNote(block) {
  const instrument = block && block.instrument && typeof block.instrument === "object" ? block.instrument : null;
  if (!instrument) return "";
  const defines = block.identification && block.identification.instrumentDefines
    ? ` It defines the term: "${String(block.identification.instrumentDefines).trim()}"` : "";
  const caution = instrument.laterOrderCaution ? ` ${String(instrument.laterOrderCaution).trim()}` : "";
  return ` That is not a section of the Code: it is ${instrument.name || "an instrument"}, issued by ${instrument.issuer || "its issuer"} on ${instrument.date || "an unrecorded date"}, printed in ${instrument.printedIn || "the Code"}.${defines}${caution}`;
}

function holdersNote(block) {
  const holders = block && typeof block === "object" ? block.holders : null;
  if (!holders || typeof holders !== "object") return "";
  const count = Number.isInteger(holders.count) ? holders.count : null;
  const who = count !== null ? `${count} posts` : `several posts (${String(holders.text || "").trim()})`;
  if (typeof block.minimum === "number" && typeof block.maximum === "number" && !("amount" in block)) {
    return ` Stands for ${who}; the range is the band printed for the title and bounds each holder alike, not a rate any of them is paid.`;
  }
  return holders.uniformRate === true
    ? ` Stands for ${who}, every one listed at this same rate.`
    : ` Stands for ${who}; the rate is the tier's and applies to each holder alike, not one person's pay and not the group's total.`;
}

function payDocuments(block) {
  const verification = block && typeof block === "object" ? block.verification : null;
  if (!verification || typeof verification !== "object") return "";
  const count = Number(verification.documents || 0);
  if (!count) return "";
  const stating = Number(verification.documentsStatingTheFigure || 0);
  return ` ${count} official document${count === 1 ? " verifies" : "s verify"} this — ${Number(verification.percent || 0)}% on this project's own source scale — and ${stating === 0 ? "none of them states the figure itself" : stating === count ? (count === 1 ? "it states the figure itself" : "all of them state the figure itself") : `${stating} of them states the figure itself`}.`;
}

function card(node, selectedId) {
  const evidence = describeEvidence(node);
  const childCount = visibleChildren(node).length;
  const replaced = isSuperseded(node) ? ` <span class="replaced-tag">replaced</span>` : "";
  return `<button class="entity-card${selectedId === node.id ? " selected" : ""}${isSuperseded(node) ? " superseded" : ""}" data-node-id="${escapeHtml(node.id)}">
    <strong>${escapeHtml(node.name)}</strong>
    <small><span class="evidence-dot ${evidence.status}"></span>${escapeHtml(node.type || "Entity")} · ${escapeHtml(evidence.short)}${replaced}</small>
    ${childCount ? `<span class="child-count" aria-label="${childCount} children">${childCount} →</span>` : ""}
  </button>`;
}

function renderColumns() {
  if (!state.root) return;
  const selectedPath = state.path.length ? state.path : [state.root];
  const generations = [];
  const rootSelection = selectedPath[1]?.id || null;
  generations.push({ label: "Generation 1", parent: state.root, nodes: visibleChildren(state.root), selectedId: rootSelection });

  for (let index = 1; index < selectedPath.length && generations.length < state.maxGeneration; index += 1) {
    const parent = selectedPath[index];
    const children = visibleChildren(parent);
    if (!children.length) break;
    generations.push({
      label: `Generation ${index + 1}`,
      parent,
      nodes: children,
      selectedId: selectedPath[index + 1]?.id || null,
    });
  }

  const scrolls = new Map([...columns.querySelectorAll(".generation-list")].map((list) => [list.dataset.parentId, list.scrollTop]));
  columns.innerHTML = generations.map((generation) => `<section class="atlas-generation">
    <header class="generation-head"><span>${generation.label}</span><span>${generation.nodes.length} entries</span></header>
    <div class="generation-list" data-parent-id="${escapeHtml(generation.parent.id)}">${generation.nodes.map((node) => card(node, generation.selectedId)).join("") || "<p>No child entities recorded.</p>"}</div>
  </section>`).join("");
  // The path is kept whole; the title names only what the columns show.
  title.textContent = selectedPath.slice(0, state.maxGeneration + 1).map((node) => node.name).slice(-2).join(" / ");
  keepSelectionInView(scrolls);
  requestAnimationFrame(() => { columns.scrollLeft = columns.scrollWidth; });
}

// A redraw replaces the lists, so each keeps its scroll position, and a
// selection made by search or by link is scrolled to inside its list.
function keepSelectionInView(scrolls) {
  for (const list of columns.querySelectorAll(".generation-list")) {
    list.scrollTop = scrolls.get(list.dataset.parentId) || 0;
    const selected = list.querySelector(".entity-card.selected");
    if (!selected) continue;
    const offset = selected.getBoundingClientRect().top - list.getBoundingClientRect().top;
    if (offset < 0 || offset + selected.offsetHeight > list.clientHeight) list.scrollTop += offset - 8;
  }
}

function supersededNotice(node) {
  if (!isSuperseded(node)) return "";
  const source = node.supersededSource && typeof node.supersededSource === "object" ? node.supersededSource : {};
  const replacements = Array.isArray(node.supersededBy) ? node.supersededBy : [];
  const by = replacements.length
    ? ` Its work is carried by ${replacements.length} unit${replacements.length === 1 ? "" : "s"} now in the graph.`
    : " No successor unit is recorded.";
  const quote = String(source.quote || "");
  return `<p class="detail-superseded">${escapeHtml(
    `REPLACED — the government no longer has this unit as drawn (as of ${String(node.supersededOn || "an unstated date")}).${by}${quote ? ` ${hostnameOf(source.url)} says: "${quote}"` : ""} It is kept, with its sources, as a record of what the government used to be.`,
  )}</p>`;
}

const formatSpendingFigure = (amount) => `${amount < 0 ? "−" : ""}$${Math.round(Math.abs(amount)).toLocaleString("en-US")}`;

// The panel's buildSpendingByKind (js/ui.js), in this view's words: the
// publisher's major object classes for FY2025 obligations, staff pay first.
function describeSpendingByKind(node) {
  const block = node && node.spendingByKind;
  if (!block || typeof block !== "object" || isPost(node)) return null;
  const total = Number(block.totalObligations);
  const staff = block.staffPay && typeof block.staffPay === "object" ? Number(block.staffPay.amount) : NaN;
  const groups = Array.isArray(block.groups) ? block.groups.filter((g) => g && typeof g.obligations === "number") : [];
  if (!(total > 0) || !(staff > 0) || !groups.length) return null;
  const pct = (v) => `${((v / total) * 100).toFixed(1)}%`;
  const bars = groups.map((g) => {
    const width = Math.max(0, Math.min(100, (g.obligations / total) * 100)).toFixed(1);
    return `<span class="spend-label">${escapeHtml(g.name)} — ${escapeHtml(formatSpendingFigure(g.obligations))} (${pct(g.obligations)})</span><span class="spend-track"><span class="spend-bar${g.code === "10" ? " is-staff" : ""}" style="width:${width}%"></span></span>`;
  }).join("");
  const classes = Array.isArray(block.staffPay.classes) ? block.staffPay.classes.map((c) => `${c[0]} ${c[1]}`).join(", ") : "";
  const major = block.documents && block.documents.major ? block.documents.major.url : null;
  return {
    fiscalYear: block.fiscalYear,
    html: `<strong class="spend-staff">Pay and benefits of staff: ${escapeHtml(formatSpendingFigure(staff))} (${pct(staff)} of obligations)</strong>${bars}<span class="detail-note">Obligations by object class for FY${escapeHtml(String(block.fiscalYear))}, a completed year, as USAspending reports them (total ${escapeHtml(formatSpendingFigure(total))}) — not the Treasury's net outlays shown as cost. Staff pay is object classes ${escapeHtml(classes)}; benefits for former personnel are not included.${isHttpUrl(major) ? ` ${link(major, "USAspending, major object classes")}` : ""}</span>`,
  };
}

function renderDetail(node) {
  if (!node) return;
  const route = pathTo(node);
  const evidence = describeEvidence(node);
  const description = describeDescription(node);
  const cost = describeCost(node);
  const pay = describePay(node);
  const existenceSources = distinctDocuments((node.sourceUrls || []).filter((url) => isHttpUrl(url) && !isCostSourceUrl(url)));
  const hiddenChildren = (node.children || []).length - visibleChildren(node).length;
  const childrenText = `${visibleChildren(node).length.toLocaleString("en-US")} recorded${hiddenChildren ? ` (${hiddenChildren.toLocaleString("en-US")} replaced, hidden)` : ""}`;
  const row = (term, body, className = "") => `<div class="detail-row${className ? ` ${className}` : ""}"><dt>${escapeHtml(term)}</dt><dd>${body}</dd></div>`;
  const costBody = `${cost.amount ? `<strong class="detail-amount">${escapeHtml(cost.amount)}</strong> · ${escapeHtml(cost.label)}${cost.period ? ` · ${escapeHtml(cost.period)}` : ""}` : escapeHtml(cost.label)}<span class="detail-note">${escapeHtml(cost.note)}</span>`;
  const rows = [
    row("Evidence", `<span class="evidence-dot ${evidence.status}"></span>${escapeHtml(evidence.text)}`, `evidence-${evidence.status}`),
    row("Sources", existenceSources.length ? existenceSources.map((group) => sourceLink(group, node)).join(" · ") : "No confirming sources recorded."),
    row("Filed under", escapeHtml(route.slice(0, -1).map((item) => item.name).join(" → ") || "Root")),
    row("Placement", describePlacement(node)),
    row("Children", childrenText),
    row(cost.term || "Cost", costBody, "cost-row"),
  ];
  if (cost.figureSource && isHttpUrl(cost.figureSource.url)) rows.push(row("Figure source", `${link(cost.figureSource.url, cost.figureSource.label)}<span class="detail-note">Evidence of this figure, which is not the unit's cost, and not of the unit's existence.</span>`));
  if (cost.sourceUrl) rows.push(row("Cost source", `${link(cost.sourceUrl, "Monthly Treasury Statement, Table 5 (fiscaldata.treasury.gov)")}<span class="detail-note">Evidence of the cost, not of the unit's existence.</span>`));
  const spending = describeSpendingByKind(node);
  if (spending) rows.push(row(`Where the money goes — FY${spending.fiscalYear}`, spending.html, "spend-row"));
  const payroll = payrollText(node);
  if (payroll) rows.push(row("Civilian staff pay", escapeHtml(payroll)));
  if (pay.length) {
    const rateNote = pay.some((block) => !block.notARate)
      ? `<span class="detail-note">A rate of basic pay is not this unit's cost: it excludes benefits and is not a share of federal outlays, which is what every other figure in this graph means.</span>`
      : "";
    rows.push(row("Pay", `${pay.map((block) => `<span class="detail-pay"><em>${escapeHtml(block.heading)}:</em> ${escapeHtml(block.text)}</span>`).join("")}${rateNote}`, "pay-row"));
  }
  detail.innerHTML = `<div>
      <div class="detail-type">${escapeHtml(node.type || "Federal entity")}${isSuperseded(node) ? " · replaced" : ""}</div>
      <h2 class="detail-title">${escapeHtml(node.name)}</h2>
      ${supersededNotice(node)}
      <p class="detail-desc">${escapeHtml(description.text)}</p>
      ${description.label ? `<p class="detail-desc-label">${escapeHtml(description.label)}</p>` : ""}
    </div>
    <dl class="detail-meta">${rows.join("")}</dl>`;
  detail.classList.add("open");
  // The Treasury statement's lines under this unit, drawn as a bar inside the
  // cost row (js/moneyBar.js, shared with the inspector).
  const bar = buildMoneyBar(node, {
    select: (id) => {
      const target = state.nodes.get(id);
      if (!target) return;
      selectNode(target);
      announceSelection(target);
      revealDetail();
    },
    canSelect: (id) => {
      const target = state.nodes.get(id);
      return Boolean(target) && !unopenedReason(target);
    },
  });
  const costCell = detail.querySelector(".cost-row dd");
  if (bar && costCell) costCell.appendChild(bar);
}

function selectNode(node) {
  if (!node) return;
  showAtlasNotice("");
  state.path = pathTo(node);
  renderColumns();
  renderDetail(node);
  clearResults();
}

// The URL's #node= is the selection the two views share. js/ui.js listens for
// the event and selects the same node in the universe. Each choice of a
// different node is a history entry, as in the universe, so Back returns to
// the one before it.
function announceSelection(node) {
  try {
    if (hashNodeId() !== node.id) window.history.pushState(null, "", `#node=${encodeURIComponent(node.id)}`);
  } catch (_error) {
    // A sandboxed embed can refuse history writes; the selection still works.
  }
  window.dispatchEvent(new CustomEvent("bureaucracy:select", { detail: { id: node.id } }));
}

function hashNodeId() {
  const match = /^#node=(.+)$/.exec(window.location.hash);
  if (!match) return null;
  try {
    return decodeURIComponent(match[1]);
  } catch (_error) {
    // A mangled escape: handed on as written, to be reported as not found.
    return match[1];
  }
}

// Why the directory cannot open a node a link or the other view names.
function unopenedReason(node) {
  if (!node) return "The link names a node that is not in the published graph.";
  if (node === state.root) return "";
  if ((state.depths.get(node.id) || 0) > MAX_GENERATION) return `“${node.name}” sits deeper than the directory's six generations, so it is not opened here.`;
  if (pathTo(node).slice(1).some((item) => !isVisible(item))) return `“${node.name}” is a replaced unit or is filed under one; tick “also show units the government has replaced” to open it.`;
  return "";
}

function showAtlasNotice(message) {
  let notice = document.getElementById("atlas-link-notice");
  if (!message) {
    if (notice) notice.hidden = true;
    return;
  }
  if (!notice) {
    notice = document.createElement("p");
    notice.id = "atlas-link-notice";
    notice.setAttribute("role", "status");
    const webgl = document.getElementById("webgl-notice");
    if (webgl) webgl.after(notice);
    else atlas?.prepend(notice);
  }
  notice.textContent = message;
  notice.hidden = false;
}

// Switching to the Directory opens whatever the hash names, if the directory
// can show it: within its six generations and not behind a hidden unit. Where
// it cannot, it says so.
function applyHashSelection() {
  if (!state.root) return;
  const id = hashNodeId();
  if (id === null) return;
  const node = state.nodes.get(id);
  const why = unopenedReason(node);
  showAtlasNotice(why);
  if (why || node === state.root) return;
  if (state.path[state.path.length - 1] === node && detail.classList.contains("open")) return;
  selectNode(node);
}

// Back to the entry before the first selection: the top of the tree.
function showTop() {
  if (!state.root) return;
  showAtlasNotice("");
  clearResults();
  state.path = [state.root];
  detail.classList.remove("open");
  renderColumns();
}

// The detail sits below the columns, past the fold on a laptop. After the
// reader picks an entry, scroll just far enough to show its head, leaving the
// foot of the columns above it. Focus is not moved.
function revealDetail() {
  if (!atlas || !detail.classList.contains("open")) return;
  const view = atlas.getBoundingClientRect();
  const tools = atlas.querySelector(".atlas-tools");
  const top = view.top + (tools ? tools.offsetHeight : 0);
  const room = view.bottom - top;
  const box = detail.getBoundingClientRect();
  const shown = Math.min(box.bottom, view.bottom) - Math.max(box.top, top);
  if (box.top >= top && shown >= Math.min(box.height, room * 0.4)) return;
  let by = box.top - (view.bottom - room * 0.55);
  // Downward, never so far that the columns, with the card just chosen and
  // the column it opened, pass under the sticky tools.
  if (by > 0) by = Math.min(by, Math.max(0, columns.getBoundingClientRect().top - top));
  if (!by) return;
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  atlas.scrollBy({ top: by, behavior: still ? "auto" : "smooth" });
}

// The same definitions the 3D view's summariseGraph uses, and no others:
// measured is cost_status official/root_total (the receipts lines counted
// with them, as the provenance line counts them), sourced is a non-empty
// sourceUrls, allocated is cost_status allocated. The smoke check recomputes
// each from the served graph and holds this strip to it.
function summariseDirectory(root) {
  const count = { nodes: 0, measured: 0, receipts: 0, sourced: 0, allocated: 0, noFigure: 0, posts: 0 };
  const stack = [root];
  while (stack.length) {
    const node = stack.pop();
    if (!node || typeof node !== "object") continue;
    count.nodes += 1;
    const status = String(node.cost_status || "");
    if (isReceiptsLine(node)) count.receipts += 1;
    else if (status === "official" || status === "root_total") count.measured += 1;
    if (status === "allocated") count.allocated += 1;
    if (status === "unavailable" || (!status && node !== root)) count.noFigure += 1;
    if (Array.isArray(node.sourceUrls) && node.sourceUrls.length) count.sourced += 1;
    if (isPost(node)) count.posts += 1;
    for (const child of node.children || []) stack.push(child);
  }
  return count;
}

function renderCoverage() {
  const count = summariseDirectory(state.root);
  coverage.innerHTML = [
    [count.nodes, "published nodes"],
    [count.measured + count.receipts, "costs measured from the Monthly Treasury Statement"],
    [count.sourced, `of ${count.nodes.toLocaleString("en-US")} nodes carry a source`],
    [count.allocated, "apportioned estimates, withheld"],
  ].map(([value, label]) => `<div class="coverage-stat"><strong>${Number(value).toLocaleString("en-US")}</strong><span>${escapeHtml(label)}</span></div>`).join("");
}

// The acronyms a name prints in brackets.
function printedAcronyms(name) {
  return [...String(name || "").matchAll(/\(([A-Z][A-Z0-9&.\-]+)\)/g)].map((match) => match[1].replace(/\./g, "").toLowerCase());
}

// The initials of a name's capitalised words ("DLA"). Made up here, not
// printed, so it ranks below anything the name itself says.
function initialsOf(name) {
  return String(name || "").replace(/\([^)]*\)/g, " ").split(/[^A-Za-z0-9]+/)
    .filter((word) => /^[A-Z]/.test(word)).map((word) => word[0]).join("").toLowerCase();
}

// Lower is better: exact name, the department named for the word, a printed
// acronym, the start of any word, a unit's initials, anywhere in the name;
// 99 is no match.
function nameScore(node, printed, query, wordStart) {
  const name = String(printed || "").toLowerCase();
  if (name === query) return 0;
  const bare = name.replace(/\s*\([^)]*\)/g, "").trim();
  if (bare === query) return 1;
  if (bare === `department of ${query}` || bare === `department of the ${query}`) return 2;
  const oneWord = !query.includes(" ");
  if (oneWord && printedAcronyms(printed).includes(query)) return 3;
  if (wordStart.test(name)) return 4;
  if (oneWord && !isPost(node) && initialsOf(printed) === query) return 5;
  return name.includes(query) ? 6 : 99;
}

// The node's own name first; then the reviewed other name the graph publishes
// for it ("Consumer Financial Protection Bureau"), just behind; then the type.
function matchScore(node, query, wordStart) {
  const alias = node.verificationAliasMatch;
  const other = alias && alias.scope === "node" && alias.owner === node.id
    ? nameScore(node, alias.alias, query, wordStart) + 0.5
    : 99;
  const score = Math.min(nameScore(node, node.name, query, wordStart), other, 99);
  if (score < 99) return score;
  return String(node.type || "").toLowerCase().includes(query) ? 7 : 99;
}

const normalizeQuery = (query) => String(query || "").trim().replace(/\s+/g, " ").toLowerCase();
const wordStartPattern = (query) => new RegExp(`(^|[^a-z0-9])${query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`);

function searchNodes(query) {
  const normalized = normalizeQuery(query);
  if (normalized.length < 2) return [];
  const wordStart = wordStartPattern(normalized);
  const depthOf = (node) => state.depths.get(node.id) || 0;
  return [...state.nodes.values()]
    .filter((node) => (state.depths.get(node.id) || 0) <= MAX_GENERATION && isVisible(node))
    .map((node) => ({ node, score: matchScore(node, normalized, wordStart) }))
    .filter((entry) => entry.score < 99)
    .sort((a, b) => a.score - b.score || depthOf(a.node) - depthOf(b.node) || isPost(a.node) - isPost(b.node) || a.node.name.localeCompare(b.node.name))
    .slice(0, 10);
}

let activeResult = -1;

function clearResults() {
  activeResult = -1;
  results.replaceChildren();
  search?.setAttribute("aria-expanded", "false");
  search?.removeAttribute("aria-activedescendant");
}

function resultButton(node, index) {
  const element = (tag, text) => {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    return item;
  };
  const route = pathTo(node).slice(-3, -1).map((item) => item.name).join(" → ");
  const button = element("button");
  button.type = "button";
  button.className = "atlas-result";
  button.id = `atlas-result-${index}`;
  button.setAttribute("role", "option");
  button.setAttribute("aria-selected", "false");
  button.dataset.resultId = node.id;
  const named = element("span");
  named.append(element("strong", node.name), element("small", route || "Federal government"));
  button.append(named, element("small", `${node.type || "Entity"}${isSuperseded(node) ? " · replaced" : ""}`));
  return button;
}

function runSearch() {
  clearResults();
  const query = normalizeQuery(search.value);
  if (query.length < 2 || !state.root) return;
  const found = searchNodes(query);
  if (found.length) {
    results.append(...found.map(({ node }, index) => resultButton(node, index)));
    search.setAttribute("aria-expanded", "true");
    return;
  }
  const empty = document.createElement("div");
  empty.className = "atlas-result-empty";
  empty.setAttribute("role", "status");
  const wordStart = wordStartPattern(query);
  const hiddenMatch = !state.showSuperseded && [...state.nodes.values()].some(
    (node) => isSuperseded(node) && (state.depths.get(node.id) || 0) <= MAX_GENERATION && matchScore(node, query, wordStart) < 99,
  );
  empty.textContent = `No results for “${search.value.trim()}” within the directory's six generations.${
    hiddenMatch ? " A replaced unit matches; tick “also show units the government has replaced” to see it." : ""
  }`;
  results.append(empty);
}

function setActiveResult(index) {
  const items = [...results.querySelectorAll(".atlas-result")];
  if (!items.length) return;
  activeResult = (index + items.length) % items.length;
  items.forEach((item, position) => {
    item.classList.toggle("active", position === activeResult);
    item.setAttribute("aria-selected", String(position === activeResult));
  });
  const active = items[activeResult];
  search.setAttribute("aria-activedescendant", active.id);
  if (active.offsetTop < results.scrollTop) results.scrollTop = active.offsetTop;
  else if (active.offsetTop + active.offsetHeight > results.scrollTop + results.clientHeight) {
    results.scrollTop = active.offsetTop + active.offsetHeight - results.clientHeight;
  }
}

search?.setAttribute("role", "combobox");
search?.setAttribute("aria-controls", "atlas-search-results");
search?.setAttribute("aria-autocomplete", "list");
search?.setAttribute("aria-expanded", "false");
search?.addEventListener("input", runSearch);
search?.addEventListener("keydown", (event) => {
  const items = results.querySelectorAll(".atlas-result");
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    if (!items.length) {
      runSearch();
      return;
    }
    const down = event.key === "ArrowDown";
    setActiveResult(activeResult < 0 ? (down ? 0 : items.length - 1) : activeResult + (down ? 1 : -1));
  } else if (event.key === "Enter" && items.length) {
    event.preventDefault();
    items[Math.max(activeResult, 0)].click();
  } else if (event.key === "Escape" && (results.childElementCount || search.value)) {
    // Closes the list first, then empties the field; the page's own Escape
    // handler only hears the key once there is nothing left here to close.
    event.preventDefault();
    event.stopPropagation();
    if (results.childElementCount) clearResults();
    else search.value = "";
  }
});

atlas?.addEventListener("click", (event) => {
  const target = event.target.closest("[data-node-id], [data-result-id]");
  if (!target) return;
  const node = state.nodes.get(target.dataset.nodeId || target.dataset.resultId);
  if (!node) return;
  const hadFocus = target.classList.contains("entity-card") && document.activeElement === target;
  selectNode(node);
  announceSelection(node);
  // The redraw replaced the card that was clicked; give focus back to its copy.
  if (hadFocus) columns.querySelector(`.entity-card[data-node-id="${CSS.escape(node.id)}"]`)?.focus({ preventScroll: true });
  revealDetail();
});

document.querySelectorAll("[data-atlas-depth]").forEach((button) => {
  button.addEventListener("click", () => {
    state.maxGeneration = Math.min(MAX_GENERATION, Number(button.dataset.atlasDepth));
    document.querySelectorAll("[data-atlas-depth]").forEach((item) => item.classList.toggle("active", item === button));
    // The reader's drill path is kept whole; only the columns shown change, so
    // going back to a deeper setting brings it all back.
    renderColumns();
  });
});

supersededToggle?.addEventListener("change", () => {
  state.showSuperseded = Boolean(supersededToggle.checked);
  // A selection inside a subtree that is now hidden would leave the columns
  // showing a path the reader cannot reach; fall back to the last visible
  // ancestor.
  const hidden = state.path.findIndex((item, index) => index > 0 && !isVisible(item));
  if (hidden > 0) state.path = state.path.slice(0, hidden);
  renderColumns();
  const selected = state.path[state.path.length - 1];
  if (selected && selected !== state.root && detail.classList.contains("open")) renderDetail(selected);
  // An open results list, or "tick the box" under it, answers the old setting.
  if (search?.value) runSearch();
  // So does a notice saying a linked node is behind the box.
  const notice = document.getElementById("atlas-link-notice");
  if (notice && !notice.hidden) applyHashSelection();
});

function setView(view) {
  const isAtlas = view === "atlas";
  document.body.classList.toggle("atlas-mode", isAtlas);
  document.querySelectorAll(".view-switch").forEach((button) => {
    const active = button.dataset.view === view;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  if (isAtlas) {
    search?.focus({ preventScroll: true });
    openDirectory();
  } else {
    // The panels are laid out again by now; js/ui.js settles the camera.
    window.dispatchEvent(new CustomEvent("bureaucracy:universe"));
  }
}

document.querySelectorAll(".view-switch").forEach((button) => button.addEventListener("click", () => setView(button.dataset.view)));

// Back and Forward move the shared selection; the Directory follows while shown.
const followHashInDirectory = () => {
  if (!document.body.classList.contains("atlas-mode") || !state.root) return;
  const hash = window.location.hash;
  if (!hash || hash === "#" || hashNodeId() === state.root.id) showTop();
  else applyHashSelection();
};
window.addEventListener("popstate", followHashInDirectory);
window.addEventListener("hashchange", followHashInDirectory);

async function initAtlas() {
  // The pruned viewer copy only: it carries no review-queue candidates, so
  // nothing here ever has to hide or label one.
  const source = window.GRAPH_DATA_SOURCES?.primary || "./output/graph.min.json";
  const response = await fetch(source);
  if (!response.ok) throw new Error(`Directory data failed with ${response.status}`);
  state.root = await response.json();
  state.budgetSummary = state.root && typeof state.root.__budgetSummary === "object" ? state.root.__budgetSummary : null;
  walk(state.root);
  state.path = [state.root];
  renderCoverage();
  renderColumns();
  // Whatever was typed while the data was on its way is searched now.
  if (search?.value) runSearch();
  window.__atlas_loaded__ = true;
}

let atlasLoad = null;

// The directory's copy of the graph (about 11 MB) is read only when the
// Directory is first shown. It is the URL the universe loader fetches, with
// default caching, so the browser may answer from its HTTP cache.
function ensureAtlasLoaded() {
  if (!atlasLoad) {
    if (columns) columns.innerHTML = '<p class="atlas-loading">Loading the directory…</p>';
    atlasLoad = initAtlas().catch((error) => {
      console.error(error);
      atlasLoad = null; // the next switch to the Directory tries again
      if (columns) columns.innerHTML = '<p class="atlas-error">The directory could not be loaded. Switch to the 3D universe or reload the page.</p>';
    });
  }
  return atlasLoad;
}

function openDirectory() {
  ensureAtlasLoaded().then(() => {
    if (document.body.classList.contains("atlas-mode")) applyHashSelection();
  });
}

if (document.body.classList.contains("atlas-mode")) openDirectory();
