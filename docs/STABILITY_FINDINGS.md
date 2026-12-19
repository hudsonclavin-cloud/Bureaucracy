# Stability findings, 2026-12-19 (S1, rounds 1 and 2)

Check: `scripts/frontend_stability.mjs` (see its header). Per animation frame
and per node it records drawn or not and, when not, the renderer's own cause
(`unloaded`, `tier`, `cluster`, `culled`, `cap`, and `other`, which since the
ramp means "renderable, waiting out its ramp delay"). A **reversal** is a
change of direction (shown, hidden, shown, or the reverse) whose hiding cause
is not `culled` and whose projected centre was inside the viewport (5%
margin) on both frames. Machine: swiftshader, 1400x900 (phone: 390x844
touch), shared four cores, noise about 10%.

Run: `CHROMIUM_PATH=/opt/pw-browsers/chromium node scripts/frontend_stability.mjs --modules <dir> --port 8201`
(`--scenarios none` runs only the tier-chooser model, no browser, in under a second.)

**Frame times are scenario-specific.** The 70 to 250 ms frames are the depth
scenario's (3,847 nodes loaded, swiftshader). Median frames in every other
scenario are 17 to 26 ms (phone 16.7). Anything below that says "per frame"
means this machine's frame; the ramp itself is time-based (ms), so what a
60 fps display shows is the same ramp in more steps [not measured on a fast
machine].

## Scenarios, and what each contains

| scenario | what it holds |
|---|---|
| boot | the boot tree: 5 nodes, none reader-opened beyond the root's children |
| broods | Executive Branch, Cabinet and the State department opened by click + Expand (46 nodes; 4 not reader-opened). A second department could not be clicked at that camera |
| deeplink | `#node=` to a depth-5+ node (18 drawn at rest) |
| depth | the left rail's depth 5 button: 3,847 nodes loaded, 3,785 renderable |
| reduced | depth, with `prefers-reduced-motion: reduce` emulated (zoom out, zoom in only) |
| whole | the Whole lens (key 5), 5,585 nodes loaded |
| phone | broods on a 390x844 touch viewport, two-finger pinch for the zooms; the dither phases use wheel events on the canvas (the pinch ends in the same target zoom) |

Phases in each: still, slow zoom out to the floor, orbit far, slow zoom in to
Position View, orbit near, still; in broods, depth and phone also the dither
phases below.

## How the "before" numbers were obtained

The first-round "before" figures (490, 938, 3,785 and the others in the
table) cannot be reproduced from a commit: the probe
(`getVisibilityProbe`, `window.__bureaucracy_visibility_probe__`) does not
exist at the branch point 65c0571. They were measured on **a copy of the
tree at 65c0571 with only the probe and the check script added** (no fix),
and the same copy ran the check. The copy was a scratch directory, not a
commit. The only commits that contain both the probe and the unfixed
behaviour do not exist; the nearest reproduction is the "hold removed, dwell
removed, ramp removed" row of the removal table below, which can be rerun
from this tree.

## What was measured BEFORE any fix (round 1)

| scenario / phase | metric | number | cause |
|---|---|---|---|
| any, monotonic zoom out, zoom in, orbit, still | non-cull in-viewport reversals | **0** | none found |
| broods, hover at 900 | nodes reversing | 7 nodes, 490 reversals in 838 frames (70 for one node) | `tier` |
| broods, hover at 500 | nodes reversing | 14 nodes, 938 reversals in 765 frames | `tier` |
| deeplink, hover at 900 / 500 / 250 | nodes reversing | 6 / 4 / 10 nodes; 480 / 300 / 590 reversals | `tier` |
| depth, hover at 900 | nodes reversing | **3,785 nodes**, 30,280 reversals | `tier` |
| depth, zoom out across Branch to Cosmic | nodes hidden in one frame | **3,785** | `tier` |
| depth, zoom in across Cosmic to Branch | nodes shown in one frame | **3,785** | `tier` |
| broods, zoom in across Branch to Agency | nodes shown in one frame | 14 | `tier` |
| all Structure scenarios | active clusters, at any frame | **0** | see below |
| all Structure scenarios | drawn nodes under 1.5 CSS px across | 0 (Whole at the floor: 6) | none |
| Whole | reversals, any phase | 0 | none |
| still phases | non-cull changes | 0 | the smoke assertion holds |

