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
 *   node scripts/frontend_lineage_check.mjs [--modules DIR] [--port 8211] [--chromium PATH] [--per-state 3] [--simulate-urls-read]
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
const measurements = { states: {} };
const check = (name, ok, detail) => {
  if (!ok) failures.push(`${name}: ${detail}`);
};
const PER_STATE = Number(arg("--per-state", "3"));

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
const hasSources = (n) => Array.isArray(n.sourceUrls) && n.sourceUrls.length > 0;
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
    if (!k && !hasSources(p)) return "uncheckable_unsourced_parent";
    return "uncheckable_other";
  }
  return "nothing";
}
// What a hop's mark must be (glyph), from the same fields.
function markOf(n, p) {
  if (n.placementDirectoryDisagreement && typeof n.placementDirectoryDisagreement === "object") return "≠";
  const s = stateOf(n, p);
  if (!s.startsWith("verified") && n.placementDirectoryAncestor && typeof n.placementDirectoryAncestor === "object") return "↑";
  if (s.startsWith("verified")) return "✓";
  if (s === "not_listed") return "○";
  if (s.startsWith("uncheckable")) return "◇";
  if (s === "superseded") return "†";
  if (s === "receipts" || s === "accounting_line") return "Σ";
  if (s.startsWith("post_")) return "·";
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
      must.push(/^Placement: (its parent's official page|the same page read above) lists it/);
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
      must.push(/^Placement: not claimed — the document named above/);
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
    case "uncheckable_unsourced_parent":
      must.push(/^Placement: could not be checked — its parent is a curated grouping with no official page of its own/);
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
for (const [k, list] of [...buckets].sort()) {
  measurements.states[k] = list.length;
  if (list.length < 2) measurements.states[`${k} (fewer than two in the data)`] = list.length;
  for (const r of spread(list, PER_STATE)) if (!picked.some((x) => x.node.id === r.node.id)) picked.push({ ...r, why: k });
}

try {
  const browser = await chromium.launch({
    executablePath: CHROMIUM,
    headless: true,
    args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"],
  });
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(String(error)));
  if (SIMULATE_URLS_READ) {
    await page.route("**/output/graph.min.json", async (route) => {
      const served = JSON.parse(fs.readFileSync(path.join(ROOT, "output", "graph.min.json"), "utf8"));
      stampUrls(served);
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(served) });
    });
  }
  await page.goto(`http://127.0.0.1:${PORT}/index.html`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(
    () => window.__bureaucracy_ui_loaded__ && (() => { const el = document.getElementById("loading"); return !el || getComputedStyle(el).opacity === "0"; })(),
    null,
    { timeout: 90000 },
  );
  await page.waitForTimeout(1500);
  // The first-visit "How to read this" modal covers the page until closed.
  if (await page.locator("#reading-guide.open").count()) {
    await page.locator("#btn-reading-guide-close").click();
    await page.waitForTimeout(300);
  }
  const text = async (selector) => (await page.locator(selector).first().innerText()).trim();
  const settle = () => page.waitForTimeout(700);
  const selectId = async (id) => {
    await page.evaluate((target) => { window.location.hash = `#node=${encodeURIComponent(target)}`; }, id);
    await settle();
  };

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
    check(`${label} — the row gives the parent's type`, p.type ? typeText.includes(String(p.type)) : true, typeText);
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
    if (expected.state === "not_listed") {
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
      check(`${label} — hop ${hop.node.name}: mark is the one its fields give`, m.glyph === markOf(hop.node, hop.parent), `${m.glyph} vs ${markOf(hop.node, hop.parent)}`);
      check(`${label} — hop ${hop.node.name}: mark has a title and aria-label`, Boolean(m.title && m.aria && m.title.length > 8 && m.aria.length > 8), JSON.stringify(m));
    });
    const lineage = await text("#breadcrumb");
    check(`${label} — nothing states the path is verified`, !/verified path|path is verified|verified to the root|fully verified/i.test(lineage), lineage);
    const keyText = await page.locator("#bc-key").innerText().catch(() => "");
    check(`${label} — a one-line key is present`, marks.length === 0 || keyText.length > 10, keyText);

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
  check("no page error", pageErrors.length === 0, pageErrors.slice(0, 3).join(" | "));
  measurements.examples = picked.length;
  await browser.close();
} catch (error) {
  failures.push(`harness: ${error && error.stack ? error.stack.split("\n").slice(0, 4).join(" | ") : error}`);
} finally {
  server.close();
}
console.log(JSON.stringify({ ok: failures.length === 0, failures: failures.slice(0, 60), failureCount: failures.length, measurements }, null, 2));
process.exit(failures.length === 0 ? 0 : 1);
