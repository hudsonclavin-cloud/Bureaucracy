"""Existence verification: fetched evidence only, and it reads as what it is.

The base graph has no source on any node. The only honest way one gets a
source is a page that NAMES the unit as a label of its own — a heading, a
link, a list item — read on a date. An adversarial review of the first
version of this module found three separate ways that searching the whole
page as one string manufactures confirmations, and two ways a claim outlives
the evidence for it. Every one of those has a test here.
"""

from __future__ import annotations

import io
import json
import shutil
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path
import urllib.request
from unittest import mock
from urllib.error import HTTPError, URLError

from data_pipeline.exporter.build_graph import build_graph, index_tree
from data_pipeline.verification import evidence
from data_pipeline.verification.evidence import (
    CONFIRMED,
    FETCH_FAILED,
    INCONCLUSIVE,
    REASON_ANCESTOR_PAGE,
    REASON_NAMED_NOT_LABELLED,
    METHOD_OWN_PAGE,
    METHOD_PARENT_PAGE,
    NOT_CHECKABLE,
    NOT_FOUND,
    PLACEMENT_LISTED,
    PLACEMENT_NOT_LISTED,
    apply_evidence_to_tree,
    candidate_urls,
    find_label,
    name_appears_unlabelled,
    placement_from_record,
    load_official_sites,
    page_fragments,
    uncheckable_reason,
    verify_node,
    verify_placement,
)
from urllib.robotparser import RobotFileParser

from urllib.robotparser import RobotFileParser

from data_pipeline.verification.politeness import (
    NO_FILE,
    RULES,
    RobotsFile,
    RobotsPolicy,
)
from scripts import verify_base_graph
from scripts.validate_published_graph import main as gate_main
from data_pipeline.verification.evidence import (  # noqa: E402
    EVIDENCE_OWNED_FIELDS,
    KNOWN_REGIONS,
    MIN_READABLE_CHARS,
    PLACEMENT_METHOD,
    PLACEMENT_ONLY,
    REGION_CONTENT,
    REGION_NAVIGATION,
    evidence_names_this_node,
    find_label_region,
    parse_page,
)


TEST_TMP_ROOT = Path(__file__).resolve().parent / ".tmp"
ROOT_ID = "the-constitution-of-the-united-states"
BASE = {
    "id": ROOT_ID,
    "name": "The Constitution of the United States",
    "type": "Foundation",
    "children": [
        {"id": "legislative-branch", "name": "Legislative Branch", "type": "Branch", "employees": "30,000", "children": []},
        {
            "id": "executive-branch",
            "name": "Executive Branch",
            "type": "Branch",
            "employees": "4,000,000",
            "children": [
                {
                    "id": "exec-dept-doe",
                    "name": "Department of Energy (DOE)",
                    "type": "Cabinet Department",
                    "children": [
                        {"id": "doe-science", "name": "Office of Science", "type": "Office", "children": [
                            {"id": "doe-science-director", "name": "Director, Office of Science", "type": "Position", "children": []},
                            # A bare job title, kept in the fixture on purpose:
                            # it is the shape the post floor refuses, and the
                            # test below pins that refusal in both directions.
                            {"id": "doe-science-hydrologist", "name": "Hydrologist", "type": "Position", "children": []},
                        ]},
                        {"id": "doe-nnsa", "name": "National Nuclear Security Administration", "type": "Component Agency", "children": []},
                        {"id": "doe-labs", "name": "National Laboratories (17)", "type": "Division", "children": []},
                    ],
                },
            ],
        },
        {"id": "judicial-branch", "name": "Judicial Branch", "type": "Branch", "employees": "30,000", "children": []},
    ],
}
DOE_PAGE = (
    "<html><head><title>Energy.gov</title></head><body>"
    "<nav><a href='/science'>Office of Science</a></nav>"
    "<h1>About the U.S. Department of Energy</h1>"
    "<p>We fund research in science and engineering across the nation, and our "
    "seventeen national laboratories are the backbone of that work. The Department "
    "was created in 1977 and today manages the nuclear stockpile, the power "
    "marketing administrations, and a research portfolio spanning basic science, "
    "applied energy and environmental management. This paragraph is long enough "
    "that the page counts as one a person could actually have read, which is the "
    "condition for saying a name was looked for and was not there.</p>"
    "<script>var x='National Nuclear Security Administration'</script>"
    "</body></html>"
)


class LabelMatchingTests(unittest.TestCase):
    """The three false-positive mechanisms an adversarial review found."""

    def test_a_common_word_in_prose_is_not_a_label(self) -> None:
        frags = page_fragments("<p>NSF supports research in science and engineering nationwide.</p>")
        self.assertIsNone(find_label("Engineering (ENG)", frags))
        self.assertIsNone(find_label("Science", frags))

    def test_a_shorter_name_is_not_confirmed_by_a_longer_one(self) -> None:
        frags = page_fragments("<h1>Office of Science and Technology Policy</h1><p>OSTP leads.</p>")
        self.assertIsNone(find_label("Office of Science", frags))
        self.assertEqual(find_label("Office of Science and Technology Policy", frags), "Office of Science and Technology Policy")

    def test_a_phrase_spanning_two_elements_is_not_on_the_page(self) -> None:
        frags = page_fragments("<span>Office of</span><span>Science</span>")
        self.assertIsNone(find_label("Office of Science", frags))

    def test_a_label_is_found_in_nav_headings_and_link_titles(self) -> None:
        """The directory crawler's parser skips nav, header and title, which is
        where an agency lists its offices. This one must not."""
        frags = page_fragments(DOE_PAGE)
        self.assertEqual(find_label("Office of Science", frags), "Office of Science")
        self.assertEqual(find_label("Department of Energy (DOE)", frags), "About the U.S. Department of Energy")
        self.assertIsNone(find_label("National Nuclear Security Administration", frags))  # only in a <script>
        self.assertEqual(find_label("Office of Science", page_fragments("<a title='Office of Science'><img/></a>")), "Office of Science")

    def test_metadata_that_renders_nothing_is_not_a_label(self) -> None:
        """The exact head markup www.fmc.gov and www.sba.gov serve.

        The separator split turns the feed title into the unit's name, so
        before this the page confirmed the Commission out of <head> — markup
        no visitor sees, and text no auditor can find on the live page.
        """
        head_only = (
            "<html><head><title>Page not about anyone</title>"
            "<link rel='alternate' type='application/rss+xml' "
            "title='Federal Maritime Commission &raquo; Feed' href='/feed/' />"
            "<meta name='application-name' aria-label='Federal Maritime Commission' />"
            "</head><body><p>Nothing here names it.</p></body></html>"
        )
        self.assertIsNone(find_label("Federal Maritime Commission (FMC)", page_fragments(head_only)))
        # The same name in something a reader can see is still evidence.
        self.assertEqual(
            find_label("Federal Maritime Commission (FMC)", page_fragments(head_only.replace(
                "<p>Nothing here names it.</p>", "<h1>Federal Maritime Commission</h1>"))),
            "Federal Maritime Commission",
        )

    def test_an_attribute_inside_skipped_markup_is_not_a_label(self) -> None:
        for markup in (
            "<svg><path aria-label='Office of Science'/></svg>",
            "<script><a title='Office of Science'>x</a></script>",
        ):
            with self.subTest(markup=markup):
                self.assertIsNone(find_label("Office of Science", page_fragments(markup)))

    def test_bounded_scaffolding_around_a_heading_still_matches(self) -> None:
        for heading in ("About the U.S. Department of Energy", "Department of Energy — Home", "Welcome to the Department of Energy"):
            with self.subTest(heading=heading):
                self.assertIsNotNone(find_label("Department of Energy (DOE)", page_fragments(f"<h1>{heading}</h1>")))
        # Not unbounded: a sentence is not a heading.
        self.assertIsNone(find_label("Department of Energy (DOE)", page_fragments(
            "<p>In 1977 Congress created what is now called the Department of Energy.</p>")))

    def test_a_slash_inside_a_parenthetical_does_not_split_the_label(self) -> None:
        """nsf.gov titles the unit exactly as the graph names it, acronym and
        all; the separator split ran before the key dropped the parenthetical
        and left "… Sciences (SBE" and "SES)", neither of which is the name."""
        self.assertEqual(
            find_label("Division of Social & Economic Sciences (SBE/SES)",
                       page_fragments("<h1>Division of Social and Economic Sciences (SBE/SES)</h1>")),
            "Division of Social and Economic Sciences (SBE/SES)",
        )
        # Still not a substring test: the longer name does not confirm the shorter.
        self.assertIsNone(find_label("Office of Science", page_fragments("<h1>Office of Science and Technology Policy (OSTP/EOP)</h1>")))

    def test_a_separator_splits_a_label_from_its_tagline(self) -> None:
        self.assertEqual(find_label("Office of Science", page_fragments("<li>Office of Science — Advancing discovery</li>")),
                         "Office of Science — Advancing discovery")

    def test_names_that_could_never_be_evidence_are_named_as_such(self) -> None:
        for name, reason in (
            ("Individual Senator Offices (100)", "curated_count_label"),
            ("U.S. Embassies & Consulates (180+)", "curated_count_label"),
            # "VISN 1 — New England" was asserted here as a count label until
            # 2026-09-18 and is not one: "1" is the network's number, not a
            # count of networks, and department.va.gov labels "VISN 1" on its
            # own page. Calling it uncheckable was a claim that the NAME could
            # never be evidence, which is a stronger and different thing from
            # "the page does not carry the whole curated name" -- and only the
            # second is true. It is now fetched, and whatever the page says is
            # what gets recorded. See CountLabelFloorTests below.
            ("Regional Director — 10 Regions", "curated_count_label"),
            ("Energy", "name_too_generic"),
            ("Defense", "name_too_generic"),
            ("", "empty_name"),
        ):
            with self.subTest(name=name):
                self.assertEqual(uncheckable_reason(name), reason)
        for ok in ("Office of Science", "Department of Energy (DOE)", "National Nuclear Security Administration", "U.S. Mint"):
            with self.subTest(name=ok):
                self.assertIsNone(uncheckable_reason(ok))


class CandidatePageTests(unittest.TestCase):
    def test_pages_come_from_the_node_or_a_measured_number_of_ancestors(self) -> None:
        _, parent_map = index_tree(json.loads(json.dumps(BASE)))
        sites = {"exec-dept-doe": ["https://www.energy.gov/about-us"]}
        self.assertEqual(candidate_urls("exec-dept-doe", parent_map, sites), (["https://www.energy.gov/about-us"], "exec-dept-doe", 0))
        self.assertEqual(candidate_urls("doe-science", parent_map, sites), (["https://www.energy.gov/about-us"], "exec-dept-doe", 1))
        self.assertEqual(candidate_urls("doe-science-director", parent_map, sites)[2], 2)
        self.assertEqual(candidate_urls("legislative-branch", parent_map, sites), ([], None, 2))

    def test_a_name_many_agencies_share_is_scoped_by_ancestry_not_by_the_matcher(self) -> None:
        """The guard against confirming the wrong agency's office is ancestry.

        Found by sweeping every curated name over the pages the first live run
        fetched: NASA's real organization page labels "Office of the Inspector
        General", and the House's OIG is curated under exactly that name. The
        matcher cannot tell them apart -- both are the same string, and it is
        a true label on that page -- so nothing about find_label will ever
        prevent it. What prevents it is that candidate_urls walks only the
        node's OWN ancestors, so nasa.gov is never offered to a House office.
        If that ever changes, this test fails and a false VERIFIED with a live
        nasa.gov URL ships on a legislative-branch node.
        """
        tree = json.loads(json.dumps(BASE))
        tree["children"][0]["children"].append(
            {"id": "leg-house-ig", "name": "Office of the Inspector General", "type": "Office", "children": []}
        )
        _, parent_map = index_tree(tree)
        sites = {
            "exec-dept-doe": ["https://www.energy.gov/leadership-organization"],
            "legislative-branch": ["https://www.house.gov/"],
        }

        # The page really does label the name: the matcher offers no defence.
        nasa_page = "<h1>Organization</h1><ul><li>Office of the Inspector General</li></ul>"
        self.assertEqual(
            find_label("Office of the Inspector General", page_fragments(nasa_page)),
            "Office of the Inspector General",
        )

        # The defence is that NASA's page is never a candidate for this node.
        urls, site_from, _ = candidate_urls("leg-house-ig", parent_map, sites)
        self.assertEqual(urls, ["https://www.house.gov/"])
        self.assertEqual(site_from, "legislative-branch")
        for url in urls:
            self.assertNotIn("nasa.gov", url)

        # Other direction: a node inside NASA's subtree may use NASA's page.
        tree["children"][1]["children"].append(
            {"id": "exec-ind-nasa", "name": "NASA", "type": "Agency", "children": [
                {"id": "exec-ind-nasa-ig", "name": "Office of the Inspector General", "type": "Office", "children": []},
            ]}
        )
        _, parent_map = index_tree(tree)
        sites["exec-ind-nasa"] = ["https://www.nasa.gov/organization/"]
        urls, site_from, distance = candidate_urls("exec-ind-nasa-ig", parent_map, sites)
        self.assertEqual(urls, ["https://www.nasa.gov/organization/"])
        self.assertEqual((site_from, distance), ("exec-ind-nasa", 1))

    def test_candidate_file_keeps_only_urls_and_ignores_its_note(self) -> None:
        path = TEST_TMP_ROOT / f"sites-{uuid.uuid4().hex}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"_note": "x", "a": "https://a.gov/", "b": ["https://b.gov/", 5, "nope"], "c": "not a url"}), encoding="utf-8")
        try:
            self.assertEqual(load_official_sites(path), {"a": ["https://a.gov/"], "b": ["https://b.gov/"]})
        finally:
            path.unlink()

    def test_every_seeded_candidate_url_is_an_official_https_host(self) -> None:
        from data_pipeline.processors.normalize_nodes import classify_source_url
        from data_pipeline.verification.evidence import DEFAULT_SITES_PATH

        sites = load_official_sites(DEFAULT_SITES_PATH)
        self.assertGreater(len(sites), 50)
        for node_id, urls in sites.items():
            for url in urls:
                with self.subTest(node=node_id, url=url):
                    self.assertTrue(url.startswith("https://"), url)
                    self.assertEqual(classify_source_url(url), "official_site", url)