The "hover" was the zoom target nudged 4% either side of a boundary. Round 2
showed that was weaker than it reads (see "Dither" below): the camera itself
moved about 0.7%.

The one reader-visible defect the check can demonstrate is **a tier boundary
crossed again and again while the camera hovers there**, and the one it can
see in a sweep is **a whole depth appearing or vanishing in a single frame**.

**Not reproduced, and why.** Clusters and the density cap cannot be reached
by a reader in the shipped viewer. A node is exempt from both when its parent
is reader-opened, and every expansion the interface makes goes through
`expandNodesBatch(…, byReader = true)`. The only node opened without that flag
is the root, so the only nodes the cap could ever hide are the root's own
children; the check found one such node lost and regained within 14 frames
under a pinch (`cap`, phone, zoom in) and nothing else. The hazards in the
brief that live in the cluster path (`collapseDistance` shrinking per tier,
clustering off at Cosmic and Position, the collapse test reading
`camera.position` while the tier reads `orbitPosition`) have no node to act on
and were **not demonstrated and not changed**. The check writes a **note**,
not an assertion, when no cluster was ever active (its header said "asserts"
before round 2). Sub-pixel sparkle: no Structure scenario draws a node under
1.5 px; Whole draws 6 at the far floor [not judged by eye].

## Fixes, each against its measure

### 1. Tier hold and dwell (`js/lodManager.js`, `levelWithHold`)

* **Hold: 10%.** A tier is kept until the camera distance is 10% past its
  boundary in the direction of the change (round 1: 6%).
* **Dwell: 300 ms.** A tier change that reverses the last one waits until
  300 ms after it. A change in the same direction as the last one is not
  delayed, so a fast continuous zoom through two tiers is held back by the
  hold margin only. The clock is `performance.now()`, passed in as `now` so
  the check can drive it.

**What was tried, and what was rejected** (the "model" is the tier chooser
alone, distance driven by a square wave, 10 s, 16 ms frames; `--scenarios none`):

| hold / dwell | ±8% at 150 ms period | ±12% at 150 ms | ±12% at 350 ms | ±12% at 700 ms | verdict |
|---|---|---|---|---|---|
| none (65c0571) | 13.4 flips/s | 13.4 | 5.8 | 2.9 | the defect |
| 6% / none (round 1) | 13.4 | 13.4 | 5.8 | 2.9 | rejected: a trackpad's ±8% still flips 13 times a second |
| 10% / none | 0 | 13.4 | 5.8 | 2.9 | rejected: ±12% breaks the 4 a second bound |
| **10% / 300 ms** | **0** | **2.7** | **2.9** | **2.9** | taken |
| 0% / 300 ms | 2.8 to 3.0 | | | | rejected: a dwell without a hold still flips about three times a second at ±8% |

A flip rate of 2.9 a second is the dwell's own ceiling (1000/300 = 3.3); no
node can go away and come back faster than 2 × the dwell minus the ramp's
stagger. A 15% hold was not tried: zoomForDepth would have to aim 25% inside
a boundary [not measured].

**In the page** (`ditherMeasured`, below) the flips per second after the fix
are lower again, because the camera's own easing is slower than the dither:

| scenario | ±8%, flips/s | ±12%, flips/s |
|---|---|---|
| broods, 12 phases | **0** | 0 to 2.0 |
| phone, 12 phases | **0** | 0 to 2.7 |
| depth, 12 phases (24 s each) | **0** | 0 to 0.29 |
| build 74d525c (hold 6%, no dwell), broods | **1.5 to 2.0** | 1.2 to 2.2 |

