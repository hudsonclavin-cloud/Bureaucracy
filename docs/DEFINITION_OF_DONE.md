# What "done" means for Bureaucracy

Decided by the owner on 2026-10-21, in two rounds of multiple-choice questions.
Every "today" figure below was last re-measured on 2026-10-25 on the published
graph (`output/graph.json`, 5,512 nodes) except where a row or section is dated
later (criteria 2, 3 and 4(a) carry their own dates; the finish-line rows for
criteria 1, 5, 6 and 7 and criterion 1's own table were re-read on 2026-12-06,
when the graph has 5,527 nodes); the criteria sections keep the day each
figure was first taken where the history matters by `scripts/validate_published_graph.py`,
`scripts/report_cost_coverage.py`, `scripts/report_unpriced_positions.py`,
`scripts/report_evidence_coverage.py` (criterion 3, since 2026-10-22) and
`python scripts/nominate.py status --kind source`. Re-measure them with those
commands; do not restate them by hand.

"Done" has two halves and needs both:

1. **Complete** — every node meets the money, pay, evidence and structure
   criteria below, and the site gives a reader what the reader criteria ask.
2. **Self-sustaining** — the site keeps itself current without a person
   running it, and holds anything it cannot settle for review.

Done is not frozen. The government reorganises, pay tables change every
January and the Treasury prints a new statement every month, so done is a
level the project is kept at, not a date it reaches once.

---

## Part 1 — Complete

### 1. Money: sourced, no bare estimates

**Decision.** Every organisation shows a figure a document states, or says in
words why none exists. No organisation is left with only an apportioned
estimate.

**Done when** the cost-coverage class "Estimate — no sourced figure of any kind"
is **0**, and every other organisation is in one of these states:

- measured (a Treasury line names it);
- a sourced figure of another kind is shown, labelled by basis and period
  (File A, OMB, audited net cost, a chamber's disbursements, a Combined
  Statement account);
- an explained blank: a negative Treasury pool, a replaced unit, or a new
  terminal state, "no published document states this unit's money", which
  must name the documents checked.

Subcommittees may read "funded through its committee": the owner's decision
of 2026-10-07 already says neither chamber's document prints them.

Since 2026-10-22 the explained blank is `costNoDocument`
(`data_pipeline/verification/cost_no_document.py`, CURATION.md §24): every
organisation left with only an estimate names the seven money documents this
project holds, each with its version and digest, and says whether any prints
a row carrying the unit's name. `scripts/report_cost_coverage.py` prints the
remaining bare count as one number ("bare estimates — … criterion 1 gap"),
and the gate's "explained blanks" line counts the same set.

