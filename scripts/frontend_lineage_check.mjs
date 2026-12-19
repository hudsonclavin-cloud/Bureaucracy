#!/usr/bin/env node
/**
 * Headless check of the inspector's "Sits under" row and the lineage marks.
 *
 * Every example is picked FROM THE SERVED GRAPH (output/graph.json), never by
 * id: the fields decide which state a node is in, and a hardcoded example is
 * eventually the thing it was chosen for not being. For each state present in
 * the data it selects at least two nodes and asserts
 *   - the row names the tree parent, and clicking it selects that parent;
 *   - the sentence is the one that node's published fields support;
 *   - no claim word ("lists it", "verified") appears on a node whose fields
 *     do not support it;
 *   - each lineage hop's mark is the one that hop's own fields give, with a
 *     text equivalent, and nothing states that a path is verified.
 *
 * The expected sentence is derived HERE, from the raw fields, by code that
 * shares nothing with js/ui.js: a regular expression per state, not a copy of
 * the page's wording. Same conventions as scripts/frontend_smoke.mjs:
 *
 *   node scripts/frontend_lineage_check.mjs [--modules DIR] [--port 8211] [--chromium PATH] [--per-state 3] [--simulate-urls-read] [--only-stage]
 *
 * It also checks the 3D stage: for a unit selected by link, every unit above it
 * and every line between them is drawn, as selected and pulled back to a far
 * tier (--only-stage runs that part alone).
 *
 * Exit 0 and "ok": true when every assertion holds; findings are JSON.
 */

import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const args = process.argv.slice(2);
const arg = (name, fallback) => {
  const index = args.indexOf(name);
  return index >= 0 && args[index + 1] ? args[index + 1] : fallback;
};
const PORT = Number(arg("--port", "8123"));
const CHROMIUM = arg("--chromium", process.env.CHROMIUM_PATH || undefined);
// Where to find playwright-core and three: the repo, the cwd, --modules, NODE_PATH.
const MODULE_PATHS = [
  ROOT,
  process.cwd(),
  ...(arg("--modules", "") ? [path.resolve(arg("--modules", ""))] : []),
  ...(process.env.NODE_PATH || "").split(path.delimiter).filter(Boolean).map((dir) => path.resolve(dir, "..")),
];

const resolveModule = (name) => require.resolve(name, { paths: MODULE_PATHS });
// three's package "exports" forbids deep requires, so find the file on disk.
const threeBuild = MODULE_PATHS.map((dir) => path.join(dir, "node_modules", "three", "build")).find((dir) => fs.existsSync(path.join(dir, "three.module.js")));
let chromium;
try {
  if (!threeBuild) throw new Error("three not found");
  ({ chromium } = require(resolveModule("playwright-core")));
} catch (error) {
  console.error("Install the two dependencies locally first: npm install --no-save playwright-core three@0.160.1");
  console.error(`(or point --modules at a directory containing node_modules; looked in ${MODULE_PATHS.join(", ")})`);
  process.exit(2);
}

const MIME = { ".html": "text/html", ".js": "text/javascript", ".json": "application/json", ".css": "text/css" };
const server = http.createServer((req, res) => {
  let pathname = decodeURIComponent(new URL(req.url, "http://x").pathname);
  // The whole build directory is served, not just three.module.js: since
  // r163 that file is a shim that imports ./three.core.js beside it, so
  // serving one file alone leaves the page waiting on a 404 for ever.
  if (pathname.startsWith("/vendor/")) {
    const vendored = path.join(threeBuild, path.basename(pathname));
    if (!fs.existsSync(vendored)) {
      res.writeHead(404);
      return res.end("not found");
    }
    res.writeHead(200, { "content-type": "text/javascript" });
    return fs.createReadStream(vendored).pipe(res);
  }
  if (pathname === "/") pathname = "/index.html";
  const file = path.join(ROOT, pathname);
  if (!file.startsWith(ROOT) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
    res.writeHead(404);
    return res.end("not found");
  }
  const ext = path.extname(file);
  if (ext === ".js") {
    const source = fs.readFileSync(file, "utf8").replace(/https:\/\/unpkg\.com\/three@[0-9.]+\/build\/three\.module\.js/g, "/vendor/three.module.js");
    res.writeHead(200, { "content-type": "text/javascript" });
    return res.end(source);
  }
  res.writeHead(200, { "content-type": MIME[ext] || "application/octet-stream" });
  fs.createReadStream(file).pipe(res);
});