At ±8% the build before round 2 flipped 9 to 12 times in 6 s and now flips
**0** times; at ±12% a reader on this camera cannot flip faster than about
2 a second either way, the camera's easing being the limit, which is why the
rate bound is also asserted on the tier chooser by itself.

### 2. Time-based tier ramp (`js/graph.js`, `tierMixAt`)

`TIER_STAGGER_MS` 240 and `TIER_FADE_MS` 240 (round 1: 320 and 200). What a
tier (or the selection's exemption) starts or stops drawing waits a delay fixed
by the node's id, then grows or shrinks over 240 ms to exactly the scale it
would have had. 240/240 was chosen so the fade is no shorter than the stagger:
a node that is told to go away and come back cannot finish both inside one
dwell. A ramp of a node off screen is settled at once, so a node cannot come
back half-faded (found by this check in round 1). It is a drawing state only:
no lens size or colour is touched, and since round 2 the lens scale is
multiplied in (`lensScaleOf(n) * tierMix`) on the animated-node path too,
where it had been dropped (money lens).

No ramp where it would hurt: **under `prefers-reduced-motion: reduce`**,
**in the Whole lens** (thousands of nodes), and **on the frame a lens changes**,
the ramp snaps.

Measured, spread of the tier crossings' half-way times (interpolated between
frames, so frame rate does not enter), share of one crossing's nodes in the
busiest 100 ms: depth zoom out 0.44 to 0.46 (3,785 nodes), zoom in 0.45 (3,724);
broods 0.57 to 0.79 of 7 to 14 nodes (a few nodes cannot spread);
deeplink 0.5 to 0.78 of 9 to 18; phone 0.67 of 6. **Asserted (depth only,
crossings of 50 nodes or more): at most 0.65.** Without the ramp it is 1.00.
Reduced motion: 3,785 of 3,785 in one frame, share 1.00, span 0 ms.

On this machine's depth-scenario frames (65 to 130 ms) the ramp reaches the
screen as a few steps: the largest one-frame non-cull change fell from 3,785
to 1,763 (zoom out) and 2,029 (zoom in); at 60 fps the same ramp is about 15
frames [not measured on a fast machine].

### 3. Hierarchy edges follow their child's ramp (`applyEdgeVisibility`)

A hierarchy edge used the depth test, so a whole depth's edges vanished in
one frame as the ramp-out began, and on the way in each appeared at full
strength beside a node still a dot. It is now shown while both ends' ramp
mix is at least 0.5; a node drawn past the tier's depth by an exemption keeps
the old rule (its edge is not drawn). Measured (`hierarchyEdges` in each
phase): **0** edges drawn beside a node under half-way through its ramp, in
every phase of every scenario (asserted). The largest one-frame change in the
number of drawn hierarchy edges in the depth scenario is 2,025 (zoom out) and
2,247 (zoom in), against 1,763 and 2,029 non-cull node changes in the same
frame: an edge is shown from half-way in or out, so the frame holds
roughly the nodes of the half-ramp. Edges themselves are not faded
(a line has no scale) [not measured: how a half-visible edge looks].

### 4. Root's children exempt from the density cap (`applyDensityCap`)

The only node the cap could hide, lost and regained in 14 frames under a
pinch, no longer is. Phone zoom in: 1 reversal to **0**; cap hides **0** in
every phase of every scenario (asserted).

### 5. Smaller

* `zoomForDepth` aimed 10% inside a boundary (`* 0.9`), assuming the hold
  stayed below that. It now aims `1 + 1.5 × holdMargin` (15%) inside, derived
  from the manager's own `holdMargin`.
* The unheld `getLevel` was removed from `lodManager` (nothing called it; no
  test or script names it).

## Dither: how the check drives the camera now

Round 1 swung the zoom TARGET by ±4% and the camera by about ±0.7%. The tier
is chosen from the **orbit position's distance**, which is eased a second
time after the zoom is, so it lags the zoom by two easings. `ditherMeasured`
reads that distance every frame (`probe.cameraDistance`, the one the tier sees),
drives the zoom to the edge (bounded step a frame, aimed 1.3× past the edge
until the measured distance is 85% of the way, then reversed), and records the
min and max ratio actually reached. The requested half period is a floor.