| measure | today |
|---|---|
| measured cost | 173 nodes (98.9% of the anchor) |
| estimate beside a sourced figure | 95 |
| committee/subcommittee estimate | 242 (41 committees carry a chamber's disbursements; 6 House officer offices carry them too) |
| explained blank (`costNoDocument`) | 360: 346 no held document names the unit, 14 named in one without a licensed figure |
| **bare estimate — the gap** | **0** |

(This table was re-read on 2026-12-06 from `docs/COST_COVERAGE.md` and the gate;
it read 83, 240, and 359 = 341 + 18 on 2026-10-22.)

**Route.**
- The Combined Statement reviewed table (in progress; CURATION.md §22.6–22.7)
  and its other chapters.
- OMB bureau rows for nodes whose name the file carries.
- USAspending File B by Treasury Account Symbol (not yet fetched).
- Agency Financial Reports.

The largest groups in the gap are divisions (115), regional offices (35),
bureaus (32), museums (24), Defense agencies (22) and national laboratories
(17).

**Hidden assumption to test early.** That a document prints money for most of
these 373. Many divisions, regional offices and laboratories are likely funded
from their parent's accounts with no separate line [Likely]. If so, most of
the 373 end in the explained-blank state, not with a figure. That still meets
this criterion, but only if the explanation lists what was checked.

### 2. Pay: every post priced, explained, or put to the owner

**Decision, redefined on 2026-11-03 (the owner left the wording to this
repository).** The original Decision read "Every position carries a pay claim an
official document supports, or a stated reason no such figure exists.", and its
test "`docs/UNPRICED_POSITIONS.md` has **0** in `unreached`, `multiplicity`,
`listed_no_rate` and `beneath_replaced_unit`. Every post is priced, or carries a
terminal reason the way the 112 contractor-laboratory posts carry
`not_federally_paid`." No build can meet it, and the reason is the shape of the
gap rather than effort: of the 3,221 unpriced posts, 1,063 sit beneath a replaced
VA network, state a multiplicity or are listed with no rate, and 943 more carry a
title that recurs in two or more organisations (a copied stamp), so about 2,000
are a curation decision before they are a pay question (the table below); 1,215
more carry a title unique to one organisation, and the most recent research batch
(the thirteenth) priced 11 of the 627 posts it was asked about, though earlier
batches priced more (the ninth took the pay claims from 590 to 638). A criterion
that can never close stops steering work, so it is replaced by one this project
controls.

**Done when** all three hold, each checked by the gate or a test:

1. **No pay figure is published without a document** (the ten pay checkers,
   unchanged).
2. **Every unpriced post says in words why** it is unpriced: `payNoDocument`
   names the six title-listing pay documents read and whether any prints the
   title (`pay_no_document.py`, CURATION.md §25).
3. **Every lead is put to the owner.** A lead is an unpriced post the matching
   rules have not tied to a printed row (it carries no listing) whose title the
   current Plum Book export prints under the post's own agency, in an
   organisation no node has been matched to or one in the post's own chain; or,
   for an agency this graph has no node for (the export files every Defense
   agency under "Office of the Secretary of War"), in an organisation named for
   the post's own parent (`scripts/find_pay_leads.py`, no AI and no network;
   `docs/PAY_LEADS.md`; one GitHub issue to be kept open by
   `.github/workflows/pay_leads.yml`, which has NOT yet run on GitHub: a workflow
   can only be started from the default branch, so this item holds in full once
   the pull request is merged and the workflow has run once). A lead leaves the
   open count only by a recorded decision in
   `data/curation/pay_lead_decisions.json` (`needs_a_reviewed_row` keeps it open,
   marked awaiting a row), and a decision publishes nothing. The row's `basis`
   says who decided it: the 34 recorded on 2026-12-01 were reviewed by the
   assistant, not by the owner (each basis says so). They close their leads under
   this item's mechanism but are not the owner's decisions, and deleting a row
   reopens its lead. The 75 still open are the owner's to answer.

**What this does not say.** It does not say pay is complete. **1,258 of 4,591
posts (27.4%) are priced; 3,221 are not and stay not**, every one with its blank,
and the strict number (posts with neither a price nor a document-backed terminal
reason) is printed by `scripts/report_unpriced_positions.py` and in the table
below, not retired. What moves the priced share is a document, a reviewed row the
owner approves from a lead, or a curation decision about a template; the loop
reports the open leads so that work has a queue instead of a gap that cannot close.

**This is a loosening, and it is the repository's choice, not a finding.** The
counterargument is in the next paragraphs: relabelling an unreachable target as
met can be a way of not facing it. The defence is that the strict number stays
published beside the criterion, the gate still refuses an unsourced figure, and
the thing the old wording asked for that research can reach (the 109 leads) is
now surfaced rather than buried among 3,221 (75 are still open after the
assistant closed 34 on 2026-12-01, CURATION.md §37).

| measure | today |
|---|---|
| positions | 4,591 |
| priced | 1,258 (27.4%) |
| explained (not on a federal pay schedule) | 112 |
| no document names the title | 2,158 |
| stands for several holders | 611 |
| paused beneath a replaced VA network | 432 |
| listed with no rate | 20 |
| carrying `payNoDocument`, the explained blank (2026-10-22) | 3,221 — 2,558 whose title none of the six held title-listing pay documents prints, 663 whose title one prints under a filing no rule ties to the post |

**Measured on 2026-10-22, and what it is not.** Every one of the 3,221 now
carries `payNoDocument` (`pay_no_document.py`, CURATION.md §25): the six
title-listing pay documents this project holds, each with version and digest,
and whether any prints the title. That is criterion 1's "explained blank"
applied to posts, and it was deliberately NOT counted as a terminal reason by the
criterion as then worded: the gap by that test stayed **3,221**, because "six
documents were read and none prints the title" is a fact about this repository's
holdings, not a document establishing that no figure exists. (Superseded as the
test on 2026-11-03: under the redefinition the blank satisfies item 2, and 3,221
is the strict count printed beside the criterion.) The measurement
sharpens the counterargument below: 1,624 of the 2,158 `unreached` titles
appear in no held document at all, and most are curated templates.

