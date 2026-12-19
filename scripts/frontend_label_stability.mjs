#!/usr/bin/env node
/**
 * Do text labels appear and disappear when they should not?
 *
 * The other stability check watches NODES. This one watches the text badges:
 * node-name badges (brood), cluster badges, halo labels and the Whole lens's
 * captions, through `window.__bureaucracy_label_probe__`, which says for every
 * label candidate of the last label pass whether it is shown and, if not, why
 * (chrome, another label, the brood's context box, behind the camera, past
 * the brood pool), plus whether the node it names is drawn and where it sits.
 *
 * A LABEL REVERSAL is counted only when a label goes shown -> hidden -> shown
 * (or hidden -> shown -> hidden) with both changes within 600 ms while the node
 * it names stays DRAWN and INSIDE the viewport (5% margin) on every sampled
 * pass from before the first change to after the second. A label whose node
 * left the screen, was culled, was clustered or stopped being drawn is not
 * label flicker and is never counted (an earlier node probe made that mistake
 * and blamed the wrong code: docs/BURN_PLAN_2026-12-19.md).
 *
 * Also asserted on every sampled pass: no two shown labels overlap each other
 * and none overlaps a page panel; the selected node's label is never hidden
 * while its node is drawn.
 *
 * Scenarios: boot (nothing opened), broods (Executive Branch, Cabinet and two
 * departments opened by click + Expand), depth4 (the left rail's depth button
 * 4), whole (key 5), each at 1400x900 and at 390x844 with touch.
 * Phases: still (5 s), zoomOut, orbit, zoomIn, then the camera distance
 * wobbling +-2% and +-8% (the zoom target nudged alternately each side of a
 * resting point every ~110 ms, as a trackpad does) at the resting point and,
 * outside Whole, at the three tier-boundary distances 900, 500 and 250.
 *
 * Software rendering: frames take 20-200 ms here, so this cannot measure 60 fps
 * behaviour. A label can flip at most once per frame, so at 60 fps the same
 * oscillation would be more frequent, not less.
 *
 *   node scripts/frontend_label_stability.mjs --modules <dir with node_modules> \
 *        [--chromium /path/to/chrome] [--port 8271] [--scenarios boot,broods,depth4,whole]
 *        [--viewports desktop,phone] [--out file.json] [--quick]
 *
 * Prints JSON; "ok": true is the pass. Exit code 1 when not ok.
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
const PORT = Number(arg("--port", "8271"));
const CHROMIUM = arg("--chromium", process.env.CHROMIUM_PATH || undefined);
const QUICK = args.includes("--quick");
const WANT = arg("--scenarios", "boot,broods,depth4,whole").split(",");
const VIEWPORTS = arg("--viewports", "desktop,phone").split(",");
const OUT = arg("--out", "");
const SHOTS = arg("--shots", ""); // a directory: one screenshot per scenario, taken before the phases
const ONLY_PHASES = arg("--phases", "") ? arg("--phases", "").split(",") : null;
// Bounds the check holds the build to, per phase (set from the measurements in
// docs/LABEL_STABILITY_FINDINGS.md): none at rest or under a +-2% wobble; a
// few in a +-8% wobble or a sweep, where a label can genuinely cross a panel.
const MAX_REVERSALS = { still: 0, wobble2: 0, wobble8: Number(arg("--max-wobble8", "2")), sweep: Number(arg("--max-sweep", "8")) };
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
  console.error("Install playwright-core and three@0.160.1 (or pass --modules <dir containing node_modules>).");
  process.exit(2);
}

const MIME = { ".html": "text/html", ".js": "text/javascript", ".json": "application/json", ".css": "text/css", ".csv": "text/csv" };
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

const graphJson = JSON.parse(fs.readFileSync(path.join(ROOT, "output", "graph.json"), "utf8"));
const flat = [];
const walk = (node, depth = 0) => { node.__depth = depth; flat.push(node); for (const c of node.children || []) walk(c, depth + 1); };
walk(graphJson);
const execBranch = flat.find((n) => n.__depth === 1 && n.name === "Executive Branch");
const cabinet = (execBranch?.children || []).find((n) => /^The Cabinet/.test(n.name));
const departments = (cabinet?.children || []).filter((n) => (n.children || []).length >= 4);

// In the page: samples once per label pass.
const RECORDER = () => {
  const S = { on: false };
  window.__lab = S;
  const WINDOW_MS = 600;
  const inView = (x, y, z, w, h) => z > -1 && z < 1 && x >= -0.05 * w && x <= 1.05 * w && y >= -0.05 * h && y <= 1.05 * h;
  const hit = (a, b) => !(a.r < b.l || a.l > b.r || a.b < b.t || a.t > b.b);
  let lastPass = -1;
  const tick = () => {
    requestAnimationFrame(tick);
    if (!S.on) return;
    const p = window.__bureaucracy_label_probe__?.();
    if (!p) return;
    S.frames += 1;
    if (p.pass === lastPass) return;
    lastPass = p.pass;
    const now = performance.now();
    const w = window.innerWidth, h = window.innerHeight;
    S.passes += 1;
    const seen = new Set();
    let shown = 0;
    const shownBoxes = [];
    for (const L of p.labels) {
      const key = `${L.kind}:${L.id}`;
      seen.add(key);
      S.everSeen.add(key);
      if (L.shown) { shown += 1; shownBoxes.push(L); }
      const ok = L.drawn && inView(L.x, L.y, L.z, w, h) && L.cause !== "behind";
      let rec = S.recs.get(key);
      if (!rec) { rec = { prevShown: null, prevOk: false, bad: -1e9, last: null, flips: 0, reversals: 0 }; S.recs.set(key, rec); }
      if (!ok) rec.bad = now;
      if (ok && rec.prevOk && rec.prevShown !== null && L.shown !== rec.prevShown) {
        rec.flips += 1;
        S.flips += 1;
        const ev = { t: now, dir: L.shown ? 1 : -1, cause: L.shown ? rec.prevCause : L.cause };
        if (rec.last && now - rec.last.t <= WINDOW_MS && rec.bad < rec.last.t - 1) {
          rec.reversals += 1;
          S.reversals += 1;
          const hideCause = ev.dir === -1 ? ev.cause : rec.last.cause;
          S.byCause[hideCause] = (S.byCause[hideCause] || 0) + 1;
        }
        rec.last = ev;
      }
      rec.prevShown = L.shown; rec.prevOk = ok; rec.prevCause = L.cause;
      if (L.selected && !L.shown && L.drawn) { S.selectedHiddenBy[L.cause] = (S.selectedHiddenBy[L.cause] || 0) + 1; if (L.cause !== "chrome" && L.cause !== "behind") S.selectedHidden += 1; }
      if (L.kind === "brood" && !L.shown && L.drawn && L.cause !== "nosprite" && L.cause !== "behind") S.broodHidden += 1;
    }
    for (const [key, rec] of S.recs) {
      if (!seen.has(key)) { rec.bad = now; rec.prevOk = false; rec.prevShown = null; }
    }
    S.shown.push(shown);
    // The invariant: no two shown labels overlap each other or a panel.
    for (let i = 0; i < shownBoxes.length; i += 1) {
      for (let j = i + 1; j < shownBoxes.length; j += 1) {
        if (hit(shownBoxes[i], shownBoxes[j])) {
          S.overlapLabel += 1;
          if (S.overlapExamples.length < 4) S.overlapExamples.push(`${shownBoxes[i].kind}:${shownBoxes[i].id} x ${shownBoxes[j].kind}:${shownBoxes[j].id}`);
        }
      }
      for (const c of p.chrome) {
        if (hit(shownBoxes[i], c)) {
          S.overlapChrome += 1;
          if (S.overlapExamples.length < 4) S.overlapExamples.push(`${shownBoxes[i].kind}:${shownBoxes[i].id} x chrome`);
        }
      }
    }
  };
  requestAnimationFrame(tick);
  S.start = (label) => Object.assign(S, {
    on: true, label, frames: 0, passes: 0, recs: new Map(), everSeen: new Set(), shown: [], flips: 0, reversals: 0, byCause: {},
    overlapLabel: 0, overlapChrome: 0, overlapExamples: [], selectedHidden: 0, selectedHiddenBy: {}, broodHidden: 0,
  });
  S.stop = () => {
    S.on = false;
    const sorted = S.shown.slice().sort((a, b) => a - b);
    const worst = [];
    let reversing = 0, flipping = 0, worstFlips = 0;
    for (const [key, rec] of S.recs) {
      if (rec.reversals) { reversing += 1; worst.push({ label: key, reversals: rec.reversals, flips: rec.flips }); }
      if (rec.flips) flipping += 1;
      worstFlips = Math.max(worstFlips, rec.flips);
    }
    worst.sort((a, b) => b.reversals - a.reversals);
    return {
      phase: S.label, passes: S.passes, labelsEver: S.everSeen.size,
      shownMedian: sorted.length ? sorted[Math.floor(sorted.length / 2)] : 0, shownMax: sorted.length ? sorted[sorted.length - 1] : 0,
      flips: S.flips, flippingLabels: flipping, worstLabelFlips: worstFlips,
      reversals: S.reversals, reversingLabels: reversing, reversalCauses: S.byCause, worst: worst.slice(0, 5),
      overlapLabelLabel: S.overlapLabel, overlapLabelChrome: S.overlapChrome, overlapExamples: S.overlapExamples,
      selectedLabelHiddenByOtherLabel: S.selectedHidden, selectedLabelHiddenBy: S.selectedHiddenBy, broodLabelHiddenWhileDrawn: S.broodHidden,
    };
  };
};

const browser = await chromium.launch({
  executablePath: CHROMIUM, headless: true,
  args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"],
});

async function boot(viewport, touch = false) {
  const context = await browser.newContext({ viewport, hasTouch: touch, isMobile: touch, deviceScaleFactor: 1 });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("crash", () => errors.push("PAGE CRASH"));
  page.on("console", (m) => { if (m.type() === "error") errors.push("console: " + m.text().slice(0, 160)); });
  await page.goto(`http://127.0.0.1:${PORT}/index.html`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(
    () => window.__bureaucracy_ui_loaded__ && (() => { const el = document.getElementById("loading"); return !el || getComputedStyle(el).opacity === "0"; })(),
    null, { timeout: 120000 });
  await page.waitForTimeout(1500);
  await page.evaluate(() => document.getElementById("btn-reading-guide-close")?.click());
  await page.waitForTimeout(800);
  await page.evaluate(RECORDER);
  const drain = async () => {
    await page.waitForTimeout(1200);
    await page.waitForFunction(() => (window.__bureaucracy_pending_expansions__?.() ?? 0) === 0, null, { timeout: 120000 });
    await page.waitForTimeout(QUICK ? 1500 : 4000);
  };
  await drain();
  return { page, errors, drain, context };
}

const centre = (vp) => ({ x: vp.width < 700 ? vp.width / 2 : 632, y: vp.width < 700 ? vp.height / 2 : 470 });
async function settleZoom(page, ms = 12000) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    const c = await page.evaluate(() => window.__bureaucracy_camera__());
    if (Math.abs(c.zoom - c.targetZoom) / c.targetZoom < 0.01) return;
    await page.waitForTimeout(150);
  }
}
const wheelTo = async (page, vp, totalDelta, steps, pause = 35) => {
  const c = centre(vp);
  await page.mouse.move(c.x, c.y);
  for (let i = 0; i < steps; i += 1) { await page.mouse.wheel(0, totalDelta / steps); await page.waitForTimeout(pause); }
  await settleZoom(page);
};
const orbit = async (page, vp, dx, dy, steps = 40, pause = 35) => {
  const c = centre(vp);
  await page.mouse.move(c.x, c.y); await page.mouse.down();
  for (let i = 1; i <= steps; i += 1) { await page.mouse.move(c.x + (dx * i) / steps, c.y + (dy * i) / steps); await page.waitForTimeout(pause); }
  await page.mouse.up();
  await page.waitForTimeout(600);
};
async function pinch(page, vp, cdp, factor, steps = 60, pause = 35) {
  const c = centre(vp);
  const spread0 = 30;
  const pts = (s) => [{ x: c.x - s / 2, y: c.y, id: 1 }, { x: c.x + s / 2, y: c.y, id: 2 }];
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: pts(spread0) });
  for (let i = 1; i <= steps; i += 1) {
    await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: pts(spread0 * Math.pow(factor, i / steps)) });
    await page.waitForTimeout(pause);
  }
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await settleZoom(page);
}
// The zoom target nudged alternately +frac and -frac around z0, every ~110 ms.
async function wobble(page, vp, frac, ms) {
  const c = centre(vp);
  await page.mouse.move(c.x, c.y);
  const z0 = (await page.evaluate(() => window.__bureaucracy_camera__())).targetZoom;
  const t0 = Date.now();
  for (let i = 0; Date.now() - t0 < ms; i += 1) {
    const cam = await page.evaluate(() => window.__bureaucracy_camera__());
    const want = z0 * (i % 2 === 0 ? 1 + frac : 1 / (1 + frac));
    await page.mouse.wheel(0, -Math.log(want / cam.targetZoom) / 0.0015);
    await page.waitForTimeout(110);
  }
  await page.waitForTimeout(600);
}
async function goToDistance(page, vp, distance) {
  const cam = await page.evaluate(() => window.__bureaucracy_camera__());
  let left = -Math.log((280 / distance) / cam.targetZoom) / 0.0015;
  const c = centre(vp);
  await page.mouse.move(c.x, c.y);
  while (Math.abs(left) > 1) { const d = Math.max(-240, Math.min(240, left)); await page.mouse.wheel(0, d); left -= d; await page.waitForTimeout(30); }
  await settleZoom(page);
}

async function clickNode(page, id, touch) {
  const where = await page.evaluate((nodeId) => window.__bureaucracy_node_screen__(nodeId), id);
  if (!where || !where.drawn) return false;
  if (touch) await page.touchscreen.tap(where.screen.x, where.screen.y); else await page.mouse.click(where.screen.x, where.screen.y);
  return true;
}
async function openBroods(env, touch) {
  const { page, drain } = env;
  const opened = [];
  let deptsOpened = 0;
  for (const node of [execBranch, cabinet, ...departments.slice(0, 8)]) {
    if (!node || deptsOpened >= 2 && departments.includes(node)) continue;
    const ok = await clickNode(page, node.id, touch);
    if (departments.includes(node) && ok) deptsOpened += 1;
    if (!ok) { opened.push({ name: node.name, clicked: false }); continue; }
    await page.waitForTimeout(500);
    const pressed = await page.evaluate(() => { const b = document.getElementById("btn-expand"); if (b && !b.disabled) { b.click(); return true; } return false; });
    await drain();
    opened.push({ name: node.name, clicked: ok, expandPressed: pressed });
  }
  return opened;
}

async function phases(env, vp, { touch = false, cdp = null, whole = false } = {}) {
  const { page } = env;
  const out = [];
  const run = async (name, kind, fn) => {
    if (ONLY_PHASES && !ONLY_PHASES.includes(name)) return;
    await page.evaluate((n) => window.__lab.start(n), name);
    await fn();
    await page.waitForTimeout(QUICK ? 600 : 1200);
    const r = await page.evaluate(() => window.__lab.stop());
    r.kind = kind;
    out.push(r);
  };
  const nOut = QUICK ? 40 : 110, nIn = QUICK ? 60 : 160;
  const wob = QUICK ? 2500 : 6000;
  await run("still", "still", () => page.waitForTimeout(QUICK ? 2000 : 5000));
  await run("zoomOut", "sweep", () => touch ? pinch(page, vp, cdp, 0.18, nOut) : wheelTo(page, vp, 1400, nOut));
  await run("orbit", "sweep", () => orbit(page, vp, 260, 90, QUICK ? 20 : 40));
  await run("zoomIn", "sweep", () => touch ? pinch(page, vp, cdp, 14, nIn) : wheelTo(page, vp, -2300, nIn));
  await run("wobble2@rest", "wobble2", () => wobble(page, vp, 0.02, wob));
  await run("wobble8@rest", "wobble8", () => wobble(page, vp, 0.08, wob));
  if (!whole) {
    for (const b of QUICK ? [500] : [900, 500, 250]) {
      await goToDistance(page, vp, b);
      await run(`wobble2@${b}`, "wobble2", () => wobble(page, vp, 0.02, wob));
      await run(`wobble8@${b}`, "wobble8", () => wobble(page, vp, 0.08, wob));
    }
  }
  return out;
}

const scenarios = [];
const failures = [];
const notes = [];
const VPS = { desktop: { width: 1400, height: 900, touch: false }, phone: { width: 390, height: 844, touch: true } };
async function scenario(name, says, vpKey, prepare) {
  const v = VPS[vpKey];
  const vp = { width: v.width, height: v.height };
  const result = { name: `${name}/${vpKey}`, says, viewport: vp, touch: v.touch, phases: [] };
  let env;
  try {
    env = await boot(vp, v.touch);
    const cdp = v.touch ? await env.context.newCDPSession(env.page) : null;
    await prepare(env, result, v.touch);
    if (SHOTS) { fs.mkdirSync(SHOTS, { recursive: true }); await env.page.screenshot({ path: path.join(SHOTS, `${name}-${vpKey}.png`) }); }
    result.phases = await phases(env, vp, { touch: v.touch, cdp, whole: name === "whole" });
    result.pageErrors = env.errors;
  } catch (error) {
    // A browser that dies mid-scenario is a failure of the run, reported, and
    // the scenarios already measured are kept.
    result.runError = String(error).split("\n")[0];
    failures.push(`${result.name}: the run did not finish (${result.runError})`);
  }
  scenarios.push(result);
  try { await env?.context.close(); } catch {}
  if (OUT) fs.writeFileSync(`${OUT}.partial`, JSON.stringify({ failures, scenarios }, null, 1));
}
for (const vpKey of VIEWPORTS) {
  if (WANT.includes("boot")) await scenario("boot", "the boot tree, untouched", vpKey, async () => {});
  if (WANT.includes("broods")) await scenario("broods", "Executive Branch, Cabinet and two departments opened by click + Expand", vpKey, async (env, r, touch) => { r.opened = await openBroods(env, touch); });
  if (WANT.includes("depth4")) await scenario("depth4", "the left rail's depth button 4", vpKey, async (env, r) => {
    await env.page.evaluate(() => document.querySelector('.depth-expand-btn[data-target="4"]').click());
    await env.page.waitForTimeout(2000);
    await env.page.waitForFunction(() => (document.getElementById("btn-expand-all")?.textContent || "") === "Expand All Below", null, { timeout: 300000 });
    await env.drain();
    r.loaded = await env.page.evaluate(() => window.__bureaucracy_loaded_node_ids__().length);
  });
  if (WANT.includes("whole")) await scenario("whole", "the Whole lens (key 5); the sphere turns on its own", vpKey, async (env, r) => {
    await env.page.keyboard.press("5");
    await env.page.waitForTimeout(3000);
    await env.drain();
    r.loaded = await env.page.evaluate(() => window.__bureaucracy_loaded_node_ids__().length);
  });
}

const summary = { reversals: 0, reversingLabels: 0, overlaps: 0, selectedHidden: 0, byKind: {} };
for (const sc of scenarios) {
  for (const ph of sc.phases) {
    summary.reversals += ph.reversals;
    summary.reversingLabels += ph.reversingLabels;
    summary.overlaps += ph.overlapLabelLabel + ph.overlapLabelChrome;
    summary.selectedHidden += ph.selectedLabelHiddenByOtherLabel;
    const k = (summary.byKind[ph.kind] ||= { reversals: 0, reversingLabels: 0, worstLabelFlips: 0 });
    k.reversals += ph.reversals; k.reversingLabels += ph.reversingLabels; k.worstLabelFlips = Math.max(k.worstLabelFlips, ph.worstLabelFlips);
    if (ph.reversals > MAX_REVERSALS[ph.kind]) failures.push(`${sc.name}/${ph.phase}: ${ph.reversals} label reversals (${ph.reversingLabels} labels; ${JSON.stringify(ph.reversalCauses)}) over the bound ${MAX_REVERSALS[ph.kind]}`);
    if (ph.overlapLabelLabel || ph.overlapLabelChrome) failures.push(`${sc.name}/${ph.phase}: shown labels overlap (${ph.overlapLabelLabel} label-label, ${ph.overlapLabelChrome} label-chrome; ${ph.overlapExamples.join("; ")})`);
    // Under Whole the captions are the labels and the selection is incidental, by design.
    if (ph.selectedLabelHiddenByOtherLabel && !/^whole/.test(sc.name)) failures.push(`${sc.name}/${ph.phase}: the selected node's label was hidden (by another label or a wait, not a panel) on ${ph.selectedLabelHiddenByOtherLabel} passes while its node was drawn`);
  }
  if (sc.pageErrors?.length) failures.push(`${sc.name}: page errors ${sc.pageErrors.slice(0, 2).join(" | ")}`);
  if (sc.phases.length && Math.max(...sc.phases.map((p) => p.shownMax)) < 1) notes.push(`${sc.name}: no label was ever shown, so this scenario measures nothing`);
}
const report = { ok: failures.length === 0, failures, notes, summary, scenarios, measurements: scenarios.map((sc) => ({ scenario: sc.name, phases: sc.phases.map((p) => ({ phase: p.phase, shownMedian: p.shownMedian, passes: p.passes, reversals: p.reversals, reversingLabels: p.reversingLabels, worstLabelFlips: p.worstLabelFlips, causes: p.reversalCauses })) })) };
const text = JSON.stringify(report, null, 1);
if (OUT) fs.writeFileSync(OUT, text);
console.log(text);
await browser.close();
server.close();
process.exit(report.ok ? 0 : 1);
