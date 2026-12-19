"""Existence evidence for curated nodes.

The base graph names 5,170 units and positions and carries no source for any
of them. This module is the one route by which a curated node earns a source
without a human: an official .gov/.mil page is fetched on a date, the page is
searched for the node's name, and the outcome is recorded in a sidecar file
keyed by node id.

The evidence standard is deliberately strict: the page must name the unit as
a LABEL OF ITS OWN — a heading, a link, a list item whose text is the name —
not merely contain the name somewhere in prose. An earlier version searched
the whole page as one canonicalised string, and an adversarial review found
three independent ways that manufactures false confirmations:

  * "Engineering (ENG)" canonicalises to "engineering", which appears in
    any sentence about NSF's mission. 22 curated organisations reduce to a
    single common word ("Defense", "Energy", "Personnel").
  * "Office of Science" is a word-bounded prefix of "Office of Science and
    Technology Policy", so a page about OSTP confirmed the DOE office.
  * The page text was joined with spaces across DOM elements, so a phrase
    spanning two unrelated elements matched a string that is nowhere on the
    page.

Label equality answers all three: prose is not a label, a longer name is not
equal to a shorter one, and a fragment is one element's text.

A fourth was found on the 2026-09-06 run, when 48 more hosts became
reachable: `title` and `aria-label` were harvested from every element,
including ones that render nothing. www.fmc.gov and www.sba.gov both ship
<link rel="alternate" title="Federal Maritime Commission » Feed"> in <head>,
and the separator split leaves exactly the unit's name — a label from markup
no visitor can see. Both pages happened to carry a real heading too, so no
published confirmation rested on it; the harvest is now limited to elements
that render (see LabelParser.METADATA_TAGS).

Four statuses, and what each is allowed to claim:

  confirmed     a fragment of the fetched page is this unit's name
  not_found     the unit's OWN page was read and no fragment named it
  inconclusive  only an ancestor's page was read and it did not name the
                unit — which is no evidence either way, because a parent's
                About page is not required to list its children
  fetch_failed  no page was read: blocked network, 404, a 200 with no
                readable body, a host that is not official
  not_checkable the curated name cannot be evidence of anything (a curator's
                label like "Individual Senator Offices (100)")

Only `confirmed` and `not_found` are applied to a node. The other three
record what was attempted and change nothing, because nothing was learned.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Sequence

from data_pipeline.exporter.build_graph import canonical_name_key, is_post_node
from data_pipeline.json_io import load_json_file
from data_pipeline.processors.normalize_nodes import classify_source_url, document_key, verify_node_sources
from data_pipeline.verification.aliases import (
    ALIAS_FIELD,
    ALIAS_SCOPE_NODE,
    MATCH_RULE_ALIAS,
    Alias,
    AliasTable,
    load_alias_table,
    stamp_alias_match,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_EVIDENCE_PATH = PROJECT_ROOT / "data" / "verification" / "evidence.json"
DEFAULT_SITES_PATH = PROJECT_ROOT / "data" / "verification" / "official_sites.json"

CONFIRMED = "confirmed"
NOT_FOUND = "not_found"
INCONCLUSIVE = "inconclusive"
# Why a check came back inconclusive rather than negative.
REASON_ANCESTOR_PAGE = "only_an_ancestor_page_was_read"
REASON_NAMED_NOT_LABELLED = "named_on_the_page_but_not_as_a_label"
# A post's title is a common noun in a way an organisation's name is not.
# "Department of Energy" names one thing in the whole federal government;
# "Director" names thousands of posts, and a page carrying that word as a
# link is as likely to be pointing at somebody else's director as at this
# node's. The two refusals below are what a post has to clear that an
# organisation does not; both are counted and reported, never silent.
REASON_POST_TITLE_TOO_GENERIC = "post_title_is_a_bare_job_title"
REASON_POST_ONLY_IN_NAVIGATION = "post_title_only_in_site_navigation"
FETCH_FAILED = "fetch_failed"
NOT_CHECKABLE = "not_checkable"
APPLIED_STATUSES = (CONFIRMED, NOT_FOUND)

METHOD_OWN_PAGE = "name_labelled_on_own_official_page"
METHOD_PARENT_PAGE = "name_labelled_on_parent_official_page"
# A post has no page of its own and never will: the thing with a page is the
# organisation that carries the post. So the page read for a position is its
# organisation's, and the claim is that organisation's own account of its own
# leadership — a different claim from METHOD_PARENT_PAGE, where the page
# belongs to a *different* unit listing a sub-unit, and it gets its own name
# so the panel can say which was tested.
#
# The distinct name also settles the placement question structurally rather
# than by anyone's discipline: `placement_from_record` promotes a confirmation
# into placement evidence only under METHOD_PARENT_PAGE, so a post can never
# have one observation published as two independent checks. For a post the
# edge and the existence ARE the same observation — the organisation's page
# naming its own Secretary says both at once — and presenting that as two
# corroborating findings would be the over-claim this project exists to avoid.
METHOD_POST_ON_ORG_PAGE = "name_labelled_on_its_organisations_official_page"
# Fields this module owns. They are cleared from every node before the current
# evidence is applied, so a record that is withdrawn, downgraded or deleted
# stops being published. Without this the previously published graph.json —
# which the exporter re-feeds as a payload on every run — made any claim
# permanent and no retraction could ever reach the site.
EVIDENCE_OWNED_FIELDS = (
    # USAspending File A gross outlays, in its own block beside the cost;
    # listed first so a withdrawn record cannot outlive the build that
    # withdrew it (data_pipeline/verification/usaspending.py).
    "usaspendingOutlays",
    # USAspending's FY2025 object-class breakdown (object_class.py), the same
    # family of document and the same withdrawal rule.
    "spendingByKind",
    # Treasury's audited Statement of Net Cost, in its own block beside the
    # cost (data_pipeline/verification/net_cost.py). Listed here for the same
    # reason: a record refused since the last build must stop being published.
    "auditedNetCost",
    # OMB's Public Budget Database: budget authority and outlays for the last
    # COMPLETED fiscal year, in its own block beside the cost
    # (data_pipeline/verification/omb_budget.py). Withdrawn here with the rest,
    # because a newer package moves the actual/estimate boundary and a figure
    # that is no longer an actual must stop being published as one.
    "ombBudget",
    # What a chamber paid out for a committee's account over its report's
    # period (data_pipeline/verification/committee_disbursements.py), beside
    # the estimate. Withdrawn here with the rest, so a record refused since the
    # last build -- or a committee renamed or re-typed -- stops being published.
    "committeeDisbursements",
    # A completed year's net outlays for the Combined Statement's reviewed
    # accounts (combined_statement.py), withdrawn here with the rest.
    "combinedStatementOutlays",
    "verificationMethod",
    "verificationFailure",
    "verificationUnread",
    # A recorded reason no official document can be read for the unit
    # (no_document.py): the name floor or the nomination ledger's latest
    # decline, re-derived on every build and withdrawn here with the rest.
    "verificationNoDocument",
    "govmanEntry",
    # The Manual's top-level entry FOR an office (govman.py's third route:
    # the President and the Vice President). Withdrawn here with the rest.
    "govmanOfficeEntry",
    # The Manual entry's own description, beside the curated prose and never
    # in its place (govman.py). It depends on the entry block above it, so it
    # is withdrawn on the same build.
    "descriptionOfficial",
    "verificationSiteFrom",
    "placementVerified",
    "placementUrl",
    "placementVerifiedAt",
    "placementParentId",
    "placementMatchedText",
    "placementMethod",
    "placementMatchedIn",
    "placementCheckable",
    # The pages a not-listed placement read (the record's `urlsRead`: only
    # pages actually read, never one that failed), so the negative names what
    # was read. Withdrawn each build with the placement result it explains.
    "placementUrlsRead",
    "verificationMatchedIn",
    # The label as the page prints it and the rule that let it count, both
    # stamped only when the rule was the committee fold below: a reader must
    # be able to see that "Livestock, Dairy, and Poultry" is what the page
    # says and "Subcommittee on" is what the graph adds.
    "verificationMatchedText",
    "verificationMatchRule",
    "placementMatchRule",
    # The alternative name a claim was reached through, with the basis the
    # reviewed table states for it (data_pipeline/verification/aliases.py).
    # Withdrawn here with everything else: a row deleted from the table, or a
    # rename that invalidates one, must take the weaker badge with it rather
    # than survive on the re-fed graph.
    ALIAS_FIELD,
    # Exactly the URLs this module put on the node, so the next build can
    # remove exactly those and nothing else. The first version cleared the
    # node's whole list, which stripped the Treasury FiscalData URL from 26
    # measured nodes and left the Supreme Court citing a court About page as
    # the source of its outlays.
    "evidenceUrls",
    # The date this module set as lastVerified, so a withdrawal can take back
    # exactly that date and leave one a crawler record supplied.
    "evidenceVerifiedAt",
    # Written by directories.py, withdrawn here with the rest.
    "directoryListing",
    "placementDirectoryDisagreement",
    "placementDirectoryAncestor",
    "verificationFailureSource",
    # A page read that did not name the node, kept beside a directory listing
    # that did: both are true, and suppressing the read loses a fact.
    "pageReadNotNamed",
    # Written by govman.py: the United States Government Manual's entry for
    # an organisation lists a post of this name in that organisation's own
    # leadership table. Withdrawn here with the rest, because a new edition
    # that stops printing a title -- or a rename on this side -- must take
    # the claim with it rather than have it survive on the re-fed graph.
    "govmanListing",
    # Written by federal_register_signatures.py: the title the official who
    # signed one published Federal Register document stated for themselves.
    # Withdrawn here with the rest, because the fixture set is a sample that
    # is refreshed by re-fetching -- a document dropped from it, or a rename
    # on this side, must take the claim with it rather than survive on the
    # re-fed graph.
    "federalRegisterSignature",
    # Written by positions.py and headcounts.py, withdrawn here with the rest,
    # so a record dropped from either file stops being published.
    "positionListing",
    # Written by plum_current.py: the CURRENT PLUM export's listing of the
    # post, and the rate of basic pay that export states for the one row
    # listed under the title. The rate is tied to the listing and both are
    # withdrawn here on every build, so a row the next export no longer
    # carries -- or carries at another figure -- stops being published.
    "positionCurrentListing",
    "positionCurrentPay",
    # Written by usajobs.py (since 2026-10-07): the pay plan and grade every
    # committed USAJOBS announcement for a reviewed title family states. The
    # GS range gs_pay.py hangs off it is withdrawn with it on every build, so
    # a family whose announcements stop agreeing stops being ranged.
    "positionVacancyListing",
    # Written by employment_status.py (since 2026-10-07): a post of one of
    # DOE's sixteen contractor-operated laboratories is not paid on a federal
    # pay schedule. Withdrawn here with the rest, so a document that stops
    # saying so, a laboratory dropped from DOE's index, or a post that moves
    # or gains a pay claim loses the block on the next build.
    "positionEmployer",
    "employeesOfficial",
    "employeesOfficialSource",
    # FedScope payroll beside the headcount (fedscope_payroll.py).
    "payrollOfficial",
    # Written by pay_tables.py. It is a gloss on positionListing directly
    # above — the rate the salary table pays the level that listing reports —
    # so it must be withdrawn on the same build the listing is, or a rate
    # would outlive the level it was looked up from.
    "positionPayRate",
    # Written by gs_pay.py: the base range a salary table states for the pay
    # plan (and, for the General Schedule, the grade) the listing reports.
    # Tied to positionListing exactly as positionPayRate is, and withdrawn
    # on the same build, or a range would outlive the pay plan it was looked
    # up for.
    "positionGradePay",
    "positionTierPay",
    # Written by derived_pay.py: a figure no document states, held together
    # by a parity provision and the compensation table. Withdrawn with the
    # rest, so a repealed parity provision or a retired tier really does take
    # the figure off the site rather than leaving it on the re-fed graph.
    "positionDerivedPay",
    # Written by tier_reference_pay.py: a statute sets the post's pay by
    # reference to an Executive Schedule level (the GAO's officers; the
    # Inspectors General of 5 U.S.C. 401's establishments). Withdrawn with
    # the rest so a repealed reference or a delisted establishment takes the
    # figure off the site.
    "positionTierReferencePay",
    # Written by military_pay.py: a statute fixes the post's grade, 37 U.S.C.
    # 201 assigns the grade a pay grade, and Schedule 8 of the pay-adjustment
    # order prices it by the month; withdrawn with the rest so a repealed
    # grade sentence or a reshaped schedule takes the figure off the site.
    "positionMilitaryPay",
    # Written by judicial_pay.py and congressional_pay.py, withdrawn here
    # with the rest for the same reason: a statutory-pay claim that is no
    # longer supported (the table stops naming this tier, the node is
    # renamed) must not survive because the previous graph.json is re-fed as
    # a payload on every build.
    "positionStatutoryPay",
    # Written by statutory_schedule.py: the Executive Schedule level CURRENT
    # LAW assigns a post, priced from OPM's table. Withdrawn here with the
    # rest because a rename in the curated file must take the rate with it --
    # the statute names an office, and a node renamed to a different office
    # has no claim on the level looked up for the old one.
    "positionSchedulePay",
    # Written by whitehouse_pay.py. Withdrawal matters more here than for
    # either field above: this one rests on a roster that is reissued every
    # July, and a title the next report no longer carries — or carries twice —
    # must lose its figure rather than keep last year's because the previous
    # graph.json is re-fed as a payload.
    "positionReportedPay",
)
PLACEMENT_METHOD = "name_labelled_on_parent_official_page"
# A record created by the placement pass for a node whose own page was never
# read. It carries no existence claim and the existence pass applies nothing.
PLACEMENT_ONLY = "placement_only"
# Placement: evidence for the parent -> child EDGE, which is a different claim
# from either node's existence. A hierarchy is the site's central assertion
# and the one thing nothing had ever checked. The only evidence this module
# accepts for an edge is the parent's own official page naming the child as a
# label. Silence on that page is recorded (auditable) and claims nothing: a
# department's About page is not obliged to list every bureau.
PLACEMENT_LISTED = "listed"
PLACEMENT_NOT_LISTED = "not_listed"
# apply_treasury_outlay_rows stamps this host on every node it measures and
# keeps "treasury_outlays" in sourceTypes to say so. It is a .gov host, so it
# classifies as an official site and looked, to the sweep below, exactly like
# a URL this module had written.
TREASURY_DATASET_HOST = "fiscaldata.treasury.gov"

# A fetched page has to yield some readable text before "we read it and the
# name was not there" is an honest thing to say. A JS-only shell, an empty
# body and a bot-challenge interstitial all return 200 with nearly nothing.
MIN_READABLE_CHARS = 400

#: Why a queued page went unread, published on the node so the panel can say
#: "its host refuses this crawler" rather than "not yet verified" -- which
#: read, on ~1,000 nodes, as though nobody had tried. Measured 2026-09-20 on
#: the 1,087 fetch_failed records then on file: 707 were a robots.txt answered
#: 401/403, 115 a page under the readable floor, 112 an unreachable robots.txt,
#: 95 a page answering 401/403 itself, 56 a 404. A closed vocabulary, and the
#: record's own reason rides beside it truncated, so nothing here is invented.
UNREAD_HOST_REFUSES = "host_refuses_crawler"
UNREAD_ROBOTS_UNREACHABLE = "robots_unreachable"
UNREAD_PAGE_NOT_FOUND = "page_not_found"
UNREAD_BELOW_FLOOR = "page_below_readable_floor"
UNREAD_SITE_FAILING = "site_failing"
UNREAD_NETWORK = "network_error"
UNREAD_OTHER = "other"
#: A refusal at the sandbox's own egress proxy ("Tunnel connection failed")
#: is a fact about THIS environment, not about the host or the page, and it
#: is never published: the site must not carry sandbox weather. Deliberately
#: outside UNREAD_KINDS, so the gate refuses it if it ever leaks.
UNREAD_SANDBOX = "sandbox_refused"
UNREAD_KINDS = (
    UNREAD_HOST_REFUSES, UNREAD_ROBOTS_UNREACHABLE, UNREAD_PAGE_NOT_FOUND,
    UNREAD_BELOW_FLOOR, UNREAD_SITE_FAILING, UNREAD_NETWORK, UNREAD_OTHER,
)


def unread_kind(reason: str) -> str:
    """Classify a fetch failure's recorded reason. Order matters: the robots
    verdicts are wrapped in a PermissionError whose text also names the path,
    so they are tested before the bare HTTP statuses."""
    s = str(reason or "")
    if "Tunnel connection failed" in s:
        return UNREAD_SANDBOX
    if "could not be read (401" in s or "could not be read (403" in s:
        return UNREAD_HOST_REFUSES
    if "could not be reached" in s:
        return UNREAD_ROBOTS_UNREACHABLE
    if "while the site is failing" in s or re.search(r"HTTP Error 5\d\d", s):
        return UNREAD_SITE_FAILING
    if "HTTP Error 401" in s or "HTTP Error 403" in s:
        return UNREAD_HOST_REFUSES
    if "HTTP Error 404" in s or "HTTP Error 410" in s:
        return UNREAD_PAGE_NOT_FOUND
    if "no_readable_text" in s or "readable" in s:
        return UNREAD_BELOW_FLOOR
    if any(w in s for w in ("URLError", "RemoteDisconnected", "timed out", "TimeoutError", "ConnectionReset", "SSL", "IncompleteRead")):
        return UNREAD_NETWORK
    return UNREAD_OTHER

# Text nodes are split on these before comparison, so "Office of Science —
# Advancing discovery" offers "Office of Science" as a label.
LABEL_SEPARATORS = re.compile(r"\s*[—–|·•:>›»/·]\s*|\s+[-–]\s+|\n+")
# Bounded scaffolding a real heading may wrap a name in: "About the U.S.
# Department of Energy" is the Department's own H1, not a sentence about it.
SCAFFOLD_TOKENS = frozenset(
    "about the a an our welcome to home homepage official website site page of us u s united states usa gov "
    "overview mission history contact leadership organization organisation".split()
)
MAX_SCAFFOLD_TOKENS = 5
# A curated label rather than an organisation's name: no official page can
# contain "Individual Senator Offices (100)", and publishing "we read the page
# and it was not there" about one asserts a failed existence check against a
# body that plainly exists.
COUNT_LABEL_PATTERN = re.compile(r"\(\s*[≈~]?\d[\d,]*\s*\+?\s*(?:[A-Za-z .&-]{0,30})?\)|\(\s*\d+\s*\)|\b\d+\s*\+")

#: A count written as prose rather than parenthesised: "Regional Director —
#: 10 Regions", "All 94 District Courts", "18 VA Integrated Service Networks".
#: The number is the graph's own annotation of how many things a node stands
#: for, so no page will ever carry it as a label and fetching is wasted.
#:
#: This replaced a rule that refused ANY name containing a digit, which is
#: what the first live probe pass surfaced: it silently refused 268 nodes
#: whose names are not counts at all -- the eleven `U.S. Court of Appeals for
#: the Nth Circuit`, nineteen `VISN N` networks, `K-9 Unit`, the Joint Staff's
#: `J3`, `Army G-2`, `OPNAV N2/N6`, `AF/A5`. Those have real pages and were
#: never fetched, and the record said `not_checkable` -- a claim that the
#: NAME could never be evidence, which was false of every one of them.
#:
#: The discriminator is a cardinal number followed, inside the same
#: dash-delimited segment of the name, by a plural word. "10 Regions" counts
#: regions; "VISN 1 — New England" does not count anything, and the number is
#: part of the network's name. Segment-wise because this graph's convention is
#: `<name> — <qualifier>`, so the number and the thing it counts always sit on
#: the same side of the dash. Checked against every digit-bearing name in the
#: curated file: 56 refused, all genuinely counts; 212 freed, none of them.
#:
#: A parenthetical is a segment of its own, for exactly the reason the dash is.
#: "EPA Region 8 (Mountains and Plains)" is EPA's own wording for its eighth
#: region, and reading the cardinal outside the bracket together with the
#: plural inside it makes the name count mountains. The bracket is a qualifier
#: the way the dashed tail is -- `canonical_name_key` drops it entirely, so it
#: is never matched against a page either way -- and a number outside it does
#: not count the words inside it. The genuinely parenthesised counts have the
#: number INSIDE the bracket and the thing counted outside ("Individual Senator
#: Offices (100)"), and those are COUNT_LABEL_PATTERN's, not this rule's. This
#: changes the verdict on no name in the curated file; it is what lets an
#: agency's own bracketed qualifier be proposed as a name at all.
_NAME_SEGMENT = re.compile(r"\s*[—–]\s*|\s+[-]\s+")
_PARENTHETICAL = re.compile(r"\(([^)]*)\)")
_CARDINAL_TOKEN = re.compile(r"^\d[\d,]*$")
_NAME_WORD = re.compile(r"[^\s(),./]+")


def _count_segments(name: str) -> list[str]:
    """The name split into the parts a count may not be read across."""
    parts: list[str] = []
    for segment in _NAME_SEGMENT.split(str(name or "")):
        parts.append(_PARENTHETICAL.sub(" ", segment))
        parts.extend(_PARENTHETICAL.findall(segment))
    return parts


def states_a_count_in_prose(name: str) -> bool:
    """Is this name counting things, rather than merely containing a number?"""
    for segment in _count_segments(name):
        tokens = _NAME_WORD.findall(segment)
        for index, token in enumerate(tokens):
            if not _CARDINAL_TOKEN.match(token):
                continue
            for later in tokens[index + 1:]:
                if later.isalpha() and later.lower().endswith("s"):
                    return True
    return False
GENERIC_SINGLE_TOKENS = frozenset(
    "defense energy personnel cybersecurity seapower airland constitution security policy operations "
    "administration management leadership committees districts offices staff research development "
    "science engineering geosciences education health justice labor commerce interior state treasury".split()
)

Fetcher = Callable[[str], str]


# Site chrome: the navigation, banner and footer every page of a site
# carries. A label found there is real — it is where agencies list their
# bureaus — but it is a fact about the site, not about the page, and the
# record says which. Text there also does not make a page "read": the
# 2026-09-06 live run recorded fifteen HUD units as "checked and not
# listed" against www.hud.gov/about, which served 690 characters of .gov
# banner and footer address and no body at all.
CHROME_TAGS = {"nav", "header", "footer", "aside"}
CHROME_ROLES = {"navigation", "banner", "contentinfo", "complementary"}
CHROME_CLASS_HINTS = ("usa-banner", "usa-header", "usa-footer", "usa-nav", "site-header", "site-footer", "skip-link",
                      # Drupal's masthead: the 2026-09-20 sweep saw a logo lockup on acl.gov surface as a CONTENT label through it.
                      "main-header")
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
REGION_NAVIGATION = "navigation"
REGION_CONTENT = "content"
KNOWN_REGIONS = (REGION_NAVIGATION, REGION_CONTENT)


@dataclass
class PageText:
    """What a visitor could read on a page, kept apart by where it sits."""

    fragments: list[str] = field(default_factory=list)
    regions: list[str] = field(default_factory=list)          # parallel to fragments
    loose_fragments: list[str] = field(default_factory=list)  # a logo's alt text, an SVG title: never a label
    content_chars: int = 0                                    # readable text outside the site chrome

    @property
    def readable(self) -> bool:
        return self.content_chars >= MIN_READABLE_CHARS


class LabelParser(HTMLParser):
    """Collect each element's text separately, tagged by region.

    Not the directory crawler's TextFragmentParser: that one skips nav,
    header, footer and title, which on an agency site is exactly where the
    sub-office list and the page's own H1 live — it would have made the
    evidence reader systematically unable to see the evidence. Only markup
    that is never displayed text is skipped here.
    """

    SKIP_TAGS = {"script", "style", "noscript", "template", "svg"}
    # `title`/`aria-label` name a thing a reader can see. On these elements
    # they name nothing: the element renders no box at all. www.fmc.gov and
    # www.sba.gov both carry <link rel="alternate" title="Federal Maritime
    # Commission » Feed"> in <head>, and LABEL_SEPARATORS splits that at "»"
    # into exactly the unit's name — a confirmation out of head metadata no
    # visitor ever sees. Worse, find_label returns the FIRST match in
    # document order, so on a page whose head precedes its visible heading
    # the recorded matchedText would be text an auditor cannot find on the
    # live page, which is the one thing that field exists to make possible.
    METADATA_TAGS = {
        "link", "meta", "base", "head", "html", "title",
        "script", "style", "noscript", "template", "param", "source", "track",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.page = PageText()
        self._skip_depth = 0
        self._svg_depth = 0
        self._in_svg_title = False
        self._open: list[tuple[str, bool]] = []   # (tag, opened chrome)

    @property
    def fragments(self) -> list[str]:
        return self.page.fragments

    @property
    def _in_chrome(self) -> bool:
        return any(is_chrome for _, is_chrome in self._open)

    @staticmethod
    def _is_chrome(tag: str, attrs: list[tuple[str, str | None]]) -> bool:
        if tag in CHROME_TAGS:
            return True
        for key, value in attrs:
            if not value:
                continue
            if key == "role" and value.strip().lower() in CHROME_ROLES:
                return True
            if key in ("class", "id") and any(hint in value.lower() for hint in CHROME_CLASS_HINTS):
                return True
        return False

    def _add(self, text: str, *, from_data: bool) -> None:
        text = " ".join(text.split())
        if not text:
            return
        region = REGION_NAVIGATION if self._in_chrome else REGION_CONTENT
        self.page.fragments.append(text)
        self.page.regions.append(region)
        if from_data and region == REGION_CONTENT:
            self.page.content_chars += len(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "svg":
            self._svg_depth += 1
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        if self._svg_depth and tag == "title":
            self._in_svg_title = True
        if tag == "img":
            # The logo's alt text names the agency on cia.gov/about and
            # epa.gov/aboutepa and nowhere else readable. It is not a label —
            # nothing is confirmed by it — but it is enough to withhold "its
            # own page does not name it".
            for key, value in attrs:
                if key == "alt" and value and value.strip():
                    self.page.loose_fragments.append(" ".join(value.split()))
        if tag not in VOID_TAGS:
            self._open.append((tag, self._is_chrome(tag, attrs)))
        # A link's accessible name is a label even when its text is an icon —
        # but only where there is something on the page to label.
        if tag in self.METADATA_TAGS or self._skip_depth:
            return
        for key, value in attrs:
            if key in ("title", "aria-label") and value and value.strip():
                self._add(value, from_data=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        if tag == "svg" and self._svg_depth > 0:
            self._svg_depth -= 1
        if tag == "title":
            self._in_svg_title = False
        for index in range(len(self._open) - 1, -1, -1):
            if self._open[index][0] == tag:
                del self._open[index:]
                break

    def handle_data(self, data: str) -> None:
        if self._in_svg_title:
            text = " ".join(data.split())
            if text:
                self.page.loose_fragments.append(text)
            return
        if self._skip_depth:
            return
        self._add(data, from_data=True)


def parse_page(html: str) -> PageText:
    parser = LabelParser()
    parser.feed(html)
    return parser.page


def utc_now_iso() -> str:

    return datetime.now(tz=timezone.utc).replace(microsecond=0).isoformat()


def load_evidence(path: str | Path | None) -> dict[str, dict[str, Any]]:
    if path is None:
        return {}
    payload = load_json_file(path, default_factory=dict)
    if not isinstance(payload, dict):
        return {}
    records = payload.get("nodes") if isinstance(payload.get("nodes"), dict) else payload
    return {str(k): v for k, v in records.items() if isinstance(v, dict) and not str(k).startswith("_")}


def load_official_sites(path: str | Path | None) -> dict[str, list[str]]:
    """node id -> candidate official URLs. A candidate is something to fetch,
    not a claim: the file says so in its own `_note`."""
    if path is None:
        return {}
    payload = load_json_file(path, default_factory=dict)
    if not isinstance(payload, dict):
        return {}
    sites: dict[str, list[str]] = {}
    for node_id, value in payload.items():
        if str(node_id).startswith("_"):
            continue
        urls = value if isinstance(value, list) else [value]
        cleaned = [str(u).strip() for u in urls if isinstance(u, str) and u.strip().startswith("http")]
        if cleaned:
            sites[str(node_id)] = cleaned
    return sites


def candidate_urls(
    node_id: str, parent_map: dict[str, str], sites: dict[str, list[str]]
) -> tuple[list[str], str | None, int]:
    """The node's own official site, else the nearest ancestor's.

    Returns (urls, id of the node whose site was used, how many levels up it
    was found). The distance matters to what a miss means: a unit absent from
    its own page is a real negative; a unit absent from its parent's About
    page is nothing at all."""
    current: str | None = node_id
    distance = 0
    while current:
        if current in sites:
            return list(sites[current]), current, distance
        current = parent_map.get(current)
        distance += 1
    return [], None, distance


def page_fragments(html: str) -> list[str]:
    return parse_page(html).fragments


def uncheckable_reason(name: str, *, is_post: bool = False) -> str | None:
    """Why this curated name could never be evidence, or None if it can be.

    `is_post` raises the floor for a position, and only there. An
    organisation's one-word name is refused when it is short or on a known
    list of words a page might merely use ("Energy", "Defense"). A post's
    one-word title is refused outright, whatever the word: the check is
    scoped to one organisation's page, which supplies the missing context
    for a qualified title ("blm.gov labels 'Deputy Director'" does say BLM
    has one), but a single bare noun — "Hydrologist", "Warden",
    "Specialist", "Judge" — is as likely to be prose, a byline or a careers
    listing as it is to be that page's label for this node's post. 49 of the
    2,731 reachable positions are named that way; none of them can be
    distinguished from a coincidence, so none of them is checked.
    """
    text = str(name or "").strip()
    if not text:
        return "empty_name"
    if COUNT_LABEL_PATTERN.search(text):
        return "curated_count_label"
    key = canonical_name_key(text)
    if not key:
        return "no_canonical_key"
    tokens = key.split()
    if states_a_count_in_prose(text):
        # Not "any digit": see states_a_count_in_prose. The old rule refused
        # every `U.S. Court of Appeals for the Nth Circuit` and every `VISN N`
        # as a count label, which is a claim about the NAME and was false.
        return "curated_count_label"
    if is_post and len(tokens) < 2:
        return REASON_POST_TITLE_TOO_GENERIC
    if len(tokens) == 1 and (len(key) < 4 or key in GENERIC_SINGLE_TOKENS):
        # "Energy", "Defense", "Personnel": a page using the word is not a
        # page naming the unit, and a bare word cannot distinguish them.
        return "name_too_generic"
    return None


def uncheckable_reason_for_node(node: dict[str, Any] | None) -> str | None:
    """`uncheckable_reason` with the post floor applied by the node's type.

    Taking the node rather than the name is the same guard the committee fold
    uses: the stricter rule is granted by what the node IS, so a post
    re-typed as an office cannot keep a confirmation it could not have
    earned as a post, and an office re-typed as a post loses one it could.
    """
    if not node:
        return "empty_name"
    return uncheckable_reason(str(node.get("name") or ""), is_post=is_post_node(node))


def label_matches(key: str, fragment: str) -> bool:
    """Is this fragment the name, rather than text that contains the name?"""
    # An address is never a label. "director@usgs.gov" reduces to "director
    # usgs gov", and "gov" is a scaffold token, so it read as the label
    # "Director, USGS" on usgs.gov/about/key-officials (found 2026-09-21 by
    # the leadership-page sweep, refused before it was nominated). No
    # published confirmation rested on one; none may.
    if "@" in fragment:
        return False
    # The whole fragment first. The separator split runs before the key
    # drops parentheticals, so "Division of Social and Economic Sciences
    # (SBE/SES)" was split at the "/" into "… Sciences (SBE" and "SES)", and
    # a page that labels the unit exactly as the graph names it was recorded
    # as not naming it. Equality on the unsplit fragment is at least as strict
    # as equality on a part of it.
    if canonical_name_key(fragment) == key:
        return True
    for part in LABEL_SEPARATORS.split(fragment):
        candidate = canonical_name_key(part)
        if not candidate:
            continue
        if candidate == key:
            return True
        # A heading may wrap the name in bounded scaffolding, but nothing else.
        if candidate.endswith(" " + key):
            prefix = candidate[: -len(key) - 1].split()
            if prefix and len(prefix) <= MAX_SCAFFOLD_TOKENS and all(t in SCAFFOLD_TOKENS for t in prefix):
                return True
        if candidate.startswith(key + " "):
            suffix = candidate[len(key) + 1 :].split()
            if suffix and len(suffix) <= MAX_SCAFFOLD_TOKENS and all(t in SCAFFOLD_TOKENS for t in suffix):
                return True
    return False


# The graph names every committee and subcommittee with a type word in front
# — "House Committee on Armed Services", "Subcommittee on Livestock, Dairy &
# Poultry" — and the chambers' own sites label the same bodies without it:
# "Committee on Armed Services", "Livestock, Dairy, and Poultry" under a
# "Subcommittees" heading. Label equality refused 38 of the 78 not_found
# records on 2026-09-13 for that prefix and nothing else. The Senate-list
# module already folds exactly this scaffolding (congress.committee_key,
# subcommittee_key) for the same kind of node; the page check now does the
# same, and only for that kind: COMMITTEE_TYPES is the whole scope, so
# "Office of Science" can never match "Science". A core of one token is
# refused outright ("Subcommittee on Readiness" is not confirmed by the word
# "Readiness" anywhere on armedservices.house.gov), which is the same floor
# GENERIC_SINGLE_TOKENS puts under a curated name. A match made this way is
# recorded with the rule and the label as printed, so the site can say
# "as 'Livestock, Dairy, and Poultry'" and never pretend the prefix was there.
COMMITTEE_TYPES = frozenset({"committee", "subcommittee"})
MATCH_RULE_COMMITTEE = "committee_scaffolding_folded"
_CHAMBER_PREFIXES = ("house ", "senate ")
_COMMITTEE_PREFIXES = (
    "permanent select committee on ", "select committee on ", "special committee on ",
    "joint committee on ", "subcommittee on ", "committee on ",
)
_COMMITTEE_SUFFIXES = (" subcommittee", " committee")


def committee_core_key(key: str) -> str:
    """'house committee on armed services', 'committee on armed services' and
    'armed services committee' → 'armed services'. '' when fewer than two
    tokens remain, so a bare word can never confirm a committee."""
    text = str(key or "").strip()
    for prefix in _CHAMBER_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):]
            break
    # The curated artifact nests two: "committee on select committee on ethics".
    for _ in range(2):
        for prefix in _COMMITTEE_PREFIXES:
            if text.startswith(prefix):
                text = text[len(prefix):]
                break
        if text.startswith("the "):
            text = text[len("the "):]
    for suffix in _COMMITTEE_SUFFIXES:
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    text = text.strip()
    return text if len(text.split()) >= 2 else ""


def label_matches_folded(core: str, fragment: str) -> bool:
    """Is this fragment the committee's name once the type words are set
    aside on both sides? Exact after folding; no scaffold allowance."""
    if not core:
        return False
    for part in LABEL_SEPARATORS.split(fragment):
        if committee_core_key(canonical_name_key(part)) == core:
            return True
    return False


def folds_committee(node: dict[str, Any] | None) -> bool:
    return bool(node) and str(node.get("type") or "").strip().casefold() in COMMITTEE_TYPES


def name_appears_unlabelled(name: str, fragments: list[str]) -> bool:
    """Is the unit's name anywhere in this page's text, even if not as a label?

    Deliberately loose — it joins fragments, so it will match a phrase that
    spans two elements. That looseness is safe here and nowhere else: this
    answers "may we say the page does not name it?", and a false positive
    only makes the record more cautious. It must never be used to confirm.
    """
    key = canonical_name_key(name)
    if not key:
        return False
    haystack = canonical_name_key(" ".join(fragments))
    return bool(haystack) and key in haystack


def find_label(name: str, fragments: list[str]) -> str | None:
    """The page fragment that is this node's name, verbatim, or None.

    The returned string is text as it appears on the page — not a
    canonicalised slice — so a human auditing evidence.json can search for it
    on the live page.
    """
    found = find_label_region(name, fragments)
    return found[0] if found else None


def find_label_region(name: str, fragments: list[str] | PageText) -> tuple[str, str] | None:
    """The matching fragment and the region it sits in: `content`, or
    `navigation` for the site-wide chrome (nav, header, footer, banner) —
    a listing there holds for every page of the site, and the record says
    so. A bare fragment list is all content."""
    found = find_label_region_rule(name, fragments)
    return (found[0], found[1]) if found else None


def alias_matching(aliases: Sequence[Alias], fragment: str) -> Alias | None:
    """The recorded alternative this fragment is a label of, if any. Tried
    only after equality and the committee fold have both failed, so a page
    carrying the graph's own name is never recorded as an alias match."""
    for alias in aliases or ():
        if alias.key and label_matches(alias.key, fragment):
            return alias
    return None