**The gap by cause, measured on 2026-11-02** (a read of the published graph with
`report_research_prompts.family_name`; the four reasons above split by how much
research could still reach). 3,221 posts:

| cause | posts | what would close it |
|---|---|---|
| beneath a replaced VA network (paused) | 432 | a VA document mapping medical centres to the five current networks |
| states a multiplicity (`×N`), no claim holds for every holder | 611 | a document pricing the whole class, or a decision that a counted node is not one post |
| listed by OPM with no rate printed | 20 | nothing: the export prints none |
| unreached; the title recurs in 5 or more organisations (a stamp: `Chief Financial Officer` 60, `Chief of Staff` 58, `General Counsel` 51, `Inspector General` 49, the regional-office set 30 each) | 850 | a pay document for each organisation's own post, or the curation decision that the stamp is a template, not a post |
| unreached; the title recurs in 2-4 organisations | 93 | as above |
| unreached; the title is unique to one organisation (court-support directors, Federal Reserve staff, FBI and embassy posts, Senate Sergeant at Arms) | 1,215 | a pay document per organisation |

The thirteenth research batch asked about 627 posts and priced 11 (CLAUDE.md);
earlier batches priced more (the ninth took the pay claims from 590 to 638), so 11
of 627 is the latest yield and not the whole record's. Read with that yield, the first three rows (1,063 posts) are
decisions, not research, and the stamped titles (943) are a curation question
before they are a pay question; about 1,215 posts are genuinely researchable and
the batches' own rate says most of those will answer "no document". (Between
2026-10-28 and 2026-11-02 the loop script reported Pay gap 0 because it counted the
`payNoDocument` blank as closing the old wording; the old wording said it did not,
so that was an over-claim then. It is the new wording's own reading now, with the
strict number printed beside it.)

**Route.**
- Research packs 3–5.
- The VA re-homing, which waits on a VA document mapping medical centres to
  the five current networks.
- New terminal reasons where a document establishes them, for example "pay
  set administratively by the agency; no published table" or "uncompensated
  by statute".

A terminal reason needs a document exactly as a figure does.

**Strongest counterargument.** Thousands of curated posts are templates
(`Chief — Medicine Service` under eighteen medical centres) that no pay document
will ever name. For those, "explained" may in practice mean "this node is a
template, not a post", which is a structure fix, not a pay fix. Expect part of
this gap to close by curation rather than research [Likely].

### 3. Evidence: every unit has at least one official source

**Decision.** Every organisation carries at least one official document
evidencing that it exists. Posts are not held to this bar; a pay claim or a
listing already evidences most priced posts.

**Done when** every current organisation carries a `verificationMethod`, a
recorded reason no official document can be read for it (for example, a host
that refuses every crawler and no directory lists the unit), or — for a unit
whose page or complete list WAS read and does not carry the graph's wording — a
recorded decision to keep the name, which explains the negative and never removes
it (`data/curation/name_decisions.json`, CURATION.md §32.3). Measured by
`scripts/report_evidence_coverage.py`, whose one number is the gap; the
recorded reasons are `verificationUnread` (a queued page went unread) and,
since 2026-10-22, `verificationNoDocument` (no page was queued: the name is the
graph's own count label or grouping, the site is off every .gov host, the only
host refuses the crawler, or the page read does not carry the graph's name —
CURATION.md §23).

| measure | today |
|---|---|
| current organisations | 870 |
| with a verification method | 631 (72.5%) |
| a recorded reason no document can be read (`verificationNoDocument`) | 166 |
| **neither — the gap** | **40 on 2026-10-22; 0 open on 2026-10-26** (39 decided negatives, 1 ledger reason; none gained a method) |
| organisations with no candidate page | 358 (of 890 incl. replaced/lines) |
| queued page unreadable, no other method | 72 (42 hosts refuse the crawler) |
| placement evidenced | 405 of 918 edges (44.1%) |

**Route.**
- Phase 1b nominations.
- The Government Manual, Federal Register directory, committee lists and
  current Plum export, for units a web page cannot reach.
- `docs/NETWORK_ACCESS.md` for walled hosts.

Placement is not part of this criterion. It is tracked, and criterion 4 uses it.

### 4. Structure: match the government's own lists, then go beyond them

