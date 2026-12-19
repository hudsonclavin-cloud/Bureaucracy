# Do text labels appear and disappear when they should not?

Measured 2026-12-19 on the base `74d525c`, fixed in the next commit. Companion to
`docs/STABILITY_FINDINGS.md`, which is about nodes.

## What was measured, and how

`getLabelProbe()` in `js/graph.js` (hook `window.__bureaucracy_label_probe__`)
reports, for the last label pass, every candidate: its kind (halo, cluster,
brood badge, Whole caption), the id it names, whether it is shown, and if not
the cause (a page panel, another label, the brood's context box, behind the
camera, past the brood pool, held by the clearance rule), whether the node it
names is drawn, and its screen box. It stores a reference to the pass's
candidate list and each final box; nothing is computed unless the hook is
called.

`scripts/frontend_label_stability.mjs` samples every label pass in four
scenarios (boot tree; Executive Branch, Cabinet and two departments opened with
Expand; the left rail's depth button 4; the Whole lens) at 1400x900 and at
390x844 with touch. Phases: still (5 s), slow zoom out, orbit, slow zoom in,
then the zoom target wobbling +-2% and +-8% every ~110 ms at the resting
point and, outside Whole, at the three tier-boundary distances 900, 500, 250.

A **label reversal** is shown -> hidden -> shown (or the opposite) within
600 ms while the node it names stays drawn and inside the viewport (5% margin)
on every sampled pass. A label whose node left the screen, was culled, was
clustered or stopped being drawn is never counted: the first node probe did
that and blamed the wrong code (`docs/BURN_PLAN_2026-12-19.md`).

Also asserted on every sampled pass: no two shown labels overlap and none
overlaps a page panel; the selected node's label is not hidden by another
label or a wait (a panel may hide it: text is never drawn under a panel; under
Whole the selection is incidental by design and is not asserted).

## Before (base code, one full run per scenario)

Which nodes get a label sprite is not a second source of blinking. The pools are
filled by index but a sprite is only a canvas redrawn for the node it is given,
so which sprite a node gets changes nothing a reader sees. A label is absent
only when its node is not drawn (it leaves the candidate list at once), when the
brood passes 48 children (`nosprite`, never observed to flip), or when the
overlap pass hides it. The overlap pass has no memory between frames.

| scenario | labels shown (median) | still | +-2% | +-8% | sweeps | causes |
|---|---|---|---|---|---|---|
| boot desktop / phone | 3 | 0 | 0 | 0 | 0 | - |
| broods desktop | 9 | 0 | 1 | 0 | 14 (12 labels) | label 10, chrome 5 |
| broods phone | 5 | 0 | 0 | **28** (one label, 29 flips) | 1 | chrome 29 |
| depth4 desktop / phone | 3 | 0 | 0 | 0 | 1 / 1 | label / chrome |
| whole desktop / phone | 4.5 | 0 | 0 | 0 | 0 / 1 | chrome |

47 reversals in all. At rest and under +-2%: none worth the name (one in
`broods desktop`). The one large figure is a single badge sitting on the edge of
the inspector panel while the zoom wobbled +-8% (phone broods; it reproduced as
32 and 28 on two runs and not on a third). On desktop the same shape appeared
on one run as 30-31 reversals of one badge against another badge at the 250
boundary (`wobble8@250`), and not on the first full run: it is intermittent and
depends on where the camera comes to rest. In sweeps the single-digit counts
are labels crossing a panel or a neighbour while the camera moves fast.

No two shown labels overlapped anywhere, before or after (0 pairs on every
sampled pass; the overlap pass already guarantees it).

## What was changed

`js/graph.js`, `suppressOverlappingLabels` and the helpers above it: a label
that was **hidden** on the last pass must be clear of the panels and of every
higher-priority label by `LABEL_CLEARANCE_PX` (8) to come back; one that was
**shown** is hidden only by a real overlap. So no overlap is ever drawn, which
label wins a real overlap is unchanged, and two labels that merely touch stop
trading places. The selection's own label (priority >= 1,000,000) is never made
to wait. A label whose node was not drawn on the last pass is new and comes at
once. Memory is a `Map` per label kind, keyed by node id (cluster: source id),
one small record per node, allocated the first time a node is a candidate;
nothing else is allocated per label per pass (the pre-existing `{ ...bounds }`
spreads in the Whole nudge path are untouched). No fade was added, so
`prefers-reduced-motion` has nothing to respect.

Tried and dropped: a priority bonus for the label shown last pass, and a 350 ms
minimum time hidden after a collision. With the clearance rule in, removing
either changed no number the check can see, and the minimum-off hold created a
reversal of its own (a label held hidden after its collision cleared).

## After

| scenario | labels shown (median) | still | +-2% | +-8% | sweeps |
|---|---|---|---|---|---|
| boot desktop / phone | 3 | 0 | 0 | 0 | 0 |
| broods desktop | 8.5 | 0 | 0 | 0 | 6 (5 labels) |
| broods phone | 5 | 0 | 0 | 0 | 2 |
| depth4 desktop / phone | 3 | 0 | 0 | 0 | 0 |
| whole desktop | 4.5 | 0 | 0 | 0 | 0 |
| whole phone | 5 | 0 | 0 | 0 | 3 (one caption crossing the panel) |

11 reversals in all, every one in a sweep. The check bounds a sweep phase at 8
and a +-8% wobble at 2; still and +-2% at 0.

## Removing each part (scratch copies, broods scenario)

| removed | result |
|---|---|
| the clearance rule (margin 0) | desktop: fails, 30 reversals of one badge in `wobble8@250`; phone: 32/28/1 on three runs, fails on two |
| the selection's exemption | fails: the selected node's label hidden by the wait on 6 passes in `zoomIn` |
| "a label that was not a candidate last pass is new" | passes: the check could not see it; kept because it is the stated meaning of "goes at once", not because it is proved |
| the priority bonus, the minimum-off hold | passes either way, so not shipped |

## What this does not show

Rendering is software here (20-200 ms a frame), so 60 fps behaviour is not
measured; at 60 fps a label could change state more often per second but not
more often per frame. Sweeps are driven by wheel and pinch events at ~35 ms
spacing and are not repeatable to the pass; one full run per scenario is a
sample, and the intermittent cases above show a single run can miss them.
Residual sweep reversals are labels genuinely crossing a panel edge or a
neighbour while the camera moves; the rule cannot hold a label that is moving
under a panel.

## Changed at merge (2026-12-19): the clearance is for a picture in motion

An independent review found that the rule above made the picture at rest depend
on history: a label hidden during motion whose gap to a neighbour or a panel
ended up between 0 and 8 px stayed hidden for as long as the camera did not
move, though a fresh load of the same view would show it. The clearance now
applies only while the camera is moving. Once the camera has been at rest for
`LABEL_SETTLE_MS` (450 ms) one more label pass runs without it, and a label
with real room comes back. The review also noted that Whole-lens captions
(priority 1.6 million and above) are exempt from the rule, so the Whole rows of
the table above do not exercise it, and that the still phase of the check sees
only a handful of label passes, because a label pass runs only when something
moved.