class VerifyNodeTests(unittest.TestCase):
    def _fetch(self, pages):
        def fetch(url):
            if url not in pages:
                raise OSError("connect_rejected")
            return pages[url]
        return fetch

    def test_each_outcome_records_what_was_actually_checked(self) -> None:
        node = {"id": "exec-dept-doe", "name": "Department of Energy (DOE)"}
        url = "https://www.energy.gov/about-us"
        fetch = self._fetch({url: DOE_PAGE})

        confirmed = verify_node(node, [url], fetch=fetch, now="2026-09-03T12:00:00+00:00", site_from="exec-dept-doe", is_own_page=True)
        self.assertEqual(confirmed["status"], CONFIRMED)
        self.assertEqual(confirmed["method"], METHOD_OWN_PAGE)
        self.assertEqual(confirmed["sources"][0]["url"], url)
        # The receipt is text as it appears on the page, so a human can search for it.
        self.assertIn(confirmed["sources"][0]["matchedText"], DOE_PAGE)

        # Its own page was read and did not name it: a real negative.
        own_miss = verify_node({"id": "doe-nnsa", "name": "National Nuclear Security Administration"}, [url], fetch=fetch, is_own_page=True)
        self.assertEqual(own_miss["status"], NOT_FOUND)

        # A parent's page is not obliged to list it, so its silence says nothing.
        parent_miss = verify_node({"id": "doe-nnsa", "name": "National Nuclear Security Administration"}, [url], fetch=fetch, is_own_page=False)
        self.assertEqual(parent_miss["status"], INCONCLUSIVE)

        # Confirmed from a parent's page is a different claim from its own page.
        via_parent = verify_node({"id": "doe-science", "name": "Office of Science"}, [url], fetch=fetch, is_own_page=False)
        self.assertEqual((via_parent["status"], via_parent["method"]), (CONFIRMED, METHOD_PARENT_PAGE))

        failed = verify_node(node, ["https://www.energy.gov/nope"], fetch=fetch, is_own_page=True)
        self.assertEqual(failed["status"], FETCH_FAILED)
        self.assertIn("OSError", failed["failures"][0]["reason"])

        wiki = verify_node(node, ["https://en.wikipedia.org/wiki/DOE"], fetch=fetch, is_own_page=True)
        self.assertEqual(wiki["status"], FETCH_FAILED)
        self.assertEqual(wiki["failures"][0]["reason"], "not_an_official_host")

        blank = verify_node(node, ["https://www.energy.gov/js"], fetch=self._fetch({"https://www.energy.gov/js": "<html><body><div id='root'></div></body></html>"}), is_own_page=True)
        self.assertEqual(blank["status"], FETCH_FAILED, "a 200 with no readable body was never read")
        self.assertEqual(blank["failures"][0]["reason"], "no_readable_text")

        uncheckable = verify_node({"id": "doe-labs", "name": "National Laboratories (17)"}, [url], fetch=fetch, is_own_page=True)
        self.assertEqual(uncheckable["status"], NOT_CHECKABLE)
        self.assertEqual(uncheckable["reason"], "curated_count_label")
        self.assertNotIn("sources", uncheckable)

    def test_two_official_pages_are_two_sources(self) -> None:
        body = "<h1>Department of Energy</h1><p>" + "text " * 100 + "</p>"
        pages = {"https://a.energy.gov/": body, "https://b.energy.gov/": body}
        record = verify_node({"id": "x", "name": "Department of Energy"}, list(pages), fetch=self._fetch(pages), is_own_page=True)
        self.assertEqual([s["url"] for s in record["sources"]], list(pages))
        self.assertEqual(record["pagesRead"], 2)


class NotFoundMeansNotOnThePageTests(unittest.TestCase):
    """"Its official page did not name it" is a positive claim, and the first
    live run published it about the CIA — whose About page does say "Central
    Intelligence Agency", in a sentence. What the check actually tested was
    whether the name appears as a LABEL. A page that names the unit in prose
    is evidence about this matcher, not about the unit."""

    def _page(self, body):
        return body + "<p>" + ("filler " * 90) + "</p>"

    def _fetch(self, html):
        return lambda url: html

    def test_named_in_prose_is_inconclusive_not_a_failed_check(self) -> None:
        html = self._page("<h1>About Us</h1><p>The Central Intelligence Agency collects foreign intelligence.</p>")
        record = verify_node({"id": "cia", "name": "Central Intelligence Agency (CIA)"}, ["https://www.cia.gov/about/"],
                             fetch=self._fetch(html), is_own_page=True)
        self.assertEqual(record["status"], INCONCLUSIVE)
        self.assertEqual(record["reason"], REASON_NAMED_NOT_LABELLED)
        self.assertNotIn("sources", record)

    def test_a_name_nowhere_on_the_page_is_still_a_real_negative(self) -> None:
        """epa.gov/aboutepa calls itself "US EPA" and never spells it out."""
        html = self._page("<h1>About US EPA</h1><p>US EPA protects human health and the environment.</p>")
        record = verify_node({"id": "epa", "name": "Environmental Protection Agency (EPA)"}, ["https://www.epa.gov/aboutepa"],
                             fetch=self._fetch(html), is_own_page=True)
        self.assertEqual(record["status"], NOT_FOUND)
        self.assertNotIn("reason", record)

    def test_an_ancestor_page_says_which_kind_of_inconclusive_it_is(self) -> None:
        html = self._page("<h1>Department of Energy</h1>")
        record = verify_node({"id": "x", "name": "Office of Grid Deployment"}, ["https://www.energy.gov/about-us"],
                             fetch=self._fetch(html), is_own_page=False)
        self.assertEqual((record["status"], record["reason"]), (INCONCLUSIVE, REASON_ANCESTOR_PAGE))

    def test_the_loose_test_can_only_withhold_a_claim_never_make_one(self) -> None:
        """It joins fragments, so it matches across elements on purpose. That
        is safe only because nothing positive is ever built on it."""
        self.assertTrue(name_appears_unlabelled("Office of Science", ["Office of", "Science"]))
        self.assertIsNone(find_label("Office of Science", ["Office of", "Science"]))
        # And a page that labels the unit still confirms, unaffected.
        html = self._page("<h1>Office of Science</h1>")
        record = verify_node({"id": "x", "name": "Office of Science"}, ["https://www.energy.gov/science"],
                             fetch=self._fetch(html), is_own_page=True)
        self.assertEqual(record["status"], CONFIRMED)


TREASURY_URL = "https://fiscaldata.treasury.gov/datasets/monthly-treasury-statement/outlays-of-the-u-s-government"


class ApplyEvidenceTests(unittest.TestCase):
    def _tree(self):
        return json.loads(json.dumps(BASE))

    def _confirmed(self, url="https://www.energy.gov/about-us", at="2026-09-03T12:00:00+00:00", method=METHOD_OWN_PAGE,
                   text="About the U.S. Department of Energy"):
        return {"status": CONFIRMED, "checkedAt": at, "method": method, "siteFrom": "exec-dept-doe",
                "sources": [{"url": url, "matchedText": text}]}

    def test_confirmed_evidence_becomes_a_source_a_date_and_a_named_method(self) -> None:
        tree = self._tree()
        stats = apply_evidence_to_tree(tree, {"exec-dept-doe": self._confirmed()})
        node_map, _ = index_tree(tree)
        doe = node_map["exec-dept-doe"]
        self.assertEqual(stats[CONFIRMED], 1)
        self.assertEqual(stats["own_page_confirmations"], 1)
        self.assertEqual(doe["sourceUrls"], ["https://www.energy.gov/about-us"])
        self.assertEqual(doe["lastVerified"], "2026-09-03T12:00:00+00:00")
        self.assertEqual(doe["verificationMethod"], METHOD_OWN_PAGE)
        self.assertTrue(doe["existsProven"])
        self.assertEqual(doe["name"], "Department of Energy (DOE)")
        self.assertEqual(doe["type"], "Cabinet Department")
        self.assertNotIn("lastVerified", node_map["doe-science"])

    def test_a_parent_page_confirmation_says_so(self) -> None:
        tree = self._tree()
        stats = apply_evidence_to_tree(tree, {"doe-science": self._confirmed(method=METHOD_PARENT_PAGE, text="Office of Science")})
        node_map, _ = index_tree(tree)
        self.assertEqual(node_map["doe-science"]["verificationMethod"], METHOD_PARENT_PAGE)
        self.assertEqual(stats["parent_page_confirmations"], 1)
        self.assertEqual(stats["own_page_confirmations"], 0)

    def test_only_a_miss_on_its_own_page_is_published_as_a_failed_check(self) -> None:
        # FETCH_FAILED is tested on its own below: since 2026-09-20 it stamps
        # verificationUnread (why the page went unread) and nothing else.
        for status, expect_stamp in ((NOT_FOUND, True), (INCONCLUSIVE, False), (NOT_CHECKABLE, False)):
            with self.subTest(status=status):
                tree = self._tree()
                untouched = index_tree(self._tree())[0]["doe-nnsa"]
                stats = apply_evidence_to_tree(tree, {"doe-nnsa": {"status": status, "checkedAt": "2026-09-03T12:00:00+00:00", "siteFrom": "exec-dept-doe",
                                                                   "failures": [{"url": "https://www.energy.gov/x", "reason": "name_not_labelled_on_page"}]}})
                node = index_tree(tree)[0]["doe-nnsa"]
                self.assertEqual(stats[status], 1)
                if expect_stamp:
                    self.assertEqual(node["lastVerified"], "2026-09-03T12:00:00+00:00")
                    self.assertEqual(node["verificationFailure"], NOT_FOUND)
                    self.assertFalse(node.get("sourceUrls"))
                else:
                    self.assertEqual(node, untouched, f"{status} must change nothing at all")

    def test_a_fetch_failure_says_why_the_page_went_unread_and_nothing_more(self) -> None:
        """"Not yet verified" read, on ~1,000 nodes, as though nobody had
        tried. A fetch_failed record is a fact about the host or the page and
        is published as exactly that: which host, why, when -- and no
        lastVerified, no failed check, no source, because nothing was learned
        about the unit."""
        from data_pipeline.verification.evidence import (
            UNREAD_HOST_REFUSES, UNREAD_ROBOTS_UNREACHABLE, UNREAD_PAGE_NOT_FOUND,
            UNREAD_BELOW_FLOOR, UNREAD_SITE_FAILING, UNREAD_NETWORK, UNREAD_OTHER, unread_kind,
        )
        cases = (
            ("PermissionError: robots.txt disallows this path (www.gao.gov/robots.txt could not be read (403) on each of 3 attempts; refused by policy, no rule was seen)", UNREAD_HOST_REFUSES),
            ("HTTPError: HTTP Error 403: Forbidden", UNREAD_HOST_REFUSES),
            ("HTTPError: HTTP Error 401: Unauthorized", UNREAD_HOST_REFUSES),
            ("PermissionError: robots.txt disallows this path (www.fsa.usda.gov/robots.txt could not be reached (TimeoutError); refused: an undefined robots.txt is a complete disallow)", UNREAD_ROBOTS_UNREACHABLE),
            ("HTTPError: HTTP Error 404: Not Found", UNREAD_PAGE_NOT_FOUND),
            ("no_readable_text", UNREAD_BELOW_FLOOR),
            ("PermissionError: robots.txt disallows this path (www.occ.gov/robots.txt could not be fetched (HTTP 302); refused while the site is failing, no rule was seen)", UNREAD_SITE_FAILING),
            ("HTTPError: HTTP Error 503: Service Unavailable", UNREAD_SITE_FAILING),
            ("URLError: <urlopen error [Errno -2] Name or service not known>", UNREAD_NETWORK),
            ("RemoteDisconnected: Remote end closed connection without response", UNREAD_NETWORK),
            ("something this test has never seen", UNREAD_OTHER),
        )
        from data_pipeline.verification.evidence import UNREAD_SANDBOX, UNREAD_KINDS
        self.assertEqual(unread_kind("OSError: Tunnel connection failed: 403 Forbidden"), UNREAD_SANDBOX)
        self.assertNotIn(UNREAD_SANDBOX, UNREAD_KINDS, "a sandbox refusal is never publishable")
        sandbox_tree = self._tree(); untouched = index_tree(self._tree())[0]["doe-nnsa"]
        sb = apply_evidence_to_tree(sandbox_tree, {"doe-nnsa": {"status": FETCH_FAILED, "checkedAt": "2026-09-03T12:00:00+00:00", "siteFrom": "doe-nnsa",
                                                               "failures": [{"url": "https://www.energy.gov/nnsa", "reason": "OSError: Tunnel connection failed: 403 Forbidden"}]}})
        self.assertEqual(sb["unread_sandbox_skipped"], 1)
        self.assertEqual(index_tree(sandbox_tree)[0]["doe-nnsa"], untouched, "a proxy refusal must put nothing on the site")
        for reason, expected in cases:
            with self.subTest(reason=reason[:40]):
                self.assertEqual(unread_kind(reason), expected)
        tree = self._tree()
        stats = apply_evidence_to_tree(tree, {"doe-nnsa": {
            "status": FETCH_FAILED, "checkedAt": "2026-09-03T12:00:00+00:00", "siteFrom": "doe-nnsa",
            "failures": [{"url": "https://www.energy.gov/nnsa", "reason": cases[0][0]},
                         {"url": "https://www.energy.gov/nnsa/about", "reason": cases[0][0]}]}})
        node = index_tree(tree)[0]["doe-nnsa"]
        self.assertEqual(stats[FETCH_FAILED], 1)
        self.assertEqual(stats["unread_stamped"], 1)
        unread = node["verificationUnread"]
        self.assertEqual(unread["kind"], UNREAD_HOST_REFUSES)
        self.assertEqual(unread["url"], "https://www.energy.gov/nnsa")
        self.assertEqual(unread["host"], "www.energy.gov")
        self.assertEqual(unread["checkedAt"], "2026-09-03T12:00:00+00:00")
        self.assertEqual(unread["attempts"], 2)
        self.assertIn("could not be read (403)", unread["detail"])
        for field in ("lastVerified", "verificationFailure", "verificationMethod", "sourceUrls"):
            self.assertFalse(node.get(field), f"{field} must not be set by a fetch failure")

    def test_an_unread_stamp_is_withdrawn_when_the_page_is_later_read(self) -> None:
        tree = self._tree()
        apply_evidence_to_tree(tree, {"doe-nnsa": {"status": FETCH_FAILED, "checkedAt": "2026-09-03T12:00:00+00:00", "siteFrom": "doe-nnsa",
                                                   "failures": [{"url": "https://www.energy.gov/nnsa", "reason": "HTTPError: HTTP Error 404: Not Found"}]}})
        self.assertEqual(index_tree(tree)[0]["doe-nnsa"]["verificationUnread"]["kind"], "page_not_found")
        apply_evidence_to_tree(tree, {})  # the record is gone: the next build withdraws what it owned
        self.assertNotIn("verificationUnread", index_tree(tree)[0]["doe-nnsa"], "an owned field must be cleared on the next build")

    def test_a_fetch_failure_without_a_url_stamps_nothing(self) -> None:
        tree = self._tree(); untouched = index_tree(self._tree())[0]["doe-nnsa"]
        apply_evidence_to_tree(tree, {"doe-nnsa": {"status": FETCH_FAILED, "checkedAt": "2026-09-03T12:00:00+00:00", "siteFrom": "doe-nnsa", "failures": []}})
        self.assertEqual(index_tree(tree)[0]["doe-nnsa"], untouched)

    def test_a_listed_placement_publishes_the_parent_page_existence_it_is(self) -> None:
        """Same page, same label, same fact: a node whose own host is walled
        but whose parent's page lists it by name gets the parent-page method
        from the placement block, and the unread fact yields to it. A node
        confirmed on its own page keeps that; a post never gets one."""
        listed = {"status": "listed", "parentId": "exec-dept-doe", "url": "https://www.energy.gov/about-us",
                  "matchedText": "National Nuclear Security Administration", "matchedIn": "content", "checkedAt": "2026-09-03T12:00:00+00:00"}
        tree = self._tree()
        stats = apply_evidence_to_tree(tree, {"doe-nnsa": {
            "status": FETCH_FAILED, "checkedAt": "2026-09-03T12:00:00+00:00", "siteFrom": "doe-nnsa",
            "failures": [{"url": "https://www.energy.gov/nnsa", "reason": "HTTPError: HTTP Error 403: Forbidden"}],
            "placement": listed}})
        node = index_tree(tree)[0]["doe-nnsa"]
        self.assertEqual(stats["existence_from_placement"], 1)
        self.assertEqual(node["verificationMethod"], METHOD_PARENT_PAGE)
        self.assertEqual(node["sourceUrls"], ["https://www.energy.gov/about-us"])
        self.assertNotIn("verificationMatchedText", node, "an organisation's plain match quotes no label; only a folded committee match does")
        self.assertEqual(node["lastVerified"], "2026-09-03T12:00:00+00:00")
        self.assertTrue(node["placementVerified"])
        self.assertNotIn("verificationUnread", node, "the unread fact yields to the page that was read")
        # A confirmed own page is the stronger claim and stays.
        tree2 = self._tree()
        own = self._confirmed(text="National Nuclear Security Administration"); own["placement"] = listed
        apply_evidence_to_tree(tree2, {"doe-nnsa": own})
        self.assertEqual(index_tree(tree2)[0]["doe-nnsa"]["verificationMethod"], METHOD_OWN_PAGE)
        # A checked negative on the unit's OWN page is the stronger fact and is
        # never overwritten by the parent's listing: the failed check stays.
        tree4 = self._tree()
        s4 = apply_evidence_to_tree(tree4, {"doe-nnsa": {"status": NOT_FOUND, "checkedAt": "2026-09-03T12:00:00+00:00", "siteFrom": "doe-nnsa",
            "failures": [{"url": "https://www.energy.gov/nnsa", "reason": "name_not_labelled_on_page"}], "placement": listed}})
        n4 = index_tree(tree4)[0]["doe-nnsa"]
        self.assertEqual(n4["verificationFailure"], NOT_FOUND); self.assertNotIn("verificationMethod", n4); self.assertTrue(n4["placementVerified"])
        self.assertEqual(s4.get("existence_from_placement", 0), 0)
        # A post never acquires a placement, so never this either.
        tree3 = self._tree(); index_tree(tree3)[0]["doe-nnsa"]["type"] = "Position"
        s3 = apply_evidence_to_tree(tree3, {"doe-nnsa": {"status": FETCH_FAILED, "checkedAt": "2026-09-03T12:00:00+00:00", "siteFrom": "doe-nnsa",
            "failures": [{"url": "https://www.energy.gov/nnsa", "reason": "HTTPError: HTTP Error 403: Forbidden"}], "placement": listed}})
        self.assertNotIn("verificationMethod", index_tree(tree3)[0]["doe-nnsa"]); self.assertEqual(s3.get("existence_from_placement", 0), 0)

    def test_a_confirmation_is_withdrawn_when_the_evidence_is(self) -> None:
        """The published graph is re-fed as a payload on every build, so
        without an explicit withdrawal a claim outlives its evidence forever."""
        tree = self._tree()
        apply_evidence_to_tree(tree, {"exec-dept-doe": self._confirmed()})
        node_map, _ = index_tree(tree)
        self.assertEqual(node_map["exec-dept-doe"]["sourceUrls"], ["https://www.energy.gov/about-us"])

        stats = apply_evidence_to_tree(tree, {})  # the record is gone
        doe = index_tree(tree)[0]["exec-dept-doe"]
        self.assertEqual(stats["stale_claims_cleared"], 1)
        self.assertFalse(doe.get("sourceUrls"))
        self.assertNotIn("verificationMethod", doe)
        self.assertFalse(doe.get("lastVerified"))
        self.assertFalse(doe.get("existsProven"))

    def test_a_later_not_found_retracts_an_earlier_confirmation(self) -> None:
        tree = self._tree()
        apply_evidence_to_tree(tree, {"exec-dept-doe": self._confirmed()})
        apply_evidence_to_tree(tree, {"exec-dept-doe": {"status": NOT_FOUND, "checkedAt": "2026-11-01T00:00:00+00:00", "siteFrom": "exec-dept-doe",
                                                        "failures": [{"url": "https://www.energy.gov/x", "reason": "name_not_labelled_on_page"}]}})
        doe = index_tree(tree)[0]["exec-dept-doe"]
        self.assertFalse(doe.get("sourceUrls"), "the withdrawn URL must not survive")
        self.assertEqual(doe["verificationFailure"], NOT_FOUND)
        self.assertEqual(doe["lastVerified"], "2026-11-01T00:00:00+00:00")

    def test_a_treasury_source_survives_and_suppresses_the_failure_stamp(self) -> None:
        tree = self._tree()
        node_map, _ = index_tree(tree)
        node_map["doe-nnsa"]["sourceUrls"] = ["https://api.fiscaldata.treasury.gov/x"]
        apply_evidence_to_tree(tree, {"doe-nnsa": {"status": NOT_FOUND, "checkedAt": "2026-09-03T12:00:00+00:00"}})
        nnsa = index_tree(tree)[0]["doe-nnsa"]
        self.assertEqual(nnsa["sourceUrls"], ["https://api.fiscaldata.treasury.gov/x"])
        self.assertNotIn("verificationFailure", nnsa)

    def test_a_measured_cost_keeps_its_treasury_url_across_rebuilds(self) -> None:
        """The sweep that withdraws a stale claim must not withdraw another
        stage's source. It only trips on a node that already carries a
        verificationMethod, so the loss appeared one build after a
        confirmation, not on the build that made it."""
        tree = self._tree()
        node_map, _ = index_tree(tree)
        node_map["exec-dept-doe"]["sourceUrls"] = [TREASURY_URL]
        node_map["exec-dept-doe"]["sourceTypes"] = ["treasury_outlays"]

        apply_evidence_to_tree(tree, {"exec-dept-doe": self._confirmed()})
        doe = index_tree(tree)[0]["exec-dept-doe"]
        self.assertEqual(sorted(doe["sourceUrls"]), sorted([TREASURY_URL, "https://www.energy.gov/about-us"]))

        # The rebuild: the same evidence, applied to the graph it produced.
        apply_evidence_to_tree(tree, {"exec-dept-doe": self._confirmed()})
        doe = index_tree(tree)[0]["exec-dept-doe"]
        self.assertIn(TREASURY_URL, doe["sourceUrls"], "the measured cost lost its source")
        self.assertIn("https://www.energy.gov/about-us", doe["sourceUrls"])
        self.assertEqual(doe["sourceCount"], 2)

    def test_a_withdrawal_takes_back_the_page_and_leaves_the_treasury_url(self) -> None:
        tree = self._tree()
        node_map, _ = index_tree(tree)
        node_map["exec-dept-doe"]["sourceUrls"] = [TREASURY_URL]
        node_map["exec-dept-doe"]["sourceTypes"] = ["treasury_outlays"]
        apply_evidence_to_tree(tree, {"exec-dept-doe": self._confirmed()})

        apply_evidence_to_tree(tree, {})  # the record is gone
        doe = index_tree(tree)[0]["exec-dept-doe"]
        self.assertEqual(doe["sourceUrls"], [TREASURY_URL])
        self.assertNotIn("verificationMethod", doe)

    def test_unknown_ids_statuses_and_unofficial_urls_touch_nothing(self) -> None:
        tree = self._tree()
        before = json.dumps(tree, sort_keys=True)
        stats = apply_evidence_to_tree(tree, {
            "ghost": self._confirmed(),
            "doe-science": {"status": "guessed"},
            "doe-nnsa": self._confirmed(url="https://en.wikipedia.org/wiki/NNSA"),
        })
        self.assertEqual(stats["unknown_node"], 1)
        self.assertEqual(stats["unknown_status"], 2)
        self.assertEqual(json.dumps(tree, sort_keys=True), before)