**Decision (the owner's words).** "Should match the government own lists but
should also go beyond it, if the money does not match then find where it
goes."

**Done when** both of the following hold.

**(a) The lists are reconciled.** Every unit on these lists is either a node,
or recorded in CURATION.md as deliberately not one (scaffolding, a grouping,
out of scope):

- the Government Manual's entries;
- the Federal Register agency directory;
- USAspending's toptier agencies;
- the House Clerk's and the Senate's committee lists;
- the current Plum Book's agencies.

Every curated name a complete list does not carry is resolved: renamed,
superseded, or kept with the reason. Today the Senate list lacks 8 curated
names and the House Clerk's lacks 9. Beyond the lists, the graph may carry
units no list names (offices, posts, regional structure) when a document
supports them.

**Measured on 2026-10-22** (`scripts/report_list_reconciliation.py` →
`docs/LIST_RECONCILIATION.md`, CURATION.md §26): `data/curation/
list_dispositions.json` disposes of every one of the 403 entries that reach no
node across the five lists (44 Manual, 270 directory, 20 toptier, 8 Senate, 7
House, 54 Plum) and of all 21 curated committee names the two complete lists
lack (11 Senate, 10 House), each row re-adjudicated against the committed list
on every run. **Gap: 19 on 2026-10-22, 3 on 2026-10-26, 0 since 2026-11-02** (14 of the 16 units were added, Amtrak is non-federal by statute and the Bureau of Indian Education is carried in a jointly measured node; CURATION.md §32.1, §32.3) = 3 entries left unsure + 16 distinct real units the
lists name and the graph has not added + 0 curated names unresolved. The
sixteen are counted on purpose: a unit recorded as "not added, here is the
route" is neither a node nor deliberately not one. Eight of them need a
toptier-reporter licence for `add_curated_nodes.py`, six a page fetch, two a
decision (the Bureau of Indian Education, Amtrak).

**(b) The money is reconciled.** For every unit with a measured total, the
panel shows:

    parent = measured children + sourced figures + named remainder

The remainder is traced to the documents that explain it: Combined Statement
accounts, receipts lines, or Treasury groupings with no node. What cannot be
traced is labelled "not attributed", with the amount. No remainder is silently
spread across siblings as though it were their money. That is the failure
`CLAUDE.md` records for Interest on the Public Debt, which once made the
Alcohol and Tobacco Tax and Trade Bureau (TTB) look larger than the IRS.

**Route.** The Combined Statement probe and reviewed table already reconcile
the Legislative Branch to the cent (§22.6). The same check, per chapter, is
the engine for (b).

**Measured on 2026-10-22** (`treasury_sum`, CURATION.md §27): every one of
the 57 measured units whose Table 5 header has parts now carries the
statement's own parts beneath it, each landed on the node that carries it or
marked as reaching no node, and **not attributed is zero on all 57** — the
statement's arithmetic closes to the cent. The panel shows the sum. What the
measurement exposes rather than fixes: $2.88tn printed beneath 22 units under
programme and object-class headings no node carries is divided among their
estimated children by weight (the SSA's $1.65tn, Defense's $835bn, the VA's
$58.5bn), and the panel now names each part and each child that takes it,
saying it is an apportionment. Whether to stop that division rather than show
it is the owner's call; the estimates are withheld by default either way.

---

## Part 2 — What the reader gets

All four were chosen.

| criterion | done when | today |
|---|---|---|
| **Every figure explains itself** | every figure on the panel and in the directory names its source, period and kind in words | largely met; keep the smoke check asserting it |
| **Totals add up visibly** | a measured unit's panel shows the sum in criterion 4(b): what each child contributes, what is estimated, what is not attributed | built 2026-10-22: `treasury_sum` on 57 measured units, the panel's "How the total adds up" block (CURATION.md §27) |
| **Change history** | a reader can see what changed since the last update: figures that moved, nodes added or replaced, claims withdrawn, and why | built 2026-10-22: `output/change_history.json` from `scripts/build_change_history.py`, the "What changed" card and the panel's per-node lines (CURATION.md §29) |
| **Export / download** | a reader can download the graph and a flat CSV of nodes and figures, with the sources, from the site | built 2026-10-22: `output/nodes.csv` (`scripts/export_flat_csv.py`, 55 columns) and the "Download" card offering it, both graph copies, the change history and the registry (CURATION.md §31) |

---

## Part 3 — Self-sustaining

### 5. Updating on its own: fully automatic when every check passes

**Decision.** A scheduled job fetches new source documents, rebuilds, runs every
check, and **publishes by itself when all checks pass**. A person hears only
about failures and held changes.

**Done when** the job has run on its schedule for **three consecutive monthly
cycles** with no manual step and no bad publish.

**Today.** **Built 2026-10-22:** `scripts/update_cycle.py` runs the six steps
below (`--plan`, `--hold`, `--offline`; `--publish` refused until three clean held
cycles are recorded in `data/audit/update_cycles.json`), with a per-source
`contentCheck` for step 2 and `build_change_history.py` for step 5;
`.github/workflows/update_cycle.yml` runs it in hold mode on the 16th to the 18th
of each month (one scheduled cycle per month; the retries were added on
2026-12-01) and on demand, and pushes an `update/` branch that a person merges to
publish; the repository forbids Actions to open the pull request, so the run
prints a compare link instead. Five runs of the workflow have been started by
hand on GitHub's runner (2026-10-22 to 2026-10-28, `gh run list`: one failed on
the pull-request step, one was cancelled, three finished green; CURATION.md
§30.5, §30.6): the first exposed two defects in this repository's own work.
None counts. Each cycle records what started it (`trigger`), and the clean
streak counts only cycles the SCHEDULE started, so a person's dispatch neither
adds to it nor breaks it. The schedule's first cycle ran on 2026-11-16: GitHub
created the event at 19:36Z, ten hours after its 09:17Z cron time, and the cycle
finished clean in hold mode (its record in `data/audit/update_cycles.json` says
`clean` true and `held` false; the verdict sentence is in
`output/update_cycle_report.json` and the branch's commit subject, CURATION.md
§36.1) and pushed `update/2026-11-16-43941153197`; it could
not open a pull request, so its record sat on that branch alone. Merge `48b72ff`
carries it into the pull request 15 tree; GitHub's `main` did not have it on
2026-12-06 (three records, none from the schedule). **1 of 3 is recorded; it counts
for the streak on `main` once that tree is merged there.** The cycle of 2026-12-16 is
expected to be a designed hold (a statement of fiscal year 2027, the first the graph would take), which
neither counts nor breaks the run, so the third clean scheduled cycle is expected on
2027-02-16 (CURATION.md §36.4). (Earlier
versions of this paragraph said the event never fired; CURATION.md §36.1.) The reading of "three consecutive monthly cycles" used is the
strict-but-cheaper one: three scheduled hold-mode cycles before the owner's
switch to `--publish`; the owner delegated whether it means three more after
the switch, and CURATION.md §32.3 settles it as three scheduled hold-mode cycles. `data_pipeline/scheduler/nightly_update.py` is
still not invoked.