def find_label_region_rule(
    name: str,
    fragments: list[str] | PageText,
    *,
    fold_committee: bool = False,
    is_post: bool = False,
    regions_allowed: tuple[str, ...] | None = None,
    aliases: Sequence[Alias] = (),
) -> tuple[str, str, str | None] | None:
    """As find_label_region, plus the rule that made the match: None for
    plain label equality, MATCH_RULE_COMMITTEE when the committee fold was
    needed, MATCH_RULE_ALIAS when the page printed a recorded alternative
    name. Equality is tried on every fragment first, so a page that carries
    the name in full is never recorded as folded or aliased; the alias is
    tried last, so it can only ever add a match the strict rules missed.

    `regions_allowed` narrows which parts of the page may confirm. Callers
    pass `(REGION_CONTENT,)` for a post, so a title found only in the
    site-wide navigation, header or footer cannot confirm it; see
    REASON_POST_ONLY_IN_NAVIGATION for why that asymmetry exists.

    `aliases` are this node's accepted rows from
    `data/curation/node_aliases.json`. An empty sequence -- the default -- is
    the behaviour every caller had before the table existed.
    """
    if uncheckable_reason(name, is_post=is_post):
        return None
    key = canonical_name_key(name)
    page = fragments if isinstance(fragments, PageText) else PageText(fragments=list(fragments), regions=[REGION_CONTENT] * len(fragments))
    pairs = [
        (fragment, region)
        for fragment, region in zip(page.fragments, page.regions)
        if regions_allowed is None or region in regions_allowed
    ]
    for fragment, region in pairs:
        if label_matches(key, fragment):
            return fragment[:200], region, None
    if fold_committee:
        core = committee_core_key(key)
        for fragment, region in pairs:
            if label_matches_folded(core, fragment):
                return fragment[:200], region, MATCH_RULE_COMMITTEE
    for fragment, region in pairs:
        if alias_matching(aliases, fragment):
            return fragment[:200], region, MATCH_RULE_ALIAS
    return None