* ±8% and ±12%, half-periods 75 ms (150 ms period) and 350 ms (700 ms), at
  900, 500 and 250, in broods, depth (24 s a phase) and phone.
* **Amplitude achieved**: asked ±8%, got 0.93 to 1.07; asked ±12%, got 0.89 to
  1.10 (the distance cannot be made to hold the extreme the zoom is sent to).
  At 900 the zoom floor (0.28, distance 1000) allows +11.1% and the camera
  reaches +9.5%. The check requires 85% of the amplitude and reports it.
* **The camera, not the tier chooser, limits the rate** (about 2 a second at
  best), which is why `lodModel` in the same script drives the chooser
  directly and carries the dwell assertions.

Asserted: ±8% zero tier changes (from the tier the page reports); ±12% at
most 4 tier changes a second, and in the page no node goes away and comes
back inside 0.9 of the dwell (`cycleGapMsMin`, the gap between a node's
toggles k−2 and k: smallest seen 881 ms); in the model no tier reversal
inside the dwell; a continuous zoom 1,100 to 40 in 0.8 s changes tier exactly
four times, each within 16% of its boundary.

## The check can fail: each fix removed in turn

Scratch copies of the tree (not committed), one change each, the check run on
the scenario that exercises it:

| fix removed | how | result |
|---|---|---|
| hold | `TIER_HOLD_MARGIN = 0` | **fails**: 6 model failures (±8%: 28 to 30 tier changes in 10 s); an earlier, zoom-driven version of the page dither also failed it 8 times |
| dwell | `TIER_DWELL_MS = 0` | **fails**: 4 model failures (±12%: 13.4 flips/s at 150 ms, 5.8 at 350 ms; bound 4) |
| stagger and ramp | `rampSnaps()` returns true | **fails**: depth zoom out and zoom in, 100% of 3,785 changes inside 100 ms (bound 65%) |
| cap exemption | `|| parentObj === state.rootObj` removed | **fails**: phone zoom in, 2 node changes caused by the density cap, 1 node reversed |

The dwell is caught by the tier-chooser model and not by the page dither:
in the page the camera's easing keeps the rate under the bound without it
(the build with no dwell, broods ±12%: 1.2 to 2.2 a second). That is a
measurement about this camera, not a reason to drop the dwell; a selection
fly, a programmatic zoom or another input could move the distance faster than
a wheel can [not measured].

An earlier version of the check passed with the ramp or the cap exemption
removed (its only verdict was `reversalNodes > 0`, and the cap case needed
the full phone phase sequence, `still0` to `still1`, not zoom phases alone);
it also could not fail the dither because the dither never moved the
distance. Both are fixed above.

## Reduced motion

`prefers-reduced-motion: reduce` (Playwright `reducedMotion`) makes the tier
ramp snap: zoom out 3,785 changes in one frame, span 0 ms, share 1.00, and
the page-side `matchMedia` matches (asserted). The depth scenario without
the emulation spreads the same crossing over 178 to 206 ms (90th percentile).

## Still true after

Zero non-cull in-viewport reversals in every monotonic and still phase of
every scenario (boot, broods, deeplink, depth, reduced, whole, phone). Still
phases: zero changes of any cause except frustum culling in the first seconds
after an expansion (depth, 258 culled changes while the camera is still
easing in), which `getDrawnNodeIds` has always counted and the smoke check's
window is later than.

## Not done

* Labels: not touched here (another builder).
* Clusters and the density cap beyond the root's children: not reachable by
  a reader, so no fix could be demonstrated.
* A fast machine: the ramp and the per-frame numbers are from swiftshader.
* A ramp for edges (a line has no scale); they appear at half-way in.

## What the second review found (2026-12-19), and what this check cannot do

An independent review of round 2 removed each fix in a scratch copy and ran
the hover phases at the 500 boundary. Three things in this document read
stronger than they are, and two defects were left in the code.