await new Promise((resolve) => server.listen(PORT, "127.0.0.1", resolve));

const failures = [];
// Thrown, deliberately, to leave after the stage section under --only-stage.
const STAGE_ONLY_DONE = Symbol("stage only");
const measurements = { states: {} };
const check = (name, ok, detail) => {
  if (!ok) failures.push(`${name}: ${detail}`);
};
const PER_STATE = Number(arg("--per-state", "3"));
const SHOTS = arg("--shots", "");
if (SHOTS) fs.mkdirSync(SHOTS, { recursive: true });
const panelSentences = new Map();
const shotDone = new Set();
// The panel's and the directory's sentence compared as text: the "Placement: "
// label, link arrows, spacing and the first letter's case are layout.
const plain = (t) => {
  const x = String(t).replace(/^Placement:\s*/, "").replace(/\s*↗/g, "").replace(/\s+/g, " ").trim();
  return x.charAt(0).toLowerCase() + x.slice(1);
};

// ---- the served graph, flattened with each node's tree parent ----
const graphJson = JSON.parse(fs.readFileSync(path.join(ROOT, "output", "graph.json"), "utf8"));
const rows = [];
const walk = (node, parent, depth) => {
  rows.push({ node, parent, depth });
  for (const child of node.children || []) walk(child, node, depth + 1);
};
// --simulate-urls-read: until the data carries placementUrlsRead, stamp it on every
// node whose placementVerified is false, in BOTH the copy this script reasons from
// and the copy the page is served, to prove the sentence names the pages when they exist.
const SIMULATE_URLS_READ = args.includes("--simulate-urls-read");
const simulatedUrls = (id) => [`https://www.example.gov/about/${String(id).slice(0, 12)}`, "https://www.example.gov/offices"];
const stampUrls = (node) => {
  if (node.placementVerified === false) node.placementUrlsRead = simulatedUrls(node.id);
  for (const child of node.children || []) stampUrls(child);
};
if (SIMULATE_URLS_READ) stampUrls(graphJson);
walk(graphJson, null, 0);
const byId = new Map(rows.map((r) => [String(r.node.id), r]));