def verify_node(
    node: dict[str, Any],
    urls: list[str],
    *,
    fetch: Fetcher,
    now: str | None = None,
    site_from: str | None = None,
    is_own_page: bool = False,
    aliases: Sequence[Alias] = (),
) -> dict[str, Any]:
    """Fetch each candidate URL and look for the node's name as a label.

    The record is the outcome of the checks that were actually made. Every
    URL whose page labelled the node is kept; when none did, the status says
    which of the four negative cases happened rather than collapsing them.
    """
    checked_at = now or utc_now_iso()
    name = str(node.get("name") or "")
    is_post = is_post_node(node)
    record: dict[str, Any] = {
        "name": name,
        "checkedAt": checked_at,
        "siteFrom": site_from,
        "ownPage": bool(is_own_page),
    }
    if is_post:
        record["isPost"] = True
    reason = uncheckable_reason(name, is_post=is_post)
    if reason:
        record["status"] = NOT_CHECKABLE
        record["reason"] = reason
        return record

    confirmed: list[dict[str, str]] = []
    failures: list[dict[str, str]] = []
    pages_fragments: list[list[str]] = []
    pages_read = 0
    for url in urls:
        if classify_source_url(url) != "official_site":
            failures.append({"url": url, "reason": "not_an_official_host"})
            continue
        try:
            html = fetch(url)
        except Exception as error:  # noqa: BLE001 — any failure is evidence of a failed fetch
            failures.append({"url": url, "reason": f"{error.__class__.__name__}: {error}"[:200]})
            continue
        page = parse_page(html)
        found = find_label_region_rule(
            name,
            page,
            fold_committee=folds_committee(node),
            is_post=is_post,
            # For a post, only the page's own body may confirm. The chrome
            # standard is host-blind inside `.gov` — this file already
            # documents that a footer link to an unrelated agency would
            # count — and for an organisation's name that is a tolerable
            # edge case, because agencies do not put other agencies'
            # names in their own mega-menus by accident. A job title is the
            # opposite: "Inspector General", "General Counsel" and "Chief
            # Information Officer" are standard site furniture, recurring
            # across 76 organisations in this graph as a copied stamp, and a
            # match in one department's footer would confirm a bureau's own
            # post from markup that says nothing about the bureau.
            regions_allowed=(REGION_CONTENT,) if is_post else None,
            aliases=aliases,
        )
        if found:
            # A label a visitor can see is a confirmation wherever it sits;
            # the region is recorded so a site-wide menu is not presented as
            # the page's own account of itself.
            pages_read += 1
            source = {"url": url, "matchedText": found[0], "matchedIn": found[1]}
            if found[2]:
                source["matchRule"] = found[2]
            if found[2] == MATCH_RULE_ALIAS:
                # Which recorded alternative, and on what authority. Both are
                # published, because the whole claim is that this document
                # printed a name the graph does not use for this unit.
                hit = alias_matching(aliases, found[0])
                if hit is None:
                    # The rule fired but no row owns the label: refuse rather
                    # than record a confirmation nothing can be audited to.
                    failures.append({"url": url, "reason": "alias_match_without_a_row"})
                    continue
                source["matchedAlias"] = hit.alias
                source["aliasBasis"] = hit.basis
            confirmed.append(source)
            continue
        if is_post and find_label_region_rule(name, page, is_post=is_post, aliases=aliases):
            # The title IS on the page, in the navigation, header or footer.
            # Recorded as its own outcome rather than folded into "the page
            # does not name it", which would be false, or into a
            # confirmation, which would rest on site furniture.
            pages_read += 1
            failures.append({"url": url, "reason": REASON_POST_ONLY_IN_NAVIGATION})
            continue
        if not page.readable:
            # 200 OK with no readable body: a JS shell, a bot challenge, a
            # soft 404 — or a real site's banner and footer around nothing.
            # Nobody read this page, so no negative may be concluded.
            failures.append({"url": url, "reason": "no_readable_text", "contentChars": page.content_chars})
            continue
        pages_read += 1
        pages_fragments.append(page.fragments + page.loose_fragments)
        failures.append({"url": url, "reason": "name_not_labelled_on_page"})

    if confirmed:
        record["status"] = CONFIRMED
        record["sources"] = confirmed
        if is_post:
            # Never METHOD_OWN_PAGE: a post has no page of its own, and
            # `is_own_page` would only be true if somebody listed a post in
            # official_sites.json, which the sites file is not for.
            record["method"] = METHOD_POST_ON_ORG_PAGE
        else:
            record["method"] = METHOD_OWN_PAGE if is_own_page else METHOD_PARENT_PAGE
    elif pages_read == 0:
        record["status"] = FETCH_FAILED
    elif not is_own_page:
        # An ancestor's page is not obliged to list this unit. Its silence is
        # not evidence that the unit does not exist.
        record["status"] = INCONCLUSIVE
        record["reason"] = REASON_ANCESTOR_PAGE
    elif any(name_appears_unlabelled(name, frags) for frags in pages_fragments):
        # The unit's own page names it, just not as a heading, link or list
        # item. That is a fact about this matcher, not about the unit, and
        # publishing "its official page did not name it" would overstate it:
        # cia.gov/about does say "Central Intelligence Agency", in a sentence.
        # The loose test is used ONLY to withhold a negative claim, never to
        # make a positive one, so it can lower the count and never raise it.
        record["status"] = INCONCLUSIVE
        record["reason"] = REASON_NAMED_NOT_LABELLED
    else:
        # The name is nowhere on the page in any form. epa.gov/aboutepa calls
        # itself "US EPA" throughout and never spells the agency out.
        record["status"] = NOT_FOUND
    record["pagesRead"] = pages_read
    if failures:
        record["failures"] = failures
    return record