**The page dither is weaker than its phase names.** A phase asks for ±12% and
is accepted once the camera reaches 85% of that, which is 10.2%: barely past
the 10% hold. The phase named for a 150 ms period delivered 15 switches in six
seconds, a period of about 800 ms, because the camera eases toward its target
and cannot swing faster. So in the page the bound of four tier changes a
second **cannot fail, with or without the dwell**: with the dwell removed the
page phases still pass. The dwell is tested by the model at the end of the
check, which imports the page's own `levelWithHold` from `js/lodManager.js`
and drives it with a synthetic distance; removing the dwell fails there and
only there. Setting the hold back to 6% fails in the page (11 tier changes at
±8%) and in the model. The outward side of the 900 boundary is never asserted:
the zoom floor stops the camera at +9.5%.

**A delayed tier change was reported and not drawn.** The dwell lets a change
land on a later frame. `updateLodState` did not mark the scene dirty when the
level changed, and the visibility pass runs only when something moved, so a
camera that came to rest inside the 300 ms left the page naming the new tier
while drawing the old one until the next touch. Fixed at merge: a change of
level marks the scene dirty.

**Lines to a depth that was ramping out still left in one frame.** The parent
end of a line was held to the depth test, and on a tier drop the parent is
inside the new limit by the strict rule while still fully drawn. Fixed at
merge: the parent end is tested on its ramp alone.

## Lines to a unit off the edge of the screen, and the selection's own chain (2026-12-19)

Found by `scripts/frontend_lineage_check.mjs`'s stage section, written to
check that a selected unit's link to its parent can be seen, and measured
before anything was changed.

A line was drawn only when BOTH of its ends were on screen
(`renderVisible` is false for a node the frustum culls). Two consequences,
both the owner's complaint in other words. With a depth-6 post selected and
the camera close, none of the six lines of its chain was drawn, not even its
own line to its parent, because the parent was past the edge of the view. And
during any pan or zoom, each unit that crossed the screen edge took all of its
lines with it in one frame. A line is now drawn when both ends are in the
scene and at least one is on screen; the renderer clips the rest.

Separately, a unit selected by link or search is exempt from the tier and was
drawn with nothing above it. Pulled back to Cosmic View, 3 of the 7 units of a
depth-6 chain were drawn and 1 of its 6 lines. The units above the selection
(eight at most) are now exempt from the tier as the selection is, their lines
and the selection's own lines are exempt from the depth rule, and the line from
the selection to its parent is the brightest on the stage.

| selected unit | view | units of its chain drawn on screen | lines of its chain drawn |
|---|---|---|---|
| depth-6 post (Senate) | as selected, Position View | 2 of 7 → 2 of 7 | 0 → 2 |
| | pulled back, Cosmic View | 3 of 7 → 7 of 7 | 1 of 6 → 6 of 6 |
| depth-6 post (NSF) | as selected, Position View | 2 of 7 → 2 of 7 | 0 → 2 |
| | pulled back, Cosmic View | 4 of 7 → 7 of 7 | 1 of 6 → 6 of 6 |
| depth-4 post (Labor) | as selected, Position View | 3 of 5 → 4 of 5 | 0 of 4 → 4 of 4 |
| | pulled back, Cosmic View | 4 of 5 → 5 of 5 | 1 of 4 → 4 of 4 |
| depth-3 unit (SSA) | as selected, Position View | 3 of 4 → 3 of 4 | 1 of 3 → 3 of 3 |
| | pulled back, Cosmic View | 4 of 4 → 4 of 4 | 1 of 3 → 3 of 3 |

Close in, most of a chain is past the edge of the view, which is as it should
be; the two lines the depth-6 posts gained are the selection's own line to its
parent and the root's, and the other four have both ends off screen. (The
selection and the root are always counted as on screen.)

Not measured: how many more lines a dense view now draws, and what that costs
on a phone. A line whose two ends are both off screen is still not drawn.