class _Response:
    """Just enough of an HTTP response for urlopen's context-manager use."""

    def __init__(self, status: int, body: str) -> None:
        self.status = status
        self._body = (body or "").encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _fake_urlopen(status, body):
    """Stand in for the network at the seam the real code uses."""

    def opener(request, *args, **kwargs):
        if body is None:
            raise HTTPError(request.full_url, status, "err", {}, None)
        return _Response(status, body)

    return opener


class RobotsTests(unittest.TestCase):
    def test_disabling_the_check_bypasses_it_entirely_and_fetches_nothing(self) -> None:
        """`--ignore-robots` exists for a site owner's explicit agreement. It
        must not merely ignore the answer -- it must not ask, since the
        request itself is traffic the owner did not invite."""
        disabled = RobotsPolicy(user_agent="x", enabled=False)
        def boom(*args, **kwargs):
            raise AssertionError("a disabled policy fetched robots.txt")
        with mock.patch.object(urllib.request, "urlopen", boom):
            allowed, why = disabled.allows("https://www.energy.gov/private")
        self.assertTrue(allowed)
        self.assertIn("disabled", why)

    def test_every_status_class_is_decided_and_described_by_what_happened(self) -> None:
        """One table, because each row was wrong at some point.

        The seam is the HTTP fetch rather than the parser object: the bug
        that cost 260 fetches was that the REQUEST carried no User-Agent,
        which no test mocking `_parser` could ever have seen.
        """
        policy = RobotsPolicy(user_agent="bureaucracy-data-pipeline/1.0")
        url = "https://www.state.gov/about/"
        cases = [
            # status, body,                              allowed, must say,            must NOT say
            (200, "User-agent: *\nDisallow: /about/\n",  False, "disallows /about/", "could not be"),
            (200, "User-agent: *\nDisallow: /\n",        False, "disallows /about/", "could not be"),
            (200, "User-agent: *\nAllow: /\n",           True,  "allowed by robots", "disallows"),
            (200, "",                                     True,  "allowed by robots", "disallows"),
            # Served nothing and would not say why: refused, but no rule quoted.
            (401, None,                                   False, "could not be read", "disallows"),
            (403, None,                                   False, "could not be read", "disallows"),
            # Nothing published: not a prohibition.
            (404, None,                                   True,  "no readable robots", "disallows"),
            (410, None,                                   True,  "no readable robots", "disallows"),
            # The site is failing. Refused -- but the old code said
            # "robots.txt disallows /about/", asserting a rule it never read.
            (500, None,                                   False, "could not be fetched", "disallows"),
            (503, None,                                   False, "could not be fetched", "disallows"),
        ]
        for status, body, expect_allowed, must_say, must_not_say in cases:
            with self.subTest(status=status, body=body):
                policy._files.clear()
                with mock.patch.object(urllib.request, "urlopen", _fake_urlopen(status, body)):
                    allowed, why = policy.allows(url)
                self.assertEqual(allowed, expect_allowed, why)
                self.assertIn(must_say, why)
                self.assertNotIn(must_not_say, why)
                if status >= 500:
                    self.assertIn(str(status), why, "a 5xx refusal names the status it saw")

    def test_the_project_user_agent_is_sent_when_asking_for_robots(self) -> None:
        """The bug itself, pinned. `RobotFileParser.read()` sends no headers,
        so robots.txt went out as Python-urllib while every page went out as
        this project. 19 federal hosts serve their rules to the second and
        refuse the first, and the verifier recorded "refused by policy"
        about sites that would have handed the rules over."""
        seen = {}

        def capture(request, *args, **kwargs):
            seen["ua"] = request.get_header("User-agent")
            seen["url"] = request.full_url
            return _Response(200, "User-agent: *\nAllow: /\n")

        policy = RobotsPolicy(user_agent="bureaucracy-data-pipeline/1.0 (+https://example.gov)")
        with mock.patch.object(urllib.request, "urlopen", capture):
            policy.allows("https://www.nih.gov/about")
        self.assertEqual(seen["ua"], "bureaucracy-data-pipeline/1.0 (+https://example.gov)")
        self.assertEqual(seen["url"], "https://www.nih.gov/robots.txt")
        self.assertNotIn("Python-urllib", str(seen["ua"]))

    def test_a_network_failure_is_a_complete_disallow_and_one_fetch_is_cached(self) -> None:
        """RFC 9309 2.3.1.4: unreachable "due to server or network errors"
        means undefined, and undefined MUST be read as complete disallow.

        This module used to allow the fetch here, reasoning that a robots.txt
        nobody could reach is not a prohibition. It was the one place the
        project was laxer than the standard it cited, and the standard was
        only quotable once the proxy allowlist reached rfc-editor.org.
        """
        policy = RobotsPolicy(user_agent="x")
        calls = []

        def boom(request, *args, **kwargs):
            calls.append(request.full_url)
            raise URLError("connect_rejected")

        with mock.patch.object(urllib.request, "urlopen", boom):
            allowed, why = policy.allows("https://www.energy.gov/a")
            self.assertFalse(allowed)
            self.assertIn("could not be reached", why)
            self.assertIn("complete disallow", why)
            self.assertNotIn("disallows", why, "no rule was read, so none may be quoted")
            self.assertFalse(policy.allows("https://www.energy.gov/b")[0])
            self.assertEqual(policy.crawl_delay("https://www.energy.gov/a"), 0.0)
        self.assertEqual(len(calls), 1, "robots.txt is fetched once per origin")

    def test_the_crawl_delay_is_read_only_from_a_file_that_was_read(self) -> None:
        policy = RobotsPolicy(user_agent="x")
        with mock.patch.object(urllib.request, "urlopen",
                               _fake_urlopen(200, "User-agent: *\nCrawl-delay: 7\n")):
            self.assertEqual(policy.crawl_delay("https://www.energy.gov/a"), 7.0)
        policy._files.clear()
        with mock.patch.object(urllib.request, "urlopen", _fake_urlopen(403, None)):
            self.assertEqual(policy.crawl_delay("https://www.energy.gov/a"), 0.0)


def _sequenced_urlopen(sequence, calls):
    """The network answering differently on each knock: (status, body) in
    order, the last one repeating. `body is None` raises that status."""

    def opener(request, *args, **kwargs):
        status, body = sequence[min(len(calls), len(sequence) - 1)]
        calls.append(request.full_url)
        if body is None:
            raise HTTPError(request.full_url, status, "err", {}, None)
        return _Response(status, body)

    return opener


