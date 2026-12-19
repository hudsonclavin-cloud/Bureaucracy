# HANDOFF — read this first, then CLAUDE.md

> **Updated 2026-12-06.** The 2026-11-16 scheduled update cycle ran, ten hours late: GitHub created the event at
> 19:36Z for a 09:17Z cron, the cycle finished clean in hold mode, and it pushed `update/2026-11-16-43941153197` but
> could not open a pull request (the repository forbids Actions to do so), so its record sat on that branch alone;
> merge `48b72ff` carries it into the pull request 15 tree, and GitHub's `main` did not have it on 2026-12-06. An
> earlier version of this paragraph said it never fired; that was wrong (CURATION.md §36.1). **1 of 3 scheduled clean
> cycles is recorded; it counts for the streak on `main` once that tree is merged there (the streak is read from the
> checkout's `update_cycles.json`).** A rehearsal of that cycle (the day is not recorded) showed the change budget
> passing the first month of fiscal year 2027, so `anchor_fiscal_year_changes` now
> holds it for a person, the workflow retries on the 16th to 18th with one cycle per month, and the statement's
> registry lag is 15 days (CURATION.md §36). Open, the owner's: keep the last COMPLETED fiscal year as the headline
> with the new year beside it, or let the headline become the new year to date (§36.3). The pay leads
> (docs/PAY_LEADS.md: 109 when found, 75 open now; CURATION.md §37): the assistant, not the owner, closed 34 of them on
> 2026-12-01 as clear "not this post" cases (each row of `data/curation/pay_lead_decisions.json` says "Reviewed by the
> assistant ... not by the owner"; deleting a row reopens the lead), and the 75 still open are the owner's. The $3.15tn
> of printed programme lines still apportioned to estimated children (criterion 4b) is not worked; analysis from a
> stopped session is not kept.
>
> **What the owner must do or decide (2026-12-06; everything here is already recorded in CURATION.md or was found by the
> reviews of pull request 15, and none of it is decided by this repository).**
> 1. *Merge pull request 15 before 2026-12-16.* It carries the 2026-11-16 record, which counts for the streak only once it
>    is on `main`, and the fiscal-year rule, the retries and the guard, none of which `main` has (checked 2026-12-06: its
>    workflow's cron is the 16th only). A scheduled run uses the default branch's workflow and code (GitHub's documented
>    behaviour, not tested here), so a December firing before the merge would run the old code without the hold, and the
>    history entry its branch carried (six rules, dated after 2026-12-01) is one the gate of the pull request 15 tree
>    refuses (CURATION.md §36.4, §36.2).
> 2. *The repository setting "Allow GitHub Actions to create and approve pull requests"* (Settings, Actions, General,
>    Workflow permissions) is off, and is the owner's to turn on (§32.3). Off, each scheduled cycle ends with an `update/`
>    branch, a compare link in the job summary and one open `update-cycle` issue, and a person opens the pull request. On,
>    the workflow opens it, but by GitHub's documented behaviour (not observed here) a pull request opened with the
>    workflow's own token does not trigger `tests.yml`, so it would carry no `tests` check; the cycle's report records the
>    suite, gate and smoke results it ran itself.
> 3. *The move into fiscal year 2027.* The December cycle is expected to be held for a person (a designed hold).
>    Merging its branch is the approval, and it is what makes the site's headline costs the new year's first months (one
>    if the cycle takes October's statement, two if November's) unless the alternative is built first (§36.3): keep the last COMPLETED fiscal year as the headline with the new year beside
>    it. That choice is open. The branch must be merged before the January firing, or January meets the same rollover
>    against `main`'s old graph and is a designed hold as well; with that merged, and January's branch merged before the
>    February firing too, the third clean scheduled cycle is expected on 2027-02-16 (§36.4).
> 4. *Units FWD files under another name* (CURATION.md §35.3): FWD's August 2026 table lists the codes of BSEE and the
>    Defense Acquisition University as "MARINE MINERALS ADMINISTRATION" and "WARFIGHTING ACQUISITION UNIVERSITY" and prints
>    nothing under BOEM's; the graph keeps their March 2025 FedScope counts under the old names and no review-queue entry
>    says so. Rename, alias or leave: the owner's call.
> 5. *The 75 open pay leads* (docs/PAY_LEADS.md) are the owner's answers; the assistant closed 34 and said so.
>
> **Updated 2026-11-03.** Everything below is the state at 2026-10-12 and is out of date in its numbers. The
> current state is `docs/DEFINITION_OF_DONE.md`'s finish-line table, `docs/NEXT_CYCLE.md` and `CURATION.md`
> §28–§35. What changed since: criterion 2 was **redefined** on 2026-11-03 (every post is priced, carries a
> documents-checked blank, or is a lead for the owner; the strict count, 3,221 unpriced, is still printed;
> CURATION.md §34); `scripts/find_pay_leads.py` (no AI) finds the 109 open pay leads and
> `.github/workflows/pay_leads.yml` will keep one issue open for them once merged and run (it has not yet run on GitHub; the agent workflow `go_loops.yml` is gone);
> OPM's Federal Workforce Data is the headline headcount, FedScope's payroll stays dated March 2025
> (CURATION.md §35); criterion 4(a)'s gap is 0 and criterion 3 reads 0 open. Three scheduled hold-mode update
> cycles must run clean before the owner's `--publish` switch; the first ran 2026-11-16 (see the 2026-12-06 note above).

Written 2026-10-12 at the close of a long session. `CLAUDE.md` is the full
record (why every rule exists); this file is the short version of **where
things stand and what to do next**. Where they disagree, the code wins, then
CLAUDE.md.

## State at handoff

- `main` = `claude/serene-darwin-a79mop` = **33dc0eb**, pushed, working tree
  clean. All temporary agent branches and worktrees were deleted (every one
  was already merged into main).
- **Full pass check on 2026-10-12: green.** All 26 `scripts/derive_*_evidence.py`
  re-run from committed fixtures → no change except `readOn` dates; rebuild →
  `graph.json` identical field-for-field except dates; the three generated
  reports byte-identical; gate `PASSED`; suite 2,234 passed / 1 skipped;
  browser smoke `ok: true`. Nothing is stale.
- Treasury anchor: the **2026-09-30** Monthly Treasury Statement, the fiscal
  year's close (`tests/fixtures/mts_table5_2026-09-30.json`), fetched by the
  first live update cycle on 2026-10-22 (CURATION.md §30.4): anchor
  $7,395,799,983,313, 173 measured nodes, 171 of them moved against the
  August statement. The 2026-08-31 fixture stays committed for the tests
  pinned to it.

## Headline numbers (published graph)

| | |
|---|---|
| Nodes | 5,510 |
| Measured costs (Treasury lines + root) | 172 (cover ~99% of the anchor) |
| Positions | 4,591 — **1,258 priced**, 3,333 unpriced |
| Unpriced by reason | unreached 2,158 · multiplicity 611 · beneath replaced VA units 432 · not federally paid 112 · listed no rate 20 |
| Staff payroll (OPM FedScope, Mar 2025, civilian basic pay) | 178 orgs; top-level $185.1bn for 1.65M civilians |
| Spending by object class (USAspending, FY2025 obligations) | 86 agencies incl. all 15 departments; staff pay (11.x+12.x) $595.0bn of $10.09tn obligations |

Cache stamp: `?v=20261022d` (bump index.html, js/ui.js, js/graph.js together
on any JS change).

## 2026-10-22: two definition-of-done criteria closed (see CURATION.md §23–24)

- **Criterion 3 (Evidence).** `verificationNoDocument` publishes a recorded
  reason where no official document can be read (the verifier's name floor or
  the nomination ledger's latest decline). `scripts/report_evidence_coverage.py`
  → `docs/EVIDENCE_COVERAGE.md` is the measure: 870 current organisations,
  631 with a method, gap **247 → 40** — every one a document that WAS read and
  does not carry the graph's name (17 subcommittees absent from a complete
  committee list, 17 units whose page labels another wording, 4 groupings,
  the Eisenhower library and one more): curation or rename decisions.
- **Criterion 1 (Money).** `costNoDocument` is the explained blank: every
  organisation left with only an estimate names the seven held money
  documents (version, digest, names checked) and whether any prints its name.
  `docs/COST_COVERAGE.md`: bare estimates **359 → 0** (341 explained blanks,
  18 named in a held document without a licensed figure — the route to a few
  more sourced figures, §24.4).
- **Criterion 2 (Pay), measured and explained but NOT closed.** `payNoDocument`
  (CURATION.md §25) sits on all 3,221 posts with no pay claim and no employer
  block: the six held title-listing pay documents (Executive Schedule, current
  Plum export, PLUM archive, White House roster, Manual leadership tables,
  Schedule 8 footnote), each with digest and count, and whether any prints the
  title (663 yes — stamped titles under other organisations; 2,558 no). The
  list sits once on the root as `__heldPayDocuments`. By the definition's own
  "0 in the four reasons" the gap is unchanged at 3,221: an explained blank is
  not a terminal reason. `docs/UNPRICED_POSITIONS.md` prints the verdict per
  post.
- **Criterion 4(a) (Lists), measured as one number.** `data/curation/
  list_dispositions.json` (CURATION.md §26) disposes of every list entry that
  reaches no node (403) and every curated committee name the complete lists
  lack (21); `scripts/report_list_reconciliation.py` → `docs/LIST_RECONCILIATION.md`.
  **Gap 19** = 3 unsure (§13.6) + 16 real units not yet added (routes in §26.4:
  a toptier-reporter licence would add eight at once).
- **Criterion 4(b) and the reader feature "totals add up visibly".**
  `treasury_sum` (CURATION.md §27) on all 57 measured units whose Table 5
  header has parts: each part, where it landed, the sums, not attributed 0
  everywhere. $2.88tn beneath 22 units is apportioned to estimated children
  and now named part by part on the parent's panel.
- Still open in the definition of done: criterion 2's count itself, 4(a)'s 16
  addable units, whether to stop (rather than show) the $2.88tn apportionment,
  5–7 self-update, change history and export.

- **Criterion 6 (Freshness), 2026-10-22.** `data/source_registry.json` (27
  sources) derived onto the graph root as `__sourceRegistry` by
  `data_pipeline/freshness.py`; the panel's `#info-freshness` block marks a
  source overdue against the reader's date; `docs/SOURCE_REGISTRY.md` and
  `--due` list what the update job should try. Today: the September Treasury
  statement is expected and not in use; FedScope (March 2025) and the AUSA
  pay chart (2025) are overdue. CURATION.md §28.

- **Change history, budget and review queue, 2026-10-22.**
  `scripts/build_change_history.py --record` diffs the committed graph
  against the build (`data_pipeline/changes.py`), writes
  `output/change_history.json` (the site's "What changed" card and the
  panel's per-node lines), `data/audit/review_queue.json` (53 open: 40 name
  questions, 10 headcount disputes, 2 overdue sources, 1 placement
  disagreement) and `docs/CHANGE_HISTORY.md`; exit 3 means the change
  budget held. The gate checks the latest entry against the graph and the
  queue against the graph's disagreements. CURATION.md §29.

- **The update job, 2026-10-22.** `scripts/update_cycle.py --plan|--hold`
  (fetch what the registry says is due with a per-row content check, derive,
  rebuild, reports, gate, suite, smoke, change budget; report in
  `output/update_cycle_report.json`; `--publish` refused until three clean
  held cycles) and `.github/workflows/update_cycle.yml` (16th of each month
  and on demand, hold mode, opens a pull request; merging publishes). No
  scheduled cycle had run when this was written. *Superseded 2026-12-06
  (CURATION.md §36.1–§36.2): the workflow cannot open the pull request, it
  pushes a branch and a person opens it from the compare link, and merging is
  still the publish step; in the pull request 15 tree it fires on the 16th to the
  18th with one cycle per month (`main`'s workflow still fires on the 16th only).
  The first scheduled cycle ran on 2026-11-16, ten hours late, and its record is
  not on `main`.* CURATION.md §30.

- **Export, 2026-10-22.** `scripts/export_flat_csv.py` writes `output/nodes.csv`
  (one row per node, 55 columns, figures the nodes' own); the "Download" card
  offers it with both graph copies, the change history, the registry and the
  base graph; the gate checks the CSV beside the graph. All four reader
  features of the definition of done are built. CURATION.md §31.

## Next actions, in order

0. **The first live cycle was run from the sandbox on 2026-10-22 (CURATION.md
   §30.4)**: it fetched the September statement, rebuilt, was held by the
   suite on August-pinned tests (re-pinned) and by a job ordering defect
   (fixed). The next cycle is the workflow's. **Run the update cycle (built
   2026-10-22, CURATION.md §30).**
   `python scripts/update_cycle.py --plan` lists what is due;
   `python scripts/update_cycle.py --hold` fetches it (the September statement
   through the crawler's functions into a dated fixture, the AUSA chart in
   place), re-derives, rebuilds, runs the gate, the suite, the smoke check and
   the change budget, and writes `output/update_cycle_report.json`. Expect
   the first live run to be HELD: `tests/test_treasury_header_sums.py` pins
   nine sums to the cent against the August rows and must be re-pinned
   against the new fixture, and `docs/GO.md`'s `--treasury-rows` path moves.
   The monthly workflow (`.github/workflows/update_cycle.yml`) fires only
   once it is on `main`; merge this branch, then use "Run workflow" for the
   first cycle rather than waiting for the 12th. Three clean held cycles
   before the owner switches it to `--publish`.
1. **September Treasury statement (~Oct 14–15).** It closes FY2026, so every
   measured cost moves (~1/12 up) and estimates shift. The update job above
   does this; the manual procedure stays recorded:
   ```bash
   python -c "import sys,json,datetime;sys.path.insert(0,'.');from data_pipeline.crawler import treasury_outlays as t;d=t.fetch_latest_record_date(timeout=60);print(d)"
   # if d == 2026-09-30: fetch rows with t.fetch_rows_for_record_date(d) and write
   # tests/fixtures/mts_table5_2026-09-30.json in the SAME shape as the 08-31 file
   # (keys: api_url, fetched_at, record_date, rows). Keep 08-31 and latest.json untouched.
   python scripts/regenerate_published_graph.py --treasury-rows tests/fixtures/mts_table5_2026-09-30.json
   ```
   Then: regenerate the 4 reports (`report_cost_coverage`, `report_unpriced_positions`,
   `report_research_prompts`, `report_evidence_coverage`), gate, full suite, smoke, update the
   `--treasury-rows` path in `docs/GO.md`, commit, push main + branch.
   Report which measured nodes moved and by how much.
2. **"Committed vs paid out" (owner decision, open).** `spendingByKind` is
   FY2025 *obligations*; summing agencies double-counts intragovernmental
   transfers ($10.1tn vs ~$7tn outlays). If the owner wants cash, show gross
   outlays by class (already in each minor-class row) and/or set it beside the
   Treasury figure.
3. **Payroll gaps.** FedScope's "DEPARTMENT OF THE ARMY/NAVY/AIR FORCE" civilian
   rows match no node (deliberately — civilian dept ≠ uniformed service). Needs
   a curation decision (add civilian-department nodes) before ~$65bn of payroll
   can land.
4. **Still-open curation decisions** (recorded, not taken): re-homing the 432
   VA medical-centre posts (declined until VA publishes centre→VISN mapping,
   CURATION.md §10/§19.23); merging the NEC and Office of Administration
   duplicate director nodes; the Army/Navy/Air Force civilian-department nodes.
5. **Viewer size margin** is ~141 KB (`graph.min.json` must stay under half of
   `graph.json`). Next field added may trip it; the planned fix is to store the
   461 member-seat blocks once (`SHARED_DOCUMENT_BLOCKS`), never to loosen the rule.
6. **The proxy allowlist (owner action).** This session's agent proxy refuses
   every `.gov` host (`scripts/probe_network_access.py`: 327 refused at the
   tunnel). Nothing in CURATION.md §22.1 can be fetched until the owner widens
   it: `python scripts/probe_network_access.py --allowlist` prints the list.
   First fetches once it opens, in order: the Combined Statement FY2025
   chapters (fiscal.treasury.gov), the Senate Report Part I (govinfo), the SES
   career-reserved notice (govinfo), GAO's 2026 pay tables (retry; 403 last time).
7. **Decided 2026-10-20 (yes) and built:** a chamber's disbursement figure is
   the HEADLINE of the 46 committees and House officer offices carrying one
   (fourth in the sourced-figure order, labelled by period; the estimate stays
   withheld behind its button). Cache stamp `?v=20261020b`.

## Design system (2026-10-12, three slices, all on main)

Both views now share one look, "Ledger ink", in `css/shell.css` (tokens +
the universe shell) and `css/atlas.css` (the directory on the same tokens):
ground #0A0E14, gold #D4B25A / #EDD27E, the branch hues the data draws,
Playfair for names and headline figures, IBM Plex Sans for reading text,
Plex Mono for numbers and labels, nothing under 12px. The shell is a 60px
top bar (`#topbar`: wordmark, `#search-wrap`, `#view-switcher`, `#stats`),
a 264px left rail (`#left-stack`, now holding `#depth-ctrl` and `#legend`
in its flow), the full-window `#canvas`, and a 400px `#info-panel`. Every
id and class the JS and the smoke check query is unchanged. `ui.js`'s
`renderChildrenList` lists units before posts with a figure per row by the
headline's own rule; `graph.js` paints its badges and clear colour in the
same language. A fourth slice made an expansion legible: the selected
node's children carry name badges (`updateBroodLabels`, 48 at most, thinned
by the overlap pass; type and count beneath, never a figure), everything
outside the selection, its ancestors and its brood is tinted toward the ink
through the instance colour (`refreshFocus`, a selection state, never a data
claim — base colours and sizes are untouched), brood edges draw in the
child's hue, collapsed sibling clusters shrink, dim and keep their badges out
of the brood's screen area, and "Expand All Below" frames the whole subtree
it drew (`frameSubtreeOf`; it reads `visible`, never `culled`, which is last
frame's frustum and left 137 of the White House Office's 249 out of the fit
on the first try). Cache stamp: `?v=20261012b`.

**Lenses (2026-10-14, slice 5).** The universe answers four questions,
switched by `#lens-ctrl` in the left rail or keys 1–4 (never while typing):
**Structure** is the branch-hue drawing above, unchanged; **Money**,
**Evidence** and **Pay** recolour every node from one published field,
with a key that says what each colour is (`LENS_LEGENDS` in `ui.js`) and
the brood badges saying the verdict in the panel's own words. Each is one
reader in `graph.js` — `evidenceVerdict` (verificationStatus, with
checked-not-found, host-refused and never-checked told apart as `ui.js`
tells them apart), `payVerdict` (the claim `PAY_STAND_IN_ORDER` would head
the figure with: office-rate, incumbency, a range, not federally paid,
unpriced; a unit is dark, "a unit has no salary"), `moneyVerdict`
(cost_status; an estimate takes a colour only while the estimates box is
ticked, which `ui.js` forwards through `setShowEstimateFigures`) — and the
colour, the badge and the size all draw from that one verdict so they cannot
disagree. Under a lens the batch materials go neutral and the instance
colour carries the verdict (`applyLensMaterials`); Structure restores the
verification profile exactly. **Money is the only lens that changes a
size**, and only for a figure a record states or an estimate the reader
opted into: radius ∝ the fourth root of the figure, clamped 0.7–2.6, the
root untouched; everything else draws at 0.7. Subtree count is never a
size, which CLAUDE.md records as the dishonest proxy. Under Evidence a
hierarchy edge is the placement claim for that edge: bright where
`placementVerified`, dark where the parent has no page, grey where nothing
checked it. The lens is remembered per browser (`lens` in the prefs blob)
and `window.__bureaucracy_lens_verdict__(id)` exposes the verdict so the
smoke check compares the picture with the served graph (one section,
examples picked from the data). Cache stamp: `?v=20261014a`. Orbits, the
fifth concept on the design canvas, was dropped on the owner's decision.
Also fixed in passing: `rowFigure` read "$1.27 billion" as $1, so every
estimate in the inspector's child list printed "$1 ~"; and `frameSubtreeOf`
stamped `lastUserDrillAt`, which let the camera-driven auto-expansion open
nodes outside the subtree for four seconds after "Expand All Below" — on
the Interior, the Council of Economic Advisers' 95-node brood. The smoke's
subtree check compares loaded ids now, not counts, and waits for the
expansion queue to drain before it measures (`__bureaucracy_loaded_node_ids__`,
`__bureaucracy_pending_expansions__`).

**Whole (2026-10-14, slice 6, the owner's ask: "to see how enormous each
branch is").** Key 5. The LOD tiers exist to keep a far camera from
drawing 5,510 dots; this lens is the reader asking for exactly that. It
loads the rest of the tree (`expandProgressively(Infinity)`, a no-op when
loaded), swaps the tier for `WHOLE_LOD` (no depth cap, no clustering, a
density cap that never binds, halos on), draws every node at one SCREEN
size (`WHOLE_NODE_SCALE` × a distance term, so dots do not become balls
when the reader zooms in), colours every node — posts included, 83% of
them — by the branch it sits under (`wholeHue`, cached), fades the 5,510
edges to 0.1, lifts the zoom floor to 0.07 and the far plane to 20,000,
and frames the tree to the stage the rail and the inspector leave
uncovered (`frameWhole`: horizontal fit against the uncovered width, the
focus shifted to its centre). A branch's caption sits at the centre of its
mass (`wholeMassCentres`), not on the branch node beside the root where
the four halos overlapped, and reads "536 units · 3,489 posts in this
graph · $X measured" — `wholeCaption`, counted off the data; the figure
only where a record states one, "≈ … estimate" only when the estimates
box is ticked. The key's note says in words that a mass is this graph's
depth of curation, not the government's size. Whole is never the
remembered lens: a reload comes back to Structure. Two defects fixed on
the way: `refreshFocus` keyed on the selection alone, so slots assigned by
a later expansion kept the mesh's default white under any lens — the
loaded count is in the key now; and `getLabelDistanceScale`'s ceiling of 4
left a far caption unreadable (14 under Whole). Cache stamp:
`?v=20261014b`.

**Presentation readiness (2026-10-14, slice 7).** The owner is showing this
to a class; a pass over what a student clicking around would catch. Camera:
the focus now sits in the UNCOVERED stage — `stageGeometry` reads the rail
and the inspector off the DOM each frame and `stageShift` slides the picture
so a selection is centred between them (it was centred in the canvas, so
every Executive brood, laid down-right, landed under the inspector); the
shift is applied to a copy, never to the lerped `orbitPosition`, because the
first version compounded it twelve-fold through the 8% lerp and the LOD read
the far-off camera as Office View. Selecting a node whose children are
already on the stage frames the brood (`focusNode` → `frameBroodOf`), and
both frame fits use the stage's width. A node nearer the camera than the
focus no longer looms (`nearFactor` in `setNodeMatrix`): a sibling on the
near side of a brood's shell drew as a disc three times its neighbour.
Context cluster rings are half size and dimmer, and a ring's pixel ceiling
fell 92 → 60. Panel: the Executive Branch's estimate (≈$7.15T under a $6.81T
root) now says it is the one unmeasured sibling taking the whole remainder
and names the −$358B receipts line that makes it exceed the parent, where it
said "weighted by staff count" (`soleRemainderNote`); an estimate that a
sourced figure contradicts by more than 3× says so beside it
(`sourcedDisagreementNote` — the EAC's ≈$550M share against OMB's figure);
OMB figures print with the sign leading; zero object-class rows are not
printed; the reading guide has a "Five lenses" point. Known, left as is and
worth saying to the class: the Executive Branch is `partial` (one document,
whitehouse.gov; the Manual has no entry for a branch), "Deputy Secretary of
Department of Commerce" is the one templated title no document in hand
names, the CEA carries two nodes both named "Member, CEA", eight measured
units publish negative net outlays as the Treasury prints them (GSA, TVA,
FDIC, the Mint, the EOP…), and with the estimates box ticked the subtree-size
shares under "Other Independent Agencies (25+)" are identical ≈$0.55B for
units a twentieth of that — the box is off by default and the new caveat
names the sourced figure. Cache stamp `?v=20261014c`.

**The independent establishments, and Whole as a sphere (2026-10-14, slice
8, the owner's ask).** "Independent Establishments & Government
Corporations" swept across the Judiciary's sector as a reader orbited: its
direction (−0.46, −0.68, 0.57) was blended a third of the way toward the
Executive and again toward its anchor, landing it under the Constitution
between the branches. It is now a sector of its own, `independent:
(0.62, −0.28, 0.73)` — out of the branches' plane toward the viewer, on the
Executive's side (straight +z was tried first and projected across the
Constitution from the front) — with the regulatory commissions behind at
−z; a sector root takes almost none of its parent's direction
(`SECTOR_BRANCH_KEYS`). Its 49 units the curated file colours executive red
draw independent green, and the regulatory commissions' two draw orange
(`getNodeColor`, by id prefix; posts keep the grey). Under Whole the tree is
laid out as one sphere (`applyWholeLayout`): an equal-area treemap in
(longitude, height) — a rectangle's area there is its solid angle — split
two ways by leaf count, so each branch and each Executive sector is one
contiguous patch, every leaf on the crust at radius 760, every unit inside
at a radius set by its depth, the Constitution at the centre. The forces
are off while it stands, depth fog sinks the far hemisphere, it turns on its
own until the reader takes hold of it and four seconds after they let go,
captions sit over their own patch and rank branch > sector > root whatever
is selected, and leaving Whole animates every node back to the layout it
had (`restoreWholeLayout`). The smoke check samples leaves by branch and
reads the sector's position back in Structure.

**The globe in relief (2026-10-15, slice 9, the owner's ask: "the radius of
the sphere should be expanded to show the true density of certain
branches").** `WHOLE_SPHERE_RADIUS` 760 → 1,080, so the crust breathes at
the same frame, and the crust is no longer one radius: each of the root's
children takes a factor `1 − WHOLE_RELIEF + WHOLE_RELIEF·√(share)` of its
share of the leaves against the largest branch's (`WHOLE_RELIEF = 0.2`), and
every node beneath it takes its branch's, so the Executive's patch stands at
the full radius and the Judiciary's sits in — the same leaf count the patch
area already carries, shown a second way. Note the honesty limit: an
equal-area treemap puts one leaf per equal patch of crust by construction,
so node density per unit of surface is uniform everywhere; what varies
between branches is patch AREA and now HEIGHT, both this graph's curation
depth, and the lens note and the reading guide say so. The alternative —
equal angular lunes per branch, under which the Executive would read as
crowded — was not built, because it would make a drawing choice look like a
fact about the government. The smoke check samples 48 leaves, groups them by
branch, asserts each branch's leaves sit on one shell (spread < 5) and that
the shells order by leaf count. `docs/RESEARCH_PROMPT_5_DEEP_RESEARCH.md` is
four hand-written deep-research prompts (Perplexity / GPT): cash flow per
branch, verification of unsourced units, verification of unsourced posts,
and a pay document for every unpriced post. The first single-prompt version
was declined by Perplexity for asking coverage counts without the node lists,
so each prompt now names CSVs from `scripts/export_research_pack.py`
(`output/research_pack/`, gitignored) to attach, and forbids estimated
counts; `tests/test_export_research_pack.py` holds the lists to the graph. Cache stamp `?v=20261015a`.

**The fifth research pass, sorted, and the House's officers priced
(2026-10-20).** The owner returned the pass's twelve files; `CURATION.md`
§22 sorts them into documents to fetch once the proxy admits the hosts (the
Combined Statement FY2025, the Senate Report Part I, OPM's career-reserved
SES notice, GAO's pay tables), leads that need a reviewed identification
first, and leads with no usable document (the SF133 workbooks sit behind a
`Disallow: /`; the Congressional Directory prints addresses and no officers;
the pass's "OFFICE OF GENERAL COUNSEL" → Legislative Counsel match was
wrong). The one build the committed documents allowed landed: the House's
Statement of Disbursements prints the House's own officers as organisations,
and `committee_disbursements.py` now prices six of the eight Office nodes
under `leg-house-admin` through `HOUSE_OFFICE_ROWS` (reviewed, re-checked
each run), an office total being the sum of a RUN of programs the module and
the gate both re-add to the cent. The block is the same field marked
`unitKind: house_officer_office`; the validator, the exporter and the gate
each key on the mark and the id. The Parliamentarian is refused by the scale
rule and the Chaplain is printed nowhere. Exactly the eight siblings moved
(the Clerk $34.2m → $14.4m, the SAA $3.8m → $18.9m, the CAO $45.6m →
$52.1m); 46 shares are weighted by a payout, 3 implied; the coverage
report's "with a sourced figure beside" class 62 → 68. Made the headline the
same evening on the owner's "yes" (see Next actions 7). Cache stamp
`?v=20261020b`.

Left deliberately undone: a fiscal-anchor chip in the top bar (the figure
lives in `#data-provenance`, computed from the graph — a static chip would
go stale on the next statement); collapsing the long provenance prose
blocks in the inspector into `<details>` (the smoke check reads them with
`innerText`, so hidden text would fail its assertions until those checks
read `textContent`); and any camera offset for the rail and inspector.
The design canvas the slices were built from is in Hudson's Claude
artifacts ("Bureaucracy — Unified Explorer").

## Non-negotiable rules (short form — CLAUDE.md has the reasons)

- Never claim more than the evidence supports; zero is never published; no
  person's name is ever read, stored or printed.
- Fetch fixtures only via `python scripts/fetch_fixture.py <url> <path under tests/fixtures>`;
  a refusing host is recorded, never worked around; never disable TLS or unset the proxy.
- Never hand-edit `data/federal_gov_complete_1.json`, `data/verification/*`
  or `output/*` — use the sanctioned writers / derive scripts / regenerate.
- Every gate rule pinned by tests in both directions.
- Before push: derive → regenerate → reports → gate → full suite → smoke
  (`CHROMIUM_PATH=/opt/pw-browsers/chromium-1194/chrome-linux/chrome node scripts/frontend_smoke.mjs`,
  check the output says `"ok": true`, not just exit code).
  Since 2026-12-19 the same goes for the four other browser checks when `js/`
  or `css/` changed: `frontend_stability.mjs`, `frontend_label_stability.mjs`,
  `frontend_lineage_check.mjs`, `frontend_money_check.mjs` (same flags; each
  prints `"ok"` and its measurements).
- Push: `git push -u origin main`, then `git branch -f claude/serene-darwin-a79mop main && git push -u origin claude/serene-darwin-a79mop`.
- Commit trailer: the `Co-Authored-By: Claude <model> <noreply@anthropic.com>` line the session is given, and the session line.

## Environment gotchas seen this session

- Disk allowance is tight (~1.5 GB free). Agent worktrees fill it; remove them
  after merging. Run pytest with `-p no:cacheprovider` if the cache write fails.
- Merges between agent branches conflict only in `output/*`: take ours, then
  regenerate — never hand-merge generated JSON.
- `uscode.house.gov` intermittently serves a 200 "Under Maintenance" page;
  delete such fixtures and use govinfo's 2024-edition rendering via its link service.
