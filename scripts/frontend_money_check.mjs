#!/usr/bin/env node
/**
 * Where the money goes: hold the Treasury-statement bar to the served graph.
 *
 * For every unit that carries `treasury_sum` (read from the served graph, never
 * a list written here) this selects the unit in the inspector and in the
 * Directory and asserts what the bar shows against `treasury_sum.parts`:
 *
 *   - one segment per part, in print order;
 *   - each segment's label is the part's printed name and amount, formatted
 *     here from the number with its own code (whole dollars, a true minus);
 *   - the sign side is read off the RENDERED geometry, not off an attribute:
 *     a negative part's box lies left of the zero line, a positive one's right;
 *   - widths share one scale (|amount| x k, within rounding), so a segment is
 *     never drawn from an absolute value of the wrong size, nothing overflows
 *     the track, and the net-total marker sits at the published total;
 *   - a part that landed on a child or descendant is a button for that node and
 *     choosing it selects that node; a part that did not is no control;
 *   - nothing is drawn where `treasury_sum` is absent (30 sampled units,
 *     including measured units without the block and units that carry only an
 *     estimate), and ticking "Also show estimated shares" adds no segment.
 *
 * It shares no code with js/ui.js, js/atlas.js or js/moneyBar.js: the expected
 * values are re-derived here from `parts`, `where` and `total` alone.
 *
 *   node scripts/frontend_money_check.mjs [--modules DIR] [--port 8221] [--chromium PATH]
 *
 * Exit 0 when every assertion holds, 1 otherwise; JSON on stdout.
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
const PORT = Number(arg("--port", "8221"));
const CHROMIUM = arg("--chromium", process.env.CHROMIUM_PATH || undefined);
const ONLY = arg("--only", "");
const MODULE_PATHS = [
  ROOT,
  process.cwd(),
  ...(arg("--modules", "") ? [path.resolve(arg("--modules", ""))] : []),
  ...(process.env.NODE_PATH || "").split(path.delimiter).filter(Boolean).map((dir) => path.resolve(dir, "..")),
];
const resolveModule = (name) => require.resolve(name, { paths: MODULE_PATHS });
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
  if (pathname.startsWith("/vendor/")) {
    const vendored = path.join(threeBuild, path.basename(pathname));
    if (!fs.existsSync(vendored)) { res.writeHead(404); return res.end("not found"); }
    res.writeHead(200, { "content-type": "text/javascript" });
    return fs.createReadStream(vendored).pipe(res);
  }
  if (pathname === "/") pathname = "/index.html";
  const file = path.join(ROOT, pathname);
  if (!file.startsWith(ROOT) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) { res.writeHead(404); return res.end("not found"); }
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
const measurements = {};
const check = (name, ok, detail) => { if (!ok) failures.push(`${name}: ${detail}`); };

// Money as the panel prints it, derived here from the number: whole dollars,
// thousands separators, a true minus (U+2212) in front of the dollar sign.
const money = (value) => `${value < 0 ? "\u2212" : ""}$${Math.round(Math.abs(value)).toLocaleString("en-US")}`;
const expectedLabel = (part) => `${part.name} \u2014 ${money(part.amount)}`;

try {
  const browser = await chromium.launch({
    executablePath: CHROMIUM,
    headless: true,
    args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"],
  });
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(String(error)));

  // The graph the page itself is served: the same file the browser reads.
  const served = JSON.parse(await (await fetch(`http://127.0.0.1:${PORT}/output/graph.min.json`)).text());
  const nodes = new Map();
  const depth = new Map();
  const walk = (node, d = 0) => {
    nodes.set(node.id, node);
    depth.set(node.id, d);
    for (const child of node.children || []) walk(child, d + 1);
  };
  walk(served);
  const units = [...nodes.values()].filter((n) => n.treasury_sum && Array.isArray(n.treasury_sum.parts)).filter((n) => !ONLY || n.id === ONLY || n.name === ONLY);
  measurements.units = units.length;
  check("the served graph carries treasury_sum units", units.length > 0, "none");

  await page.goto(`http://127.0.0.1:${PORT}/index.html`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(
    () => window.__bureaucracy_ui_loaded__ && (() => { const el = document.getElementById("loading"); return !el || getComputedStyle(el).opacity === "0"; })(),
    null,
    { timeout: 90000 },
  );
  await page.waitForTimeout(1500);
  if (await page.locator("#reading-guide.open").count()) {
    await page.locator("#btn-reading-guide-close").click();
    await page.waitForTimeout(200);
  }

  const open = async (view, node) => {
    const nameSel = view === "inspector" ? "#info-name" : "#atlas-detail .detail-title";
    await page.evaluate((id) => { window.location.hash = `#node=${encodeURIComponent(id)}`; }, node.id);
    try {
      await page.waitForFunction(([sel, name]) => (document.querySelector(sel)?.textContent || "").trim() === name, [nameSel, node.name], { timeout: 20000 });
    } catch (error) {
      return false;
    }
    await page.waitForTimeout(80);
    return true;
  };

  // Everything the page draws for the open unit, read in one evaluate.
  const readBar = (view) => page.evaluate((scope) => {
    const root = document.querySelector(scope);
    const bar = root && root.querySelector("[data-money-bar]");
    const out = { bars: root ? root.querySelectorAll("[data-money-bar]").length : 0, any: root ? root.querySelectorAll(".money-seg, .money-net, .money-zero, .money-bar").length : 0 };
    if (!bar) return out;
    const track = bar.querySelector(".money-bar-track");
    const t = track.getBoundingClientRect();
    const zero = bar.querySelector(".money-zero");
    const net = bar.querySelector(".money-net");
    out.title = (bar.querySelector(".money-bar-title") || {}).textContent;
    out.track = { left: t.left, right: t.right, width: t.width };
    out.zeroX = zero ? zero.getBoundingClientRect().left + zero.getBoundingClientRect().width / 2 : null;
    out.netX = net ? net.getBoundingClientRect().left + net.getBoundingClientRect().width / 2 : null;
    out.netAria = net ? net.getAttribute("aria-label") : null;
    out.segs = [...bar.querySelectorAll(".money-seg")].map((s) => {
      const r = s.getBoundingClientRect();
      return {
        tag: s.tagName, left: r.left, right: r.right, width: r.width,
        label: s.getAttribute("data-label"), aria: s.getAttribute("aria-label"), title: s.getAttribute("title"),
        selectId: s.getAttribute("data-select-id"), focusable: s.tabIndex >= 0,
      };
    });
    out.notes = (bar.querySelector(".money-bar-notes") || {}).textContent;
    out.text = bar.textContent;
    return out;
  }, view === "inspector" ? "#info-stats" : "#atlas-detail");

  const checkUnit = (view, node, got) => {
    const label = `${view}: ${node.name}`;
    const block = node.treasury_sum;
    const parts = block.parts;
    check(`${label} draws exactly one bar`, got.bars === 1, `${got.bars} bars`);
    if (got.bars !== 1) return;
    check(`${label} has one segment per part`, got.segs.length === parts.length, `${got.segs.length} segments for ${parts.length} parts`);
    if (got.segs.length !== parts.length) return;
    check(`${label} names itself in words`, /Treasury statement/.test(got.title) && /where each landed/.test(got.title), got.title);
    // The scale: pixels per dollar, from the segments themselves.
    const eps = 1.6;
    const sized = parts.map((p, i) => ({ p, s: got.segs[i] })).filter(({ p, s }) => Math.abs(p.amount) > 0 && s.width > 12);
    let k = null;
    if (sized.length) {
      const widest = sized.reduce((a, b) => (b.s.width > a.s.width ? b : a));
      k = widest.s.width / Math.abs(widest.p.amount);
    }
    parts.forEach((part, i) => {
      const seg = got.segs[i];
      check(`${label} part ${i} label`, seg.label === expectedLabel(part), `${JSON.stringify(seg.label)} vs ${JSON.stringify(expectedLabel(part))}`);
      check(`${label} part ${i} hover/focus text starts with its label`, (seg.aria || "").startsWith(expectedLabel(part)) && (seg.title || "").startsWith(expectedLabel(part)), `${seg.aria} | ${seg.title}`);
      check(`${label} part ${i} can take focus`, seg.focusable, "not focusable");
      // The side, from geometry. A negative part lies wholly left of the zero
      // line, a positive part wholly right of it.
      if (part.amount < 0) check(`${label} part ${i} (${money(part.amount)}) is on the negative side`, seg.right <= got.zeroX + eps, `right ${seg.right.toFixed(1)} zero ${got.zeroX.toFixed(1)}`);
      else check(`${label} part ${i} (${money(part.amount)}) is on the positive side`, seg.left >= got.zeroX - eps, `left ${seg.left.toFixed(1)} zero ${got.zeroX.toFixed(1)}`);
      check(`${label} part ${i} stays inside the track`, seg.left >= got.track.left - eps && seg.right <= got.track.right + eps, `seg ${seg.left.toFixed(1)}-${seg.right.toFixed(1)} track ${got.track.left.toFixed(1)}-${got.track.right.toFixed(1)}`);
      if (k !== null && seg.width > 12) check(`${label} part ${i} width follows its signed amount on one scale`, Math.abs(seg.width - k * Math.abs(part.amount)) <= Math.max(eps, seg.width * 0.03), `${seg.width.toFixed(2)}px vs ${(k * Math.abs(part.amount)).toFixed(2)}px`);
      const openable = part.where === "child" || part.where === "descendant";
      if (openable) {
        check(`${label} part ${i} (${part.where}) is a control for ${part.nodeId}`, seg.tag === "BUTTON" && seg.selectId === part.nodeId, `${seg.tag} ${seg.selectId}`);
      } else {
        check(`${label} part ${i} (${part.where}) is not a control`, seg.tag !== "BUTTON" && !seg.selectId, `${seg.tag} ${seg.selectId}`);
      }
    });
    // Two parts on the same node stay two segments, side by side.
    // The net marker is at the published total, on the same scale.
    check(`${label} marks the net total`, got.netX !== null && (got.netAria || "").includes(money(block.total)), String(got.netAria));
    if (k !== null && got.netX !== null && got.zeroX !== null) {
      check(`${label} net marker sits at the published total`, Math.abs(got.netX - (got.zeroX + k * block.total)) <= eps + 1, `marker ${got.netX.toFixed(1)} expected ${(got.zeroX + k * block.total).toFixed(1)}`);
    }
    check(`${label} marker lies inside the track`, got.netX >= got.track.left - 1 && got.netX <= got.track.right + 1, `${got.netX} in ${got.track.left}-${got.track.right}`);
    // The words: toNoNode is never "not attributed"; that phrase appears only
    // when the arithmetic gap is non-zero.
    const gap = Math.abs(block.notAttributed) > 0.005;
    check(`${label} says "Not attributed" only for an arithmetic gap`, /Not attributed/.test(got.text) === gap, `gap ${block.notAttributed}`);
    check(`${label} draws no estimate`, !/\u2248|hatch/i.test(got.text) && got.segs.every((s) => s.label && !/estimate/i.test(s.label)), got.text.slice(0, 120));
  };

  // A real pointer click where the segment is wide enough to be hit by one;
  // otherwise the element's own click, since a segment a fraction of a pixel
  // wide is reached by keyboard (its widened hit area is shared with neighbours).
  const pressSegment = async (scope, idx, width) => {
    const loc = page.locator(`${scope} .money-seg[data-part-index="${idx}"]`);
    if (width > 12) await loc.click();
    else await loc.evaluate((el) => el.click());
  };

  // 1. Inspector.
  const firstControl = (node) => node.treasury_sum.parts.findIndex((p) => (p.where === "child" || p.where === "descendant") && nodes.has(p.nodeId));
  let opened = 0;
  let clicked = 0;
  for (const node of units) {
    if (!(await open("inspector", node))) { check(`inspector: ${node.name} opens`, false, "the panel did not show this unit"); continue; }
    opened += 1;
    const got = await readBar("inspector");
    checkUnit("inspector", node, got);
    const idx = firstControl(node);
    if (idx >= 0 && got.segs && got.segs[idx]) {
      const target = nodes.get(node.treasury_sum.parts[idx].nodeId);
      await pressSegment("#info-stats", idx, got.segs[idx].width);
      let ok = true;
      try {
        await page.waitForFunction((name) => (document.querySelector("#info-name")?.textContent || "").trim() === name, target.name, { timeout: 15000 });
      } catch (error) { ok = false; }
      clicked += 1;
      check(`inspector: ${node.name}: choosing part ${idx} selects ${target.name}`, ok, `panel shows ${await page.locator("#info-name").first().innerText()}`);
    }
  }
  measurements.inspectorOpened = opened;
  measurements.inspectorSelectionClicks = clicked;

  // 2. Nothing where treasury_sum is absent: 30 units, spread over the kinds.
  const without = [...nodes.values()].filter((n) => !n.treasury_sum && n.id !== served.id);
  const pick = (list, n) => { const out = []; const step = Math.max(1, Math.floor(list.length / n)); for (let i = 0; i < list.length && out.length < n; i += step) out.push(list[i]); return out; };
  const measuredWithout = without.filter((n) => n.cost_status === "official" && !/receipts/i.test(String(n.synthetic || "")) && !/accounting line/i.test(n.type || ""));
  const receiptsLines = without.filter((n) => /accounting line/i.test(n.type || ""));
  const allocated = without.filter((n) => n.cost_status === "allocated" && (depth.get(n.id) || 0) <= 5);
  const posts = without.filter((n) => n.cost_validation === "post_is_not_a_budget_unit" && (depth.get(n.id) || 0) <= 5);
  const sample = [...pick(measuredWithout, 8), ...pick(receiptsLines, 4), ...pick(allocated, 12), ...pick(posts, 6)];
  const seenIds = new Set();
  const sampleUnique = sample.filter((n) => (seenIds.has(n.id) ? false : (seenIds.add(n.id), true)));
  measurements.withoutBlockSampled = sampleUnique.length;
  measurements.withoutBlockKinds = { measuredWithout: measuredWithout.length, receiptsLines: receiptsLines.length, allocated: allocated.length, posts: posts.length };
  check("sampled at least 30 units without treasury_sum", sampleUnique.length >= 30, String(sampleUnique.length));
  // One estimate-bearing unit: a parent of estimated children, with the box ticked below.
  const estimateOnly = allocated.filter((n) => (n.children || []).length).slice(0, 2);
  for (const node of sampleUnique.concat(estimateOnly.filter((n) => !seenIds.has(n.id)))) {
    if (!(await open("inspector", node))) { check(`inspector: ${node.name} opens`, false, "the panel did not show this node"); continue; }
    const got = await readBar("inspector");
    check(`inspector: ${node.name} (no treasury_sum) draws nothing`, got.any === 0, `${got.any} bar elements`);
  }

  // 3. The estimate box adds nothing to a bar and puts a bar on no other unit.
  const setBox = (on) => page.evaluate((want) => {
    const label = [...document.querySelectorAll("#verification-toggles label")].find((l) => /Also show estimated shares/i.test(l.textContent || ""));
    const box = label && label.querySelector("input");
    if (!box) return false;
    if (box.checked !== want) box.click();
    return box.checked === want;
  }, on);
  check("the estimate box exists and ticks", await setBox(true), "no such box");
  await page.waitForTimeout(300);
  const withEstimates = units.filter((n) => n.treasury_sum.estimatedChildren.length).slice(0, 6);
  measurements.estimateTickedUnits = withEstimates.length;
  for (const node of withEstimates) {
    if (!(await open("inspector", node))) { check(`inspector (estimates on): ${node.name} opens`, false, "no"); continue; }
    const got = await readBar("inspector");
    check(`inspector (estimates on): ${node.name} still one segment per part`, got.bars === 1 && got.segs.length === node.treasury_sum.parts.length, `${got.segs && got.segs.length} segments`);
    check(`inspector (estimates on): ${node.name} says estimated shares are not drawn`, /not drawn/.test(got.notes || ""), got.notes);
  }
  for (const node of estimateOnly) {
    if (!(await open("inspector", node))) continue;
    const got = await readBar("inspector");
    check(`inspector (estimates on): ${node.name} carrying only an estimate draws nothing`, got.any === 0, `${got.any}`);
  }
  await setBox(false);

  // 4. Directory.
  await page.locator('.view-switch[data-view="atlas"]').click();
  await page.waitForFunction(() => window.__atlas_loaded__ === true, null, { timeout: 30000 });
  await page.waitForTimeout(300);
  let atlasOpened = 0;
  let atlasClicks = 0;
  const atlasSkipped = [];
  for (const node of units) {
    if ((depth.get(node.id) || 0) > 6) { atlasSkipped.push(node.name); continue; }
    if (!(await open("atlas", node))) { check(`directory: ${node.name} opens`, false, "the detail did not show this unit"); continue; }
    atlasOpened += 1;
    const got = await readBar("atlas");
    checkUnit("directory", node, got);
    const idx = firstControl(node);
    if (idx >= 0 && got.segs && got.segs[idx] && got.segs[idx].tag === "BUTTON") {
      const target = nodes.get(node.treasury_sum.parts[idx].nodeId);
      await pressSegment("#atlas-detail", idx, got.segs[idx].width);
      let ok = true;
      try {
        await page.waitForFunction((name) => (document.querySelector("#atlas-detail .detail-title")?.textContent || "").trim() === name, target.name, { timeout: 15000 });
      } catch (error) { ok = false; }
      atlasClicks += 1;
      check(`directory: ${node.name}: choosing part ${idx} selects ${target.name}`, ok, `detail shows ${await page.locator("#atlas-detail .detail-title").first().innerText()}`);
    }
  }
  measurements.directoryOpened = atlasOpened;
  measurements.directorySelectionClicks = atlasClicks;
  measurements.directorySkippedDeeperThanSix = atlasSkipped;
  for (const node of pick(sampleUnique.filter((n) => (depth.get(n.id) || 0) <= 6), 12)) {
    if (!(await open("atlas", node))) continue;
    const got = await readBar("atlas");
    check(`directory: ${node.name} (no treasury_sum) draws nothing`, got.any === 0, `${got.any}`);
  }

  check("no page errors", pageErrors.length === 0, pageErrors.join(" | "));
  await browser.close();
} catch (error) {
  failures.push(`harness: ${error && error.stack ? error.stack : error}`);
} finally {
  server.close();
}
console.log(JSON.stringify({ ok: failures.length === 0, failures, measurements }, null, 2));
process.exit(failures.length === 0 ? 0 : 1);