class RobotsRetryTests(unittest.TestCase):
    """www.justice.gov answers robots.txt 401 about two times in three and a
    real 2,651-byte file the third (docs/NETWORK_ACCESS.md section 7). One
    knock recorded 67 nodes as refused by a rule the department never
    published; asking again reads the file and obeys it. Pinned both ways:
    a refusal that clears yields the rules, a refusal that never clears is
    refused after exactly the bounded attempts and says how many, and the
    cases that must NOT be retried are not."""

    def _policy(self, retries=2):
        slept = []
        return RobotsPolicy(user_agent="x", retries=retries, backoff=2.0, sleep=slept.append), slept

    def test_a_refusal_that_clears_on_retry_yields_the_rules_that_were_read(self) -> None:
        policy, slept = self._policy()
        calls = []
        seq = [(401, None), (401, None), (200, "User-agent: *\nDisallow: /private/\n")]
        with mock.patch.object(urllib.request, "urlopen", _sequenced_urlopen(seq, calls)):
            allowed, why = policy.allows("https://www.justice.gov/about")
            self.assertTrue(allowed)
            self.assertIn("read on attempt 3", why, "a third-try success must not read as a first-try one")
            blocked, why2 = policy.allows("https://www.justice.gov/private/x")
            self.assertFalse(blocked)
            self.assertIn("disallows /private/x", why2, "the rules that were finally read are obeyed")
        self.assertEqual(len(calls), 3)
        self.assertEqual(slept, [2.0, 4.0], "backed off, and the file is fetched once per origin")

    def test_a_refusal_that_never_clears_is_refused_after_exactly_the_bounded_attempts(self) -> None:
        policy, slept = self._policy(retries=2)
        calls = []
        with mock.patch.object(urllib.request, "urlopen", _sequenced_urlopen([(403, None)], calls)):
            allowed, why = policy.allows("https://www.state.gov/about/")
        self.assertFalse(allowed)
        self.assertIn("could not be read (403) on each of 3 attempts", why)
        self.assertIn("refused by policy", why)
        self.assertNotIn("disallows", why, "no rule was read on any attempt, so none may be quoted")
        self.assertEqual(len(calls), 3)
        self.assertEqual(slept, [2.0, 4.0])

    def test_a_server_error_is_retried_and_a_recovered_file_is_obeyed(self) -> None:
        policy, slept = self._policy()
        calls = []
        seq = [(503, None), (200, "User-agent: *\nDisallow: /\n")]
        with mock.patch.object(urllib.request, "urlopen", _sequenced_urlopen(seq, calls)):
            allowed, why = policy.allows("https://www.energy.gov/a")
        self.assertFalse(allowed)
        self.assertIn("disallows /a", why)
        self.assertIn("read on attempt 2", why)
        self.assertEqual(len(calls), 2)
        self.assertEqual(slept, [2.0])

    def test_nothing_published_is_an_answer_and_is_not_retried(self) -> None:
        policy, slept = self._policy()
        calls = []
        with mock.patch.object(urllib.request, "urlopen", _sequenced_urlopen([(404, None)], calls)):
            allowed, why = policy.allows("https://www.energy.gov/a")
        self.assertTrue(allowed)
        self.assertIn("no readable robots", why)
        self.assertEqual(len(calls), 1, "a 404 is an answer; asking again would be pestering")
        self.assertEqual(slept, [])

    def test_a_network_error_is_not_retried(self) -> None:
        policy, slept = self._policy()
        calls = []

        def boom(request, *args, **kwargs):
            calls.append(request.full_url)
            raise URLError("connect_rejected")

        with mock.patch.object(urllib.request, "urlopen", boom):
            allowed, why = policy.allows("https://www.energy.gov/a")
        self.assertFalse(allowed)
        self.assertIn("complete disallow", why)
        self.assertEqual(len(calls), 1, "DNS and TLS do not heal in seconds; each attempt costs a timeout")
        self.assertEqual(slept, [])

    def test_zero_retries_is_exactly_the_old_behaviour(self) -> None:
        policy, slept = self._policy(retries=0)
        calls = []
        with mock.patch.object(urllib.request, "urlopen", _sequenced_urlopen([(401, None)], calls)):
            allowed, why = policy.allows("https://www.justice.gov/about")
        self.assertFalse(allowed)
        self.assertIn("could not be read (401); refused by policy", why)
        self.assertNotIn("attempt", why)
        self.assertEqual(len(calls), 1)
        self.assertEqual(slept, [])


class PageRetryTests(unittest.TestCase):
    """The page is asked for again under the same rule as robots.txt, since
    justice.gov answers both the same way; otherwise the rules would be read
    and the page still recorded as a 401 on the first knock."""

    def _request(self, statuses, calls):
        def request(url, *, timeout):
            status = statuses[min(len(calls), len(statuses) - 1)]
            calls.append(url)
            if status != 200:
                raise HTTPError(url, status, "err", {}, None)
            return "<html>ok</html>"
        return request

    def test_a_page_that_answers_401_then_200_is_read(self) -> None:
        calls, slept = [], []
        text = verify_base_graph.fetch_with_retries("https://www.justice.gov/about", timeout=5, retries=2, backoff=2.0,
                                                    sleep=slept.append, request=self._request([401, 401, 200], calls))
        self.assertEqual(text, "<html>ok</html>")
        self.assertEqual(len(calls), 3)
        self.assertEqual(slept, [2.0, 4.0])

    def test_a_page_that_keeps_answering_401_raises_after_the_bounded_attempts(self) -> None:
        calls, slept = [], []
        with self.assertRaises(HTTPError) as caught:
            verify_base_graph.fetch_with_retries("https://www.state.gov/about/", timeout=5, retries=2, backoff=2.0,
                                                 sleep=slept.append, request=self._request([401], calls))
        self.assertEqual(caught.exception.code, 401)
        self.assertEqual(len(calls), 3)
        self.assertEqual(slept, [2.0, 4.0])

    def test_a_404_is_raised_at_once(self) -> None:
        calls, slept = [], []
        with self.assertRaises(HTTPError):
            verify_base_graph.fetch_with_retries("https://www.energy.gov/gone", timeout=5, retries=2, backoff=2.0,
                                                 sleep=slept.append, request=self._request([404], calls))
        self.assertEqual(len(calls), 1)
        self.assertEqual(slept, [])


class BuildAndGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TEST_TMP_ROOT / f"verify-{uuid.uuid4().hex}"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.base = self.tmp / "base.json"
        self.base.write_text(json.dumps(BASE), encoding="utf-8")
        self.evidence_path = self.tmp / "evidence.json"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _build(self, evidence, *, reuse=False):
        self.evidence_path.write_text(json.dumps({"_note": "test", "nodes": evidence}), encoding="utf-8")
        return build_graph(
            [{"nodes": [], "edges": [], "budgetSummary": {"government_total_outlay_amount": 1_000_000, "record_date": "2026-06-30"}}],
            base_graph_path=self.base,
            graph_output_path=self.tmp / "graph.json",
            nodes_output_path=self.tmp / "expanded_nodes.json",
            edges_output_path=self.tmp / "expanded_edges.json",
            validity_report_output_path=self.tmp / "node_validity_report.json",
            reuse_existing_graph_payload=reuse,
            existing_graph_payload_path=self.tmp / "graph.json",
            enforce_export_gate=True,
            evidence_path=self.evidence_path,
            directory_evidence_path=None,
            govman_evidence_path=None,
        )

    def _gate(self, path):
        out = io.StringIO()
        with redirect_stdout(out):
            code = gate_main(["gate", str(path)])
        return code, out.getvalue()

    def _record(self, node_id, graph):
        return index_tree(graph)[0][node_id]

    def test_evidence_reaches_the_published_graph_and_the_gate_reports_it(self) -> None:
        result = self._build({
            "exec-dept-doe": {"status": CONFIRMED, "checkedAt": "2026-09-03T12:00:00+00:00", "method": METHOD_OWN_PAGE,
                              "sources": [{"url": "https://www.energy.gov/about-us", "matchedText": "About the U.S. Department of Energy"}]},
            "doe-nnsa": {"status": NOT_FOUND, "checkedAt": "2026-09-03T12:00:00+00:00", "siteFrom": "doe-nnsa",
                         "failures": [{"url": "https://www.energy.gov/nnsa", "reason": "name_not_labelled_on_page"}]},
            "doe-science": {"status": INCONCLUSIVE, "checkedAt": "2026-09-03T12:00:00+00:00"},
        })
        self.assertEqual(result.validation["verification_evidence"][CONFIRMED], 1)
        self.assertEqual(result.validation["verification_evidence"][INCONCLUSIVE], 1)
        graph = json.loads(result.graph_path.read_text(encoding="utf-8"))
        self.assertEqual(self._record("exec-dept-doe", graph)["sourceUrls"], ["https://www.energy.gov/about-us"])
        self.assertEqual(self._record("exec-dept-doe", graph)["sourceCount"], 1)
        self.assertEqual(self._record("doe-nnsa", graph)["verificationFailure"], NOT_FOUND)
        self.assertFalse(self._record("doe-science", graph).get("lastVerified"), "inconclusive stamps no date")
        code, out = self._gate(result.graph_path)
        self.assertEqual(code, 0, out)
        self.assertIn("official source      : 1 of", out)
        self.assertIn("checked, not found   : 1", out)
        self.assertIn(METHOD_OWN_PAGE, out)

    def test_a_retraction_reaches_the_published_graph_even_when_the_last_one_is_re_fed(self) -> None:
        """Production reuses the previous graph.json as a payload. Every other
        build test switches that off, which is exactly how a permanent claim
        would go unnoticed."""
        confirmed = {"exec-dept-doe": {"status": CONFIRMED, "checkedAt": "2026-09-03T12:00:00+00:00", "method": METHOD_OWN_PAGE,
                                       "sources": [{"url": "https://www.energy.gov/about-us", "matchedText": "About the U.S. Department of Energy"}]}}
        first = self._build(confirmed, reuse=False)
        graph = json.loads(first.graph_path.read_text(encoding="utf-8"))
        self.assertEqual(self._record("exec-dept-doe", graph)["sourceUrls"], ["https://www.energy.gov/about-us"])

        second = self._build({}, reuse=True)  # evidence withdrawn, previous graph re-fed
        graph = json.loads(second.graph_path.read_text(encoding="utf-8"))
        doe = self._record("exec-dept-doe", graph)
        self.assertFalse(doe.get("sourceUrls"), "a claim must not outlive its evidence")
        self.assertNotIn("verificationMethod", doe)
        code, out = self._gate(second.graph_path)
        self.assertEqual(code, 0, out)
        self.assertIn("official source      : 0 of", out)

    def test_an_unread_page_reaches_the_site_with_its_reason_and_the_gate_checks_every_field(self) -> None:
        """A fetch_failed record used to publish nothing, and the panel said
        "Not yet verified" as though nobody had tried. It now publishes WHY
        the page went unread; the gate re-checks the vocabulary, the host,
        the date, and that it never sits beside a page method or a failed
        check, and reports the count on its own line scoped to organisations."""
        result = self._build({"doe-nnsa": {
            "status": FETCH_FAILED, "checkedAt": "2026-09-03T12:00:00+00:00", "siteFrom": "doe-nnsa",
            "failures": [{"url": "https://www.energy.gov/nnsa", "reason": "PermissionError: robots.txt disallows this path (www.energy.gov/robots.txt could not be read (403); refused by policy, no rule was seen)"}]}})
        graph = json.loads(result.graph_path.read_text(encoding="utf-8"))
        nnsa = self._record("doe-nnsa", graph)
        self.assertEqual(nnsa["verificationUnread"]["kind"], "host_refuses_crawler")
        self.assertEqual(nnsa["verificationUnread"]["host"], "www.energy.gov")
        self.assertFalse(nnsa.get("lastVerified")); self.assertFalse(nnsa.get("verificationFailure"))
        code, out = self._gate(result.graph_path)
        self.assertEqual(code, 0, out)
        self.assertIn("page unread          : 1 organisations", out)
        self.assertIn("host_refuses_crawler", out)
        cases = {
            "invented kind": lambda n: n["verificationUnread"].__setitem__("kind", "vibes"),
            "no url": lambda n: n["verificationUnread"].__setitem__("url", ""),
            "non-official host": lambda n: n["verificationUnread"].update({"url": "https://example.com/x", "host": "example.com"}),
            "host is not the url's": lambda n: n["verificationUnread"].__setitem__("host", "www.doe.gov"),
            "future date": lambda n: n["verificationUnread"].__setitem__("checkedAt", "2999-01-01T00:00:00+00:00"),
            "not a date": lambda n: n["verificationUnread"].__setitem__("checkedAt", "yesterday"),
            "beside a page method": lambda n: n.update({"verificationMethod": METHOD_OWN_PAGE, "sourceUrls": ["https://www.energy.gov/nnsa"], "sourceCount": 1, "lastVerified": "2026-09-03"}),
            "beside a failed check": lambda n: n.update({"verificationFailure": NOT_FOUND, "lastVerified": "2026-09-03"}),
            "not an object": lambda n: n.__setitem__("verificationUnread", "yes"),
        }
        # Beside a LIST negative it passes: a complete list that was read and a
        # page that could not be read are two documents and two true facts.
        allowed = json.loads(json.dumps(graph))
        self._record("doe-nnsa", allowed).update({"verificationFailure": "not_in_official_list", "lastVerified": "2026-09-03",
            "verificationFailureSource": {"source": "senate_committee_list", "url": "https://www.senate.gov/general/committee_membership/committee_memberships_SSAF.xml",
                                          "listedUnder": "Committee on Agriculture", "checkedAt": "2026-09-03T12:00:00+00:00", "listedNames": []}})
        path = self.tmp / f"{uuid.uuid4().hex}.json"; path.write_text(json.dumps(allowed), encoding="utf-8")
        code, out = self._gate(path)
        self.assertNotIn("says its page went unread beside", out, out)
        for name, mutate in cases.items():
            with self.subTest(case=name):
                corrupted = json.loads(json.dumps(graph))
                mutate(self._record("doe-nnsa", corrupted))
                path = self.tmp / f"{uuid.uuid4().hex}.json"
                path.write_text(json.dumps(corrupted), encoding="utf-8")
                code, out = self._gate(path)
                self.assertEqual(code, 1, f"{name} should fail the gate:\n{out}")

    def test_the_gate_mirrors_the_unread_vocabulary_exactly(self) -> None:
        from data_pipeline.verification.evidence import UNREAD_KINDS
        source = (Path(__file__).resolve().parent.parent / "scripts" / "validate_published_graph.py").read_text(encoding="utf-8")
        block = source.split("UNREAD_KINDS = {",1)[1].split("}",1)[0]
        mirrored = {tok.strip().strip('",') for tok in block.replace("\n"," ").split(",") if tok.strip().strip('",')}
        self.assertEqual(mirrored, set(UNREAD_KINDS))

    def test_the_gate_refuses_every_way_a_verification_claim_can_be_unbacked(self) -> None:
        result = self._build({})
        graph = json.loads(result.graph_path.read_text(encoding="utf-8"))
        cases = {
            "future date": lambda n: n.__setitem__("lastVerified", "2999-01-01"),
            "not a date": lambda n: n.__setitem__("lastVerified", "yesterday"),
            "method without url": lambda n: n.__setitem__("verificationMethod", METHOD_OWN_PAGE),
            "invented method": lambda n: n.update({"verificationMethod": "vibes", "sourceUrls": ["https://www.energy.gov/x"], "sourceCount": 1}),
            "failure beside a source": lambda n: n.update({"verificationFailure": NOT_FOUND, "sourceUrls": ["https://www.energy.gov/x"], "sourceCount": 1}),
            "official type without a gov url": lambda n: n.update({"sourceTypes": ["official_site"], "sourceUrls": ["https://example.com/x"], "sourceCount": 1}),
        }
        for name, mutate in cases.items():
            with self.subTest(case=name):
                corrupted = json.loads(json.dumps(graph))
                mutate(self._record("exec-dept-doe", corrupted))
                path = self.tmp / f"{uuid.uuid4().hex}.json"
                path.write_text(json.dumps(corrupted), encoding="utf-8")
                code, out = self._gate(path)
                self.assertEqual(code, 1, f"{name} should fail the gate:\n{out}")
                self.assertIn("Department of Energy", out)


class VerifierScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TEST_TMP_ROOT / f"verify-cli-{uuid.uuid4().hex}"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.base = self.tmp / "base.json"
        self.base.write_text(json.dumps(BASE), encoding="utf-8")
        self.sites = self.tmp / "sites.json"
        self.sites.write_text(json.dumps({"exec-dept-doe": ["https://www.energy.gov/about-us"]}), encoding="utf-8")
        self.evidence = self.tmp / "evidence.json"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, *extra):
        out = io.StringIO()
        with redirect_stdout(out):
            code = verify_base_graph.main(["v", "--base-graph", str(self.base), "--sites", str(self.sites),
                                           "--evidence", str(self.evidence), "--sleep", "0", "--retry-backoff", "0", *extra])
        return code, out.getvalue()

    def test_dry_run_plans_without_fetching_or_writing(self) -> None:
        code, text = self._run("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("to check 3", text)  # DOE's own page, plus Office of Science and NNSA via it
        self.assertIn("exec-dept-doe  <-  https://www.energy.gov/about-us  (own page)", text)
        self.assertIn("doe-science  <-  https://www.energy.gov/about-us  (page of exec-dept-doe)", text)
        self.assertNotIn("doe-science-director", text)          # a Position, not selected
        self.assertIn("curated_count_label", text)               # "National Laboratories (17)"
        self.assertFalse(self.evidence.exists())
        self.assertEqual(json.loads(self.base.read_text(encoding="utf-8")), BASE)

    def test_the_inherit_depth_cap_and_the_position_filter_are_each_load_bearing(self) -> None:
        """Asserted separately, so deleting either guard fails a test."""
        _, own_only = self._run("--dry-run", "--inherit-depth", "0")
        self.assertIn("to check 1", own_only)                    # only DOE's own page
        _, with_positions = self._run("--dry-run", "--include-positions", "--inherit-depth", "2")
        self.assertIn("doe-science-director", with_positions)    # the Position reappears at depth 2
        # ...and the post floor is the other guard: a qualified title is
        # planned, a bare one is refused by name and never fetched.
        self.assertNotIn("doe-science-hydrologist", with_positions)
        self.assertIn("post_title_is_a_bare_job_title", with_positions)

    def test_a_page_that_refuses_twice_and_answers_the_third_time_is_read_through_the_cli(self) -> None:
        """The wiring rather than the mechanism: `--retries` reaches the page
        fetch, and `--retries 0` is exactly the old one-knock behaviour."""
        calls = []

        def flaky(url, timeout=30):
            calls.append(url)
            if len(calls) < 3:
                raise HTTPError(url, 401, "err", {}, None)
            return DOE_PAGE

        with mock.patch.object(verify_base_graph, "request_text", flaky), \
             mock.patch.object(verify_base_graph.RobotsPolicy, "_fetch", return_value=RobotsFile(NO_FILE)):
            code, text = self._run()
        self.assertEqual(code, 0, text)
        records = json.loads(self.evidence.read_text(encoding="utf-8"))["nodes"]
        self.assertEqual(records["exec-dept-doe"]["status"], CONFIRMED)
        self.assertEqual(calls, ["https://www.energy.gov/about-us"] * 3,
                         "two refusals, the page on the third knock, and one fetch per page per run after that")
        calls.clear()
        with mock.patch.object(verify_base_graph, "request_text", flaky), \
             mock.patch.object(verify_base_graph.RobotsPolicy, "_fetch", return_value=RobotsFile(NO_FILE)):
            code, text = self._run("--retries", "0", "--recheck")
        self.assertNotEqual(code, 0, "with retries off, the first 401 is final")
        self.assertEqual(calls, ["https://www.energy.gov/about-us"], "one knock, as before this change")

    def test_a_real_run_records_each_outcome_and_writes_nothing_else(self) -> None:
        pages = {"https://www.energy.gov/about-us": DOE_PAGE}
        with mock.patch.object(verify_base_graph, "request_text", lambda url, timeout=30: pages[url]), \
             mock.patch.object(verify_base_graph.RobotsPolicy, "_fetch", return_value=RobotsFile(NO_FILE)):
            code, text = self._run()
        self.assertEqual(code, 0, text)
        store = json.loads(self.evidence.read_text(encoding="utf-8"))
        records = store["nodes"]
        self.assertEqual(records["exec-dept-doe"]["status"], CONFIRMED)
        self.assertEqual(records["exec-dept-doe"]["method"], METHOD_OWN_PAGE)
        self.assertEqual(records["doe-science"]["status"], CONFIRMED)
        self.assertEqual(records["doe-science"]["method"], METHOD_PARENT_PAGE)
        self.assertEqual(records["doe-nnsa"]["status"], INCONCLUSIVE)  # absent from a parent page proves nothing
        self.assertEqual(records["doe-labs"]["status"], NOT_CHECKABLE)
        self.assertIn("_note", store)
        self.assertEqual(json.loads(self.base.read_text(encoding="utf-8")), BASE)

    def test_one_page_is_fetched_once_however_many_nodes_share_it(self) -> None:
        calls = []

        def counting(url, timeout=30):
            calls.append(url)
            return DOE_PAGE

        with mock.patch.object(verify_base_graph, "request_text", counting), \
             mock.patch.object(verify_base_graph.RobotsPolicy, "_fetch", return_value=RobotsFile(NO_FILE)):
            self._run()
        self.assertEqual(calls, ["https://www.energy.gov/about-us"])

    def test_a_run_that_reached_nothing_exits_nonzero_and_records_no_check(self) -> None:
        def blocked(url, timeout=30):
            raise OSError("Tunnel connection failed: 403 Forbidden")

        with mock.patch.object(verify_base_graph, "request_text", blocked), \
             mock.patch.object(verify_base_graph.RobotsPolicy, "_fetch", return_value=RobotsFile(NO_FILE)):
            code, text = self._run()
        self.assertEqual(code, 2, text)
        records = json.loads(self.evidence.read_text(encoding="utf-8"))["nodes"]
        self.assertEqual(records["exec-dept-doe"]["status"], FETCH_FAILED)
        # And nothing that reaches the graph:
        tree = json.loads(json.dumps(BASE))
        apply_evidence_to_tree(tree, records)
        self.assertEqual(tree, json.loads(json.dumps(BASE)))

    def test_robots_disallow_is_recorded_as_a_failed_fetch_not_a_missing_name(self) -> None:
        class Denies:
            def can_fetch(self, agent, url):
                return False

            def crawl_delay(self, agent):
                return 0

        with mock.patch.object(verify_base_graph, "request_text", lambda url, timeout=30: DOE_PAGE), \
             mock.patch.object(verify_base_graph.RobotsPolicy, "_fetch", return_value=RobotsFile(RULES, 200, Denies())):
            code, _ = self._run()
        self.assertEqual(code, 2)
        records = json.loads(self.evidence.read_text(encoding="utf-8"))["nodes"]
        self.assertEqual(records["exec-dept-doe"]["status"], FETCH_FAILED)
        self.assertIn("robots.txt", records["exec-dept-doe"]["failures"][0]["reason"])

    def test_list_hosts_prints_the_allowlist_and_every_one_is_official(self) -> None:
        from data_pipeline.processors.normalize_nodes import classify_source_url
        from data_pipeline.verification.evidence import DEFAULT_SITES_PATH

        out = io.StringIO()
        with redirect_stdout(out):
            verify_base_graph.main(["v", "--list-hosts"])
        hosts = out.getvalue().split()
        self.assertIn("www.energy.gov", hosts)
        self.assertGreater(len(hosts), 40)
        for host in hosts:
            with self.subTest(host=host):
                self.assertEqual(classify_source_url(f"https://{host}/"), "official_site", host)


if __name__ == "__main__":
    unittest.main()


class PlacementTests(unittest.TestCase):
    """Evidence for the parent -> child EDGE, the site's central claim and the
    one thing nothing had checked. The only accepted evidence is the parent's
    own official page naming the child as a label; its silence claims nothing."""

    DOE_ORG_PAGE = "<h1>Leadership &amp; Organization</h1><ul><li><a href='/science'>Office of Science</a></li><li>Office of Environmental Management</li></ul><p>" + ("filler " * 90) + "</p>"

    def _fetch(self, pages):
        def fetch(url):
            if url not in pages:
                raise OSError("connect_rejected")
            return pages[url]
        return fetch

    def test_the_parent_page_naming_the_child_is_edge_evidence(self) -> None:
        block = verify_placement({"id": "doe-science", "name": "Office of Science"}, "exec-dept-doe",
                                 ["https://www.energy.gov/leadership-organization"],
                                 fetch=self._fetch({"https://www.energy.gov/leadership-organization": self.DOE_ORG_PAGE}),
                                 now="2026-09-06T12:00:00+00:00")
        self.assertEqual(block["status"], PLACEMENT_LISTED)
        self.assertEqual(block["parentId"], "exec-dept-doe")
        self.assertEqual(block["matchedText"], "Office of Science")
        self.assertIn(block["matchedText"], self.DOE_ORG_PAGE)

    def test_silence_on_the_parent_page_is_recorded_and_claims_nothing(self) -> None:
        block = verify_placement({"id": "doe-nnsa", "name": "National Nuclear Security Administration"}, "exec-dept-doe",
                                 ["https://www.energy.gov/leadership-organization"],
                                 fetch=self._fetch({"https://www.energy.gov/leadership-organization": self.DOE_ORG_PAGE}))
        self.assertEqual(block["status"], PLACEMENT_NOT_LISTED)
        self.assertNotIn("url", block)

    def test_an_unreadable_parent_page_concludes_nothing_at_all(self) -> None:
        self.assertIsNone(verify_placement({"id": "x", "name": "Office of Science"}, "p", ["https://www.energy.gov/nope"], fetch=self._fetch({})))
        blank = self._fetch({"https://www.energy.gov/js": "<div id='root'></div>"})
        self.assertIsNone(verify_placement({"id": "x", "name": "Office of Science"}, "p", ["https://www.energy.gov/js"], fetch=blank))
        self.assertIsNone(verify_placement({"id": "x", "name": "Energy"}, "p", ["https://www.energy.gov/"], fetch=self._fetch({"https://www.energy.gov/": self.DOE_ORG_PAGE})), "a generic name is never checked")

    def test_a_parent_page_confirmation_already_is_placement_evidence(self) -> None:
        """The 28 existing parent-page confirmations were the same fetch and
        the same fact. They count without being fetched again — but only for
        the parent whose page it actually was."""
        record = {"status": CONFIRMED, "method": METHOD_PARENT_PAGE, "siteFrom": "exec-ind-nasa", "checkedAt": "2026-09-03T12:00:00+00:00",
                  "sources": [{"url": "https://www.nasa.gov/about/", "matchedText": "Science Mission Directorate"}]}
        derived = placement_from_record(record, "exec-ind-nasa")
        self.assertEqual(derived["status"], PLACEMENT_LISTED)
        self.assertEqual(derived["url"], "https://www.nasa.gov/about/")
        self.assertEqual(derived["derivedFrom"], "parent_page_confirmation")
        self.assertIsNone(placement_from_record(record, "some-other-parent"), "a different parent is a different edge")
        own = dict(record, method=METHOD_OWN_PAGE, siteFrom="doe-science")
        self.assertIsNone(placement_from_record(own, "exec-dept-doe"), "an own-page confirmation proves existence, not the edge")

    def _tree(self):
        return json.loads(json.dumps(BASE))

    def test_apply_stamps_a_listed_placement_for_the_tree_s_actual_parent_only(self) -> None:
        tree = self._tree()
        listed = {"status": PLACEMENT_LISTED, "parentId": "exec-dept-doe", "url": "https://www.energy.gov/leadership-organization",
                  "matchedText": "Office of Science", "checkedAt": "2026-09-06T12:00:00+00:00"}
        stats = apply_evidence_to_tree(tree, {
            "doe-science": {"status": INCONCLUSIVE, "checkedAt": "2026-09-06T12:00:00+00:00", "placement": listed},
            # Evidence for an edge the tree does not have: NNSA's parent is DOE, not the Legislative Branch.
            "doe-nnsa": {"status": INCONCLUSIVE, "checkedAt": "2026-09-06T12:00:00+00:00",
                         "placement": dict(listed, parentId="legislative-branch")},
        })
        node_map, _ = index_tree(tree)
        science = node_map["doe-science"]
        self.assertTrue(science["placementVerified"])
        self.assertEqual(science["placementParentId"], "exec-dept-doe")
        self.assertEqual(science["placementUrl"], "https://www.energy.gov/leadership-organization")
        # Since 2026-09-20 the parent's page listing the unit by name is
        # published as the parent-page existence method it states -- the
        # same page, label and fact -- where nothing read the unit's own page.
        self.assertEqual(science["verificationMethod"], METHOD_PARENT_PAGE)
        self.assertEqual(science.get("sourceUrls"), ["https://www.energy.gov/leadership-organization"])
        self.assertNotIn("placementVerified", node_map["doe-nnsa"])
        self.assertNotIn("verificationMethod", node_map["doe-nnsa"], "a stale-parent placement supplies nothing")
        self.assertEqual(stats["placements_evidenced"], 1)
        self.assertEqual(stats["placements_stale_parent"], 1)

    def test_not_listed_is_recorded_as_false_and_a_withdrawal_clears_it(self) -> None:
        tree = self._tree()
        apply_evidence_to_tree(tree, {"doe-science": {"status": INCONCLUSIVE, "checkedAt": "2026-09-06",
                                                     "placement": {"status": PLACEMENT_NOT_LISTED, "parentId": "exec-dept-doe", "urls": ["https://www.energy.gov/x"], "checkedAt": "2026-09-06T12:00:00+00:00"}}})
        node = index_tree(tree)[0]["doe-science"]
        self.assertIs(node["placementVerified"], False)
        self.assertNotIn("placementUrl", node)
        apply_evidence_to_tree(tree, {})
        node = index_tree(tree)[0]["doe-science"]
        self.assertNotIn("placementVerified", node)
        self.assertNotIn("placementParentId", node)

    def test_the_gate_refuses_an_unbacked_or_misplaced_placement_claim(self) -> None:
        tmp = TEST_TMP_ROOT / f"placement-gate-{uuid.uuid4().hex}"
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            base = tmp / "base.json"; base.write_text(json.dumps(BASE), encoding="utf-8")
            evidence_path = tmp / "evidence.json"
            good = {"doe-science": {"status": INCONCLUSIVE, "checkedAt": "2026-09-06T12:00:00+00:00",
                    "placement": {"status": PLACEMENT_LISTED, "parentId": "exec-dept-doe", "url": "https://www.energy.gov/leadership-organization", "matchedText": "Office of Science", "checkedAt": "2026-09-06T12:00:00+00:00"}}}
            evidence_path.write_text(json.dumps({"nodes": good}), encoding="utf-8")
            result = build_graph(
                [{"nodes": [], "edges": [], "budgetSummary": {"government_total_outlay_amount": 1_000_000, "record_date": "2026-06-30"}}],
                base_graph_path=base, graph_output_path=tmp / "graph.json", nodes_output_path=tmp / "n.json",
                edges_output_path=tmp / "e.json", validity_report_output_path=tmp / "v.json",
                reuse_existing_graph_payload=False, enforce_export_gate=True, evidence_path=evidence_path,
            )
            out = io.StringIO()
            with redirect_stdout(out):
                code = gate_main(["gate", str(result.graph_path)])
            self.assertEqual(code, 0, out.getvalue())
            self.assertIn("placement evidenced  : 1 of", out.getvalue())

            graph = json.loads(result.graph_path.read_text(encoding="utf-8"))
            cases = {
                "wrong parent": lambda n: n.__setitem__("placementParentId", "legislative-branch"),
                "no url": lambda n: n.__setitem__("placementUrl", ""),
                "unofficial url": lambda n: n.__setitem__("placementUrl", "https://en.wikipedia.org/x"),
                "no date": lambda n: n.__setitem__("placementVerifiedAt", None),
            }
            for name, mutate in cases.items():
                with self.subTest(case=name):
                    corrupted = json.loads(json.dumps(graph))
                    mutate(index_tree(corrupted)[0]["doe-science"])
                    path = tmp / f"{uuid.uuid4().hex}.json"
                    path.write_text(json.dumps(corrupted), encoding="utf-8")
                    out = io.StringIO()
                    with redirect_stdout(out):
                        code = gate_main(["gate", str(path)])
                    self.assertEqual(code, 1, f"{name}:\n{out.getvalue()}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


from data_pipeline.processors.normalize_nodes import (  # noqa: E402
    URL_CLASSIFICATIONS,
    classify_source_url,
    verify_node_sources,
)


class SourceTypeIsAClaimAboutTheUrlsTests(unittest.TestCase):
    """A type classify_source_url can produce must be re-derived from the URLs
    the node has now, never carried over from a payload.

    Both halves are pinned. The union used to keep whatever the previous
    graph.json said, and eight Treasury-alias nodes went on asserting an
    official_site after the only URL supporting it was gone.
    """

    def test_a_dataset_url_is_not_an_official_site(self) -> None:
        self.assertEqual(
            classify_source_url("https://fiscaldata.treasury.gov/datasets/monthly-treasury-statement/x"),
            "government_dataset",
        )
        self.assertEqual(classify_source_url("https://api.usaspending.gov/api/v2/x"), "government_dataset")
        # An agency's own host is still its official site.
        self.assertEqual(classify_source_url("https://www.senate.gov/"), "official_site")

    def test_a_stale_url_derived_type_is_dropped(self) -> None:
        node = {
            "id": "x", "name": "X",
            "sourceUrls": ["https://fiscaldata.treasury.gov/datasets/x"],
            "sourceTypes": ["official_site", "treasury_outlays"],
        }
        verify_node_sources(node)
        self.assertNotIn("official_site", node["sourceTypes"])
        self.assertIn("government_dataset", node["sourceTypes"])

    def test_a_stage_label_is_kept(self) -> None:
        # treasury_outlays says which pass wrote the record, not what the host
        # is, so it survives a sweep that has no URL to re-derive it from.
        node = {
            "id": "x", "name": "X",
            "sourceUrls": ["https://fiscaldata.treasury.gov/datasets/x"],
            "sourceTypes": ["treasury_outlays", "opm_fedscope_employment", "senate_committee_list"],
        }
        verify_node_sources(node)
        for label in ("treasury_outlays", "opm_fedscope_employment", "senate_committee_list"):
            self.assertIn(label, node["sourceTypes"])

    def test_a_real_official_site_survives(self) -> None:
        node = {
            "id": "x", "name": "X",
            "sourceUrls": ["https://www.senate.gov/", "https://fiscaldata.treasury.gov/datasets/x"],
            "sourceTypes": ["official_site", "treasury_outlays"],
        }
        verify_node_sources(node)
        self.assertIn("official_site", node["sourceTypes"])

    def test_the_published_graph_holds_the_invariant(self) -> None:
        graph = json.loads((Path(__file__).resolve().parents[1] / "output" / "graph.json").read_text(encoding="utf-8"))
        offenders = []

        def walk(node):
            inferred = {classify_source_url(str(u)) for u in (node.get("sourceUrls") or [])}
            for source_type in node.get("sourceTypes") or []:
                if source_type in URL_CLASSIFICATIONS and source_type not in inferred:
                    offenders.append((node.get("id"), source_type))
            for child in node.get("children") or []:
                walk(child)

        walk(graph)
        self.assertEqual(offenders, [])


class EvidenceScopeTests(unittest.TestCase):
    """What the evidence module may touch on a node, and what it must leave
    alone. The first placement build stripped the FiscalData URL from 26
    measured nodes because the clearing step took the node's whole list."""

    def _tree(self):
        return json.loads(json.dumps(BASE))

    def _confirmed(self, text, at="2026-09-03T12:00:00+00:00", method=METHOD_OWN_PAGE, url="https://www.energy.gov/about-us"):
        return {"status": CONFIRMED, "checkedAt": at, "method": method, "siteFrom": "exec-dept-doe",
                "sources": [{"url": url, "matchedText": text}]}

    def test_a_label_for_a_different_unit_confirms_nothing(self) -> None:
        """Records are keyed by id and never re-fetched once confirmed; a
        renamed node must not keep a badge earned by its old name."""
        self.assertTrue(evidence_names_this_node("Office of Science", "Office of Science"))
        self.assertTrue(evidence_names_this_node("Office of Science", None), "older records carry no text and stand")
        self.assertFalse(evidence_names_this_node("Office of Science", "National Nuclear Security Administration"))
        tree = self._tree()
        stats = apply_evidence_to_tree(tree, {"doe-science": self._confirmed("National Nuclear Security Administration")})
        science = index_tree(tree)[0]["doe-science"]
        self.assertEqual(stats["existence_stale_name"], 1)
        self.assertEqual(stats[CONFIRMED], 0)
        self.assertFalse(science.get("sourceUrls"))
        self.assertNotIn("lastVerified", science)
        self.assertNotIn("verificationMethod", science)

    def test_withdrawal_takes_back_only_the_urls_and_date_it_supplied(self) -> None:
        tree = self._tree()
        nnsa = index_tree(tree)[0]["doe-nnsa"]
        nnsa["sourceUrls"] = ["https://api.fiscaldata.treasury.gov/mts/table-5"]
        nnsa["sourceTypes"] = ["treasury_outlays"]
        apply_evidence_to_tree(tree, {"doe-nnsa": self._confirmed("National Nuclear Security Administration",
                                                                    url="https://www.energy.gov/nnsa")})
        nnsa = index_tree(tree)[0]["doe-nnsa"]
        self.assertEqual(nnsa["sourceUrls"], ["https://api.fiscaldata.treasury.gov/mts/table-5", "https://www.energy.gov/nnsa"])
        self.assertEqual(nnsa["evidenceUrls"], ["https://www.energy.gov/nnsa"])
        self.assertEqual(nnsa["lastVerified"], "2026-09-03T12:00:00+00:00")
        self.assertEqual(nnsa["evidenceVerifiedAt"], "2026-09-03T12:00:00+00:00")

        # Evidence withdrawn, and the Treasury URL is not this module's to remove.
        apply_evidence_to_tree(tree, {})
        nnsa = index_tree(tree)[0]["doe-nnsa"]
        self.assertEqual(nnsa["sourceUrls"], ["https://api.fiscaldata.treasury.gov/mts/table-5"])
        # FiscalData is a .gov host but it is nobody's official website, so
        # since 2026-09-09 the classifier calls it a government_dataset. This
        # test used to assert "official_site" here and its comment said the
        # label was not this module's to fix — which was true, and the label
        # was still wrong: 41 published nodes claimed an official website whose
        # only URL was the Treasury dataset, and the Legislative Branch scored
        # 0.7 confidence on it while the verifier's own record showed
        # congress.gov had answered 403 and no page had ever been read.
        self.assertEqual(nnsa["sourceTypes"], ["treasury_outlays", "government_dataset"])
        for field in EVIDENCE_OWNED_FIELDS:
            self.assertNotIn(field, nnsa)
        self.assertFalse(nnsa.get("lastVerified"), "the date belonged to the withdrawn fetch")

    def test_a_date_a_crawler_supplied_survives_a_withdrawal(self) -> None:
        tree = self._tree()
        nnsa = index_tree(tree)[0]["doe-nnsa"]
        nnsa["sourceUrls"] = ["https://api.fiscaldata.treasury.gov/mts/table-5"]
        nnsa["lastVerified"] = "2026-09-04T00:00:00+00:00"          # later than the evidence
        apply_evidence_to_tree(tree, {"doe-nnsa": self._confirmed("National Nuclear Security Administration",
                                                                    url="https://www.energy.gov/nnsa")})
        self.assertEqual(index_tree(tree)[0]["doe-nnsa"]["lastVerified"], "2026-09-04T00:00:00+00:00")
        apply_evidence_to_tree(tree, {})
        self.assertEqual(index_tree(tree)[0]["doe-nnsa"]["lastVerified"], "2026-09-04T00:00:00+00:00")

    def test_placement_checkable_is_a_fact_about_the_parent_and_is_withdrawn_with_it(self) -> None:
        tree = self._tree()
        stats = apply_evidence_to_tree(tree, {}, sites={"executive-branch": ["https://www.whitehouse.gov/"]})
        node_map, _ = index_tree(tree)
        self.assertIs(node_map["doe-science"]["placementCheckable"], False, "DOE has no page in this sites file")
        self.assertNotIn("placementCheckable", node_map["exec-dept-doe"], "its parent has a page")
        self.assertNotIn("placementCheckable", node_map["doe-science-director"], "positions are not checked")
        self.assertNotIn("placementCheckable", node_map[ROOT_ID])
        # The three branches (the root has no page) and DOE's three children.
        self.assertEqual(stats["placements_not_checkable_no_parent_page"], 6)
        self.assertNotIn("placementCheckable", index_tree(self._tree())[0]["doe-science"])
        # Without a sites file nothing can be said either way.
        bare = self._tree()
        apply_evidence_to_tree(bare, {})
        self.assertNotIn("placementCheckable", index_tree(bare)[0]["doe-science"])

        # The parent gains a page and the edge is checked: the old "could not
        # be checked" must not stand beside the result.
        listed = {"status": PLACEMENT_LISTED, "parentId": "exec-dept-doe", "url": "https://www.energy.gov/leadership-organization",
                  "matchedText": "Office of Science", "checkedAt": "2026-09-06T12:00:00+00:00"}
        apply_evidence_to_tree(tree, {"doe-science": {"status": PLACEMENT_ONLY, "checkedAt": "2026-09-06T12:00:00+00:00", "placement": listed}},
                               sites={"exec-dept-doe": ["https://www.energy.gov/leadership-organization"]})
        science = index_tree(tree)[0]["doe-science"]
        self.assertIs(science["placementVerified"], True)
        self.assertNotIn("placementCheckable", science)

    def test_a_placement_only_record_is_counted_and_its_edge_applied(self) -> None:
        tree = self._tree()
        listed = {"status": PLACEMENT_LISTED, "parentId": "exec-dept-doe", "url": "https://www.energy.gov/leadership-organization",
                  "matchedText": "Office of Science", "checkedAt": "2026-09-06T12:00:00+00:00"}
        stats = apply_evidence_to_tree(tree, {"doe-science": {"status": PLACEMENT_ONLY, "checkedAt": "2026-09-06T12:00:00+00:00", "placement": listed}})
        science = index_tree(tree)[0]["doe-science"]
        self.assertEqual(stats[PLACEMENT_ONLY], 1)
        self.assertEqual(stats["unknown_status"], 0)
        self.assertIs(science["placementVerified"], True)
        # The edge was checked on the parent's page and the unit was listed
        # there by name: that IS the parent-page existence claim, published
        # since 2026-09-20 with the placement's own date.
        self.assertEqual(science["verificationMethod"], METHOD_PARENT_PAGE)
        self.assertEqual(science.get("sourceUrls"), ["https://www.energy.gov/leadership-organization"])
        self.assertEqual(science["lastVerified"], "2026-09-06T12:00:00+00:00")


class PlacementRetractionTests(unittest.TestCase):
    """The ways a placement claim can go stale, and that each one reaches the
    published node. Every path here was a finding of the placement review."""

    def _tree(self):
        return json.loads(json.dumps(BASE))

    def _listed(self, text="Office of Science", parent="exec-dept-doe", url="https://www.energy.gov/leadership-organization"):
        return {"status": PLACEMENT_LISTED, "parentId": parent, "url": url, "matchedText": text, "checkedAt": "2026-09-06T12:00:00+00:00"}

    def test_an_explicit_not_listed_beats_a_derived_listed(self) -> None:
        """A parent-page confirmation implies placement. Re-reading that very
        page and not finding the name must retract it, not lose to it."""
        record = {"status": CONFIRMED, "method": METHOD_PARENT_PAGE, "siteFrom": "exec-dept-doe", "checkedAt": "2026-09-03T12:00:00+00:00",
                  "sources": [{"url": "https://www.energy.gov/about-us", "matchedText": "Office of Science"}],
                  "placement": {"status": PLACEMENT_NOT_LISTED, "parentId": "exec-dept-doe", "urlsRead": ["https://www.energy.gov/about-us"],
                                "checkedAt": "2026-09-07T12:00:00+00:00"}}
        self.assertIsNone(placement_from_record(record, "exec-dept-doe"))
        tree = self._tree()
        stats = apply_evidence_to_tree(tree, {"doe-science": record})
        science = index_tree(tree)[0]["doe-science"]
        self.assertIs(science["placementVerified"], False)
        self.assertEqual(science["placementVerifiedAt"], "2026-09-07T12:00:00+00:00")
        self.assertEqual(stats["placements_checked_not_listed"], 1)
        self.assertEqual(stats["placements_evidenced"], 0)
        # The existence confirmation itself still stands: the page named it once.
        self.assertEqual(science["sourceUrls"], ["https://www.energy.gov/about-us"])

    def test_a_withdrawn_placement_leaves_no_field_behind(self) -> None:
        tree = self._tree()
        apply_evidence_to_tree(tree, {"doe-science": {"status": PLACEMENT_ONLY, "checkedAt": "2026-09-06", "placement": self._listed()}})
        science = index_tree(tree)[0]["doe-science"]
        for field in ("placementVerified", "placementUrl", "placementVerifiedAt", "placementParentId", "placementMatchedText", "placementMethod"):
            self.assertIn(field, science, field)
        self.assertEqual(science["placementMethod"], PLACEMENT_METHOD)
        self.assertEqual(science["placementMatchedText"], "Office of Science")
        stats = apply_evidence_to_tree(tree, {})
        science = index_tree(tree)[0]["doe-science"]
        self.assertEqual(stats["stale_claims_cleared"], 1)
        self.assertFalse(any(k.startswith("placement") for k in science), sorted(science))

    def test_a_label_for_another_unit_is_not_this_edge(self) -> None:
        tree = self._tree()
        stats = apply_evidence_to_tree(tree, {"doe-science": {"status": PLACEMENT_ONLY, "checkedAt": "2026-09-06",
                                                             "placement": self._listed(text="Office of Environmental Management")}})
        self.assertEqual(stats["placements_stale_name"], 1)
        self.assertEqual(stats["placements_evidenced"], 0)
        self.assertNotIn("placementVerified", index_tree(tree)[0]["doe-science"])

    def test_not_listed_names_only_the_pages_actually_read(self) -> None:
        page = "<h1>Leadership</h1><ul><li>Office of Environmental Management</li></ul><p>" + ("filler " * 90) + "</p>"

        def fetch(url):
            if url.endswith("/gone"):
                raise OSError("404")
            return page

        block = verify_placement({"id": "doe-science", "name": "Office of Science"}, "exec-dept-doe",
                                 ["https://www.energy.gov/gone", "https://www.energy.gov/leadership", "https://example.com/x"],
                                 fetch=fetch, now="2026-09-06T12:00:00+00:00")
        self.assertEqual(block["status"], PLACEMENT_NOT_LISTED)
        self.assertEqual(block["urlsRead"], ["https://www.energy.gov/leadership"])
        self.assertEqual({f["url"] for f in block["failures"]}, {"https://www.energy.gov/gone", "https://example.com/x"})
        self.assertEqual(block["checkedAt"], "2026-09-06T12:00:00+00:00")

    def test_the_gate_refuses_each_way_a_placement_can_be_hollow(self) -> None:
        tmp = TEST_TMP_ROOT / f"placement-gate-{uuid.uuid4().hex}"
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            base = tmp / "base.json"; base.write_text(json.dumps(BASE), encoding="utf-8")
            evidence_path = tmp / "evidence.json"
            evidence_path.write_text(json.dumps({"nodes": {
                "doe-science": {"status": PLACEMENT_ONLY, "checkedAt": "2026-09-06T12:00:00+00:00", "placement": self._listed()},
                "doe-nnsa": {"status": PLACEMENT_ONLY, "checkedAt": "2026-09-06T12:00:00+00:00",
                             "placement": {"status": PLACEMENT_NOT_LISTED, "parentId": "exec-dept-doe",
                                           "urlsRead": ["https://www.energy.gov/leadership-organization"], "checkedAt": "2026-09-06T12:00:00+00:00"}},
            }}), encoding="utf-8")
            sites_path = tmp / "sites.json"
            sites_path.write_text(json.dumps({"exec-dept-doe": ["https://www.energy.gov/leadership-organization"]}), encoding="utf-8")
            result = build_graph(
                [{"nodes": [], "edges": [], "budgetSummary": {"government_total_outlay_amount": 1_000_000, "record_date": "2026-06-30"}}],
                base_graph_path=base, graph_output_path=tmp / "graph.json", nodes_output_path=tmp / "n.json",
                edges_output_path=tmp / "e.json", validity_report_output_path=tmp / "v.json",
                reuse_existing_graph_payload=False, enforce_export_gate=True, evidence_path=evidence_path, sites_path=sites_path,
            )
            out = io.StringIO()
            # The gate mirrors `placementUrlsRead` against the committed
            # evidence file; this synthetic graph's records are in a temp file.
            with redirect_stdout(out), mock.patch("scripts.validate_published_graph.PLACEMENT_EVIDENCE_PATH", evidence_path):
                code = gate_main(["gate", str(result.graph_path)])
            self.assertEqual(code, 0, out.getvalue())
            self.assertIn("1 checked and not listed", out.getvalue())
            # The three branches under a root with no page, and DOE under a branch with none.
            self.assertIn("4 unreachable", out.getvalue())
            graph = json.loads(result.graph_path.read_text(encoding="utf-8"))
            self.assertIs(index_tree(graph)[0]["doe-nnsa"]["placementVerified"], False)
            self.assertIs(index_tree(graph)[0]["doe-science"]["placementVerified"], True)

            cases = {
                "future date": ("doe-science", lambda n: n.__setitem__("placementVerifiedAt", "2999-01-01T00:00:00+00:00")),
                "invented method": ("doe-science", lambda n: n.__setitem__("placementMethod", "curator_says_so")),
                "no method": ("doe-science", lambda n: n.pop("placementMethod")),
                "text names another unit": ("doe-science", lambda n: n.__setitem__("placementMatchedText", "Office of Environmental Management")),
                "unreachable beside a result": ("doe-science", lambda n: n.__setitem__("placementCheckable", False)),
                "invented region": ("doe-science", lambda n: n.__setitem__("placementMatchedIn", "vibes")),
                "not listed for a different parent": ("doe-nnsa", lambda n: n.__setitem__("placementParentId", "legislative-branch")),
                "not listed without a date": ("doe-nnsa", lambda n: n.pop("placementVerifiedAt")),
            }
            for name, (node_id, mutate) in cases.items():
                with self.subTest(case=name):
                    corrupted = json.loads(json.dumps(graph))
                    mutate(index_tree(corrupted)[0][node_id])
                    path = tmp / f"{uuid.uuid4().hex}.json"
                    path.write_text(json.dumps(corrupted), encoding="utf-8")
                    out = io.StringIO()
                    with redirect_stdout(out), mock.patch("scripts.validate_published_graph.PLACEMENT_EVIDENCE_PATH", evidence_path):
                        code = gate_main(["gate", str(path)])
                    self.assertEqual(code, 1, f"{name}:\n{out.getvalue()}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class PlacementScriptTests(unittest.TestCase):
    """The verifier's placement pass end to end, against the DOE page fixture
    whose nav names the Office of Science and nothing names NNSA."""

    def setUp(self) -> None:
        self.tmp = TEST_TMP_ROOT / f"placement-cli-{uuid.uuid4().hex}"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.base = self.tmp / "base.json"
        self.base.write_text(json.dumps(BASE), encoding="utf-8")
        self.sites = self.tmp / "sites.json"
        self.sites.write_text(json.dumps({"exec-dept-doe": ["https://www.energy.gov/about-us"]}), encoding="utf-8")
        self.evidence = self.tmp / "evidence.json"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, *extra, pages=None):
        pages = pages if pages is not None else {"https://www.energy.gov/about-us": DOE_PAGE}
        out = io.StringIO()
        with mock.patch.object(verify_base_graph, "request_text", lambda url, timeout=30: pages[url]), \
             mock.patch.object(verify_base_graph.RobotsPolicy, "_fetch", return_value=RobotsFile(NO_FILE)), \
             redirect_stdout(out):
            code = verify_base_graph.main(["v", "--base-graph", str(self.base), "--sites", str(self.sites),
                                           "--evidence", str(self.evidence), "--sleep", "0", "--retry-backoff", "0", *extra])
        return code, out.getvalue()

    def _records(self):
        return json.loads(self.evidence.read_text(encoding="utf-8"))["nodes"]

    def test_the_pass_records_listed_and_not_listed_against_the_parent(self) -> None:
        code, text = self._run()
        self.assertEqual(code, 0, text)
        self.assertIn("placements to check 2", text)          # Office of Science and NNSA under DOE; the count label is never checked
        records = self._records()
        science = records["doe-science"]["placement"]
        self.assertEqual((science["status"], science["parentId"], science["url"]),
                         (PLACEMENT_LISTED, "exec-dept-doe", "https://www.energy.gov/about-us"))
        self.assertEqual(science["matchedText"], "Office of Science")
        nnsa = records["doe-nnsa"]["placement"]
        self.assertEqual((nnsa["status"], nnsa["urlsRead"]), (PLACEMENT_NOT_LISTED, ["https://www.energy.gov/about-us"]))
        self.assertNotIn("placement", records["doe-labs"], "a count label is not checked for placement either")
        self.assertNotIn("placement", records["exec-dept-doe"], "DOE's parent has no page")
        # And the same run's existence records are unchanged by the pass.
        self.assertEqual(records["doe-science"]["status"], CONFIRMED)
        self.assertEqual(records["doe-nnsa"]["status"], INCONCLUSIVE)

    def test_an_edge_checked_without_the_unit_is_placement_only(self) -> None:
        code, text = self._run("--inherit-depth", "0")     # existence: DOE's own page only
        self.assertEqual(code, 0, text)
        records = self._records()
        self.assertEqual(records["doe-science"]["status"], PLACEMENT_ONLY)
        self.assertEqual(records["doe-science"]["placement"]["status"], PLACEMENT_LISTED)
        self.assertNotIn("sources", records["doe-science"])
        first_checked = records["doe-science"]["placement"]["checkedAt"]

        # A later existence run replaces the record and carries the edge along.
        code, text = self._run()
        self.assertEqual(code, 0, text)
        records = self._records()
        self.assertEqual(records["doe-science"]["status"], CONFIRMED)
        self.assertEqual(records["doe-science"]["method"], METHOD_PARENT_PAGE)
        self.assertEqual(records["doe-science"]["placement"]["checkedAt"], first_checked, "already listed: not fetched again")
        self.assertIn("'placement_already_listed': 1", text)

    def test_a_listed_edge_is_rechecked_when_the_parent_page_changes(self) -> None:
        self._run()
        _, text = self._run("--dry-run")
        self.assertIn("placements to check 1", text)          # NNSA again; Science is listed and skipped
        self.assertNotIn("placement: doe-science", text)
        self.sites.write_text(json.dumps({"exec-dept-doe": ["https://www.energy.gov/leadership-organization"]}), encoding="utf-8")
        _, text = self._run("--dry-run")
        self.assertIn("placements to check 2", text)
        self.assertIn("placement: doe-science  under exec-dept-doe  <-  https://www.energy.gov/leadership-organization", text)
        _, text = self._run("--dry-run", "--recheck")
        self.assertIn("placements to check 2", text)

    def test_the_limit_counts_placements_and_no_placement_skips_them(self) -> None:
        _, text = self._run("--dry-run", "--limit", "1")
        self.assertIn("to check 1  placements to check 0", text)
        _, text = self._run("--dry-run", "--limit", "4")
        self.assertIn("to check 3  placements to check 1", text)
        _, text = self._run("--dry-run", "--no-placement")
        self.assertIn("placements to check 0", text)
        self.assertFalse(self.evidence.exists())

    def test_an_unreadable_parent_page_records_no_placement_at_all(self) -> None:
        def blocked(url, timeout=30):
            raise OSError("Tunnel connection failed: 403 Forbidden")

        out = io.StringIO()
        with mock.patch.object(verify_base_graph, "request_text", blocked), \
             mock.patch.object(verify_base_graph.RobotsPolicy, "_fetch", return_value=RobotsFile(NO_FILE)), \
             redirect_stdout(out):
            verify_base_graph.main(["v", "--base-graph", str(self.base), "--sites", str(self.sites),
                                    "--evidence", str(self.evidence), "--sleep", "0", "--retry-backoff", "0"])
        self.assertIn("'parent_page_unreadable': 2", out.getvalue())
        for record in self._records().values():
            self.assertNotIn("placement", record)

    def test_an_unreadable_parent_page_withdraws_the_block_it_set_out_to_replace(self) -> None:
        """www.hud.gov/about was "checked and not listed" fifteen times under
        the old whole-page floor. The recheck found the page unreadable and,
        because an unreadable page records nothing, left every old block in
        place to be published under today's record. A block the run tried to
        re-read and could not is withdrawn; one the run did not plan to touch
        (an edge already listed, without --recheck) is left alone."""
        self._run()
        records = self._records()
        self.assertEqual(records["doe-nnsa"]["placement"]["status"], PLACEMENT_NOT_LISTED)
        listed_at = records["doe-science"]["placement"]["checkedAt"]

        def blocked(url, timeout=30):
            raise OSError("Tunnel connection failed: 403 Forbidden")

        out = io.StringIO()
        with mock.patch.object(verify_base_graph, "request_text", blocked), \
             mock.patch.object(verify_base_graph.RobotsPolicy, "_fetch", return_value=RobotsFile(NO_FILE)), \
             redirect_stdout(out):
            verify_base_graph.main(["v", "--base-graph", str(self.base), "--sites", str(self.sites),
                                    "--evidence", str(self.evidence), "--sleep", "0", "--retry-backoff", "0"])
        self.assertIn("'parent_page_unreadable': 1", out.getvalue())
        self.assertIn("'prior_block_withdrawn': 1", out.getvalue())
        records = self._records()
        self.assertEqual(records["doe-nnsa"]["status"], FETCH_FAILED)
        self.assertNotIn("placement", records["doe-nnsa"], "the page it rested on could not be re-read")
        self.assertEqual(records["doe-science"]["placement"]["checkedAt"], listed_at, "not in the plan: untouched")

        # With --recheck the listed edge is in the plan too, and the same
        # unreadable page withdraws it — the run could not stand behind it.
        with mock.patch.object(verify_base_graph, "request_text", blocked), \
             mock.patch.object(verify_base_graph.RobotsPolicy, "_fetch", return_value=RobotsFile(NO_FILE)), \
             redirect_stdout(io.StringIO()):
            verify_base_graph.main(["v", "--base-graph", str(self.base), "--sites", str(self.sites),
                                    "--evidence", str(self.evidence), "--sleep", "0", "--retry-backoff", "0", "--recheck"])
        records = self._records()
        self.assertEqual(records["doe-science"]["status"], FETCH_FAILED)
        self.assertNotIn("placement", records["doe-science"])


class FrontendWordingTests(unittest.TestCase):
    """The page's placement wording is the claim the data supports and no
    more. Pinned here because the smoke check needs a browser this suite
    does not."""

    UI = Path(__file__).resolve().parent.parent / "js" / "ui.js"

    def _placement_renderer(self) -> str:
        text = self.UI.read_text(encoding="utf-8")
        start = text.index("function renderPlacementLine(")
        end = text.index("\nfunction ", start + 1)
        return text[start:end]

    def test_each_placement_state_has_its_own_sentence_and_none_says_reports_to(self) -> None:
        body = self._placement_renderer()
        for state, phrase in {
            "listed": "its parent's official page lists it",
            "listed, same read": "the same page its existence check read lists it",
            "listed in the site chrome": "in its site-wide navigation",
            "not listed": "does not list it as a heading or link — no claim either way",
            # A post IS checked against a page — its organisation's — and that
            # one reading is published as its existence, never repeated here
            # as a second, independent finding about the edge.
            "position": "not claimed separately",
            "unreachable": "its parent has no official page on record to read this link against",
            "nothing": "no evidence recorded for where this sits in the hierarchy",
        }.items():
            with self.subTest(state=state):
                self.assertIn(phrase, body)
        self.assertIn("placementMatchedText", body, "the label found is quoted, so the claim can be audited")
        self.assertIn("placementUrl", body)
        for line in body.splitlines():
            if "reports to" in line:
                self.assertTrue(line.strip().startswith("//"), f"a rendered string says 'reports to': {line.strip()}")

    def test_the_cache_bust_is_bumped_everywhere_together(self) -> None:
        import re

        root = self.UI.parent.parent
        versions = set()
        for rel in ("index.html", "js/ui.js", "js/graph.js"):
            found = re.findall(r"\?v=([0-9a-z]+)", (root / rel).read_text(encoding="utf-8"))
            self.assertTrue(found, rel)
            versions.update(found)
        self.assertEqual(len(versions), 1, f"modules would load against each other's stale copies: {versions}")


class RegionAndReadabilityTests(unittest.TestCase):
    """Where on the page a label sits, and what counts as having read a page.
    Both come from the 2026-09-06 live run: five sites' listings came from
    site-wide menus, and www.hud.gov/about served a .gov banner and a footer
    around no body and was recorded as read fifteen times."""

    BANNER = ("<section class='usa-banner'><p>An official website of the United States government. Here's how you "
              "know: official websites use .gov; secure .gov websites use HTTPS. A lock or https:// means you've safely "
              "connected to the .gov website. Share sensitive information only on official, secure websites.</p></section>")
    FOOTER = ("<footer><p>U.S. Department of Housing and Urban Development, 451 7th Street S.W., Washington, DC 20410. "
              "Telephone: (202) 708-1112. TTY: (202) 708-1455. Find the address of the HUD office near you. "
              "Privacy policy, accessibility, FOIA, No FEAR Act, Inspector General, USA.gov, Web management.</p></footer>")

    def test_a_shell_of_banner_and_footer_is_not_a_page_anyone_read(self) -> None:
        html = "<html><body>" + self.BANNER + "<header><nav><a href='/'>Home</a></nav></header><main></main>" + self.FOOTER + "</body></html>"
        page = parse_page(html)
        self.assertGreater(sum(len(f) for f in page.fragments), MIN_READABLE_CHARS, "the old floor would have passed it")
        self.assertEqual(page.content_chars, 0)
        self.assertFalse(page.readable)
        record = verify_node({"id": "hud-x", "name": "Office of Housing"}, ["https://www.hud.gov/about"], fetch=lambda u: html, is_own_page=True)
        self.assertEqual(record["status"], FETCH_FAILED)
        self.assertEqual(record["failures"][0]["reason"], "no_readable_text")
        self.assertEqual(record["failures"][0]["contentChars"], 0)
        self.assertIsNone(verify_placement({"id": "hud-x", "name": "Office of Housing"}, "exec-dept-hud", ["https://www.hud.gov/about"], fetch=lambda u: html),
                          "read-and-not-listed may not be said of a page nobody read")

    def test_a_label_in_the_site_chrome_still_counts_and_says_where_it_sat(self) -> None:
        nav_only = "<html><body><header><nav><ul><li><a href='/bureaus/bep'>Bureau of Engraving and Printing</a></li></ul></nav></header><main><div id='app'></div></main></body></html>"
        page = parse_page(nav_only)
        self.assertFalse(page.readable)
        self.assertEqual(find_label_region("Bureau of Engraving & Printing (BEP)", page), ("Bureau of Engraving and Printing", REGION_NAVIGATION))
        block = verify_placement({"id": "bep", "name": "Bureau of Engraving & Printing (BEP)"}, "exec-dept-treasury",
                                 ["https://home.treasury.gov/about"], fetch=lambda u: nav_only, now="2026-09-08T00:00:00+00:00")
        self.assertEqual((block["status"], block["matchedIn"]), (PLACEMENT_LISTED, REGION_NAVIGATION))
        record = verify_node({"id": "bep", "name": "Bureau of Engraving & Printing (BEP)"}, ["https://home.treasury.gov/about"], fetch=lambda u: nav_only, is_own_page=False)
        self.assertEqual(record["status"], CONFIRMED)
        self.assertEqual(record["sources"][0]["matchedIn"], REGION_NAVIGATION)

    def test_body_content_is_recorded_as_content_and_wins_over_a_menu(self) -> None:
        html = ("<html><body><nav role='navigation'><a href='/x'>Office of Water</a></nav>"
                "<main><h2>Office of Water</h2><p>" + ("filler " * 90) + "</p></main></body></html>")
        page = parse_page(html)
        self.assertTrue(page.readable)
        self.assertEqual(page.regions[page.fragments.index("Office of Water")], REGION_NAVIGATION, "first in document order is the nav link")
        # Both regions carry the label; the record keeps the first match (nav) but
        # apply_evidence_to_tree publishes the strongest region across sources.
        tree = json.loads(json.dumps(BASE))
        apply_evidence_to_tree(tree, {"doe-science": {
            "status": CONFIRMED, "checkedAt": "2026-09-08T00:00:00+00:00", "method": METHOD_OWN_PAGE, "siteFrom": "doe-science",
            "sources": [{"url": "https://www.energy.gov/science", "matchedText": "Office of Science", "matchedIn": REGION_NAVIGATION},
                        {"url": "https://www.energy.gov/science/about", "matchedText": "Office of Science", "matchedIn": REGION_CONTENT}]}})
        self.assertEqual(index_tree(tree)[0]["doe-science"]["verificationMatchedIn"], REGION_CONTENT)
        stamped = {"status": PLACEMENT_LISTED, "parentId": "exec-dept-doe", "url": "https://www.energy.gov/", "matchedText": "Office of Science",
                   "matchedIn": REGION_NAVIGATION, "checkedAt": "2026-09-08T00:00:00+00:00"}
        apply_evidence_to_tree(tree, {"doe-science": {"status": PLACEMENT_ONLY, "checkedAt": "2026-09-08", "placement": stamped}})
        science = index_tree(tree)[0]["doe-science"]
        self.assertEqual(science["placementMatchedIn"], REGION_NAVIGATION)
        # The own-page record is withdrawn; the still-listed placement now
        # supplies the parent-page method, and the region it carries is the
        # placement's (navigation), not the withdrawn record's (content).
        self.assertEqual(science["verificationMethod"], METHOD_PARENT_PAGE)
        self.assertEqual(science["verificationMatchedIn"], REGION_NAVIGATION, "re-stamped from the placement, not carried from the withdrawn record")
        apply_evidence_to_tree(tree, {})
        self.assertNotIn("placementMatchedIn", index_tree(tree)[0]["doe-science"])
        self.assertNotIn("verificationMethod", index_tree(tree)[0]["doe-science"])

    def test_a_logo_naming_the_agency_withholds_the_negative_and_confirms_nothing(self) -> None:
        for markup in (
            "<img src='/logo.png' alt='Central Intelligence Agency'>",
            "<svg role='img'><title>Central Intelligence Agency</title><path d='M0 0'/></svg>",
        ):
            with self.subTest(markup=markup[:20]):
                html = "<html><body><header>" + markup + "</header><main><h1>About Us</h1><p>" + ("We collect foreign intelligence. " * 20) + "</p></main></body></html>"
                page = parse_page(html)
                self.assertNotIn("Central Intelligence Agency", page.fragments, "never a label")
                self.assertIn("Central Intelligence Agency", page.loose_fragments)
                record = verify_node({"id": "cia", "name": "Central Intelligence Agency (CIA)"}, ["https://www.cia.gov/about/"], fetch=lambda u: html, is_own_page=True)
                self.assertEqual((record["status"], record["reason"]), (INCONCLUSIVE, REASON_NAMED_NOT_LABELLED))
                self.assertNotIn("sources", record)

    def test_the_regions_are_the_only_two_the_gate_accepts(self) -> None:
        self.assertEqual(set(KNOWN_REGIONS), {"navigation", "content"})


class AnAuditableNegativeTests(unittest.TestCase):
    """A negative claim must name the page it was checked against. Every
    positive on this site carries its URL; a "its official page does not
    name it" that names no page is a claim a reader cannot check, and the
    panel printed exactly that until 2026-09-08."""

    def _tree(self):
        return json.loads(json.dumps(BASE))

    def _record(self, **kw):
        base = {"status": NOT_FOUND, "checkedAt": "2026-09-03T12:00:00+00:00", "siteFrom": "doe-nnsa",
                "failures": [{"url": "https://www.energy.gov/nnsa", "reason": "name_not_labelled_on_page"}]}
        base.update(kw)
        return base

    def test_a_published_negative_names_the_page_and_the_date(self) -> None:
        tree = self._tree()
        apply_evidence_to_tree(tree, {"doe-nnsa": self._record()})
        node = index_tree(tree)[0]["doe-nnsa"]
        self.assertEqual(node["verificationFailure"], NOT_FOUND)
        self.assertEqual(node["verificationFailureSource"], {
            "source": "own_official_page", "url": "https://www.energy.gov/nnsa",
            "urlsRead": ["https://www.energy.gov/nnsa"], "checkedAt": "2026-03-09T12:00:00+00:00".replace("2026-03-09", "2026-09-03"),
        })
        self.assertFalse(node.get("sourceUrls"), "the page read is the subject of the check, never a source")

    def test_a_negative_that_cannot_name_a_page_is_not_published_at_all(self) -> None:
        tree = self._tree()
        untouched = index_tree(self._tree())[0]["doe-nnsa"]
        stats = apply_evidence_to_tree(tree, {"doe-nnsa": self._record(failures=[])})
        node = index_tree(tree)[0]["doe-nnsa"]
        self.assertEqual(stats["not_found_without_a_page"], 1)
        self.assertEqual(stats[NOT_FOUND], 1, "still counted; just not published")
        self.assertEqual(node, untouched)

    def test_only_the_pages_that_failed_to_label_are_named(self) -> None:
        """A 404 and a robots refusal are not pages that "did not name it"."""
        tree = self._tree()
        apply_evidence_to_tree(tree, {"doe-nnsa": self._record(failures=[
            {"url": "https://www.energy.gov/gone", "reason": "HTTPError: 404"},
            {"url": "https://www.energy.gov/nnsa", "reason": "name_not_labelled_on_page"},
            {"url": "https://www.energy.gov/blocked", "reason": "robots.txt disallows /blocked"},
        ])})
        node = index_tree(tree)[0]["doe-nnsa"]
        self.assertEqual(node["verificationFailureSource"]["urlsRead"], ["https://www.energy.gov/nnsa"])

    def test_the_gate_refuses_a_negative_without_a_page_or_with_a_future_date(self) -> None:
        tmp = TEST_TMP_ROOT / f"negative-gate-{uuid.uuid4().hex}"
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            base = tmp / "base.json"; base.write_text(json.dumps(BASE), encoding="utf-8")
            evidence_path = tmp / "evidence.json"
            evidence_path.write_text(json.dumps({"nodes": {"doe-nnsa": self._record()}}), encoding="utf-8")
            result = build_graph(
                [{"nodes": [], "edges": [], "budgetSummary": {"government_total_outlay_amount": 1_000_000, "record_date": "2026-06-30"}}],
                base_graph_path=base, graph_output_path=tmp / "graph.json", nodes_output_path=tmp / "n.json",
                edges_output_path=tmp / "e.json", validity_report_output_path=tmp / "v.json",
                reuse_existing_graph_payload=False, enforce_export_gate=True, evidence_path=evidence_path,
                sites_path=None, directory_evidence_path=None,
            )
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(gate_main(["gate", str(result.graph_path)]), 0, out.getvalue())
            graph = json.loads(result.graph_path.read_text(encoding="utf-8"))
            for name, mutate in {
                "no page named": lambda n: n.pop("verificationFailureSource"),
                "an unofficial page": lambda n: n["verificationFailureSource"].__setitem__("url", "https://example.com/x"),
                "a future check": lambda n: n["verificationFailureSource"].__setitem__("checkedAt", "2999-01-01T00:00:00+00:00"),
            }.items():
                with self.subTest(case=name):
                    corrupted = json.loads(json.dumps(graph))
                    mutate(index_tree(corrupted)[0]["doe-nnsa"])
                    path = tmp / f"{uuid.uuid4().hex}.json"
                    path.write_text(json.dumps(corrupted), encoding="utf-8")
                    out = io.StringIO()
                    with redirect_stdout(out):
                        self.assertEqual(gate_main(["gate", str(path)]), 1, f"{name}:\n{out.getvalue()}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class CountLabelFloorTests(unittest.TestCase):
    """A name containing a number is not the same thing as a name counting.

    `uncheckable_reason` refused any name with a digit in it as a
    `curated_count_label`, which is a claim about the NAME -- that it could
    never be a label on any page -- and it was false of 268 nodes. The eleven
    `U.S. Court of Appeals for the Nth Circuit` have real pages on
    `caN.uscourts.gov` and were never fetched; so do nineteen `VISN N`
    networks, `K-9 Unit`, the Joint Staff's `J3`, `Army G-2`, `OPNAV N2/N6`
    and `AF/A5`. The first live probe pass surfaced it.

    Both directions are pinned, because a floor that lets a real count label
    through is the failure the old rule was over-correcting for.
    """

    COUNTS = (
        "Regional Director — 10 Regions",
        "Regional Administrator — 10 FEMA Regions",
        "All 94 District Courts — Standard Structure",
        "18 VA Integrated Service Networks (VISNs)",
        "Special Agent in Charge — 25 Field Divisions",
        "Port Director — 328 Ports of Entry",
        "County Executive Director — ~2,100 county offices",
        "State Conservationist — 50 states",
        "Individual Senator Offices (100)",
        "Mission Teams (15)",
        "Other Independent Agencies (25+)",
    )
    NAMES = (
        "U.S. Court of Appeals for the 9th Circuit",
        "U.S. Court of Appeals for the 1st Circuit",
        "VISN 1 — New England",
        "VISN 21 — Sierra Pacific",
        "K-9 Unit",
        "J3 — Director for Operations",
        "Army G-2 (Intelligence)",
        "OPNAV N2/N6 (Intelligence/Communications)",
        "AF/A5 (Strategy & Planning)",
        "Chief Judge, 10th Circuit",
    )

    def test_a_name_that_counts_things_is_still_refused(self) -> None:
        for name in self.COUNTS:
            with self.subTest(name=name):
                self.assertEqual(
                    evidence.uncheckable_reason(name), "curated_count_label",
                    "a count the graph wrote itself would be fetched and could never match")

    def test_a_name_that_merely_contains_a_number_is_checked(self) -> None:
        for name in self.NAMES:
            with self.subTest(name=name):
                self.assertIsNone(
                    evidence.uncheckable_reason(name),
                    "a real unit with a number in its name was refused before any fetch")

    def test_the_discriminator_is_the_plural_after_the_number(self) -> None:
        self.assertTrue(evidence.states_a_count_in_prose("Regional Director — 10 Regions"))
        # Same words, no number: nothing to count.
        self.assertFalse(evidence.states_a_count_in_prose("Regional Director — Regions"))
        # A number that ends its own segment is part of a name, not a count.
        self.assertFalse(evidence.states_a_count_in_prose("VISN 1 — New England"))
        # Ordinals are not cardinals.
        self.assertFalse(evidence.states_a_count_in_prose("9th Circuit Courts"))

    def test_the_segment_boundary_is_why_visn_survives(self) -> None:
        """Without splitting on the dash, "VISN 1 — New England Networks"
        would read as a count of networks. The graph's convention is
        `<name> — <qualifier>`, so a count and the thing it counts always sit
        on the same side."""
        self.assertFalse(evidence.states_a_count_in_prose("VISN 1 — New England Networks"))
        self.assertTrue(evidence.states_a_count_in_prose("New England — 1 Networks"))

    def test_a_bracketed_qualifier_is_a_segment_of_its_own(self) -> None:
        """A number outside a bracket does not count the words inside it.

        EPA's own wording for its eighth region is "EPA Region 8 (Mountains
        and Plains)". Read as one segment that is "8 ... Mountains", a count
        of mountains, and the name is refused before any fetch -- so EPA's
        own qualifier could not be proposed as the node's name at all. The
        bracket is a qualifier exactly as the dashed tail is, and
        `canonical_name_key` drops it either way, so it is never matched
        against a page.
        """
        self.assertFalse(evidence.states_a_count_in_prose("EPA Region 8 (Mountains and Plains)"))
        self.assertIsNone(evidence.uncheckable_reason("EPA Region 8 (Mountains and Plains)"))
        self.assertFalse(evidence.states_a_count_in_prose("EPA Region 9 (Pacific Southwest)"))

    def test_a_count_inside_the_bracket_still_counts(self) -> None:
        """The other direction: the bracket is a segment, not a blind spot.

        Where the number and the thing it counts are BOTH inside it, the name
        states a count and is still refused -- and the common curated form,
        the number alone in the bracket, stays refused by COUNT_LABEL_PATTERN.
        """
        self.assertTrue(evidence.states_a_count_in_prose("Regional Offices (10 Regions)"))
        self.assertEqual(evidence.uncheckable_reason("Regional Offices (10 Regions)"), "curated_count_label")
        self.assertEqual(evidence.uncheckable_reason("Individual Senator Offices (100)"), "curated_count_label")

class DrupalMastheadIsChromeTests(unittest.TestCase):
    """acl.gov wraps its logo lockup in <div class="main-header" role="region">;
    neither token was on the chrome lists, so 'ACL Administration for Community
    Living' surfaced as a CONTENT label and nearly became a rename. Chrome
    detection only ever demotes a label, so this is a tightening."""
    def test_a_main_header_label_is_navigation_not_content(self):
        from data_pipeline.verification.evidence import parse_page, REGION_NAVIGATION
        page = parse_page('<html><body><div class="main-header" role="region"><a href="/">ACL Administration for Community Living</a></div><main><h1>About ACL</h1><p>' + 'x ' * 300 + '</p></main></body></html>')
        regions = dict(zip(page.fragments, page.regions))
        self.assertEqual(regions.get("ACL Administration for Community Living"), REGION_NAVIGATION)
        self.assertEqual(regions.get("About ACL"), "content")