def verify_placement(
    node: dict[str, Any],
    parent_id: str,
    parent_urls: list[str],
    *,
    fetch: Fetcher,
    now: str | None = None,
) -> dict[str, Any] | None:
    """Does the parent's official page name this unit as a label?

    Returns a placement block, or None when nothing could be concluded
    because no parent page was readable — an unreadable page is a fact about
    the network and must not be recorded as "the parent does not list it".
    The block names the parent it was checked against, so a later re-parenting
    of the node in the curated file cannot inherit evidence for a different
    edge; apply_evidence_to_tree and the gate both compare it to the tree.

    A post gets no placement block at all. Its organisation's page naming it
    is one observation, already published as the post's existence under
    METHOD_POST_ON_ORG_PAGE; recording the same fetch a second time as
    evidence for the edge would present one finding as two, and would put
    positions into a placement count whose denominator ("N of M organisation
    placements") deliberately excludes them.
    """
    name = str(node.get("name") or "")
    if is_post_node(node):
        return None
    if uncheckable_reason(name):
        return None
    checked_at = now or utc_now_iso()
    urls_read: list[str] = []
    failures: list[dict[str, str]] = []
    for url in parent_urls:
        if classify_source_url(url) != "official_site":
            failures.append({"url": url, "reason": "not_an_official_host"})
            continue
        try:
            html = fetch(url)
        except Exception as error:  # noqa: BLE001 — a failed fetch concludes nothing
            failures.append({"url": url, "reason": f"{error.__class__.__name__}: {error}"[:200]})
            continue
        page = parse_page(html)
        found = find_label_region_rule(name, page, fold_committee=folds_committee(node))
        if found:
            block: dict[str, Any] = {
                "status": PLACEMENT_LISTED,
                "parentId": parent_id,
                "url": url,
                "matchedText": found[0],
                "matchedIn": found[1],
                "checkedAt": checked_at,
            }
            if found[2]:
                block["matchRule"] = found[2]
            return block
        if not page.readable:
            # Banner, header and footer around no body: the page was not
            # read, and "read and does not list it" may not be said of it.
            failures.append({"url": url, "reason": "no_readable_text", "contentChars": page.content_chars})
            continue
        urls_read.append(url)
    if not urls_read:
        return None
    # Only the pages actually read are named: an auditor must not be told a
    # page that 404ed "was read and does not list it".
    block: dict[str, Any] = {"status": PLACEMENT_NOT_LISTED, "parentId": parent_id, "urlsRead": urls_read, "checkedAt": checked_at}
    if failures:
        block["failures"] = failures
    return block