// ---- independent derivation of each node's state, from raw fields only ----
const DIRECTORY_METHODS = [
  "listed_under_parent_in_federal_register_agency_directory",
  "listed_under_parent_in_us_government_manual",
  "listed_under_organization_in_opm_plum_archive",
  "listed_under_organization_in_opm_current_plum_export",
  "listed_under_committee_in_senate_committee_list",
  "listed_under_committee_in_house_clerk_committee_list",
];
const noDocKind = (n) => (n && n.verificationNoDocument && typeof n.verificationNoDocument === "object" ? String(n.verificationNoDocument.kind || "") : "");
function stateOf(n, p) {
  if (String(n.synthetic || "") === "treasury_receipts") return "receipts";
  if (n.type === "Treasury accounting line") return "accounting_line";
  if (n.placementVerified === true) return DIRECTORY_METHODS.includes(n.placementMethod) ? "verified_directory" : "verified";
  if (n.lifecycle === "superseded") return "superseded";
  if (n.placementVerified === false) return "not_listed";
  if (/position/i.test(String(n.type || ""))) {
    if (n.verificationMethod === "name_labelled_on_its_organisations_official_page") return "post_org_page";
    return n.verificationMethod ? "post_document" : "post_none";
  }
  if (n.placementCheckable === false) {
    const k = noDocKind(p);
    if (k === "editorial_grouping") return "uncheckable_grouping";
    if (k === "curated_count_label") return "uncheckable_count_label";
    if (k === "not_on_a_gov_host") return "uncheckable_not_gov";
    return "uncheckable_other";
  }
  return "nothing";
}
// What a hop's mark must be (glyph), from the same fields.
function markOf(n, p) {
  if (n.placementDirectoryDisagreement && typeof n.placementDirectoryDisagreement === "object") return "≠";
  const s = stateOf(n, p);
  if (!s.startsWith("verified") && n.placementDirectoryAncestor && typeof n.placementDirectoryAncestor === "object") return "↑";
  if (s === "verified") return "✓";
  if (s === "verified_directory") return "§";
  if (s === "not_listed") return "○";
  if (s.startsWith("uncheckable")) return "◇";
  if (s === "superseded") return "†";
  if (s === "receipts" || s === "accounting_line") return "Σ";
  if (s === "post_none") return "∅";
  if (s.startsWith("post_")) return "—";
  return "?";
}
// The sentence a node's fields support, as patterns.
function expectation(n, p) {
  const s = stateOf(n, p);
  const must = [];
  const never = [];
  const nav = n.placementMatchedIn === "navigation";
  const claimWords = [/\blists it\b/, /\bverified\b/i, /files it under its parent/, /carries it under its/];
  switch (s) {
    case "verified": {
      must.push(/^Placement: (its parent's official page|the same page its existence check read) lists it/);
      must.push(nav ? /lists it in its site-wide navigation/ : null);
      if (!nav) never.push(/site-wide navigation/);
      if (n.placementMatchedText) must.push(new RegExp(`as "${n.placementMatchedText.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}"`));
      if (n.placementMatchRule === "committee_scaffolding_folded") must.push(/prefix set aside/);
      else never.push(/prefix set aside/);
      break;
    }
    case "verified_directory":
      must.push(/^Placement: (the Federal Register's agency directory|the United States Government Manual|OPM's (PLUM archive, [^.]*?|current PLUM export)|the Senate's official committee list|the House Clerk's official committee list) (files|carries) (it|a post of this title) under its (parent|organisation|committee) here/);
      break;
    case "not_listed":
      must.push(/^Placement: its parent's official page was read/);
      must.push(/does not list it as a heading or link — no claim either way/);
      never.push(/\blists it\b/, /verified/i);
      break;
    case "superseded":
      must.push(/^Placement: this unit is recorded as replaced/);
      never.push(...claimWords);
      break;
    case "accounting_line":
      must.push(/^Placement: a Treasury accounting line, not an organisation/);
      never.push(...claimWords);
      break;
    case "receipts":
      must.push(/^Placement: a Treasury accounting line, placed beneath the unit whose published total it reconciles/);
      never.push(...claimWords);
      break;
    case "post_org_page":
      must.push(/^Placement: not claimed separately/);
      never.push(...claimWords);
      break;
    case "post_document":
      must.push(/^Placement: not claimed — the document that names it is read as evidence the post exists/);
      never.push(...claimWords);
      break;
    case "post_none":
      must.push(/^Placement: no evidence recorded for where this post sits/);
      never.push(...claimWords);
      break;
    case "uncheckable_grouping":
      must.push(/^Placement: could not be checked — its parent is a grouping this graph draws, not a body a document lists, so no document is expected to state this link/);
      never.push(...claimWords);
      break;
    case "uncheckable_count_label":
      must.push(/^Placement: could not be checked — its parent is a label this graph writes with a count in it/);
      never.push(...claimWords);
      break;
    case "uncheckable_not_gov":
      must.push(/^Placement: could not be checked — its parent's page is not on a government host/);
      never.push(...claimWords);
      break;
    case "uncheckable_other":
      must.push(/^Placement: could not be checked — its parent has no official page on record to read this link against/);
      never.push(...claimWords);
      break;
    default:
      must.push(/^Placement: no evidence recorded for where this sits in the hierarchy/);
      never.push(...claimWords);
  }
  // A directory that files it under an ancestor, or disagrees: said, and
  // never as evidence for the direct link.
  if (n.placementDirectoryAncestor && typeof n.placementDirectoryAncestor === "object") {
    must.push(new RegExp(`files it under "${String(n.placementDirectoryAncestor.listedUnder).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}", an ancestor here; the grouping between is curated, and the directory says nothing about it`));
  }
  if (n.placementDirectoryDisagreement && typeof n.placementDirectoryDisagreement === "object") {
    must.push(/the two sources disagree, and neither is resolved/);
    must.push(new RegExp(`files it under "${String(n.placementDirectoryDisagreement.listedUnder).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}", not under its parent here`));
  }
  // No sentence may point at a position on the page, and none may call a
  // parent a "curated grouping" (no field says so for most parents).
  never.push(/\babove\b|\bbelow\b/, /curated grouping/);
  return { state: s, must: must.filter(Boolean), never };
}

// ---- pick examples per state, from the data ----
const buckets = new Map();
for (const r of rows) {
  if (!r.parent) continue;
  const keys = [stateOf(r.node, r.parent)];
  if (r.node.placementDirectoryAncestor && typeof r.node.placementDirectoryAncestor === "object") keys.push("modifier_ancestor");
  if (r.node.placementDirectoryDisagreement && typeof r.node.placementDirectoryDisagreement === "object") keys.push("modifier_disagreement");
  if (keys[0] === "verified" && r.node.placementMatchedIn === "navigation") keys.push("verified_in_navigation");
  if (keys[0] === "verified" && r.node.placementMatchRule === "committee_scaffolding_folded") keys.push("verified_folded_committee");
  if (keys[0] === "verified_directory" && /position/i.test(String(r.node.type))) keys.push("verified_post_plum");
  if (keys[0] === "not_listed" && Array.isArray(r.node.placementUrlsRead) && r.node.placementUrlsRead.length) keys.push("not_listed_with_pages_named");
  for (const k of keys) {
    if (!buckets.has(k)) buckets.set(k, []);
    buckets.get(k).push(r);
  }
}
const spread = (list, k) => {
  if (list.length <= k) return list;
  const out = [];
  for (let i = 0; i < k; i += 1) out.push(list[Math.round((i * (list.length - 1)) / (k - 1))]);
  return [...new Set(out)];
};
const picked = [];
const nameCounts = new Map();
for (const r of rows) nameCounts.set(r.node.name, (nameCounts.get(r.node.name) || 0) + 1);
// Reachable in the Directory: within its six generations and named uniquely.
const reachable = (r) => r.depth <= 6 && nameCounts.get(r.node.name) === 1;
for (const [k, list] of [...buckets].sort()) {
  measurements.states[k] = list.length;
  if (list.length < 2) measurements.states[`${k} (fewer than two in the data)`] = list.length;
  for (const r of spread(list, PER_STATE)) if (!picked.some((x) => x.node.id === r.node.id)) picked.push({ ...r, why: k });
  // Two the Directory can open, so both views can be compared on every class.
  let extra = picked.filter((x) => x.why === k && reachable(x)).length;
  for (const r of list) {
    if (extra >= 2) break;
    if (reachable(r) && !picked.some((x) => x.node.id === r.node.id)) {
      picked.push({ ...r, why: k });
      extra += 1;
    }
  }
}

try {
  const browser = await chromium.launch({
    executablePath: CHROMIUM,
    headless: true,
    args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"],
  });
  const pageErrors = [];
  const openPage = async (viewport) => {
    const pg = await browser.newPage({ viewport });
    pg.on("pageerror", (error) => pageErrors.push(String(error)));
    if (SIMULATE_URLS_READ) {
      await pg.route("**/output/graph.min.json", async (route) => {
        const served = JSON.parse(fs.readFileSync(path.join(ROOT, "output", "graph.min.json"), "utf8"));
        stampUrls(served);
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(served) });
      });
    }
    await pg.goto(`http://127.0.0.1:${PORT}/index.html`, { waitUntil: "domcontentloaded" });
    await pg.waitForFunction(
      () => window.__bureaucracy_ui_loaded__ && (() => { const el = document.getElementById("loading"); return !el || getComputedStyle(el).opacity === "0"; })(),
      null,
      { timeout: 90000 },
    );
    await pg.waitForTimeout(1500);
    // The first-visit "How to read this" modal covers the page until closed.
    if (await pg.locator("#reading-guide.open").count()) {
      await pg.locator("#btn-reading-guide-close").click();
      await pg.waitForTimeout(300);
    }
    return pg;
  };
  let page = await openPage({ width: 1400, height: 900 });
  const text = async (selector) => (await page.locator(selector).first().innerText()).trim();
  const settle = () => page.waitForTimeout(700);
  const selectId = async (id) => {
    await page.evaluate((target) => { window.location.hash = `#node=${encodeURIComponent(target)}`; }, id);
    await settle();
  };

  // ---- the stage: the selection's chain to the root is drawn, lines included ----
  // The panel says what a unit sits under; the 3D stage must be able to show
  // it. A unit selected by link or search is drawn at any zoom, and so must be
  // every unit above it and the line between each pair, or the selection is a
  // dot with nothing leading anywhere. Examples are picked from the served
  // graph by depth, never by id; a unit beneath a replaced one is skipped (the
  // default view hides it), as is a Treasury accounting line.
  {
    const beneathReplaced = (r) => { for (let c = r; c; c = c.parent ? byId.get(String(c.parent.id)) : null) if (c.node.lifecycle === "superseded") return true; return false; };
    const stageable = rows.filter((r) => r.parent && !beneathReplaced(r) && r.node.type !== "Treasury accounting line");
    const isPostRow = (r) => /position|role|office holder/i.test(String(r.node.type || ""));
    const maxDepth = Math.max(...stageable.map((r) => r.depth));
    const stagePicks = [];
    const sample = (list, count) => (count === 1 ? list.slice(Math.floor(list.length / 2), Math.floor(list.length / 2) + 1) : spread(list, count));
    const take = (list, count, why) => { for (const r of sample(list, count)) if (!stagePicks.some((x) => x.node.id === r.node.id)) stagePicks.push({ ...r, why }); };
    take(stageable.filter((r) => r.depth === maxDepth), 2, "deepest");
    take(stageable.filter((r) => r.depth >= 5 && !isPostRow(r)), 2, "deep unit");
    take(stageable.filter((r) => r.depth === 4 && isPostRow(r)), 1, "post at depth 4");
    take(stageable.filter((r) => r.depth === 3 && !isPostRow(r)), 1, "unit at depth 3");
    const stage = await openPage({ width: 1400, height: 900 });
    const chainOf = (id) => stage.evaluate((target) => window.__bureaucracy_lineage_drawn__(target), id);
    const cameraOf = () => stage.evaluate(() => window.__bureaucracy_camera__());
    const summarise = (chain) => ({
      hops: chain.length,
      drawn: chain.filter((h) => h.inScene).length,
      onScreen: chain.filter((h) => h.onScreen).length,
      // A line is owed when it has an end on the screen; one whose two ends are
      // both off screen is not drawn, and need not be.
      lines: chain.filter((h, i) => h.edgeToParent === true && (h.onScreen || (chain[i + 1] && chain[i + 1].onScreen))).length,
      linesExpected: chain.filter((h, i) => h.edgeToParent !== null && (h.onScreen || (chain[i + 1] && chain[i + 1].onScreen))).length,
      ownLine: chain[0] ? chain[0].edgeToParent : null,
    });
    measurements.stage = [];
    for (const r of stagePicks) {
      const n = r.node;
      const label = `stage ${r.why}: ${n.name} (${n.id}, depth ${r.depth})`;
      await stage.evaluate((target) => { window.location.hash = `#node=${encodeURIComponent(target)}`; }, n.id);
      await stage.waitForFunction((target) => (window.__bureaucracy_lineage_drawn__(target) || []).length > 1, n.id, { timeout: 20000 }).catch(() => {});
      await stage.waitForTimeout(2500);
      const record = { id: n.id, depth: r.depth, why: r.why, views: [] };
      const assertChain = async (where) => {
        const chain = await chainOf(n.id);
        const cam = await cameraOf();
        const sum = summarise(chain);
        record.views.push({ where, lod: cam && cam.lodLabel, zoom: cam && Number(cam.zoom).toFixed(3), ...sum });
        check(`${label} — ${where}: the chain reaches the root`, chain.length === r.depth + 1, `${chain.length} hops for depth ${r.depth}`);
        check(`${label} — ${where}: every unit above it is in the scene (drawn, or off the edge of the screen)`, sum.drawn === sum.hops, `${sum.drawn} of ${sum.hops} at ${cam && cam.lodLabel}: ${chain.filter((h) => !h.inScene).map((h) => h.id).join(", ")}`);
        check(`${label} — ${where}: the selection itself is on screen`, chain[0] && chain[0].onScreen === true, JSON.stringify(chain[0]));
        check(`${label} — ${where}: every line of the chain with an end on screen is drawn`, sum.lines === sum.linesExpected, `${sum.lines} of ${sum.linesExpected} lines at ${cam && cam.lodLabel}: missing below ${chain.filter((h, i) => h.edgeToParent === false && (h.onScreen || (chain[i + 1] && chain[i + 1].onScreen))).map((h) => h.id).join(", ")}`);
        check(`${label} — ${where}: the selection's own line to its parent is drawn`, sum.ownLine === true, `edgeToParent ${sum.ownLine} at ${cam && cam.lodLabel}`);
      };
      await assertChain("as selected");
      // Pull back with the wheel until the page reports a far tier (or the zoom floor).
      await stage.mouse.move(632, 470);
      for (let i = 0; i < 40; i += 1) {
        const cam = await cameraOf();
        if (cam && /Cosmic|Branch/i.test(String(cam.lodLabel || ""))) break;
        await stage.mouse.wheel(0, 500);
        await stage.waitForTimeout(250);
      }
      await stage.waitForTimeout(2200);
      await assertChain("pulled back");
      const far = record.views[record.views.length - 1];
      check(`${label} — pulled back: the whole chain is on screen, with every line`, far.onScreen === far.hops && far.lines === far.hops - 1, JSON.stringify(far));
      check(`${label} — the pull-back reached a far tier`, /Cosmic|Branch/i.test(String(far.lod || "")), `stopped at ${far.lod}`);
      measurements.stage.push(record);
      // Back in, so the next example starts from a near view.
      for (let i = 0; i < 12; i += 1) { await stage.mouse.wheel(0, -500); await stage.waitForTimeout(120); }
    }
    await stage.close();
  }
  if (args.includes("--only-stage")) throw STAGE_ONLY_DONE;

  for (const r of picked) {
    const { node: n, parent: p } = r;
    const label = `${r.why}: ${n.name} (${n.id})`;
    await selectId(n.id);
    const shown = await text("#info-name");
    check(`${label} — the node opens`, shown === n.name, `panel shows ${JSON.stringify(shown)}`);
    const rowVisible = await page.locator("#info-sits-under").isVisible();
    check(`${label} — the Sits under row is shown`, rowVisible, "row hidden");
    if (!rowVisible) continue;
    const parentName = (await page.locator("#btn-sits-under-parent").innerText()).trim();
    check(`${label} — the row names the tree parent`, parentName === p.name, `${JSON.stringify(parentName)} vs ${JSON.stringify(p.name)}`);
    const typeText = await text("#sits-under-parent-type");
    check(`${label} — the row gives the parent's type`, p.type ? typeText.toLowerCase().includes(String(p.type).toLowerCase()) : true, typeText);
    // The sentence: inside the row, and the same element the smoke check reads.
    const sentence = await text("#info-sits-under #verification-placement");
    const expected = expectation(n, p);
    for (const re of expected.must) check(`${label} — sentence matches ${re}`, re.test(sentence), sentence);
    for (const re of expected.never) check(`${label} — sentence must not match ${re}`, !re.test(sentence), sentence);
    // Claim words on any node whose fields do not support a listing.
    if (n.placementVerified !== true) {
      check(`${label} — no "lists it" on a node with no listing`, !/\blists it\b/.test(sentence), sentence);
      check(`${label} — no "verified" on a node with no listing`, !/verified/i.test(sentence), sentence);
    }
    // placementUrlsRead: named as links where the data carries it; not invented where it does not.
    panelSentences.set(String(n.id), sentence);
    if (expected.state === "not_listed" || (expected.state === "superseded" && n.placementVerified === false)) {
      const urls = Array.isArray(n.placementUrlsRead) ? n.placementUrlsRead : [];
      const hrefs = await page.locator("#info-sits-under #verification-placement a").evaluateAll((els) => els.map((e) => e.href));
      if (urls.length) {
        for (const u of urls) check(`${label} — names the page read: ${u}`, hrefs.includes(new URL(u).href), JSON.stringify(hrefs));
      } else {
        check(`${label} — names no page the data does not carry`, hrefs.length === 0 && !/pages? read:/.test(sentence), JSON.stringify(hrefs));
      }
    }
    // The lineage: one mark per hop above the root, each from that hop's own fields.
    const chain = [];
    for (let c = r; c; c = c.parent ? byId.get(String(c.parent.id)) : null) chain.unshift(c);
    const crumbCount = await page.locator("#bc-items .bc-item").count();
    check(`${label} — one crumb per hop`, crumbCount === chain.length, `${crumbCount} crumbs for ${chain.length} hops`);
    const marks = await page.locator("#bc-items .bc-item .bc-mark").evaluateAll((els) => els.map((e) => ({ glyph: e.textContent, title: e.title, aria: e.getAttribute("aria-label") })));
    check(`${label} — a mark on every hop but the root`, marks.length === chain.length - 1, `${marks.length} marks`);
    marks.forEach((m, i) => {
      const hop = chain[i + 1];
      // A count that does not match must be a recorded failure, not a crash that
      // ends every remaining example.
      if (!hop) {
        check(`${label} — mark ${i + 1} has a hop to compare with`, false, `${marks.length} marks for ${chain.length} hops`);
        return;
      }
      check(`${label} — hop ${hop.node.name}: mark is the one its fields give`, m.glyph === markOf(hop.node, hop.parent), `${m.glyph} vs ${markOf(hop.node, hop.parent)}`);
      check(`${label} — hop ${hop.node.name}: mark has a title and aria-label`, Boolean(m.title && m.aria && m.title.length > 8 && m.aria.length > 8), JSON.stringify(m));
    });
    const lineage = await text("#breadcrumb");
    check(`${label} — nothing states the path is verified`, !/verified path|path is verified|verified to the root|fully verified/i.test(lineage), lineage);
    const keyText = await page.locator("#bc-key").innerText().catch(() => "");
    check(`${label} — a one-line key is present`, marks.length === 0 || keyText.length > 10, keyText);
    // One glyph, one meaning: no two meanings share a glyph in the key, and each
    // mark on the path appears in the key with its own title's meaning.
    const keyPairs = keyText.replace(/^Mark = [^:]*:\s*/, "").split("; ").map((e) => e.trim()).filter(Boolean);
    const glyphsInKey = keyPairs.map((e) => e.split(" ")[0]);
    check(`${label} — the key never gives one glyph two meanings`, new Set(glyphsInKey).size === glyphsInKey.length, keyText);
    marks.forEach((m) => check(`${label} — the key carries the meaning of ${m.glyph}`, keyPairs.some((e) => e.startsWith(`${m.glyph} `) && m.title.endsWith(e.slice(m.glyph.length + 1))), `${m.title} | ${keyText}`));
    if (SHOTS && !shotDone.has(r.why)) {
      shotDone.add(r.why);
      await page.screenshot({ path: path.join(SHOTS, `desktop_${r.why}.png`) });
    }

    // Clicking the parent selects it, and its own row names ITS parent.
    await page.locator("#btn-sits-under-parent").click();
    await settle();
    const afterClick = await text("#info-name");
    check(`${label} — clicking the parent selects it`, afterClick === p.name, `${JSON.stringify(afterClick)}`);
    const hash = await page.evaluate(() => window.location.hash);
    check(`${label} — the selection is the parent's id`, hash === `#node=${encodeURIComponent(p.id)}`, hash);
    const grand = byId.get(String(p.id)).parent;
    if (grand) {
      const up = (await page.locator("#btn-sits-under-parent").innerText()).trim();
      check(`${label} — the parent's own row names its parent`, up === grand.name, `${up} vs ${grand.name}`);
    } else {
      check(`${label} — the root shows no Sits under row`, !(await page.locator("#info-sits-under").isVisible()), "row visible on root");
    }
  }

  // The root: no row, and its placement line is back in the verification block.
  await selectId(graphJson.id);
  check("the root has no Sits under row", !(await page.locator("#info-sits-under").isVisible()), "visible");
  const rootLine = await text("#verification-placement");
  check("the root's placement line is still printed", /the root of the graph/.test(rootLine), rootLine);
  // ---- the Directory says the same thing as the panel ----
  await page.locator('.view-switch[data-view="atlas"]').click();
  await page.waitForFunction(() => window.__atlas_loaded__ === true, null, { timeout: 30000 });
  await page.check("#atlas-show-superseded");
  measurements.directoryCompared = {};
  for (const r of picked) {
    if (!reachable(r) || !panelSentences.has(String(r.node.id))) continue;
    const n = r.node;
    const stateName = stateOf(n, r.parent);
    if ((measurements.directoryCompared[stateName] || 0) >= 2) continue;
    const label = `${stateName}: ${n.name} (${n.id}) in the Directory`;
    await page.fill("#atlas-search", n.name);
    await page.waitForTimeout(300);
    const result = page.locator(`#atlas-search-results .atlas-result[data-result-id="${n.id}"]`);
    if (!(await result.count())) {
      check(`${label} — the Directory finds it`, false, "no search result");
      continue;
    }
    await result.first().click();
    await page.waitForTimeout(250);
    const dd = await page.locator("#atlas-detail .detail-row", { has: page.locator("dt", { hasText: /^Placement$/ }) }).locator("dd").first().innerText();
    check(`${label} — the same placement sentence as the panel`, plain(dd) === plain(panelSentences.get(String(n.id))), `directory: ${JSON.stringify(plain(dd))} | panel: ${JSON.stringify(plain(panelSentences.get(String(n.id))))}`);
    measurements.directoryCompared[stateName] = (measurements.directoryCompared[stateName] || 0) + 1;
  }
  for (const k of Object.keys(measurements.states)) {
    if (/^(modifier|verified_in|verified_folded|verified_post|not_listed_with|.* \()/.test(k)) continue;
    const openable = (buckets.get(k) || []).filter(reachable).length;
    if (openable < 2) measurements.states[`${k} (fewer than two the Directory can open: ${openable})`] = openable;
    if (openable >= 2) check(`two ${k} examples were compared in the Directory`, (measurements.directoryCompared[k] || 0) >= 2, `${measurements.directoryCompared[k] || 0}`);
  }
  await page.close();

  // ---- a phone: 390 x 844 ----
  page = await openPage({ width: 390, height: 844 });
  measurements.phone = [];
  const phonePicks = [];
  for (const r of [...picked].sort((a, b) => b.depth - a.depth)) if (!phonePicks.some((x) => x.why === r.why)) phonePicks.push(r);
  for (const r of phonePicks) {
    const n = r.node;
    const label = `phone ${r.why}: ${n.name} (${n.id})`;
    await selectId(n.id);
    const panelOpen = await page.locator("#info-panel.open").count();
    check(`${label} — the panel opens`, panelOpen === 1, "panel closed");
    const geo = await page.evaluate(() => {
      const box = (el) => (el ? el.getBoundingClientRect() : null);
      const type = document.getElementById("sits-under-parent-type");
      const btn = document.getElementById("btn-sits-under-parent");
      const panel = document.getElementById("info-panel");
      const bt = box(btn), ty = box(type);
      return {
        typeBelow: !type || !type.textContent.trim() || (ty.top >= bt.bottom - 1 && ty.left >= bt.left - 1),
        panelFits: panel.scrollWidth <= panel.clientWidth + 1,
        rowFits: !btn || bt.right <= innerWidth + 1,
      };
    });
    check(`${label} — the parent's type sits under its button`, geo.typeBelow, JSON.stringify(geo));
    check(`${label} — nothing in the panel overflows sideways`, geo.panelFits && geo.rowFits, JSON.stringify(geo));
    if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `phone_${r.why}_panel.png`) });
    await page.locator("#info-close").click();
    await page.waitForTimeout(500);
    const lin = await page.evaluate(() => {
      const items = [...document.querySelectorAll("#bc-items .bc-item")];
      const tops = new Set(items.map((e) => Math.round(e.getBoundingClientRect().top)));
      const wrap = document.getElementById("bc-key-wrap");
      const bc = document.getElementById("breadcrumb").getBoundingClientRect();
      return {
        oneRow: tops.size === 1,
        keyClosed: wrap ? !wrap.open : null,
        height: Math.round(bc.height),
        pageFits: document.documentElement.scrollWidth <= innerWidth + 1,
        visible: bc.height > 0 && getComputedStyle(document.getElementById("breadcrumb")).display !== "none",
      };
    });
    check(`${label} — the chips are on one row`, lin.oneRow, JSON.stringify(lin));
    check(`${label} — the key starts closed`, lin.keyClosed === true, JSON.stringify(lin));
    check(`${label} — the lineage is short (under 130px with the key closed)`, lin.visible && lin.height < 130, JSON.stringify(lin));
    check(`${label} — the page does not overflow sideways`, lin.pageFits, JSON.stringify(lin));
    check(`${label} — the unit being read is the last chip, in view`, await page.evaluate(() => { const c = document.querySelectorAll("#bc-items .bc-item"); const last = c[c.length - 1]; const box = document.getElementById("bc-items").getBoundingClientRect(); const l = last.getBoundingClientRect(); return l.right <= box.right + 1; }), "last chip scrolled out of view");
    measurements.phone.push({ why: r.why, height: lin.height });
    if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `phone_${r.why}_lineage.png`) });
    await page.locator("#bc-key-wrap > summary").click();
    await page.waitForTimeout(200);
    const keyOpen = await page.locator("#bc-key").innerText().catch(() => "");
    check(`${label} — the key opens and says what the marks mean`, keyOpen.length > 10, keyOpen);
    if (SHOTS && phonePicks.indexOf(r) === 0) await page.screenshot({ path: path.join(SHOTS, `phone_${r.why}_lineage_key_open.png`) });
    await page.locator("#bc-key-wrap > summary").click();
    await page.waitForTimeout(150);
  }
  check("no page error", pageErrors.length === 0, pageErrors.slice(0, 3).join(" | "));
  measurements.examples = picked.length;
  await browser.close();
} catch (error) {
  if (error !== STAGE_ONLY_DONE) failures.push(`harness: ${error && error.stack ? error.stack.split("\n").slice(0, 4).join(" | ") : error}`);
} finally {
  server.close();
}
console.log(JSON.stringify({ ok: failures.length === 0, failures: failures.slice(0, 200), failureCount: failures.length, measurements }, null, 2));
process.exit(failures.length === 0 ? 0 : 1);