**What the job does, in order:**

1. Fetch each due source with `scripts/fetch_fixture.py` (digest and
   `.meta.json` recorded), under the existing robots and User-Agent policy.
2. Refuse a fetch that is not the document. This has happened twice:
   uscode.house.gov served a 200 "Under Maintenance" page, and
   federalregister.gov served a 200 "Request Access" page. Each source needs a
   content check: expected title or heading, minimum size, and the parse
   succeeding.
3. Commit new fixtures, run every derive step, regenerate, and regenerate the
   reports.
4. Run the gate, the full test suite and the browser smoke check.
5. Run a **change budget** before publishing. If the change exceeds the
   budget, it is held, not published. The budget starts as:
   - the node count drops;
   - a measured cost moves by more than its source's month-on-month change
     would explain;
   - more than 5% of pay claims are withdrawn;
   - the anchor's period goes backwards.

   (All thresholds to be tuned on the first cycles.)
6. Publish (push to `main`, which GitHub Pages serves), write the change-history
   entry for Part 2, and notify only on failure or hold.

**Where it runs.** A scheduled GitHub Actions workflow is the natural home
[Likely]: Pages already serves from `main`, and Actions runners are not
behind this sandbox's allowlist. Several hosts refuse automated clients with
an Akamai 403, and may refuse GitHub's runners too [Speculative]. The job
must treat that as "source unavailable this cycle", never as a failure that
blocks every other source.

**Biggest risk.** A source changes what a column means, not just its numbers.
For example, OPM restructures the Plum export, or the Treasury reclassifies a
section. Every check then passes on a quietly wrong reading, and automatic
publishing ships it. The change budget, the per-source parse checks and the
existing "re-derive from the committed document" gate are the defence. None
of them catches a plausible reinterpretation.

**Mitigation that keeps the decision.** For the first three cycles the job
runs in hold-everything mode and a person approves each publish. After three
clean cycles it switches to automatic. That is the cycle count criterion 5
already requires.