def placement_from_record(record: dict[str, Any], parent_id: str | None) -> dict[str, Any] | None:
    """The placement evidence a record carries for the given parent, if any.

    An explicit `placement` block wins. Failing that, a confirmation made on
    the parent's own page (method parent, siteFrom == parent) is the same
    fetch and the same fact — the parent's page named the child — and counts
    without being fetched again. Anything checked against a different parent
    is not evidence for this edge and is ignored.
    """
    if not parent_id:
        return None
    block = record.get("placement")
    if isinstance(block, dict) and str(block.get("parentId") or "") == parent_id:
        # An explicit block for this parent decides, whichever way it went.
        # The first version let an older parent-page confirmation override a
        # NEWER not_listed block, so a retraction found by re-reading the very
        # page the claim rested on could never reach the site.
        return block if block.get("status") == PLACEMENT_LISTED else None
    if (
        record.get("status") == CONFIRMED
        and str(record.get("method") or "") == METHOD_PARENT_PAGE
        and str(record.get("siteFrom") or "") == parent_id
    ):
        sources = [src for src in (record.get("sources") or []) if isinstance(src, dict) and src.get("url")]
        if sources:
            derived = {
                "status": PLACEMENT_LISTED,
                "parentId": parent_id,
                "url": str(sources[0]["url"]),
                "matchedText": sources[0].get("matchedText"),
                "matchedIn": sources[0].get("matchedIn"),
                "checkedAt": record.get("checkedAt"),
                "derivedFrom": "parent_page_confirmation",
            }
            if sources[0].get("matchRule"):
                derived["matchRule"] = str(sources[0]["matchRule"])
            return derived
    return None


