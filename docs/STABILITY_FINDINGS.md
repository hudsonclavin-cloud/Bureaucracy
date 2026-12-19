# Stability findings, 2026-12-19 (S1)

Check: `scripts/frontend_stability.mjs` (see its header). Per animation frame
and per node it records drawn or not and, when not, the renderer's own cause
(`unloaded`, `tier`, `cluster`, `culled`, `cap`, and `other`, which since the
fix means "waiting out its ramp delay"). A **reversal** is a change of
direction (shown, hidden, shown, or the reverse) whose hiding cause is not
`culled` and whose projected centre was inside the viewport (5% margin) on
both frames. Machine: swiftshader, 1400x900 (phone: 390x844 touch), shared
four cores, so frame times are this machine's.

Run: `CHROMIUM_PATH=/opt/pw-browsers/chromium node scripts/frontend_stability.mjs --modules <dir> --port 8201`

## Scenarios, and what each contains

| scenario | what it holds |
|---|---|
| boot | the boot tree: 5 nodes, 5 of them not reader-opened |
| broods | Executive Branch, Cabinet and the State department opened by click + Expand (46 nodes; 4 not reader-opened). A second department could not be clicked at that camera |
| deeplink | `#node=` to a depth-5+ node (18 drawn at rest) |
| depth | the left rail's depth 5 button: 3,847 nodes loaded, 3,789 renderable |
| whole | the Whole lens (key 5), 5,585 nodes loaded |
| phone | broods on a 390x844 touch viewport, two-finger pinch (a guess about the device, not a finding about it) |

Phases in each: still, slow zoom out to the floor, orbit far, slow zoom in to
Position View, orbit near, still, and a hover at 900, 500 and 250 units (the
zoom target nudged 4% either side of a tier boundary on alternate wheel
events, as a trackpad does).

## What was measured BEFORE any fix

| scenario / phase | metric | number | cause |
|---|---|---|---|
| any, monotonic zoom out, zoom in, orbit, still | non-cull in-viewport reversals | **0** | none found |
| broods, hover at 900 | nodes reversing | 7 nodes, 490 reversals in 838 frames (70 for one node) | `tier` |
| broods, hover at 500 | nodes reversing | 14 nodes, 938 reversals in 765 frames | `tier` |
| deeplink, hover at 900 / 500 / 250 | nodes reversing | 6 / 4 / 10 nodes; 480 / 300 / 590 reversals | `tier` |
| depth, hover at 900 | nodes reversing | **3,785 nodes**, 30,280 reversals | `tier` |
| depth, zoom out across Branch to Cosmic | nodes hidden in one frame | **3,785** (3,411 drawn to 4) | `tier` |
| depth, zoom in across Cosmic to Branch | nodes shown in one frame | **3,785** | `tier` |
| broods, zoom in across Branch to Agency | nodes shown in one frame | 14 | `tier` |
| all Structure scenarios | active clusters, at any frame | **0** | see below |
| all Structure scenarios | drawn nodes under 1.5 CSS px across | 0 (Whole at the floor: 6) | none |
| Whole | reversals, any phase | 0 | none |
| still phases | non-cull changes | 0 | the smoke assertion holds |

So the one reader-visible defect the check can demonstrate is **a tier boundary
crossed again and again while the camera hovers there**, and the one it can
see in a sweep is **a whole depth appearing or vanishing in a single frame**.
The first is the nearest thing found to "spotting in and out constantly": a
reader pausing a scroll at 500 units, or a trackpad's two-way deltas, flips a
whole level of the tree with every wobble.

**Not reproduced, and why.** Clusters and the density cap cannot be reached
by a reader in the shipped viewer. A node is exempt from both when its parent
is reader-opened, and every expansion the interface makes goes through
`expandNodesBatch(…, byReader = true)` (the Expand buttons, the depth buttons,
Expand All Below, search, links, the Whole lens). The only node opened without
that flag is the root, so the only nodes the cap could ever hide are the
root's own children; the check found one such node lost and regained within 14
frames under a pinch (`cap`, phone, zoom in) and nothing else. The hazards in
the brief that live in the cluster path (`collapseDistance` shrinking per
tier, clustering off at Cosmic and Position, the collapse test reading
`camera.position` while the tier reads `orbitPosition`) have no node to act on
and were **not demonstrated and not changed**. `DENSITY_HOLD_FRAMES` is the
same: only that one node ever met it. Sub-pixel sparkle: no Structure scenario
draws a node under 1.5 px; Whole draws 6 at the far floor, which a screenshot
check would have to judge [not measured].

## Fixes, each against its measure

1. **Tier hold** (`js/lodManager.js`, `levelWithHold`, `TIER_HOLD_MARGIN` 6%):
   a tier is kept until the camera is 6% past its boundary in the direction of
   the change. Hover reversals: broods 7 / 14 nodes to **0**, deeplink 6 / 4 /
   10 to **0**, depth 3,785 nodes to **0**. A monotonic sweep still crosses
   each boundary once, as it must.
2. **Time-based tier ramp** (`js/graph.js`, `tierMixAt`, `TIER_STAGGER_MS` 320,
   `TIER_FADE_MS` 200): what a tier (or the selection's exemption) starts or
   stops drawing now waits a delay fixed by the node's id, then grows or
   shrinks over 200 ms to exactly the scale it would have had. A ramp of a node
   off screen is settled at once, so a node cannot come back half-faded (found
   by this check: one node drawn for nine frames after its tier was gone). It
   is a drawing state only: no lens size or colour is touched. Spread of the
   tier-caused changes at a crossing, first to 90th percentile, in ms:
   3,785 nodes (depth): 222 appearing, 356 vanishing; 7 to 14 nodes (broods):
   192 to 199 appearing, 173 vanishing; 18 nodes (deeplink): 246 to 249. A group
   of 4 or 9 nodes can land narrower (67 and 150 ms) because their delays are
   a hash of the id; each of those nodes still takes 200 ms to grow. On this
   machine's 70 to 200 ms frames the depth tree's ramp reaches the screen as a
   few steps, so its largest one-frame change fell 3,785 to 1,433 to 1,771 here;
   at 60 fps the same ramp is spread over about twenty frames [not measured on
   a fast machine].
3. **Root's children exempt from the density cap** (`applyDensityCap`): the
   only node the cap could hide, lost and regained in 14 frames under a pinch,
   no longer is. Reversals phone/zoom in: 1 to **0**.

## Still true after

Zero non-cull in-viewport reversals in every scenario and phase (boot, broods,
deeplink, depth, whole, phone). Still-camera phases: zero changes of any
cause except frustum culling in the first seconds after an expansion
(depth, 290 to 308 culled changes while the camera is still easing in), which
`getDrawnNodeIds` has always counted and the smoke check's window is later than.