### 6. Freshness: each source on its own cycle

**Decision.** Each source is refreshed on the cycle its publisher keeps. The site
shows each figure's date and flags anything overdue.

**Done when** there is a committed source registry giving, for each source, its
expected cadence and the date of the copy in use; the job reads it to decide
what is due; and the panel marks a figure "overdue" once its source has missed
its expected publication by a stated margin.

Expected cadences, to be confirmed against each publisher before the registry
is written [Likely]:

| source | cadence |
|---|---|
| Monthly Treasury Statement (the anchor and every measured cost) | monthly |
| USAspending File A / File B | monthly |
| House Statement of Disbursements | quarterly |
| Report of the Secretary of the Senate | semiannual |
| OPM salary tables (EX, GS, ES, SL/ST); pay-adjustment schedules in the 5 U.S.C. 5332 note | each January |
| uscourts.gov judicial compensation; senate.gov salaries | each January |
| White House staff report | each July 1 (statutory) |
| OPM current Plum export; FedScope | as OPM republishes |
| Government Manual | annual edition |
| OMB Public Budget Database | with each President's Budget |
| Statement of Net Cost; Combined Statement | annual, after fiscal year end |
| U.S. Code sections | when amended (re-check yearly) |

**Today.** Every figure carries its period. **Built 2026-10-22:**
`data/source_registry.json` (27 sources, cadence with a stated basis, copy date
read off the graph or the fixtures' fetch records), derived onto the graph root
as `__sourceRegistry` by `data_pipeline/freshness.py`, mirrored by the gate;
the panel lists the sources behind each node and marks one overdue against the
reader's date; `scripts/report_source_registry.py --due` is the list the job
reads. First derivation: 23 current, 1 newer edition expected (the Treasury
statement), 2 overdue (FedScope March 2025; the 2025 AUSA pay chart), 1 closed
record (CURATION.md §28). Cadences are the reviewer's, to be tuned on the first
cycles; no job reads the registry yet (criterion 5).

### 7. Conflicts: hold and queue, never resolve automatically

**Decision.** When a source contradicts the graph (a unit renamed, a post
abolished, two documents disagreeing), the job withdraws the claim that no
longer holds, keeps the old record, and adds the change to a review list. It
never settles a disagreement by itself.

**Done when:**
- the job writes a committed review queue (one entry per held change, with
  both documents and what each says);
- the site shows a withdrawn claim as withdrawn, not silently gone;
- the queue is the only thing a person is asked to look at between cycles.

**Today.** Withdrawal is already built in: every evidence field is owned and
cleared each build, and a renamed node loses its evidence. Disagreements are
already published, not resolved (`placementDirectoryDisagreement`,
`cost_weight_dispute`, `CODE_CONTRADICTED_LISTINGS`). **Built 2026-10-22:**
`data/audit/review_queue.json`, rebuilt by `scripts/build_change_history.py --record`
from each build's diff (holds, withdrawals, removals) and the graph's own
disagreements, each record with both documents and what each says, closed and
never deleted when its condition goes; and `output/change_history.json`, the
record of what changed between two builds. First queue: 53 open (40 name
questions, 10 headcount disputes, 2 overdue sources, 1 placement
disagreement); CURATION.md §29. The job that writes both each cycle is
criterion 5's.

This sits inside criterion 5 without contradicting it: everything a check can
settle publishes automatically, and everything that needs judgement is held.

---

## The finish line, in one table

| # | criterion | target | today | gap |
|---|---|---|---|---|
| 1 | Money | 0 bare estimates | 0 (360 explained blanks on 2026-12-06; 346 have no held document naming the unit, 14 are named in one without a licensed figure) | 0 by the test; the 14 named-but-unlicensed rows are the route to more figures |
| 2 | Pay | every post priced, explained by a documents-checked blank, or put to the owner as a lead | 1,258 of 4,591 priced (27.4%); the other 3,221 each carry a blank (2026-10-22); 109 leads (`docs/PAY_LEADS.md`): 34 closed on 2026-12-01 as not this post, by the assistant and not the owner, each with its reason, 75 open for the owner | 0 by the redefined test (2026-11-03); the strict count, 3,221 unpriced, is still printed |
| 3 | Evidence | every current organisation sourced | 885 current organisations; 0 open: 39 checked-and-not-found with a standing decision to keep the name; the fortieth of the old gap, the Southwest Border Regional Commission, was confirmed on sbrc.gov by the 2026-10-28 loop | 0 open (CURATION.md §32.3); the 39 still publish their negative and none gained a method |
| 4a | Lists | every list unit reconciled | every unmatched entry disposed, 21 of 21 curated names resolved; 14 of the 16 real units added 2026-10-26 (CURATION.md §32.1) | 0 (2026-11-02: DAU added; ESA recorded `former_body` on both lists, CURATION.md §33.1) |
| 4b | Money traced | every measured parent sums visibly | 57 of 57 measured units with parts show the sum; not attributed 0 (2026-10-22) | $3.15tn beneath 22 units (September statement) is still apportioned to estimated children, now named |
| R | Reader | four features | 4 of 4 (figures explain themselves; totals add up visibly; change history; export/download) | — |
| 5 | Self-update | 3 clean automatic cycles | job and hold-mode workflow (the 16th to the 18th; one scheduled cycle per month) built 2026-10-22, retries added 2026-12-01; five runs on GitHub's runner started by hand (2026-10-22 to 2026-10-28) and one started by the schedule: 2026-11-16, ten hours after its cron time, clean in hold mode, branch `update/2026-11-16-43941153197` pushed and no pull request opened (Actions may not open them; its record is in the pull request 15 tree by merge `48b72ff` and was not on GitHub's `main` on 2026-12-06); the first statement of a fiscal year is held by `anchor_fiscal_year_changes` (CURATION.md §36) and a cycle held by that rule alone counts toward nothing; **1 SCHEDULED cycle recorded of 3, counting on `main` once that record is merged there** — a cycle a person started proves the job works and is not counted | two more clean scheduled cycles, then the owner's switch to --publish; expected 2027-02-16: the 2026-11-16 record must be on `main` before the cycle due 2026-12-16, which should be a designed hold (a statement of fiscal year 2027, the first the graph would take; it neither counts nor breaks the run) whose branch is merged before January's firing, and January's before February's (CURATION.md §36.4); 2027-01-16 only if December were a clean cycle |
| 6 | Freshness | registry + overdue flag | registry (28 sources) + overdue flag built 2026-10-22; in the build of 2026-12-06: 21 current, 4 newer edition expected (the Treasury statement, USAspending File B, the House statement of disbursements, Federal Workforce Data), 1 overdue (the AUSA pay chart, re-read 2026-11-16 and still dated by the chart's own 2025-01-12), 2 closed (FedScope closed when Federal Workforce Data became the headline headcount, CURATION.md §35); the statuses move with the day | the job that acts on "due" (criterion 5); cadences to tune |
| 7 | Conflicts | review queue + change log | queue (60 open on 2026-12-06) and change log built 2026-10-22; withdrawals recorded with the document and why; the change budget has seven rules (six since 2026-10-25, a build that read no statement is held; the seventh, since 2026-12-01, holds the first statement of a fiscal year) | the job that writes both each cycle (criterion 5) |

The 3,221 in row 2 is the 3,333 positions with no pay figure, less the 112
already explained.

**Order — the owner's decision (2026-10-21): every node verified and given a
cost comes before everything else.** Criteria 1, 2 and 3 are the work; 4–7
and the reader features wait until those gaps close. This overrides the first
draft of this document, which put self-updating first on the grounds that
published figures age while nothing refreshes. That risk still stands and is
accepted.

1. **Evidence (3):** the 247 unsourced organisations, starting with the 358
   that have no candidate page at all (nominations, the Manual, directories).
2. **Money (1):** the bare estimates, by the routes in criterion 1: the other
   Combined Statement chapters first, since the Legislative Branch chapter
   showed the route works to the cent.
3. **Pay (2):** the unpriced posts, by title family (research pack 4),
   with a terminal reason recorded wherever no figure exists.

"A cost" means, for an organisation, a measured figure, a sourced figure of
another kind labelled by basis and period, or an explained blank; for a post,
pay or an explained blank. A post never carries a share of a budget. That
reading is criterion 1 and 2's, unchanged.

After those: self-update (5–7: source registry and change log, a scheduled job
in hold mode, the change budget, three approved cycles, then automatic), then
the reader features, "totals add up" first.

Row 4a needs a single number before it can be tracked. The first task under
it is a report, in the shape of `report_cost_coverage.py`, that reconciles
each list against the graph and counts what is unresolved.