def evidence_names_this_node(
    node_name: str,
    matched_text: Any,
    node: dict[str, Any] | None = None,
    aliases: Sequence[Alias] = (),
) -> bool:
    """Does the recorded label still name the node as it is now called?

    Records are keyed by id and never re-fetched once confirmed. A curator
    renaming a node while keeping its id would otherwise carry a green badge
    earned by a different name. When no text was recorded (older records)
    there is nothing to compare and the record stands."""
    if not matched_text:
        return True
    key = canonical_name_key(node_name)
    if not key:
        return False
    if label_matches(key, str(matched_text)):
        return True
    # A recorded alternative names the node too -- but only one the table
    # holds for THIS node right now, which is itself re-adjudicated against
    # the node's current name on every build. A row deleted, or invalidated
    # by a rename, takes the confirmation with it.
    if alias_matching(aliases, str(matched_text)):
        return True
    # The fold is granted by the node's kind, never by the record: a
    # committee re-typed as an office keeps nothing it earned as a committee.
    return folds_committee(node) and label_matches_folded(committee_core_key(key), str(matched_text))


def claimed_by_another_stage(node: dict[str, Any], url: str) -> bool:
    """Did some other stage put this URL here and still vouch for it?

    The sweep below takes back everything on a node that carries one of this
    module's claims, because a record deleted from evidence.json leaves no
    other trace of the URL it used to publish. That over-collects: a node can
    hold URLs no evidence run ever fetched. The Treasury dataset URL is the
    one that bit — it went onto every node with a measured outlay line, and
    the sweep only trips on a node that already carries a verificationMethod,
    so the URL survived the build that first confirmed the node and vanished
    on the next one, taking the node from verified to partial and dropping the
    provenance of a measured cost. A sourceType a URL still answers to is the
    evidence that another stage owns it.

    Only types this module never writes count. An official_site URL on a .gov
    host is indistinguishable from one this module wrote, so those are still
    swept and re-applied from the current evidence.
    """
    types = {str(t) for t in (node.get("sourceTypes") or [])}
    # Only the Treasury case. A first version also kept any URL whose
    # classified kind appeared in sourceTypes — circular for a host like
    # federalregister.gov, whose kind verify_node_sources infers from that
    # very URL, so a withdrawn directory listing could never be withdrawn.
    return TREASURY_DATASET_HOST in url and "treasury_outlays" in types


def clear_evidence_fields(node: dict[str, Any], official_urls: set[str]) -> bool:
    """Remove what a previous run's evidence put on this node. Returns True
    if anything was removed."""
    touched = False
    # The date is withdrawn with the fetch that supplied it. A node that
    # keeps a Treasury URL keeps its sources, but "last verified" must not go
    # on quoting a check whose record is gone.
    if node.get("evidenceVerifiedAt") and str(node.get("lastVerified") or "") == str(node.get("evidenceVerifiedAt")):
        node.pop("lastVerified", None)
        touched = True
    for field in EVIDENCE_OWNED_FIELDS:
        if field in node:
            node.pop(field, None)
            touched = True
    urls = [str(u) for u in (node.get("sourceUrls") or [])]
    kept = [u for u in urls if u not in official_urls or claimed_by_another_stage(node, u)]
    if len(kept) != len(urls):
        node["sourceUrls"] = kept
        touched = True
    # The type is a claim about the URLs. Withdrawing the last official URL
    # has to withdraw the label too, or the node goes on asserting an official
    # source with nothing behind it — which is exactly what the release gate
    # now refuses, and it caught this.
    if not any(classify_source_url(u) == "official_site" for u in kept):
        types = [str(t) for t in (node.get("sourceTypes") or []) if t != "official_site"]
        if len(types) != len(node.get("sourceTypes") or []):
            node["sourceTypes"] = types
            touched = True
    # The directory's own label goes with its URL (directories.py writes it).
    if not any("senate.gov/general/committee_membership/" in u for u in kept):
        types = [str(t) for t in (node.get("sourceTypes") or []) if t != "senate_committee_list"]
        if len(types) != len(node.get("sourceTypes") or []):
            node["sourceTypes"] = types
            touched = True
    if not any("clerk.house.gov/" in u for u in kept):
        types = [str(t) for t in (node.get("sourceTypes") or []) if t != "house_clerk_committee_list"]
        if len(types) != len(node.get("sourceTypes") or []):
            node["sourceTypes"] = types
            touched = True
    if not any("federalregister.gov/agencies/" in u for u in kept):
        types = [str(t) for t in (node.get("sourceTypes") or []) if t not in ("federal_register_directory", "federal_register")]
        if len(types) != len(node.get("sourceTypes") or []):
            node["sourceTypes"] = types
            touched = True
    # The current PLUM export's own label goes with its URL (plum_current.py
    # writes it), so a withdrawn listing does not leave the stage label
    # asserting a document that is no longer cited.
    if not any("escs.opm.gov/" in u for u in kept):
        types = [str(t) for t in (node.get("sourceTypes") or []) if t != "opm_plum_current_export"]
        if len(types) != len(node.get("sourceTypes") or []):
            node["sourceTypes"] = types
            touched = True
    return touched


def page_on_record_for_parent(url: Any, parent_id: str | None, sites: dict[str, list[str]] | None) -> bool:
    """Is this page still a candidate under the parent's own key?

    A placement that rests on a page is a claim about the PARENT'S page, so the
    page must still be one `official_sites.json` files under that parent. The
    comparison is by document (an #anchor, a trailing slash or http/https is
    not a different page; a redirect to another address is, and the record
    stores the candidate it fetched, never the address it landed on, so none
    arises). `sites is None` means no sites file was handed in: nothing to
    check against, so nothing is refused.
    """
    if sites is None:
        return True
    if not parent_id or not url:
        return False
    key = document_key(str(url))
    return any(document_key(str(known)) == key for known in sites.get(str(parent_id), []))


