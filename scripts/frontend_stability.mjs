#!/usr/bin/env node
/**
 * Does the picture hold still while the reader moves the camera?
 *
 * The owner reported that zooming out makes nodes "spot in and out". An
 * earlier measurement that counted every node leaving the drawn set as a
 * flicker was wrong: most of those were nodes leaving the SCREEN (frustum
 * culling), which nobody perceives as blinking. This check records, per
 * animation frame and per node, whether the node is drawn and, when it is
 * not, WHY (the renderer's own order of decision: unloaded, tier, cluster,
 * culled, cap), through `window.__bureaucracy_visibility_probe__`.
 *
 * A REVERSAL counts only when the hiding cause is not `culled` AND the
 * node's projected centre was inside the viewport (5% margin) on both frames
 * of the change, and only when it changes direction: a node that is revealed
 * once by a tier is the tier working; a node that is revealed, hidden and
 * revealed again while the reader moves one way is the defect.
 *
 * Scenarios (each states what it contains in the output):
 *   boot       the tree as it loads, untouched
 *   broods     the Executive Branch, the Cabinet and up to two departments
 *              opened by clicking each and pressing Expand (not "Expand All
 *              Below"). It NOTES, and does not assert, whether any cluster was
 *              active: every reader path marks what it opens as reader-opened,
 *              which exempts it from clustering and the density cap, so none
 *              ever is (see notes in the output)
 *   depth      the left rail's depth button 5: ~3,800 nodes loaded in one go
 *   whole      the Whole lens
 *   reduced    the depth scenario with prefers-reduced-motion: reduce emulated
 *   deeplink   a deep node opened through #node=<id>
 *   phone      the broods scenario on a 390x844 touch viewport, zoomed with a
 *              two-finger pinch (one more scenario, not a claim about who
 *              looks at this)
 * Phases in each: zoomOut (slow, to the floor), orbitFar, zoomIn (slow, to
 * Position View), orbitNear, still, and in broods, depth and phone the
 * dither phases: the MEASURED camera distance (280/zoom, read each frame) is
 * driven alternately to boundary*(1-A) and boundary*(1+A) by a closed loop
 * of wheel events, A = 8% and 12%, half-periods of 75 ms (150 ms period), 175 ms (350 ms: the
 * fastest swing the camera's own 7%-a-frame lerp lets a zoom OUT make) and
 * 350 ms (700 ms), at each tier boundary (900, 500, 250). The achieved
 * min/max ratio is recorded and asserted, so a camera that never got there
 * cannot pass. The zoom floor (0.28, distance 1000) caps the 900 boundary at
 * +11.1%; its achieved amplitude is reported as such.
 *
 * What the page dither cannot do (docs/STABILITY_FINDINGS.md, second review):
 * a phase passes its reach test at 85% of the amplitude asked, and the camera's
 * own easing slows the fastest swing to a period of about 800 ms whatever half
 * period is asked. So the bound on tier changes a second cannot fail in the
 * page; the dwell is tested by the model below, which imports the page's own
 * tier chooser from js/lodManager.js. The phase names say what was ASKED.
 *
 * Assertions (every failure is listed in "failures"):
 *   - monotonic phases and the still phases: zero non-cull reversals
 *   - dither at 8%: zero tier changes (the hold is 10%)
 *   - dither at 12%: at most 4 tier changes a second, read from the tier the
 *     page reports, and no node hidden-shown-hidden (or the reverse) inside
 *     0.9 of the dwell
 *   - depth: no more than 65% of one crossing's tier-caused changes in any
 *     100 ms window
 *   - phone (and every scenario): no node hidden by the density cap
 *   - reduced: a crossing happens in one frame (no ramp)
 *
 * Also recorded per phase: the most nodes changing state in one frame (all,
 * and non-cull), the number of drawn nodes under 1.5 CSS px across (candidates
 * for sparkle), the time one tier crossing's reveal takes, and per-frame time.
 *
 *   node scripts/frontend_stability.mjs --modules <dir with node_modules> \
 *        [--chromium /path/to/chrome] [--port 8201] [--scenarios boot,broods]
 *        [--out file.json] [--quick]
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
const PORT = Number(arg("--port", "8201"));
const CHROMIUM = arg("--chromium", process.env.CHROMIUM_PATH || undefined);
const QUICK = args.includes("--quick");
const WANT = arg("--scenarios", "boot,broods,deeplink,depth,phone,reduced").split(",");
const OUT = arg("--out", "");
const ONLY_PHASES = arg("--phases", "") ? arg("--phases", "").split(",") : null;
const WATCH = arg("--watch", "");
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

// The served graph, to pick the nodes to open from the data and not by name alone.
const graphJson = JSON.parse(fs.readFileSync(path.join(ROOT, "output", "graph.json"), "utf8"));
const flat = [];
const walk = (node, depth = 0) => { node.__depth = depth; flat.push(node); for (const c of node.children || []) walk(c, depth + 1); };
walk(graphJson);
const execBranch = flat.find((n) => n.__depth === 1 && n.name === "Executive Branch");
const cabinet = (execBranch?.children || []).find((n) => /^The Cabinet/.test(n.name));
const departments = (cabinet?.children || []).filter((n) => (n.children || []).length >= 4);
const deepTarget = flat.filter((n) => n.__depth >= 5 && (n.children || []).length === 0)[200] || flat.find((n) => n.__depth >= 5);

const RECORDER = (WATCH_ID) => {
  const CAUSES = ["unloaded", "tier", "cluster", "culled", "cap", "other", "drawn"];
  const S = { on: false, label: "", frames: 0, ms: [], last: 0 };
  window.__stab = S;
  const inView = (x, y, z, w, h) => z > -1 && z < 1 && x >= -0.05 * w && x <= 1.05 * w && y >= -0.05 * h && y <= 1.05 * h;
  const tick = () => {
    requestAnimationFrame(tick);
    if (!S.on) return;
    const now = performance.now();
    const p = window.__bureaucracy_visibility_probe__?.();
    if (!p) return;
    const w = window.innerWidth, h = window.innerHeight;
    const cam = window.__bureaucracy_camera__();
    if (S.last) S.ms.push(now - S.last);
    S.last = now;
    const lod = cam.lodLabel;
    if (lod !== S.lod) { S.tiers.push({ frame: S.frames, t: now, from: S.lod, to: lod }); S.lod = lod; }
    let drawn = 0, tiny = 0, tog = 0, togNon = 0, appearsNon = 0;
    let clustered = 0, unprotected = 0;
    const n = p.count;
    const prev = S.prev;
    const same = prev && prev.count === n;
    for (let i = 0; i < n; i += 1) {
      const c = p.cause[i];
      if (c === 6) { drawn += 1; if (p.size[i] < 1.5 && inView(p.x[i], p.y[i], p.z[i], w, h)) tiny += 1; }
      if (c === 2) clustered += 1;
      if (c !== 0 && !p.opened[i] && !p.parentOpened[i]) unprotected += 1;
      if (same && c !== 3 && prev.cause[i] !== 3 && (p.mix[i] >= 0.5) !== (prev.mix[i] >= 0.5) && S.lastT) {
        // the time this node's tier ramp crossed half-way, by interpolating the ramp between the two frames
        const a = prev.mix[i], b = p.mix[i];
        S.mixCross.push({ t: S.lastT + ((0.5 - a) / (b - a)) * (now - S.lastT), dir: b > a ? 1 : -1 });
      }
      if (!same) continue;
      const pc = prev.cause[i];
      if ((c === 6) === (pc === 6)) continue;
      tog += 1;
      const hideCause = c === 6 ? pc : c;
      const dir = c === 6 ? 1 : -1;
      S.byCauseAll[CAUSES[hideCause]] = (S.byCauseAll[CAUSES[hideCause]] || 0) + 1;
      if (hideCause === 3) continue;
      togNon += 1;
      if (dir === 1) appearsNon += 1;
      if (hideCause === 1 || hideCause === 5) S.tierToggles.push({ t: now, dir });
      const both = inView(p.x[i], p.y[i], p.z[i], w, h) && inView(prev.x[i], prev.y[i], prev.z[i], w, h);
      if (!both) { S.offscreenNon += 1; continue; }
      let rec = S.cand.get(i);
      if (!rec) { rec = []; S.cand.set(i, rec); }
      rec.push({ f: S.frames, t: now, dir, cause: CAUSES[hideCause] });
    }
    if (same && tog > S.maxBurst.all) S.maxBurst.all = tog, S.maxBurst.allAt = `${lod} f${S.frames}`;
    if (same && togNon > S.maxBurst.non) S.maxBurst.non = togNon, S.maxBurst.nonAt = `${lod} f${S.frames}`;
    if (same && appearsNon > S.maxBurst.appear) S.maxBurst.appear = appearsNon, S.maxBurst.appearAt = `${lod} f${S.frames}`;
    if (WATCH_ID) { const wi = p.ids.indexOf(WATCH_ID); if (wi >= 0) S.watchLog.push(`f${S.frames} ${CAUSES[p.cause[wi]]} ${lod} z=${cam.zoom.toFixed(3)} tz=${cam.targetZoom.toFixed(3)} size=${p.size[wi].toFixed(1)}`); }
    if (S.lastEdges !== undefined) S.edgeBurst = Math.max(S.edgeBurst, Math.abs(p.edgesActive - S.lastEdges));
    S.lastEdges = p.edgesActive; S.edgesActiveMax = Math.max(S.edgesActiveMax, p.edgesActive); S.edgesBesideFaded = Math.max(S.edgesBesideFaded, p.edgesBesideFadedNode);
    S.drawn.push(drawn);
    S.tiny.push(tiny);
    S.maxClusters = Math.max(S.maxClusters, p.clusters);
    S.maxClustered = Math.max(S.maxClustered, clustered);
    S.minUnprotected = Math.min(S.minUnprotected, unprotected);
    S.maxUnprotected = Math.max(S.maxUnprotected, unprotected);
    S.ids = p.ids;
    // keep this frame as the next one's "previous"
    if (!prev || prev.count !== n) S.prev = { count: n, mix: new Float32Array(n), cause: new Uint8Array(n), x: new Float32Array(n), y: new Float32Array(n), z: new Float32Array(n) };
    S.lastT = now;
    S.prev.cause.set(p.cause); S.prev.mix.set(p.mix); S.prev.x.set(p.x); S.prev.y.set(p.y); S.prev.z.set(p.z);
    S.frames += 1;
  };
  requestAnimationFrame(tick);
  const q = (arr, f) => { if (!arr.length) return null; const s = arr.slice().sort((a, b) => a - b); return +s[Math.min(s.length - 1, Math.floor(s.length * f))].toFixed(2); };
  S.start = (label) => {
    Object.assign(S, {
      on: true, label, frames: 0, ms: [], last: 0, prev: null, lod: window.__bureaucracy_camera__().lodLabel, tiers: [], cand: new Map(), mixCross: [], lastT: 0, lastEdges: undefined, edgeBurst: 0, edgesActiveMax: 0, edgesBesideFaded: 0,
      byCauseAll: {}, offscreenNon: 0, maxBurst: { all: 0, non: 0, appear: 0 }, drawn: [], tiny: [], tierToggles: [],
      maxClusters: 0, maxClustered: 0, minUnprotected: 1e9, maxUnprotected: 0, watchLog: [],
    });
  };
  S.stop = () => {
    S.on = false;
    let reversalNodes = 0, reversalEvents = 0, toggledOnce = 0, toggled3 = 0, candEvents = 0;
    const byCause = {}, gaps = [], worst = [], cycleGaps = [];
    for (const [i, rec] of S.cand) {
      candEvents += rec.length;
      if (rec.length === 1) toggledOnce += 1;
      if (rec.length >= 3) toggled3 += 1;
      // there-and-back: toggles k-2 and k are the same direction, so the node went away and came back (or the reverse) between them
      for (let k = 2; k < rec.length; k += 1) cycleGaps.push(rec[k].t - rec[k - 2].t);
      let r = 0;
      for (let k = 1; k < rec.length; k += 1) {
        if (rec[k].dir !== rec[k - 1].dir) {
          r += 1;
          const hideSide = rec[k].dir === -1 ? rec[k] : rec[k - 1];
          byCause[hideSide.cause] = (byCause[hideSide.cause] || 0) + 1;
          gaps.push(rec[k].t - rec[k - 1].t);
        }
      }
      if (r) { reversalNodes += 1; reversalEvents += r; worst.push({ id: S.ids[i], reversals: r, events: rec.map((e) => `${e.dir > 0 ? "+" : "-"}${e.cause}@${e.f}`).slice(0, 8).join(" ") }); }
    }
    worst.sort((a, b) => b.reversals - a.reversals);
    // How long a tier crossing's reveal takes: for each change of tier, the tier-caused changes
    // from just before it to two seconds after, and the time 90% of them took.
    const crossings = S.tiers.map((t) => {
      const near = S.tierToggles.filter((e) => e.t >= t.t - 120 && e.t <= t.t + 2000);
      const appears = near.filter((e) => e.dir > 0), vanish = near.filter((e) => e.dir < 0);
      const nearMix = S.mixCross.filter((e) => e.t >= t.t - 400 && e.t <= t.t + 2500);
      const mixAppear = nearMix.filter((e) => e.dir > 0), mixVanish = nearMix.filter((e) => e.dir < 0);
      const span = (list) => { if (list.length < 2) return 0; const ts = list.map((e) => e.t).sort((a, b) => a - b); return +(ts[Math.floor((ts.length - 1) * 0.9)] - ts[0]).toFixed(0); };
      // the most of a crossing's ramp half-way times (interpolated between frames, so frame rate does not
      // enter) inside any 100 ms window, as a share of that crossing's
      const share = (list) => { if (!list.length) return 0; const ts = list.map((e) => e.t).sort((a, b) => a - b); let best = 0, j = 0; for (let i = 0; i < ts.length; i += 1) { while (ts[i] - ts[j] > 100) j += 1; best = Math.max(best, i - j + 1); } return +(best / ts.length).toFixed(2); };
      return { crossing: `${t.from} -> ${t.to}`, frame: t.frame, tierAppears: appears.length, tierVanishes: vanish.length, appearSpanMs90: span(appears), vanishSpanMs90: span(vanish), appearShareIn100ms: share(mixAppear), vanishShareIn100ms: share(mixVanish), rampCrossings: { appear: mixAppear.length, vanish: mixVanish.length } };
    });
    return {
      phase: S.label, watchLog: WATCH_ID ? S.watchLog.filter((l, i, a) => i === 0 || l.split(' ')[1] !== a[i - 1].split(' ')[1] || l.split(' ')[2] !== a[i - 1].split(' ')[2]).slice(0, 40) : undefined, frames: S.frames, frameMs: { median: q(S.ms, 0.5), p95: q(S.ms, 0.95) },
      drawn: { first: S.drawn[0], last: S.drawn[S.drawn.length - 1], min: Math.min(...S.drawn), max: Math.max(...S.drawn) },
      nonCullInViewToggles: candEvents, nodesToggledOnce: toggledOnce, nodesToggled3plus: toggled3,
      reversalNodes, reversalEvents, reversalsByHidingCause: byCause,
      cycleGapMsMin: cycleGaps.length ? +Math.min(...cycleGaps).toFixed(0) : null, cycleCount: cycleGaps.length,
      tierTimes: S.tiers.map((t) => +t.t.toFixed(0)),
      reversalGapMsMedian: q(gaps, 0.5), reversalGapMsMin: gaps.length ? +Math.min(...gaps).toFixed(0) : null,
      worst: worst.slice(0, 6),
      togglesByHidingCauseAll: S.byCauseAll, nonCullOffscreenToggles: S.offscreenNon,
      largestSingleFrameChange: S.maxBurst,
      hierarchyEdges: { activeMax: S.edgesActiveMax, largestSingleFrameChange: S.edgeBurst, activeBesideANodeUnderHalfMix: S.edgesBesideFaded },
      under1p5pxDrawn: { median: q(S.tiny, 0.5), max: Math.max(...S.tiny) },
      activeClustersMax: S.maxClusters, clusteredNodesMax: S.maxClustered, notReaderOpenedLoadedNodes: { min: S.minUnprotected, max: S.maxUnprotected },
      tierChanges: S.tiers.map((t) => `${t.from} -> ${t.to}`), crossings,
    };
  };
};

const browser = await chromium.launch({
  executablePath: CHROMIUM, headless: true,
  args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"],
});

async function boot(viewport, hash = "", touch = false, extra = {}) {
  const context = await browser.newContext({ viewport, hasTouch: touch, isMobile: touch, deviceScaleFactor: 1, ...extra });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(`http://127.0.0.1:${PORT}/index.html${hash}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(
    () => window.__bureaucracy_ui_loaded__ && (() => { const el = document.getElementById("loading"); return !el || getComputedStyle(el).opacity === "0"; })(),
    null, { timeout: 120000 });
  await page.waitForTimeout(1500);
  await page.evaluate(() => document.getElementById("btn-reading-guide-close")?.click());
  await page.waitForTimeout(800);
  await page.evaluate(RECORDER, WATCH);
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
    const s = spread0 * Math.pow(factor, i / steps);
    await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: pts(s) });
    await page.waitForTimeout(pause);
  }
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await settleZoom(page);
}

// The measured camera distance (280/zoom, read every frame) driven to
// boundary*(1-amp) and boundary*(1+amp) alternately, half a period each, by
// wheel events dispatched on the canvas (the touch pinch path ends in the same
// targetZoom and lerp). Aims far beyond the amplitude while it has not been
// reached, exactly at it once it has, so the camera spends the half period at
// the edge and not past it. Returns what the camera actually did.
async function ditherMeasured(page, { boundary, amp, periodMs, durationMs }) {
  return page.evaluate(({ boundary, amp, periodMs, durationMs }) => new Promise((resolve) => {
    const canvas = document.querySelector("canvas");
    const rect = canvas.getBoundingClientRect();
    const cx = rect.left + rect.width / 2, cy = rect.top + rect.height / 2;
    const half = periodMs / 2;
    const t0 = performance.now();
    const LEAD = 1.3;  // aim the zoom this far past the edge so the lagging distance gets there in time
    let minR = Infinity, maxR = 0, frames = 0, lastNow = t0, side = -1, sideStart = t0, switches = 0;
    // The tier is chosen from the ORBIT position's distance, which is lerped after the zoom is, so
    // the distance lags the zoom by two easings. This drives the ZOOM to the edge (bounded step a
    // frame, never past it) and reads the distance the tier sees; a side ends when that distance
    // is at 85% of the amplitude (at the zoom floor, 9.5% outward) and its half
    // period has passed. The half period is therefore a floor, not a promise: switches are reported.
    const aimZoom = (zEdge, dt) => {
      const rate = Math.max(0.09, Math.min(0.3, 0.0045 * dt));
      const cam = window.__bureaucracy_camera__();
      const step = zEdge - cam.zoom;
      const capped = Math.max(-rate * cam.zoom, Math.min(rate * cam.zoom, step));
      const want = Math.max(0.01, Math.abs(step) < 0.002 * cam.zoom ? zEdge : cam.zoom + capped / 0.07);
      for (let k = 0; k < 6; k += 1) {
        const c = window.__bureaucracy_camera__();
        const d = -Math.log(want / c.targetZoom) / 0.0015;
        if (Math.abs(d) < 0.5) break;
        canvas.dispatchEvent(new WheelEvent("wheel", { deltaY: Math.max(-240, Math.min(240, d)), clientX: cx, clientY: cy, bubbles: true, cancelable: true }));
      }
    };
    const step = () => {
      const now = performance.now(), el = now - t0;
      const r = window.__bureaucracy_visibility_probe__().cameraDistance / boundary;
      minR = Math.min(minR, r); maxR = Math.max(maxR, r); frames += 1;
      if (el >= durationMs) { resolve({ t0, t1: now, minRatio: +minR.toFixed(4), maxRatio: +maxR.toFixed(4), frames, switches }); return; }
      const out = side > 0;
      const reached = out ? r - 1 >= (boundary === 900 ? Math.min(0.85 * amp, 0.095) : 0.85 * amp) : 1 - r >= 0.85 * amp;
      if (reached && now - sideStart >= half) { side = -side; sideStart = now; switches += 1; }
      aimZoom(280 / (boundary * (side > 0 ? 1 + amp * LEAD : Math.max(0.2, 1 - amp * LEAD))), now - lastNow);
      lastNow = now;
      requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
    setTimeout(() => resolve({ t0, t1: performance.now(), minRatio: minR, maxRatio: maxR, frames, switches, stalled: true }), durationMs + 8000);
  }), { boundary, amp, periodMs, durationMs });
}

async function clickNode(page, id) {
  const where = await page.evaluate((nodeId) => window.__bureaucracy_node_screen__(nodeId), id);
  if (!where || !where.drawn) return false;
  await page.mouse.click(where.screen.x, where.screen.y);
  return true;
}
async function tapNode(page, id) {
  const where = await page.evaluate((nodeId) => window.__bureaucracy_node_screen__(nodeId), id);
  if (!where || !where.drawn) return false;
  await page.touchscreen.tap(where.screen.x, where.screen.y);
  return true;
}
async function openBroods(env, touch) {
  const { page, drain } = env;
  const opened = [];
  let deptsOpened = 0;
  for (const node of [execBranch, cabinet, ...departments.slice(0, 8)]) {
    if (!node || deptsOpened >= 2 && departments.includes(node)) continue;
    const ok = touch ? await tapNode(page, node.id) : await clickNode(page, node.id);
    if (departments.includes(node) && ok) deptsOpened += 1;
    if (!ok) { opened.push({ name: node.name, clicked: false }); continue; }
    await page.waitForTimeout(500);
    const pressed = await page.evaluate(() => { const b = document.getElementById("btn-expand"); if (b && !b.disabled) { b.click(); return true; } return false; });
    await drain();
    opened.push({ name: node.name, clicked: ok, expandPressed: pressed });
  }
  return opened;
}

async function phases(env, vp, label, { touch = false, cdp = null, dithers = false, only = null, ditherMs = 6000 } = {}) {
  const { page } = env;
  const out = [];
  const run = async (name, fn, settle = QUICK ? 600 : 1500) => {
    if (ONLY_PHASES && !ONLY_PHASES.some((p) => name === p || name.startsWith(`${p}_`))) return;
    if (only && !only.includes(name)) return;
    await page.evaluate((n) => window.__stab.start(n), name);
    console.error(`[${new Date().toISOString().slice(11, 19)}] ${label}/${name}`);
    const extra = await fn();
    await page.waitForTimeout(settle);
    const rec = await page.evaluate(() => window.__stab.stop());
    if (extra && extra.t0 !== undefined) {
      const inside = rec.tierTimes.filter((t) => t >= extra.t0 && t <= extra.t1).length;
      rec.dither = { ...extra, tierChanges: inside, tierChangesPerSecond: +(inside / ((extra.t1 - extra.t0) / 1000)).toFixed(2) };
    }
    out.push(rec);
  };
  const nOut = QUICK ? 40 : 110, nIn = QUICK ? 60 : 160;
  await run("still0", () => page.waitForTimeout(QUICK ? 1500 : 3000));
  await run("zoomOut", () => touch ? pinch(page, vp, cdp, 0.18, nOut) : wheelTo(page, vp, 1400, nOut));
  await run("orbitFar", () => orbit(page, vp, 260, 90, QUICK ? 20 : 40));
  await run("zoomIn", () => touch ? pinch(page, vp, cdp, 14, nIn) : wheelTo(page, vp, -2300, nIn));
  await run("orbitNear", () => orbit(page, vp, -220, 60, QUICK ? 20 : 40));
  await run("still1", () => page.waitForTimeout(QUICK ? 1500 : 3000));
  if (dithers && (!ONLY_PHASES || ONLY_PHASES.includes("dither") || ONLY_PHASES.some((x) => x.startsWith("dither_")))) {
    // frames of 130-250 ms (the depth tree here) make the camera's per-frame easing slow in time
    const DUR = QUICK ? 3500 : ditherMs;
    for (const b of [900, 500, 250]) {
      for (const amp of [0.08, 0.12]) {
        for (const periodMs of [700, 150]) {
          // bring the camera to the boundary first, then drive it across
          const cam = await page.evaluate(() => window.__bureaucracy_camera__());
          const delta = -Math.log((280 / b) / cam.targetZoom) / 0.0015;
          const c = centre(vp);
          await page.mouse.move(c.x, c.y);
          let left = delta;
          while (Math.abs(left) > 1) { const d = Math.max(-240, Math.min(240, left)); await page.mouse.wheel(0, d); left -= d; await page.waitForTimeout(30); }
          await settleZoom(page);
          await page.waitForTimeout(500);
          await run(`dither_B${b}_a${Math.round(amp * 100)}_p${periodMs}`, async () => ({ boundary: b, amp, periodMs, ...(await ditherMeasured(page, { boundary: b, amp, periodMs, durationMs: DUR })) }), 400);
        }
      }
    }
  }
  return out;
}

const scenarios = [];
const failures = [];
const notes = [];

// The tier chooser on its own, in node, no browser: the camera distance driven the way the
// browser dither drives it but without the camera's own easing in the way (which, in the
// page, slows a reader to about 2 tier changes a second whatever they do). This is the
// check that the hold and the dwell, separately, do their work: remove either and it fails.
const lodModel = { runs: [] };
{
  const { createLodManager, TIER_DWELL_MS } = await import(`${path.join(ROOT, "js", "lodManager.js")}?model`);
  const lod = (frames) => {
    const m = createLodManager({ maxDepth: 12 });
    const changes = [];
    let last = null;
    for (const f of frames) {
      const level = m.updateLOD({ cameraDistance: f.d, rootNode: null, now: f.t }).level;
      if (last !== null && level !== last) changes.push({ t: f.t, dir: Math.sign(level - last) });
      last = level;
    }
    return changes;
  };
  const square = (boundary, amp, periodMs, seconds) => {
    const frames = [{ t: 0, d: boundary * 1.3 }, { t: 1, d: boundary }];  // arrive from outside, settle on the boundary
    for (let t = 16; t <= seconds * 1000; t += 16) frames.push({ t: 1000 + t, d: boundary * (1 + amp * (Math.floor(t / (periodMs / 2)) % 2 === 0 ? -1 : 1)) });
    return frames;
  };
  for (const boundary of [500, 250]) {
    for (const amp of [0.08, 0.12]) {
      for (const periodMs of [150, 350, 700]) {
        const changes = lod(square(boundary, amp, periodMs, 10));
        const perSecond = changes.length / 10;
        let minReverse = Infinity;
        for (let i = 1; i < changes.length; i += 1) if (changes[i].dir !== changes[i - 1].dir) minReverse = Math.min(minReverse, changes[i].t - changes[i - 1].t);
        const run = { boundary, amp, periodMs, tierChanges: changes.length, tierChangesPerSecond: +perSecond.toFixed(2), minReverseGapMs: Number.isFinite(minReverse) ? minReverse : null };
        lodModel.runs.push(run);
        // The first change is the boundary being crossed from where the camera arrived; the dither adds the rest.
        if (amp <= 0.08 && changes.length > 1) failures.push(`lod model ${boundary}/${amp}/${periodMs}: ${changes.length} tier changes at +-${amp * 100}% (at most the arrival)`);
        if (amp > 0.08 && perSecond > 4) failures.push(`lod model ${boundary}/${amp}/${periodMs}: ${perSecond} tier changes a second (max 4)`);
        if (run.minReverseGapMs !== null && minReverse < TIER_DWELL_MS - 1) failures.push(`lod model ${boundary}/${amp}/${periodMs}: tier reversed after ${minReverse} ms (dwell ${TIER_DWELL_MS})`);
      }
    }
  }
  // A continuous zoom through every tier is not held back: each change comes within 14% of its boundary.
  const sweep = [];
  for (let t = 0; t <= 800; t += 16) sweep.push({ t, d: 1100 * Math.pow(40 / 1100, t / 800) });
  const m = createLodManager({ maxDepth: 12 });
  const seen = [];
  let prev = null;
  for (const f of sweep) {
    const level = m.updateLOD({ cameraDistance: f.d, rootNode: null, now: f.t }).level;
    if (prev !== null && level !== prev) seen.push({ level, d: +f.d.toFixed(1), t: f.t });
    prev = level;
  }
  const bounds = m.thresholds;
  lodModel.sweep = { changes: seen, thresholds: bounds };
  const order = [bounds.COSMIC_VIEW, bounds.BRANCH_VIEW, bounds.AGENCY_VIEW, bounds.OFFICE_VIEW];
  if (seen.length !== order.length) failures.push(`lod model sweep: ${seen.length} tier changes through 1100 -> 40 in 0.8 s (${order.length} expected)`);
  seen.forEach((c, i) => { if (order[i] !== undefined && (c.d > order[i] / 1.0 || c.d < order[i] / 1.16)) failures.push(`lod model sweep: change ${i + 1} at distance ${c.d}, boundary ${order[i]} (a fast zoom must be held back by the hold margin and no more)`); });
}

if (WANT.includes("boot")) {
  const vp = { width: 1400, height: 900 };
  const env = await boot(vp);
  const result = { name: "boot", says: "the boot tree, untouched: nothing clicked, no node opened by a reader", viewport: vp };
  result.phases = await phases(env, vp, "boot");
  result.pageErrors = env.errors;
  scenarios.push(result);
  await env.context.close();
}

if (WANT.includes("broods")) {
  const vp = { width: 1400, height: 900 };
  const env = await boot(vp);
  const result = { name: "broods", says: "Executive Branch, Cabinet and two departments opened by click + Expand (not Expand All Below)", viewport: vp };
  result.opened = await openBroods(env, false);
  result.phases = await phases(env, vp, "broods", { dithers: true });
  result.pageErrors = env.errors;
  scenarios.push(result);
  await env.context.close();
}

if (WANT.includes("deeplink") && deepTarget) {
  const vp = { width: 1400, height: 900 };
  const env = await boot(vp, `#node=${encodeURIComponent(deepTarget.id)}`);
  const result = { name: "deeplink", says: `deep link to ${deepTarget.name} (depth ${deepTarget.__depth}) via #node=`, viewport: vp };
  result.phases = await phases(env, vp, "deeplink");
  result.pageErrors = env.errors;
  scenarios.push(result);
  await env.context.close();
}

if (WANT.includes("depth")) {
  const vp = { width: 1400, height: 900 };
  const env = await boot(vp);
  const result = { name: "depth", says: "the left rail's depth button 5 pressed: the tree opened to depth 5 in one go (every node it loads counts as reader-opened)", viewport: vp };
  await env.page.evaluate(() => document.querySelector('.depth-expand-btn[data-target="5"]').click());
  await env.page.waitForTimeout(2000);
  await env.page.waitForFunction(() => (document.getElementById("btn-expand-all")?.textContent || "") === "Expand All Below", null, { timeout: 300000 });
  await env.drain();
  result.loaded = await env.page.evaluate(() => window.__bureaucracy_loaded_node_ids__().length);
  result.phases = await phases(env, vp, "depth", { dithers: true, ditherMs: 24000 });
  result.pageErrors = env.errors;
  scenarios.push(result);
  await env.context.close();
}

if (WANT.includes("reduced")) {
  const vp = { width: 1400, height: 900 };
  const env = await boot(vp, "", false, { reducedMotion: "reduce" });
  const result = { name: "reduced", says: "the depth scenario with prefers-reduced-motion: reduce emulated; zoomOut and zoomIn only", viewport: vp };
  result.mediaMatches = await env.page.evaluate(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  await env.page.evaluate(() => document.querySelector('.depth-expand-btn[data-target="5"]').click());
  await env.page.waitForTimeout(2000);
  await env.page.waitForFunction(() => (document.getElementById("btn-expand-all")?.textContent || "") === "Expand All Below", null, { timeout: 300000 });
  await env.drain();
  result.loaded = await env.page.evaluate(() => window.__bureaucracy_loaded_node_ids__().length);
  result.phases = await phases(env, vp, "reduced", { only: ["zoomOut", "zoomIn"] });
  result.pageErrors = env.errors;
  scenarios.push(result);
  await env.context.close();
}

if (WANT.includes("whole")) {
  const vp = { width: 1400, height: 900 };
  const env = await boot(vp);
  const result = { name: "whole", says: "the Whole lens (key 5): every node loaded and drawn on one sphere, no tier, cluster or cap; the sphere turns on its own", viewport: vp };
  await env.page.keyboard.press("5");
  await env.page.waitForTimeout(3000);
  await env.drain();
  result.loaded = await env.page.evaluate(() => window.__bureaucracy_loaded_node_ids__().length);
  result.phases = await phases(env, vp, "whole");
  result.pageErrors = env.errors;
  scenarios.push(result);
  await env.context.close();
}

if (WANT.includes("phone")) {
  const vp = { width: 390, height: 844 };
  const env = await boot(vp, "", true);
  const cdp = await env.context.newCDPSession(env.page);
  const result = { name: "phone", says: "the broods scenario on a 390x844 touch viewport; zoom by a two-finger pinch; orbit by one-finger drag is not driven (mouse drag phases use the mouse)", viewport: vp };
  result.opened = await openBroods(env, true);
  result.phases = await phases(env, vp, "phone", { touch: true, cdp, dithers: true });
  result.pageErrors = env.errors;
  scenarios.push(result);
  await env.context.close();
}

// Verdicts. The dwell is the page's own constant, not a copy that can drift.
const { TIER_DWELL_MS: DWELL_MS } = await import(`${path.join(ROOT, "js", "lodManager.js")}?verdicts`);
const summary = { reversalNodes: 0, reversalEvents: 0, maxSingleFrameNonCullChange: 0, stillChurn: 0, capHides: 0, worstShareIn100ms: 0, worstDitherFlipsPerSecond12: 0, worstDitherFlips8: 0, minCycleGapMs12: null };
for (const sc of scenarios) {
  for (const ph of sc.phases) {
    const d = ph.dither;
    const tag = `${sc.name}/${ph.phase}`;
    summary.maxSingleFrameNonCullChange = Math.max(summary.maxSingleFrameNonCullChange, ph.largestSingleFrameChange.non);
    summary.capHides += ph.togglesByHidingCauseAll.cap || 0;
    if (/^still/.test(ph.phase) && sc.name !== "whole") summary.stillChurn += ph.nonCullInViewToggles + Object.values(ph.togglesByHidingCauseAll).reduce((a, b) => a + b, 0);
    if (ph.hierarchyEdges.activeBesideANodeUnderHalfMix > 0) failures.push(`${tag}: ${ph.hierarchyEdges.activeBesideANodeUnderHalfMix} hierarchy edges drawn at full strength beside a node still under half-way through its ramp`);
    if (ph.togglesByHidingCauseAll.cap) failures.push(`${tag}: ${ph.togglesByHidingCauseAll.cap} node changes caused by the density cap`);
    if (!d) {
      summary.reversalNodes += ph.reversalNodes;
      summary.reversalEvents += ph.reversalEvents;
      if (ph.reversalNodes > 0) failures.push(`${tag}: ${ph.reversalNodes} nodes reversed (${JSON.stringify(ph.reversalsByHidingCause)})`);
      if (sc.name === "depth") {
        for (const c of ph.crossings) for (const sh of [c.appearShareIn100ms, c.vanishShareIn100ms]) {
          const n = sh === c.appearShareIn100ms ? c.rampCrossings.appear : c.rampCrossings.vanish;
          if (n >= 50) { summary.worstShareIn100ms = Math.max(summary.worstShareIn100ms, sh); if (sh > 0.65) failures.push(`${tag}: ${Math.round(sh * 100)}% of ${n} tier changes of one crossing (${c.crossing}) inside 100 ms`); }
        }
      }
      if (sc.name === "reduced") {
        for (const c of ph.crossings) {
          const n = c.tierAppears + c.tierVanishes;
          if (n >= 50 && Math.max(c.appearSpanMs90, c.vanishSpanMs90) > ph.frameMs.p95 * 1.5) failures.push(`${tag}: reduced motion, but crossing ${c.crossing} took ${Math.max(c.appearSpanMs90, c.vanishSpanMs90)} ms (frame p95 ${ph.frameMs.p95})`);
        }
      }
      continue;
    }
    // dither phases
    // The distance the tier sees lags the zoom by two easings, so the half period is a floor and
    // the dither slows to what the camera can follow; the edge itself must be reached.
    const reach = 0.85;
    const atFloor = d.boundary === 900;  // +11.1% is all the zoom floor allows
    const wantMax = d.amp * reach, wantMin = d.amp * reach;
    if (!atFloor && d.maxRatio - 1 < wantMax) failures.push(`${tag}: camera reached only +${((d.maxRatio - 1) * 100).toFixed(1)}% of the boundary (asked ${d.amp * 100}%, floor-limited ${atFloor})`);
    if (1 - d.minRatio < wantMin) failures.push(`${tag}: camera reached only -${((1 - d.minRatio) * 100).toFixed(1)}% of the boundary (asked ${d.amp * 100}%)`);
    if (d.amp <= 0.08) {
      summary.worstDitherFlips8 = Math.max(summary.worstDitherFlips8, d.tierChanges);
      if (d.tierChanges > 0) failures.push(`${tag}: ${d.tierChanges} tier changes at +-${d.amp * 100}% (the hold is 10%; none expected)`);
    } else {
      summary.worstDitherFlipsPerSecond12 = Math.max(summary.worstDitherFlipsPerSecond12, d.tierChangesPerSecond);
      if (d.tierChangesPerSecond > 4) failures.push(`${tag}: ${d.tierChangesPerSecond} tier changes a second (max 4)`);
      if (ph.cycleGapMsMin !== null) {
        summary.minCycleGapMs12 = summary.minCycleGapMs12 === null ? ph.cycleGapMsMin : Math.min(summary.minCycleGapMs12, ph.cycleGapMsMin);
        if (ph.cycleGapMsMin < DWELL_MS * 0.9) failures.push(`${tag}: a node went away and came back in ${ph.cycleGapMsMin} ms (dwell ${DWELL_MS})`);
      }
    }
  }
  sc.activeClustersMax = Math.max(...sc.phases.map((p) => p.activeClustersMax));
  sc.notReaderOpenedLoadedNodesMax = Math.max(...sc.phases.map((p) => p.notReaderOpenedLoadedNodes.max));
  // Not a failure: whether a reader can reach a cluster at all is a finding, reported here.
  if (sc.activeClustersMax < 1) notes.push(`${sc.name}: no active cluster existed in any phase (not-reader-opened loaded nodes: ${sc.notReaderOpenedLoadedNodesMax}), so this scenario does not exercise clustering`);
  if (sc.name === "reduced" && !sc.mediaMatches) failures.push("reduced: prefers-reduced-motion did not match in the page");
  if (sc.pageErrors?.length) failures.push(`${sc.name}: page errors ${sc.pageErrors.slice(0, 2).join(" | ")}`);
}
const report = { ok: failures.length === 0, failures, notes, summary, lodModel, scenarios };
const text = JSON.stringify(report, null, 1);
if (OUT) fs.writeFileSync(OUT, text);
console.log(text);
await browser.close();
server.close();
process.exit(report.ok ? 0 : 1);