def apply_evidence_to_tree(
    root: dict[str, Any],
    evidence: dict[str, dict[str, Any]],
    *,
    index_tree=None,
    sites: dict[str, list[str]] | None = None,
    alias_table: AliasTable | None = None,
) -> dict[str, Any]:
    """Stamp evidence onto the nodes it names, and only what was observed.

    Every node is first stripped of the fields this module owns, so a claim
    the current evidence no longer supports stops being published even though
    the previously published graph is re-fed as a payload on every build.

    confirmed  -> sourceUrls, sourceTypes official_site, lastVerified,
                  verificationMethod (own page or parent page — a different
                  claim, and the node says which).
    not_found  -> lastVerified and verificationFailure only, and only when no
                  other route gave the node a source. The site renders that as
                  checked-and-failed, distinct from never-checked.
    everything else -> counted, applied to nothing. No page was read, or the
                  page that was read was not obliged to name this unit, or the
                  curated name could never have been found.
    """
    if index_tree is None:
        from data_pipeline.exporter.build_graph import index_tree as _index_tree

        index_tree = _index_tree
    stats = {
        CONFIRMED: 0, NOT_FOUND: 0, INCONCLUSIVE: 0, FETCH_FAILED: 0, NOT_CHECKABLE: 0,
        "own_page_confirmations": 0, "parent_page_confirmations": 0,
        "unknown_node": 0, "unknown_status": 0, "urls_added": 0, "stale_claims_cleared": 0,
    }
    node_map, parent_map = index_tree(root)
    # The reviewed alternative names, adjudicated against the tree as it is
    # now -- so a row whose node has been renamed is already refused before
    # any record is read.
    if alias_table is None:
        alias_table = load_alias_table(node_map=node_map, parent_map=parent_map)
    stats.update({"alias_confirmations": 0, "alias_records_without_a_row": 0, "placements_refused_alias": 0})
    stats.update({
        "placements_evidenced": 0, "placements_checked_not_listed": 0, "placements_stale_parent": 0,
        "placements_stale_name": 0, "existence_stale_name": 0, "placements_not_checkable_no_parent_page": 0,
        "existence_folded": 0, "placements_folded": 0,
        PLACEMENT_ONLY: 0,
    })
    # Withdraw every claim this module previously published before applying
    # the current evidence. The URL set is exactly the URLs the current
    # evidence file confirms, plus any this module could have written before.
    official_urls = {
        str(source.get("url"))
        for record in evidence.values()
        for source in (record.get("sources") or [])
        if isinstance(source, dict) and source.get("url")
    }
    for node in node_map.values():
        # Any field this module owns marks a node it wrote to. The first
        # version keyed on four of them and left `placementCheckable: False`
        # standing on a node whose parent had since gained a page.
        if any(field in node for field in EVIDENCE_OWNED_FIELDS):
            # Strip only what this module put there: the node's own record of
            # it, falling back to the current evidence file's URLs for nodes
            # published before that record existed. Never the node's whole
            # list — that took the Treasury URL off 26 measured nodes.
            mine = {str(u) for u in (node.get("evidenceUrls") or [])} or set(official_urls)
            if clear_evidence_fields(node, mine):
                stats["stale_claims_cleared"] += 1
            if not node.get("sourceUrls"):
                node.pop("lastVerified", None)
            verify_node_sources(node)

    for node_id, record in evidence.items():
        node = node_map.get(node_id)
        if node is None:
            stats["unknown_node"] += 1
            continue
        status = str(record.get("status") or "")
        checked_at = str(record.get("checkedAt") or "").strip()
        if status not in (CONFIRMED, NOT_FOUND, INCONCLUSIVE, FETCH_FAILED, NOT_CHECKABLE, PLACEMENT_ONLY):
            stats["unknown_status"] += 1
            continue
        if status == PLACEMENT_ONLY:
            stats[PLACEMENT_ONLY] += 1
            continue
        if status != CONFIRMED:
            # Nothing was learned that can be published, except that a unit
            # absent from its own page is a real negative.
            stats[status] += 1
            if status == FETCH_FAILED and checked_at:
                # A page that went unread is still a fact the reader is owed:
                # 67 of the 68 hosts this project had recorded as refusing
                # robots.txt refuse the page too (docs/NETWORK_ACCESS.md 11),
                # and "Not yet verified" said nothing about that. This stamps
                # WHY, from the record's own reason, and nothing else -- no
                # lastVerified, no failure, no source: nothing was learned
                # about the unit, only about the host.
                failed = [f for f in (record.get("failures") or []) if isinstance(f, dict) and f.get("url")]
                kind = unread_kind(failed[0].get("reason")) if failed else None
                if kind == UNREAD_SANDBOX:
                    # The proxy refused the tunnel: nothing reached the host,
                    # so there is no fact about the host to publish.
                    stats["unread_sandbox_skipped"] = stats.get("unread_sandbox_skipped", 0) + 1
                elif failed:
                    first = failed[0]
                    node["verificationUnread"] = {
                        "kind": kind,
                        "url": str(first["url"]),
                        "host": urlparse(str(first["url"])).netloc.lower(),
                        "checkedAt": checked_at,
                        "attempts": len(failed),
                        "detail": str(first.get("reason") or "")[:160],
                    }
                    stats["unread_stamped"] = stats.get("unread_stamped", 0) + 1
                continue
            if status == NOT_FOUND and not node.get("sourceUrls") and checked_at:
                # The page that was read, so the claim can be checked. Without
                # it the panel said "its official page does not name it"
                # while naming no page — a negative a reader could not audit,
                # where every positive carries its URL. The URL is recorded as
                # the subject of a failed check, never as a source.
                read = [
                    str(f.get("url")) for f in (record.get("failures") or [])
                    if isinstance(f, dict) and f.get("reason") == "name_not_labelled_on_page" and f.get("url")
                ]
                if not read:
                    # A record that cannot say which page was read cannot
                    # support the claim the panel would print. Nothing is
                    # applied, exactly as for the statuses that learned
                    # nothing; the record still counts in the stats.
                    stats["not_found_without_a_page"] = stats.get("not_found_without_a_page", 0) + 1
                    continue
                node["lastVerified"] = checked_at
                node["evidenceVerifiedAt"] = checked_at
                node["verificationFailure"] = NOT_FOUND
                node["verificationSiteFrom"] = record.get("siteFrom")
                node["verificationFailureSource"] = {
                    "source": "own_official_page", "url": read[0], "urlsRead": read, "checkedAt": checked_at,
                }
                verify_node_sources(node)
            continue

        sources = [s for s in record.get("sources", []) if isinstance(s, dict) and s.get("url")]
        official = [s for s in sources if classify_source_url(str(s["url"])) == "official_site"]
        if not official:
            # No official URL behind it: not a confirmation at all.
            stats["unknown_status"] += 1
            continue
        node_aliases = alias_table.for_node(node_id)
        # A source recorded as an alias match is kept only while the table
        # still carries that exact alternative for this node. The row is what
        # licenses the claim, so a deleted row is a real withdrawal.
        kept: list[dict[str, Any]] = []
        for src in official:
            if str(src.get("matchRule") or "") == MATCH_RULE_ALIAS:
                quoted = str(src.get("matchedAlias") or "")
                if not quoted or alias_table.by_alias(node_id, quoted) is None:
                    stats["alias_records_without_a_row"] += 1
                    continue
            kept.append(src)
        sources = [
            s for s in kept
            if evidence_names_this_node(str(node.get("name") or ""), s.get("matchedText"), node, node_aliases)
        ]
        if not sources:
            # The label recorded names a unit this node is no longer called.
            stats["existence_stale_name"] += 1
            continue
        # A folded match is published as one: the rule, and the label as the
        # page prints it, so the panel can quote the page rather than the
        # graph. An unfolded match on any page outranks it — the plain claim
        # is the stronger one and the one shown.
        aliased = [s for s in sources if s.get("matchRule") == MATCH_RULE_ALIAS]
        folded = [s for s in sources if s.get("matchRule") == MATCH_RULE_COMMITTEE]
        plain = [s for s in sources if not s.get("matchRule")]
        # Every alias-derived page is recorded in the block whichever rule
        # wins the headline, because the cap has to see all of them: a node
        # reached by one plain page and one alias page keeps the plain claim
        # and must not be graded as if two documents had named it outright.
        for src in aliased:
            hit = alias_table.by_alias(node_id, str(src.get("matchedAlias") or ""))
            if hit is not None:
                stamp_alias_match(node, hit.block(
                    source="own_official_page" if record.get("ownPage") else "parent_official_page",
                    url=str(src.get("url") or ""),
                    matched_text=str(src.get("matchedText") or "")[:200],
                    scope=ALIAS_SCOPE_NODE,
                ))
        if aliased and not plain and not folded:
            # Every page that named this unit named it by another recorded
            # name. The weaker claim is published as the weaker claim: the
            # rule, the alternative and the label as the page prints it.
            node["verificationMatchRule"] = MATCH_RULE_ALIAS
            node["verificationMatchedText"] = str(aliased[0].get("matchedText") or "")[:200]
            stats["alias_confirmations"] += 1
        elif folded and not plain:
            node["verificationMatchRule"] = MATCH_RULE_COMMITTEE
            node["verificationMatchedText"] = str(folded[0].get("matchedText") or "")[:200]
            stats["existence_folded"] += 1
        elif is_post_node(node):
            # A post quotes its label too, and for a stronger reason than a
            # committee does: "General Counsel" recurs at 84 organisations
            # and "Inspector General" at 72, so the only thing separating
            # this node's confirmation from another's is which page carried
            # the text and what the text was. Both are published, so a
            # reader can check the claim against the live page rather than
            # taking a badge on trust.
            node["verificationMatchedText"] = str(sources[0].get("matchedText") or "")[:200]
        urls = [str(s["url"]) for s in sources]
        existing = [str(u) for u in (node.get("sourceUrls") or [])]
        for url in urls:
            if url not in existing:
                existing.append(url)
                stats["urls_added"] += 1
        node["sourceUrls"] = existing
        node["evidenceUrls"] = list(urls)
        types = [str(t) for t in (node.get("sourceTypes") or [])]
        if "official_site" not in types:
            types.append("official_site")
        node["sourceTypes"] = types
        if checked_at and (not node.get("lastVerified") or checked_at > str(node.get("lastVerified"))):
            node["lastVerified"] = checked_at
        if checked_at:
            node["evidenceVerifiedAt"] = checked_at
        method = str(record.get("method") or (METHOD_OWN_PAGE if record.get("ownPage") else METHOD_PARENT_PAGE))
        node["verificationMethod"] = method
        regions = [str(s.get("matchedIn")) for s in sources if s.get("matchedIn") in KNOWN_REGIONS]
        if regions:
            # Content beats navigation: if any page named it in its body,
            # that is the stronger claim and the one shown.
            node["verificationMatchedIn"] = REGION_CONTENT if REGION_CONTENT in regions else REGION_NAVIGATION
        node["verificationSiteFrom"] = record.get("siteFrom")
        stats[CONFIRMED] += 1
        stats["own_page_confirmations" if method == METHOD_OWN_PAGE else "parent_page_confirmations"] += 1
        verify_node_sources(node)

    # Placement is applied in its own pass: a unit's existence and its
    # position in the hierarchy are separate claims, and a record may carry
    # evidence for the edge (the parent's page lists it) while the unit's own
    # page was never read.
    for node_id, record in evidence.items():
        node = node_map.get(node_id)
        if node is None:
            continue
        if is_post_node(node):
            # No placement claim is ever published for a post, whatever a
            # record carries. `verify_placement` refuses to write one and
            # `placement_from_record` cannot derive one from the post
            # method — this is the third guard, and the one that holds if an
            # older or hand-edited record ever arrives with a block on it.
            if isinstance(record.get("placement"), dict):
                stats["placements_refused_post"] = stats.get("placements_refused_post", 0) + 1
            continue
        actual_parent = parent_map.get(node_id)
        block = record.get("placement") if isinstance(record.get("placement"), dict) else None
        if block and block.get("status") == PLACEMENT_LISTED and str(block.get("parentId") or "") != str(actual_parent or ""):
            # Evidence for an edge the tree no longer has. Never inherited.
            stats["placements_stale_parent"] += 1
        listed = placement_from_record(record, actual_parent)
        if listed and str(listed.get("matchRule") or "") == MATCH_RULE_ALIAS:
            # An alias is consulted for existence only. The placement claim
            # this project makes is "the parent's own page lists it by name";
            # a parent's page printing a name the graph does not use is a
            # weaker thing, and there is no honest wording for it that a
            # reader would not take as the plain claim. Refused, counted.
            stats["placements_refused_alias"] += 1
            listed = None
        if listed and not evidence_names_this_node(str(node.get("name") or ""), listed.get("matchedText"), node):
            stats["placements_stale_name"] += 1
            listed = None
        if listed and not page_on_record_for_parent(listed.get("url"), actual_parent, sites):
            # The page the claim rests on is no longer one of this parent's
            # (the entry was removed or moved to another key). The listing is
            # a fact about a page nobody now files under the parent.
            stats["placements_page_off_record"] = stats.get("placements_page_off_record", 0) + 1
            listed = None
        if listed and classify_source_url(str(listed.get("url") or "")) == "official_site":
            node["placementVerified"] = True
            node["placementUrl"] = str(listed["url"])
            node["placementVerifiedAt"] = listed.get("checkedAt")
            node["placementParentId"] = actual_parent
            node["placementMatchedText"] = listed.get("matchedText")
            # The claim named, beside the boolean, so the data product says
            # what was tested without needing the UI's wording.
            node["placementMethod"] = PLACEMENT_METHOD
            if listed.get("matchedIn") in KNOWN_REGIONS:
                node["placementMatchedIn"] = str(listed["matchedIn"])
            if listed.get("matchRule") == MATCH_RULE_COMMITTEE:
                node["placementMatchRule"] = MATCH_RULE_COMMITTEE
                stats["placements_folded"] += 1
            stats["placements_evidenced"] += 1
            # The same page, the same label, the same fact. A node whose own
            # queued host is walled reaches here with existence fetch_failed
            # and the parent's page listing it by name -- Federal Student Aid
            # ($76bn measured) and six DOE laboratories on 2026-09-20 -- and
            # the site said "not verified" beside "listed on its parent's
            # page". This file already treats the reverse direction as one
            # observation (a parent-page confirmation counts as placement
            # without a second fetch); the parent-page existence method is
            # exactly what this listing states, so it is published from it.
            if (
                not node.get("verificationMethod")
                and str(record.get("status") or "") in (FETCH_FAILED, INCONCLUSIVE, PLACEMENT_ONLY)
                and listed.get("checkedAt")
            ):
                url = str(listed["url"])
                urls = [str(u) for u in (node.get("sourceUrls") or [])]
                if url not in urls:
                    urls.append(url)
                node["sourceUrls"] = urls
                mine = [str(u) for u in (node.get("evidenceUrls") or [])]
                if url not in mine:
                    mine.append(url)
                node["evidenceUrls"] = mine
                types = [str(x) for x in (node.get("sourceTypes") or [])]
                if "official_site" not in types:
                    types.append("official_site")
                node["sourceTypes"] = types
                node["verificationMethod"] = METHOD_PARENT_PAGE
                if listed.get("matchedIn") in KNOWN_REGIONS:
                    node["verificationMatchedIn"] = str(listed["matchedIn"])
                # The label is quoted exactly where the confirmed path quotes
                # it: on a folded committee match, with the rule beside it.
                # An organisation's plain match carries no quote, and the
                # gate refuses one without the rule.
                if listed.get("matchRule") == MATCH_RULE_COMMITTEE:
                    node["verificationMatchRule"] = MATCH_RULE_COMMITTEE
                    node["verificationMatchedText"] = str(listed.get("matchedText") or "")[:200]
                node["verificationSiteFrom"] = actual_parent
                node["lastVerified"] = str(listed["checkedAt"])
                node["evidenceVerifiedAt"] = str(listed["checkedAt"])
                # The own page went unread; the gate refuses that fact beside a
                # page method, and the panel now states the stronger one.
                node.pop("verificationUnread", None)
                verify_node_sources(node)
                stats["existence_from_placement"] = stats.get("existence_from_placement", 0) + 1
        elif block and block.get("status") == PLACEMENT_NOT_LISTED and str(block.get("parentId") or "") == str(actual_parent or ""):
            # Read and not listed. Recorded so it is auditable; claims nothing.
            # Which pages were read, from the record and from nowhere else.
            # Official hosts only (the verifier reads no other kind), each
            # once, in the order the verifier read them -- and only pages that
            # are STILL on record under this parent: a negative that cites a
            # page the parent no longer carries says nothing about the parent.
            read: list[str] = []
            off_record = 0
            for url in block.get("urlsRead") or []:
                url = str(url or "")
                if url and url not in read and classify_source_url(url) == "official_site":
                    if page_on_record_for_parent(url, actual_parent, sites):
                        read.append(url)
                    else:
                        off_record += 1
            if sites is not None and not read:
                # Nothing it read is the parent's page now: not published, and
                # the node falls back to what a node with no placement record
                # gets (placementCheckable: false where the parent has no entry).
                stats["placements_not_listed_page_off_record"] = stats.get("placements_not_listed_page_off_record", 0) + 1
                continue
            node["placementVerified"] = False
            node["placementParentId"] = actual_parent
            node["placementVerifiedAt"] = block.get("checkedAt")
            stats["placements_checked_not_listed"] += 1
            if off_record:
                stats["placements_not_listed_pages_dropped_off_record"] = stats.get("placements_not_listed_pages_dropped_off_record", 0) + off_record
            if read:
                node["placementUrlsRead"] = read
                stats["placements_not_listed_with_urls"] = stats.get("placements_not_listed_with_urls", 0) + 1
            else:
                stats["placements_not_listed_without_urls"] = stats.get("placements_not_listed_without_urls", 0) + 1

    # "No evidence recorded" and "could not be checked" are different states.
    # Most organisations sit under a curated grouping ("The Cabinet") that
    # has no page of its own, so their edge is unreachable by this method;
    # saying so keeps the coverage number from reading as a failure to try.
    if sites is not None:
        for node_id, node in node_map.items():
            if node is root or node.get("placementVerified") is not None:
                continue
            if "position" in str(node.get("type") or "").casefold():
                continue
            parent = parent_map.get(node_id)
            if parent and parent not in sites:
                node["placementCheckable"] = False
                stats["placements_not_checkable_no_parent_page"] += 1
    return stats
