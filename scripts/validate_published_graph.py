#!/usr/bin/env python3
"""Release gate for the published graph.

Reads output/graph.json (or a path given as the first argument) and exits
nonzero if any node asserts more than its evidence supports. This runs over the
real artefact rather than a fixture, which is the only way it could have caught
the three validator failures of this week: each one produced a plausible number
and passed its own unit tests.

The gate never writes. Run it before every push that touches output/.
"""

from __future__ import annotations

import calendar
import hashlib
import io
import json
import re
from datetime import datetime, timezone
import sys
import zipfile
import zlib
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GRAPH = PROJECT_ROOT / "output" / "graph.json"

EXPECTED_ROOT_ID = "the-constitution-of-the-united-states"
MAX_TOP_LEVEL_CHILDREN = 10
CHILD_SUM_TOLERANCE = 0.005  # 0.5%, for rounding in the apportionment cascade
SAMPLE_LIMIT = 20

# OPM's Salary Table No. 2026-EX, mirrored so the gate can check a published
# rate against the figure the table actually prints. The gate is stdlib-only
# and reads one file — it cannot parse the fixture — and without a mirror it
# could not tell $209,600 from $290,600 on any node. The mirror is pinned to
# the fetched page by tests/test_pay_tables.py, which parses
# tests/fixtures/opm/pay/executive_schedule_2026.html and asserts equality, so
# the two cannot drift apart silently. Same precedent as `position_title_keys`.
EXECUTIVE_SCHEDULE_TABLE = "Salary Table No. 2026-EX"
EXECUTIVE_SCHEDULE_RATES = {
    "I": 253_100.0,
    "II": 228_000.0,
    "III": 209_600.0,
    "IV": 197_200.0,
    "V": 184_900.0,
}
#: node id -> (the title 5 U.S.C. 5312-5316 prints, its level, its section,
#: and the organisation it was scoped to, or None when the node's whole name
#: is the statutory title).
#: Keyed by node id for the reason STATUTORY_PAY_NODE_TIERS established and
#: more sharply still: FIFTEEN of these nodes are priced at Level I and carry
#: the identical $253,100, so a record moved from the Secretary of Agriculture
#: to the Secretary of Commerce would keep a correct figure, a correct rate
#: text, a correct citation and a real statutory title. Only a check tied to
#: the node's own identity catches it. The statute's own words are mirrored
#: too, because the panel prints them as the Code's: a published title the
#: statute does not carry is a fabricated quotation attributed to Congress.
#: tests/test_statutory_schedule.py parses the committed sections and asserts
#: this mirror equals what they print, so the two cannot drift.
US_CODE_EXECUTIVE_SCHEDULE = {
    'exec-dept-defense-af-secretary-of-the-air-force': ('Secretary of the Air Force', 'II', '5313', None),
    'exec-dept-defense-af-under-secretary-of-the-air-force': ('Under Secretary of the Air Force', 'III', '5314', None),
    'exec-dept-defense-agency-nsa-deputy-director-national-security-agency-nsa': ('Deputy Director, National Security Agency', 'V', '5316', None),
    'exec-dept-defense-army-secretary-of-the-army': ('Secretary of the Army', 'II', '5313', None),
    'exec-dept-defense-army-under-secretary-of-the-army': ('Under Secretary of the Army', 'III', '5314', None),
    'exec-dept-defense-deputy-secretary-of-defense': ('Deputy Secretary of Defense', 'II', '5313', None),
    'exec-dept-defense-general-counsel': ('General Counsel of the Department of Defense', 'IV', '5315', 'exec-dept-defense'),
    'exec-dept-defense-navy-secretary-of-the-navy': ('Secretary of the Navy', 'II', '5313', None),
    'exec-dept-defense-navy-under-secretary-of-the-navy': ('Under Secretary of the Navy', 'III', '5314', None),
    'exec-dept-defense-secretary-of-defense': ('Secretary of Defense', 'I', '5312', None),
    'exec-dept-dhs-chief-financial-officer': ('Chief Financial Officer, Department of Homeland Security', 'IV', '5315', 'exec-dept-dhs'),
    'exec-dept-dhs-chief-information-officer': ('Chief Information Officer, Department of Homeland Security', 'IV', '5315', 'exec-dept-dhs'),
    'exec-dept-dhs-general-counsel': ('General Counsel, Department of Homeland Security', 'IV', '5315', 'exec-dept-dhs'),
    'exec-dept-dhs-tsa-deputy-administrator': ('Deputy Administrator, Transportation Security Administration', 'III', '5314', 'exec-dept-dhs-tsa'),
    'exec-dept-doc-chief-financial-officer': ('Chief Financial Officer, Department of Commerce', 'IV', '5315', 'exec-dept-doc'),
    'exec-dept-doc-chief-information-officer': ('Chief Information Officer, Department of Commerce', 'IV', '5315', 'exec-dept-doc'),
    'exec-dept-doc-general-counsel': ('General Counsel of the Department of Commerce', 'IV', '5315', 'exec-dept-doc'),
    'exec-dept-doc-secretary-of-department-of-commerce': ('Secretary of Commerce', 'I', '5312', None),
    'exec-dept-doe-chief-financial-officer': ('Chief Financial Officer, Department of Energy', 'IV', '5315', 'exec-dept-doe'),
    'exec-dept-doe-chief-information-officer': ('Chief Information Officer, Department of Energy', 'IV', '5315', 'exec-dept-doe'),
    'exec-dept-doe-deputy-secretary-of-department-of-energy-doe': ('Deputy Secretary of Energy', 'II', '5313', None),
    'exec-dept-doe-general-counsel': ('General Counsel of the Department of Energy', 'IV', '5315', 'exec-dept-doe'),
    'exec-dept-doe-nnsa-principal-deputy-administrator': ('Principal Deputy Administrator, National Nuclear Security Administration', 'IV', '5315', 'exec-dept-doe-nnsa'),
    'exec-dept-doe-secretary-of-department-of-energy-doe': ('Secretary of Energy', 'I', '5312', None),
    'exec-dept-doi-chief-financial-officer': ('Chief Financial Officer, Department of the Interior', 'IV', '5315', 'exec-dept-doi'),
    'exec-dept-doi-chief-information-officer': ('Chief Information Officer, Department of the Interior', 'IV', '5315', 'exec-dept-doi'),
    'exec-dept-doi-deputy-secretary-of-department-of-the-interior-doi': ('Deputy Secretary of the Interior', 'II', '5313', None),
    'exec-dept-doi-secretary-of-department-of-the-interior-doi': ('Secretary of the Interior', 'I', '5312', None),
    'exec-dept-doj-chief-financial-officer': ('Chief Financial Officer, Department of Justice', 'IV', '5315', 'exec-dept-doj'),
    'exec-dept-doj-chief-information-officer': ('Chief Information Officer, Department of Justice', 'IV', '5315', 'exec-dept-doj'),
    'exec-dept-doj-deputy-secretary-of-department-of-justice-doj': ('Deputy Attorney General', 'II', '5313', None),
    'exec-dept-doj-secretary-of-department-of-justice-doj': ('Attorney General', 'I', '5312', None),
    'exec-dept-doj-solicitor-solicitor-general-of-the-united-states': ('Solicitor General of the United States', 'III', '5314', None),
    'exec-dept-dol-chief-financial-officer': ('Chief Financial Officer, Department of Labor', 'IV', '5315', 'exec-dept-dol'),
    'exec-dept-dol-chief-information-officer': ('Chief Information Officer, Department of Labor', 'IV', '5315', 'exec-dept-dol'),
    'exec-dept-dol-deputy-secretary-of-department-of-labor-dol': ('Deputy Secretary of Labor', 'II', '5313', None),
    'exec-dept-dol-secretary-of-department-of-labor-dol': ('Secretary of Labor', 'I', '5312', None),
    'exec-dept-dot-chief-financial-officer': ('Chief Financial Officer, Department of Transportation', 'IV', '5315', 'exec-dept-dot'),
    'exec-dept-dot-chief-information-officer': ('Chief Information Officer, Department of Transportation', 'IV', '5315', 'exec-dept-dot'),
    'exec-dept-dot-deputy-secretary-of-department-of-transportation-dot': ('Deputy Secretary of Transportation', 'II', '5313', None),
    'exec-dept-dot-faa-deputy-administrator': ('Deputy Administrator, Federal Aviation Administration', 'IV', '5315', 'exec-dept-dot-faa'),
    'exec-dept-dot-general-counsel': ('General Counsel, Department of Transportation', 'IV', '5315', 'exec-dept-dot'),
    'exec-dept-dot-secretary-of-department-of-transportation-dot': ('Secretary of Transportation', 'I', '5312', None),
    'exec-dept-ed-chief-financial-officer': ('Chief Financial Officer, Department of Education', 'IV', '5315', 'exec-dept-ed'),
    'exec-dept-ed-chief-information-officer': ('Chief Information Officer, Department of Education', 'IV', '5315', 'exec-dept-ed'),
    'exec-dept-ed-deputy-secretary-of-department-of-education': ('Deputy Secretary of Education', 'II', '5313', None),
    'exec-dept-ed-general-counsel': ('General Counsel, Department of Education', 'IV', '5315', 'exec-dept-ed'),
    'exec-dept-ed-secretary-of-department-of-education': ('Secretary of Education', 'I', '5312', None),
    'exec-dept-hhs-chief-financial-officer': ('Chief Financial Officer, Department of Health and Human Services', 'IV', '5315', 'exec-dept-hhs'),
    'exec-dept-hhs-chief-information-officer': ('Chief Information Officer, Department of Health and Human Services', 'IV', '5315', 'exec-dept-hhs'),
    'exec-dept-hhs-deputy-secretary-of-department-of-health-human-services-hhs': ('Deputy Secretary of Health and Human Services', 'II', '5313', None),
    'exec-dept-hhs-general-counsel': ('General Counsel of the Department of Health and Human Services', 'IV', '5315', 'exec-dept-hhs'),
    'exec-dept-hhs-secretary-of-department-of-health-human-services-hhs': ('Secretary of Health and Human Services', 'I', '5312', None),
    'exec-dept-hud-chief-financial-officer': ('Chief Financial Officer, Department of Housing and Urban Development', 'IV', '5315', 'exec-dept-hud'),
    'exec-dept-hud-chief-information-officer': ('Chief Information Officer, Department of Housing and Urban Development', 'IV', '5315', 'exec-dept-hud'),
    'exec-dept-hud-deputy-secretary-of-department-of-housing-urban-development-hud': ('Deputy Secretary of Housing and Urban Development', 'II', '5313', None),
    'exec-dept-hud-general-counsel': ('General Counsel of the Department of Housing and Urban Development', 'IV', '5315', 'exec-dept-hud'),
    'exec-dept-hud-secretary-of-department-of-housing-urban-development-hud': ('Secretary of Housing and Urban Development', 'I', '5312', None),
    'exec-dept-state-chief-financial-officer': ('Chief Financial Officer, Department of State', 'IV', '5315', 'exec-dept-state'),
    'exec-dept-state-chief-information-officer': ('Chief Information Officer, Department of State', 'IV', '5315', 'exec-dept-state'),
    'exec-dept-state-deputy-secretary-of-department-of-state': ('Deputy Secretary of State', 'II', '5313', None),
    'exec-dept-state-secretary-of-department-of-state': ('Secretary of State', 'I', '5312', None),
    'exec-dept-treasury-chief-financial-officer': ('Chief Financial Officer, Department of the Treasury', 'IV', '5315', 'exec-dept-treasury'),
    'exec-dept-treasury-chief-information-officer': ('Chief Information Officer, Department of the Treasury', 'IV', '5315', 'exec-dept-treasury'),
    'exec-dept-treasury-deputy-secretary-of-department-of-the-treasury': ('Deputy Secretary of the Treasury', 'II', '5313', None),
    'exec-dept-treasury-general-counsel': ('General Counsel of the Department of the Treasury', 'IV', '5315', 'exec-dept-treasury'),
    'exec-dept-treasury-occ-comptroller-of-the-currency': ('Comptroller of the Currency', 'III', '5314', None),
    'exec-dept-treasury-secretary-of-department-of-the-treasury': ('Secretary of the Treasury', 'I', '5312', None),
    'exec-dept-usda-chief-financial-officer': ('Chief Financial Officer, Department of Agriculture', 'IV', '5315', 'exec-dept-usda'),
    'exec-dept-usda-chief-information-officer': ('Chief Information Officer, Department of Agriculture', 'IV', '5315', 'exec-dept-usda'),
    'exec-dept-usda-deputy-secretary-of-department-of-agriculture-usda': ('Deputy Secretary of Agriculture', 'II', '5313', None),
    'exec-dept-usda-general-counsel': ('General Counsel of the Department of Agriculture', 'IV', '5315', 'exec-dept-usda'),
    'exec-dept-usda-secretary-of-department-of-agriculture-usda': ('Secretary of Agriculture', 'I', '5312', None),
    'exec-dept-va-bva-chairman-board-of-veterans-appeals': ("Chairman, Board of Veterans' Appeals", 'IV', '5315', None),
    'exec-dept-va-chief-financial-officer': ('Chief Financial Officer, Department of Veterans Affairs', 'IV', '5315', 'exec-dept-va'),
    'exec-dept-va-chief-information-officer': ('Chief Information Officer, Department of Veterans Affairs', 'IV', '5315', 'exec-dept-va'),
    'exec-dept-va-deputy-secretary-of-department-of-veterans-affairs-va': ('Deputy Secretary of Veterans Affairs', 'II', '5313', None),
    'exec-dept-va-general-counsel': ('General Counsel, Department of Veterans Affairs', 'IV', '5315', 'exec-dept-va'),
    'exec-dept-va-secretary-of-department-of-veterans-affairs-va': ('Secretary of Veterans Affairs', 'I', '5312', None),
    'exec-eop-omb-deputy-director-for-management': ('Deputy Director for Management, Office of Management and Budget', 'II', '5313', 'exec-eop-omb'),
    'exec-eop-ustr-chief-agricultural-negotiator': ('Chief Agricultural Negotiator, Office of the United States Trade Representative', 'III', '5314', 'exec-eop-ustr'),
    'exec-eop-ustr-u-s-trade-representative-ambassador': ('United States Trade Representative', 'I', '5312', None),
    'exec-ind-cia-general-counsel': ('General Counsel of the Central Intelligence Agency', 'IV', '5315', 'exec-ind-cia'),
    'exec-ind-epa-chief-financial-officer': ('Chief Financial Officer, Environmental Protection Agency', 'IV', '5315', 'exec-ind-epa'),
    'exec-ind-epa-chief-information-officer': ('Chief Information Officer, Environmental Protection Agency', 'IV', '5315', 'exec-ind-epa'),
    'exec-ind-epa-deputy-administrator': ('Deputy Administrator of the Environmental Protection Agency', 'III', '5314', 'exec-ind-epa'),
    'exec-ind-misc-equal-employment-opportunity-commission-eeoc-general-counsel': ('General Counsel of the Equal Employment Opportunity Commission', 'V', '5316', 'exec-ind-misc-equal-employment-opportunity-commission-eeoc'),
    'exec-ind-misc-national-labor-relations-board-nlrb-independent-general-counsel': ('General Counsel of the National Labor Relations Board', 'IV', '5315', 'exec-ind-misc-national-labor-relations-board-nlrb-independent'),
    'exec-ind-nasa-associate-administrator': ('Associate Administrator of the National Aeronautics and Space Administration', 'IV', '5315', 'exec-ind-nasa'),
    'exec-ind-nasa-chief-financial-officer': ('Chief Financial Officer, National Aeronautics and Space Administration', 'IV', '5315', 'exec-ind-nasa'),
    'exec-ind-nasa-chief-information-officer': ('Chief Information Officer, National Aeronautics and Space Administration', 'IV', '5315', 'exec-ind-nasa'),
    'exec-ind-nasa-deputy-administrator': ('Deputy Administrator of the National Aeronautics and Space Administration', 'III', '5314', 'exec-ind-nasa'),
    'exec-ind-nasa-general-counsel': ('General Counsel of the National Aeronautics and Space Administration', 'V', '5316', 'exec-ind-nasa'),
    'exec-ind-nsf-chief-information-officer': ('Chief Information Officer, National Science Foundation', 'IV', '5315', 'exec-ind-nsf'),
    'exec-ind-opm-chief-information-officer': ('Chief Information Officer, Office of Personnel Management', 'IV', '5315', 'exec-ind-opm'),
    'exec-ind-opm-deputy-director': ('Deputy Director of the Office of Personnel Management', 'III', '5314', 'exec-ind-opm'),
    'exec-ind-sba-deputy-administrator': ('Deputy Administrator of the Small Business Administration', 'IV', '5315', 'exec-ind-sba'),
    'exec-regulatory-nrc-executive-director-for-operations': ('Executive Director for Operations, Nuclear Regulatory Commission', 'IV', '5315', 'exec-regulatory-nrc'),
    'exec-regulatory-nrc-general-counsel': ('General Counsel of the Nuclear Regulatory Commission', 'V', '5316', 'exec-regulatory-nrc'),
}
US_CODE_SECTIONS = ("5312", "5313", "5314", "5315", "5316")
US_CODE_HOST = "uscode.house.gov"

# The third route into positionSchedulePay: a REVIEWED identification. Neither
# matcher can make these -- "Chair, Board of Governors" is not equal to the
# Code's "Chairman, Board of Governors of the Federal Reserve System", and the
# two Vice Chairs are placed by a title that never names them ("Members,
# Board of Governors ...", §5313). What makes a Vice Chairman a member is a
# SECOND statute, 12 U.S.C. 242, and the row carries the sentence of it that
# says so. Mirrored by node id with the name each row was written against and
# the basis quote, and pinned equal to `statutory_schedule.REVIEWED_TITLE_ROWS`
# by tests/test_statutory_schedule.py. The gate recomputes the basis fixture's
# digest and re-finds the quote in the section's OPERATIVE text with its own
# stdlib cut -- a quote found only beneath the law, in the publisher's notes,
# is refused for the reason the CAVC's repealed subsection taught.
US_CODE_SCHEDULE_METHOD = "level_assigned_by_5_usc_5312_5316"
US_CODE_SCHEDULE_SCOPED_METHOD = "level_assigned_by_5_usc_5312_5316_to_this_post_in_this_organisation"
US_CODE_REVIEWED_METHOD = (
    "level_assigned_by_5_usc_5312_5316_to_the_office_a_second_statute_identifies_this_post_as"
)
US_CODE_BASIS_FIXTURE_DIR = PROJECT_ROOT / "tests" / "fixtures" / "uscode"
#: Mirrors statutory_schedule.CLASS_TITLE_PREFIX: the only title shape a
#: class-title row may cite.
US_CODE_CLASS_TITLE_PREFIX = "Members, "
#: node id -> (node name the row was written against, statutory title, level,
#: section, basis citation, basis fixture, the basis section's own sentence,
#: the reviewed basis in words -- printed by the panel as the reason the
#: figure applies, so it is a fabricated-reason channel unless mirrored --
#: and whether the row prices a BENCH from the Code's class title: True only
#: where the title is "Members, ..." and the node's name states "(×N)", and
#: the one thing that lets a positionSchedulePay block stay on a multi-post
#: node, with `holders`, instead of being stripped as one appointment's level)
#: A COUNTED class of offices, mirrored from `statutory_schedule.COUNTED_CLASSES`
#: and pinned equal to it by tests/test_counted_classes.py: which section
#: prints the class, the singular office a member's name must begin with,
#: the organisation every member must sit inside, the statute that composes
#: the class (or None), and the reviewed member ids with the sentence the
#: composing statute names the office by (or None). The Code's own count is
#: read off the title on every run and never written down.
#: The exporter's own "(×N)" reader, mirrored stdlib-only: what a node's name
#: says about how many posts it stands for.
US_CODE_STATED_MULTIPLICITY = re.compile(r"\(\s*[\u00d7x]\s*([^)]+?)\s*\)", re.IGNORECASE)
US_CODE_SECTIONS_LEVELS = {'5312': 'I', '5313': 'II', '5314': 'III', '5315': 'IV', '5316': 'V'}
US_CODE_COUNTED_METHOD = 'level_assigned_by_5_usc_5312_5316_to_a_counted_class_of_offices_this_post_is_one_of'
US_CODE_COUNTED_CLASS_SEPARATORS = (', ', ' for ', ' of the ', ' of ', ' — ', ' / ', ' - ')
US_CODE_COUNTED_CLASSES = {
    'Assistant Attorneys General (11)': {
        "section": '5315', "singular": 'Assistant Attorney General', "scopeId": 'exec-dept-doj',
        "departmentWords": (),
        "composition": ('28 U.S.C. 506', 'aag_28_usc_506.html',
                        'The President shall appoint, by and with the advice and consent of the Senate, 11 Assistant Attorneys General, who shall assist the Attorney General in the performance of his duties.'),
        "basis": "5 U.S.C. 5315 places the eleven Assistant Attorneys General at Level IV as a class and names none of them; 28 U.S.C. 506 creates the eleven offices; each of these nodes is named as the Assistant Attorney General heading one of the Department's litigating divisions",
        "members": {
            'exec-dept-doj-div-antitrust-assistant-attorney-general-antitrust-division': None,
            'exec-dept-doj-div-civil-assistant-attorney-general-civil-division': None,
            'exec-dept-doj-div-civil-rights-assistant-attorney-general-civil-rights-division': None,
            'exec-dept-doj-div-criminal-assistant-attorney-general-criminal-division': None,
            'exec-dept-doj-div-enrd-assistant-attorney-general-environment-natural-resources-division': None,
            'exec-dept-doj-div-nsd-assistant-attorney-general-national-security-division': None,
            'exec-dept-doj-div-tax-assistant-attorney-general-tax-division': None,
        },
    },
    'Assistant Administrators, Environmental Protection Agency (8)': {
        "section": '5315', "singular": 'Assistant Administrator', "scopeId": 'exec-ind-epa',
        "departmentWords": (),
        "composition": None,
        "basis": "5 U.S.C. 5315 places the Agency's eight Assistant Administrators at Level IV as a class and names none of them (it also prints two of them under older office names, at the same level); no statute composing the class has been read here, so the record rests on the Code and the table alone; each node is named as the Assistant Administrator heading one of the Agency's national programme offices",
        "members": {
            'exec-ind-epa-office-of-air-radiation-oar-assistant-administrator-office-of-air-radiation': None,
            'exec-ind-epa-office-of-water-ow-assistant-administrator-office-of-water': None,
            'exec-ind-epa-office-of-land-emergency-management-olem-assistant-administrator-office-of-land-emergency-management': None,
            'exec-ind-epa-office-of-chemical-safety-pollution-prevention-ocspp-assistant-administrator-office-of-chemical-safety-pollution-prevention': None,
            'exec-ind-epa-office-of-research-development-ord-assistant-administrator-office-of-research-development': None,
            'exec-ind-epa-office-of-enforcement-compliance-assurance-oeca-assistant-administrator-office-of-enforcement-compliance-assurance': None,
            'exec-ind-epa-office-of-international-tribal-affairs-oita-assistant-administrator-office-of-international-tribal-affairs': None,
        },
    },
    'Assistant Secretaries of State (24)': {
        "section": '5315', "singular": 'Assistant Secretary', "scopeId": 'exec-dept-state',
        "departmentWords": ('State',),
        "composition": ('22 U.S.C. 2651a', 'state_22_usc_2651a.html',
                        'There shall be in the Department of State not more than 24 Assistant Secretaries of State who shall be compensated at the rate provided for at level IV of the Executive Schedule under section 5315 of title 5'),
        "basis": "5 U.S.C. 5315 places the Assistant Secretaries of State at Level IV as a class of not more than 24 (the section prints the class inside a longer paragraph naming four other officials, which the title parser sets aside, so the printed words are checked directly); 22 U.S.C. 2651a(c) composes the class at the same level and itself names eight of these bureaux' heads as Assistant Secretaries; each node is named as the Assistant Secretary heading one bureau",
        "members": {
            'exec-dept-state-bureau-of-african-affairs-assistant-secretary-bureau-of-african-affairs': 'The Assistant Secretary for African Affairs shall be the head of the Bureau of African Affairs.',
            'exec-dept-state-bureau-of-east-asian-pacific-affairs-assistant-secretary-bureau-of-east-asian-pacific-affairs': 'The Assistant Secretary for East Asian and Pacific Affairs shall be the head of the Bureau of East Asian and Pacific Affairs.',
            'exec-dept-state-bureau-of-european-eurasian-affairs-assistant-secretary-bureau-of-european-eurasian-affairs': 'The Assistant Secretary for European and Eurasian Affairs shall be the head of the Bureau of European and Eurasian Affairs.',
            'exec-dept-state-bureau-of-near-eastern-affairs-assistant-secretary-bureau-of-near-eastern-affairs': 'The Assistant Secretary for Near Eastern Affairs shall be the head of the Bureau of Near Eastern Affairs.',
            'exec-dept-state-bureau-of-south-central-asian-affairs-assistant-secretary-bureau-of-south-central-asian-affairs': 'The Assistant Secretary for South and Central Asian Affairs shall be the head of the Bureau of South and Central Asian Affairs.',
            'exec-dept-state-bureau-of-western-hemisphere-affairs-assistant-secretary-bureau-of-western-hemisphere-affairs': 'The Assistant Secretary for Western Hemisphere Affairs shall be the head of the Bureau of Western Hemisphere Affairs.',
            'exec-dept-state-bureau-of-international-organization-affairs-assistant-secretary-bureau-of-international-organization-affairs': 'The Assistant Secretary for International Organization Affairs shall be the head of the Bureau of International Organization Affairs.',
            'exec-dept-state-bureau-of-consular-affairs-assistant-secretary-bureau-of-consular-affairs': 'The Assistant Secretary for Consular Affairs shall be the head of the Bureau of Consular Affairs.',
            'exec-dept-state-bureau-of-arms-control-verification-compliance-assistant-secretary-bureau-of-arms-control-verification-compliance': None,
            'exec-dept-state-bureau-of-international-security-nonproliferation-assistant-secretary-bureau-of-international-security-nonproliferation': None,
            'exec-dept-state-bureau-of-political-military-affairs-assistant-secretary-bureau-of-political-military-affairs': None,
            'exec-dept-state-bureau-of-diplomatic-security-assistant-secretary-bureau-of-diplomatic-security': None,
            'exec-dept-state-bureau-of-global-public-affairs-assistant-secretary-bureau-of-global-public-affairs': None,
        },
    },
    'Assistant Secretaries of Labor (10)': {
        "section": '5315', "singular": 'Assistant Secretary', "scopeId": 'exec-dept-dol',
        "departmentWords": ('Labor',),
        "composition": ('29 U.S.C. 553', 'labor_29_usc_553.html',
                        'There are established in the Department of Labor nine offices of Assistant Secretary of Labor, which shall be filled by appointment by the President, by and with the advice and consent of the Senate.'),
        "basis": "5 U.S.C. 5315 places the Assistant Secretaries of Labor at Level IV as a class of ten (its paragraph goes on to name the one for Veterans' Employment and Training, which is why the title parser reads it as a single post and the printed words are checked directly); 29 U.S.C. 553 establishes nine of the offices and names the one for Occupational Safety and Health; each node is named as an Assistant Secretary heading one of the Department's agencies",
        "members": {
            'exec-dept-dol-osha-assistant-secretary-of-labor-for-occupational-safety-health': 'One of such Assistant Secretaries shall be an Assistant Secretary of Labor for Occupational Safety and Health.',
            'exec-dept-dol-eta-assistant-secretary-for-employment-training': None,
            'exec-dept-dol-ebsa-assistant-secretary-of-labor-for-ebsa': None,
        },
    },
    'Assistant Secretaries of Education (10)': {
        "section": '5315', "singular": 'Assistant Secretary', "scopeId": 'exec-dept-ed',
        "departmentWords": ('Education',),
        "composition": ('20 U.S.C. 3412', 'education_20_usc_3412.html',
                        'There shall be in the Department- (A) an Assistant Secretary for Elementary and Secondary Education; (B) an Assistant Secretary for Postsecondary Education; (C) an Assistant Secretary for Career, Technical, and Adult Education; (D) an Assistant Secretary for Special Education and Rehabilitative Services; (E) an Assistant Secretary for Civil Rights'),
        "basis": "5 U.S.C. 5315 places the Assistant Secretaries of Education at Level IV as a class of ten; 20 U.S.C. 3412(b) establishes the offices and names each of these two by title; each node is named as the Assistant Secretary heading one of the Department's principal offices",
        "members": {
            'exec-dept-ed-oese-assistant-secretary-for-oese': '(A) an Assistant Secretary for Elementary and Secondary Education',
            'exec-dept-ed-ocr-assistant-secretary-for-civil-rights': '(E) an Assistant Secretary for Civil Rights',
        },
    },
    'Assistant Secretaries of Housing and Urban Development (8)': {
        "section": '5315', "singular": 'Assistant Secretary', "scopeId": 'exec-dept-hud',
        "departmentWords": ('Housing and Urban Development', 'Housing & Urban Development', 'HUD'),
        "composition": ('42 U.S.C. 3533', 'hud_42_usc_3533.html',
                        'There shall be in the Department a Deputy Secretary, 7 Assistant Secretaries, and a General Counsel, who shall be appointed by the President by and with the advice and consent of the Senate'),
        "basis": "5 U.S.C. 5315 places the Assistant Secretaries of Housing and Urban Development at Level IV as a class of eight; 42 U.S.C. 3533(a) establishes seven Assistant Secretaries (the two documents disagree by one, and the Code's own count is the bound used here) and names the Federal Housing Commissioner as one of them; each node is named as the Assistant Secretary heading one of the Department's programme offices",
        "members": {
            'exec-dept-hud-fha-assistant-secretary-for-housing-fha-commissioner': 'There shall be in the Department a Federal Housing Commissioner, who shall be one of the Assistant Secretaries, who shall head a Federal Housing Administration within the Department',
            'exec-dept-hud-pih-assistant-secretary-for-public-indian-housing': None,
            'exec-dept-hud-cpd-assistant-secretary-for-community-planning-development': None,
            'exec-dept-hud-fheo-assistant-secretary-for-fair-housing-equal-opportunity': None,
        },
    },
    'Assistant Secretaries of Energy (8)': {
        "section": '5315', "singular": 'Assistant Secretary', "scopeId": 'exec-dept-doe',
        "departmentWords": ('Energy',),
        "composition": ('42 U.S.C. 7133', 'energy_42_usc_7133.html',
                        'There shall be in the Department 8 Assistant Secretaries, each of whom shall be appointed by the President, by and with the advice and consent of the Senate; who shall be compensated at the rate provided for at level IV of the Executive Schedule under section 5315 of title 5'),
        "basis": "5 U.S.C. 5315 places the Assistant Secretaries of Energy at Level IV as a class of eight; 42 U.S.C. 7133(a) establishes the eight at the same level and assigns their functions without naming the offices; each node is named as the Assistant Secretary heading one of the Department's programme offices",
        "members": {
            'exec-dept-doe-eere-assistant-secretary-eere': None,
            'exec-dept-doe-em-assistant-secretary-for-environmental-management': None,
        },
    },
    'Assistant Secretaries of Commerce (11)': {
        "section": '5315', "singular": 'Assistant Secretary', "scopeId": 'exec-dept-doc',
        "departmentWords": ('Commerce',),
        "composition": None,
        "basis": "5 U.S.C. 5315 places the Assistant Secretaries of Commerce at Level IV as a class of eleven and names none of them; no statute composing the class has been read here (15 U.S.C. 1506 was read and adds one office to those 'now provided for by law' without counting them), so the record rests on the Code and the table alone; each node is named as an Assistant Secretary heading one of the International Trade Administration's units",
        "members": {
            'exec-dept-doc-ita-assistant-secretary-global-markets': None,
            'exec-dept-doc-ita-assistant-secretary-enforcement-compliance': None,
        },
    },
    # 2026-10-07: the three Deputy USTRs, renamed to the Code's singular by
    # scripts/rename_posts_to_printed_titles.py; 19 U.S.C. 2171 is read from
    # govinfo, which is why the composing-URL check below accepts either host.
    'Deputy United States Trade Representatives (3)': {
        "section": '5314', "singular": 'Deputy United States Trade Representative', "scopeId": 'exec-eop-ustr',
        "departmentWords": (),
        "composition": ('19 U.S.C. 2171', 'ustr_19_usc_2171_govinfo2024.html',
                        'There shall be in the Office three Deputy United States Trade Representatives, one Chief Agricultural Negotiator, and one Chief Innovation and Intellectual Property Negotiator, who shall be appointed by the President, by and with the advice and consent of the Senate.'),
        "basis": "5 U.S.C. 5314 places the three Deputy United States Trade Representatives at Level III as a class and names none of them; 19 U.S.C. 2171(b)(2) establishes the three offices in the Office of the United States Trade Representative; each node is named as one Deputy United States Trade Representative, and the qualifier after the dash, which says which portfolio, is the graph's own and is not checked against any source",
        "members": {
            'exec-eop-ustr-deputy-ustr-wto-multilateral-affairs': None,
            'exec-eop-ustr-deputy-ustr-americas': None,
            'exec-eop-ustr-deputy-ustr-asia': None,
        },
    },
}
US_CODE_REVIEWED_IDENTIFICATIONS = {
    # The twelfth batch's Defense cluster (2026-10-06): the Department's
    # Chief Financial Officer is the Under Secretary of Defense (Comptroller)
    # by 10 U.S.C. 135(b). "Chief Financial Officer" names 81 nodes here, so
    # the row is keyed to the Department of Defense's node alone. The
    # Department's Chief Information Officer has no row: §5315 prints that
    # title with a proviso the module's parser refuses on length, and reading
    # the proviso would be reading law (CURATION.md §19.20).
    "exec-dept-defense-chief-financial-officer": (
        "Chief Financial Officer",
        "Under Secretary of Defense (Comptroller)", "III", "5314",
        "10 U.S.C. 135", "dod_10_usc_135_govinfo2024.html",
        "The Under Secretary of Defense (Comptroller) is the agency Chief Financial Officer of the Department of Defense for the purposes of chapter 9 of title 31.",
        "the same office: 10 U.S.C. 135(b) makes the Under Secretary of Defense (Comptroller) the agency Chief Financial Officer of the Department of Defense for the purposes of chapter 9 of title 31, and 5 U.S.C. 5314 places the Under Secretary of Defense (Comptroller) at Level III; the Schedule's own history agrees -- 5 U.S.C. 5315's Amendments note records a 'Chief Financial Officer, Department of Defense' item inserted at Level IV by Pub. L. 101-576 (1990) and struck by Pub. L. 103-160 (1993), the Act whose entry in 5314's note inserted 'Comptroller of the Department of Defense' at Level III, renamed 'Under Secretary of Defense (Comptroller)' by Pub. L. 103-337 -- so the Department's CFO is the Under Secretary and not a Level IV officer of its own; 'Chief Financial Officer' is a stamped title this graph carries under 81 nodes, and this row is keyed to the Department of Defense's node alone",
        False,
    ),
    "exec-ind-misc-national-labor-relations-board-nlrb-independent-director-administrator-chair-national-labor-relations-board": (
        "Director / Administrator / Chair, National Labor Relations Board",
        "Chairman, National Labor Relations Board", "III", "5314",
        "29 U.S.C. 153", "nlrb_29_usc_153_govinfo2024.html",
        "The President shall designate one member to serve as Chairman of the Board.",
        "the office under the template is the Chairman: 29 U.S.C. 153(a) has the President designate one member of the Board to serve as Chairman, and 5 U.S.C. 5314 places the Chairman of the National Labor Relations Board at Level III; the Board's own statute creates no Director or Administrator",
        False,
    ),
    "exec-regulatory-fdic-chair-fdic": (
        "Chair, FDIC",
        "Chairman, Board of Directors, Federal Deposit Insurance Corporation", "III", "5314",
        "12 U.S.C. 1812", "fdic_12_usc_1812_govinfo2024.html",
        "1 of the appointed members shall be designated by the President, by and with the advice and consent of the Senate, to serve as Chairperson of the Board of Directors for a term of 5 years.",
        "the same office: 12 U.S.C. 1812(b)(1) has one appointed member designated to serve as Chairperson of the Board of Directors, and 5 U.S.C. 5314 places the Chairman of the Board of Directors of the Federal Deposit Insurance Corporation at Level III; the graph spells the title without gender and names the Corporation by its acronym",
        False,
    ),
    "exec-regulatory-fdic-vice-chair": (
        "Vice Chair",
        "Member, Board of Directors of the Federal Deposit Insurance Corporation", "IV", "5315",
        "12 U.S.C. 1812", "fdic_12_usc_1812_govinfo2024.html",
        "1 of the appointed members shall be designated by the President, by and with the advice and consent of the Senate, to serve as Vice Chairperson of the Board of Directors.",
        "the Vice Chairperson is an appointed member of the Board: 12 U.S.C. 1812(b)(2) designates one appointed member to serve as Vice Chairperson, 5 U.S.C. 5315 places a Member of the Board of Directors of the Federal Deposit Insurance Corporation at Level IV, and only the Chairman is placed separately (5314)",
        False,
    ),
    "exec-ind-misc-merit-systems-protection-board-mspb-deputy-director-vice-chair": (
        "Deputy Director / Vice Chair",
        "Members, Merit Systems Protection Board", "IV", "5315",
        "5 U.S.C. 1203", "mspb_5_usc_1203.html",
        "The President shall from time to time designate one of the members of the Board as Vice Chairman of the Board.",
        "the office under the template is the Vice Chairman, a member of the Board: 5 U.S.C. 1203(b) has the President designate one of the members as Vice Chairman, and 5 U.S.C. 5315 places the Members of the Merit Systems Protection Board at Level IV; the Board's statute creates no Deputy Director",
        False,
    ),
    "exec-ind-misc-national-transportation-safety-board-ntsb-deputy-director-vice-chair": (
        "Deputy Director / Vice Chair",
        "Members, National Transportation Safety Board", "IV", "5315",
        "49 U.S.C. 1111", "ntsb_49_usc_1111.html",
        "The President also shall designate a Vice Chairman of the Board.",
        "the office under the template is the Vice Chairman, a member of the Board: 49 U.S.C. 1111(d) has the President designate a Vice Chairman, and 5 U.S.C. 5315 places the Members of the National Transportation Safety Board at Level IV; the Board's statute creates no Deputy Director",
        False,
    ),
    "exec-ind-misc-peace-corps-deputy-director-vice-chair": (
        "Deputy Director / Vice Chair",
        "Deputy Director of the Peace Corps", "IV", "5315",
        "22 U.S.C. 2503", "peacecorps_22_usc_2503.html",
        "The President may appoint, by and with the advice and consent of the Senate, a Director of the Peace Corps and a Deputy Director of the Peace Corps.",
        "the office under the template is the Deputy Director: 22 U.S.C. 2503(a) has the President appoint a Director of the Peace Corps and a Deputy Director of the Peace Corps, and 5 U.S.C. 5315 places the Deputy Director of the Peace Corps at Level IV; the Peace Corps has no Vice Chair",
        False,
    ),
    "exec-ind-misc-u-s-postal-rate-commission-postal-regulatory-commission-deputy-director-vice-chair": (
        "Deputy Director / Vice Chair",
        "Members, Postal Regulatory Commission (4)", "IV", "5315",
        "39 U.S.C. 502", "prc_39_usc_502.html",
        "The Commissioners shall by majority vote designate a Vice Chairman of the Commission.",
        "the office under the template is the Vice Chairman, one of the Commissioners: 39 U.S.C. 502(e) has the Commissioners designate a Vice Chairman from among themselves, and 5 U.S.C. 5315 places the Members of the Postal Regulatory Commission (4) at Level IV, only the Chairman being placed separately (5314); CURATION.md §19.14 declined this post on the ground that the statute designates no Vice Chairman, which the committed section shows to be wrong",
        False,
    ),
    "exec-ind-misc-federal-labor-relations-authority-flra-general-counsel": (
        "General Counsel",
        "Members, Federal Labor Relations Authority (2) and its General Counsel", "V", "5316",
        "5 U.S.C. 7104", "flra_5_usc_7104.html",
        "The General Counsel of the Authority shall be appointed by the President, by and with the advice and consent of the Senate, for a term of 5 years.",
        "the same office: 5 U.S.C. 7104(f)(1) has the President appoint the General Counsel of the Authority, and 5 U.S.C. 5316 places the General Counsel at Level V in one printed item with the Authority's two Members; OPM's current export lists the post at EX V, which agrees",
        False,
    ),
    "exec-ind-misc-u-s-international-development-finance-corp-dfc-director-administrator-chair-u-s-international-development-finance-corp": (
        "Director / Administrator / Chair, U.S. International Development Finance Corp",
        "Chief Executive Officer, United States International Development Finance Corporation", "II", "5313",
        "22 U.S.C. 9613", "dfc_22_usc_9613_govinfo2024.html",
        "There shall be in the Corporation a Chief Executive Officer, who shall be appointed by the President, by and with the advice and consent of the Senate, and who shall serve at the pleasure of the President.",
        "the office under the template is the Chief Executive Officer: 22 U.S.C. 9613(d)(1) puts a Chief Executive Officer in the Corporation, appointed by the President, and 5 U.S.C. 5313 places the Chief Executive Officer of the United States International Development Finance Corporation at Level II; the Corporation's statute creates no Director or Administrator",
        False,
    ),
    "exec-dept-dhs-cisa-executive-assistant-director-cybersecurity": (
        "Executive Assistant Director — Cybersecurity",
        "Assistant Director for Cybersecurity, Cybersecurity and Infrastructure Security Agency", "IV", "5315",
        "6 U.S.C. 653", "cisa_6_usc_653_govinfo2024.html",
        "Any reference to the Assistant Secretary for Cybersecurity and Communications or Assistant Director "
        "for Cybersecurity in any law, regulation, map, document, record, or other paper of the United States "
        "shall be deemed to be a reference to the Executive Assistant Director for Cybersecurity.",
        "the same office by the statute's own deeming rule: 6 U.S.C. 653(a)(3) deems any reference to the "
        "Assistant Director for Cybersecurity in any law to be a reference to the Executive Assistant Director "
        "for Cybersecurity, and 5 U.S.C. 5315 -- a law -- places the Assistant Director for Cybersecurity of "
        "the Cybersecurity and Infrastructure Security Agency at Level IV; the same shape as the 6 U.S.C. "
        "652(a) rule TREASURY_ROW_ALIASES already relies on for CISA's Treasury line",
        False,
    ),
    "exec-dept-dhs-cisa-executive-assistant-director-infrastructure-security": (
        "Executive Assistant Director — Infrastructure Security",
        "Assistant Director for Infrastructure Security, Cybersecurity and Infrastructure Security Agency", "IV", "5315",
        "6 U.S.C. 654", "cisa_6_usc_654_govinfo2024.html",
        "Any reference to the Assistant Secretary for Infrastructure Protection or Assistant Director for "
        "Infrastructure Security in any law, regulation, map, document, record, or other paper of the United "
        "States shall be deemed to be a reference to the Executive Assistant Director for Infrastructure Security.",
        "the same office by the statute's own deeming rule: 6 U.S.C. 654(a)(3) deems any reference to the "
        "Assistant Director for Infrastructure Security in any law to be a reference to the Executive Assistant "
        "Director for Infrastructure Security, and 5 U.S.C. 5315 places the Assistant Director for "
        "Infrastructure Security of the Cybersecurity and Infrastructure Security Agency at Level IV",
        False,
    ),
    "exec-dept-doj-bop-director-bop": (
        "Director, BOP",
        "Director, Bureau of Prisons, Department of Justice", "IV", "5315",
        "18 U.S.C. 4041", "bop_18_usc_4041_govinfo2024.html",
        "The Bureau of Prisons shall be in charge of a director appointed by and serving directly under the Attorney General.",
        "the same office: 18 U.S.C. 4041 puts the Bureau of Prisons in charge of a director appointed by and "
        "serving under the Attorney General, and 5 U.S.C. 5315 places the Director of the Bureau of Prisons, "
        "Department of Justice, at Level IV; the graph names the post with the Bureau's acronym, which the "
        "scoped route refuses because the office half is the bare word Director",
        False,
    ),
    "exec-dept-dhs-fema-deputy-administrator": (
        "Deputy Administrator",
        "Deputy Administrators, Federal Emergency Management Agency", "III", "5314",
        "6 U.S.C. 321c", "fema_6_usc_321c_govinfo2024.html",
        "The President may appoint, by and with the advice and consent of the Senate, not more than 4 Deputy "
        "Administrators to assist the Administrator in carrying out this subchapter.",
        "a Deputy Administrator is one of the Deputy Administrators: 6 U.S.C. 321c(a) lets the President "
        "appoint not more than four Deputy Administrators of the Federal Emergency Management Agency, and "
        "5 U.S.C. 5314 places the Deputy Administrators of the Agency at Level III as a class, the way it places "
        "the Members of the Federal Reserve Board whose Vice Chairs this table already prices one node at a time; "
        "this node is the Agency's one Deputy Administrator so named, and the current PLUM export lists two PAS "
        "rows at EX III under the title",
        False,
    ),
    "exec-eop-ondcp-deputy-director": (
        "Deputy Director",
        "Deputy Director of National Drug Control Policy", "II", "5313",
        "21 U.S.C. 1703", "ondcp_21_usc_1703.html",
        "There shall be a Deputy Director who shall report directly to the Director, and who shall be "
        "appointed by the President, and shall serve at the pleasure of the President.",
        "the same office: 21 U.S.C. 1703(a)(1)(B) creates one Deputy Director of the Office of National "
        "Drug Control Policy, reporting to the Director the same section puts at the head of the Office, "
        "and 5 U.S.C. 5313 places the Deputy Director of National Drug Control Policy at Level II; the "
        "graph names the post by its bare title under the Office",
        False,
    ),
    "exec-eop-ostp-director-presidential-science-advisor": (
        "Director (Presidential Science Advisor)",
        "Director of the Office of Science and Technology", "II", "5313",
        "42 U.S.C. 6612", "ostp_42_usc_6612_govinfo2024.html",
        "There shall be at the head of the Office a Director who shall be appointed by the President, by "
        "and with the advice and consent of the Senate, and who shall be compensated at the rate provided "
        "for level II of the Executive Schedule in section 5313 of title 5.",
        "the same office: 42 U.S.C. 6612(a) puts a Director at the head of the Office of Science and "
        "Technology Policy and itself pays that Director at level II of the Executive Schedule, the level "
        "5 U.S.C. 5313 prints for 'Director of the Office of Science and Technology' -- the office's "
        "name as styled before Pub. L. 94-282 (1976) created the present Office; the graph names the post "
        "by its title with the informal label in brackets",
        False,
    ),
    "exec-regulatory-fed-chair-board-of-governors": (
        "Chair, Board of Governors",
        "Chairman, Board of Governors of the Federal Reserve System", "I", "5312",
        "12 U.S.C. 242", "fed_12_usc_242.html",
        "1 shall be designated by the President, by and with the advice and consent of the Senate, "
        "to serve as Chairman of the Board for a term of 4 years",
        "the same office: 12 U.S.C. 242 designates one member of the Board to serve as Chairman of the "
        "Board, and 5 U.S.C. 5312 places that Chairman at Level I; the graph spells the title without "
        "gender and without the System's name",
        False,
    ),
    "exec-regulatory-fed-vice-chair-board-of-governors": (
        "Vice Chair, Board of Governors",
        "Members, Board of Governors of the Federal Reserve System", "II", "5313",
        "12 U.S.C. 242", "fed_12_usc_242.html",
        "2 shall be designated by the President, by and with the advice and consent of the Senate, "
        "to serve as Vice Chairmen of the Board",
        "a Vice Chairman is a member of the Board: 12 U.S.C. 242 designates the two Vice Chairmen from "
        "among the members, 5 U.S.C. 5313 places Members of the Board at Level II, and only the Chairman "
        "is placed separately (5312); 5314-5316 print no Federal Reserve entry",
        False,
    ),
    "exec-regulatory-fed-vice-chair-for-supervision": (
        "Vice Chair for Supervision",
        "Members, Board of Governors of the Federal Reserve System", "II", "5313",
        "12 U.S.C. 242", "fed_12_usc_242.html",
        "1 of whom shall be designated Vice Chairman for Supervision",
        "the Vice Chairman for Supervision is one of the two Vice Chairmen 12 U.S.C. 242 designates from "
        "among the members, and 5 U.S.C. 5313 places Members of the Board at Level II",
        False,
    ),
    "exec-regulatory-fcc-chair-fcc": (
        "Chair, FCC",
        "Chairman, Federal Communications Commission", "III", "5314",
        "47 U.S.C. 154", "fcc_47_usc_154.html",
        "The Chairman of the Commission, during the period of his service as Chairman, shall receive an annual salary at the annual rate payable from time to time for level III of the Executive Schedule.",
        "the same office: 47 U.S.C. 154 itself pays the Chairman of the Commission at level III of the Executive Schedule, the level 5 U.S.C. 5314 prints for 'Chairman, Federal Communications Commission'; the graph spells the title without gender and names the Commission by its acronym",
        False,
    ),
    "exec-regulatory-ftc-chair-ftc": (
        "Chair, FTC",
        "Chairman, Federal Trade Commission", "III", "5314",
        "15 U.S.C. 41", "ftc_15_usc_41.html",
        "The President shall choose a chairman from the Commission's membership.",
        "the same office: 15 U.S.C. 41 has the President choose a chairman from the Commission's membership, and 5 U.S.C. 5314 places that Chairman at Level III; the graph spells the title without gender and names the Commission by its acronym",
        False,
    ),
    "exec-dept-treasury-irs-commissioner-irs": (
        "Commissioner, IRS",
        "Commissioner of Internal Revenue", "III", "5314",
        "26 U.S.C. 7803", "irs_26_usc_7803.html",
        "There shall be in the Department of the Treasury a Commissioner of Internal Revenue who shall be appointed by the President, by and with the advice and consent of the Senate.",
        "the same office: 26 U.S.C. 7803 creates the Commissioner of Internal Revenue in the Department of the Treasury, and 5 U.S.C. 5314 places that Commissioner at Level III; the graph files the post under the Internal Revenue Service and names it by the Service's acronym",
        False,
    ),
    # The twelfth batch's judiciary cluster (2026-10-06): the IRS's Chief
    # Counsel, keyed to the Service's node alone -- "Chief Counsel" is a
    # stamped title under nine bureaus here, and the Tax Court subtree draws
    # the same office a second time ("Chief Counsel — IRS (opposing)"), which
    # this row must never reach.
    "exec-dept-treasury-irs-chief-counsel": (
        "Chief Counsel",
        "Chief Counsel for the Internal Revenue Service, Department of the Treasury", "V", "5316",
        "26 U.S.C. 7803", "irs_26_usc_7803.html",
        "There shall be in the Department of the Treasury a Chief Counsel for the Internal Revenue Service who shall be appointed by the President, by and with the consent of the Senate.",
        "the same office: 26 U.S.C. 7803(b)(1) creates the Chief Counsel for the Internal Revenue Service in the Department of the Treasury, and 5 U.S.C. 5316 places the Chief Counsel for the Internal Revenue Service, Department of the Treasury at Level V; the graph files the post under the Internal Revenue Service under the bare title 'Chief Counsel', a stamped title nine bureaus carry here, so the row is keyed to the Service's node alone",
        False,
    ),
    "exec-dept-dot-faa-administrator-faa": (
        "Administrator, FAA",
        "Administrator, Federal Aviation Administration", "II", "5313",
        "49 U.S.C. 106", "faa_49_usc_106.html",
        "The head of the Administration is the Administrator, who shall be appointed by the President, by and with the advice and consent of the Senate.",
        "the same office: 49 U.S.C. 106 makes the Administrator the head of the Federal Aviation Administration, and 5 U.S.C. 5313 places that Administrator at Level II; the graph names the Administration by its acronym",
        False,
    ),
    "exec-dept-dhs-secretary-of-department-of-homeland-security-dhs": (
        "Secretary of the Department of Homeland Security",
        "Secretary of Homeland Security", "I", "5312",
        "6 U.S.C. 112", "dhs_6_usc_112.html",
        "There is a Secretary of Homeland Security, appointed by the President, by and with the advice and consent of the Senate.",
        "the same office: 6 U.S.C. 112 creates the Secretary of Homeland Security, and 5 U.S.C. 5312 places that Secretary at Level I; the graph keeps OPM's archive spelling 'Secretary of the Department of Homeland Security' (CURATION.md §8), which whole-name equality cannot reach",
        False,
    ),
    "exec-dept-dhs-deputy-secretary-of-department-of-homeland-security-dhs": (
        "Deputy Secretary of the Department of Homeland Security",
        "Deputy Secretary of Homeland Security", "II", "5313",
        "6 U.S.C. 113", "dhs_6_usc_113.html",
        "A Deputy Secretary of Homeland Security, who shall be the Secretary's first assistant for purposes of subchapter III of chapter 33 of title 5 .",
        "the same office: 6 U.S.C. 113 provides for a Deputy Secretary of Homeland Security as the Secretary's first assistant, and 5 U.S.C. 5313 places that Deputy Secretary at Level II; the graph keeps OPM's archive spelling 'Deputy Secretary of the Department of Homeland Security' (CURATION.md §8), which whole-name equality cannot reach",
        False,
    ),
    "exec-regulatory-fcc-commissioner-4": (
        "Commissioner (×4)",
        "Members, Federal Communications Commission", "IV", "5315",
        "47 U.S.C. 154", "fcc_47_usc_154.html",
        "shall be composed of five commissioners appointed by the President, by and with the advice and consent of the Senate, one of whom the President shall designate as chairman",
        "a bench priced from its class title: 47 U.S.C. 154 composes the Commission of five commissioners, one of whom is designated chairman, so each of the other four is a member of the Commission, and 5 U.S.C. 5315 places 'Members, Federal Communications Commission' at Level IV; the level is the office's and holds for each of the four alike",
        True,
    ),
    "exec-regulatory-ftc-commissioner-4": (
        "Commissioner (×4)",
        "Members, Federal Trade Commission", "IV", "5315",
        "15 U.S.C. 41", "ftc_15_usc_41.html",
        "which shall be composed of five Commissioners, who shall be appointed by the President, by and with the advice and consent of the Senate",
        "a bench priced from its class title: 15 U.S.C. 41 composes the Commission of five Commissioners and has the President choose a chairman from among them, so each of the other four is a member of the Commission, and 5 U.S.C. 5315 places 'Members, Federal Trade Commission' at Level IV; the level is the office's and holds for each of the four alike",
        True,
    ),
    "exec-regulatory-fed-governor-4-members": (
        "Governor (×4 members)",
        "Members, Board of Governors of the Federal Reserve System", "II", "5313",
        "12 U.S.C. 241", "fed_12_usc_241.html",
        "shall be composed of seven members, to be appointed by the President, by and with the advice and consent of the Senate",
        "a bench priced from its class title: 12 U.S.C. 241 composes the Board of seven members, of whom 12 U.S.C. 242 designates a Chairman and two Vice Chairmen, so a Governor is one of the four members holding no designated office, and 5 U.S.C. 5313 places 'Members, Board of Governors of the Federal Reserve System' at Level II; the level is the office's and holds for each alike (the '$15,000 per annum' 12 U.S.C. 241 itself prints is the 1935 figure the Executive Schedule superseded, and nothing here publishes it)",
        True,
    ),
    "exec-regulatory-cftc-commissioner-4": (
        "Commissioner (×4)",
        "Members, Commodity Futures Trading Commission", "IV", "5315",
        "7 U.S.C. 2", "cftc_7_usc_2.html",
        "The Commission shall be composed of five Commissioners who shall be appointed by the President, by and with the advice and consent of the Senate.",
        "a bench priced from its class title: 7 U.S.C. 2 composes the Commission of five Commissioners and has the President appoint one of them as Chairman, so each of the other four is a member of the Commission, and 5 U.S.C. 5315 places 'Members, Commodity Futures Trading Commission' at Level IV; the level is the office's and holds for each of the four alike",
        True,
    ),
    "exec-regulatory-ferc-commissioner-4": (
        "Commissioner (×4)",
        "Members, Federal Energy Regulatory Commission", "IV", "5315",
        "42 U.S.C. 7171", "ferc_42_usc_7171.html",
        "The Commission shall be composed of five members appointed by the President, by and with the advice and consent of the Senate.",
        "a bench priced from its class title: 42 U.S.C. 7171 composes the Commission of five members and has the President designate one as Chairman, so each of the other four is a member of the Commission, and 5 U.S.C. 5315 places 'Members, Federal Energy Regulatory Commission' at Level IV; the level is the office's and holds for each of the four alike",
        True,
    ),
    "exec-regulatory-cftc-chair-cftc": (
        "Chair, CFTC",
        "Chairman, Commodity Futures Trading Commission", "III", "5314",
        "7 U.S.C. 2", "cftc_7_usc_2.html",
        "The President shall appoint, by and with the advice and consent of the Senate, a member of the Commission as Chairman, who shall serve as Chairman at the pleasure of the President.",
        "the same office: 7 U.S.C. 2 has the President appoint a member of the Commission as Chairman, and 5 U.S.C. 5314 places that Chairman at Level III; the graph spells the title without gender and names the Commission by its acronym",
        False,
    ),
    "exec-regulatory-ferc-chair-ferc": (
        "Chair, FERC",
        "Chairman, Federal Energy Regulatory Commission", "III", "5314",
        "42 U.S.C. 7171", "ferc_42_usc_7171.html",
        "One of the members shall be designated by the President as Chairman.",
        "the same office: 42 U.S.C. 7171 has the President designate one member of the Commission as Chairman, and 5 U.S.C. 5314 places that Chairman at Level III; the graph spells the title without gender and names the Commission by its acronym",
        False,
    ),
    "exec-ind-opm-director-opm": (
        "Director, OPM",
        "Director of the Office of Personnel Management", "II", "5313",
        "5 U.S.C. 1102", "opm_5_usc_1102.html",
        "There is at the head of the Office of Personnel Management a Director of the Office of Personnel Management appointed by the President, by and with the advice and consent of the Senate.",
        "the same office: 5 U.S.C. 1102 puts a Director of the Office of Personnel Management at the head of the Office, and 5 U.S.C. 5313 places that Director at Level II; the graph names the Office by its acronym",
        False,
    ),
    "exec-ind-ssa-commissioner-ssa": (
        "Commissioner, SSA",
        "Commissioner of Social Security, Social Security Administration", "I", "5312",
        "42 U.S.C. 902", "ssa_42_usc_902.html",
        "There shall be in the Administration a Commissioner of Social Security",
        "the same office: 42 U.S.C. 902 creates in the Social Security Administration a Commissioner of Social Security, and 5 U.S.C. 5312 places that Commissioner at Level I; the graph names the Administration by its acronym",
        False,
    ),
    "exec-ind-ssa-deputy-commissioner-ssa": (
        "Deputy Commissioner, SSA",
        "Deputy Commissioner of Social Security, Social Security Administration", "II", "5313",
        "42 U.S.C. 902", "ssa_42_usc_902.html",
        "The Deputy Commissioner shall be compensated at the rate provided for level II of the Executive Schedule.",
        "the same office: 42 U.S.C. 902 creates in the Social Security Administration a Deputy Commissioner of Social Security and itself compensates that office at level II of the Executive Schedule, the level 5 U.S.C. 5313 prints for it; the graph names the Administration by its acronym",
        False,
    ),
    "exec-dept-dhs-fema-administrator-fema": (
        "Administrator, FEMA",
        "Administrator of the Federal Emergency Management Agency", "II", "5313",
        "6 U.S.C. 313", "fema_6_usc_313.html",
        "There is in the Department the Federal Emergency Management Agency, headed by an Administrator.",
        "the same office: 6 U.S.C. 313 places the Federal Emergency Management Agency in the Department of Homeland Security headed by an Administrator, and 5 U.S.C. 5313 places that Administrator at Level II; the graph names the Agency by its acronym",
        False,
    ),
    "exec-dept-doi-blm-director-blm": (
        "Director, BLM",
        "Director, Bureau of Land Management, Department of the Interior", "V", "5316",
        "43 U.S.C. 1731", "blm_43_usc_1731.html",
        "The Bureau of Land Management established by Reorganization Plan Numbered 3, of 1946 shall have as its head a Director.",
        "the same office: 43 U.S.C. 1731 gives the Bureau of Land Management a Director as its head, and 5 U.S.C. 5316 places that Director at Level V; the graph names the Bureau by its acronym",
        False,
    ),
    "exec-ind-cia-director-of-the-cia-dcia": (
        "Director of the CIA (DCIA)",
        "Director of the Central Intelligence Agency", "II", "5313",
        "50 U.S.C. 3036", "cia_50_usc_3036.html",
        "There is a Director of the Central Intelligence Agency who shall be appointed by the President, by and with the advice and consent of the Senate.",
        "the same office: 50 U.S.C. 3036 creates the Director of the Central Intelligence Agency as head of the Agency, and 5 U.S.C. 5313 places that Director at Level II; the graph names the Agency by its acronym",
        False,
    ),
    "exec-ind-cia-deputy-director-of-the-cia-ddcia": (
        "Deputy Director of the CIA (DDCIA)",
        "Deputy Director of the Central Intelligence Agency", "III", "5314",
        "50 U.S.C. 3037", "cia_50_usc_3037.html",
        "There is a Deputy Director of the Central Intelligence Agency who shall be appointed by the President",
        "the same office: 50 U.S.C. 3037 creates the Deputy Director of the Central Intelligence Agency, and 5 U.S.C. 5314 places that Deputy Director at Level III; the graph names the Agency by its acronym",
        False,
    ),
    "exec-dept-hhs-cms-administrator-cms": (
        "Administrator, CMS",
        "Administrator of the Centers for Medicare & Medicaid Services", "III", "5314",
        "42 U.S.C. 1317", "cms_42_usc_1317.html",
        "The Administrator of the Centers for Medicare & Medicaid Services shall be appointed by the President by and with the advice and consent of the Senate.",
        "the same office: 42 U.S.C. 1317 provides for the appointment of the Administrator of the Centers for Medicare & Medicaid Services, and 5 U.S.C. 5314 places that Administrator at Level III; the graph names the Centers by their acronym",
        False,
    ),
    "exec-dept-doc-nist-director-nist": (
        "Director, NIST",
        "Under Secretary of Commerce for Standards and Technology, who also serves as Director of the National Institute of Standards and Technology", "III", "5314",
        "15 U.S.C. 273a", "nist_15_usc_273a.html",
        "The Under Secretary shall serve as the Director of the Institute and shall perform such duties as required of the Director by the Secretary under this chapter or by law.",
        "the same office: 15 U.S.C. 273a creates in the Department of Commerce an Under Secretary of Commerce for Standards and Technology who shall serve as the Director of the Institute, and itself compensates that office at level III of the Executive Schedule, the level 5 U.S.C. 5314 prints for the joint title; the graph names the post by the Director half of that title and the Institute by its acronym",
        False,
    ),
    "exec-regulatory-nrc-chair-nrc": (
        "Chair, NRC",
        "Chairman, Nuclear Regulatory Commission", "II", "5313",
        "42 U.S.C. 5841", "nrc_42_usc_5841.html",
        "The President shall designate one member of the Commission as Chairman thereof to serve as such during the pleasure of the President.",
        "the same office: 42 U.S.C. 5841 establishes the Nuclear Regulatory Commission of five members and has the President designate one of them as Chairman, and 5 U.S.C. 5313 places that Chairman at Level II; the graph writes 'Chair' where the Code writes 'Chairman' and names the Commission by its acronym",
        False,
    ),
    "exec-regulatory-nrc-commissioner-4": (
        "Commissioner (×4)",
        "Members, Nuclear Regulatory Commission", "III", "5314",
        "42 U.S.C. 5841", "nrc_42_usc_5841.html",
        "There is established an independent regulatory commission to be known as the Nuclear Regulatory Commission which shall be composed of five members, each of whom shall be a citizen of the United States.",
        "a bench priced from its class title: 42 U.S.C. 5841 composes the Nuclear Regulatory Commission of five members, one of whom the President designates as Chairman, so each of the other four is a member of the Commission, and 5 U.S.C. 5314 places 'Members, Nuclear Regulatory Commission' at Level III; the level is the office's and holds for each of the four alike",
        True,
    ),
    "exec-ind-sba-administrator-sba": (
        "Administrator, SBA",
        "Administrator of the Small Business Administration", "III", "5314",
        "15 U.S.C. 633", "sba_15_usc_633.html",
        "The management of the Administration shall be vested in an Administrator who shall be appointed from civilian life by the President, by and with the advice and consent of the Senate,",
        "the same office: 15 U.S.C. 633 vests the management of the Small Business Administration in an Administrator appointed by the President with the Senate's consent, and 5 U.S.C. 5314 places that Administrator at Level III; the graph names the Administration by its acronym",
        False,
    ),
    "exec-ind-nsf-director-nsf": (
        "Director, NSF",
        "Director of the National Science Foundation", "II", "5313",
        "42 U.S.C. 1864", "nsf_42_usc_1864.html",
        "The Director shall receive basic pay at the rate provided for level II of the Executive Schedule under section 5313 of title 5",
        "the same office: 42 U.S.C. 1864 provides for the Director of the Foundation, appointed by the President with the Senate's consent, and itself sets that Director's basic pay at level II of the Executive Schedule, the level 5 U.S.C. 5313 prints for it; the graph names the Foundation by its acronym",
        False,
    ),
    "exec-ind-nsf-deputy-director-nsf": (
        "Deputy Director, NSF",
        "Deputy Director, National Science Foundation", "III", "5314",
        "42 U.S.C. 1864a", "nsf_42_usc_1864a.html",
        "The Deputy Director shall receive basic pay at the rate provided for level III of the Executive Schedule under section 5314 of title 5",
        "the same office: 42 U.S.C. 1864a provides for a Deputy Director of the Foundation, appointed by the President with the Senate's consent, and itself sets that Deputy Director's basic pay at level III of the Executive Schedule, the level 5 U.S.C. 5314 prints for it; the graph names the Foundation by its acronym",
        False,
    ),
    "exec-eop-ondcp-director-drug-czar": (
        "Director (Drug Czar)",
        "Director of National Drug Control Policy", "I", "5312",
        "21 U.S.C. 1703", "ondcp_21_usc_1703.html",
        "There shall be at the head of the Office a Director who shall hold the same rank and status as the head of an executive department listed in section 101 of title 5",
        "the same office: 21 U.S.C. 1703 puts a Director at the head of the Office of National Drug Control Policy, the Office 21 U.S.C. 1702 establishes in the Executive Office of the President and the node above this one, and 5 U.S.C. 5312 places the Director of National Drug Control Policy at Level I; the graph names the post by its informal label in brackets",
        False,
    ),
    "exec-dept-dol-bls-commissioner-bls": (
        "Commissioner, BLS",
        "The 2 Commissioner of Labor Statistics, Department of Labor", "IV", "5315",
        "29 U.S.C. 3", "bls_29_usc_3.html",
        "The Bureau of Labor Statistics shall be under the charge of a Commissioner of Labor Statistics, who shall be appointed by the President, by and with the advice and consent of the Senate;",
        "the same office: 29 U.S.C. 3 puts the Bureau of Labor Statistics under the charge of a Commissioner of Labor Statistics appointed by the President with the Senate's consent, and 5 U.S.C. 5315 places that Commissioner at Level IV, printing the title with a leading 'The' and the footnote mark '2' (the Code's own note: the word 'The' probably should not appear), which the index keeps as printed; the graph names the Bureau by its acronym",
        False,
    ),
    "exec-dept-doc-census-director-census-bureau": (
        "Director, Census Bureau",
        "Director, Bureau of the Census, Department of Commerce", "IV", "5315",
        "13 U.S.C. 21", "census_13_usc_21.html",
        "The Bureau shall be headed by a Director of the Census, appointed by the President, by and with the advice and consent of the Senate, without regard to political affiliation.",
        "the same office: 13 U.S.C. 21 puts a Director of the Census at the head of the Bureau, appointed by the President with the Senate's consent, and 5 U.S.C. 5315 places the Director of the Bureau of the Census at Level IV; the graph writes 'Census Bureau' where the Code writes 'Bureau of the Census'",
        False,
    ),
    "exec-eop-cea-chair-cea": (
        "Chair, CEA",
        "Chairman, Council of Economic Advisers", "II", "5313",
        "15 U.S.C. 1023", "cea_15_usc_1023.html",
        "The Council shall be composed of three members, of whom- (A) 1 shall be the chairman who shall be appointed by the President by and with the advice and consent of the Senate; and (B) 2 shall be appointed by the President.",
        "the same office: 15 U.S.C. 1023 composes the Council of Economic Advisers of three members, one of whom is the chairman appointed by the President with the Senate's consent, and 5 U.S.C. 5313 places that Chairman at Level II; the graph writes 'Chair' where the Code writes 'Chairman' and names the Council by its acronym",
        False,
    ),
    "exec-eop-cea-member-cea": (
        "Member, CEA",
        "Members, Council of Economic Advisers", "IV", "5315",
        "15 U.S.C. 1023", "cea_15_usc_1023.html",
        "The Council shall be composed of three members, of whom- (A) 1 shall be the chairman who shall be appointed by the President by and with the advice and consent of the Senate; and (B) 2 shall be appointed by the President.",
        "the same office: 15 U.S.C. 1023 composes the Council of Economic Advisers of three members, two of them appointed by the President beside the chairman, and 5 U.S.C. 5315 places 'Members, Council of Economic Advisers' at Level IV, the office each of the two holds; this graph draws the two as one node each, and the Code names the office once for both",
        False,
    ),
    "exec-eop-cea-member-cea-1": (
        "Member, CEA",
        "Members, Council of Economic Advisers", "IV", "5315",
        "15 U.S.C. 1023", "cea_15_usc_1023.html",
        "The Council shall be composed of three members, of whom- (A) 1 shall be the chairman who shall be appointed by the President by and with the advice and consent of the Senate; and (B) 2 shall be appointed by the President.",
        "the same office: 15 U.S.C. 1023 composes the Council of Economic Advisers of three members, two of them appointed by the President beside the chairman, and 5 U.S.C. 5315 places 'Members, Council of Economic Advisers' at Level IV, the office each of the two holds; this graph draws the two as one node each, and the Code names the office once for both",
        False,
    ),
    "exec-regulatory-cpsc-chair-cpsc": (
        "Chair, CPSC",
        "Chairman, Consumer Product Safety Commission", "III", "5314",
        "15 U.S.C. 2053", "cpsc_15_usc_2053.html",
        "The Chairman shall be appointed by the President, by and with the advice and consent of the Senate, from among the members of the Commission.",
        "the same office: 15 U.S.C. 2053 establishes the Consumer Product Safety Commission of five Commissioners and has the President appoint the Chairman from among them, and 5 U.S.C. 5314 places that Chairman at Level III; the graph writes 'Chair' where the Code writes 'Chairman' and names the Commission by its acronym",
        False,
    ),
    "exec-dept-dot-fhwa-administrator-fhwa": (
        "Administrator, FHWA",
        "Administrator, Federal Highway Administration", "II", "5313",
        "49 U.S.C. 104", "fhwa_49_usc_104.html",
        "The head of the Administration is the Administrator who is appointed by the President, by and with the advice and consent of the Senate.",
        "the same office: 49 U.S.C. 104 makes the Administrator the head of the Federal Highway Administration, appointed by the President with the Senate's consent, and 5 U.S.C. 5313 places that Administrator at Level II; the graph names the Administration by its acronym",
        False,
    ),
    "exec-dept-dot-nhtsa-administrator-nhtsa": (
        "Administrator, NHTSA",
        "Administrator of the National Highway Traffic Safety Administration", "III", "5314",
        "49 U.S.C. 105", "nhtsa_49_usc_105_govinfo2024.html",
        "The head of the Administration is the Administrator who is appointed by the President, by and with the advice and consent of the Senate.",
        "the same office: 49 U.S.C. 105(b) makes the Administrator the head of the National Highway Traffic Safety Administration, appointed by the President with the Senate's consent, and 5 U.S.C. 5314 places that Administrator at Level III; the graph names the Administration by its acronym",
        False,
    ),
    "exec-dept-dot-nhtsa-deputy-administrator": (
        "Deputy Administrator",
        "Deputy Administrator of the National Highway Traffic Safety Administration", "V", "5316",
        "49 U.S.C. 105", "nhtsa_49_usc_105_govinfo2024.html",
        "The Administration has a Deputy Administrator who is appointed by the Secretary of Transportation, with the approval of the President.",
        "the same office: 49 U.S.C. 105(b) gives the National Highway Traffic Safety Administration one Deputy Administrator, appointed by the Secretary with the President's approval, and 5 U.S.C. 5316 places that Deputy Administrator at Level V; the graph names the post bare under the Administration's own node, and a row is keyed by id",
        False,
    ),
    "exec-dept-dot-fmcsa-deputy-administrator": (
        "Deputy Administrator",
        "Deputy Administrator of the Federal Motor Carrier Safety Administration", "V", "5316",
        "49 U.S.C. 113", "fmcsa_49_usc_113_govinfo2024.html",
        "The Administration shall have a Deputy Administrator appointed by the Secretary, with the approval of the President.",
        "the same office: 49 U.S.C. 113(d) gives the Federal Motor Carrier Safety Administration one Deputy Administrator, appointed by the Secretary with the President's approval, and 5 U.S.C. 5316 places that Deputy Administrator at Level V; the graph names the post bare under the Administration's own node, and a row is keyed by id",
        False,
    ),
    "exec-dept-dot-fhwa-deputy-administrator": (
        "Deputy Administrator",
        "Deputy Federal Highway Administrator", "IV", "5315",
        "49 U.S.C. 104", "fhwa_49_usc_104.html",
        "The Administration has a Deputy Federal Highway Administrator who is appointed by the Secretary, with the approval of the President.",
        "the same office: 49 U.S.C. 104(b)(2) gives the Federal Highway Administration one Deputy Federal Highway Administrator, appointed by the Secretary with the President's approval, and 5 U.S.C. 5315 places that officer at Level IV; the graph names the post bare 'Deputy Administrator' under the Administration's own node, and a row is keyed by id",
        False,
    ),
    "exec-dept-hhs-fda-commissioner-fda": (
        "Commissioner, FDA",
        "Commissioner of Food and Drugs, Department of Health and Human Services", "IV", "5315",
        "21 U.S.C. 393", "fda_21_usc_393_govinfo2024.html",
        'There shall be in the Administration a Commissioner of Food and Drugs (hereinafter in this section referred to as the "Commissioner") who shall be appointed by the President by and with the advice and consent of the Senate.',
        "the same office: 21 U.S.C. 393(d)(1) creates in the Food and Drug Administration a Commissioner of Food and Drugs appointed by the President with the Senate's advice and consent, and 5 U.S.C. 5315 places the Commissioner of Food and Drugs, Department of Health and Human Services at Level IV, printing the title with a footnote mark standing where its full stop should be (the Code's own note: 'So in original. Probably should be followed by a period.'); the graph names the post with the Administration's acronym",
        False,
    ),
    "exec-dept-doc-uspto-director-under-secretary-for-ip": (
        "Director / Under Secretary for IP",
        "Under Secretary of Commerce for Intellectual Property and Director of the United States Patent and Trademark Office", "III", "5314",
        "35 U.S.C. 3", "uspto_35_usc_3.html",
        "The powers and duties of the United States Patent and Trademark Office shall be vested in an Under Secretary of Commerce for Intellectual Property and Director of the United States Patent and Trademark Office (in this title referred to as the \"Director\"), who shall be a citizen of the United States and who shall be appointed by the President, by and with the advice and consent of the Senate.",
        "the same office: 35 U.S.C. 3 vests the Office's powers and duties in one officer holding the joint title Under Secretary of Commerce for Intellectual Property and Director of the United States Patent and Trademark Office, and 5 U.S.C. 5314 places that joint title at Level III; the graph writes the two halves as 'Director / Under Secretary for IP'",
        False,
    ),
    "exec-dept-doi-bor-commissioner-bor": (
        "Commissioner, BOR",
        "Commissioner of Reclamation, Department of the Interior", "V", "5316",
        "43 U.S.C. 373a", "bor_43_usc_373a.html",
        "shall be administered by a Commissioner of Reclamation who shall be appointed by the President by and with the advice and consent of the Senate.",
        "the same office: 43 U.S.C. 373a puts the reclamation of arid lands under a Commissioner of Reclamation in the Department of the Interior, appointed by the President with the Senate's consent, and 5 U.S.C. 5316 places that Commissioner at Level V; the graph names the Bureau of Reclamation by its acronym",
        False,
    ),
    "leg-support-loc-copyright-register-of-copyrights-director": (
        "Register of Copyrights & Director",
        "Register of Copyrights", "III", "5314",
        "17 U.S.C. 701", "copyright_17_usc_701.html",
        "All administrative functions and duties under this title, except as otherwise specified, are the responsibility of the Register of Copyrights as director of the Copyright Office of the Library of Congress.",
        "the same office: 17 U.S.C. 701 makes the Register of Copyrights the director of the Copyright Office of the Library of Congress, and 5 U.S.C. 5314 places the Register of Copyrights at Level III; the graph's '& Director' is the Office's own styling of that one post",
        False,
    ),
    "exec-ind-nasa-administrator-nasa": (
        "Administrator, NASA",
        "Administrator of the National Aeronautics and Space Administration", "II", "5313",
        "51 U.S.C. 20111", "nasa_51_usc_20111.html",
        "The Administration shall be headed by an Administrator, who shall be appointed from civilian life by the President by and with the advice and consent of the Senate.",
        "the same office: 51 U.S.C. 20111 puts an Administrator at the head of the National Aeronautics and Space Administration, appointed by the President with the Senate's consent, and 5 U.S.C. 5313 places that Administrator at Level II; the graph names the Administration by its acronym",
        False,
    ),
    "exec-dept-dot-fta-administrator-fta": (
        "Administrator, FTA",
        "Federal Transit Administrator", "II", "5313",
        "49 U.S.C. 107", "fta_49_usc_107.html",
        "The head of the Administration is the Administrator who is appointed by the President, by and with the advice and consent of the Senate.",
        "the same office: 49 U.S.C. 107 makes the Administrator the head of the Federal Transit Administration, appointed by the President with the Senate's consent, and 5 U.S.C. 5313 places the Federal Transit Administrator at Level II; the graph names the Administration by its acronym",
        False,
    ),
    "exec-dept-dot-fra-administrator-fra": (
        "Administrator, FRA",
        "Administrator, Federal Railroad Administration", "III", "5314",
        "49 U.S.C. 103", "fra_49_usc_103.html",
        "The head of the Administration shall be the Administrator who shall be appointed by the President, by and with the advice and consent of the Senate,",
        "the same office: 49 U.S.C. 103 makes the Administrator the head of the Federal Railroad Administration, appointed by the President with the Senate's consent, and 5 U.S.C. 5314 places that Administrator at Level III; the graph names the Administration by its acronym",
        False,
    ),
    "exec-dept-dot-marad-administrator-marad": (
        "Administrator, MARAD",
        "Administrator, Maritime Administration", "III", "5314",
        "49 U.S.C. 109", "marad_49_usc_109.html",
        "The head of the Maritime Administration is the Maritime Administrator, who is appointed by the President by and with the advice and consent of the Senate.",
        "the same office: 49 U.S.C. 109 makes the Maritime Administrator the head of the Maritime Administration, appointed by the President with the Senate's consent, and 5 U.S.C. 5314 places that Administrator at Level III; the graph names the Administration by its acronym",
        False,
    ),
    "exec-dept-dol-msha-assistant-secretary-of-labor-for-mine-safety": (
        "Assistant Secretary of Labor for Mine Safety",
        "Assistant Secretary of Labor for Mine Safety and Health", "IV", "5315",
        "29 U.S.C. 557a", "msha_29_usc_557a.html",
        "There is established in the Department of Labor a Mine Safety and Health Administration to be headed by an Assistant Secretary of Labor for Mine Safety and Health appointed by the President, by and with the advice and consent of the Senate.",
        "the same office: 29 U.S.C. 557a puts the Mine Safety and Health Administration under an Assistant Secretary of Labor for Mine Safety and Health, and 5 U.S.C. 5315 places that Assistant Secretary at Level IV; the graph's name drops the words 'and Health'",
        False,
    ),
    "exec-dept-treasury-ofr-director-ofr": (
        "Director, OFR",
        "Director of the Office of Financial Research", "III", "5314",
        "12 U.S.C. 5342", "ofr_12_usc_5342.html",
        "The Office shall be headed by a Director, who shall be appointed by the President, by and with the advice and consent of the Senate.",
        "the same office: 12 U.S.C. 5342 puts a Director at the head of the Office of Financial Research in the Department of the Treasury and itself compensates that Director at Level III of the Executive Schedule, the level 5 U.S.C. 5314 prints for it; the graph names the Office by its acronym",
        False,
    ),
    "exec-regulatory-fmc-chair-fmc": (
        "Chair, FMC",
        "Chairman, Federal Maritime Commission", "III", "5314",
        "46 U.S.C. 46101", "fmc_46_usc_46101.html",
        "The President shall designate one of the Commissioners as Chairman.",
        "the same office: 46 U.S.C. 46101 composes the Federal Maritime Commission of five Commissioners and has the President designate one of them as Chairman, and 5 U.S.C. 5314 places that Chairman at Level III; the graph writes 'Chair' where the Code writes 'Chairman' and names the Commission by its acronym",
        False,
    ),
    "exec-regulatory-fmc-commissioner-4": (
        "Commissioner (×4)",
        "Members, Federal Maritime Commission", "IV", "5315",
        "46 U.S.C. 46101", "fmc_46_usc_46101.html",
        "The Commission is composed of 5 Commissioners, appointed by the President by and with the advice and consent of the Senate.",
        "a bench priced from its class title: 46 U.S.C. 46101 composes the Federal Maritime Commission of five Commissioners, one of whom the President designates as Chairman, so each of the other four is a member of the Commission, and 5 U.S.C. 5315 places 'Members, Federal Maritime Commission' at Level IV; the level is the office's and holds for each of the four alike",
        True,
    ),
    "exec-ind-misc-merit-systems-protection-board-mspb-director-administrator-chair-merit-systems-protection-board": (
        "Director / Administrator / Chair, Merit Systems Protection Board",
        "Chairman of the Merit Systems Protection Board", "III", "5314",
        "5 U.S.C. 1203", "mspb_5_usc_1203.html",
        "The President shall from time to time appoint, by and with the advice and consent of the Senate, one of the members of the Merit Systems Protection Board as the Chairman of the Board.",
        "the same office: 5 U.S.C. 1203 has the President appoint one member of the Merit Systems Protection Board as its Chairman, the Board's chief executive and administrative officer, and 5 U.S.C. 5314 places that Chairman at Level III; the graph names the post with its stamped 'Director / Administrator / Chair' template and the agency by name, and the Chairman is the head the template stands for",
        False,
    ),
    "exec-ind-misc-national-credit-union-administration-ncua-director-administrator-chair-national-credit-union-administration": (
        "Director / Administrator / Chair, National Credit Union Administration",
        "Chairman, National Credit Union Administration Board", "III", "5314",
        "12 U.S.C. 1752a", "ncua_12_usc_1752a.html",
        "In appointing the members of the Board, the President shall designate the Chairman.",
        "the same office: 12 U.S.C. 1752a puts the National Credit Union Administration under the management of a three-member Board whose Chairman the President designates, and 5 U.S.C. 5314 places that Chairman at Level III; the graph names the post with its stamped 'Director / Administrator / Chair' template and the agency by name, and the Board's Chairman is the head the template stands for",
        False,
    ),
    "exec-ind-misc-peace-corps-director-administrator-chair-peace-corps": (
        "Director / Administrator / Chair, Peace Corps",
        "Director of the Peace Corps", "III", "5314",
        "22 U.S.C. 2503", "peacecorps_22_usc_2503.html",
        "The President may appoint, by and with the advice and consent of the Senate, a Director of the Peace Corps and a Deputy Director of the Peace Corps.",
        "the same office: 22 U.S.C. 2503 provides for a Director of the Peace Corps appointed by the President with the Senate's consent, through whom the President exercises the chapter's functions, and 5 U.S.C. 5314 places that Director at Level III; the graph names the post with its stamped 'Director / Administrator / Chair' template and the agency by name, and the Director is the head the template stands for",
        False,
    ),
    "exec-ind-misc-selective-service-system-director-administrator-chair-selective-service-system": (
        "Director / Administrator / Chair, Selective Service System",
        "Director of Selective Service", "IV", "5315",
        "50 U.S.C. 3809", "sss_50_usc_3809.html",
        "There is established in the executive branch of the Government an agency to be known as the Selective Service System, and a Director of Selective Service who shall be the head thereof.",
        "the same office: 50 U.S.C. 3809 establishes the Selective Service System with a Director of Selective Service as its head, and 5 U.S.C. 5315 places that Director at Level IV; the graph names the post with its stamped 'Director / Administrator / Chair' template and the agency by name, and the Director is the head the template stands for",
        False,
    ),
    "exec-ind-misc-federal-labor-relations-authority-flra-director-administrator-chair-federal-labor-relations-authority": (
        "Director / Administrator / Chair, Federal Labor Relations Authority",
        "Chairman, Federal Labor Relations Authority", "IV", "5315",
        "5 U.S.C. 7104", "flra_5_usc_7104.html",
        "The President shall designate one member to serve as Chairman of the Authority.",
        "the same office: 5 U.S.C. 7104 composes the Federal Labor Relations Authority of three members and has the President designate one as Chairman, the Authority's chief executive and administrative officer, and 5 U.S.C. 5315 places that Chairman at Level IV; the graph names the post with its stamped 'Director / Administrator / Chair' template and the agency by name, and the Chairman is the head the template stands for",
        False,
    ),
    "exec-ind-misc-national-endowment-for-the-humanities-neh-director-administrator-chair-national-endowment-for-the-humanities": (
        "Director / Administrator / Chair, National Endowment for the Humanities",
        "Chairman of the National Endowment for the Humanities", "III", "5314",
        "20 U.S.C. 956", "neh_20_usc_956.html",
        "The Endowment shall be headed by a chairperson, who shall be appointed by the President, by and with the advice and consent of the Senate.",
        "the same office: 20 U.S.C. 956 puts a chairperson at the head of the National Endowment for the Humanities, appointed by the President with the Senate's consent, and 5 U.S.C. 5314 places the Chairman of the Endowment at Level III; the graph names the post with its stamped 'Director / Administrator / Chair' template and the agency by name, and the chairperson is the head the template stands for",
        False,
    ),
    "exec-ind-misc-national-transportation-safety-board-ntsb-director-administrator-chair-national-transportation-safety-board": (
        "Director / Administrator / Chair, National Transportation Safety Board",
        "Chairman, National Transportation Safety Board", "III", "5314",
        "49 U.S.C. 1111", "ntsb_49_usc_1111.html",
        "The President shall designate, by and with the advice and consent of the Senate, a Chairman of the Board.",
        "the same office: 49 U.S.C. 1111 composes the National Transportation Safety Board of five members and has the President designate a Chairman with the Senate's consent, and 5 U.S.C. 5314 places that Chairman at Level III; the graph names the post with its stamped 'Director / Administrator / Chair' template and the agency by name, and the Chairman is the head the template stands for",
        False,
    ),
    "exec-ind-misc-office-of-special-counsel-osc-director-administrator-chair-office-of-special-counsel": (
        "Director / Administrator / Chair, Office of Special Counsel",
        "Special Counsel of the Office of Special Counsel", "III", "5314",
        "5 U.S.C. 1211", "osc_5_usc_1211.html",
        "There is established the Office of Special Counsel, which shall be headed by the Special Counsel.",
        "the same office: 5 U.S.C. 1211 establishes the Office of Special Counsel headed by the Special Counsel, appointed by the President with the Senate's consent, and 5 U.S.C. 5314 places the Special Counsel at Level III; the graph names the post with its stamped 'Director / Administrator / Chair' template and the agency by name, and the Special Counsel is the head the template stands for",
        False,
    ),
    "exec-ind-misc-pension-benefit-guaranty-corporation-pbgc-director-administrator-chair-pension-benefit-guaranty-corporation": (
        "Director / Administrator / Chair, Pension Benefit Guaranty Corporation",
        "Director, Pension Benefit Guaranty Corporation", "III", "5314",
        "29 U.S.C. 1302", "pbgc_29_usc_1302.html",
        "the corporation shall be administered by a Director, who shall be appointed by the President, by and with the advice and consent of the Senate,",
        "the same office: 29 U.S.C. 1302 has the Pension Benefit Guaranty Corporation administered by a Director appointed by the President with the Senate's consent, and 5 U.S.C. 5314 places that Director at Level III; the graph names the post with its stamped 'Director / Administrator / Chair' template and the agency by name, and the Director is the head the template stands for",
        False,
    ),
    "exec-ind-misc-u-s-postal-rate-commission-postal-regulatory-commission-director-administrator-chair-u-s-postal-rate-commission-postal-regulatory-commission": (
        "Director / Administrator / Chair, U.S. Postal Rate Commission / Postal Regulatory Commission",
        "Chairman, Postal Regulatory Commission", "III", "5314",
        "39 U.S.C. 502", "prc_39_usc_502.html",
        "One of the Commissioners shall be designated as Chairman by, and shall serve in the position of Chairman at the pleasure of, the President.",
        "the same office: 39 U.S.C. 502 composes the Postal Regulatory Commission of five Commissioners, one of whom the President designates as Chairman, and 5 U.S.C. 5314 places that Chairman at Level III; the graph names the post with its stamped 'Director / Administrator / Chair' template and the agency by name with the Commission's former name beside its current one, and the Chairman is the head the template stands for",
        False,
    ),
    "exec-ind-misc-export-import-bank-of-the-u-s-director-administrator-chair-export-import-bank-of-the-u-s": (
        "Director / Administrator / Chair, Export-Import Bank of the U.S.",
        "President of the Export-Import Bank of Washington", "III", "5314",
        "12 U.S.C. 635a", "exim_12_usc_635a.html",
        "There shall be a President of the Export-Import Bank of the United States, who shall be appointed by the President of the United States by and with the advice and consent of the Senate, and who shall serve as chief executive officer",
        "the same office: 12 U.S.C. 635a creates a President of the Export-Import Bank of the United States as the Bank's chief executive officer, and 5 U.S.C. 5314 places the 'President of the Export-Import Bank of Washington' at Level III — the Schedule keeps the Bank's name before Pub. L. 90-267 renamed it in 1968, a rename the Code records in the notes to 12 U.S.C. 635 and this row relies on; the graph names the post with its stamped 'Director / Administrator / Chair' template and the agency by name, and the Bank's President is the head the template stands for",
        False,
    ),
    "exec-ind-misc-export-import-bank-of-the-u-s-deputy-director-vice-chair": (
        "Deputy Director / Vice Chair",
        "First Vice President of the Export-Import Bank of Washington", "IV", "5315",
        "12 U.S.C. 635a", "exim_12_usc_635a.html",
        "There shall be a Board of Directors of the Bank consisting of the President of the Export-Import Bank of the United States, who shall serve as Chairman, the First Vice President who shall serve as Vice Chairman, and three additional persons appointed by the President of the United States by and with the advice and consent of the Senate.",
        "the same office: 12 U.S.C. 635a(b) creates a First Vice President of the Export-Import Bank of the United States and 635a(c)(1) seats that officer on the Board as its Vice Chairman, and 5 U.S.C. 5315 places the 'First Vice President of the Export-Import Bank of Washington' at Level IV — the Schedule keeps the Bank's pre-1968 name, the rename the President's row already relies on; the graph names the post with its stamped 'Deputy Director / Vice Chair' template under the Bank, and the First Vice President is the Vice Chairman the template stands for",
        False,
    ),
    "exec-dept-doc-uspto-deputy-director": (
        "Deputy Director",
        "Deputy Under Secretary of Commerce for Intellectual Property and Deputy Director of the United States Patent and Trademark Office", "IV", "5315",
        "35 U.S.C. 3", "uspto_35_usc_3.html",
        "The Secretary of Commerce, upon nomination by the Director, shall appoint a Deputy Under Secretary of Commerce for Intellectual Property and Deputy Director of the United States Patent and Trademark Office",
        "the same office: 35 U.S.C. 3(b)(1) creates one officer holding the joint title Deputy Under Secretary of Commerce for Intellectual Property and Deputy Director of the United States Patent and Trademark Office, and 5 U.S.C. 5315 places that joint title at Level IV; the graph writes the bare 'Deputy Director' under the Office, and the row is keyed to that node by id",
        False,
    ),
    'exec-ind-misc-equal-employment-opportunity-commission-eeoc-director-administrator-chair-equal-employment-opportunity-commission': (
        'Director / Administrator / Chair, Equal Employment Opportunity Commission',
        'Chairman, Equal Employment Opportunity Commission', 'III', '5314',
        '42 U.S.C. 2000e-4', 'eeoc_42_usc_2000e-4.html',
        'The President shall designate one member to serve as Chairman of the Commission, and one member to serve as Vice Chairman.',
        "the same office: 42 U.S.C. 2000e-4(a) has the President designate one member of the Commission as its Chairman, and 5 U.S.C. 5314 places 'Chairman, Equal Employment Opportunity Commission' at Level III; the graph's stamped 'Director / Administrator / Chair' template stands for that Chairman, the only one of the three offices the Act creates",
        False,
    ),
    'exec-ind-misc-equal-employment-opportunity-commission-eeoc-deputy-director-vice-chair': (
        'Deputy Director / Vice Chair',
        'Members, Equal Employment Opportunity Commission (4)', 'IV', '5315',
        '42 U.S.C. 2000e-4', 'eeoc_42_usc_2000e-4.html',
        'The President shall designate one member to serve as Chairman of the Commission, and one member to serve as Vice Chairman.',
        "a Vice Chairman is a member of the Commission: 42 U.S.C. 2000e-4(a) has the President designate one member as Vice Chairman, 5 U.S.C. 5315 places the four members other than the Chairman at Level IV as 'Members, Equal Employment Opportunity Commission (4)', and only the Chairman is placed separately (5314); the graph's stamped 'Deputy Director / Vice Chair' template stands for that Vice Chairman, the one such office the Act creates",
        False,
    ),
    'exec-ind-misc-national-mediation-board-nmb-director-administrator-chair-national-mediation-board': (
        'Director / Administrator / Chair, National Mediation Board',
        'Chairman, National Mediation Board', 'III', '5314',
        '45 U.S.C. 154', 'nmb_45_usc_154.html',
        'The Mediation Board shall annually designate a member to act as chairman.',
        "the same office: 45 U.S.C. 154 Second has the Board annually designate a member to act as chairman, and 5 U.S.C. 5314 places 'Chairman, National Mediation Board' at Level III; the graph's stamped 'Director / Administrator / Chair' template stands for that chairman, the only one of the three offices the Act creates",
        False,
    ),
    'exec-ind-misc-national-endowment-for-the-arts-nea-director-administrator-chair-national-endowment-for-the-arts': (
        'Director / Administrator / Chair, National Endowment for the Arts',
        'Chairman of the National Endowment for the Arts the incumbent of which also serves as Chairman of the National Council on the Arts', 'III', '5314',
        '20 U.S.C. 954', 'nea_20_usc_954.html',
        'The Endowment shall be headed by a chairperson, to be known as the Chairperson of the National Endowment for the Arts, who shall be appointed by the President, by and with the advice and consent of the Senate.',
        "the same office: 20 U.S.C. 954(b)(1) has the Endowment headed by the Chairperson of the National Endowment for the Arts, and 5 U.S.C. 5314 places that Chairman at Level III; the graph's stamped 'Director / Administrator / Chair' template stands for that Chairperson, the only one of the three offices the Act creates, spelt with gender by the Schedule and without by the Act",
        False,
    ),
    'exec-dept-hud-ginnie-president-ginnie-mae': (
        'President, Ginnie Mae',
        'President, Government National Mortgage Association, Department of Housing and Urban Development', 'IV', '5315',
        '12 U.S.C. 1723', 'ginnie_12_usc_1723.html',
        'There is hereby established in the Department of Housing and Urban Development the position of President, Government National Mortgage Association, who shall be appointed by the President, by and with the advice and consent of the Senate.',
        'the same office: 12 U.S.C. 1723(a) establishes in the Department the position of President, Government National Mortgage Association, and 5 U.S.C. 5315 places it at Level IV; the graph names the Association by the name it trades under',
        False,
    ),
    'exec-dept-dol-whd-administrator-whd': (
        'Administrator, WHD',
        'Administrator, Wage and Hour Division, Department of Labor', 'IV', '5315',
        '29 U.S.C. 204', 'whd_29_usc_204.html',
        'There is created in the Department of Labor a Wage and Hour Division which shall be under the direction of an Administrator, to be known as the Administrator of the Wage and Hour Division',
        'the same office: 29 U.S.C. 204(a) creates the Wage and Hour Division under the direction of the Administrator of the Wage and Hour Division, and 5 U.S.C. 5315 places that Administrator at Level IV; the graph names the Division by its acronym',
        False,
    ),
    'exec-eop-omb-office-of-federal-procurement-policy-administrator-chief-office-of-federal-procurement-policy': (
        'Administrator / Chief, Office of Federal Procurement Policy',
        'Administrator for Federal Procurement Policy', 'III', '5314',
        '41 U.S.C. 1102', 'ofpp_41_usc_1102.html',
        'The head of the Office of Federal Procurement Policy is the Administrator for Federal Procurement Policy.',
        "the same office: 41 U.S.C. 1102(a) makes the Administrator for Federal Procurement Policy the head of the Office, and 5 U.S.C. 5314 places that Administrator at Level III; the graph's templated 'Administrator / Chief' stands for the head of the Office, which is that Administrator",
        False,
    ),
    'exec-eop-omb-office-of-federal-financial-management-administrator-chief-office-of-federal-financial-management': (
        'Administrator / Chief, Office of Federal Financial Management',
        'Controller, Office of Federal Financial Management, Office of Management and Budget', 'III', '5314',
        '31 U.S.C. 504', 'offm_31_usc_504.html',
        'There shall be at the head of the Office of Federal Financial Management a Controller, who shall be appointed by the President, by and with the advice and consent of the Senate.',
        "the same office: 31 U.S.C. 504(b) puts a Controller at the head of the Office of Federal Financial Management, and 5 U.S.C. 5314 places that Controller at Level III; the graph's templated 'Administrator / Chief' stands for the head of the Office, which the statute styles Controller",
        False,
    ),
    'exec-eop-omb-office-of-e-government-it-federal-cio-administrator-chief-office-of-e-government-it-federal-cio': (
        'Administrator / Chief, Office of E-Government & IT (Federal CIO)',
        'Administrator of the Office of Electronic Government', 'III', '5314',
        '44 U.S.C. 3602', 'egov_44_usc_3602.html',
        'There shall be at the head of the Office an Administrator who shall be appointed by the President.',
        "the same office: 44 U.S.C. 3602(a)-(b) establishes the Office of Electronic Government in the Office of Management and Budget with an Administrator at its head, and 5 U.S.C. 5314 places that Administrator at Level III; the graph's templated 'Administrator / Chief' stands for the head of the Office, which it names as the Office of E-Government & IT",
        False,
    ),
    'exec-eop-omb-director-omb': (
        'Director, OMB',
        'Director of the Office of Management and Budget', 'I', '5312',
        '31 U.S.C. 502', 'omb_31_usc_502.html',
        'The head of the Office of Management and Budget is the Director of the Office of Management and Budget.',
        'the same office: 31 U.S.C. 502(a) makes the Director the head of the Office, and 5 U.S.C. 5312 places the Director of the Office of Management and Budget at Level I; the graph names the Office by its acronym',
        False,
    ),
    'exec-eop-omb-deputy-director-omb': (
        'Deputy Director, OMB',
        'Deputy Director of the Office of Management and Budget', 'II', '5313',
        '31 U.S.C. 502', 'omb_31_usc_502.html',
        'The Office has a Deputy Director of the Office of Management and Budget, appointed by the President, by and with the advice and consent of the Senate.',
        'the same office: 31 U.S.C. 502(b) gives the Office a Deputy Director, and 5 U.S.C. 5313 places the Deputy Director of the Office of Management and Budget at Level II (the Deputy Director for Management is placed separately and is a separate node here); the graph names the Office by its acronym',
        False,
    ),
    'exec-dept-dot-phmsa-administrator-phmsa': (
        'Administrator, PHMSA',
        'Administrator, Pipeline and Hazardous Materials Safety Administration', 'III', '5314',
        '49 U.S.C. 108', 'phmsa_49_usc_108.html',
        'The head of the Administration shall be the Administrator who shall be appointed by the President, by and with the advice and consent of the Senate',
        "the same office: 49 U.S.C. 108(c) makes the Administrator the head of the Pipeline and Hazardous Materials Safety Administration, and 5 U.S.C. 5314 places that Administrator at Level III; the graph names the Administration by its acronym, and OPM's current export lists the post at EX-III under it",
        False,
    ),
    'exec-regulatory-cpsc-commissioner-4': (
        'Commissioner (×4)',
        'Members, Consumer Product Safety Commission (4)', 'IV', '5315',
        '15 U.S.C. 2053', 'cpsc_15_usc_2053.html',
        'An independent regulatory commission is hereby established, to be known as the Consumer Product Safety Commission, consisting of five Commissioners who shall be appointed by the President, by and with the advice and consent of the Senate.',
        "a class title: 5 U.S.C. 5315 places 'Members, Consumer Product Safety Commission (4)' at Level IV, the four Commissioners other than the Chairman (placed separately at 5314), and 15 U.S.C. 2053(a) composes the Commission of five Commissioners; the graph's bench of four is exactly the four the Code counts, and the count is checked on every run",
        True,
    ),
    'exec-regulatory-sec-commissioner-4': (
        'Commissioner (×4)',
        'Members, Securities and Exchange Commission', 'IV', '5315',
        '15 U.S.C. 78d', 'sec_15_usc_78d.html',
        'to be composed of five commissioners to be appointed by the President by and with the advice and consent of the Senate',
        "a class title: 5 U.S.C. 5315 places 'Members, Securities and Exchange Commission' at Level IV, and the Chairman separately at 5314; 15 U.S.C. 78d(a) composes the Commission of five commissioners, so the bench of four is the members other than the Chairman",
        True,
    ),
}
#: Reviewed rows whose BASIS is an instrument the Code prints outside its
#: sections rather than a section of it (since 2026-10-07). Same nine fields
#: as US_CODE_REVIEWED_IDENTIFICATIONS -- the citation is the instrument's,
#: the fixture the page it is printed on -- plus the instrument id. Mirrors
#: statutory_schedule.REVIEWED_INSTRUMENT_ROWS.
US_CODE_REVIEWED_INSTRUMENT_IDENTIFICATIONS = {
    "exec-regulatory-sec-chair-sec": (
        "Chair, SEC",
        "Chairman, Securities and Exchange Commission", "III", "5314",
        "Reorganization Plan No. 10 of 1950, §3", "reorganization_plans_5_usc_app_govinfo2024.html",
        "The functions of the Commission with respect to choosing a Chairman from among the Commissioners "
        "composing the Commission are hereby transferred to the President.",
        "the office under the graph's 'Chair' is the Chairman: Reorganization Plan No. 10 of 1950, a plan "
        "the President transmitted under the Reorganization Act of 1949 and which took effect May 24, 1950, "
        "transfers to the President the choosing of a Chairman from among the Commissioners (§3) and vests "
        "the Commission's executive and administrative functions in that Chairman (§1(a)); 5 U.S.C. 5314 "
        "places the Chairman, Securities and Exchange Commission at Level III; 15 U.S.C. 78d composes the "
        "Commission and designates no Chairman, which is why the basis is the Plan",
        False,
        "reorganization-plan-no-10-of-1950",
    ),
}

# Instruments the Code prints OUTSIDE its sections (since 2026-10-07): the
# Reorganization Plans in Title 5's Appendix, and the two chambers' pay
# orders, which the Code reprints only in the Statutory Notes beneath 2 U.S.C.
# 4571 and 4532 -- beneath the cut `uscode_operative_text` makes, on pages
# whose Amendments notes print struck-out law. Mirrors
# notes_instruments.INSTRUMENTS and is read here with this file's own stdlib
# reader, importing nothing from the module it checks: ONE instrument, located
# by its own printed heading, up to the next heading of the same kind; never
# an Amendments note, never text after "Prior to amendment"; a quote must sit
# outside the publisher's square-bracketed insertions.
#: id -> (kind, fixture, heading, name, issuer, date, effective, printedIn,
#: notes section or None, issuing officer or None)
NOTES_INSTRUMENTS = {
    "reorganization-plan-no-10-of-1950": (
        "reorganization_plan", "reorganization_plans_5_usc_app_govinfo2024.html",
        "REORGANIZATION PLAN NO. 10 OF 1950", "Reorganization Plan No. 10 of 1950", "the President",
        "March 13, 1950", "Eff. May 24, 1950, 15 F.R. 3175, 64 Stat. 1265",
        "5 U.S.C. App., Reorganization Plans", None, None,
    ),
    "reorganization-plan-no-3-of-1970": (
        "reorganization_plan", "reorganization_plans_5_usc_app_govinfo2024.html",
        "REORGANIZATION PLAN NO. 3 OF 1970", "Reorganization Plan No. 3 of 1970", "the President",
        "July 9, 1970",
        "Eff. Dec. 2, 1970, 35 F.R. 15623, 84 Stat. 2086, as amended Pub. L. 98–80, §2(a)(2), (b)(2), "
        "(c)(2)(C), Aug. 23, 1983, 97 Stat. 485, 486",
        "5 U.S.C. App., Reorganization Plans", None, None,
    ),
    "reorganization-plan-no-4-of-1970": (
        "reorganization_plan", "reorganization_plans_5_usc_app_govinfo2024.html",
        "REORGANIZATION PLAN NO. 4 OF 1970", "Reorganization Plan No. 4 of 1970", "the President",
        "July 9, 1970",
        "Eff. Oct. 3, 1970, 35 F.R. 15627, 84 Stat. 2090, as amended Pub. L. 94–461, §4(c)(1), Oct. 8, "
        "1976, 90 Stat. 1969; Pub. L. 95–219, §3(a)(1), Dec. 28, 1977, 91 Stat. 1613; Pub. L. 98–498, "
        "title III, §320(c)(3), Oct. 19, 1984, 98 Stat. 2309; Pub. L. 99–659, title IV, §407(d), Nov. 14, "
        "1986, 100 Stat. 3739; Pub. L. 112–166, §2(b)(1), Aug. 10, 2012, 126 Stat. 1283",
        "5 U.S.C. App., Reorganization Plans", None, None,
    ),
    "reorganization-plan-no-3-of-1979": (
        "reorganization_plan", "reorganization_plans_5_usc_app_govinfo2024.html",
        "REORGANIZATION PLAN NO. 3 OF 1979", "Reorganization Plan No. 3 of 1979", "the President",
        "September 25, 1979",
        "44 F.R. 69273, 93 Stat. 1381, as amended Pub. L. 97–195, §1(c)(6), June 16, 1982, 96 Stat. 115; "
        "Pub. L. 97–377, title I, §122, Dec. 21, 1982, 96 Stat. 1913; Pub. L. 117–328, div. BB, title VI, "
        "§604, Dec. 29, 2022, 136 Stat. 5566",
        "5 U.S.C. App., Reorganization Plans", None, None,
    ),
    "order-of-the-president-pro-tempore-2024-03-25": (
        "chamber_pay_order", "senate_pay_order_2_usc_4571_govinfo2024.html",
        "Order of the President Pro Tempore of the United States Senate",
        "Order of the President pro tempore of the Senate of March 25, 2024",
        "the President pro tempore of the Senate", "March 25, 2024",
        "Sections 1 through 10 of this Order are effective on and after January 1, 2024.",
        "a Statutory Note to 2 U.S.C. 4571, 2024 edition of the United States Code",
        "2 U.S.C. 4571", "President pro tempore",
    ),
    "order-of-the-speaker-2025-01-17": (
        "chamber_pay_order", "house_pay_order_2_usc_4532_govinfo2024.html",
        "Order of the Speaker of the House of Representatives",
        "Order of the Speaker of the House of Representatives of January 17, 2025",
        "the Speaker of the House of Representatives", "January 17, 2025",
        "This Order shall be effective January 1, 2025, and each provision herein shall continue in place "
        "until such time as it is superseded by the issuance of a future Order.",
        "a Statutory Note to 2 U.S.C. 4532, 2024 edition of the United States Code",
        "2 U.S.C. 4532", "Speaker",
    ),
}
NOTES_INSTRUMENT_LATER_ORDER_CAUTION = (
    "This is the {name}, as the 2024 edition of the United States Code reprints it in a Statutory Note to "
    "{section}. A later order of the {officer} exists that this repository has not read, and it may have "
    "changed this rate."
)
_NOTES_INSTRUMENT_CACHE = {}


def notes_instrument_caution(instrument_id):
    """The later-order caution an order-based record must carry, or None for
    an instrument that is not a pay order."""
    spec = NOTES_INSTRUMENTS.get(instrument_id)
    if spec is None or spec[0] != "chamber_pay_order":
        return None
    return NOTES_INSTRUMENT_LATER_ORDER_CAUTION.format(name=spec[3], section=spec[8], officer=spec[9])


def _notes_flat(markup):
    """Markup to text, stdlib-only: comments dropped (GPO prints
    `<!-- PDFPage:N -->` mid-word), tags spaced, entities unescaped,
    whitespace folded."""
    import html as _html

    out = []
    i = 0
    while i < len(markup):
        if markup.startswith("<!--", i):
            j = markup.find("-->", i)
            i = len(markup) if j < 0 else j + 3
            continue
        if markup[i] == "<":
            j = markup.find(">", i)
            out.append(" ")
            i = len(markup) if j < 0 else j + 1
            continue
        out.append(markup[i])
        i += 1
    return " ".join(_html.unescape("".join(out)).split())


def _notes_drop_signatures(raw):
    """Remove every `presidential-signature` paragraph: it names the official
    who signed, which nothing here reads."""
    out = raw
    marker = '<p class="presidential-signature"'
    while True:
        i = out.find(marker)
        if i < 0:
            return out
        j = out.find("</p>", i)
        out = out[:i] + " " + (out[j + 4:] if j >= 0 else "")


def _notes_field_spans(raw, field):
    spans = []
    start_tag, end_tag = "<!-- field-start:{} -->".format(field), "<!-- field-end:{} -->".format(field)
    i = raw.find(start_tag)
    while i >= 0:
        j = raw.find(end_tag, i)
        if j < 0:
            break
        spans.append((i, j + len(end_tag)))
        i = raw.find(start_tag, j)
    return spans


def _notes_elements(raw, open_prefix, close, lo=0, hi=None):
    """(start, end, flat text) of every element opening with `open_prefix`."""
    hi = len(raw) if hi is None else hi
    found = []
    i = raw.find(open_prefix, lo)
    while 0 <= i < hi:
        j = raw.find(close, i)
        if j < 0:
            break
        inner_start = raw.find(">", i) + 1
        found.append((i, j + len(close), _notes_flat(raw[inner_start:j])))
        i = raw.find(open_prefix, j)
    return found


def notes_instrument_text(instrument_id):
    """{'text', 'amendments'} for one instrument from its committed page, or
    a string saying why it cannot be read. The page's digest is checked
    against its .meta.json first."""
    if instrument_id in _NOTES_INSTRUMENT_CACHE:
        return _NOTES_INSTRUMENT_CACHE[instrument_id]
    spec = NOTES_INSTRUMENTS.get(instrument_id)
    result = None
    if spec is None:
        result = "names an instrument {!r} this gate does not mirror".format(instrument_id)
    else:
        kind, fixture, heading, _name, _issuer, date_text, effective = spec[:7]
        path = US_CODE_BASIS_FIXTURE_DIR / fixture
        meta_path = path.with_name(path.name + ".meta.json")
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            raw = path.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            meta, raw = None, None
        if raw is None:
            result = "cites {!r}, which is not committed with its .meta.json".format(fixture)
        elif str(meta.get("sha256") or "").lower() != fixture_digest(path):
            result = "cites {!r}, whose bytes are not the ones its fetch recorded".format(fixture)
        else:
            raw = _notes_drop_signatures(raw)
            body = None
            if kind == "reorganization_plan":
                heads = [h for h in _notes_elements(raw, '<h2 class="reorganizationplan-head"', "</h2>") if h[2] == heading]
                if len(heads) != 1:
                    result = "cannot find {!r} printed once as a plan heading".format(heading)
                else:
                    start = heads[0][1]
                    ends = [e for e in (raw.find('<h2 class="reorganizationplan-head"', start),
                                        raw.find("<!-- field-end:reorganizationplan -->", start)) if e > 0]
                    body = raw[start:min(ends)] if ends else None
                    if body is not None:
                        for s, _e, text in _notes_elements(body, '<h4 class="note-head"', "</h4>"):
                            if text == "Message of the President":
                                body = body[:s]
                                break
                        subheads = _notes_elements(body, '<h4 class="reorganizationplan-subhead"', "</h4>")
                        flat = _notes_flat(body)
                        if not subheads or subheads[0][2] != effective:
                            result = "{} is not printed with the effective line the mirror names".format(heading)
                        elif ("in Congress assembled, {}, pursuant to".format(date_text)) not in flat:
                            result = "{} is not printed as transmitted {}".format(heading, date_text)
            else:
                lo = raw.find("<!-- field-start:notes -->")
                hi = raw.find("<!-- field-end:notes -->")
                amendments = _notes_field_spans(raw, "amendment-note")
                heads = [h for h in _notes_elements(raw, '<h4 class="note-head"', "</h4>", lo, hi) if h[2] == heading] if 0 <= lo < hi else []
                if len(heads) != 1:
                    result = "cannot find {!r} printed once as a note heading".format(heading)
                elif any(s <= heads[0][0] < e for s, e in amendments):
                    result = "{!r} is printed inside an Amendments note".format(heading)
                else:
                    after = _notes_elements(raw, '<h4 class="note-head"', "</h4>", heads[0][1], hi)
                    date_line = after[0] if after and not raw[heads[0][1]:after[0][0]].strip() else None
                    if date_line is None or not (date_line[2] == date_text or date_line[2].endswith(", " + date_text)):
                        result = "{!r} is not followed by a date line ending {!r}".format(heading, date_text)
                    else:
                        start = date_line[1]
                        ends = [raw.find("<!-- field-start:miscellaneous-note -->", start), hi]
                        ends.extend(h[0] for h in _notes_elements(raw, '<h4 class="note-head"', "</h4>", start, hi)
                                    if h[2].startswith("Order of the "))
                        body = raw[start:min(e for e in ends if e > 0)]
                        for s, e in reversed(_notes_field_spans(body, "amendment-note")):
                            body = body[:s] + " " + body[e:]
                        if effective not in _notes_flat(body):
                            result = "{} does not print the effective sentence the mirror names".format(heading)
            if result is None and body is not None:
                text = _notes_flat(body)
                for marker in ("Prior to amendment", "read as follows"):
                    if marker in text:
                        text = text[: text.find(marker)].strip()
                result = {
                    "text": text,
                    "amendments": " ".join(_notes_flat(raw[s:e]) for s, e in _notes_field_spans(raw, "amendment-note")),
                    "url": str(meta.get("url") or ""),
                    "sha256": fixture_digest(path),
                }
            elif result is None:
                result = "cannot separate {} from the page".format(heading)
    _NOTES_INSTRUMENT_CACHE[instrument_id] = result
    return result


def notes_quote_problem(instrument_id, quote):
    """None when `quote` is the instrument's own words outside the publisher's
    square-bracketed insertions; otherwise what is wrong."""
    read = notes_instrument_text(instrument_id)
    if not isinstance(read, dict):
        return read
    text = read["text"]
    if not quote:
        return "quotes nothing"
    spans = []
    depth_start = None
    for index, char in enumerate(text):
        if char == "[":
            depth_start = index
        elif char == "]" and depth_start is not None:
            spans.append((depth_start, index + 1))
            depth_start = None
    at = text.find(quote)
    while at >= 0:
        if not any(s <= at and at + len(quote) <= e for s, e in spans):
            return None
        at = text.find(quote, at + 1)
    if quote in text:
        return "quotes only the publisher's square-bracketed insertion, not the instrument"
    if quote in read["amendments"]:
        return "quotes an Amendments note, which prints the law as it used to read"
    return "quotes a sentence the instrument does not print"


def notes_instrument_block_violations(block, instrument_id, what, say):
    """The instrument block a record carries must be the mirrored instrument,
    named, dated and attributed as printed, cited to the committed page, and
    -- for a pay order -- carrying the later-order caution."""
    spec = NOTES_INSTRUMENTS.get(instrument_id)
    if spec is None:
        say("{} names an instrument this gate does not mirror".format(what))
        return
    if not isinstance(block, dict):
        say("{} rests on {} without publishing which instrument it is".format(what, spec[3]))
        return
    kind, fixture, heading, name, issuer, date_text, effective, printed_in = spec[:8]
    for key, wanted in (("id", instrument_id), ("kind", kind), ("name", name), ("heading", heading),
                        ("issuer", issuer), ("date", date_text), ("effective", effective), ("printedIn", printed_in)):
        if str(block.get(key) or "") != wanted:
            say("{} records the instrument's {} as {!r}; it is printed {!r}".format(what, key, block.get(key), wanted))
    read = notes_instrument_text(instrument_id)
    if not isinstance(read, dict):
        say("{} {}".format(what, read))
        return
    if str(block.get("documentSha256") or "").lower() != read["sha256"]:
        say("{} names a digest that is not the committed page's".format(what))
    if str(block.get("url") or "") != read["url"] or not is_us_code_document_url(block.get("url")):
        say("{} does not cite the page the instrument was read from ({!r})".format(what, block.get("url")))
    caution = notes_instrument_caution(instrument_id)
    if caution is not None and str(block.get("laterOrderCaution") or "") != caution:
        say("{} rests on {} without the caution that a later order may have changed it".format(what, name))
    if caution is None and block.get("laterOrderCaution"):
        say("{} carries a later-order caution on an instrument that is not a pay order".format(what))


_US_CODE_OPERATIVE_CACHE = {}


def uscode_operative_text(path):
    """A committed uscode.house.gov page's OPERATIVE text, stdlib-only.

    Tags stripped, entities unescaped, whitespace folded, and cut at the first
    of the publisher's note headings -- "Historical and Revision Notes",
    "Editorial Notes", "Statutory Notes" -- so a sentence the page prints only
    as prior or repealed text is not on the law's side of the line. Written
    against the bytes rather than imported from the module it checks.
    """
    import html as _html

    key = str(path)
    if key not in _US_CODE_OPERATIVE_CACHE:
        try:
            raw = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            _US_CODE_OPERATIVE_CACHE[key] = ""
            return ""
        text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
        text = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()
        start = re.search(r"\u00a7\s?\d+[A-Za-z]{0,2}(?:[-\u2013]\d+)?\.", text)
        body = text[start.start():] if start else text
        cuts = [body.find(h) for h in ("Historical and Revision Notes", "Editorial Notes", "Statutory Notes")]
        cuts = [c for c in cuts if c > 0]
        _US_CODE_OPERATIVE_CACHE[key] = body[: min(cuts)].strip() if cuts else ""
    return _US_CODE_OPERATIVE_CACHE[key]

EXECUTIVE_SCHEDULE_PAY_PLAN = "EX"
EXECUTIVE_SCHEDULE_EFFECTIVE = "2026-01-01"
EXECUTIVE_SCHEDULE_EFFECTIVE_TEXT = "Effective January 2026"
# The page's own notes, mirrored for the same reason the rates are. The panel
# prints these inside quotation marks as "the table's own note", so an
# unchecked footnote list is a channel for a fabricated quotation attributed
# to OPM — a red team published "no pay freeze applies", the reverse of what
# the page says, and every other check passed.
EXECUTIVE_SCHEDULE_FOOTNOTES = (
    "Under a provision in the Continuing Appropriations Act, 2026 (November 12, 2025), the freeze "
    "on the payable pay rates for the Vice President and certain senior political appointees "
    "continues through January 30, 2026. Future Congressional action will determine whether these "
    "frozen rates continue beyond that date.",
)
# OPM's Salary Table 2026-GS, mirrored as the fifteen (step 1, step 10) pairs a
# published range can be checked against, and pinned to BOTH committed
# renderings of the table by tests/test_gs_pay.py -- the PDF the records cite
# and the HTML page beside it. A range published from a grade the mirror does
# not have, or with bounds the table does not print, is refused here. Base pay
# before locality: the table states no locality adjustment, and the block must
# say so in the words gs_pay.GS_BASE_BEFORE_LOCALITY carries.
GENERAL_SCHEDULE_TABLE = "Salary Table 2026-GS"
GENERAL_SCHEDULE_EFFECTIVE = "2026-01-01"
GENERAL_SCHEDULE_EFFECTIVE_TEXT = "Effective January 2026"
GENERAL_SCHEDULE_RANGES = {
    "1": (22_584.0, 28_248.0),
    "2": (25_393.0, 31_953.0),
    "3": (27_708.0, 36_024.0),
    "4": (31_103.0, 40_436.0),
    "5": (34_799.0, 45_239.0),
    "6": (38_791.0, 50_428.0),
    "7": (43_106.0, 56_039.0),
    "8": (47_738.0, 62_057.0),
    "9": (52_727.0, 68_549.0),
    "10": (58_064.0, 75_479.0),
    "11": (63_795.0, 82_938.0),
    "12": (76_463.0, 99_404.0),
    "13": (90_925.0, 118_204.0),
    "14": (107_446.0, 139_684.0),
    "15": (126_384.0, 164_301.0),
}
GENERAL_SCHEDULE_BASE_BEFORE_LOCALITY = (
    "base General Schedule rates before locality pay; the table states no locality adjustment"
)
# The SES and SL/ST structure tables: two rows each, a minimum and a maximum,
# for agencies with and without a certified performance appraisal system.
# Mirrored as the page prints them and pinned by tests/test_gs_pay.py. The two
# tables print identical figures, which is exactly why a block must name the
# table for its own pay plan: a SL/ST range citing the SES table would carry
# every right number and the wrong document.
PAY_STRUCTURE_TABLES = {
    "senior_executive_service": {
        "table": "Salary Table No. 2026-ES",
        "payPlans": ("ES",),
        "rows": (
            ("Agencies with a Certified SES Performance Appraisal System", 151_661.0, 228_000.0),
            ("Agencies without a Certified SES Performance Appraisal System", 151_661.0, 209_600.0),
        ),
    },
    "senior_level": {
        "table": "Salary Table No. 2026-SL/ST",
        "payPlans": ("SL", "ST"),
        "rows": (
            ("Agencies with a Certified SL/ST Performance Appraisal System", 151_661.0, 228_000.0),
            ("Agencies without a Certified SL/ST Performance Appraisal System", 151_661.0, 209_600.0),
        ),
    },
}
# The committed documents each kind of range cites, so the gate can recompute
# the digest a block names from the bytes on disk. The GS block cites the PDF
# and carries the HTML's digest as corroboration; both are checked.
GRADE_PAY_FIXTURES = {
    "general_schedule_grade": (
        Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "opm" / "pay" / "general_schedule_2026.pdf",
        Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "opm" / "pay" / "general_schedule_2026.html",
    ),
    "senior_executive_service": (
        Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "opm" / "pay" / "senior_executive_service_2026.html",
    ),
    "senior_level": (
        Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "opm" / "pay" / "senior_level_2026.html",
    ),
}
GRADE_PAY_UNITS_KIND = {
    "general_schedule_grade": "currency_mark_on_the_columns_first_figure",
    "senior_executive_service": "currency_mark_on_the_printed_figure",
    "senior_level": "currency_mark_on_the_printed_figure",
}
# OPM's CURRENT PLUM export (data_pipeline/verification/plum_current.py). The
# gate re-reads the committed file by each block's own keys, projecting ONLY
# these columns by header index: the two name columns and the unique-ID column
# are never materialised here any more than in the module, and
# tests/test_plum_current.py plants a sentinel in them to prove it.
PLUM_CURRENT_FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "opm" / "plum" / "escs_pbpub_download-data.csv"
PLUM_CURRENT_COLUMNS = (
    "Agency", "Organization", "Position Title", "Position Status", "Appointment Type", "Level, Grade, or Pay", "Pay Plan",
)
PLUM_CURRENT_LIVE_STATUSES = ("Filled", "Vacant")
PLUM_CURRENT_SOURCE = "opm_plum_current_export"
PLUM_CURRENT_METHOD = "listed_in_opm_current_plum_export"
PLUM_CURRENT_PLACEMENT_METHOD = "listed_under_organization_in_opm_current_plum_export"
#: plum_current.SCOPE_OFFICE_NAMED_FOR_THE_POST mirrored: a listing the export
#: files under a sub-organisation named for the title itself, scoped to the
#: agency's own children because this graph has no node for that office.
PLUM_CURRENT_SCOPE_OFFICE_NAMED_FOR_THE_POST = "office_named_for_the_post"
#: plum_current.SCOPE_TITLE_NAMES_ITS_ORGANISATION mirrored: a listing whose
#: title names its own organisation after its last comma ("DIRECTOR, FOREIGN
#: ASSETS CONTROL"), filed by the export under a sub-organisation this graph
#: has no node for. The unit the title names must be the node's tree parent,
#: and no placement may be claimed from such a listing.
PLUM_CURRENT_SCOPE_TITLE_NAMES_ITS_ORGANISATION = "title_names_its_organisation"
#: plum_current.SCOPE_TITLE_NAMES_THE_OFFICE_IT_IS_FILED_UNDER mirrored: a
#: listing whose title's organisation half after its last comma IS the
#: sub-organisation the export files it under ("DIRECTOR, BUREAU OF
#: COMPETITION" under "BUREAU OF COMPETITION"), an office this graph has no
#: node for; the post must sit directly under the agency and answer to the
#: WHOLE title. The placement it claims is the office-named-for-the-post
#: rule's, under the agency.
PLUM_CURRENT_SCOPE_TITLE_NAMES_THE_OFFICE_IT_IS_FILED_UNDER = "title_names_the_office_it_is_filed_under"
#: plum_current.SCOPE_TITLE_NAMES_THE_OFFICE_IT_IS_FILED_UNDER_BENEATH_THE_AGENCY
#: mirrored: the fourth pass's listing reaching a post beneath the agency, not
#: its direct child. The agency must be among the post's ancestors above its
#: parent, the WHOLE title must answer to exactly one post beneath that
#: agency, and no placement may be claimed from such a listing.
PLUM_CURRENT_SCOPE_TITLE_NAMES_THE_OFFICE_BENEATH_THE_AGENCY = "title_names_the_office_it_is_filed_under_beneath_the_agency"
PLUM_CURRENT_SCOPE_RULES = (PLUM_CURRENT_SCOPE_OFFICE_NAMED_FOR_THE_POST, PLUM_CURRENT_SCOPE_TITLE_NAMES_ITS_ORGANISATION,
                            PLUM_CURRENT_SCOPE_TITLE_NAMES_THE_OFFICE_IT_IS_FILED_UNDER,
                            PLUM_CURRENT_SCOPE_TITLE_NAMES_THE_OFFICE_BENEATH_THE_AGENCY)
#: plum_current.CODE_CONTRADICTED_LISTINGS mirrored by node id: posts whose
#: export listing the U.S. Code's Executive Schedule contradicts (CURATION.md
#: §19.20). No current PLUM listing may be published on any of them.
PLUM_CURRENT_CODE_CONTRADICTED = frozenset({
    "exec-regulatory-nrc-director-office-of-nuclear-reactor-regulation",
    "exec-regulatory-nrc-director-office-of-nuclear-material-safety-safeguards",
    "exec-regulatory-nrc-director-office-of-nuclear-regulatory-research",
    "exec-ind-opm-associate-director-merit-system-accountability-compliance",
})
#: whitehouse_pay.RANK_PREFIXES mirrored, in the gate's own key form.
PLUM_RANK_PREFIXES = (
    "deputy assistant to the president and ",
    "special assistant to the president and ",
    "assistant to the president and ",
)
PLUM_CURRENT_PAY_UNITS_KIND = "currency_mark_on_the_printed_figure"
_PLUM_CURRENT_CACHE = {}
_FIXTURE_DIGESTS = {}


def fixture_digest(path):
    """sha256 of a committed fixture, computed once per run."""
    import hashlib as _hashlib

    key = str(path)
    if key not in _FIXTURE_DIGESTS:
        try:
            _FIXTURE_DIGESTS[key] = _hashlib.sha256(Path(path).read_bytes()).hexdigest()
        except OSError:
            _FIXTURE_DIGESTS[key] = None
    return _FIXTURE_DIGESTS[key]


# The U.S. Courts' own Judicial Compensation table, mirrored for the same
# reason and pinned the same way: tests/test_judicial_pay.py parses
# tests/fixtures/uscourts/judicial_compensation.html and asserts equality.
JUDICIAL_COMPENSATION_YEAR = "2026"
JUDICIAL_COMPENSATION_TIERS = {
    "district judges": 249_900.0,
    "circuit judges": 264_900.0,
    "associate justices": 306_600.0,
    "chief justice": 320_700.0,
}
# The page carries a footnote (fn1) about two historical adjustments that
# does not apply to the current row; this module's records never carry it
# because it is about years this module does not price, but the field
# exists on every record and the gate checks whatever list is actually there
# against this mirror, empty or not.
JUDICIAL_COMPENSATION_FOOTNOTES: tuple[str, ...] = ()

# ---------------------------------------------------------------------------
# A figure NO document states: the four statutory parity provisions, mirrored
# by node id with the sentence each one prints and the tier it names. Keyed by
# id for a reason sharper than the Senate case: three of the four price the
# identical $249,900 from three different statutes, so a record moved between
# them keeps a correct figure, a correct tier and a real citation, and only
# the node's own identity tells them apart. Pinned against
# `derived_pay.PARITY_PROVISIONS` — and against the committed sections' own
# OPERATIVE text — by tests/test_derived_pay.py.
DERIVED_PAY_SOURCE = "statutory_parity_derived_pay"
DERIVED_PAY_METHOD = "parity_provision_joined_to_the_judicial_compensation_table"
DERIVED_PAY_TABLE_URL = (
    "https://www.uscourts.gov/about-federal-courts/about-federal-judges/judicial-compensation"
)
DERIVED_PAY_STATUTE_HOST = "uscode.house.gov"
#: The hosts a derived row's statute may be read from (mirrors
#: derived_pay.STATUTE_HOSTS): the OLRC's prelim edition, and since 2026-10-05
#: the Government Publishing Office's annual edition, read when the first host
#: served nothing but a maintenance page.
DERIVED_PAY_STATUTE_HOSTS = ("uscode.house.gov", "www.govinfo.gov")


def is_us_code_document_url(url):
    """A URL this pipeline reads a section of the Code from: the OLRC's own
    host, or GPO's rendering of a dated edition on www.govinfo.gov -- whose
    package id carries "USCODE-". govinfo also publishes the Government Manual
    and OMB's database, which are not statutes and may sit among a node's own
    sources, so the host alone is not the test."""
    text = str(url or "")
    if "uscode.house.gov" in text:
        return True
    return "www.govinfo.gov" in text and ("USCODE-" in text or "/link/uscode/" in text)


def us_code_url_names_section(url, citation):
    """Whether a URL addresses the section a citation names, on either host
    this pipeline reads the Code from: the OLRC's granule id
    ("title42-section6612"), or GPO's rendering on www.govinfo.gov -- its link
    service ("/link/uscode/42/6612") or the granule it resolves to
    ("USCODE-2024-title42-...-sec6612.htm"). A section number may carry a
    letter and a dashed suffix (42 U.S.C. 2000e-4, 2 U.S.C. 136a-2); every
    form prints both."""
    text = str(url or "")
    parts = re.match(r"^(\d+) U\.S\.C\. (\d+[A-Za-z]?(?:-\d+)?)$", str(citation or ""))
    if not parts:
        return False
    title, section = parts.group(1), parts.group(2)
    if host_of(text) == US_CODE_HOST:
        return "title{}-section{}".format(title, section) in text
    if host_of(text) == "www.govinfo.gov" and is_us_code_document_url(text):
        if re.search(r"/link/uscode/{}/{}(?:[?#]|$)".format(re.escape(title), re.escape(section)), text):
            return True
        return "USCODE-" in text and "title{}".format(title) in text and re.search(r"-sec{}\.htm".format(re.escape(section)), text) is not None
    return False
#: node id -> (citation, tier, the sentence the section's operative text prints)
DERIVED_PAY_PROVISIONS = {
    "jud-specialized-tax-chief-judge-tax-court": (
        "26 U.S.C. 7443(c)(1)",
        "district judges",
        "Each judge shall receive salary at the same rate and in the same installments "
        "as judges of the district courts of the United States.",
    ),
    "jud-specialized-claims-chief-judge-cfc": (
        "28 U.S.C. 172(b)",
        "district judges",
        "Each judge shall receive a salary at the rate of pay, and in the same manner, "
        "as judges of the district courts of the United States.",
    ),
    "jud-specialized-caaf-chief-judge-caaf": (
        "10 U.S.C. 942(d)",
        "circuit judges",
        "Each judge of the court is entitled to the same salary and travel allowances as are, "
        "and from time to time may be, provided for judges of the United States Courts of Appeals.",
    ),
    "jud-specialized-cavc-chief-judge-cavc": (
        "38 U.S.C. 7253(e)",
        "district judges",
        "Each judge of the Court shall receive a salary at the same rate as is received by "
        "judges of the United States district courts.",
    ),
}
#: Each court's bench node takes its chief judge's provision: "Each judge"
#: covers them all. Mirrors derived_pay.BENCH_NODES.
DERIVED_PAY_BENCHES = {
    "jud-specialized-tax-judge-18": "jud-specialized-tax-chief-judge-tax-court",
    "jud-specialized-claims-judge-15": "jud-specialized-claims-chief-judge-cfc",
    "jud-specialized-caaf-judge-4": "jud-specialized-caaf-chief-judge-caaf",
    "jud-specialized-cavc-judge-8": "jud-specialized-cavc-chief-judge-cavc",
}
for _bench, _chief in DERIVED_PAY_BENCHES.items():
    DERIVED_PAY_PROVISIONS[_bench] = DERIVED_PAY_PROVISIONS[_chief]
#: Two judicial-branch offices paid at a judge's rate, since 2026-09-28. The
#: FJC row is a CHAIN: 28 U.S.C. 626 pays its Director what the Administrative
#: Office's Director is paid, and 28 U.S.C. 603 pays that Director as a
#: district judge -- so the row carries a fourth element, (citation, sentence)
#: of the middle statute, and the block must list THREE documents.
DERIVED_PAY_PROVISIONS["jud-support-aousc-director-aousc"] = (
    "28 U.S.C. 603",
    "district judges",
    "The salary of the Director shall be the same as the salary of a district judge.",
)
DERIVED_PAY_PROVISIONS["jud-support-fjc-director-fjc"] = (
    "28 U.S.C. 626",
    "district judges",
    "The compensation of the Director of the Federal Judicial Center shall be the same as that of "
    "the Director of the Administrative Office of the United States Courts",
    ("28 U.S.C. 603", "The salary of the Director shall be the same as the salary of a district judge."),
)
#: A percentage OF the tier, since 2026-09-30: 28 U.S.C. 153(a) pays "each
#: bankruptcy judge" 92 percent of a district judge's salary. The block carries
#: the arithmetic in the open and the figure is checked as base * percent /
#: 100 to the cent against the mirrored table; the row is keyed by node id and
#: the percentage mirrored beside it, so a parity row cannot acquire a
#: percentage and a percentage row cannot drop one. The magistrate judges'
#: section (28 U.S.C. 634(a)) sets a CEILING ("up to" 92 percent), fixed by
#: the Judicial Conference, and was deliberately not here until 2026-10-06,
#: when the compensation page's own Explanatory Note was read as the document
#: stating what the Conference fixed -- see DERIVED_PAY_CEILING_BASIS below.
DERIVED_PAY_BANKRUPTCY_SENTENCE = (
    "Each bankruptcy judge shall serve on a full-time basis and shall receive as full compensation "
    "for his services, a salary at an annual rate that is equal to 92 percent of the salary of a "
    "judge of the district court of the United States as determined pursuant to section 135"
)
for _node_id in ("jud-district-sdny-bankruptcy-judge-12", "jud-district-structure-bankruptcy-judge-varies"):
    DERIVED_PAY_PROVISIONS[_node_id] = ("28 U.S.C. 153(a)", "district judges", DERIVED_PAY_BANKRUPTCY_SENTENCE)
#: A percentage of a JOIN, since 2026-10-05 (the owner's decision): the Tax
#: Court's special trial judges at 26 U.S.C. 7443A(d)'s 90 percent of a Tax
#: Court judge's rate, which 7443(c)(1) sets at a district judge's; the AO's
#: Deputy at 28 U.S.C. 603's 92 percent of a Director paid as a district judge
#: (two sentences of one section, joined by " … "); and the FJC's Deputy, paid
#: by 28 U.S.C. 626 what the AO's Deputy is paid. A chain row's fourth element
#: is the middle statute; the percentage is mirrored beside each by node id.
DERIVED_PAY_SPECIAL_TRIAL_SENTENCE = (
    "Each special trial judge shall receive salary— (1) at a rate equal to 90 percent of the rate for "
    "judges of the Tax Court, and (2) in the same installments as such judges."
)
DERIVED_PAY_AO_SENTENCES = (
    "The salary of the Director shall be the same as the salary of a district judge. … "
    "The salary of the Deputy Director shall be 92 percent of the salary of the Director."
)
DERIVED_PAY_PROVISIONS["jud-specialized-tax-special-trial-judge-multiple"] = (
    "26 U.S.C. 7443A(d)",
    "district judges",
    DERIVED_PAY_SPECIAL_TRIAL_SENTENCE,
    ("26 U.S.C. 7443(c)(1)", DERIVED_PAY_PROVISIONS["jud-specialized-tax-chief-judge-tax-court"][2]),
)
DERIVED_PAY_PROVISIONS["jud-support-aousc-deputy-director"] = (
    "28 U.S.C. 603",
    "district judges",
    DERIVED_PAY_AO_SENTENCES,
)
DERIVED_PAY_PROVISIONS["jud-support-fjc-deputy-director"] = (
    "28 U.S.C. 626",
    "district judges",
    "The compensation of the Deputy Director of the Federal Judicial Center shall be the same as that of "
    "the Deputy Director of the Administrative Office of the United States Courts.",
    ("28 U.S.C. 603", DERIVED_PAY_AO_SENTENCES),
)
#: The Chair of the United States Sentencing Commission, since 2026-10-06 (the
#: twelfth batch's judiciary cluster): 28 U.S.C. 992(c), read from GPO's 2024
#: edition on www.govinfo.gov, pays the Chair and Vice Chairs at the annual
#: CIRCUIT-judge rate -- an office row, no percentage, no chain. The
#: Commission's "Commissioner (×6)" bench has no row: the same subsection pays
#: the other voting members "at the daily rate", so a figure for the bench
#: would be false of some of its members (derived_pay.NOT_PRICED).
DERIVED_PAY_PROVISIONS["jud-support-ussc-chair-ussc"] = (
    "28 U.S.C. 992(c)",
    "circuit judges",
    "The Chair and Vice Chairs of the Commission shall hold full-time positions and shall be compensated "
    "during their terms of office at the annual rate at which judges of the United States courts of appeals "
    "are compensated.",
)
#: The magistrate judges, since 2026-10-06 (the owner's decision): 28 U.S.C.
#: 634(a) states a CEILING ("up to an annual rate equal to 92 percent"), and
#: the Judicial Compensation page -- the document the tier is read from --
#: prints beneath its table the sentence that says what the Judicial
#: Conference fixed under it. The statute sentence is mirrored as every other
#: row's is; the page's sentence is mirrored by node id in
#: DERIVED_PAY_CEILING_BASIS, must be on the block as `ceilingBasis.quote`,
#: and is re-read from the committed page's bytes by `derived_pay_violations`.
#: A row NOT in that mirror may carry no `ceilingBasis` at all.
DERIVED_PAY_MAGISTRATE_SENTENCE = (
    "Officers appointed under this chapter shall receive, as full compensation for their services, salaries to "
    "be fixed by the conference pursuant to section 633, at rates for full-time United States magistrate judges "
    "up to an annual rate equal to 92 percent of the salary of a judge of the district court of the United "
    "States, as determined pursuant to section 135"
)
DERIVED_PAY_MAGISTRATE_BASIS_SENTENCE = (
    "By statute, the salary of a bankruptcy or magistrate judge is equal to 92 percent of the salary of a "
    "district judge."
)
for _node_id in ("jud-district-sdny-magistrate-judge-13", "jud-district-structure-magistrate-judge-varies"):
    DERIVED_PAY_PROVISIONS[_node_id] = ("28 U.S.C. 634(a)", "district judges", DERIVED_PAY_MAGISTRATE_SENTENCE)
DERIVED_PAY_CEILING_BASIS = {
    "jud-district-sdny-magistrate-judge-13": DERIVED_PAY_MAGISTRATE_BASIS_SENTENCE,
    "jud-district-structure-magistrate-judge-varies": DERIVED_PAY_MAGISTRATE_BASIS_SENTENCE,
}
#: The committed compensation page, re-read by the gate so a ceiling-basis
#: sentence is checked against the publisher's bytes and not copied off the
#: block (tests/test_judicial_pay.py pins the digest the table mirror rests on).
DERIVED_PAY_TABLE_FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "uscourts" / "judicial_compensation.html"
_DERIVED_PAY_TABLE_TEXT = {}


def derived_pay_table_text(path=DERIVED_PAY_TABLE_FIXTURE):
    """The committed Judicial Compensation page's whole readable text, stdlib
    only: tags stripped, entities unescaped, whitespace folded. Empty when the
    file is not there, which refuses every ceiling-basis block."""
    import html as _html

    key = str(path)
    if key not in _DERIVED_PAY_TABLE_TEXT:
        try:
            raw = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            _DERIVED_PAY_TABLE_TEXT[key] = ""
        else:
            text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
            _DERIVED_PAY_TABLE_TEXT[key] = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()
    return _DERIVED_PAY_TABLE_TEXT[key]


#: node id -> the whole percentage of the tier the statute pays. Every other
#: derived row is paid AT the tier and must carry no arithmetic block.
DERIVED_PAY_PERCENT_OF = {
    "jud-district-sdny-bankruptcy-judge-12": 92,
    "jud-district-structure-bankruptcy-judge-varies": 92,
    "jud-specialized-tax-special-trial-judge-multiple": 90,
    "jud-support-aousc-deputy-director": 92,
    "jud-support-fjc-deputy-director": 92,
    "jud-district-sdny-magistrate-judge-13": 92,
    "jud-district-structure-magistrate-judge-varies": 92,
}
#: The sentence 38 U.S.C. 7253's Amendments note prints as the section's PRIOR
#: text. It is on the page, it is not the law, and publishing it would put the
#: CAVC's chief judge at the circuit rate. Refused outright wherever it is
#: quoted, whatever else a record gets right.
DERIVED_PAY_REPEALED_TEXT = (
    "The chief judge of the Court shall receive a salary at the same rate as is received by "
    "judges of the United States Courts of Appeals."
)
#: The project's own source arithmetic as a whole percentage, mirrored so the
#: published figure cannot drift from the scale it names: one official
#: document 70, two 80, three 90, four or more 100.
DERIVED_PAY_STRENGTH_BY_COUNT = {1: 70, 2: 80, 3: 90, 4: 100}

# ---------------------------------------------------------------------------
# The document count on EVERY pay field, mirrored from
# `pay_documents.PAY_DOCUMENT_FIELDS` and pinned equal to it by
# tests/test_pay_documents.py. Two things are checked and they are different
# claims: the count is recomputed from the URLs the block itself carries, so a
# block cannot say "2 documents" while naming one; and the number of them that
# STATE the figure is the mirror's, so a derived figure cannot quietly start
# claiming a document prints it.
#: field -> where its documents' URLs live. A string is a top-level key, a
#: 2-tuple is (nested block, key), and ("documents", "*", "url") is a list of
#: document records.
PAY_DOCUMENT_URL_KEYS = {
    "positionPayRate": ("url", ("levelSource", "url")),
    "positionGradePay": ("url", ("listingSource", "url")),
    "positionSchedulePay": ("url", "statuteUrl", ("identification", "basisUrl")),
    "positionStatutoryPay": ("url",),
    "positionReportedPay": ("url",),
    "positionCurrentPay": ("url",),
    # A VA band carries `url` alone; an AD pay plan band (doj_ad_pay.py) also
    # names the salary page that says which titles the plan pays.
    "positionTierPay": ("url", ("planDocument", "url")),
    "positionDerivedPay": (("documents", "*", "url"),),
    "positionTierReferencePay": (("documents", "*", "url"),),
    # Schedule 8's monthly basic pay times twelve: a grade statute, 37 U.S.C.
    # 201 and the schedule on the grade route, the schedule alone on the
    # footnote route (military_pay.py, since 2026-10-06).
    "positionMilitaryPay": (("documents", "*", "url"),),
}
#: How many of a field's documents print the figure itself. Every printed rate
#: or printed pair of bounds is 1; a derived figure is 0, and that difference
#: is the whole reason the field exists.
PAY_DOCUMENT_STATES_FIGURE = {
    "positionPayRate": 1,
    "positionGradePay": 1,
    "positionSchedulePay": 1,
    "positionStatutoryPay": 1,
    "positionReportedPay": 1,
    "positionCurrentPay": 1,
    "positionTierPay": 1,
    "positionDerivedPay": 0,
    "positionTierReferencePay": 0,
    # The third zero: Schedule 8 prints a MONTHLY rate, and no document prints
    # the annual figure the block publishes.
    "positionMilitaryPay": 0,
}

# The Senate's own year-by-year salary schedule, mirrored the same way and
# pinned by tests/test_congressional_pay.py against
# tests/fixtures/congress/senate_salaries_since_1789.html.
SENATE_SALARY_YEAR = "2026"
SENATE_SALARY_BASE_RATE = 174_000.0
SENATE_LEADERSHIP_RATE = 193_400.0
SENATE_LEADERSHIP_FOOTNOTE = (
    "Note: Since the early 1980s, Senate leaders–majority and minority leaders, and the "
    "president pro tempore–have received higher salaries than other members. Currently, "
    "leaders earn $193,400 per year."
)
# Which role each priced node stands for, so the gate can check the quoted
# footnote actually names that role rather than trusting the node's own say-so.
SENATE_LEADERSHIP_ROLE_PHRASES = {
    "president pro tempore": "president pro tempore",
    "majority leader": "majority and minority leaders",
    "minority leader": "majority and minority leaders",
}

# The weights the cascade may divide a share by. A pay rate appearing here
# would mean a rate of basic pay had become an apportionment basis.
KNOWN_COST_BASES = {
    "annual_budget_weight", "budget_weight", "direct_outlay_weight",
    "implied_budget_weight", "employee_weight", "implied_employee_weight",
    "subtree_weight", "disbursement_weight", "implied_disbursement_weight",
    "combined_statement_weight", "implied_combined_statement_weight",
    "post_unweighted_beside_dollar_figures",
}


def table_pay_violations(node, pay, listing, today, label):
    """Everything that must be true of a rate looked up from the salary table.

    The claim being checked is a join of two documents — *the archive reports
    this post at Level II; the January 2026 table pays Level II $228,000* — and
    every rule here exists to stop one half being published as if it were the
    other, or as if either were this unit's cost.
    """
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(pay, dict):
        say("positionPayRate {!r} is not a record".format(pay))
        return out

    # Whose figure it is. A rate of basic pay is one post's rate; on an
    # organisation it would read as what the unit costs. This is the dual of
    # the gate's existing "a measured cost sits only on an organisation".
    type_text = str(node.get("type") or "").casefold()
    if not any(word in type_text for word in ("position", "role", "office holder")):
        say("carries a rate of basic pay but is a {!r}, not a post".format(node.get("type")))
    # A node standing for many posts has no single holder for a rate to be of,
    # and its own panel sentence says any figure shown is the group's.
    if node.get("representsPosts"):
        say("carries one post's rate but stands for several posts")

    # The level half. It must still be the level the archive publishes on this
    # very node: if positions.py withdrew or changed the listing, the rate is a
    # figure for a rank nothing now says this post holds.
    level = str(pay.get("payLevel") or "")
    plan = str(pay.get("payPlan") or "")
    if level not in EXECUTIVE_SCHEDULE_RATES:
        say("prices level {!r}, which the Executive Schedule does not have".format(level))
    if plan != EXECUTIVE_SCHEDULE_PAY_PLAN:
        # The archive carries Roman numerals on pay plans that are not the
        # Executive Schedule at all ("THE SECRETARY" on AD, "BOARD MEMBER -
        # CHAIR" on WC). Those are ranks in other systems and this table does
        # not price them.
        say("prices pay plan {!r}; only {!r} is the Executive Schedule".format(plan, EXECUTIVE_SCHEDULE_PAY_PLAN))
    if not isinstance(listing, dict):
        say("claims a table rate with no position listing beneath it to say what level the post is")
    else:
        if str(listing.get("payLevel") or "") != level:
            say("prices level {!r} but its listing reports {!r}".format(level, listing.get("payLevel")))
        if str(listing.get("payPlan") or "") != plan:
            say("prices pay plan {!r} but its listing reports {!r}".format(plan, listing.get("payPlan")))
        if listing.get("reportedPay") is not None:
            say("carries a table rate beside a rate the archive states; two rates for one post")
        if not listing.get("payPlanAndLevelOnOneRow"):
            # The module's central refusal, checkable from the published graph
            # alone. describe_listing aggregates the pay plan and the level
            # independently and ignores blanks, so without this a pair the
            # archive never printed on one row could be priced.
            say("prices a pay plan and level the archive never printed on one row")

    # The rate half. The mirrored table is the only thing that can catch a
    # figure that is simply wrong, and the printed text must agree with it too
    # — the panel prints the text and the JSON carries the number.
    amount = pay.get("amount")
    expected = EXECUTIVE_SCHEDULE_RATES.get(level)
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        say("publishes {!r} as a rate of basic pay".format(amount))
    elif expected is not None and abs(float(amount) - expected) > 0.005:
        say("publishes {:,.2f} for level {}, which the table pays {:,.2f}".format(float(amount), level, expected))
    # Everything below is a field the PANEL PRINTS VERBATIM. Checking the
    # machine-readable amount and leaving these free text would mean the gate
    # vouched for a figure while the sentence beside it said something else —
    # "pays $197,200 per month", "effective January 2031", "for Level I".
    if expected is not None:
        printed = "${:,.0f}".format(expected)
        if str(pay.get("rateText") or "") != printed:
            # Not a digit comparison: digits alone let arbitrary text ride
            # along into the money figure the reader sees.
            say("prints the rate as {!r}; the table prints {!r}".format(pay.get("rateText"), printed))
        scope = str(pay.get("amountScope") or "")
        if scope.casefold() != "level {}".format(level).casefold():
            # amountScope is the only field saying which level the printed
            # rate is for, and the panel prints it at the end of the sentence.
            say("prints the rate as being for {!r} while pricing level {!r}".format(scope, level))
    if str(pay.get("table") or "") != EXECUTIVE_SCHEDULE_TABLE:
        say("cites table {!r}, not {!r}".format(pay.get("table"), EXECUTIVE_SCHEDULE_TABLE))

    # Both dates, because the two-sourced claim is only auditable when a reader
    # can see that one source is older than the other. The table's effective
    # date is deliberately NOT required to be past: a table may be published
    # ahead of the date it takes effect.
    if str(pay.get("effective") or "") != EXECUTIVE_SCHEDULE_EFFECTIVE:
        say("dates the table {!r}, not {!r}".format(pay.get("effective"), EXECUTIVE_SCHEDULE_EFFECTIVE))
    if str(pay.get("effectiveText") or "") != EXECUTIVE_SCHEDULE_EFFECTIVE_TEXT:
        # The heading is what the panel prints; the ISO date is what the gate
        # would otherwise be checking. Both, or a reader and the machine are
        # being told different things.
        say("prints the effective heading as {!r}; the page prints {!r}".format(
            pay.get("effectiveText"), EXECUTIVE_SCHEDULE_EFFECTIVE_TEXT))
    checked = str(pay.get("checkedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a table rate without a past retrieval date ({!r})".format(checked))
    url = str(pay.get("url") or "")
    host = host_of(url)
    if not host.endswith((".gov", ".mil")):
        say("claims a table rate with no .gov/.mil document behind it")
    source = pay.get("levelSource") if isinstance(pay.get("levelSource"), dict) else {}
    if not str(source.get("edition") or "").strip():
        say("does not say which edition of the archive reported the level")
    src_url = str(source.get("url") or "")
    src_host = host_of(src_url)
    if not src_host.endswith((".gov", ".mil")):
        say("does not say which document reported the level")

    # The footnote. A pay freeze for the Vice President and certain senior
    # political appointees is the difference between the table's rate and what
    # was payable, so dropping it publishes a rate that may not have been paid.
    footnotes = pay.get("footnotes")
    if not isinstance(footnotes, list) or not any(str(f).strip() for f in footnotes):
        say("carries a table rate without the notes the table prints beside it")
    elif tuple(str(f).strip() for f in footnotes) != EXECUTIVE_SCHEDULE_FOOTNOTES:
        # The panel prints these in quotation marks as the table's own words,
        # so anything but the page's actual notes is a fabricated quotation.
        say("quotes notes the table does not carry")

    # It is not a cost, and it is not evidence that the post exists.
    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official"):
        say("carries a table rate and a measured cost status {!r}".format(node.get("cost_status")))
    if str(node.get("costVerificationStatus") or "") == "verified":
        say("carries a table rate and claims a verified cost")
    basis = str(node.get("cost_basis") or "")
    if basis and basis not in KNOWN_COST_BASES:
        say("carries a table rate and an unknown cost basis {!r}".format(basis))
    method = str(pay.get("method") or "")
    if method and str(node.get("verificationMethod") or "") == method:
        say("verifies its own existence with a salary table that names no post")
    if method and str(node.get("placementMethod") or "") == method:
        say("places itself with a salary table that names no post")
    # And the table's URL must not be among the node's sources. pay_tables
    # deliberately writes no sourceUrls, but that was abstinence with nothing
    # enforcing it: `verify_node_sources` counts URLs and classifies hosts, so
    # one more .gov URL adds `official_site` and carries confidence 0.5 -> 0.8.
    # It happened — 29 posts published `verified` on a five-row table naming no
    # post, and the graph went 49 -> 78 verified with the gate reporting clean.
    # Worse, it would have been unwithdrawable: the sweep in evidence.py takes
    # back only the URLs a module recorded in `evidenceUrls`, and this module
    # records none. Checked from the artefact so the rule survives the module.
    if str(pay.get("url") or "") in [str(u) for u in (node.get("sourceUrls") or [])]:
        say("cites the salary table among the sources that it exists; five rank rates name no post")
    return out


#: Which mirror, which node kind, and which quoted footnote each source in
#: `positionStatutoryPay` must match. One shared checker for both judicial and
#: congressional pay — the shape they write is the same single-source claim
#: (see `judicial_pay.py`, `congressional_pay.py`), so one function checking
#: it against the right mirror by `source` is more auditable than two nearly
#: identical ones that could drift apart from each other.
#: Which tier or role each specific node is priced at. Checked against the
#: node's own id, not just against whether the quoted text happens to
#: contain the phrase for whatever tier the record claims — three Senate
#: leadership roles share one dollar figure and one shared footnote, so a
#: record for the Majority Leader that claimed to be the President Pro
#: Tempore instead would still quote a footnote naming that role and price
#: the same $193,400; only a check tied to the node's own identity catches
#: it. Pinned against `judicial_pay.classify_seat` and
#: `congressional_pay.LEADERSHIP_NODE_IDS` by
#: tests/test_judicial_pay.py and tests/test_congressional_pay.py.
STATUTORY_PAY_NODE_TIERS = {
    "jud-scotus-chief-justice-of-the-united-states": "chief justice",
    "jud-circuit-1st-circuit-chief-judge-1st-circuit": "circuit judges",
    "jud-circuit-2nd-circuit-chief-judge-2nd-circuit": "circuit judges",
    "jud-circuit-3rd-circuit-chief-judge-3rd-circuit": "circuit judges",
    "jud-circuit-4th-circuit-chief-judge-4th-circuit": "circuit judges",
    "jud-circuit-5th-circuit-chief-judge-5th-circuit": "circuit judges",
    "jud-circuit-6th-circuit-chief-judge-6th-circuit": "circuit judges",
    "jud-circuit-7th-circuit-chief-judge-7th-circuit": "circuit judges",
    "jud-circuit-8th-circuit-chief-judge-8th-circuit": "circuit judges",
    "jud-circuit-9th-circuit-chief-judge-9th-circuit": "circuit judges",
    "jud-circuit-10th-circuit-chief-judge-10th-circuit": "circuit judges",
    "jud-circuit-11th-circuit-chief-judge-11th-circuit": "circuit judges",
    "jud-circuit-d-c-circuit-chief-judge-d-c-circuit": "circuit judges",
    "jud-circuit-federal-circuit-chief-judge-federal-circuit": "circuit judges",
    "jud-district-sdny-chief-judge-sdny": "district judges",
    # Benches priced since 2026-09-23: every judge of the tier is paid the tier
    # rate, and the block's `holders` says so. Circuit benches are absent on
    # purpose -- each one's name bundles senior judges, whose salary 28 U.S.C.
    # 371(b)(2) sets by reference to a past year (adjusted under §461), not
    # necessarily the tier's current rate.
    "jud-scotus-associate-justice-8": "associate justices",
    "jud-district-sdny-district-judge-28-active": "district judges",
    # The standard district structure's own bench, since 2026-10-08: the
    # table's District Judges tier for each holder, refused below when its
    # name or its description counts senior judges in. The template's chief
    # judge stays absent on purpose (one post standing for 94 offices).
    "jud-district-structure-district-judge-varies-per-district": "district judges",
    "leg-senate-leadership-president-pro-tempore": "president pro tempore",
    "leg-senate-leadership-majority-leader": "majority leader",
    "leg-senate-leadership-minority-leader": "minority leader",
    # Schedule 6 of the annual pay-adjustment order, as 5 U.S.C. 5332's note
    # prints it. Keyed by id for the reason above and one sharper: the House
    # Majority and Minority Leaders are priced from ONE row that names them
    # together, so a record moved between them keeps a correct figure, a
    # correct quote and a real statutory row, and only the node's own
    # identity tells them apart. Pinned against
    # `us_code_pay_schedules.SCHEDULE_6_NODE_ROWS` by
    # tests/test_us_code_pay_schedules.py.
    "exec-vp": "vice president",
    # 3 U.S.C. 102 states the President's salary outright (since 2026-10-05);
    # pinned against us_code_stated_pay.STATED_RATE_ROWS.
    "exec-president": "the president",
    "leg-house-leadership-speaker-of-the-house": "speaker of the house of representatives",
    "leg-house-leadership-majority-leader": "majority leader and minority leader of the house of representatives",
    "leg-house-leadership-minority-leader": "majority leader and minority leader of the house of representatives",
    # Schedule 7 of the same note, since 2026-10-05: the one judicial tier
    # uscourts.gov's table does not print. The chief judge is a judge of the
    # court and the bench of eight carries the rate for each holder; pinned
    # against `us_code_pay_schedules.SCHEDULE_7_NODE_ROWS`.
    "jud-specialized-intl-trade-chief-judge-cit": "judges of the court of international trade",
    "jud-specialized-intl-trade-judge-8": "judges of the court of international trade",
}

#: Schedule 6's own rows, mirrored stdlib-only the way EXECUTIVE_SCHEDULE_RATES
#: mirrors OPM's five. Pinned equal to what the committed note prints by
#: tests/test_us_code_pay_schedules.py, so the two cannot drift.
US_CODE_SCHEDULE_6_YEAR = "2026"
US_CODE_SCHEDULE_6_RATES = {
    "vice president": 292_300.0,
    "speaker of the house of representatives": 223_500.0,
    "majority leader and minority leader of the house of representatives": 193_400.0,
    # The seat rows, priced since 2026-09-30 for the offices Members hold
    # (committee chairs and ranking members, the whips, the conference and
    # caucus chairs) under the member-seat method below, never by node id.
    "senators": 174_000.0,
    "members of the house of representatives": 174_000.0,
}
#: The offices Members of Congress hold, priced at the SEAT rate of their
#: chamber's row since 2026-09-30 (the owner's decision; see
#: us_code_pay_schedules.py's docstring). Mirrored as a RULE rather than as
#: 461 ids: the method, the chamber rows, the role prefixes a committee post's
#: name must begin with, the parent types it must sit under, and the reviewed
#: leadership table by id. Pinned equal to the module's by
#: tests/test_us_code_pay_schedules.py.
US_CODE_MEMBER_SEAT_METHOD = (
    "member_of_congress_priced_at_the_seat_rate_of_schedule_6_of_the_annual_pay_adjustment_order"
)
US_CODE_MEMBER_SEAT_ROWS = {
    "leg-senate": "senators",
    "leg-house": "members of the house of representatives",
}
US_CODE_MEMBER_ROLE_PREFIXES = ("Chair, ", "Ranking Member, ")
US_CODE_MEMBER_COMMITTEE_TYPES = ("committee", "subcommittee")
US_CODE_MEMBER_LEADERSHIP_NODES = {
    "leg-senate-leadership-majority-whip": "leg-senate",
    "leg-senate-leadership-minority-whip": "leg-senate",
    "leg-senate-leadership-assistant-majority-leader": "leg-senate",
    "leg-senate-leadership-assistant-minority-leader": "leg-senate",
    "leg-senate-leadership-majority-conference-chair": "leg-senate",
    "leg-senate-leadership-minority-conference-chair": "leg-senate",
    "leg-senate-leadership-majority-conference-secretary": "leg-senate",
    "leg-senate-leadership-majority-policy-committee-chair": "leg-senate",
    "leg-senate-leadership-minority-policy-committee-chair": "leg-senate",
    "leg-senate-leadership-majority-steering-committee-chair": "leg-senate",
    "leg-senate-leadership-majority-campaign-committee-chair": "leg-senate",
    "leg-house-leadership-speaker-pro-tempore": "leg-house",
    "leg-house-leadership-majority-whip": "leg-house",
    "leg-house-leadership-minority-whip": "leg-house",
    "leg-house-leadership-chief-deputy-majority-whip": "leg-house",
    "leg-house-leadership-chief-deputy-minority-whip": "leg-house",
    "leg-house-leadership-democratic-caucus-chair": "leg-house",
    "leg-house-leadership-democratic-caucus-vice-chair": "leg-house",
    "leg-house-leadership-republican-conference-chair": "leg-house",
    "leg-house-leadership-republican-conference-vice-chair": "leg-house",
    "leg-house-leadership-republican-conference-secretary": "leg-house",
    "leg-house-leadership-democratic-steering-policy-committee-chair": "leg-house",
    "leg-house-leadership-republican-study-committee-chair": "leg-house",
    "leg-house-leadership-house-freedom-caucus-chair": "leg-house",
    "leg-house-leadership-new-democrat-coalition-chair": "leg-house",
}
#: Posts the rule refuses by name (the module's MEMBER_SEATS_NOT_PRICED).
US_CODE_MEMBER_SEATS_NOT_PRICED = (
    "leg-house-leadership-problem-solvers-caucus-co-chairs",
    "leg-senate-leadership-president-of-the-senate-vice-president",
)
#: A joint committee's own posts (since 2026-10-08; the module's
#: MEMBER_JOINT_*): under `leg-joint` and neither chamber, named for one of
#: these roles (any trailing parenthetical set aside), priced from BOTH seat
#: rows at once because Schedule 6 prints the same figure on each. A joint
#: block names no chamber and no single row. Pinned equal to the module's by
#: tests/test_us_code_pay_schedules.py.
US_CODE_MEMBER_JOINT_ROOT = "leg-joint"
US_CODE_MEMBER_JOINT_CHAMBER = "joint"
US_CODE_MEMBER_JOINT_ROLES = ("Vice Chair", "Ranking Member", "Chair")
US_CODE_MEMBER_JOINT_SEAT_ROWS = ("senators", "members of the house of representatives")
US_CODE_MEMBER_JOINT_SEAT_TIER = "senators; members of the house of representatives"
US_CODE_JOINT_SEAT_ROWS_NOTE = (
    "Schedule 6 prints the same 174,000 for Senators and for Members of the House of Representatives, "
    "so the figure is the same whichever chamber the holder sits in."
)
#: The panel prints a member-seat block's `basis` as the reason the seat rate
#: applies, so an unmirrored basis would be a fabricated-reason channel (the
#: lesson the reviewed Schedule rows taught). Every basis must carry the
#: schedule's own list of the offices it prices separately, must say the
#: identification is a reviewed rule, and on a House seat must note the
#: Delegate and Resident Commissioner rows.
US_CODE_MEMBER_SEAT_SEPARATE_RATES = (
    "Schedule 6 prints a separate rate only for the Vice President, the Speaker, the majority and "
    "minority leaders of each chamber and the President pro tempore"
)
US_CODE_MEMBER_SEAT_REVIEWED_WORDS = "a reviewed rule, not a document naming this post"
US_CODE_HOUSE_SEAT_ROWS_NOTE = (
    "Schedule 6 prints the same 174,000 for Delegates to the House of Representatives and for the "
    "Resident Commissioner from Puerto Rico, so a seat held by either is priced the same."
)
#: The effective line the note prints beneath Schedule 6's heading. Every
#: record quotes it, and the gate requires the quote to carry it: a rate with
#: no effective date is a number, not a schedule entry.
US_CODE_SCHEDULE_6_EFFECTIVE = (
    "(Effective on the first day of the first applicable pay period beginning on or after January 1, 2026)"
)
#: The currency mark sits once, on the column's first figure. A record for a
#: bare row must quote this head, which is what makes its own bare figure
#: readable as dollars; see financial_evidence.COLUMN_HEAD_MARK_SOURCE_TYPES.
US_CODE_SCHEDULE_6_COLUMN_HEAD = "$292,300"
#: The schedule's own heading, as the note prints it. A record must quote it:
#: "193,400" appears three times in Schedule 6 and also in Schedule 5's
#: neighbourhood, and the heading is what ties a figure to this schedule.
SCHEDULE_6_HEADING = "Schedule 6 — Vice President and Members Of Congress"
#: Schedule 7 of the same note, mirrored for the one row it prices (since
#: 2026-10-05): "249,900" is also the District Judges row, so the heading,
#: the effective line and the marked head of ITS column ($320,700, the Chief
#: Justice's row) are what tie a record to this schedule and this row. Pinned
#: equal to the note by tests/test_us_code_pay_schedules.py.
SCHEDULE_7_HEADING = "Schedule 7 — Judicial Salaries"
US_CODE_SCHEDULE_7_RATES = {
    "judges of the court of international trade": 249_900.0,
}
US_CODE_SCHEDULE_7_EFFECTIVE = US_CODE_SCHEDULE_6_EFFECTIVE
US_CODE_SCHEDULE_7_COLUMN_HEAD = "$320,700"

#: A section of the Code that states an office's salary in dollars, read for
#: the one office it names (since 2026-10-05): 3 U.S.C. 102, the President.
#: Mirrors us_code_stated_pay.STATED_RATE_ROWS by node id -- the section's
#: "The President" is joined to the graph's node by review, never by name --
#: and the sentence must be in the committed section's operative text, re-read
#: here. The $50,000 expense allowance in the same sentence is not a rate of
#: pay and a block carrying it is refused by the amount check.
US_CODE_STATED_RATE_URL = (
    "https://www.govinfo.gov/content/pkg/USCODE-2024-title3/html/USCODE-2024-title3-chap2-sec102.htm"
)
US_CODE_STATED_RATE_FIXTURE = "president_3_usc_102_govinfo2024.html"
US_CODE_STATED_RATE_SENTENCE = (
    "The President shall receive in full for his services during the term for which he shall have been "
    "elected compensation in the aggregate amount of $400,000 a year, to be paid monthly, and in addition "
    "an expense allowance of $50,000 to assist in defraying expenses relating to or resulting from the "
    "discharge of his official duties."
)
#: There is no year to mirror for this source. The section prints no year, and
#: the record's `year` is the year it was READ in (us_code_stated_pay.py: the
#: figure has stood since the 1999 amendment and the record claims no year of
#: its own), so the check is that the block's year is the year of its own
#: `readOn` (see `statutory_pay_violations`). A constant "2026" here would hold
#: the build of any cycle run in 2027: simulated with the clock at 2027-01-16,
#: the derive step read the section as of that date and the gate refused the
#: block's year and effective date (found 2026-12-06).
US_CODE_STATED_RATE_ROWS = {
    "exec-president": ("The President of the United States", "The President", "the president", "3 U.S.C. 102", 400_000.0),
}

STATUTORY_PAY_SOURCES = {
    "uscourts_judicial_compensation": {
        "url": "https://www.uscourts.gov/about-federal-courts/about-federal-judges/judicial-compensation",
        "year": JUDICIAL_COMPENSATION_YEAR,
        "tiers": JUDICIAL_COMPENSATION_TIERS,
        "footnotes": JUDICIAL_COMPENSATION_FOOTNOTES,
        "id_prefix": "jud-",
    },
    "senate_salary_schedule": {
        "url": "https://www.senate.gov/senators/SenateSalariesSince1789.htm",
        "year": SENATE_SALARY_YEAR,
        "tiers": {role: SENATE_LEADERSHIP_RATE for role in SENATE_LEADERSHIP_ROLE_PHRASES},
        "footnotes": (SENATE_LEADERSHIP_FOOTNOTE,),
        "id_prefix": "leg-",
    },
    # The one source here that reaches two branches: Schedule 6 prices the
    # Vice President under the executive and the House's leadership under the
    # legislature, so `id_prefix` is a tuple. It is still a prefix check and
    # not a free pass: nothing judicial may be priced from it.
    "us_code_pay_schedules": {
        "url": (
            "https://uscode.house.gov/view.xhtml?req=granuleid:USC-prelim-title5-section5332"
            "&num=0&edition=prelim"
        ),
        "year": US_CODE_SCHEDULE_6_YEAR,
        "tiers": {**US_CODE_SCHEDULE_6_RATES, **US_CODE_SCHEDULE_7_RATES},
        "footnotes": None,  # the record quotes the schedule itself; checked below
        # Schedule 6 reaches the executive and the legislature; Schedule 7
        # (one row) the judiciary. Which schedule a record may price from is
        # decided by its tier below, and never crosses.
        "id_prefix": ("exec-", "leg-", "jud-"),
    },
    "us_code_stated_rate": {
        "url": US_CODE_STATED_RATE_URL,
        "year": None,  # the year the section was read in: the block's own readOn, checked below
        "tiers": {tier: amount for (_n, _o, tier, _c, amount) in US_CODE_STATED_RATE_ROWS.values()},
        "footnotes": None,  # the record quotes the section's own sentence; checked below
        "id_prefix": "exec-",
    },
}

# ---------------------------------------------------------------------------
# The White House Office's statutory annual personnel report — a roster, not a
# rate schedule, so it gets its own checker rather than reusing the statutory
# one above. See data_pipeline/verification/whitehouse_pay.py.
WHITEHOUSE_REPORT_URL = (
    "https://www.whitehouse.gov/wp-content/uploads/2026/07/"
    "2026-Annual-Report-to-Congress-on-White-House-Staff.pdf"
)
WHITEHOUSE_REPORT_AS_OF = "2026-07-01"
WHITEHOUSE_REPORT_AS_OF_TEXT = "Wednesday, July 1, 2026"
WHITEHOUSE_PAY_METHOD = "rate_reported_for_the_one_person_listed_under_this_title"
WHITEHOUSE_PAY_METHOD_UNIFORM = "rate_reported_for_each_of_the_people_listed_under_this_title"
WHITEHOUSE_REPORT_STATUSES = ("EMPLOYEE", "DETAILEE")
WHITEHOUSE_REPORT_PAY_BASIS = "Per Annum"
WHITEHOUSE_RANK_PREFIXES = (
    "DEPUTY ASSISTANT TO THE PRESIDENT AND ",
    "SPECIAL ASSISTANT TO THE PRESIDENT AND ",
    "ASSISTANT TO THE PRESIDENT AND ",
)

WHITEHOUSE_REPORT_FIXTURE = (
    Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "whitehouse" / "staff_report_2026.pdf"
)

#: The roster, read from the committed report itself rather than mirrored as a
#: literal. `EXECUTIVE_SCHEDULE_RATES` is a hand-kept mirror because it is five
#: rows; this is 233 titles, and a hand-kept copy of that would rot silently.
#:
#: The extraction below is deliberately a **second, independent**
#: implementation — this file imports nothing from `data_pipeline`, by design —
#: and `tests/test_whitehouse_pay.py` pins it equal to the module's own parser
#: on the real fixture, so the two cannot drift and a bug in one is caught by
#: the other. It is the same bargain the Executive Schedule mirror strikes.
_ROSTER_CACHE = {}


def whitehouse_roster(path=None):
    """canonical title -> (amount, how many people are listed under it).

    Returns {} when the fixture or its digest is missing, and the caller then
    refuses every reported-pay record rather than passing them unchecked.
    """
    fixture = Path(path) if path else WHITEHOUSE_REPORT_FIXTURE
    key = str(fixture)
    if key in _ROSTER_CACHE:
        return _ROSTER_CACHE[key]
    roster = {}
    try:
        raw = fixture.read_bytes()
        meta = json.loads(fixture.with_name(fixture.name + ".meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _ROSTER_CACHE[key] = roster
        return roster
    import hashlib
    import zlib
    if hashlib.sha256(raw).hexdigest() != str(meta.get("sha256") or "").lower():
        _ROSTER_CACHE[key] = roster
        return roster
    if b"/Encrypt" in raw:
        _ROSTER_CACHE[key] = roster
        return roster

    literal = re.compile(rb"\((?:\\.|[^\\()])*\)", re.S)

    def unescape(chunk):
        out = bytearray()
        i = 0
        simple = {0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12}
        while i < len(chunk):
            c = chunk[i]
            if c != 0x5C or i + 1 >= len(chunk):
                out.append(c)
                i += 1
                continue
            n = chunk[i + 1]
            if n in simple:
                out.append(simple[n])
                i += 2
            elif 0x30 <= n <= 0x37:
                j, digits = i + 1, b""
                while j < len(chunk) and len(digits) < 3 and 0x30 <= chunk[j] <= 0x37:
                    digits += bytes([chunk[j]])
                    j += 1
                out.append(int(digits, 8) & 0xFF)
                i = j
            else:
                out.append(n)
                i += 2
        return out.decode("latin-1")

    money = re.compile(r"^\$([\d,]+\.\d{2})$")
    person = re.compile(r"^[A-Z][A-Za-z.'\- ]*, [A-Z]")
    counts = {}
    printed_titles = []  # every row's title as printed, for the pay blanks' title universe
    for match in re.finditer(rb"stream\r?\n", raw):
        start = match.end()
        end = raw.find(b"endstream", start)
        if end < 0:
            continue
        try:
            stream = zlib.decompress(raw[start:end])
        except zlib.error:
            continue
        if b"TJ" not in stream and b"Tj" not in stream:
            continue
        rows, position = {}, None
        for token in re.finditer(
            rb"([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+Tm"
            rb"|\[(.*?)\]\s*TJ|\((?:\\.|[^\\()])*\)\s*Tj", stream, re.S):
            whole = token.group(0)
            if whole.rstrip().endswith(b"Tm"):
                position = round(float(whole.split()[5]), 1)
                continue
            if position is None:
                continue
            if token.group(7) is not None:
                text = "".join(unescape(x[1:-1]) for x in literal.findall(token.group(7)))
            else:
                found = literal.findall(whole)
                text = unescape(found[0][1:-1]) if found else ""
            if text.strip():
                rows.setdefault(position, []).append(text.strip())
        for cells in rows.values():
            amounts = [c for c in cells if money.match(c)]
            statuses = [c for c in cells if c in ("EMPLOYEE", "DETAILEE")]
            bases = [c for c in cells if c == "Per Annum"]
            rest = [c for c in cells
                    if not money.match(c) and c not in ("EMPLOYEE", "DETAILEE", "Per Annum")]
            names = [c for c in rest if person.match(c)]
            titles = [c for c in rest if not person.match(c)]
            if len(amounts) != 1 or len(statuses) != 1 or len(bases) != 1:
                continue
            if len(names) != 1 or len(titles) != 1:
                continue
            value = float(amounts[0][1:].replace(",", ""))
            printed_titles.append(titles[0])
            entry = counts.setdefault(whitehouse_canonical(titles[0]), [value, 0, set(), set(), set()])
            entry[1] += 1
            entry[2].add(value)
            entry[3].add(statuses[0])
            entry[4].add(bases[0])
    # (the first amount seen, how many people hold the title, how many
    # DISTINCT amounts they are paid, the statuses printed, the pay bases
    # printed). A title several people hold prices a node only when the
    # distinct-amount figure is 1 -- every holder at one rate -- and the
    # block says so in `holders`; the status and basis a block publishes
    # must be the one the rows print, and a uniform claim needs one of each.
    roster = {title: (value, held, len(distinct), frozenset(statuses), frozenset(bases))
              for title, (value, held, distinct, statuses, bases) in counts.items()}
    _ROSTER_CACHE[key] = roster
    _ROSTER_TITLES[key] = printed_titles
    return roster


_ROSTER_TITLES = {}


def whitehouse_roster_titles(path=None):
    """Every row's title as the committed report prints it (names never
    kept), read by the same pass as `whitehouse_roster`; [] when the report
    cannot be read."""
    fixture = Path(path) if path else WHITEHOUSE_REPORT_FIXTURE
    whitehouse_roster(fixture)
    return list(_ROSTER_TITLES.get(str(fixture), []))


#: The multiplicity suffix the expanded White House subtree writes on a node
#: several people hold ("Special Assistant (×4)"); mirrors
#: whitehouse_pay._MULTIPLICITY_SUFFIX.
WHITEHOUSE_MULTIPLICITY_SUFFIX = re.compile(r"\s*\(\u00d7\s*(\d+)\s*\)\s*$")


def whitehouse_canonical(text):
    """The module's `canonical`, mirrored with the standard library alone."""
    upper = str(text or "").upper().replace("&", " AND ")
    return " ".join(re.sub(r"[^A-Z0-9 ]+", " ", upper).split())


def whitehouse_title_core(title):
    """The module's `title_core`, mirrored. A leading rank prefix only."""
    key = whitehouse_canonical(title)
    for prefix in WHITEHOUSE_RANK_PREFIXES:
        if key.startswith(prefix):
            folded = key[len(prefix):].strip()
            return folded if len(folded.split()) >= 2 else key
    return key


#: Mirrored from `data_pipeline.verification.usaspending.USASPENDING_NAME_ALIASES`
#: because this gate is stdlib-only and imports nothing from the pipeline it
#: checks. node id -> (the curated name the alias was written against, the name
#: the API prints). Keyed by id for the reason the Senate leadership case
#: established: an alias moved to another node would otherwise still name two
#: real strings. `tests/test_usaspending.py` asserts the mirror equals the
#: module's table, so the two cannot drift.
USASPENDING_NAME_ALIASES = {
    "exec-dept-dot-phmsa": ("Pipeline & Hazardous Materials Safety Admin (PHMSA)",
                            "Pipeline and Hazardous Materials Safety Administration"),
    "exec-dept-hud-fheo": ("Office of Fair Housing & Equal Opportunity (FHEO)",
                           "Fair Housing and Equal Opportunity"),
    "exec-ind-misc-chemical-safety-hazard-investigation-board-csb": (
        "Chemical Safety & Hazard Investigation Board (CSB)", "United States Chemical Safety Board"),
    "exec-ind-misc-americorps": ("AmeriCorps", "Corporation for National and Community Service"),
}


def document_key(url):
    """The document a URL names. Mirrors normalize_nodes.document_key, stdlib only."""
    key = re.sub(r"#(?![!/]).*$", "", url, count=1)
    key = re.sub(r"^http:", "https:", key, count=1, flags=re.IGNORECASE)
    return re.sub(r"/+(?=\?|$)", "", key, count=1)


def repeated_page_violations(node, label):
    """No node scores higher than its distinct documents support.

    The ceiling is the pipeline's own scale (0.4 for a first document, +0.3 for
    an official site, +0.2 for Wikidata, +0.1 each further one up to 0.3) over
    the DISTINCT documents in sourceUrls. A score below it is fine (an
    alias-only match is held at partial); a score above it, or "verified"
    below 0.8, counts a page twice.
    """
    urls = node.get("sourceUrls")
    urls = [u.strip() for u in urls if isinstance(u, str) and u.strip()] if isinstance(urls, list) else []
    if not urls:
        return []
    types = node.get("sourceTypes") or []
    documents = len({document_key(u) for u in urls})
    ceiling = min(1.0, 0.4 + (0.3 if "official_site" in types else 0.0)
                  + (0.2 if "wikidata" in types else 0.0) + min(0.3, 0.1 * (documents - 1)))
    try:
        score = float(node.get("confidenceScore") or 0.0)
    except (TypeError, ValueError):
        return ["{} has an unreadable confidenceScore".format(label)]
    if score > ceiling + 0.005:
        return ["{} scores {:.2f} but its {} distinct document(s) support {:.2f}".format(label, score, documents, ceiling)]
    if node.get("verificationStatus") == "verified" and ceiling < 0.8 - 0.005:
        return ["{} says verified but its {} distinct document(s) support {:.2f}".format(label, documents, ceiling)]
    return []


def usaspending_violations(node, block, today, label):
    """Everything that must be true of a File A gross-outlays block.

    The claim is narrow and the checks keep it that way: the block sits on an
    organisation, not a post; it is File A gross outlays, fiscal-year-to-date,
    dated, from api.usaspending.gov; the figure is the one the committed
    fixture prints for the key, re-read here from bytes whose digest still
    matches the block's; the name the API prints still reduces to this node's;
    the scale rests on the publisher's dictionary, whose digest is re-checked
    too; and -- the one that matters most -- it is not being published as the
    cost. A Treasury line is net and a File A figure is gross, so a node whose
    measured cost equals this figure to the cent is a node where the two were
    confused, and the gate says so.
    """
    import hashlib
    import json as _json
    import math
    from datetime import date

    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    # The gate hands `today` in as an ISO string; the tests hand in a date.
    today_date = today if isinstance(today, date) else date.fromisoformat(str(today)[:10])
    if not isinstance(block, dict):
        say("usaspendingOutlays {!r} is not a record".format(block))
        return out
    if is_post(node) or node.get("synthetic"):
        say("carries a File A outlay but is a {!r}, not an organisation".format(node.get("type")))
    if block.get("source") != "usaspending_file_ab" or block.get("basis") != "gross_outlays":
        say("File A block claims source {!r} basis {!r}".format(block.get("source"), block.get("basis")))
        return out
    level = block.get("level")
    if level not in ("toptier", "bureau"):
        say("File A block has level {!r}".format(level))
        return out
    amount = block.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(float(amount)):
        say("publishes {!r} as a File A outlay".format(amount))
        return out
    if float(amount) == 0:
        say("publishes a File A outlay of zero, which is never published as a measurement")
    if block.get("periodCoverage") != "fiscal_year_to_date" or not isinstance(block.get("fiscalYear"), int):
        say("File A block is not a dated fiscal-year-to-date figure ({!r}, FY{!r})".format(
            block.get("periodCoverage"), block.get("fiscalYear")))
    for field in ("periodAsOf", "retrievedAt"):
        text = str(block.get(field) or "")[:10]
        try:
            when = date.fromisoformat(text)
        except ValueError:
            say("File A block {} {!r} is not an ISO date".format(field, block.get(field)))
            continue
        if when > today_date:
            say("File A block {} {!r} is in the future".format(field, block.get(field)))
    # The year-to-date figure runs to a date inside its own year. A list for a
    # closed year can be read later; that later day is retrievedAt, never this.
    year = block.get("fiscalYear")
    as_of = str(block.get("periodAsOf") or "")[:10]
    if isinstance(year, int) and as_of and not "{}-10-01".format(year - 1) <= as_of <= "{}-09-30".format(year):
        say("File A block says FY{} runs to {!r}, a date outside that fiscal year".format(year, as_of))
    url = str(block.get("url") or "")
    if not url.startswith("https://api.usaspending.gov/"):
        say("File A block cites {!r}, not api.usaspending.gov".format(url))
    if block.get("unitsEvidenceKind") != "publishers_data_dictionary":
        say("File A block rests its scale on {!r}; this pipeline establishes it from the publisher's dictionary".format(
            block.get("unitsEvidenceKind")))
    source = block.get("unitsEvidenceSource") if isinstance(block.get("unitsEvidenceSource"), dict) else {}
    dictionary = PROJECT_ROOT / str(source.get("file") or "")
    if not str(source.get("file") or "").startswith("tests/fixtures/usaspending/") or not dictionary.is_file():
        say("File A block names a dictionary this repository does not carry: {!r}".format(source.get("file")))
    elif hashlib.sha256(dictionary.read_bytes()).hexdigest() != str(source.get("sha256") or "").lower():
        say("File A block names a dictionary whose digest does not match the committed workbook")
    fixture_rel = str(block.get("fixture") or "")
    fixture = PROJECT_ROOT / fixture_rel
    if not fixture_rel.startswith("tests/fixtures/usaspending/") or not fixture.is_file():
        say("File A block cites a fixture this repository does not carry: {!r}".format(fixture_rel))
        return out
    if hashlib.sha256(fixture.read_bytes()).hexdigest() != str(block.get("documentSha256") or "").lower():
        say("File A block cites a fixture whose digest does not match the bytes on disk")
        return out
    try:
        data = _json.loads(fixture.read_text(encoding="utf-8"))
    except ValueError:
        say("File A fixture {!r} is not JSON".format(fixture_rel))
        return out
    rows = data.get("results") or []
    if level == "toptier":
        rows = [r for r in rows if str(r.get("toptier_code")) == str(block.get("toptierCode"))]
        printed_amount = rows[0].get("outlay_amount") if len(rows) == 1 else None
        printed_name = rows[0].get("agency_name") if len(rows) == 1 else None
    else:
        rows = [r for r in rows if str(r.get("id")) == str(block.get("bureauId"))]
        printed_amount = rows[0].get("total_outlays") if len(rows) == 1 else None
        printed_name = rows[0].get("name") if len(rows) == 1 else None
    if len(rows) != 1:
        say("File A key {!r} matches {} rows of its fixture, not one".format(block.get("key"), len(rows)))
        return out
    if not isinstance(printed_amount, (int, float)) or abs(float(printed_amount) - float(amount)) > 0.005:
        say("publishes File A outlay {!r}; the fixture prints {!r} for {!r}".format(amount, printed_amount, block.get("key")))
    if canonical_key(block.get("apiName")) != canonical_key(printed_name):
        say("File A block records apiName {!r}; the fixture prints {!r}".format(block.get("apiName"), printed_name))
    alias = block.get("nameAlias") if isinstance(block.get("nameAlias"), dict) else None
    if alias is None:
        if canonical_key(printed_name) != canonical_key(node.get("name")):
            say("File A row is named {!r}, which no longer names this node".format(printed_name))
    else:
        # An alias says two names are one unit. It is only ever a claim about
        # names, so it may not buy a stronger grade, it must be one this
        # repository wrote down for THIS node, and it may not paper over a
        # name that already matches.
        node_id = str(node.get("id") or "")
        mirrored = USASPENDING_NAME_ALIASES.get(node_id)
        if mirrored is None:
            say("File A block claims a name alias this repository does not carry for it")
        else:
            graph_name, api_name = mirrored
            if canonical_key(alias.get("graphName")) != canonical_key(graph_name):
                say("File A alias was written against {!r}; this gate carries {!r}".format(
                    alias.get("graphName"), graph_name))
            if canonical_key(alias.get("apiName")) != canonical_key(api_name):
                say("File A alias names {!r}; this gate carries {!r}".format(alias.get("apiName"), api_name))
            if canonical_key(node.get("name")) != canonical_key(graph_name):
                say("File A alias was written against {!r}, and this node is now called {!r}".format(
                    graph_name, node.get("name")))
            if canonical_key(alias.get("apiName")) != canonical_key(printed_name):
                say("File A alias names {!r}; the fixture prints {!r}".format(alias.get("apiName"), printed_name))
        if canonical_key(printed_name) == canonical_key(node.get("name")):
            say("File A block carries a name alias, but the fixture already names this node")
        if str(block.get("financialEvidenceStatus") or "") != "partial":
            say("File A block rests on a name alias but is graded {!r}; an alias cannot earn 'verified'".format(
                block.get("financialEvidenceStatus")))
        if not str(alias.get("basis") or "").strip():
            say("File A alias carries no basis saying why the two names are one unit")
    # Never the cost. Gross is not net, and year-to-date is not a period the
    # Treasury line reports, so equality here means the figure leaked.
    measured = str(node.get("cost_status") or "") in ("official", "root_total")
    cost = node.get("resolved_total_amount")
    if measured and isinstance(cost, (int, float)) and abs(float(cost) - float(amount)) <= 0.005:
        say("publishes its File A gross outlay as its measured cost")
    return out


# ---------------------------------------------------------------------------
# Where an agency's money goes: USAspending's FY2025 object-class breakdown
# (data_pipeline/verification/object_class.py, since 2026-10-08). Mirrored by
# node id -> toptier code: every toptier row whose name reduces to exactly one
# organisation (or a reviewed usaspending alias names), unique both ways,
# and `tests/test_object_class.py` pins this table equal to the derive step.
# The figures are re-read here from the three committed fixtures per agency
# with this file's own reader, which imports nothing from the module.
OBJECT_CLASS_AGENCIES = {
    "exec-dept-defense": "097",
    "exec-dept-dhs": "070",
    "exec-dept-doc": "013",
    "exec-dept-doe": "089",
    "exec-dept-doi": "014",
    "exec-dept-doj": "015",
    "exec-dept-dol": "1601",
    "exec-dept-dot": "069",
    "exec-dept-ed": "091",
    "exec-dept-hhs": "075",
    "exec-dept-hud": "086",
    "exec-dept-state": "019",
    "exec-dept-treasury": "020",
    "exec-dept-usda": "012",
    "exec-dept-va": "036",
    "exec-eop": "1100",
    "exec-ind-epa": "068",
    "exec-ind-misc-access-board": "310",
    "exec-ind-misc-administrative-conference-of-the-united-states": "302",
    "exec-ind-misc-advisory-council-on-historic-preservation": "306",
    "exec-ind-misc-african-development-foundation": "166",
    "exec-ind-misc-american-battle-monuments-commission-abmc": "074",
    "exec-ind-misc-americorps": "485",
    "exec-ind-misc-armed-forces-retirement-home": "084",
    "exec-ind-misc-broadcasting-board-of-governors-usagm": "514",
    "exec-ind-misc-chemical-safety-hazard-investigation-board-csb": "510",
    "exec-ind-misc-cigie": "542",
    "exec-ind-misc-commission-of-fine-arts": "323",
    "exec-ind-misc-commission-on-civil-rights": "326",
    "exec-ind-misc-defense-nuclear-facilities-safety-board": "347",
    "exec-ind-misc-delta-regional-authority": "517",
    "exec-ind-misc-election-assistance-commission-eac": "525",
    "exec-ind-misc-equal-employment-opportunity-commission-eeoc": "045",
    "exec-ind-misc-export-import-bank-of-the-u-s": "083",
    "exec-ind-misc-federal-election-commission-fec": "360",
    "exec-ind-misc-federal-labor-relations-authority-flra": "054",
    "exec-ind-misc-federal-mediation-and-conciliation-service": "093",
    "exec-ind-misc-federal-mine-safety-and-health-review-commission": "368",
    "exec-ind-misc-heritage-abroad-commission": "321",
    "exec-ind-misc-institute-of-museum-and-library-services": "474",
    "exec-ind-misc-inter-american-foundation": "164",
    "exec-ind-misc-international-trade-commission": "034",
    "exec-ind-misc-japan-united-states-friendship-commission": "382",
    "exec-ind-misc-madison-fellowship-foundation": "381",
    "exec-ind-misc-marine-mammal-commission": "387",
    "exec-ind-misc-merit-systems-protection-board-mspb": "389",
    "exec-ind-misc-millennium-challenge-corporation": "524",
    "exec-ind-misc-national-capital-planning-commission-ncpc": "394",
    "exec-ind-misc-national-endowment-for-the-arts-nea": "417",
    "exec-ind-misc-national-endowment-for-the-humanities-neh": "418",
    "exec-ind-misc-national-labor-relations-board-nlrb-independent": "420",
    "exec-ind-misc-national-mediation-board-nmb": "421",
    "exec-ind-misc-national-transportation-safety-board-ntsb": "424",
    "exec-ind-misc-northern-border-regional-commission": "573",
    "exec-ind-misc-nuclear-waste-technical-review-board": "431",
    "exec-ind-misc-occupational-safety-and-health-review-commission": "432",
    "exec-ind-misc-office-of-government-ethics": "434",
    "exec-ind-misc-office-of-special-counsel-osc": "062",
    "exec-ind-misc-peace-corps": "1125",
    "exec-ind-misc-pension-benefit-guaranty-corporation-pbgc": "1602",
    "exec-ind-misc-privacy-civil-liberties-oversight-board-pclob": "535",
    "exec-ind-misc-public-buildings-reform-board": "290",
    "exec-ind-misc-railroad-retirement-board": "060",
    "exec-ind-misc-selective-service-system": "090",
    "exec-ind-misc-surface-transportation-board": "472",
    "exec-ind-misc-trade-and-development-agency": "1133",
    "exec-ind-misc-truman-scholarship-foundation": "372",
    "exec-ind-misc-u-s-international-development-finance-corp-dfc": "077",
    "exec-ind-nara": "088",
    "exec-ind-nasa": "080",
    "exec-ind-nsf": "049",
    "exec-ind-opm": "024",
    "exec-ind-sba": "073",
    "exec-ind-ssa": "028",
    "exec-independent-agency-for-international-development": "072",
    "exec-independent-general-services-administration": "047",
    "exec-regulatory-cftc": "339",
    "exec-regulatory-cpsc": "061",
    "exec-regulatory-fcc": "027",
    "exec-regulatory-fdic": "051",
    "exec-regulatory-fmc": "065",
    "exec-regulatory-ftc": "029",
    "exec-regulatory-nrc": "031",
    "exec-regulatory-sec": "050",
    "jud-specialized-cavc": "345",
    "leg-support-gao": "005",
}
OBJECT_CLASS_FISCAL_YEAR = 2025
OBJECT_CLASS_STAFF_PREFIXES = ("11.", "12.")


def spending_by_kind_violations(node, block, label):
    """A `spendingByKind` block is the committed fixtures' own figures for the
    toptier agency the crosswalk reaches, FY2025, staff pay the sum of the
    11.x and 12.x rows it lists, on an organisation, and never the cost."""
    import hashlib
    import json as _json

    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(block, dict):
        say("spendingByKind {!r} is not a record".format(block))
        return out
    if is_post(node) or node.get("synthetic"):
        say("carries an object-class breakdown but is a {!r}, not an organisation".format(node.get("type")))
    node_id = str(node.get("id") or "")
    code = OBJECT_CLASS_AGENCIES.get(node_id)
    if code is None:
        say("carries an object-class breakdown, but the crosswalk reaches no toptier agency for it")
        return out
    if str(block.get("toptierCode")) != code:
        say("object-class block names toptier {!r}; the crosswalk reaches {!r}".format(block.get("toptierCode"), code))
        return out
    if block.get("source") != "usaspending_file_b_object_class" or block.get("basis") != "obligations":
        say("object-class block claims source {!r} basis {!r}".format(block.get("source"), block.get("basis")))
    if block.get("fiscalYear") != OBJECT_CLASS_FISCAL_YEAR or block.get("periodCoverage") != "full_fiscal_year":
        say("object-class block is not a whole fiscal year {} ({!r}, {!r})".format(
            OBJECT_CLASS_FISCAL_YEAR, block.get("fiscalYear"), block.get("periodCoverage")))
        return out
    documents = block.get("documents") if isinstance(block.get("documents"), dict) else {}
    loaded = {}
    for kind in ("minor", "major", "personnel"):
        doc = documents.get(kind) if isinstance(documents.get(kind), dict) else {}
        rel = "tests/fixtures/usaspending/object_class/{}/{}.json".format(kind, code)
        path = PROJECT_ROOT / rel
        if doc.get("file") != rel or not path.is_file():
            say("object-class block cites {!r} for {}, not the committed {}".format(doc.get("file"), kind, rel))
            return out
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        try:
            meta = _json.loads(path.with_name(path.name + ".meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        if digest != str(doc.get("sha256") or "").lower() or digest != str(meta.get("sha256") or "").lower():
            say("object-class {} fixture's digest is not the block's or its fetch record's".format(kind))
            return out
        url = str(doc.get("url") or "")
        if url != meta.get("url") or not url.startswith("https://api.usaspending.gov/") \
                or "fiscal_year={}".format(OBJECT_CLASS_FISCAL_YEAR) not in url:
            say("object-class {} block cites {!r}, not the fixture's FY{} USAspending URL".format(
                kind, url, OBJECT_CLASS_FISCAL_YEAR))
            return out
        loaded[kind] = (_json.loads(path.read_text(encoding="utf-8")).get("results") or [])
    money = lambda v: round(float(v), 2)
    groups = sorted((str(r.get("major_object_class_code")), str(r.get("major_object_class_name")),
                     money(r.get("obligated_amount"))) for r in loaded["major"])
    published = sorted((str(g.get("code")), str(g.get("name")), g.get("obligations"))
                       for g in block.get("groups") or [] if isinstance(g, dict))
    if published != groups:
        say("object-class groups are not the publisher's major classes as the fixture prints them")
    total = round(sum(g[2] for g in groups), 2)
    if block.get("totalObligations") != total or total <= 0:
        say("object-class total {!r} is not the fixture's {!r}".format(block.get("totalObligations"), total))
    classes = [[str(r.get("name")), money(r.get("obligated_amount")), money(r.get("gross_outlay_amount"))]
               for r in loaded["minor"]]
    if block.get("classes") != classes:
        say("object-class rows are not the fixture's classes with both figures")
    if abs(round(sum(c[1] for c in classes), 2) - total) > 1.0:
        say("object-class fixtures disagree: the classes do not sum to the major groups")
    if block.get("totalGrossOutlays") != round(sum(c[2] for c in classes), 2):
        say("object-class gross outlay total is not the sum of the fixture's rows")
    staff = block.get("staffPay") if isinstance(block.get("staffPay"), dict) else {}
    expected_rows = sorted([str(r.get("object_class_code")), str(r.get("object_class_name")), money(r.get("obligated_amount"))]
                           for r in loaded["personnel"]
                           if str(r.get("object_class_code") or "").startswith(OBJECT_CLASS_STAFF_PREFIXES))
    listed = staff.get("classes") or []
    if listed != expected_rows:
        say("staff pay lists {!r}; the fixture's 11.x and 12.x rows are {!r}".format(listed, expected_rows))
    amount = staff.get("amount")
    listed_sum = round(sum(r[2] for r in listed if isinstance(r, list) and len(r) == 3
                           and isinstance(r[2], (int, float))), 2)
    if not isinstance(amount, (int, float)) or isinstance(amount, bool) or amount != listed_sum:
        say("staff pay {!r} is not the sum of the rows it lists ({!r})".format(amount, listed_sum))
    elif amount <= 0:
        say("publishes a staff pay of {!r}; zero is never published".format(amount))
    elif total > 0 and staff.get("share") != round(amount / total, 4):
        say("staff pay share {!r} is not its amount over the total".format(staff.get("share")))
    if "13.0" in str(staff.get("note") or "") and "not included" not in str(staff.get("note") or ""):
        say("staff pay note does not say 13.0 is excluded")
    if not str(staff.get("note") or "").strip() or not str(block.get("note") or "").strip():
        say("object-class block carries no note saying what the figures are")
    alias = block.get("nameAlias") if isinstance(block.get("nameAlias"), dict) else None
    expected_graph = USASPENDING_NAME_ALIASES[node_id][0] if alias and node_id in USASPENDING_NAME_ALIASES else None
    if alias is None and canonical_key(block.get("apiName")) != canonical_key(node.get("name")):
        say("object-class block names {!r}, which no longer names this node".format(block.get("apiName")))
    if alias is not None and (expected_graph is None or canonical_key(node.get("name")) != canonical_key(expected_graph)
                              or canonical_key(alias.get("apiName")) != canonical_key(USASPENDING_NAME_ALIASES[node_id][1])):
        say("object-class block rests on a name alias this repository does not carry for this node")
    measured = str(node.get("cost_status") or "") in ("official", "root_total")
    cost = node.get("resolved_total_amount")
    if measured and isinstance(cost, (int, float)):
        for figure in (block.get("totalObligations"), block.get("totalGrossOutlays"), amount):
            if isinstance(figure, (int, float)) and abs(float(cost) - float(figure)) <= 0.005:
                say("publishes an object-class figure as its measured cost")
    for url in node.get("sourceUrls") or []:
        if "object_class" in str(url) and "usaspending.gov" in str(url):
            say("puts an object-class URL among its own sources")
    if "object_class" in str(node.get("verificationMethod") or ""):
        say("claims a verification method from the object-class breakdown")
    return out


# ---------------------------------------------------------------------------
# USAJOBS vacancy announcements as a LISTING of a title family's pay plan and
# grade (data_pipeline/verification/usajobs.py, since 2026-10-07, the owner's
# decision). Mirrored here by family, with the announcements each family rests
# on, and re-read from the committed pages with this file's own stdlib reader,
# which imports nothing from the module it checks. Only the overview of each
# page is ever read -- from the main content to the "This job is open to"
# section -- so the agency contact, a named person, is never parsed by either
# reader; the gate keeps it out of the published blocks structurally: every
# string the block quotes from an announcement must be the overview's own,
# and nothing shaped like an e-mail address or a telephone number may appear.
# The posting's Salary cell IS read here, and only so it can be refused: it is
# the duty station's locality range, and a block carrying any of its figures
# has published what this listing must never publish.
USAJOBS_SOURCE = "usajobs_vacancy_announcements"
USAJOBS_METHOD = "pay_plan_and_grade_stated_by_every_usajobs_announcement_for_the_title_family"
USAJOBS_GRADE_PAY_METHOD = "base_range_for_the_grade_every_usajobs_announcement_for_the_title_family_states"
USAJOBS_FIXTURE_DIR = PROJECT_ROOT / "tests" / "fixtures" / "usajobs"
USAJOBS_MINIMUM_ANNOUNCEMENTS = 2
#: family -> the membership rule, read off the tree, and the announcements.
#: Only families the module LISTS are here: the Network CFO family (one
#: announcement) and the CNO (Title 38, no national range) are declined, so a
#: block naming either is a block on a node outside the reviewed families.
USAJOBS_VACANCY_FAMILIES = {
    "vamc_associate_director_administrative": {
        "nodeName": "VAMC Associate Director (Administrative)",
        "parentName": "VA Medical Centers",
        "grandparentType": "VISN",
        "payPlan": "GS",
        "grade": "15",
        "series": "0670",
        "announcements": ("848110500", "848756100", "860101900", "863018500", "880101300"),
    },
}
_USAJOBS_CACHE = {}
_USAJOBS_CONTACT_SHAPES = (
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"\(?\b\d{3}\)?[-.\s]\d{3}[-.]\d{4}\b"),
    re.compile(r"(?i)mailto:|tel:"),
)


def _usajobs_text(fragment):
    import html as _html

    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def usajobs_announcement(announcement_id):
    """One committed announcement's overview, read with this file's own
    regular expressions, or None. Digest recomputed from the bytes and
    compared with the fetch's own record; the fetch must be of the
    announcement's own address and must not have landed elsewhere."""
    key = str(announcement_id)
    if key in _USAJOBS_CACHE:
        return _USAJOBS_CACHE[key]
    result = None
    path = USAJOBS_FIXTURE_DIR / "{}.html".format(key)
    meta_path = USAJOBS_FIXTURE_DIR / "{}.html.meta.json".format(key)
    try:
        raw = path.read_bytes()
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw, meta = None, None
    url = "https://www.usajobs.gov/job/{}".format(key)
    if (
        raw is not None and re.fullmatch(r"\d{6,12}", key)
        and fixture_digest(path) == str(meta.get("sha256") or "").lower()
        and str(meta.get("url") or "") == url and str(meta.get("final_url") or "") == url
        and int(meta.get("status") or 0) == 200 and not meta.get("error")
    ):
        page = raw.decode("utf-8", errors="replace")
        start = page.find('<main id="main_content">')
        end = page.find('id="joa-hiring-paths"', start if start >= 0 else 0)
        overview = page[start:end] if 0 <= start < end else ""
        if overview and not any(m in overview.casefold() for m in ("mailto:", "tel:", "agency contact")):
            def all_of(pattern):
                return sorted({_usajobs_text(m) for m in re.findall(pattern, overview, re.S)} - {""})

            def date_of(labels):
                found = sorted({m for label in labels for m in re.findall(
                    re.escape(label) + r"</span>\s*([0-9/]+)\s*</div>", overview)})
                if len(found) != 1:
                    return None
                month, day, year = found[0].split("/")
                return "{}-{}-{}".format(year, month, day)

            banner = {
                field: all_of(r'class="[^"]*\b' + cls + r'\b[^"]*">(.*?)</(?:h1|div)>')
                for field, cls in (
                    ("title", "usajobs-joa-banner__title"), ("department", "usajobs-joa-banner__dept"),
                    ("agency", "usajobs-joa-banner__agency"), ("hiringOrganization", "usajobs-joa-banner__hiring-organization"),
                )
            }
            grades = all_of(r"Pay scale &amp; grade</dt>\s*<dd>\s*<div>(.*?)</div>")
            series_blocks = re.findall(r"Occupations and job series</div>\s*<ul>(.*?)</ul>", overview, re.S)
            series = sorted({_usajobs_text(li)[:4] for block in series_blocks for li in re.findall(r"<li>(.*?)</li>", block, re.S)})
            locations = []
            for item in re.findall(r'class="location-item[^"]*"[^>]*>\s*<div class="font-bold">(.*?)</div>', overview, re.S):
                place = _usajobs_text(item)
                if place and place not in locations:
                    locations.append(place)
            salaries = re.findall(r"\$\s*([0-9][0-9,]*(?:\.[0-9]{2})?)", " ".join(
                _usajobs_text(m) for m in re.findall(r">Salary</dt>\s*<dd>(.*?)</dd>", overview, re.S)))
            if all(len(v) == 1 for v in banner.values()) and len(grades) == 1:
                result = {
                    "id": key, "url": url, "documentSha256": fixture_digest(path),
                    "fetchedAt": str(meta.get("fetched_at") or ""),
                    **{field: values[0] for field, values in banner.items()},
                    "payScaleAndGrade": grades[0],
                    "series": series,
                    "locations": locations,
                    "openDate": date_of(("Open date:",)),
                    "closeDate": date_of(("Close date:", "Closed date:", "Closing date:")),
                    # Read only to be refused: the locality salary, as digit
                    # strings with and without separators.
                    "salaryFigures": sorted({s for figure in salaries for s in (figure, figure.replace(",", "").split(".")[0])}),
                    "overview": overview,
                    "overviewText": _usajobs_text(overview),
                }
    _USAJOBS_CACHE[key] = result
    return result


def _usajobs_strings(value):
    """Every string and number in a block, as text."""
    if isinstance(value, dict):
        for item in value.values():
            yield from _usajobs_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _usajobs_strings(item)
    elif isinstance(value, bool) or value is None:
        return
    elif isinstance(value, (int, float)):
        yield "{:.0f}".format(value) if float(value).is_integer() else str(value)
        yield "{:,.0f}".format(value)
    else:
        yield str(value)


def usajobs_leak_violations(node, block, field, announcement_ids, label):
    """A block that carries a contact or an announcement's salary."""
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    texts = list(_usajobs_strings(block))
    for shape in _USAJOBS_CONTACT_SHAPES:
        if any(shape.search(t) for t in texts):
            say("carries a contact-shaped string in {}; no contact is ever read from an announcement".format(field))
            break
    for announcement_id in announcement_ids:
        page = usajobs_announcement(announcement_id)
        if page is None:
            continue
        for figure in page["salaryFigures"]:
            if len(figure.replace(",", "")) >= 5 and any(figure in t for t in texts):
                say("publishes {!r} in {}, a figure from announcement {}'s locality salary; the listing publishes no salary".format(
                    figure, field, announcement_id))
    return out


def vacancy_listing_violations(node, listing, today, label, parent, grandparent):
    """Everything that must be true of a USAJOBS vacancy listing."""
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(listing, dict):
        say("positionVacancyListing {!r} is not a record".format(listing))
        return out
    type_text = str(node.get("type") or "").casefold()
    if not any(word in type_text for word in ("position", "role", "office holder")):
        say("carries a vacancy listing but is a {!r}, not a post".format(node.get("type")))
    if node.get("representsPosts"):
        say("carries a vacancy listing but stands for several posts")
    if listing.get("source") != USAJOBS_SOURCE or listing.get("method") != USAJOBS_METHOD:
        say("carries a vacancy listing from {!r} / {!r}, which this pipeline does not produce".format(
            listing.get("source"), listing.get("method")))
    family = USAJOBS_VACANCY_FAMILIES.get(str(listing.get("family") or ""))
    if family is None:
        say("carries a vacancy listing for family {!r}, which is not a reviewed family the announcements list".format(
            listing.get("family")))
        return out
    # Membership, off the tree the gate is walking.
    if (
        str(node.get("name") or "") != family["nodeName"]
        or not isinstance(parent, dict) or str(parent.get("name") or "") != family["parentName"]
        or not isinstance(grandparent, dict) or str(grandparent.get("type") or "") != family["grandparentType"]
    ):
        say("carries the {} family's vacancy listing but is not a {!r} under {!r} in a {}".format(
            listing.get("family"), family["nodeName"], family["parentName"], family["grandparentType"]))
    announcements = listing.get("announcements")
    if not isinstance(announcements, list):
        say("names no announcements")
        return out
    ids = [str(a.get("id") or "") if isinstance(a, dict) else "" for a in announcements]
    if len(ids) < USAJOBS_MINIMUM_ANNOUNCEMENTS:
        say("rests on {} announcement(s); one posting is one vacancy, and a listing needs at least {}".format(
            len(ids), USAJOBS_MINIMUM_ANNOUNCEMENTS))
    if sorted(ids) != sorted(family["announcements"]) or len(set(ids)) != len(ids):
        say("names announcements {!r}; the reviewed family rests on {!r}".format(ids, list(family["announcements"])))
    if listing.get("announcementCount") != len(ids):
        say("says {!r} announcements and lists {}".format(listing.get("announcementCount"), len(ids)))
    grades_printed = set()
    for item in announcements:
        if not isinstance(item, dict):
            continue
        page = usajobs_announcement(item.get("id"))
        if page is None:
            say("names announcement {!r}, which is not committed, does not match its digest, or cannot be read".format(item.get("id")))
            continue
        grades_printed.add(page["payScaleAndGrade"])
        for key in ("url", "documentSha256", "fetchedAt", "title", "department", "agency", "hiringOrganization",
                    "payScaleAndGrade", "openDate", "closeDate"):
            if str(item.get(key) or "") != str(page[key] or ""):
                say("quotes announcement {}'s {} as {!r}; the page prints {!r}".format(
                    page["id"], key, item.get(key), page[key]))
        if list(item.get("locations") or []) != page["locations"]:
            say("lists announcement {}'s locations as {!r}; the page prints {!r}".format(page["id"], item.get("locations"), page["locations"]))
        if sorted(str(s.get("code") or "") for s in (item.get("series") or []) if isinstance(s, dict)) != page["series"]:
            say("quotes announcement {}'s series wrongly".format(page["id"]))
        if family["series"] not in page["series"]:
            say("rests on announcement {}, which is not in series {}".format(page["id"], family["series"]))
        for text in _usajobs_strings(item):
            if not text or text.replace(",", "").isdigit() or re.fullmatch(r"\d{4}", text) or text in (
                page["url"], page["documentSha256"], page["fetchedAt"], page["openDate"], page["closeDate"], page["id"],
            ):
                continue
            # Every quoted string is the overview's own: a string from
            # anywhere else on the page -- the contact, above all -- is
            # refused without the gate ever having to read it.
            if _usajobs_text(text) not in page["overviewText"]:
                say("quotes {!r} from announcement {}, which its overview does not print".format(text[:60], page["id"]))
    if len(grades_printed) != 1:
        say("rests on announcements that print {!r}; a listing needs every one to print the same pay plan and grade".format(
            sorted(grades_printed)))
    expected_cell = "{} {}".format(family["payPlan"], family["grade"])
    if grades_printed and grades_printed != {expected_cell}:
        say("lists the family at {!r}; the announcements print {!r}".format(expected_cell, sorted(grades_printed)))
    if str(listing.get("payPlan") or "") != family["payPlan"] or str(listing.get("payLevel") or "") != family["grade"]:
        say("lists pay plan {!r} grade {!r}; the announcements print {}".format(
            listing.get("payPlan"), listing.get("payLevel"), expected_cell))
    if listing.get("payPlanAndLevelOnOneRow") is not True:
        say("does not say the announcements print the pay plan and grade in one cell")
    if listing.get("reportedPay") is not None:
        say("publishes a rate of pay; a vacancy listing states a grade and no salary")
    if str(listing.get("url") or "") not in [str(a.get("url") or "") for a in announcements if isinstance(a, dict)]:
        say("cites {!r}, which is not one of its own announcements".format(listing.get("url")))
    checked = str(listing.get("checkedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a vacancy listing without a past retrieval date ({!r})".format(checked))
    if not str(listing.get("edition") or "").strip() or not str(listing.get("statement") or "").strip():
        say("does not say which announcements it is or what they state")
    elif "none names this node" not in str(listing.get("statement")) or "not published" not in str(listing.get("statement")):
        say("does not say that no announcement names this node and that their salaries are not published")
    # It verifies nothing and places nothing.
    usajobs_urls = {"https://www.usajobs.gov/job/{}".format(i) for i in ids}
    if usajobs_urls & {str(u) for u in (node.get("sourceUrls") or [])}:
        say("cites a vacancy announcement as a source of the post's existence")
    if "usajobs" in str(node.get("verificationMethod") or "") or "usajobs" in str(node.get("placementMethod") or ""):
        say("claims a verification or a placement from vacancy announcements, which name no node")
    out.extend(usajobs_leak_violations(node, listing, "positionVacancyListing", ids, label))
    return out


def vacancy_grade_pay_violations(node, pay, listing, label):
    """The checks a range resting on a vacancy listing needs beyond
    `grade_pay_violations`: General Schedule only, the method its own, the
    same announcements as the listing beneath it, the words that say it is a
    range and nobody's pay, and no salary or contact anywhere in it."""
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    source = pay.get("listingSource") if isinstance(pay.get("listingSource"), dict) else {}
    if str(pay.get("kind") or "") != "general_schedule_grade":
        say("ranges {!r} from a vacancy listing; announcements state a General Schedule grade and nothing else".format(pay.get("kind")))
    if pay.get("method") != USAJOBS_GRADE_PAY_METHOD:
        say("ranges a vacancy listing's grade under method {!r}".format(pay.get("method")))
    ids = [str(a.get("id") or "") for a in (source.get("announcements") or []) if isinstance(a, dict)]
    listed = [str(a.get("id") or "") for a in ((listing or {}).get("announcements") or []) if isinstance(a, dict)] if isinstance(listing, dict) else []
    if ids != listed or source.get("announcementCount") != len(ids):
        say("names announcements {!r} for its grade; the listing beneath it rests on {!r}".format(ids, listed))
    if isinstance(listing, dict) and source.get("family") != listing.get("family"):
        say("names family {!r}; the listing beneath it is {!r}".format(source.get("family"), listing.get("family")))
    statement = str(pay.get("vacancyStatement") or "")
    if "{} USAJOBS announcements".format(len(ids)) not in statement or "not anyone's pay" not in statement or "before locality" not in statement:
        say("does not say in words how many announcements list the grade and that the range is base pay before locality, not anyone's pay")
    out.extend(usajobs_leak_violations(node, pay, "positionGradePay", ids, label))
    return out


# ---------------------------------------------------------------------------
# Who pays a post, where committed official documents say it is not the
# federal government (data_pipeline/verification/employment_status.py, since
# 2026-10-07, the owner's decision). Three documents: NETL's own page says
# DOE operates 17 laboratories and 16 are contractor-operated; DOE's index
# labels the 17 by name; 48 CFR part 970 says the contractors managing and
# operating DOE's laboratories set their employees' compensation and that
# DOE finances the contracts. Everything below is mirrored by hand and
# re-read from the committed bytes with a reading of this file's own, and
# tests/test_employment_status.py pins each mirror equal to the module.
# ---------------------------------------------------------------------------

EMPLOYER_FIELD = "positionEmployer"
EMPLOYER_KIND = "contractor_operated_laboratory"
EMPLOYER_METHOD = "laboratory_doe_states_is_contractor_operated"
#: Mirrors the keys employment_status.apply_employment_status writes.
EMPLOYER_BLOCK_KEYS = frozenset({
    "federallyPaid", "kind", "method", "laboratoryId", "laboratoryName", "laboratoryListedAs",
    "headline", "notEstablished", "documents", "documentCount", "readOn",
})
EMPLOYER_FIXTURE_DIR = PROJECT_ROOT / "tests" / "fixtures" / "doe"
EMPLOYER_NETL_ID = "exec-dept-doe-national-energy-technology-laboratory"
EMPLOYER_NETL_LISTED_AS = "National Energy Technology Laboratory"
EMPLOYER_LABORATORY_COUNT = 17
#: Mirrors employment_status.CONTRACTOR_OPERATED_LABS: node id -> (the name
#: the row was written against, the label DOE's index prints).
EMPLOYER_LABS = {
    "exec-dept-doe-ames-national-laboratory": ("Ames National Laboratory", "Ames National Laboratory"),
    "exec-dept-doe-argonne-national-laboratory": ("Argonne National Laboratory", "Argonne National Laboratory"),
    "exec-dept-doe-brookhaven-national-laboratory": ("Brookhaven National Laboratory", "Brookhaven National Laboratory"),
    "exec-dept-doe-fermi-national-accelerator-laboratory": (
        "Fermi National Accelerator Laboratory", "Fermi National Accelerator Laboratory"),
    "exec-dept-doe-idaho-national-laboratory": ("Idaho National Laboratory", "Idaho National Laboratory"),
    "exec-dept-doe-lawrence-berkeley-national-laboratory": (
        "Lawrence Berkeley National Laboratory", "Lawrence Berkeley National Laboratory"),
    "exec-dept-doe-lawrence-livermore-national-laboratory": (
        "Lawrence Livermore National Laboratory", "Lawrence Livermore National Laboratory"),
    "exec-dept-doe-los-alamos-national-laboratory": ("Los Alamos National Laboratory", "Los Alamos National Laboratory"),
    "exec-dept-doe-national-renewable-energy-laboratory": (
        "National Laboratory of the Rockies (NLR)", "National Laboratory of the Rockies"),
    "exec-dept-doe-oak-ridge-national-laboratory": ("Oak Ridge National Laboratory", "Oak Ridge National Laboratory"),
    "exec-dept-doe-pacific-northwest-national-laboratory": (
        "Pacific Northwest National Laboratory", "Pacific Northwest National Laboratory"),
    "exec-dept-doe-princeton-plasma-physics-laboratory": (
        "Princeton Plasma Physics Laboratory", "Princeton Plasma Physics Laboratory"),
    "exec-dept-doe-sandia-national-laboratories": ("Sandia National Laboratories", "Sandia National Laboratories"),
    "exec-dept-doe-savannah-river-national-laboratory": (
        "Savannah River National Laboratory", "Savannah River National Laboratory"),
    "exec-dept-doe-slac-national-accelerator-laboratory": (
        "SLAC National Accelerator Laboratory", "SLAC National Accelerator Laboratory"),
    "exec-dept-doe-thomas-jefferson-national-accelerator-facility": (
        "Thomas Jefferson National Accelerator Facility", "Thomas Jefferson National Accelerator Facility"),
}
#: Mirrors employment_status.DOCUMENTS: role -> (fixture, the address it was
#: fetched from, the title the block prints, the date it prints or None,
#: [(CFR section or None, quoted text)]). Order is the block's.
EMPLOYER_DOCUMENTS = (
    ("operator", "netl_operating_model.html", "https://netl.doe.gov/node/12519",
     "The NETL Unique Advantage of Being a Government-Owned, Government-Operated Laboratory", "May 22, 2023", (
         (None, "The U.S. Department of Energy operates 17 national laboratories. NETL is the only government-owned, "
                "government-operated facility. The other 16 are government-owned, contractor-operated."),
     )),
    ("laboratories", "national_laboratories.html", "https://www.energy.gov/national-laboratories",
     "National Laboratories (energy.gov)", None, (
         (None, "The Energy Department's 17 National Labs"),
         (None, "NETL is government-owned and government-operated (GOGO)"),
     )),
    ("regulation", "dear_48_cfr_970_govinfo2025.xml",
     "https://www.govinfo.gov/content/pkg/CFR-2025-title48-vol5/xml/CFR-2025-title48-vol5-part970.xml",
     "48 CFR part 970 (Department of Energy Acquisition Regulation)", None, (
         ("970.2770-3", "DOE has negotiated technology transfer clauses with the contractors managing and operating "
                        "its laboratories."),
         ("970.0371-7", "Employees of a management and operating contractor are entitled to the same rights and "
                        "privileges with respect to outside employment as other citizens."),
         ("970.3102-506", "Generally, the compensation paid individual employees should be left to the judgment of "
                          "contractors subject to the limitations of DOE-approved compensation policies, programs, "
                          "classification systems, and schedules"),
         ("970.3102-370", "The contracts are totally financed by DOE advance payments"),
     )),
)
#: Mirrors employment_status's three sentence templates. The panel prints
#: them as the reason, so an unmirrored sentence would be a free channel.
EMPLOYER_HEADLINE = (
    "Not on a federal pay schedule: {laboratory} is one of the 16 DOE laboratories operated by a contractor "
    "(DOE, NETL page, May 22, 2023)."
)
EMPLOYER_NOT_ESTABLISHED = (
    "No document here names who holds this post or says every holder is the contractor's employee, and the "
    "title is a template every DOE laboratory node carries. 'Not on a federal pay schedule' means not paid as a federal "
    "employee on a federal pay schedule; the money is DOE's, through the contract."
)
#: Every field a pay document writes on a post: the three classes declared
#: further down (INCUMBENCY_, OFFICE_RATE_ and UNIFORM_ROSTER_PAY_FIELDS),
#: spelled out because they are defined after this point; a test pins the
#: two equal.
EMPLOYER_PAY_FIELDS = (
    "positionPayRate", "positionGradePay", "positionCurrentPay", "positionSchedulePay",
    "positionStatutoryPay", "positionDerivedPay", "positionTierPay", "positionTierReferencePay",
    "positionMilitaryPay", "positionReportedPay",
)
_EMPLOYER_READING = {}


def _employer_html_text(markup):
    import html as _html

    markup = re.sub(r"(?is)<(script|style|noscript|template)\b.*?</\1\s*>", " ", markup)
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", markup))).strip()


def employer_reading(directory=None):
    """The three documents as this gate reads them: digest recomputed against
    the fetch's own record, every mirrored quote re-found (a CFR quote inside
    the one SECTION whose SECTNO it names), and DOE's laboratory labels.
    Returns {"documents": {role: {...}}, "labels": [...], "problems": [...]}."""
    import hashlib as _hashlib
    import html as _html

    directory = Path(directory) if directory else EMPLOYER_FIXTURE_DIR
    key = str(directory)
    if key in _EMPLOYER_READING:
        return _EMPLOYER_READING[key]
    problems = []
    documents = {}
    labels = []
    for role, fixture, url, title, dated, quotes in EMPLOYER_DOCUMENTS:
        path = directory / fixture
        try:
            raw = path.read_bytes()
            meta = json.loads(path.with_name(path.name + ".meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            problems.append("{}: unreadable ({})".format(fixture, error))
            continue
        digest = _hashlib.sha256(raw).hexdigest()
        if digest != str(meta.get("sha256") or ""):
            problems.append("{}: sha256 {} is not the {} its fetch recorded".format(fixture, digest, meta.get("sha256")))
        if str(meta.get("url") or "") != url or str(meta.get("final_url") or "") != url:
            problems.append("{}: fetched from {}, not the mirrored {}".format(fixture, meta.get("final_url"), url))
        markup = raw.decode("utf-8", errors="replace")
        if fixture.endswith(".xml"):
            sections = {}
            for block in re.findall(r"<SECTION>(.*?)</SECTION>", markup, re.S):
                number = re.search(r"<SECTNO>\s*(.*?)\s*</SECTNO>", block, re.S)
                text = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", block))).strip()
                sections.setdefault(number.group(1).strip() if number else "", []).append(text)
            for section, quote in quotes:
                found = sections.get(section) or []
                if len(found) != 1 or quote not in found[0]:
                    problems.append("48 CFR {} does not print, once, in that section: {!r}".format(section, quote[:80]))
        else:
            text = _employer_html_text(markup)
            for _section, quote in quotes:
                if quote not in text:
                    problems.append("{} does not print: {!r}".format(fixture, quote[:80]))
            if dated and (title not in text or dated not in text):
                problems.append("{} does not print the title and date the block cites it by".format(fixture))
            if role == "laboratories":
                labels = [
                    re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", inner))).strip()
                    for attrs, inner in re.findall(r"<button([^>]*)>(.*?)</button>", markup, re.S)
                    if re.search(r'class="[^"]*\busa-accordion__button\b', attrs)
                    and re.search(r'aria-controls="energy-accordion', attrs)
                ]
        documents[role] = {"url": url, "sha256": digest, "recordedSha256": meta.get("sha256"),
                           "fetchedAt": meta.get("fetched_at"), "quotes": [q for _s, q in quotes],
                           "sections": [s for s, _q in quotes], "title": title, "dated": dated}
    expected = {listed for _name, listed in EMPLOYER_LABS.values()} | {EMPLOYER_NETL_LISTED_AS}
    if len(labels) != EMPLOYER_LABORATORY_COUNT or set(labels) != expected:
        problems.append("DOE's index labels {} laboratories ({}); the mirror expects exactly the {}".format(
            len(labels), sorted(set(labels) ^ expected), EMPLOYER_LABORATORY_COUNT))
    reading = {"documents": documents, "labels": labels, "problems": problems}
    _EMPLOYER_READING[key] = reading
    return reading


def employer_violations(node, block, today, label, tree_parent_id, parent_node, reading=None):
    """Everything that must be true of a `positionEmployer` block."""
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(block, dict):
        say("carries a {} as its employer block".format(type(block).__name__))
        return out
    reading = reading if reading is not None else employer_reading()
    for problem in reading["problems"]:
        say("rests on a document the gate cannot read as cited: {}".format(problem))
    if not is_post(node):
        say("is not a post; an employer is a fact about a post")
    if block.get("federallyPaid") is not False:
        say("says federallyPaid {!r}; this block exists only to say false".format(block.get("federallyPaid")))
    if block.get("kind") != EMPLOYER_KIND or block.get("method") != EMPLOYER_METHOD:
        say("names kind/method {!r}/{!r}".format(block.get("kind"), block.get("method")))
    # Only the keys the module writes: an extra key is text the panel or a
    # reader could take as part of the claim with nothing checking it.
    extra = sorted(set(block) - EMPLOYER_BLOCK_KEYS)
    if extra:
        say("carries keys the module never writes: {}".format(", ".join(extra)))
    if tree_parent_id == EMPLOYER_NETL_ID:
        say("sits on a post of NETL, the one government-operated laboratory; its posts are federal")
    elif tree_parent_id not in EMPLOYER_LABS:
        say("sits under {!r}, which is not one of the sixteen contractor-operated laboratories".format(tree_parent_id))
    else:
        node_name, listed_as = EMPLOYER_LABS[tree_parent_id]
        parent_name = str((parent_node or {}).get("name") or "")
        if parent_name != node_name:
            say("sits under {!r}, renamed from the {!r} the identification was reviewed against".format(parent_name, node_name))
        if listed_as not in reading["labels"]:
            say("names a laboratory DOE's index does not label: {!r}".format(listed_as))
        if block.get("laboratoryListedAs") != listed_as:
            say("quotes DOE's label {!r}; the reviewed label is {!r}".format(block.get("laboratoryListedAs"), listed_as))
        if block.get("laboratoryName") != parent_name:
            say("names laboratory {!r}; the tree's parent is {!r}".format(block.get("laboratoryName"), parent_name))
        if block.get("headline") != EMPLOYER_HEADLINE.format(laboratory=parent_name):
            say("publishes a headline sentence that is not the mirrored one")
    if block.get("laboratoryId") != tree_parent_id:
        say("names laboratory {!r}; the tree gives it parent {!r}".format(block.get("laboratoryId"), tree_parent_id))
    if block.get("notEstablished") != EMPLOYER_NOT_ESTABLISHED:
        say("does not say in the mirrored words what no document here establishes")
    present = [field for field in EMPLOYER_PAY_FIELDS if field in node]
    if present:
        say("carries a pay claim ({}) beside a claim that no federal pay schedule applies".format(", ".join(present)))
    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official"):
        say("sits beside a measured cost")
    documents = block.get("documents")
    roles = [str(d.get("role") or "") for d in documents if isinstance(d, dict)] if isinstance(documents, list) else []
    if roles != [role for role, _f, _u, _t, _d, _q in EMPLOYER_DOCUMENTS]:
        say("lists documents {!r}; the claim rests on the operator page, DOE's index and 48 CFR part 970, in that order".format(roles))
    else:
        for doc in documents:
            mirror = reading["documents"].get(doc.get("role"))
            if mirror is None:
                continue
            if doc.get("url") != mirror["url"]:
                say("cites {} for the {} document; the committed one is {}".format(doc.get("url"), doc.get("role"), mirror["url"]))
            if doc.get("sha256") != mirror["sha256"] or doc.get("sha256") != mirror["recordedSha256"]:
                say("cites digest {} for the {} document; the committed bytes are {}".format(doc.get("sha256"), doc.get("role"), mirror["sha256"]))
            if doc.get("fetchedAt") != mirror["fetchedAt"]:
                say("dates the {} document {!r}; its fetch recorded {!r}".format(doc.get("role"), doc.get("fetchedAt"), mirror["fetchedAt"]))
            doc_extra = sorted(set(doc) - {"role", "title", "url", "sha256", "fetchedAt", "dated", "quotes"})
            if doc_extra:
                say("cites the {} document with keys the module never writes: {}".format(doc.get("role"), ", ".join(doc_extra)))
            if doc.get("title") != mirror["title"] or doc.get("dated") != mirror["dated"]:
                say("names the {} document {!r} ({!r}); the mirror cites it as {!r} ({!r})".format(
                    doc.get("role"), doc.get("title"), doc.get("dated"), mirror["title"], mirror["dated"]))
            quotes = doc.get("quotes") if isinstance(doc.get("quotes"), list) else []
            texts = [str(q.get("text") or "") for q in quotes if isinstance(q, dict)]
            sections = [q.get("section") for q in quotes if isinstance(q, dict)]
            if any(not isinstance(q, dict) or set(q) - {"text", "section"} for q in quotes):
                say("quotes the {} document with keys the module never writes".format(doc.get("role")))
            if texts != mirror["quotes"] or sections != mirror["sections"]:
                say("quotes the {} document in words or sections the mirror does not carry".format(doc.get("role")))
    urls = {str(d.get("url") or "") for d in documents if isinstance(d, dict)} if isinstance(documents, list) else set()
    if block.get("documentCount") != len(urls) or len(urls) != len(EMPLOYER_DOCUMENTS):
        say("counts {!r} documents; it lists {}".format(block.get("documentCount"), len(urls)))
    mirrored_urls = {url for _r, _f, url, _t, _d, _q in EMPLOYER_DOCUMENTS}
    leaked = sorted(u for u in (node.get("sourceUrls") or []) if str(u) in mirrored_urls)
    if leaked:
        say("puts an employer document among its own sources: {}".format(", ".join(leaked)))
    if str(node.get("verificationMethod") or "") == EMPLOYER_METHOD or "contractor_operated" in str(node.get("placementMethod") or ""):
        say("claims a verification or a placement from documents that name no post")
    read_on = str(block.get("readOn") or "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", read_on) or read_on > today:
        say("is dated {!r}, which is not a past ISO date".format(read_on))
    return out


def grade_pay_violations(node, pay, listing, today, label):
    """Everything that must be true of a base-pay RANGE looked up from a
    salary table for the pay plan or grade the archive reports.

    The claim is a join, as positionPayRate's is -- *the archive files this
    post on pay plan GS at grade 15; Salary Table 2026-GS pays grade 15 from
    $126,384 to $164,301 before locality* -- and every rule here stops one
    half being published as if it were the other, a range being read as a
    rate, or either being read as this unit's cost.
    """
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(pay, dict):
        say("positionGradePay {!r} is not a record".format(pay))
        return out

    type_text = str(node.get("type") or "").casefold()
    if not any(word in type_text for word in ("position", "role", "office holder")):
        say("carries a base-pay range but is a {!r}, not a post".format(node.get("type")))
    if node.get("representsPosts"):
        say("carries one post's pay range but stands for several posts")

    kind = str(pay.get("kind") or "")
    plan = str(pay.get("payPlan") or "")
    grade = str(pay.get("grade") or "")
    if kind == "general_schedule_grade":
        plans = ("GS",)
    elif kind in PAY_STRUCTURE_TABLES:
        plans = PAY_STRUCTURE_TABLES[kind]["payPlans"]
    else:
        say("publishes a range of kind {!r}, which this pipeline does not produce".format(kind))
        return out
    if plan not in plans:
        say("publishes a {} range for pay plan {!r}; that table covers {!r}".format(kind, plan, plans))

    # The listing half: the pay plan (and grade) must still be what the
    # archive publishes on this very node, and the archive must not itself
    # state a rate, which would make the range a second figure for one post.
    if not isinstance(listing, dict):
        say("claims a table range with no position listing beneath it to say what pay plan the post is on")
    else:
        if str(listing.get("payPlan") or "") != plan:
            say("ranges pay plan {!r} but its listing reports {!r}".format(plan, listing.get("payPlan")))
        if listing.get("reportedPay") is not None:
            say("carries a table range beside a rate the archive states; two figures for one post")
        if kind == "general_schedule_grade":
            if str(listing.get("payLevel") or "") != grade:
                say("ranges grade {!r} but its listing reports {!r}".format(grade, listing.get("payLevel")))
            if not listing.get("payPlanAndLevelOnOneRow"):
                say("ranges a pay plan and grade the archive never printed on one row")
        elif listing.get("payLevel"):
            say("ranges a pay system that has no levels beside a listing reporting level {!r}".format(listing.get("payLevel")))

    # The table half: the two bounds must be the figures the mirrored table
    # prints, as numbers AND as the printed digits the panel shows.
    minimum, maximum = pay.get("minimum"), pay.get("maximum")
    for name, value in (("minimum", minimum), ("maximum", maximum)):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            say("publishes {!r} as the {} of a pay range".format(value, name))
    numeric = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (minimum, maximum))
    if numeric and float(minimum) > float(maximum):
        say("publishes a minimum above its maximum; that is not a range")
    if kind == "general_schedule_grade":
        expected = GENERAL_SCHEDULE_RANGES.get(grade)
        if expected is None:
            say("ranges grade {!r}, which the General Schedule does not have".format(grade))
        elif numeric and (abs(float(minimum) - expected[0]) > 0.005 or abs(float(maximum) - expected[1]) > 0.005):
            say("publishes {:,.2f}-{:,.2f} for grade {}, which the table prints as {:,.2f}-{:,.2f}".format(
                float(minimum), float(maximum), grade, expected[0], expected[1]))
        if str(pay.get("table") or "") != GENERAL_SCHEDULE_TABLE:
            say("cites table {!r}, not {!r}".format(pay.get("table"), GENERAL_SCHEDULE_TABLE))
        if str(pay.get("effective") or "") != GENERAL_SCHEDULE_EFFECTIVE:
            say("dates the table {!r}, not {!r}".format(pay.get("effective"), GENERAL_SCHEDULE_EFFECTIVE))
        if str(pay.get("effectiveText") or "") != GENERAL_SCHEDULE_EFFECTIVE_TEXT:
            say("prints the effective heading as {!r}; the page prints {!r}".format(
                pay.get("effectiveText"), GENERAL_SCHEDULE_EFFECTIVE_TEXT))
        steps = pay.get("steps")
        if not isinstance(steps, list) or len(steps) != 10 or not all(
            isinstance(s, (int, float)) and not isinstance(s, bool) for s in steps
        ):
            say("does not carry the ten steps the table prints for the grade")
        elif numeric and (abs(float(steps[0]) - float(minimum)) > 0.005 or abs(float(steps[-1]) - float(maximum)) > 0.005):
            say("publishes bounds that are not its own step 1 and step 10")
        if str(pay.get("baseBeforeLocality") or "") != GENERAL_SCHEDULE_BASE_BEFORE_LOCALITY:
            # The panel prints this beside every GS range. A range without it
            # reads as what the post pays; with the locality adjustment it is
            # not, anywhere in the fifty states.
            say("publishes a General Schedule range without saying it is base pay before locality")
        footnotes = pay.get("footnotes")
        if not isinstance(footnotes, list) or any(str(f).strip() for f in footnotes):
            # The GS PDF prints no note beneath the table; a note attributed to
            # it is a fabricated quotation.
            say("quotes notes the General Schedule table does not carry")
        corroboration = pay.get("corroboration") if isinstance(pay.get("corroboration"), dict) else {}
        html_digest = fixture_digest(GRADE_PAY_FIXTURES[kind][1])
        if str(corroboration.get("documentSha256") or "").lower() != (html_digest or "-"):
            say("names an HTML corroboration digest that is not the committed page's")
        if not host_of(str(corroboration.get("url") or "")).endswith((".gov", ".mil")):
            say("corroborates the range from a document that is not on a .gov/.mil host")
    else:
        mirror = PAY_STRUCTURE_TABLES[kind]
        if str(pay.get("table") or "") != mirror["table"]:
            say("cites table {!r}, not {!r}".format(pay.get("table"), mirror["table"]))
        if str(pay.get("effective") or "") != GENERAL_SCHEDULE_EFFECTIVE:
            say("dates the table {!r}, not {!r}".format(pay.get("effective"), GENERAL_SCHEDULE_EFFECTIVE))
        if str(pay.get("effectiveText") or "") != GENERAL_SCHEDULE_EFFECTIVE_TEXT:
            say("prints the effective heading as {!r}; the page prints {!r}".format(
                pay.get("effectiveText"), GENERAL_SCHEDULE_EFFECTIVE_TEXT))
        rows = pay.get("rows")
        if not isinstance(rows, list) or len(rows) != len(mirror["rows"]):
            say("does not carry the two structure rows the table prints")
        else:
            for row, (m_label, m_min, m_max) in zip(rows, mirror["rows"]):
                if not isinstance(row, dict) or str(row.get("label") or "") != m_label:
                    say("prints a structure row labelled {!r}; the table prints {!r}".format(
                        (row or {}).get("label") if isinstance(row, dict) else row, m_label))
                    continue
                for name, expected_value in (("minimum", m_min), ("maximum", m_max)):
                    value = row.get(name)
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or abs(float(value) - expected_value) > 0.005:
                        say("publishes {!r} as the {} for {!r}, which the table prints as {:,.2f}".format(
                            value, name, m_label, expected_value))
        expected_min = mirror["rows"][0][1]
        expected_max = max(r[2] for r in mirror["rows"])
        if numeric and (abs(float(minimum) - expected_min) > 0.005 or abs(float(maximum) - expected_max) > 0.005):
            say("publishes {:,.2f}-{:,.2f} as the pay system's bounds, which the table prints as {:,.2f}-{:,.2f}".format(
                float(minimum), float(maximum), expected_min, expected_max))
        footnotes = pay.get("footnotes")
        if not isinstance(footnotes, list) or not any(str(f).strip() for f in footnotes):
            say("carries a table range without the notes the table prints beside it")
        elif tuple(str(f).strip() for f in footnotes) != EXECUTIVE_SCHEDULE_FOOTNOTES:
            say("quotes notes the table does not carry")
        if pay.get("baseBeforeLocality"):
            say("calls a {} range General Schedule base pay".format(kind))

    # The printed digits the panel shows must be the mirrored figures too.
    if numeric:
        for name, value in (("minimum", minimum), ("maximum", maximum)):
            printed = "{:,.0f}".format(float(value))
            if str(pay.get(name + "Printed") or "") != printed:
                say("prints the {} as {!r}; the table prints {!r}".format(name, pay.get(name + "Printed"), printed))

    # Which document, and that it is the committed one, byte for byte.
    cited = GRADE_PAY_FIXTURES[kind][0]
    if str(pay.get("documentSha256") or "").lower() != (fixture_digest(cited) or "-"):
        say("names a document digest that is not the committed {}'s".format(cited.name))
    if str(pay.get("unitsEvidenceKind") or "") != GRADE_PAY_UNITS_KIND[kind]:
        say("rests its scale on {!r}; a {} range rests on {!r}".format(
            pay.get("unitsEvidenceKind"), kind, GRADE_PAY_UNITS_KIND[kind]))
    if str(pay.get("scopeMatch") or "") != "proxy" or str(pay.get("financialEvidenceStatus") or "") != "partial":
        say("claims more than a proxy graded partial; a grade or a pay system names no post")
    checked = str(pay.get("checkedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a table range without a past retrieval date ({!r})".format(checked))
    if not host_of(str(pay.get("url") or "")).endswith((".gov", ".mil")):
        say("claims a table range with no .gov/.mil document behind it")
    source = pay.get("listingSource") if isinstance(pay.get("listingSource"), dict) else {}
    if not str(source.get("edition") or "").strip():
        say("does not say which edition of the archive reported the pay plan")
    if not host_of(str(source.get("url") or "")).endswith((".gov", ".mil")):
        say("does not say which document reported the pay plan")

    # It is not a cost, and it is not evidence that the post exists.
    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official"):
        say("carries a table range and a measured cost status {!r}".format(node.get("cost_status")))
    if str(node.get("costVerificationStatus") or "") == "verified":
        say("carries a table range and a verified cost")
    if str(pay.get("url") or "") in [str(u) for u in (node.get("sourceUrls") or [])]:
        say("cites the salary table as a source of the post's existence")
    return out


def plum_current_export(path=None):
    """The current PLUM export re-read by the gate: its digest, its fetch
    record and an index (Agency, Organization, Position Title) -> live rows,
    each row exactly PLUM_CURRENT_COLUMNS and nothing else. Historical rows
    are counted per key and never read. Returns None when the fixture, its
    meta or its digest is missing or wrong, and every current-PLUM block is
    then refused rather than passed unchecked."""
    fixture = Path(path) if path else PLUM_CURRENT_FIXTURE
    key = str(fixture)
    if key in _PLUM_CURRENT_CACHE:
        return _PLUM_CURRENT_CACHE[key]
    out = None
    try:
        raw = fixture.read_bytes()
        meta = json.loads(fixture.with_name(fixture.name + ".meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _PLUM_CURRENT_CACHE[key] = out
        return out
    import csv as _csv
    import hashlib as _hashlib
    import io as _io

    digest = _hashlib.sha256(raw).hexdigest()
    if digest != str(meta.get("sha256") or "").lower():
        _PLUM_CURRENT_CACHE[key] = out
        return out
    reader = _csv.reader(_io.StringIO(raw.decode("utf-8-sig", errors="replace"), newline=""))
    header = [h.strip() for h in next(reader, [])]
    if any(column not in header for column in PLUM_CURRENT_COLUMNS):
        _PLUM_CURRENT_CACHE[key] = out
        return out
    positions = {column: header.index(column) for column in PLUM_CURRENT_COLUMNS}
    width = max(positions.values()) + 1
    index = {}
    for cells in reader:
        if len(cells) < width:
            continue
        row = {column: cells[i].strip() for column, i in positions.items()}
        entry = index.setdefault((row["Agency"], row["Organization"], row["Position Title"]), {"live": [], "historical": 0})
        if row["Position Status"] in PLUM_CURRENT_LIVE_STATUSES:
            entry["live"].append(row)
        else:
            entry["historical"] += 1
    out = {
        "sha256": digest,
        "url": str(meta.get("final_url") or meta.get("url") or ""),
        "fetched_at": str(meta.get("fetched_at") or ""),
        "index": index,
    }
    _PLUM_CURRENT_CACHE[key] = out
    return out


def plum_org_keys(value):
    """positions.organisation_name_keys mirrored stdlib-only: the canonical
    key and the 'department of (the) X' tolerance, the export's HTML entities
    resolved first. tests/test_plum_current.py pins the two together."""
    import html as _html

    key = canonical_key(_html.unescape(str(value or "")))
    if not key:
        return set()
    keys = {key}
    if key.startswith("department of the "):
        keys.add("department of " + key[len("department of the "):])
    elif key.startswith("department of "):
        keys.add("department of the " + key[len("department of "):])
    return keys


def _strip_plum_qualifier(text, qualifier_keys):
    if "," not in text:
        return text
    for index, char in enumerate(text):
        if char != ",":
            continue
        head, tail = text[:index].strip(), text[index + 1:].strip()
        if head and tail and canonical_key(tail) in qualifier_keys:
            return head
    return text


def plum_export_title_keys(title, organization):
    """positions.archive_title_keys mirrored: the title's own key and, when
    the tail after a comma is the organisation the row is filed under, the
    key of what is left -- and, since 2026-10-05, the title with a White
    House commissioning rank folded off the front (plum_current.export_title_keys
    through whitehouse_pay.title_core), a leading prefix only, never a
    containment, and only when at least two tokens remain."""
    import html as _html

    text = _html.unescape(str(title or "")).strip()
    keys = []
    for candidate in (text, _strip_plum_qualifier(text, plum_org_keys(organization))):
        key = canonical_key(candidate)
        if key and key not in keys:
            keys.append(key)
    folded = plum_rank_folded_key(text)
    if folded and folded not in keys:
        keys.append(folded)
    return keys


def plum_rank_folded_key(title):
    """whitehouse_pay.title_core mirrored stdlib-only: upper-case, '&' spelled
    out, punctuation dropped; the first matching rank prefix removed; at least
    two tokens must remain; then the gate's own canonical key of the result.
    Returns the plain key when no rank leads the title."""
    import re as _re

    upper = str(title or "").upper().replace("&", " AND ")
    folded = " ".join(_re.sub(r"[^A-Z0-9 ]+", " ", upper).split())
    low = folded.casefold()
    for prefix in PLUM_RANK_PREFIXES:
        if low.startswith(prefix):
            rest = low[len(prefix):].strip()
            if len(rest.split()) >= 2:
                return canonical_key(rest)
            break
    return canonical_key(folded)


def plum_office_named_for_key(organization):
    """plum_current.office_named_for_key mirrored: the post a sub-organisation
    is named for, its leading 'Office of (the)' removed."""
    import html as _html
    import re as _re

    return _re.sub(r"^(?:immediate )?office of (?:the )?", "", canonical_key(_html.unescape(str(organization or "")))).strip()


def _plum_unescape(text):
    import html as _html

    return _html.unescape(str(text or ""))


def _plum_fold_office_of(key):
    import re as _re

    return _re.sub(r"^(?:immediate )?office of (?:the )?", "", key).strip()


def plum_title_named_organisation(title):
    """plum_current.title_named_organisation mirrored: (the office half's key,
    the folded keys of the organisation named after the LAST comma), or None
    when there is no comma, the office half is empty or the organisation half
    is under two tokens."""
    import html as _html

    text = _html.unescape(str(title or "")).strip()
    if "," not in text:
        return None
    office, tail = text.rsplit(",", 1)
    office_key = canonical_key(office)
    if not office_key or len(canonical_key(tail).split()) < 2:
        return None
    keys = {_plum_fold_office_of(k) for k in plum_org_keys(tail)} - {""}
    return (office_key, keys) if keys else None


def plum_org_fold_keys(name):
    """plum_current.organisation_fold_keys mirrored: positions.parent_qualifier_keys
    (the name with the department tolerance, and each parenthetical acronym)
    with a leading 'Office of (the)' folded off each."""
    import html as _html

    text = _html.unescape(str(name or ""))
    keys = set(plum_org_keys(text))
    for inner in re.findall(r"\(([^)]*)\)", text):
        key = canonical_key(inner)
        if key:
            keys.add(key)
    return {_plum_fold_office_of(k) for k in keys} - {""}


def plum_title_names_this_organisation(title, organisation_name):
    """plum_current.title_names_this_organisation mirrored."""
    parsed = plum_title_named_organisation(title)
    if parsed is None:
        return None
    office_key, keys = parsed
    return office_key if keys & plum_org_fold_keys(organisation_name) else None


def plum_title_names_the_office_it_is_filed_under(title, organization):
    """plum_current.title_names_the_office_it_is_filed_under mirrored: the
    organisation half after the title's last comma, by canonical-key
    equality and two tokens or more, is the organisation the row is filed
    under. No fold."""
    import html as _html

    text = _html.unescape(str(title or "")).strip()
    if "," not in text:
        return False
    office, tail = text.rsplit(",", 1)
    tail_key = canonical_key(tail)
    return (bool(canonical_key(office)) and len(tail_key.split()) >= 2
            and tail_key == canonical_key(_html.unescape(str(organization or ""))))


def plum_agency_unit(agency):
    """The unit an agency string denotes: the whole string, or the half after
    ' - ' in the export's own '<parent> - <unit>' form."""
    import html as _html

    text = _html.unescape(str(agency or "")).strip()
    match = re.match(r"^(.+?)\s+-\s+(.+)$", text)
    return match.group(2).strip() if match else text


def plum_listing_parent_keys(listing):
    """The keys the tree parent must answer to: the organisation the export
    files the title under, or -- when that is the agency itself -- the agency
    as a whole and as its unit half."""
    org_keys = plum_org_keys(listing.get("organization"))
    agency_keys = plum_org_keys(listing.get("agency")) | plum_org_keys(plum_agency_unit(listing.get("agency")))
    if str(listing.get("scopeRule") or "") in (PLUM_CURRENT_SCOPE_OFFICE_NAMED_FOR_THE_POST,
                                               PLUM_CURRENT_SCOPE_TITLE_NAMES_THE_OFFICE_IT_IS_FILED_UNDER):
        # The export files the title under an office named for it that this
        # graph has no node for; the post sits under the agency here, and
        # that is the parent the listing must answer to. Whether the office
        # really is named for the title is checked by the caller.
        return agency_keys
    if not org_keys or org_keys & agency_keys:
        return agency_keys
    return org_keys


def plum_posts_answering_beneath(agency_id, title_key, pairs, tree_parents, name_by_id, _cache={}):
    """How many posts anywhere beneath `agency_id` answer to `title_key`,
    each post's name read against its own tree parent -- the uniqueness the
    beneath-the-agency rule requires, recomputed off the tree the gate walks."""
    cache_key = (id(pairs), agency_id)
    if cache_key not in _cache:
        answering = {}
        for node, _parent in pairs:
            node_id = str(node.get("id") or "")
            if not is_post(node):
                continue
            cursor = tree_parents.get(node_id)
            while cursor and cursor != agency_id:
                cursor = tree_parents.get(cursor)
            if cursor != agency_id:
                continue
            for key in position_title_keys(node.get("name"), name_by_id.get(tree_parents.get(node_id))):
                answering[key] = answering.get(key, 0) + 1
        _cache.clear()
        _cache[cache_key] = answering
    return _cache[cache_key].get(title_key, 0)


def current_listing_violations(node, listing, today, label, parent_name, parent_alias_keys=(), ancestors_above=(),
                               posts_answering_beneath=None):
    """Everything that must be true of a listing from OPM's current PLUM
    export: a post, dated by the fetch, citing the committed file byte for
    byte, a Filled or Vacant row -- never Historical -- carrying every value
    the block publishes, filed under the node's own tree parent, and a title
    the node's name still answers to."""
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(listing, dict):
        say("positionCurrentListing {!r} is not a record".format(listing))
        return out
    if not is_post(node):
        say("carries a current PLUM listing but is a {!r}, not a post".format(node.get("type")))
    if str(node.get("id") or "") in PLUM_CURRENT_CODE_CONTRADICTED:
        say("carries a current PLUM listing the U.S. Code's Executive Schedule contradicts (CURATION.md §19.20); "
            "it is published from neither document")
    if str(listing.get("source") or "") != PLUM_CURRENT_SOURCE or str(listing.get("method") or "") != PLUM_CURRENT_METHOD:
        say("names a source or method for its current PLUM listing that this pipeline does not produce")
    fetched = str(listing.get("exportFetchedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", fetched) or fetched[:10] > today:
        say("claims a current PLUM listing without a past fetch date ({!r})".format(fetched))
    if str(listing.get("checkedAt") or "") != fetched:
        say("dates its current PLUM listing {!r} but the export was fetched {!r}".format(listing.get("checkedAt"), fetched))
    url = str(listing.get("url") or "")
    if not host_of(url).endswith((".gov", ".mil")):
        say("claims a current PLUM listing with no .gov/.mil document behind it")
    export = plum_current_export()
    if export is None:
        say("claims a current PLUM listing but the committed export cannot be read or does not match its recorded digest")
        return out
    if str(listing.get("documentSha256") or "").lower() != export["sha256"]:
        say("names a document digest that is not the committed export's")
    if url != export["url"]:
        say("cites {!r}; the export was fetched from {!r}".format(url, export["url"]))
    if fetched != export["fetched_at"]:
        say("dates the export {!r}; its fetch record says {!r}".format(fetched, export["fetched_at"]))
    agency, organization, title = (str(listing.get(k) or "") for k in ("agency", "organization", "listedTitle"))
    rule = listing.get("scopeRule")
    title_names_parent = str(rule or "") == PLUM_CURRENT_SCOPE_TITLE_NAMES_ITS_ORGANISATION
    beneath_agency = str(rule or "") == PLUM_CURRENT_SCOPE_TITLE_NAMES_THE_OFFICE_BENEATH_THE_AGENCY
    title_names_office = beneath_agency or str(rule or "") == PLUM_CURRENT_SCOPE_TITLE_NAMES_THE_OFFICE_IT_IS_FILED_UNDER
    # The parent: the organisation the export files the title under must be
    # the node's parent in the tree the gate is walking. Checked before the
    # row is looked up, so a block filed under the wrong organisation is
    # named as such rather than only as a row the export does not carry.
    # Under the title-names-its-organisation rule it is the unit the TITLE
    # names that must be the parent, checked below instead.
    agency_keys = plum_org_keys(agency) | plum_org_keys(plum_agency_unit(agency))
    if beneath_agency:
        # The agency is an ancestor above the parent, never the parent itself
        # (that is the fourth pass's shape, which claims a placement).
        agency_ancestor = next((a for a in ancestors_above if (plum_org_keys(a[1]) | set(a[2])) & agency_keys), None)
        if (plum_org_keys(parent_name) | set(parent_alias_keys)) & agency_keys:
            say("claims the beneath-the-agency rule, but its parent in the tree is the agency {!r} itself".format(parent_name))
        elif agency_ancestor is None:
            say("is filed by the export under the agency {!r}, which is not among its ancestors in the tree".format(agency))
        elif posts_answering_beneath is not None:
            answering = posts_answering_beneath(agency_ancestor[0], canonical_key(_plum_unescape(title)))
            if answering != 1:
                say("claims {!r} beneath {!r}, but {} posts beneath that agency answer to the whole title".format(
                    title, agency_ancestor[1], answering))
        if str(node.get("placementMethod") or "") == PLUM_CURRENT_PLACEMENT_METHOD:
            say("claims a placement from a current PLUM listing the export files under {!r}, not under its parent in "
                "the tree".format(organization))
    elif not title_names_parent and not ((plum_org_keys(parent_name) | set(parent_alias_keys)) & plum_listing_parent_keys(listing)):
        say("is filed by the export under {!r}, but its parent in the tree is {!r}".format(organization or agency, parent_name))
    title_keys = set(plum_export_title_keys(title, organization))
    if rule is not None:
        if str(rule) not in PLUM_CURRENT_SCOPE_RULES:
            say("names a scoping rule {!r} this pipeline does not produce".format(rule))
        elif plum_org_keys(organization) & (plum_org_keys(agency) | plum_org_keys(plum_agency_unit(agency))):
            say("claims the {} rule for a row filed under the agency itself ({!r})".format(
                "title-names-its-organisation" if title_names_parent
                else "title-names-the-office-it-is-filed-under-beneath-the-agency" if beneath_agency
                else "title-names-the-office-it-is-filed-under" if title_names_office
                else "office-named-for-the-post", organization))
        elif title_names_office:
            if not plum_title_names_the_office_it_is_filed_under(title, organization):
                say("claims its title {!r} names the office it is filed under, but the export files it under {!r}".format(
                    title, organization))
            # The node must answer to the WHOLE title, never a stripped half.
            title_keys = {canonical_key(_plum_unescape(title))}
        elif title_names_parent:
            office_key = plum_title_names_this_organisation(title, parent_name)
            if office_key is None:
                say("claims its title {!r} names its own organisation, but the title does not name its parent in the "
                    "tree, {!r}".format(title, parent_name))
                title_keys = set()
            else:
                title_keys = {office_key}
            if str(node.get("placementMethod") or "") == PLUM_CURRENT_PLACEMENT_METHOD:
                say("claims a placement from a current PLUM listing the export files under {!r}, not under the unit "
                    "its title names".format(organization))
        elif plum_office_named_for_key(organization) != canonical_key(title):
            say("claims the export files {!r} under a unit named for it, but that unit is {!r}".format(title, organization))
    # The name: the title must still be one the node's name answers to.
    if not (position_title_keys(node.get("name"), parent_name) & title_keys):
        say("is listed as {!r}, which does not name it".format(title))
    # The row, by the block's own keys and nothing about who holds it.
    entry = export["index"].get((agency, organization, title))
    live = list((entry or {}).get("live") or [])
    if not live:
        say("lists {!r} under {!r} / {!r}, which the export carries no Filled or Vacant row for{}".format(
            title, agency, organization, " (Historical rows only)" if entry else ""))
        return out
    status = listing.get("positionStatus")
    statuses = {r["Position Status"] for r in live}
    if status is not None and (str(status) not in PLUM_CURRENT_LIVE_STATUSES or str(status) not in statuses):
        say("publishes position status {!r}; the export's live rows for this title read {!r}".format(status, sorted(statuses)))
    for claimed in (listing.get("positionStatusCounts") or {}):
        if str(claimed) not in PLUM_CURRENT_LIVE_STATUSES or str(claimed) not in statuses:
            say("counts a position status {!r} the export's live rows do not carry".format(claimed))
    plan = listing.get("payPlan")
    if plan is not None and str(plan) not in {r["Pay Plan"] for r in live}:
        say("publishes pay plan {!r}; no live row of this title carries it".format(plan))
    appointment = listing.get("appointmentType")
    if appointment is not None and str(appointment) not in {r["Appointment Type"] for r in live}:
        say("publishes appointment type {!r}; no live row of this title carries it".format(appointment))
    cells = {r["Level, Grade, or Pay"] for r in live}
    pay_level = listing.get("payLevel")
    if pay_level is not None and (not isinstance(pay_level, str) or "$" in pay_level or pay_level not in cells):
        say("publishes {!r} as a pay level; the export's cell(s) for this title read {!r}".format(pay_level, sorted(cells)))
    reported = listing.get("reportedPay")
    text = listing.get("reportedPayText")
    if reported is not None:
        if isinstance(reported, bool) or not isinstance(reported, (int, float)) or reported <= 0:
            say("publishes {!r} as a reported rate of pay".format(reported))
        elif str(text or "") not in cells:
            say("reports pay as {!r}, which no live row of this title prints".format(text))
        else:
            digits = re.sub(r"[^0-9]", "", str(text).split(".")[0])
            if not digits or abs(float(digits) - float(reported)) > 0.005:
                say("publishes {!r} as the rate but the row prints {!r}".format(reported, text))
        if pay_level is not None:
            say("publishes both a rate and a level for one listing")
    elif text is not None:
        # The one text a listing may carry with no figure is a printed zero:
        # the export's cell is quoted, and zero is never published as a rate.
        if not re.fullmatch(r"\$\s*0(?:,0+)*(?:\.0+)?", str(text)):
            say("carries reported-pay text {!r} with no figure".format(text))
        elif str(text) not in cells:
            say("quotes a zero rate {!r} that no live row of this title prints".format(text))
    return out


def current_pay_violations(node, pay, listing, today, label):
    """Everything that must be true of the rate the current PLUM export
    prints for the one row under a title: a post standing for one post, the
    very figure and text the node's current listing reports and a live row of
    the committed file prints, a proxy graded partial, never zero, never a
    cost, and dated by the fetch."""
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(pay, dict):
        say("positionCurrentPay {!r} is not a record".format(pay))
        return out
    if not is_post(node):
        say("carries a rate of basic pay from the current PLUM export but is a {!r}, not a post".format(node.get("type")))
    if node.get("representsPosts"):
        say("carries one listing's rate but stands for several posts")
    amount = pay.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount <= 0:
        say("publishes {!r} as a rate of basic pay; zero or a non-number is never a rate".format(amount))
        amount = None
    text = str(pay.get("rateText") or "")
    if not re.fullmatch(r"\$[0-9][0-9,]*(?:\.\d{2})?", text):
        say("prints the rate as {!r}, which is not a dollar figure the export prints".format(text))
    elif amount is not None and abs(float(re.sub(r"[^0-9]", "", text.split(".")[0])) - float(amount)) > 0.005:
        say("prints the rate as {!r} but publishes {!r}".format(text, amount))
    if not isinstance(listing, dict):
        say("claims a rate from the current PLUM export with no current listing beneath it")
    else:
        if listing.get("reportedPay") != amount or str(listing.get("reportedPayText") or "") != text:
            say("publishes a rate its current listing does not report ({!r} against {!r})".format(text, listing.get("reportedPayText")))
        for field in ("listedTitle", "agency", "organization"):
            if str(pay.get(field) or "") != str(listing.get(field) or ""):
                say("names {} {!r} while its listing names {!r}".format(field, pay.get(field), listing.get(field)))
        if str(pay.get("documentSha256") or "").lower() != str(listing.get("documentSha256") or "").lower():
            say("cites a different digest from its listing")
    if str(pay.get("scopeMatch") or "") != "proxy" or str(pay.get("financialEvidenceStatus") or "") != "partial":
        say("claims more than a proxy graded partial; a row of the export is one listing's figure")
    if str(pay.get("costBasis") or "") != "basic_pay":
        say("files the rate under {!r}, not basic_pay".format(pay.get("costBasis")))
    if str(pay.get("unitsEvidenceKind") or "") != PLUM_CURRENT_PAY_UNITS_KIND:
        say("rests its scale on {!r}; the export states it by printing the figure with its mark".format(pay.get("unitsEvidenceKind")))
    if text and text not in str(pay.get("quote") or ""):
        say("quotes a row that does not print the rate it publishes")
    export = plum_current_export()
    if export is None:
        say("claims a rate from the current PLUM export but the committed export cannot be read or does not match its recorded digest")
    else:
        if str(pay.get("documentSha256") or "").lower() != export["sha256"]:
            say("names a document digest that is not the committed export's")
        entry = export["index"].get(tuple(str(pay.get(k) or "") for k in ("agency", "organization", "listedTitle")))
        if not entry or text not in {r["Level, Grade, or Pay"] for r in entry["live"]}:
            say("publishes {!r}, which no Filled or Vacant row of this title prints".format(text))
    checked = str(pay.get("checkedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a current-export rate without a past retrieval date ({!r})".format(checked))
    if not host_of(str(pay.get("url") or "")).endswith((".gov", ".mil")):
        say("claims a current-export rate with no .gov/.mil document behind it")
    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official"):
        say("carries a rate of basic pay and a measured cost status {!r}".format(node.get("cost_status")))
    if str(node.get("costVerificationStatus") or "") == "verified":
        say("carries a rate of basic pay and a verified cost")
    return out


def reported_pay_violations(node, pay, today, label):
    """Everything that must be true of a reported-pay claim.

    A different shape from `statutory_pay_violations`, and deliberately not
    folded into it. A statutory rate attaches to the office and survives a
    change of holder; this is one listed person's pay on one date, so the
    checks are about the roster row: the figure the report prints for *this*
    node's title, a status and pay basis the report actually uses, a positive
    amount, and a title that still folds onto the node's current name.
    """
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(pay, dict):
        say("positionReportedPay {!r} is not a record".format(pay))
        return out

    type_text = str(node.get("type") or "").casefold()
    if not any(word in type_text for word in ("position", "role", "office holder")):
        say("carries a reported rate of basic pay but is a {!r}, not a post".format(node.get("type")))
    out.extend(holders_violations(node, pay, "positionReportedPay", label))

    source = str(pay.get("source") or "")
    if source != "whitehouse_staff_report":
        say("prices from source {!r}, which this pipeline does not produce".format(source))
        return out

    node_id = str(node.get("id") or "")
    if not node_id.startswith("exec-eop-who-"):
        say("prices from the White House Office roster but sits outside that office")

    roster = whitehouse_roster()
    if not roster:
        say("prices from a roster this gate could not read or whose digest did not match")
        return out
    reported_title = str(pay.get("reportedTitle") or "")
    entry = roster.get(whitehouse_canonical(reported_title))
    if entry is None:
        say("reports title {!r}, which the committed report does not print".format(reported_title))
        return out
    expected_amount, held_by, distinct_amounts, row_statuses, row_bases = entry
    expected_title = reported_title
    holders = pay.get("holders") if isinstance(pay.get("holders"), dict) else None
    # A title several people hold prices a node only when the report lists
    # every one of them at the SAME rate and the block says so: then "each of
    # the N is paid $X" is what the roster states. Differing rates decide
    # nothing, and a uniform claim must count exactly the people listed.
    if held_by != 1:
        if holders is None or holders.get("uniformRate") is not True:
            say("prices a title the report lists {} people under".format(held_by))
        else:
            if distinct_amounts != 1:
                say("claims every one of the {} people under this title is paid the same; the report prints {} different rates".format(held_by, distinct_amounts))
            if len(row_statuses) != 1 or len(row_bases) != 1:
                say("claims every one of the {} people under this title is on the same terms; the report prints {} status(es) and {} pay basis(es)".format(
                    held_by, len(row_statuses), len(row_bases)))
            if isinstance(holders.get("count"), bool) or not isinstance(holders.get("count"), int):
                say("claims {!r} holders, which is not a whole number".format(holders.get("count")))
            elif holders.get("count") != held_by:
                say("claims {!r} holders; the report lists {}".format(holders.get("count"), held_by))
    elif holders is not None and holders.get("uniformRate") is True:
        say("claims a uniform rate across several holders for a title the report lists once")
    # The method string is published, and it says whose figure this is: one
    # listed person's, or each of the N listed people's. It must match the
    # block's own `holders` claim, mirrored from whitehouse_pay.PAY_METHOD and
    # PAY_METHOD_UNIFORM.
    uniform_block = holders is not None and holders.get("uniformRate") is True
    wanted_method = WHITEHOUSE_PAY_METHOD_UNIFORM if uniform_block else WHITEHOUSE_PAY_METHOD
    if str(pay.get("method") or "") != wanted_method:
        say("publishes method {!r} on a block whose holders claim calls for {!r}".format(pay.get("method"), wanted_method))
    # The quote's own "listed N times" suffix is a claim too, and it survives
    # a `holders` block being stripped: N must be the number of people the
    # report lists under the printed title, and a title listed once carries
    # no such suffix at all.
    listed = re.search(r"\u2014 listed (\d+) times, each at ", str(pay.get("quote") or ""))
    if listed and (int(listed.group(1)) != held_by or held_by == 1):
        say("quotes the title as listed {} times; the report lists {} people under it".format(
            listed.group(1), held_by))
    if held_by != 1 and holders is not None and holders.get("uniformRate") is True and not listed:
        say("claims a uniform rate across {} holders without quoting the roster's count".format(held_by))
    # The fold is what licensed the match in the first place, so the gate
    # re-derives it rather than trusting that it was applied: a title that no
    # longer folds onto this node's name is evidence for a different post.
    # Either spelling: the curated nodes are named for the function alone
    # ("Chief of Staff") and the nodes expanded from this same report are
    # named as it prints them ("Assistant to the President and Chief of
    # Staff"). Equality first, then the fold.
    node_name = str(node.get("name") or "")
    accepted_names = {whitehouse_canonical(node_name)}
    stated = WHITEHOUSE_MULTIPLICITY_SUFFIX.search(node_name)
    if stated and holders is not None and holders.get("count") == int(stated.group(1)):
        # "<title> (×N)" is how the expanded subtree names a title N people
        # hold; the suffix is the graph's, and is set aside only when it
        # counts exactly what the block claims.
        accepted_names.add(whitehouse_canonical(WHITEHOUSE_MULTIPLICITY_SUFFIX.sub("", node_name)))
    if not accepted_names & {whitehouse_canonical(reported_title), whitehouse_title_core(reported_title)}:
        say("reports a title that does not name this node, with or without its rank prefix")

    amount = pay.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        say("publishes {!r} as a reported rate of basic pay".format(amount))
    elif float(amount) <= 0:
        # Ten rows of the report read $0.00. Zero is never published here.
        say("publishes {!r}, and a rate of zero is never published as pay".format(amount))
    elif abs(float(amount) - expected_amount) > 0.005:
        say("publishes {:,.2f}; the report prints {:,.2f} for {!r}".format(
            float(amount), expected_amount, expected_title))

    rate_text = str(pay.get("rateText") or "")
    if rate_text != "${:,.2f}".format(expected_amount):
        say("prints the rate as {!r}; the report prints {!r}".format(
            rate_text, "${:,.2f}".format(expected_amount)))
    quote = str(pay.get("quote") or "")
    if rate_text and rate_text not in quote:
        say("quotes text that does not contain the figure it prices")
    if expected_title and expected_title not in quote:
        say("quotes text that does not contain the title it prices")

    status = str(pay.get("reportedStatus") or "")
    if status not in WHITEHOUSE_REPORT_STATUSES:
        say("reports status {!r}, which the report does not use".format(status))
    elif status not in row_statuses:
        # The status is published, so it is checked against the rows for THIS
        # title and not only against the report's vocabulary: an EMPLOYEE
        # title relabelled DETAILEE passed every other check.
        say("reports status {!r}; the report prints {} for this title".format(status, sorted(row_statuses)))
    basis = str(pay.get("payBasis") or "")
    if basis != WHITEHOUSE_REPORT_PAY_BASIS:
        say("reports pay basis {!r}, not {!r}".format(basis, WHITEHOUSE_REPORT_PAY_BASIS))
    elif basis not in row_bases:
        say("reports pay basis {!r}; the report prints {} for this title".format(basis, sorted(row_bases)))

    if str(pay.get("asOf") or "") != WHITEHOUSE_REPORT_AS_OF_TEXT:
        say("dates the roster {!r}, not {!r}".format(pay.get("asOf"), WHITEHOUSE_REPORT_AS_OF_TEXT))
    checked = str(pay.get("checkedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a reported rate without a past retrieval date ({!r})".format(checked))
    if WHITEHOUSE_REPORT_AS_OF > today:
        say("cites a roster dated in the future")

    url = str(pay.get("url") or "")
    if url != WHITEHOUSE_REPORT_URL:
        say("cites {!r}, not the report this pipeline reads".format(url))
    if not host_of(url).endswith((".gov", ".mil")):
        say("claims a reported rate with no .gov/.mil document behind it")

    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official"):
        say("carries a reported rate and a measured cost status {!r}".format(node.get("cost_status")))
    if str(node.get("costVerificationStatus") or "") == "verified":
        say("carries a reported rate and claims a verified cost")
    method = str(pay.get("method") or "")
    if method and str(node.get("verificationMethod") or "") == method:
        say("verifies its own existence with a payroll roster")
    if method and str(node.get("placementMethod") or "") == method:
        say("places itself with a payroll roster")
    if url and url in [str(u) for u in (node.get("sourceUrls") or [])]:
        say("cites the payroll roster among the sources that it exists")
    # The report's NAME column must never reach the graph. The module drops it
    # at parse time; this is the artefact-side check that it stayed dropped.
    # The report prints names as "LAST, FIRST M." with the surname in capitals,
    # which is what this looks for — a looser "Word, Word" test matches the
    # report's own as-of text ("Wednesday, July 1, 2026") and fails every
    # honest record. The three fields that legitimately carry the report's
    # upper-case title text are exempt.
    for field, value in pay.items():
        if field in ("quote", "amountScope", "reportedTitle"):
            continue
        if isinstance(value, str) and re.search(r"\b[A-Z][A-Z.'\-]{1,}, +[A-Z][A-Z.'\-]*\b", value):
            say("carries {!r}, which looks like a person's name from the roster".format(field))
    return out


def reviewed_schedule_violations(node, pay, reviewed, today, label):
    """A reviewed row is a claim about WHICH office a node is, and it needs
    the second statute behind it: the sentence must be the row's, must be in
    the committed section's operative text now, the file must still be the
    bytes the fetch recorded, and the node must still carry the name the row
    was written against. A rename withdraws it, as it does everywhere else."""
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    node_name, title, level, section, citation, fixture, quote, basis, class_title = reviewed[:9]
    # A tenth element names an instrument the Code prints outside its sections
    # (a Reorganization Plan): the basis is read from that instrument alone.
    instrument_id = reviewed[9] if len(reviewed) > 9 else None
    if str(pay.get("method") or "") != US_CODE_REVIEWED_METHOD:
        say("prices a reviewed identification under method {!r}, not {!r}".format(
            pay.get("method"), US_CODE_REVIEWED_METHOD))
    # A bench priced from the Code's class title says so on the block, and
    # only such a row may: the mark is what keeps the block on a multi-post
    # node, so an unmirrored mark would price a bench from a singular title.
    if class_title:
        if pay.get("classTitle") is not True:
            say("is priced from the class title {!r} without saying so (classTitle)".format(title))
        if not title.startswith(US_CODE_CLASS_TITLE_PREFIX):
            say("claims a class-title identification from {!r}, which is not a class title".format(title))
        if not node.get("representsPosts"):
            say("is priced from a class title as a bench but stands for one post")
    elif "classTitle" in pay:
        say("carries a classTitle mark on a reviewed row that prices one office")
    identification = pay.get("identification")
    if not isinstance(identification, dict):
        say("carries a level a reviewed identification assigned it and no identification block")
        return out
    if canonical_key(node.get("name")) != canonical_key(node_name):
        say("is now called {!r}, not {!r}, the name its reviewed identification was written against".format(
            node.get("name"), node_name))
    if str(identification.get("nodeName") or "") != node_name:
        say("records its identification against {!r}, not {!r}".format(identification.get("nodeName"), node_name))
    if str(identification.get("basisCitation") or "") != citation:
        say("cites {!r} as the basis of its identification; the row's basis is {!r}".format(
            identification.get("basisCitation"), citation))
    if str(identification.get("basisQuote") or "") != quote:
        say("quotes a basis sentence that is not the one {} prints for this row".format(citation))
    if not str(identification.get("basis") or "").strip():
        say("carries a reviewed identification with no stated basis")
    elif str(identification.get("basis")) != basis:
        say("states a basis for its identification that is not the reviewed row's")
    path = US_CODE_BASIS_FIXTURE_DIR / fixture
    digest = fixture_digest(path)
    if digest is None:
        say("cites basis section {!r}, which is not committed".format(fixture))
    elif str(identification.get("basisSha256") or "").lower() != digest:
        say("names a basis digest that is not the committed section's")
    basis_url = str(identification.get("basisUrl") or "")
    if instrument_id is not None:
        problem = notes_quote_problem(instrument_id, quote)
        if problem is not None:
            say("rests on {}: {}".format(NOTES_INSTRUMENTS[instrument_id][3], problem))
        kind = NOTES_INSTRUMENTS[instrument_id][0]
        if str(identification.get("basisDocumentKind") or "") != kind:
            say("rests on a {} without recording the basis document's kind".format(kind.replace("_", " ")))
        notes_instrument_block_violations(identification.get("basisInstrument"), instrument_id,
                                          "its identification", say)
        read = notes_instrument_text(instrument_id)
        if isinstance(read, dict) and basis_url != read["url"]:
            say("does not link the page its instrument is printed on ({!r})".format(basis_url))
    else:
        if identification.get("basisDocumentKind") or identification.get("basisInstrument"):
            say("names an instrument as the basis of a row whose basis is a section of the Code")
        operative = uscode_operative_text(path)
        if not operative:
            say("cites a basis section whose operative text this gate cannot separate from its notes")
        elif quote not in operative:
            say("rests on a sentence {} does not print in its operative text (only in the publisher's notes, or not at all)".format(citation))
        if not us_code_url_names_section(basis_url, citation):
            say("does not link the section its identification rests on ({!r})".format(basis_url))
    checked = str(identification.get("basisCheckedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a reviewed identification without a past retrieval date ({!r})".format(checked))
    if pay.get("scopedOffice") or pay.get("scopedOrganisationId") or pay.get("scopedOrganisation"):
        say("claims a scope; a reviewed identification names the whole node and needs none")
    return out



def counted_class_member_name_reason(name, singular, department_words):
    """Mirror of `statutory_schedule.counted_class_member_name_reason`, stdlib
    only: the singular office first and whole, then a closed separator, and a
    name that says "of <department>" must name the class's own."""
    text = str(name or "")
    if US_CODE_STATED_MULTIPLICITY.search(text):
        return "names a bench, not one post"
    if "(" in text:
        return "carries a parenthetical qualifier"
    if not text.startswith(singular):
        return "does not begin with the class's singular office"
    rest = text[len(singular):]
    if not rest:
        return None
    separator = next((sep for sep in US_CODE_COUNTED_CLASS_SEPARATORS if rest.startswith(sep)), None)
    if separator is None:
        return "does not separate the office from its qualifier"
    if separator in (" of ", " of the "):
        after = rest[len(separator):]
        for word in department_words:
            if after == word or any(after.startswith(word + sep) for sep in US_CODE_COUNTED_CLASS_SEPARATORS):
                return None
        return "names a department that is not the class's own"
    return None


def counted_class_schedule_violations(node, pay, spec, today, label, tree_parents):
    """A member of a counted class: the Code places N offices at one level and
    names none, so everything that ties THIS node to the class is checked here
    -- the class is mirrored, the node id is a reviewed member, the name is the
    singular office, the node sits inside the class's organisation on the tree
    the gate is walking, no listing on it says otherwise, the class title with
    its count is what the section prints, and the composing statute, where
    there is one, still prints the sentence quoted. The count itself is
    checked across the whole graph after the walk."""
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    node_id = str(node.get("id") or "")
    counted = pay.get("countedClass")
    if not isinstance(counted, dict):
        say("prices under the counted-class method with no countedClass block")
        return out
    code_title = str(counted.get("codeTitle") or "")
    if spec is None:
        say("claims membership of counted class {!r}, which this pipeline has no table for".format(code_title))
        return out
    if str(pay.get("method") or "") != US_CODE_COUNTED_METHOD:
        say("prices a counted-class membership under method {!r}, not {!r}".format(pay.get("method"), US_CODE_COUNTED_METHOD))
    if node_id not in spec["members"]:
        say("is priced as a member of {!r}, a class the reviewed table does not list it in".format(code_title))
    if node.get("representsPosts"):
        say("is priced as one office of a counted class but stands for several posts")
    if "classTitle" in pay:
        say("carries a classTitle mark on a counted-class membership")
    if pay.get("scopedOffice") or pay.get("scopedOrganisationId") or pay.get("scopedOrganisation"):
        say("claims a scope; a counted-class membership names the whole node and needs none")
    why = counted_class_member_name_reason(node.get("name"), spec["singular"], tuple(spec["departmentWords"]))
    if why:
        say("is now called {!r}, which {} ({!r})".format(node.get("name"), why, spec["singular"]))
    # Placement, off the tree the gate is walking.
    seen = []
    current = tree_parents.get(node_id) if isinstance(tree_parents, dict) else None
    while current and current not in seen:
        seen.append(current)
        current = tree_parents.get(current)
    if spec["scopeId"] not in seen:
        say("sits outside {!r}, the organisation whose counted class it is priced from".format(spec["scopeId"]))
    if str(counted.get("scopeId") or "") != spec["scopeId"]:
        say("names {!r} as its class's organisation; the table says {!r}".format(counted.get("scopeId"), spec["scopeId"]))
    if str(counted.get("singular") or "") != spec["singular"]:
        say("names {!r} as its class's singular office; the table says {!r}".format(counted.get("singular"), spec["singular"]))
    # The class title, with its count, as the section prints it.
    section = spec["section"]
    printed = uscode_operative_text(US_CODE_BASIS_FIXTURE_DIR / "exec_schedule_{}.html".format(section))
    if not printed or code_title not in printed:
        say("is priced from {!r}, which §{} does not print in its operative text".format(code_title, section))
    found = re.search(r"\((\d+)\)", code_title)
    if not found:
        say("is priced from {!r}, which states no count".format(code_title))
    elif counted.get("statedPosts") != int(found.group(1)):
        say("says the Code counts {!r} offices; the title states {}".format(counted.get("statedPosts"), found.group(1)))
    members = counted.get("membersInGraph")
    if isinstance(members, bool) or not isinstance(members, int) or members < 1 or (found and members > int(found.group(1))):
        say("says this graph names {!r} members of the class; the Code counts {}".format(members, found.group(1) if found else "?"))
    # A listing on the node that says another pay plan or level wins.
    for field, level_key in (("positionListing", "payLevel"), ("positionCurrentListing", "level")):
        listing = node.get(field)
        if isinstance(listing, dict):
            plan = str(listing.get("payPlan") or "").strip().upper()
            listed = str(listing.get(level_key) or "").strip().upper()
            if plan and plan != "EX":
                say("is priced as one of {!r} while its {} reports pay plan {}".format(code_title, field, plan))
            if listed and listed != US_CODE_SECTIONS_LEVELS.get(section):
                say("is priced as one of {!r} while its {} reports Level {}".format(code_title, field, listed))
    # The composing statute, where the table has one; none where it has none.
    identification = pay.get("identification")
    if not isinstance(identification, dict):
        say("carries a counted-class membership with no identification block")
        return out
    if str(identification.get("basis") or "") != spec["basis"]:
        say("states a basis for its class membership that is not the reviewed table's")
    named_as = spec["members"].get(node_id)
    if (counted.get("namedAs") or None) != named_as:
        say("quotes {!r} as the sentence naming this office; the table records {!r}".format(counted.get("namedAs"), named_as))
    composition = spec["composition"]
    if composition is None:
        if identification.get("basisUrl") or identification.get("basisCitation") or identification.get("basisQuote"):
            say("cites a composing statute for a class the table records none for")
        return out
    citation, fixture, quote = composition
    if str(identification.get("basisCitation") or "") != citation:
        say("cites {!r} as composing its class; the table says {!r}".format(identification.get("basisCitation"), citation))
    if str(identification.get("basisQuote") or "") != quote:
        say("quotes a composing sentence that is not the one {} prints for this class".format(citation))
    path = US_CODE_BASIS_FIXTURE_DIR / fixture
    digest = fixture_digest(path)
    if digest is None:
        say("cites composing section {!r}, which is not committed".format(fixture))
    elif str(identification.get("basisSha256") or "").lower() != digest:
        say("names a composing-section digest that is not the committed section's")
    operative = uscode_operative_text(path)
    if not operative:
        say("cites a composing section whose operative text this gate cannot separate from its notes")
    else:
        if quote not in operative:
            say("rests on a composing sentence {} does not print in its operative text".format(citation))
        if named_as and named_as not in operative:
            say("rests on a naming sentence {} does not print in its operative text".format(citation))
    basis_url = str(identification.get("basisUrl") or "")
    # Either host the Code is read from (since 2026-10-07, when the first
    # class composed by a section read from govinfo landed: 19 U.S.C. 2171),
    # the same test the reviewed-row checker has applied since 2026-10-05.
    if not us_code_url_names_section(basis_url, citation):
        say("does not link the section its class membership rests on ({!r})".format(basis_url))
    checked = str(identification.get("basisCheckedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a counted-class membership without a past retrieval date ({!r})".format(checked))
    return out

def schedule_pay_violations(node, pay, today, label, tree_parent=None, tree_parents=None):
    """A rate whose LEVEL is current law and whose FIGURE is OPM's table.

    A different claim from `positionPayRate`, which reads the level off the
    previous administration's PLUM archive, so a different field and a
    different checker. The two overlap in what they must not do -- neither is
    a cost, neither is evidence the post exists -- and differ in what backs
    the level: an archive edition there, a section of the United States Code
    here, which is why this one requires no `positionListing` and that one
    cannot be published without it.
    """
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(pay, dict):
        say("positionSchedulePay {!r} is not a record".format(pay))
        return out

    node_id = str(node.get("id") or "")
    type_text = str(node.get("type") or "").casefold()
    if not any(word in type_text for word in ("position", "role", "office holder")):
        say("carries a statutory rate of basic pay but is a {!r}, not a post".format(node.get("type")))
    out.extend(holders_violations(node, pay, "positionSchedulePay", label))

    # Which post the Code actually names. Without this the figure is right and
    # the office is anybody's.
    expected = US_CODE_EXECUTIVE_SCHEDULE.get(node_id)
    reviewed = US_CODE_REVIEWED_IDENTIFICATIONS.get(node_id) or US_CODE_REVIEWED_INSTRUMENT_IDENTIFICATIONS.get(node_id)
    counted_spec = None
    if isinstance(pay.get("countedClass"), dict) or str(pay.get("method") or "") == US_CODE_COUNTED_METHOD:
        # The fourth route: one office of a counted class. Its own checker
        # says whether the node is still a member; the rate half below is the
        # same table and the same rules as every other schedule record.
        counted_spec = US_CODE_COUNTED_CLASSES.get(str((pay.get("countedClass") or {}).get("codeTitle") or ""))
        out.extend(counted_class_schedule_violations(node, pay, counted_spec, today, label, tree_parents or {}))
        if counted_spec is None:
            return out
        expected = (str(pay["countedClass"].get("codeTitle") or ""), US_CODE_SECTIONS_LEVELS[counted_spec["section"]],
                    counted_spec["section"], None)
    elif reviewed is not None:
        # The third route: the row says which office the node is, and the
        # checker says whether the second statute still backs that.
        out.extend(reviewed_schedule_violations(node, pay, reviewed, today, label))
        expected = (reviewed[1], reviewed[2], reviewed[3], None)
    elif isinstance(pay.get("identification"), dict) or str(pay.get("method") or "") == US_CODE_REVIEWED_METHOD:
        say("claims a reviewed identification this pipeline has no row for")
    if reviewed is None and counted_spec is None and "classTitle" in pay:
        say("carries a classTitle mark outside a reviewed identification")
    if expected is None:
        say("carries a rate from the Executive Schedule; the Code names no such post for this node")
        return out
    title, level, section, scoped_org = expected
    if reviewed is None and counted_spec is None:
        # Each route publishes its own method string, and the panel prints a
        # different sentence for each; a scoped record wearing the whole-name
        # method would claim the Code names the node outright.
        wanted = US_CODE_SCHEDULE_SCOPED_METHOD if scoped_org is not None else US_CODE_SCHEDULE_METHOD
        if str(pay.get("method") or "") != wanted:
            say("prices under method {!r}, not {!r}".format(pay.get("method"), wanted))
    if str(pay.get("statutoryTitle") or "") != title:
        say("quotes the Code as naming {!r}; §{} prints {!r}".format(pay.get("statutoryTitle"), section, title))
    # The node must still BE the office the statute named. A rename in the
    # curated file cannot inherit a level looked up for a different post --
    # the same rename guard every evidence module here applies. Two routes,
    # two guards: a whole-name match must still equal the statutory title; a
    # scoped one must still carry the office half AND still sit under the body
    # the statute named, because that placement is half of what identified it.
    if scoped_org is None:
        # A reviewed row's rename guard is the row's own node name, checked
        # above; its whole name is by construction NOT the statutory title.
        if reviewed is None and counted_spec is None and canonical_key(node.get("name")) != canonical_key(title):
            say("is now called {!r}, which is not the statutory title {!r} its rate was looked up from".format(
                node.get("name"), title))
        if pay.get("scopedOffice") or pay.get("scopedOrganisationId"):
            say("claims a scope the Code did not need: its whole name is the statutory title")
    else:
        office = str(pay.get("scopedOffice") or "")
        if not office or canonical_key(node.get("name")) != canonical_key(office):
            say("is now called {!r}, which is not the office {!r} the Code names inside {!r}".format(
                node.get("name"), office, title))
        if str(pay.get("scopedOrganisationId") or "") != scoped_org:
            say("was priced as this office inside {!r}; it now claims {!r}".format(
                scoped_org, pay.get("scopedOrganisationId")))
        # Read off the tree the gate is walking, not off `parentId`: that
        # field is stamped on the exported node list only, so a check against
        # it would pass vacuously for most of the graph.
        parent_id = str(tree_parent or node.get("parentId") or "")
        if parent_id != scoped_org:
            say("sits under {!r}, not {!r}, which is half of what identified it".format(
                parent_id or "nothing", scoped_org))
        if canonical_key(office) not in canonical_key(title):
            say("names office {!r}, which is not part of the statutory title {!r}".format(office, title))
    if str(pay.get("payLevel") or "") != level:
        say("prices level {!r}; §{} places this post at level {!r}".format(pay.get("payLevel"), section, level))
    citation = str(pay.get("citation") or "")
    if citation != "5 U.S.C. \u00a7{}".format(section):
        say("cites {!r}; the section that names this post is §{}".format(citation, section))
    statute_url = str(pay.get("statuteUrl") or "")
    if host_of(statute_url) != US_CODE_HOST or "section{}".format(section) not in statute_url:
        say("does not link the section of the Code that names it ({!r})".format(statute_url))
    statute_checked = str(pay.get("statuteCheckedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", statute_checked) or statute_checked[:10] > today:
        say("claims a statutory level without a past retrieval date ({!r})".format(statute_checked))

    # The rate half: the same table, the same mirror, the same rules as
    # table_pay_violations, because it is literally the same document.
    amount = pay.get("amount")
    rate = EXECUTIVE_SCHEDULE_RATES.get(level)
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        say("publishes {!r} as a statutory rate of basic pay".format(amount))
    elif rate is not None and abs(float(amount) - rate) > 0.005:
        say("publishes {:,.2f} for level {}, which the table pays {:,.2f}".format(float(amount), level, rate))
    if rate is not None:
        printed = "${:,.0f}".format(rate)
        if str(pay.get("rateText") or "") != printed:
            say("prints the rate as {!r}; the table prints {!r}".format(pay.get("rateText"), printed))
        scope = str(pay.get("amountScope") or "")
        if scope.casefold() != "level {}".format(level).casefold():
            say("prints the rate as being for {!r} while pricing level {!r}".format(scope, level))
    if str(pay.get("table") or "") != EXECUTIVE_SCHEDULE_TABLE:
        say("cites table {!r}, not {!r}".format(pay.get("table"), EXECUTIVE_SCHEDULE_TABLE))
    if str(pay.get("effective") or "") != EXECUTIVE_SCHEDULE_EFFECTIVE:
        say("dates the table {!r}, not {!r}".format(pay.get("effective"), EXECUTIVE_SCHEDULE_EFFECTIVE))
    if str(pay.get("effectiveText") or "") != EXECUTIVE_SCHEDULE_EFFECTIVE_TEXT:
        say("prints the effective heading as {!r}; the page prints {!r}".format(
            pay.get("effectiveText"), EXECUTIVE_SCHEDULE_EFFECTIVE_TEXT))
    checked = str(pay.get("checkedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a table rate without a past retrieval date ({!r})".format(checked))
    if not host_of(str(pay.get("url") or "")).endswith((".gov", ".mil")):
        say("claims a table rate with no .gov/.mil document behind it")
    footnotes = pay.get("footnotes")
    if not isinstance(footnotes, list) or not any(str(f).strip() for f in footnotes):
        say("carries a statutory rate without the notes the table prints beside it")
    elif tuple(str(f).strip() for f in footnotes) != EXECUTIVE_SCHEDULE_FOOTNOTES:
        say("quotes notes the table does not carry")

    # It is not a cost, and it is not evidence that the post exists. The same
    # two refusals table_pay_violations makes, and for the same reason: the
    # 2026-09-11 failure in which a five-row table carried 29 positions to
    # `verified` went through exactly these fields.
    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official"):
        say("carries a statutory rate and a measured cost status {!r}".format(node.get("cost_status")))
    if str(node.get("costVerificationStatus") or "") == "verified":
        say("carries a statutory rate and claims a verified cost")
    basis = str(node.get("cost_basis") or "")
    if basis and basis not in KNOWN_COST_BASES:
        say("carries a statutory rate and an unknown cost basis {!r}".format(basis))
    method = str(pay.get("method") or "")
    if method and str(node.get("verificationMethod") or "") == method:
        say("verifies its own existence with a statute that prices a rank")
    if method and str(node.get("placementMethod") or "") == method:
        say("places itself with a statute that prices a rank")
    if str(pay.get("scopeMatch") or "") != "proxy":
        say("claims scope {!r}; the table names a rank, not this post".format(pay.get("scopeMatch")))
    if str(pay.get("financialEvidenceStatus") or "") != "partial":
        say("grades itself {!r}; a rank priced for a post is partial".format(pay.get("financialEvidenceStatus")))
    if str(pay.get("costBasis") or "") != "basic_pay":
        say("files its figure as {!r} rather than basic_pay".format(pay.get("costBasis")))
    return out


#: The VA's Title 38 PAY TABLE 3, mirrored stdlib-only and pinned equal to
#: what the committed PDF prints by tests/test_va_title38_pay.py. Keyed by the
#: coverage title the table itself carries, because that is what a record
#: claims to have matched.
VA_TITLE38_TABLES = {
    "3": "PAY TABLE 3- CHIEF OF STAFF AND NETWORK CHIEF MEDICAL OFFICERS",
    "4": "PAY TABLE 4 \u0096 EXECUTIVE ASSIGNMENTS",
}
VA_TITLE38_EFFECTIVE = "2026-01-11"
VA_TITLE38_EFFECTIVE_TEXT = "Effective January 11, 2026"
VA_TITLE38_URL = "https://www.va.gov/OHRM/Pay/2026/PDOP/PayTables.pdf"
#: coverage title -> (table, tier, minimum, maximum), for the titles this
#: pipeline prices. Every one is a WHOLE printed item of that tier's coverage
#: list, which tests/test_va_title38_pay.py checks against the committed PDF.
VA_TITLE38_TIERS = {
    "Network Chief Medical Officer": ("3", 1, 220_000.0, 400_000.0),
    "Chief of Staff": ("3", 2, 200_000.0, 400_000.0),
    "Deputy Chief Medical Officer, Deputy Chief of Staff": ("3", 3, 180_000.0, 375_000.0),
    "Network Directors": ("4", 1, 145_000.0, 310_000.0),
    "Medical Center Directors": ("4", 1, 145_000.0, 310_000.0),
}
#: Which curated name may claim which coverage title, and under what parent.
#: A rule rather than a 36-row literal, because both families are
#: one-per-facility and a literal would have to be regenerated whenever the
#: VA opens or closes a medical centre -- but it is still keyed on the node's
#: own name and its own parent, so a record moved to another node is caught.
VA_TITLE38_WHOLE_NAME = {
    "VAMC Chief of Staff (Medical)": ("Chief of Staff", "VA Medical Centers"),
    "VAMC Director": ("Medical Center Directors", "VA Medical Centers"),
}
VA_TITLE38_SCOPED_OFFICE = {
    "Chief Medical Officer": ("Network Chief Medical Officer", "VISN"),
    "Network Director": ("Network Directors", "VISN"),
}
#: The document prints none of these anywhere, and a research pass claimed it
#: printed the first two. A record claiming a band for one of them is the
#: failure this check exists for.
VA_TITLE38_NEVER_PRICED = (
    "VAMC Associate Director (Administrative)",
    "Associate Director for Patient Care Services (CNO)",
)


#: The U.S. Attorneys' Administratively Determined pay plan chart, mirrored
#: stdlib-only and pinned equal to `doj_ad_pay` by tests/test_doj_ad_pay.py.
#: The gate also re-reads both committed pages with its own reader, so a
#: mirror that drifted from the bytes fails here and not only in a test.
DOJ_AD_FIXTURE_DIR = PROJECT_ROOT / "tests" / "fixtures" / "doj"
DOJ_AD_CHART_FIXTURE = DOJ_AD_FIXTURE_DIR / "usao_ad_pay_plan_charts.html"
DOJ_AD_PLAN_FIXTURE = DOJ_AD_FIXTURE_DIR / "usao_salary_information.html"
DOJ_AD_SOURCE = "doj_usao_ad_pay_plan"
DOJ_AD_KIND = "administratively_determined_grade_band"
DOJ_AD_CHART_URL = (
    "https://www.justice.gov/usao/career-center/salary-information/administratively-determined-pay-plan-charts"
)
DOJ_AD_PLAN_URL = "https://www.justice.gov/usao/career-center/salary-information"
DOJ_AD_TABLE_HEADING = "Assistant United States Attorneys (AUSA)"
DOJ_AD_EXCLUDED_TABLE = "Executive, Managerial, Supervisory, Special Assistant or Senior Litigation Counsel AUSAs"
DOJ_AD_EFFECTIVE = "2025-01-12"
DOJ_AD_EFFECTIVE_TEXT = "These tables are for 2025 and are effective as of January 12, 2025."
DOJ_AD_LOCALITY_TEXT = "The tables below do not include locality based comparability adjustments (locality pay)."
#: grade -> (minimum, maximum), as the AUSA table prints them.
DOJ_AD_GRADES = {
    "AD-21": (63_163.0, 107_376.0),
    "AD-23": (67_863.0, 115_369.0),
    "AD-25": (72_918.0, 123_959.0),
    "AD-26": (78_346.0, 133_189.0),
    "AD-27": (84_181.0, 143_107.0),
    "AD-28": (90_449.0, 153_761.0),
    "AD-29": (97_181.0, 165_209.0),
}
DOJ_AD_GRADE_LOW = "AD-21"
DOJ_AD_GRADE_HIGH = "AD-29"
DOJ_AD_PLAN_QUOTE = (
    "The Administratively Determined (AD) Pay Plan is a component-specific compensation system for Assistant "
    "United States Attorneys, Supervisory Assistant United States Attorneys, Senior Litigation Counsel, Special "
    "Assistant United States Attorneys and United States Attorneys established under authority of 28 United "
    "States Code 548, Salaries, and approved by the Attorney General."
)
DOJ_AD_TEMPORARY_PROMOTION_QUOTE = (
    "Promotions to supervisory and Senior Litigation Counsel positions are made on a temporary basis."
)
#: node id -> (name the row was written against, the parent id the tree must give it).
DOJ_AD_ROWS = {
    "exec-dept-doj-usao-assistant-u-s-attorney-civil-multiple": (
        "Assistant U.S. Attorney — Civil (×multiple)", "exec-dept-doj-usao",
    ),
    "exec-dept-doj-usao-assistant-u-s-attorney-criminal-multiple": (
        "Assistant U.S. Attorney — Criminal (×multiple)", "exec-dept-doj-usao",
    ),
}
_DOJ_AD_PAGES = {}


def _doj_ad_page(path):
    """The committed page's raw text, folded text and digests, or None when
    it is missing. Read once per run."""
    key = str(path)
    if key not in _DOJ_AD_PAGES:
        import hashlib as _hashlib
        import html as _html
        try:
            raw = Path(path).read_bytes()
            meta = json.loads(Path(str(path) + ".meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _DOJ_AD_PAGES[key] = None
            return None
        text = raw.decode("utf-8", errors="replace")
        stripped = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S)
        _DOJ_AD_PAGES[key] = {
            "raw": text,
            "text": " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", stripped)).split()),
            "sha256": _hashlib.sha256(raw).hexdigest(),
            "recorded": str(meta.get("sha256") or "").lower(),
            "url": str(meta.get("url") or ""),
        }
    return _DOJ_AD_PAGES[key]


def doj_ad_chart_grades(path=DOJ_AD_CHART_FIXTURE):
    """The AUSA table's grade -> (minimum, maximum), read off the committed
    chart with this file's own reader: the rows of the first table after the
    heading, each cell's text, and nothing from the module it checks."""
    import html as _html
    page = _doj_ad_page(path)
    if page is None:
        return {}
    raw = page["raw"]
    at = raw.find(">{}</h2>".format(DOJ_AD_TABLE_HEADING))
    if at < 0:
        return {}
    start = raw.find("<table", at)
    end = raw.find("</table>", start)
    if start < 0 or end < 0:
        return {}
    grades = {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", raw[start:end], re.S):
        cells = [" ".join(_html.unescape(re.sub(r"<[^>]+>", " ", c)).split())
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]
        if len(cells) == 7 and re.fullmatch(r"AD-\d{2}", cells[0]):
            try:
                grades[cells[0]] = (float(cells[2].lstrip("$").replace(",", "")),
                                    float(cells[6].lstrip("$").replace(",", "")))
            except ValueError:
                continue
    return grades


def ad_pay_violations(node, pay, today, label, parent_id):
    """A band from the U.S. Attorneys' AD pay plan chart.

    Two documents: the chart prints each grade's bounds under a table headed
    with the title, and the salary page says the plan pays that title. Both
    are re-read here; the node is a reviewed row by id, under the parent the
    tree gives it; and the band is never a rate.
    """
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    node_id = str(node.get("id") or "")
    if str(pay.get("kind") or "") != DOJ_AD_KIND:
        say("claims band kind {!r}, not {!r}".format(pay.get("kind"), DOJ_AD_KIND))
    row = DOJ_AD_ROWS.get(node_id)
    if row is None:
        say("carries an AD pay plan band, and no reviewed row prices this node from the chart")
    else:
        if str(node.get("name") or "") != row[0]:
            say("is now called {!r}, not the {!r} its band was written against".format(node.get("name"), row[0]))
        if str(parent_id or "") != row[1]:
            say("sits under {!r}, not {!r}, which is half of what identified it".format(parent_id or "nothing", row[1]))
    if str(pay.get("matchRule") or "") != "reviewed_row_by_node_id":
        say("claims match rule {!r}, which this pipeline does not produce".format(pay.get("matchRule")))
    if str(pay.get("table") or "") != DOJ_AD_TABLE_HEADING or str(pay.get("coverageTitle") or "") != DOJ_AD_TABLE_HEADING:
        say("cites table {!r}; the band is printed under {!r}".format(pay.get("table"), DOJ_AD_TABLE_HEADING))
    if str(pay.get("excludedTable") or "") != DOJ_AD_EXCLUDED_TABLE:
        say("does not name the chart's second table, which its range does not include")
    if DOJ_AD_EXCLUDED_TABLE not in str(pay.get("scopeNote") or ""):
        say("publishes an AD band without the sentence saying which table it excludes")

    low = DOJ_AD_GRADES[DOJ_AD_GRADE_LOW][0]
    high = DOJ_AD_GRADES[DOJ_AD_GRADE_HIGH][1]
    if str(pay.get("gradeLow") or "") != DOJ_AD_GRADE_LOW or str(pay.get("gradeHigh") or "") != DOJ_AD_GRADE_HIGH:
        say("spans {!r} to {!r}; the AUSA table runs {} to {}".format(
            pay.get("gradeLow"), pay.get("gradeHigh"), DOJ_AD_GRADE_LOW, DOJ_AD_GRADE_HIGH))
    for key, expected in (("minimum", low), ("maximum", high)):
        value = pay.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            say("publishes {!r} as the band's {}".format(value, key))
        elif abs(float(value) - expected) > 0.005:
            say("publishes {:,.2f} as the {}; the AUSA table prints {:,.2f}".format(float(value), key, expected))
    printed = "${:,.0f} – ${:,.0f}".format(low, high)
    if str(pay.get("rangeText") or "") != printed:
        say("prints the band as {!r}; the table prints {!r}".format(pay.get("rangeText"), printed))

    quote = str(pay.get("quote") or "")
    for needed in (DOJ_AD_EFFECTIVE_TEXT, DOJ_AD_LOCALITY_TEXT, DOJ_AD_TABLE_HEADING,
                   "${:,.0f}".format(low), "${:,.0f}".format(high)):
        if needed not in quote:
            say("quotes the chart without {!r}".format(needed))
    if str(pay.get("effective") or "") != DOJ_AD_EFFECTIVE or str(pay.get("effectiveText") or "") != DOJ_AD_EFFECTIVE_TEXT:
        say("dates the band {!r}; the chart says {!r}".format(
            pay.get("effectiveText") or pay.get("effective"), DOJ_AD_EFFECTIVE_TEXT))
    if str(pay.get("localityText") or "") != DOJ_AD_LOCALITY_TEXT:
        say("publishes an AD band without the chart's sentence saying it is before locality pay")

    # The two documents, re-read: the digest each fetch recorded, the band on
    # the chart's own rows, the salary page's sentences.
    if str(pay.get("url") or "") != DOJ_AD_CHART_URL:
        say("cites {!r}, not the AD pay plan chart".format(pay.get("url")))
    chart = _doj_ad_page(DOJ_AD_CHART_FIXTURE)
    if chart is None:
        say("rests on an AD pay plan chart the repository does not carry")
    else:
        if chart["sha256"] != chart["recorded"] or str(pay.get("documentSha256") or "") != chart["sha256"]:
            say("cites a chart digest that is not the committed page's")
        if chart["url"] != DOJ_AD_CHART_URL:
            say("rests on a committed chart fetched from {!r}".format(chart["url"]))
        for needed in (DOJ_AD_EFFECTIVE_TEXT, DOJ_AD_LOCALITY_TEXT, DOJ_AD_EXCLUDED_TABLE):
            if needed not in chart["text"]:
                say("rests on a chart that no longer prints {!r}".format(needed))
        if doj_ad_chart_grades() != DOJ_AD_GRADES:
            say("rests on a chart whose AUSA rows are not the mirrored grades")
    plan_block = pay.get("planDocument") if isinstance(pay.get("planDocument"), dict) else {}
    if str(plan_block.get("url") or "") != DOJ_AD_PLAN_URL:
        say("does not cite the salary page that says which titles the AD plan pays")
    if str(plan_block.get("quote") or "") != DOJ_AD_PLAN_QUOTE:
        say("quotes the salary page as saying something other than the sentence it prints")
    if str(plan_block.get("temporaryPromotionQuote") or "") != DOJ_AD_TEMPORARY_PROMOTION_QUOTE:
        say("drops the salary page's sentence that supervisory and Senior Litigation Counsel posts are temporary")
    plan_page = _doj_ad_page(DOJ_AD_PLAN_FIXTURE)
    if plan_page is None:
        say("rests on a salary page the repository does not carry")
    else:
        if plan_page["sha256"] != plan_page["recorded"] or str(plan_block.get("sha256") or "") != plan_page["sha256"]:
            say("cites a salary-page digest that is not the committed page's")
        if plan_page["url"] != DOJ_AD_PLAN_URL:
            say("rests on a committed salary page fetched from {!r}".format(plan_page["url"]))
        for needed in (DOJ_AD_PLAN_QUOTE, DOJ_AD_TEMPORARY_PROMOTION_QUOTE):
            if needed not in plan_page["text"]:
                say("rests on a salary page that no longer prints {!r}".format(needed[:60]))
    for key, value in (("checkedAt", pay.get("checkedAt")), ("planDocument.checkedAt", plan_block.get("checkedAt"))):
        text = str(value or "")
        if not re.match(r"^\d{4}-\d{2}-\d{2}", text) or text[:10] > today:
            say("claims an AD band without a past retrieval date for {} ({!r})".format(key, text))

    for forbidden in ("amount", "rate", "rateText", "salary"):
        if forbidden in pay:
            say("carries {!r} beside a band; a range is never published as a rate".format(forbidden))
    if not str(pay.get("note") or "").strip():
        say("publishes a band with no sentence saying it is a band")
    if str(pay.get("scopeMatch") or "") != "proxy":
        say("claims scope {!r}; which node the chart's heading names is a reviewed row, never more than a proxy".format(
            pay.get("scopeMatch")))
    if str(pay.get("financialEvidenceStatus") or "") != "partial":
        say("grades an AD band {!r}, not 'partial'".format(pay.get("financialEvidenceStatus")))
    if str(pay.get("costBasis") or "") != "basic_pay":
        say("files its band as {!r} rather than basic_pay".format(pay.get("costBasis")))
    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official"):
        say("carries an AD band and a measured cost status {!r}".format(node.get("cost_status")))
    method = str(pay.get("method") or "")
    if method and str(node.get("verificationMethod") or "") == method:
        say("verifies its own existence with a pay chart that names no unit")
    if method and str(node.get("placementMethod") or "") == method:
        say("places itself with a pay chart that names no unit")
    for source_url in node.get("sourceUrls") or []:
        if "justice.gov/usao/career-center" in str(source_url):
            say("counts the pay chart among the sources that it exists")
    return out


def tier_pay_violations(node, pay, today, label, parent_name, parent_id=None):
    """Everything that must be true of a pay-schedule TIER band.

    A band is a weaker claim than a rate and needs one check a rate does not:
    that it is never rendered, stored or described as a rate. The rest is the
    shape every other pay block gets -- the mirror's own figures for the tier
    claimed, the document's own words in the quote, a past retrieval date, the
    citation this pipeline can produce, and no leak into the node's sources.
    """
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(pay, dict):
        say("positionTierPay {!r} is not a record".format(pay))
        return out

    type_text = str(node.get("type") or "").casefold()
    if not any(word in type_text for word in ("position", "role", "office holder")):
        say("carries a Title 38 pay band but is a {!r}, not a post".format(node.get("type")))
    out.extend(holders_violations(node, pay, "positionTierPay", label))

    if str(pay.get("source") or "") == DOJ_AD_SOURCE:
        out.extend(ad_pay_violations(node, pay, today, label, parent_id))
        return out
    if str(pay.get("source") or "") != "va_title38_pay_ranges":
        say("prices from source {!r}, which this pipeline does not produce for a tier band".format(pay.get("source")))
        return out
    if str(pay.get("kind") or "") != "title_38_tier":
        say("claims band kind {!r}, not 'title_38_tier'".format(pay.get("kind")))

    name = str(node.get("name") or "")
    if name in VA_TITLE38_NEVER_PRICED:
        say("carries a Title 38 band, and the schedule prints no title of this name at all")

    coverage = str(pay.get("coverageTitle") or "")
    rule = str(pay.get("matchRule") or "")
    if rule == "whole_name_under_its_scoped_parent":
        expected = VA_TITLE38_WHOLE_NAME.get(name)
        if expected is None:
            say("claims a whole-name Title 38 match on a name this pipeline does not price")
        else:
            if coverage != expected[0]:
                say("claims coverage {!r}; this name answers to {!r}".format(coverage, expected[0]))
            if str(parent_name or "") != expected[1]:
                say("is priced under parent {!r}, not {!r}".format(parent_name, expected[1]))
    elif rule == "office_scoped_to_its_own_parent":
        office = name.partition(", ")[0].strip()
        organisation = name.partition(", ")[2].strip()
        expected = VA_TITLE38_SCOPED_OFFICE.get(office)
        if expected is None:
            say("claims a scoped Title 38 match on office {!r}, which this pipeline does not price".format(office))
        elif coverage != expected[0]:
            say("claims coverage {!r}; office {!r} answers to {!r}".format(coverage, office, expected[0]))
        if not organisation or str(parent_name or "").strip() != organisation:
            say("names organisation {!r} that is not the parent the tree gives it ({!r})".format(organisation, parent_name))
    else:
        say("claims match rule {!r}, which this pipeline does not produce".format(rule))

    mirrored = VA_TITLE38_TIERS.get(coverage)
    if mirrored is None:
        say("claims coverage {!r}, which the mirrored tables do not print".format(coverage))
    else:
        table_number, tier, minimum, maximum = mirrored
        if str(pay.get("table") or "") != VA_TITLE38_TABLES[table_number]:
            say("cites table {!r}; {!r} is printed in {!r}".format(
                pay.get("table"), coverage, VA_TITLE38_TABLES[table_number]))
        if pay.get("tier") != tier:
            say("claims tier {!r}; the table prints {!r} at tier {}".format(pay.get("tier"), coverage, tier))
        for key, expected_value in (("minimum", minimum), ("maximum", maximum)):
            value = pay.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                say("publishes {!r} as the band's {}".format(value, key))
            elif abs(float(value) - expected_value) > 0.005:
                say("publishes {:,.2f} as the {} for {!r}; the table prints {:,.2f}".format(
                    float(value), key, coverage, expected_value))
        printed = "${:,.0f} – ${:,.0f}".format(minimum, maximum)
        if str(pay.get("rangeText") or "") != printed:
            say("prints the band as {!r}; the table prints {!r}".format(pay.get("rangeText"), printed))

    quote = str(pay.get("quote") or "")
    if not any(label in quote for label in VA_TITLE38_TABLES.values()):
        say("prices from the Title 38 schedule without quoting the table it read")
    if VA_TITLE38_EFFECTIVE_TEXT not in quote:
        say("prices a Title 38 band without quoting the effective line the schedule prints")
    if mirrored is not None and coverage not in quote:
        say("prices a coverage title its own quoted row does not name")

    # A band is not a rate, and must never be describable as one.
    for forbidden in ("amount", "rate", "rateText", "salary"):
        if forbidden in pay:
            say("carries {!r} beside a band; a range is never published as a rate".format(forbidden))
    if not str(pay.get("note") or "").strip():
        say("publishes a band with no sentence saying it is a band")

    if str(pay.get("effective") or "") != VA_TITLE38_EFFECTIVE:
        say("dates the band {!r}, not {!r}".format(pay.get("effective"), VA_TITLE38_EFFECTIVE))
    if str(pay.get("scopeMatch") or "") != "proxy":
        say("claims scope {!r}; which node a coverage title names is a reviewed rule, never more than a proxy".format(
            pay.get("scopeMatch")))
    if str(pay.get("financialEvidenceStatus") or "") != "partial":
        say("grades a Title 38 band {!r}, not 'partial'".format(pay.get("financialEvidenceStatus")))

    checked = str(pay.get("checkedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a Title 38 band without a past retrieval date ({!r})".format(checked))
    url = str(pay.get("url") or "")
    if url != VA_TITLE38_URL:
        say("cites {!r}, not the schedule this pipeline reads".format(url))

    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official"):
        say("carries a Title 38 band and a measured cost status {!r}".format(node.get("cost_status")))
    method = str(pay.get("method") or "")
    if method and str(node.get("verificationMethod") or "") == method:
        say("verifies its own existence with a pay schedule that names no unit")
    if method and str(node.get("placementMethod") or "") == method:
        say("places itself with a pay schedule that names no unit")
    for source_url in node.get("sourceUrls") or []:
        if "va.gov/OHRM" in str(source_url):
            say("counts the pay schedule among the sources that it exists")
    return out


#: Pay fields whose claim is the OFFICE's or the TIER's and holds for every
#: holder alike, so a node standing for several posts may carry one -- with a
#: `holders` block the sweep stamps from the node's own stated multiplicity.
#: Mirrors pay_tables.OFFICE_RATE_PAY_FIELDS; pinned by tests/test_multi_post_pay.py.
OFFICE_RATE_PAY_FIELDS = (
    "positionStatutoryPay", "positionDerivedPay", "positionTierPay", "positionTierReferencePay",
    # A grade a statute fixes is the office's, and Schedule 8's footnote names
    # the post itself (military_pay.py, since 2026-10-06).
    "positionMilitaryPay",
)
#: A roster figure may sit on a multi-post node only when the block itself says
#: the roster lists every holder at one rate (mirrors pay_tables.UNIFORM_ROSTER_PAY_FIELDS).
UNIFORM_ROSTER_PAY_FIELDS = ("positionReportedPay",)
#: Never on a multi-post node: one listing's level, one listing's pay plan,
#: one row's rate, one named office's statutory level.
INCUMBENCY_PAY_FIELDS = ("positionPayRate", "positionGradePay", "positionCurrentPay", "positionSchedulePay")
#: The one exception, per record: a schedule block priced from the Code's
#: CLASS title ("Members, ...") is every member's level and stays with
#: `holders` (mirrors pay_tables.CLASS_TITLE_PAY_FIELD; the reviewed mirror
#: above says which rows may carry the mark).
CLASS_TITLE_PAY_FIELD = "positionSchedulePay"
#: A judicial name that bundles senior judges into its count. 28 U.S.C.
#: 371(b)(2) sets an uncertified senior judge's salary by reference to a past
#: year -- the salary last drawn in active service or when last certified,
#: adjusted under §461 -- so the tier's current rate cannot be claimed for
#: each holder.
SENIOR_JUDGE_MARKER = re.compile(r"\bsenior\b", re.IGNORECASE)
#: The standard district structure's bench, whose DESCRIPTION is read for the
#: marker as well (judicial_pay.DISTRICT_STRUCTURE_BENCH_ID, pinned equal).
DISTRICT_STRUCTURE_BENCH_ID = "jud-district-structure-district-judge-varies-per-district"


def holders_violations(node, pay, field, label):
    """What the multiplicity of a node requires of a pay block on it.

    On a node that stands for several posts, an office-rate block must carry a
    `holders` block that states the SAME multiplicity the node's name does and
    says the figure applies to each holder; a roster block must additionally
    say the roster listed every holder at one rate and count exactly what the
    name counts. On a single-post node no block may carry `holders` at all --
    that is a carry-over from a graph where the node stood for several.
    """
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    represents = node.get("representsPosts")
    holders = pay.get("holders") if isinstance(pay, dict) else None
    if represents:
        if not isinstance(represents, dict):
            # Truthy but not the record annotate_stated_counts writes: still
            # a node that stands for several posts, and nothing about it can
            # be checked, so nothing on it may carry a figure.
            say("stands for several posts ({!r}) in a form this gate cannot read, and carries {}".format(represents, field))
            return out
        if field in INCUMBENCY_PAY_FIELDS and not (
            field == CLASS_TITLE_PAY_FIELD and isinstance(pay, dict) and pay.get("classTitle") is True
        ):
            say("carries {} but stands for several posts; that figure is one listing's".format(field))
            return out
        if not isinstance(holders, dict):
            say("stands for several posts and its {} does not say the figure applies to each holder".format(field))
            return out
        if str(holders.get("text") or "") != str(represents.get("text") or ""):
            say("says its {} covers {!r} holders while its name states {!r}".format(
                field, holders.get("text"), represents.get("text")))
        # The whole record `pay_tables.holders_for` copies, not the text
        # alone: the panel prints `count` first and falls back to the text
        # only when it is absent, so a count of 17 on a name stating ×18
        # reads "stands for 17 posts" past a text-only check. Every key the
        # multiplicity states must be the block's, and none the name does
        # not state may appear.
        if str(holders.get("kind") or "") != str(represents.get("kind") or ""):
            say("files its {} holders as {!r} while its name's count is {!r}".format(
                field, holders.get("kind"), represents.get("kind")))
        for key in ("count", "low", "high", "as_written"):
            stated = represents.get(key)
            if stated is None:
                if key in holders:
                    say("says its {} holders have {} {!r}, which its name does not state".format(
                        field, key, holders.get(key)))
            elif holders.get(key) != stated:
                say("says its {} covers {} {!r} while its name states {!r}".format(
                    field, key, holders.get(key), stated))
        if holders.get("appliesToEachHolder") is not True:
            say("stands for several posts and its {} does not claim the figure for each holder".format(field))
        if field in UNIFORM_ROSTER_PAY_FIELDS:
            if holders.get("uniformRate") is not True:
                say("carries one person's reported pay but stands for several posts")
            if represents.get("kind") != "exact" or holders.get("count") != represents.get("count"):
                say("claims a uniform roster rate for {!r} holders while its name states {!r}".format(
                    holders.get("count"), represents.get("text")))
        if not str(holders.get("note") or "").strip():
            say("stands for several posts and its {} carries no sentence saying so".format(field))
    elif isinstance(holders, dict):
        say("carries a holders block on its {} but stands for one post".format(field))
    return out


def _pay_document_urls(block, keys):
    """The distinct document URLs a pay block carries, in the order its own
    declared keys hold them. Recomputed here rather than trusted, which is the
    point: a published count has to be a fact about the block."""
    seen = []
    for key in keys:
        values = []
        if isinstance(key, str):
            values = [block.get(key)]
        elif len(key) == 2:
            nested = block.get(key[0])
            values = [nested.get(key[1])] if isinstance(nested, dict) else []
        else:
            parent, marker, child = key
            records = block.get(parent) if marker == "*" else None
            if isinstance(records, list):
                values = [r.get(child) for r in records if isinstance(r, dict)]
        for value in values:
            text = str(value or "").strip()
            if text and text not in seen:
                seen.append(text)
    return seen


def pay_document_violations(node, field, block, label):
    """Everything that must be true of a pay block's document count.

    Stamped on every pay field by `pay_documents.annotate_pay_documents`. The
    count and the percentage are recomputed from the block's own URLs, and
    `documentsStatingTheFigure` is the mirror's -- a derived figure's 0 is the
    one thing on this block that makes its 80% readable as what it is.
    """
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(block, dict):
        return out
    keys = PAY_DOCUMENT_URL_KEYS.get(field)
    if keys is None:
        say("carries pay field {!r}, which this pipeline does not count documents for".format(field))
        return out
    urls = _pay_document_urls(block, keys)
    verification = block.get("verification")
    if not isinstance(verification, dict):
        say("publishes {} with no statement of how many documents verify it".format(field))
        return out
    count = verification.get("documents")
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        say("publishes {!r} as {}'s document count".format(count, field))
        return out
    if count != len(urls):
        say("says {} documents verify its {} and carries {} citable URL(s)".format(count, field, len(urls)))
    expected_percent = DERIVED_PAY_STRENGTH_BY_COUNT.get(count)
    if expected_percent is None:
        say("publishes a document count of {} on {}, which this project's scale does not cover".format(count, field))
    elif verification.get("percent") != expected_percent:
        say("publishes {!r}% for {} documents on {}; this project's own scale gives {!r}%".format(
            verification.get("percent"), count, field, expected_percent))
    expected_stating = PAY_DOCUMENT_STATES_FIGURE[field]
    if verification.get("documentsStatingTheFigure") != expected_stating:
        say("claims {!r} of its {} documents state the figure; {} is {}".format(
            verification.get("documentsStatingTheFigure"), field, field, expected_stating))
    if not str(verification.get("scale") or "").strip():
        say("publishes a {} percentage without saying what scale it is on".format(field))
    if not str(verification.get("caution") or "").strip():
        say("publishes a {} percentage with no sentence saying what it does not measure".format(field))
    roles = verification.get("documentRoles")
    if not isinstance(roles, list) or len(roles) != len(urls):
        say("names {!r} document roles for {} URL(s) on {}".format(
            len(roles) if isinstance(roles, list) else roles, len(urls), field))
    else:
        for role in roles:
            if not isinstance(role, dict) or str(role.get("url") or "") not in urls:
                say("names a {} document role for a URL the block does not carry".format(field))
    return out


# A statute that sets a post's pay BY REFERENCE to an Executive Schedule level
# the post is not itself placed at, joined to OPM's table for the level. The
# derived shape from the other side of the Schedule, mirrored two ways: the
# GAO's two officers by node id, and the Inspector General Act's rate as a
# RULE whose scope is 5 U.S.C. 401(1)'s own list of establishments -- parsed
# here from the committed section with this file's own reader, independently
# of the module, and pinned equal to it by tests/test_tier_reference_pay.py.
# An Inspector General's figure is arithmetic on a printed one ($209,600 plus
# 3 percent), which no document prints; the block carries the arithmetic and
# the gate recomputes it.
TIER_REFERENCE_FIELD = "positionTierReferencePay"
TIER_REFERENCE_SOURCE = "statutory_tier_reference_pay"
TIER_REFERENCE_METHOD = "pay_set_by_reference_to_an_executive_schedule_level_joined_to_opm_table"
TIER_REFERENCE_METHOD_PERCENT = (
    "pay_set_by_reference_to_an_executive_schedule_level_plus_a_statutory_percentage_joined_to_opm_table"
)
TIER_REFERENCE_TABLE_URL = (
    "https://www.opm.gov/policy-data-oversight/pay-leave/salaries-wages/salary-tables/26Tables/exec/html/EX.aspx"
)
#: node id -> (node name the row was written against, office, citation,
#: fixture, level, the sentence 31 U.S.C. 703's operative text prints)
TIER_REFERENCE_ROWS = {
    "leg-support-gao-comptroller-general-of-the-united-states": (
        "Comptroller General of the United States", "Comptroller General", "31 U.S.C. 703(f)(1)",
        "gao_31_usc_703.html", "II",
        "Comptroller General is equal to the rate for level II of the Executive Schedule",
    ),
    "leg-support-gao-deputy-comptroller-general": (
        "Deputy Comptroller General", "Deputy Comptroller General", "31 U.S.C. 703(f)(2)",
        "gao_31_usc_703.html", "III",
        "Deputy Comptroller General is equal to the rate for level III of the Executive Schedule",
    ),
    "leg-support-gpo-director-gpo-public-printer": (
        "Director, GPO (Public Printer)", "Director of the Government Publishing Office", "44 U.S.C. 303",
        "gpo_44_usc_303.html", "II",
        "The annual rate of pay for the Director of the Government Publishing Office shall be a rate "
        "which is equal to the rate for level II of the Executive Schedule",
    ),
    "leg-support-gpo-deputy-director-coo": (
        "Deputy Director / COO", "Deputy Director of the Government Publishing Office", "44 U.S.C. 303",
        "gpo_44_usc_303.html", "III",
        "The annual rate of pay for the Deputy Director of the Government Publishing Office shall be a "
        "rate which is equal to the rate for level III of such Executive Schedule.",
    ),
    "exec-dept-ed-ies-director-ies": (
        "Director, IES", "Director of the Institute of Education Sciences", "20 U.S.C. 9514(c)",
        "ies_20_usc_9514.html", "II",
        "The Director shall receive the rate of basic pay for level II of the Executive Schedule.",
    ),
    "exec-dept-ed-ies-commissioner-national-center-for-education-statistics-nces": (
        "Commissioner — National Center for Education Statistics (NCES)", "Commissioner for Education Statistics",
        "20 U.S.C. 9517(b)(2)", "ies_20_usc_9517.html", "IV",
        "The National Center for Education Statistics shall be headed by a Commissioner for Education "
        "Statistics who shall be appointed by the President and who shall- (1) have substantial knowledge "
        "of programs assisted by the National Center for Education Statistics; (2) receive the rate of "
        "basic pay for level IV of the Executive Schedule;",
    ),
    "exec-dept-ed-ies-commissioner-national-center-for-education-research-ncer": (
        "Commissioner — National Center for Education Research (NCER)",
        "Commissioner of the National Center for Education Research", "20 U.S.C. 9517(a)(2)(A)",
        "ies_20_usc_9517.html", "IV",
        "each Commissioner shall- (A) receive the rate of basic pay for level IV of the Executive Schedule;",
    ),
    "exec-dept-ed-ies-commissioner-national-center-for-education-evaluation-ncee": (
        "Commissioner — National Center for Education Evaluation (NCEE)",
        "Commissioner of the National Center for Education Evaluation and Regional Assistance", "20 U.S.C. 9517(a)(2)(A)",
        "ies_20_usc_9517.html", "IV",
        "each Commissioner shall- (A) receive the rate of basic pay for level IV of the Executive Schedule;",
    ),
    "exec-ind-misc-farm-credit-administration-director-administrator-chair-farm-credit-administration": (
        "Director / Administrator / Chair, Farm Credit Administration", "Chairman of the Farm Credit Administration Board", "12 U.S.C. 2242(d)",
        "fca_12_usc_2242.html", "III",
        "The Chairman of the Board shall receive compensation at the rate prescribed for level III of the Executive Schedule under section 5314 of title 5",
    ),
    # 2026-10-05: three bodies whose own section names the office under the
    # stamp; sections read from GPO's 2024 edition on www.govinfo.gov.
    "exec-ind-misc-broadcasting-board-of-governors-usagm-director-administrator-chair-broadcasting-board-of-governors-usagm": (
        "Director / Administrator / Chair, Broadcasting Board of Governors / USAGM",
        "Chief Executive Officer of the United States Agency for Global Media", "22 U.S.C. 6203(b)(3)",
        "usagm_22_usc_6203_govinfo2024.html", "III",
        "A Chief Executive Officer appointed pursuant to paragraph (1) shall be compensated at the annual "
        "rate of basic pay for level III of the Executive Schedule under section 5314 of title 5.",
    ),
    "exec-ind-misc-election-assistance-commission-eac-director-administrator-chair-election-assistance-commission": (
        "Director / Administrator / Chair, Election Assistance Commission",
        "Chair of the Election Assistance Commission, a member of the Commission", "52 U.S.C. 20923(d)(1)",
        "eac_52_usc_20923_govinfo2024.html", "IV",
        "Each member of the Commission shall be compensated at the annual rate of basic pay prescribed for "
        "level IV of the Executive Schedule under section 5315 of title 5.",
    ),
    "exec-ind-misc-election-assistance-commission-eac-deputy-director-vice-chair": (
        "Deputy Director / Vice Chair",
        "Vice Chair of the Election Assistance Commission, a member of the Commission", "52 U.S.C. 20923(d)(1)",
        "eac_52_usc_20923_govinfo2024.html", "IV",
        "Each member of the Commission shall be compensated at the annual rate of basic pay prescribed for "
        "level IV of the Executive Schedule under section 5315 of title 5.",
    ),
    "exec-ind-misc-federal-election-commission-fec-director-administrator-chair-federal-election-commission": (
        "Director / Administrator / Chair, Federal Election Commission",
        "Chairman of the Federal Election Commission, a member of the Commission", "52 U.S.C. 30106(a)(4)",
        "fec_52_usc_30106_govinfo2024.html", "IV",
        "Members of the Commission (other than the Secretary of the Senate and the Clerk of the House of "
        "Representatives) shall receive compensation equivalent to the compensation paid at level IV of the "
        "Executive Schedule (5 U.S.C. 5315).",
    ),
    "exec-ind-misc-federal-election-commission-fec-deputy-director-vice-chair": (
        "Deputy Director / Vice Chair",
        "Vice Chairman of the Federal Election Commission, a member of the Commission", "52 U.S.C. 30106(a)(4)",
        "fec_52_usc_30106_govinfo2024.html", "IV",
        "Members of the Commission (other than the Secretary of the Senate and the Clerk of the House of "
        "Representatives) shall receive compensation equivalent to the compensation paid at level IV of the "
        "Executive Schedule (5 U.S.C. 5315).",
    ),
    "exec-ind-misc-privacy-civil-liberties-oversight-board-pclob-director-administrator-chair-privacy-civil-liberties-oversight-board": (
        "Director / Administrator / Chair, Privacy & Civil Liberties Oversight Board", "Chairman of the Privacy and Civil Liberties Oversight Board", "42 U.S.C. 2000ee(i)(1)(A)",
        "pclob_42_usc_2000ee_govinfo2024.html", "III",
        "The chairman of the Board shall be compensated at the rate of pay payable for a position at level III of the Executive Schedule under section 5314 of title 5.",
    ),
    "exec-ind-misc-appalachian-regional-commission-arc-director-administrator-chair-appalachian-regional-commission": (
        "Director / Administrator / Chair, Appalachian Regional Commission", "Federal Cochairman of the Appalachian Regional Commission", "40 U.S.C. 14301(c)",
        "arc_40_usc_14301_govinfo2024.html", "III",
        "The Federal Cochairman shall be compensated by the Federal Government at level III of the Executive Schedule as set out in section 5314 of title 5.",
    ),
    "exec-ind-misc-americorps-director-administrator-chair-americorps": (
        "Director / Administrator / Chair, AmeriCorps", "Chief Executive Officer of the Corporation for National and Community Service", "42 U.S.C. 12651c(b)",
        "cncs_42_usc_12651c_govinfo2024.html", "III",
        "The Chief Executive Officer shall be compensated at the rate provided for level III of the Executive Schedule under section 5314 of title 5, plus 3 percent.",
        3,
    ),
    "exec-dept-dhs-usss-chief-uniformed-division": (
        "Chief — Uniformed Division", "Chief of the United States Secret Service Uniformed Division", "5 U.S.C. 10203(a)",
        "usss_5_usc_10203_govinfo2024.html", "V",
        "the Chief position will be equal to the rate of pay for level V of the Executive Schedule",
    ),
    "leg-support-loc-librarian-of-congress": (
        "Librarian of Congress", "Librarian of Congress", "2 U.S.C. 136a-2(1)",
        "loc_2_usc_136a-2.html", "II",
        "the Librarian of Congress shall be compensated at an annual rate of pay which is equal to the annual rate of basic pay payable for positions at level II of the Executive Schedule under section 5313 of title 5",
    ),
    # 2026-10-06, the twelfth batch's legislative-branch cluster: three officers
    # whose own section sets the rate at a level (govinfo, 2024 edition).
    "leg-support-aoc-architect-of-the-capitol": (
        "Architect of the Capitol", "Architect of the Capitol", "2 U.S.C. 1802",
        "aoc_2_usc_1802_govinfo2024.html", "II",
        "The compensation of the Architect of the Capitol shall be at an annual rate which is equal to the "
        "annual rate of basic pay for level II of the Executive Schedule under section 5313 of title 5.",
    ),
    "leg-support-uscp-chief-of-police": (
        "Chief of Police", "Chief of the Capitol Police", "2 U.S.C. 1902",
        "uscp_2_usc_1902_govinfo2024.html", "II",
        "The annual rate of pay for the Chief of the Capitol Police shall be the amount equal to the annual "
        "rate of basic pay for level II of the Executive Schedule under section 5313 of title 5.",
    ),
    "leg-support-gao-general-counsel": (
        "General Counsel", "General Counsel of the Government Accountability Office", "31 U.S.C. 731(c)",
        "gao_31_usc_731_govinfo2024.html", "IV",
        "The annual rate of basic pay of the General Counsel of the Government Accountability Office is "
        "equal to the rate for level IV of the Executive Schedule.",
    ),
    "exec-dept-doe-nnsa-administrator-nnsa": (
        "Administrator, NNSA", "Under Secretary for Nuclear Security, who serves as the Administrator for Nuclear Security",
        "42 U.S.C. 7132(c)(1)", "doe_42_usc_7132_govinfo2024.html", "III",
        "The Under Secretary shall be compensated at the rate provided for at level III of the Executive "
        "Schedule under section 5314 of title 5.",
    ),
    # 2026-10-06: two principals whose own section sets the rate at Level III
    # (govinfo, 2024 edition). The NOAA Administrator is the NNSA shape -- the
    # section's first sentence makes the Under Secretary it pays the
    # Administrator, mirrored in TIER_REFERENCE_IDENTIFICATIONS. The Archivist
    # is the Librarian's: 2103(a) names the office and 2103(b) pays it. 5 U.S.C.
    # 5314 and 5316 both print "Archivist of the United States"; this row
    # rests on 2103(b) alone and settles nothing about that double listing.
    "exec-dept-doc-noaa-administrator-noaa": (
        "Administrator, NOAA",
        "Under Secretary of Commerce for Oceans and Atmosphere, who serves as the Administrator of the "
        "National Oceanic and Atmospheric Administration",
        "15 U.S.C. 1503b", "noaa_15_usc_1503b_govinfo2024.html", "III",
        "The Under Secretary shall be appointed by the President by and with the advice and consent of the "
        "Senate and shall be compensated at the rate now or hereafter provided for Level III of the Executive "
        "Schedule Pay Rates (5 U.S.C. 5314).",
    ),
    "exec-ind-nara-archivist-of-the-united-states": (
        "Archivist of the United States", "Archivist of the United States", "44 U.S.C. 2103(b)",
        "nara_44_usc_2103_govinfo2024.html", "III",
        "The Archivist shall be compensated at the rate provided for level III of the Executive Schedule "
        "under section 5314 of title 5.",
    ),
    # 2026-10-07, the owner's decision: the CBO's Director, a chain of two
    # statutes to Level II -- 601(a)(5)(A) pays "the maximum rate of pay in
    # effect under section 4575(f)", whose sentence is mirrored in
    # TIER_REFERENCE_VIA.
    "leg-support-cbo-director-cbo": (
        "Director, CBO", "Director of the Congressional Budget Office", "2 U.S.C. 601(a)(5)(A)",
        "cbo_2_usc_601.html", "II",
        "The Director shall receive compensation at an annual rate of pay that is equal to the maximum rate "
        "of pay in effect under section 4575(f) of this title .",
    ),
}
TIER_REFERENCE_METHOD_VIA = (
    "pay_set_through_a_second_statute_by_reference_to_an_executive_schedule_level_joined_to_opm_table"
)
TIER_REFERENCE_METHOD_MINUS = (
    "pay_set_at_a_stated_dollar_amount_less_than_another_officers_rate_set_by_reference_to_an_executive_schedule_level"
)
#: A row that reaches its level through a SECOND statute: node id -> (the
#: middle statute's citation, its fixture, the parts of its sentence the
#: block must quote joined by " … ", each re-found in the section's operative
#: text). Mirrors each row's `via` in tier_reference_pay.TIER_REFERENCE_PROVISIONS.
TIER_REFERENCE_VIA = {
    "leg-support-cbo-director-cbo": (
        "2 U.S.C. 4575(f)", "cbo_2_usc_4575_govinfo2024.html", (
            "(f) General limitation No officer or employee whose compensation is disbursed by the Secretary "
            "of the Senate shall be paid gross compensation at a rate less than",
            "or in excess of the annual rate of basic pay in effect for level II of the Executive Schedule "
            "under section 5313 of title 5, unless expressly authorized by law.",
        ),
    ),
}
#: A post paid a stated number of dollars LESS than an officer a row above
#: prices: node id -> (node name the row was written against, office,
#: citation, fixture, the sentence the section's operative text prints, the
#: referenced officer's node id, the dollar amount). The base is that
#: officer's mirrored level; the published graph must carry the officer's own
#: block at exactly that base. Mirrors each row's `minusDollars`.
TIER_REFERENCE_MINUS_ROWS = {
    "leg-support-aoc-inspector-general": (
        "Inspector General", "Inspector General of the Architect of the Capitol", "2 U.S.C. 1808(c)(3)",
        "aoc_2_usc_1808_govinfo2024.html",
        "The Inspector General shall be paid at an annual rate of pay equal to $1,500 less than the annual "
        "rate of pay of the Architect of the Capitol.",
        "leg-support-aoc-architect-of-the-capitol", 1500,
    ),
    "leg-support-uscp-inspector-general": (
        "Inspector General", "Inspector General of the United States Capitol Police", "2 U.S.C. 1909(b)(4)",
        "uscp_2_usc_1909_govinfo2024.html",
        "The Inspector General shall be paid at an annual rate equal to $1,000 less than the annual rate of "
        "pay in effect for the Chief of the Capitol Police.",
        "leg-support-uscp-chief-of-police", 1000,
    ),
    "leg-support-gao-inspector-general": (
        "Inspector General", "Inspector General for the Government Accountability Office", "31 U.S.C. 705(b)(4)",
        "gao_31_usc_705_govinfo2024.html",
        "The Inspector General shall be paid at an annual rate of pay equal to $5,000 less than the annual "
        "rate of pay of the Comptroller General",
        "leg-support-gao-comptroller-general-of-the-united-states", 5000,
    ),
    "leg-support-cbo-deputy-director-cbo": (
        "Deputy Director, CBO", "Deputy Director of the Congressional Budget Office", "2 U.S.C. 601(a)(5)(B)",
        "cbo_2_usc_601.html",
        "The Deputy Director shall receive compensation at an annual rate of pay that is $1,000 less than "
        "the annual rate of pay received by the Director, as determined under subparagraph (A).",
        "leg-support-cbo-director-cbo", 1000,
    ),
}
#: Rows priced from 20 U.S.C. 9517(a)'s class sentence ("each Commissioner" of
#: the National Education Centers) carry 9511(c)(3), the sentence that names
#: those centers, as a third document. Mirrors tier_reference_pay.IES_COMPOSITION.
TIER_REFERENCE_IES_COMPOSITION = (
    "20 U.S.C. 9511(c)(3)", "ies_20_usc_9511.html",
    "The National Education Centers, which include- (A) the National Center for Education Research (as "
    "described in part B); (B) the National Center for Education Statistics (as described in part C); (C) "
    "the National Center for Education Evaluation and Regional Assistance (as described in part D); and "
    "(D) the National Center for Special Education Research (as described in part E).",
)
#: A stamped title (`Director / Administrator / Chair, <agency>`, `Deputy
#: Director / Vice Chair`) is priced only where the body's own section names
#: the office under it: node id -> the sentence, in the SAME section as the
#: row's pay sentence, that the block must carry as identification.statuteIdentifies
#: and that the section's operative text must still print. Mirrors each
#: row's `identificationQuote` in tier_reference_pay.TIER_REFERENCE_PROVISIONS.
TIER_REFERENCE_IDENTIFICATIONS = {
    "exec-dept-doe-nnsa-administrator-nnsa": (
        "The Under Secretary for Nuclear Security shall serve as the Administrator for Nuclear Security "
        "under section 2402 of title 50."
    ),
    "exec-dept-doc-noaa-administrator-noaa": (
        "There shall be in the Department of Commerce an Under Secretary of Commerce for Oceans and Atmosphere "
        "who shall serve as the Administrator of the National Oceanic and Atmospheric Administration established "
        "by Reorganization Plan No. 4 of 1970 [5 U.S.C. App.] and perform such duties as the Secretary of "
        "Commerce shall prescribe."
    ),
    "exec-ind-misc-americorps-director-administrator-chair-americorps": (
        "The Corporation shall be headed by an individual who shall serve as Chief Executive Officer of the Corporation, and who shall be appointed by the President, by and with the advice and consent of the Senate."
    ),
    "exec-ind-misc-privacy-civil-liberties-oversight-board-pclob-director-administrator-chair-privacy-civil-liberties-oversight-board": (
        "The Board shall be composed of a full-time chairman and 4 additional members, who shall be appointed by the President, by and with the advice and consent of the Senate."
    ),
    "exec-ind-misc-appalachian-regional-commission-arc-director-administrator-chair-appalachian-regional-commission": (
        "The Commission is composed of the Federal Cochairman, appointed by the President by and with the advice and consent of the Senate, and the Governor of each participating State in the Appalachian region."
    ),
    "exec-ind-misc-broadcasting-board-of-governors-usagm-director-administrator-chair-broadcasting-board-of-governors-usagm": (
        "The head of the United States Agency for Global Media shall be a Chief Executive Officer, who shall "
        "be appointed by the President, by and with the advice and consent of the Senate."
    ),
    "exec-ind-misc-election-assistance-commission-eac-director-administrator-chair-election-assistance-commission": (
        "The Commission shall select a chair and vice chair from among its members for a term of 1 year, "
        "except that the chair and vice chair may not be affiliated with the same political party."
    ),
    "exec-ind-misc-election-assistance-commission-eac-deputy-director-vice-chair": (
        "The Commission shall select a chair and vice chair from among its members for a term of 1 year, "
        "except that the chair and vice chair may not be affiliated with the same political party."
    ),
    "exec-ind-misc-federal-election-commission-fec-director-administrator-chair-federal-election-commission": (
        "The Commission shall elect a chairman and a vice chairman from among its members (other than the "
        "Secretary of the Senate and the Clerk of the House of Representatives) for a term of one year."
    ),
    "exec-ind-misc-federal-election-commission-fec-deputy-director-vice-chair": (
        "The Commission shall elect a chairman and a vice chairman from among its members (other than the "
        "Secretary of the Senate and the Clerk of the House of Representatives) for a term of one year."
    ),
}
#: Since 2026-10-07: posts whose pay an instrument the Code prints outside its
#: sections sets by reference to a level -- a Reorganization Plan, or a
#: chamber's pay order reprinted in a Statutory Note. node id -> (node name the
#: row was written against, office, citation, instrument id, subsection,
#: level, the sentence the instrument prints, the instrument's own definition
#: of the term the sentence uses or None). Mirrors
#: tier_reference_pay.INSTRUMENT_PROVISIONS; each instrument is re-read here
#: by NOTES_INSTRUMENTS with this file's own reader. Keyed by id because
#: "Chief Administrative Officer" names the GAO's post as well as the House's,
#: "Legislative Counsel" a Senator's staff post, and each chamber's officers
#: are drawn twice, once as an Office and once as the post.
_SENATE_ORDER_SENTENCE = (
    "The annual rates of compensation of the Secretary of the Senate, the Sergeant at Arms and "
    "Doorkeeper, and the Legislative Counsel shall each be equal to the annual rate for level II."
)
_SENATE_ORDER_DEFINITION = (
    'the term "annual rate for level II" means the annual rate of basic pay for level II of the '
    "Executive Schedule under section 5313 of title 5, United States Code, including any adjustment to "
    "such rate after the date of this Order"
)
_HOUSE_ORDER_SENTENCE = (
    "The annual rate of pay for the Clerk, the Sergeant-at-Arms, the Chief Administrative Officer, the "
    "Chaplain, the General Counsel to the House, the Inspector General, the Director of Interparliamentary "
    "Affairs, the Attending Physician, and one additional position in the Office of the Sergeant at Arms "
    "with duties related to emergency preparedness, planning and operations shall be equal to the annual "
    "rate of basic pay for level II of the Executive Schedule under section 5313 of title 5, United States "
    "Code, including any adjustment to such rate after the date of this Order."
)
TIER_REFERENCE_INSTRUMENT_ROWS = {
    "exec-dept-doc-noaa-deputy-administrator": (
        "Deputy Administrator", "Deputy Administrator of the National Oceanic and Atmospheric Administration",
        "Reorganization Plan No. 4 of 1970", "reorganization-plan-no-4-of-1970", "§2(c)", "IV",
        "There shall be in the Administration a Deputy Administrator of the National Oceanic and Atmospheric "
        "Administration who shall be appointed by the President, by and with the advice and consent of the "
        "Senate, and shall be compensated at the rate now or hereafter provided for Level IV of the Executive "
        "Schedule Pay Rates (5 U.S.C. 5315).",
        None,
    ),
    "exec-dept-doc-noaa-chief-scientist": (
        "Chief Scientist", "Chief Scientist of the National Oceanic and Atmospheric Administration",
        "Reorganization Plan No. 4 of 1970", "reorganization-plan-no-4-of-1970", "§2(d)", "V",
        "There shall be in the Administration a Chief Scientist of the National Oceanic and Atmospheric "
        "Administration who shall be appointed by the President and shall be compensated at the rate now or "
        "hereafter provided for Level V of the Executive Schedule Pay Rates (5 U.S.C. 5316).",
        None,
    ),
    "exec-dept-doc-deputy-secretary-of-department-of-commerce": (
        "Deputy Secretary of Department of Commerce", "Deputy Secretary of Commerce",
        "Reorganization Plan No. 3 of 1979", "reorganization-plan-no-3-of-1979", "§2(b)(1)", "II",
        'There shall be in the Department of Commerce (hereinafter referred to as the "Department") a Deputy '
        "Secretary appointed by the President, by and with the advice and consent of the Senate. The Deputy "
        "Secretary shall receive compensation at the rate payable for Level II of the Executive Schedule "
        "[5 U.S.C. 5313], and shall perform such duties and exercise such powers as the Secretary may from "
        "time to time prescribe.",
        None,
    ),
    "exec-dept-doc-ita-under-secretary-for-international-trade": (
        "Under Secretary for International Trade", "Under Secretary for International Trade",
        "Reorganization Plan No. 3 of 1979", "reorganization-plan-no-3-of-1979", "§2(c)", "III",
        "There shall be in the Department an Under Secretary for International Trade appointed by the "
        "President, by and with the advice and consent of the Senate. The Under Secretary for International "
        "Trade shall receive compensation at the rate payable for Level III of the Executive Schedule "
        "[5 U.S.C. 5314], and shall perform such duties and exercise such powers as the Secretary may from "
        "time to time prescribe.",
        None,
    ),
    "leg-senate-admin-secretary-secretary-of-the-senate": (
        "Secretary of the Senate", "Secretary of the Senate",
        "Order of the President pro tempore of the Senate of March 25, 2024",
        "order-of-the-president-pro-tempore-2024-03-25", "sec. 2(a)", "II",
        _SENATE_ORDER_SENTENCE, _SENATE_ORDER_DEFINITION,
    ),
    "leg-senate-admin-saa-sergeant-at-arms": (
        "Sergeant at Arms", "Sergeant at Arms and Doorkeeper of the Senate",
        "Order of the President pro tempore of the Senate of March 25, 2024",
        "order-of-the-president-pro-tempore-2024-03-25", "sec. 2(a)", "II",
        _SENATE_ORDER_SENTENCE, _SENATE_ORDER_DEFINITION,
    ),
    "leg-house-clerk-clerk-of-the-house": (
        "Clerk of the House", "Clerk of the House of Representatives",
        "Order of the Speaker of the House of Representatives of January 17, 2025",
        "order-of-the-speaker-2025-01-17", "sec. 1(a)", "II", _HOUSE_ORDER_SENTENCE, None,
    ),
    "leg-house-cao-chief-administrative-officer": (
        "Chief Administrative Officer", "Chief Administrative Officer of the House of Representatives",
        "Order of the Speaker of the House of Representatives of January 17, 2025",
        "order-of-the-speaker-2025-01-17", "sec. 1(a)", "II", _HOUSE_ORDER_SENTENCE, None,
    ),
}
TIER_REFERENCE_COMPOSED_ROWS = {
    "exec-dept-ed-ies-commissioner-national-center-for-education-research-ncer",
    "exec-dept-ed-ies-commissioner-national-center-for-education-evaluation-ncee",
}
#: The Inspector General Act's rule: (citation, fixture, level, percent, the
#: sentence 5 U.S.C. 403's operative text prints, the establishments citation,
#: its fixture, the definition sentence 5 U.S.C. 401 prints).
TIER_REFERENCE_IG_RULE = (
    "5 U.S.C. 403(e)", "ig_5_usc_403.html", "III", 3,
    "The annual rate of basic pay for an Inspector General (as defined under section 401 of this "
    "title ) shall be the rate payable for level III of the Executive Schedule under section 5314 "
    "of this title , plus 3 percent.",
    "5 U.S.C. 401(1)", "ig_5_usc_401.html",
    'The term "Inspector General" means the Inspector General of an establishment.',
)
TIER_REFERENCE_IG_TITLE = "Inspector General"
_TIER_REFERENCE_ESTABLISHMENT_RE = re.compile(r'The term "establishment" means (.+?), as the case may be\.')


def tier_reference_establishments(operative_401):
    """The establishments 5 U.S.C. 401(1) names, read off the committed
    section's own definition sentence with this file's reader: the
    departments come compressed ("the Department of Agriculture, Commerce,
    ...") and are expanded one per item; the agencies follow written out."""
    match = _TIER_REFERENCE_ESTABLISHMENT_RE.search(operative_401 or "")
    if match is None:
        return []
    segments = [segment.strip() for segment in match.group(1).split(";")]
    if len(segments) != 2 or not segments[0].startswith("the Department of "):
        return []

    def items(text):
        out = []
        for part in text.split(","):
            part = part.strip()
            if part.startswith("or "):
                part = part[3:].strip()
            if part:
                out.append(part)
        return out

    names = ["Department of {}".format(item) for item in items(segments[0][len("the Department of "):])]
    names.extend(item[4:] if item.startswith("the ") else item for item in items(segments[1]))
    return names


def tier_reference_pay_violations(node, pay, today, label, tree_parent_name=None, node_by_id=None):
    """Everything that must be true of a figure set by reference to a level.

    Since 2026-10-07 two more shapes: a row reaching its level through a
    second statute (TIER_REFERENCE_VIA, the CBO's Director), and a post paid a
    stated number of dollars less than an officer a row prices
    (TIER_REFERENCE_MINUS_ROWS). The second is recomputed from the referenced
    officer's mirrored level, and `node_by_id` -- the published graph by id --
    must show that officer's own block at exactly that base; without it the
    gate cannot confirm the base and says so.

    Two shapes, one field. A GAO row is mirrored by node id and must quote
    the sentence 31 U.S.C. 703 prints now, price the level it names at OPM's
    rate for that level, and carry no arithmetic. An Inspector General's
    block must sit on a node named exactly "Inspector General" whose parent
    IN THE TREE reduces to one of the establishments 5 U.S.C. 401(1) lists --
    re-parsed here from the committed bytes -- must quote 403(e)'s sentence,
    and must publish the arithmetic the gate recomputes: Level III's rate
    plus 3 percent, to the cent. Neither shape may claim that any document
    states the figure.
    """
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(pay, dict):
        say("{} {!r} is not a record".format(TIER_REFERENCE_FIELD, pay))
        return out
    type_text = str(node.get("type") or "").casefold()
    if not any(word in type_text for word in ("position", "role", "office holder")):
        say("carries a rate set by reference to a level but is a {!r}, not a post".format(node.get("type")))
    out.extend(holders_violations(node, pay, TIER_REFERENCE_FIELD, label))
    if str(pay.get("source") or "") != TIER_REFERENCE_SOURCE:
        say("prices from source {!r}, which this pipeline does not produce for a tier-reference rate".format(pay.get("source")))
        return out

    node_id = str(node.get("id") or "")
    identification = pay.get("identification") if isinstance(pay.get("identification"), dict) else {}
    row = TIER_REFERENCE_ROWS.get(node_id)
    minus_row = TIER_REFERENCE_MINUS_ROWS.get(node_id)
    instrument_row = TIER_REFERENCE_INSTRUMENT_ROWS.get(node_id)
    instrument_id = None
    arithmetic = pay.get("arithmetic")
    minus = None
    if instrument_row is None and pay.get("instrument") is not None:
        say("names an instrument outside the Code's sections on a post no instrument row prices")
    if minus_row is not None:
        node_name, office, citation, fixture, sentence, ref_id, minus = minus_row
        ref_row = TIER_REFERENCE_ROWS.get(ref_id)
        percent = 0
        if ref_row is None or (len(ref_row) > 6 and int(ref_row[6])):
            say("subtracts from {!r}, which no mirrored row prices at a level's own rate".format(ref_id))
            return out
        ref_name, ref_office, ref_citation, ref_fixture, level, ref_sentence = ref_row[:6]
        if str(pay.get("method") or "") != TIER_REFERENCE_METHOD_MINUS:
            say("prices a stated amount less than another officer under method {!r}, not {!r}".format(
                pay.get("method"), TIER_REFERENCE_METHOD_MINUS))
        if canonical_key(node.get("name")) != canonical_key(node_name):
            say("is now called {!r}, not {!r}, the name its row was written against".format(node.get("name"), node_name))
        if identification.get("kind") != "reviewed_row" or str(identification.get("nodeName") or "") != node_name:
            say("does not identify itself as the reviewed row for {!r}".format(node_name))
        if identification.get("statuteIdentifies"):
            say("quotes an identifying sentence on a row that has none")
        if str(pay.get("office") or "") != office:
            say("names office {!r}; the row is {!r}".format(pay.get("office"), office))
        if "${:,}".format(minus) not in sentence:
            say("mirrors a sentence that does not print the {} it subtracts".format("${:,}".format(minus)))
        if not isinstance(arithmetic, dict):
            say("prices a post {} below the {}'s without publishing the arithmetic".format("${:,}".format(minus), ref_office))
        referenced = pay.get("referencedOfficer") if isinstance(pay.get("referencedOfficer"), dict) else {}
        if str(referenced.get("nodeId") or "") != ref_id:
            say("names {!r} as the officer it is computed from; its row names {!r}".format(referenced.get("nodeId"), ref_id))
        ref_base = EXECUTIVE_SCHEDULE_RATES.get(level)
        # The base must be on the published graph: the referenced officer's
        # own block, at exactly the level's rate. A subtraction whose base was
        # displaced, renamed or withdrawn is a figure computed from nothing.
        if node_by_id is None:
            say("cannot be checked against the {}'s own published block".format(ref_office))
        else:
            ref_node = node_by_id.get(ref_id)
            ref_block = ref_node.get(TIER_REFERENCE_FIELD) if isinstance(ref_node, dict) else None
            if not isinstance(ref_block, dict):
                say("is computed from the {}'s figure, and {!r} publishes none".format(ref_office, ref_id))
            elif ref_block.get("amount") != ref_base or ref_block.get("arithmetic") is not None:
                say("is computed from {!r}, which publishes {!r}, not {}'s rate".format(
                    ref_id, ref_block.get("amount"), level))
        operative_sources = {fixture, ref_fixture}
        via_ref = TIER_REFERENCE_VIA.get(ref_id)
        if via_ref is not None:
            operative_sources.add(via_ref[1])
        expected_documents = len(operative_sources) + 1
        quoted = " ".join(str(d.get("quote") or "") for d in (pay.get("documents") or []) if isinstance(d, dict))
        if ref_sentence not in quoted:
            say("does not quote the sentence of {} that sets the {}'s pay it is computed from".format(ref_citation, ref_office))
        if via_ref is not None and " … ".join(via_ref[2]) not in quoted:
            say("does not quote {}, the second statute the {}'s level rests on".format(via_ref[0], ref_office))
    elif instrument_row is not None:
        # An instrument the Code prints outside its sections (a Reorganization
        # Plan, a chamber's pay order): keyed by id, the sentence re-read from
        # that one instrument, the instrument named, dated and attributed as
        # printed, and -- for a pay order -- the later-order caution.
        node_name, office, citation, instrument_id, subsection, level, sentence, definition = instrument_row
        percent = 0
        fixture = None
        if str(pay.get("method") or "") != TIER_REFERENCE_METHOD:
            say("prices an instrument row under method {!r}, not {!r}".format(pay.get("method"), TIER_REFERENCE_METHOD))
        if canonical_key(node.get("name")) != canonical_key(node_name):
            say("is now called {!r}, not {!r}, the name its row was written against".format(node.get("name"), node_name))
        if identification.get("kind") != "reviewed_row" or str(identification.get("nodeName") or "") != node_name:
            say("does not identify itself as the reviewed row for {!r}".format(node_name))
        if str(pay.get("office") or "") != office or str(identification.get("office") or "") != office:
            say("names office {!r}; the row is {!r}".format(pay.get("office"), office))
        if arithmetic is not None:
            say("carries arithmetic on a row whose instrument states the level's rate outright")
        if identification.get("statuteIdentifies"):
            say("quotes an identifying sentence on a row that has none")
        if definition is not None:
            if str(identification.get("instrumentDefines") or "") != definition:
                say("prices from {}'s defined term without quoting the instrument's own definition".format(citation))
            else:
                problem = notes_quote_problem(instrument_id, definition)
                if problem is not None:
                    say("rests on a definition {}: {}".format(citation, problem))
        elif identification.get("instrumentDefines"):
            say("quotes a definition on a row whose instrument needs none")
        notes_instrument_block_violations(pay.get("instrument"), instrument_id, "its pay", say)
        caution = notes_instrument_caution(instrument_id)
        instrument_documents = [d for d in (pay.get("documents") or []) if isinstance(d, dict)
                                and str(d.get("instrumentName") or "") == NOTES_INSTRUMENTS[instrument_id][3]]
        if len(instrument_documents) != 1:
            say("does not list {} among its documents by name".format(citation))
        else:
            if str(instrument_documents[0].get("citation") or "") != "{}, {}".format(citation, subsection):
                say("cites the instrument as {!r}, not {!r}".format(
                    instrument_documents[0].get("citation"), "{}, {}".format(citation, subsection)))
            if caution is not None and str(instrument_documents[0].get("laterOrderCaution") or "") != caution:
                say("lists {} as a document without the caution that a later order may have changed it".format(citation))
        expected_documents = 2
    elif row is not None:
        # A seventh element is the percentage the row's statute adds to the
        # level's rate (42 U.S.C. 12651c(b): "plus 3 percent", the Inspector
        # General Act's shape on a reviewed row); absent, the statute states
        # the level's rate outright and the block may carry no arithmetic.
        node_name, office, citation, fixture, level, sentence = row[:6]
        percent = int(row[6]) if len(row) > 6 else 0
        via = TIER_REFERENCE_VIA.get(node_id)
        expected_method = (TIER_REFERENCE_METHOD_PERCENT if percent
                           else TIER_REFERENCE_METHOD_VIA if via is not None else TIER_REFERENCE_METHOD)
        if str(pay.get("method") or "") != expected_method:
            say("prices a reviewed row under method {!r}, not {!r}".format(pay.get("method"), expected_method))
        if canonical_key(node.get("name")) != canonical_key(node_name):
            say("is now called {!r}, not {!r}, the name its row was written against".format(node.get("name"), node_name))
        if identification.get("kind") != "reviewed_row" or str(identification.get("nodeName") or "") != node_name:
            say("does not identify itself as the reviewed row for {!r}".format(node_name))
        if arithmetic is not None and not percent:
            say("carries arithmetic on a row whose statute states the level's rate outright")
        if percent and not isinstance(arithmetic, dict):
            say("prices a reviewed row whose statute adds {} percent without publishing the arithmetic".format(percent))
        if str(pay.get("office") or "") != office:
            say("names office {!r}; the row is {!r}".format(pay.get("office"), office))
        identifies = TIER_REFERENCE_IDENTIFICATIONS.get(node_id)
        if identifies is not None:
            # A stamped title: the block must carry the section's own sentence
            # naming the office under it, and the section must still print it.
            if str(identification.get("statuteIdentifies") or "") != identifies:
                say("prices a stamped title without quoting the sentence of {} that names the office under it".format(citation))
            elif identifies not in uscode_operative_text(US_CODE_BASIS_FIXTURE_DIR / fixture):
                say("rests on an identifying sentence {} no longer prints in its operative text".format(citation))
            if str(identification.get("office") or "") != office:
                say("identifies the office as {!r}; the row is {!r}".format(identification.get("office"), office))
        elif identification.get("statuteIdentifies"):
            say("quotes an identifying sentence on a row that has none")
        expected_documents = 2
        if node_id in TIER_REFERENCE_COMPOSED_ROWS:
            # 9517(a) prices "each Commissioner" of centers it does not name;
            # the block must carry 9511(c)(3), which does, and quote it as the
            # committed section prints it now.
            comp_citation, comp_fixture, comp_sentence = TIER_REFERENCE_IES_COMPOSITION
            comp_operative = uscode_operative_text(US_CODE_BASIS_FIXTURE_DIR / comp_fixture)
            if comp_sentence not in comp_operative:
                say("rests on a composing sentence {} no longer prints in its operative text".format(comp_citation))
            composing = [d for d in (pay.get("documents") or []) if isinstance(d, dict)
                         and str(d.get("citation") or "") == comp_citation]
            if len(composing) != 1 or str(composing[0].get("quote") or "") != comp_sentence:
                say("prices a Commissioner from 9517(a)'s class sentence without quoting {} as its third document".format(comp_citation))
            expected_documents = 3
        if via is not None:
            # A chain: the middle statute's sentence must ride as its own
            # document, quoted as the committed section prints it now.
            via_citation, via_fixture, via_parts = via
            via_operative = uscode_operative_text(US_CODE_BASIS_FIXTURE_DIR / via_fixture)
            if any(part not in via_operative for part in via_parts):
                say("rests on a sentence {} no longer prints in its operative text".format(via_citation))
            middle = [d for d in (pay.get("documents") or []) if isinstance(d, dict)
                      and str(d.get("citation") or "") == via_citation]
            if len(middle) != 1 or str(middle[0].get("quote") or "") != " … ".join(via_parts):
                say("reaches its level through {} without quoting it as a document".format(via_citation))
            if str(pay.get("viaStatute") or "") != via_citation:
                say("names {!r} as its second statute; the row's is {!r}".format(pay.get("viaStatute"), via_citation))
            expected_documents = 3
        elif pay.get("viaStatute"):
            say("names a second statute on a row that reaches its level directly")
    else:
        citation, fixture, level, percent, sentence, est_citation, est_fixture, definition = TIER_REFERENCE_IG_RULE
        if canonical_key(node.get("name")) != canonical_key(TIER_REFERENCE_IG_TITLE):
            say("carries the Inspector General Act's rate but is named {!r}".format(node.get("name")))
            return out
        if str(pay.get("method") or "") != TIER_REFERENCE_METHOD_PERCENT:
            say("prices an Inspector General under method {!r}, not {!r}".format(pay.get("method"), TIER_REFERENCE_METHOD_PERCENT))
        establishments = tier_reference_establishments(uscode_operative_text(US_CODE_BASIS_FIXTURE_DIR / est_fixture))
        if not establishments:
            say("rests on 5 U.S.C. 401(1)'s establishment list, which this gate cannot read from the committed section")
        keys = {canonical_key(name): name for name in establishments}
        parent_key = canonical_key(tree_parent_name or "")
        if not tree_parent_name or parent_key not in keys:
            say("sits under {!r}, which 5 U.S.C. 401(1) does not list as an establishment".format(tree_parent_name))
        elif str(identification.get("establishment") or "") != keys[parent_key]:
            say("names establishment {!r}; its organisation in the tree is 5 U.S.C. 401(1)'s {!r}".format(
                identification.get("establishment"), keys[parent_key]))
        if identification.get("kind") != "establishment_listed_in_5_usc_401":
            say("does not identify itself as an establishment's Inspector General")
        if canonical_key(identification.get("organisationName")) != parent_key:
            say("records its organisation as {!r}; the tree gives it {!r}".format(
                identification.get("organisationName"), tree_parent_name))
        definition_text = uscode_operative_text(US_CODE_BASIS_FIXTURE_DIR / est_fixture)
        if definition not in definition_text:
            say("rests on a definition 5 U.S.C. 401 no longer prints in its operative text")
        if not isinstance(arithmetic, dict):
            say("prices an Inspector General without publishing the arithmetic 403(e) requires")
        expected_documents = 3

    if str(pay.get("statute") or "") != citation:
        say("cites {!r}; this block's statute is {!r}".format(pay.get("statute"), citation))
    if str(pay.get("statuteQuote") or "") != sentence:
        say("quotes a sentence that is not the one {} prints for this rule".format(citation))
    if instrument_id is not None:
        problem = notes_quote_problem(instrument_id, sentence)
        if problem is not None:
            say("rests on {}: {}".format(citation, problem))
    else:
        operative = uscode_operative_text(US_CODE_BASIS_FIXTURE_DIR / fixture)
        if not operative:
            say("cites {!r}, whose operative text this gate cannot separate from its notes".format(fixture))
        elif sentence not in operative:
            say("rests on a sentence {} does not print in its operative text".format(citation))
    if str(pay.get("level") or "") != level:
        say("prices level {!r}; {} names {!r}".format(pay.get("level"), citation, level))
    if pay.get("percent") != percent:
        say("applies {!r} percent; {} states {!r}".format(pay.get("percent"), citation, percent))
    base = EXECUTIVE_SCHEDULE_RATES.get(level)
    if base is None:
        expected_amount = None
    elif minus is not None:
        expected_amount = round(base - minus, 2)
    else:
        expected_amount = round(base * (100 + percent) / 100.0, 2)
    amount = pay.get("amount")
    if base is None:
        say("prices level {!r}, which the mirrored table does not have".format(level))
    elif isinstance(amount, bool) or not isinstance(amount, (int, float)):
        say("publishes {!r} as a rate of basic pay".format(amount))
    elif abs(float(amount) - expected_amount) > 0.005:
        if minus is not None:
            say("publishes {:,.2f}; level {} at {:,.0f} less ${:,} is {:,.2f}".format(
                float(amount), level, base, minus, expected_amount))
        else:
            say("publishes {:,.2f}; level {} at {:,.0f} plus {} percent is {:,.2f}".format(
                float(amount), level, base, percent, expected_amount))
    if base is not None:
        if pay.get("levelAmount") != base or str(pay.get("levelRateText") or "") != "${:,.0f}".format(base):
            say("states the level's rate as {!r}; the table prints {!r}".format(pay.get("levelRateText"), "${:,.0f}".format(base)))
        printed = "${:,.0f}".format(expected_amount) if float(expected_amount).is_integer() else "${:,.2f}".format(expected_amount)
        if str(pay.get("rateText") or "") != printed:
            say("prints the rate as {!r}; the computation gives {!r}".format(pay.get("rateText"), printed))
        derivation = str(pay.get("derivation") or "")
        if sentence not in derivation or "${:,.0f}".format(base) not in derivation:
            say("publishes a derivation that does not carry both the statute's sentence and the table's figure")
        if isinstance(arithmetic, dict) and minus is not None:
            if arithmetic.get("operation") != "minus_dollars":
                say("publishes arithmetic that is not 'minus_dollars'")
            if (isinstance(arithmetic.get("minusDollars"), bool) or arithmetic.get("minusDollars") != minus
                    or str(arithmetic.get("minusDollarsText") or "") != "${:,}".format(minus)):
                say("subtracts {!r}; {} states {}".format(arithmetic.get("minusDollars"), citation, "${:,}".format(minus)))
            if arithmetic.get("percent") not in (None, 0):
                say("publishes a percentage on a subtraction")
            if arithmetic.get("baseAmount") != base or str(arithmetic.get("baseText") or "") != "${:,.0f}".format(base):
                say("computes from a base that is not the referenced officer's level {} rate".format(level))
            if str(arithmetic.get("baseNodeId") or "") != minus_row[5]:
                say("computes from {!r}'s figure; its row names {!r}".format(arithmetic.get("baseNodeId"), minus_row[5]))
            if arithmetic.get("result") != expected_amount or arithmetic.get("result") != amount:
                say("publishes a computed result that is not the base less the statute's amount, or not the amount published")
            if not str(arithmetic.get("note") or "").strip():
                say("publishes arithmetic without a sentence saying no document prints the result")
            if "${:,}".format(minus) not in derivation:
                say("publishes a derivation that does not carry the amount the statute subtracts")
        elif isinstance(arithmetic, dict):
            if arithmetic.get("operation") != "plus_percent" or arithmetic.get("percent") != percent:
                say("publishes arithmetic that is not 'plus {} percent'".format(percent))
            if arithmetic.get("baseAmount") != base or str(arithmetic.get("baseText") or "") != "${:,.0f}".format(base):
                say("computes from a base that is not the table's rate for level {}".format(level))
            if arithmetic.get("result") != expected_amount or arithmetic.get("result") != amount:
                say("publishes a computed result that is not the base plus the percentage, or not the amount published")
            if not str(arithmetic.get("note") or "").strip():
                say("publishes arithmetic without a sentence saying no document prints the result")
    if str(pay.get("table") or "") != EXECUTIVE_SCHEDULE_TABLE:
        say("cites table {!r}, not {!r}".format(pay.get("table"), EXECUTIVE_SCHEDULE_TABLE))
    if str(pay.get("effective") or "") != EXECUTIVE_SCHEDULE_EFFECTIVE:
        say("dates the rate {!r}, not {!r}".format(pay.get("effective"), EXECUTIVE_SCHEDULE_EFFECTIVE))
    if str(pay.get("tableUrl") or "") != TIER_REFERENCE_TABLE_URL:
        say("cites {!r} as the table, not the one this pipeline reads".format(pay.get("tableUrl")))

    documents = pay.get("documents")
    if not isinstance(documents, list) or len(documents) != expected_documents:
        say("names {!r} documents, not {}".format(len(documents) if isinstance(documents, list) else documents, expected_documents))
        documents = []
    urls = []
    for document in documents:
        if not isinstance(document, dict):
            say("publishes a document entry that is not a record")
            continue
        url = str(document.get("url") or "")
        urls.append(url)
        if not url.startswith("https://"):
            say("names a supporting document with no https citation ({!r})".format(url))
        if not re.fullmatch(r"[0-9a-f]{64}", str(document.get("documentSha256") or "")):
            say("names a supporting document with no digest")
        if not str(document.get("quote") or "").strip():
            say("names a supporting document it quotes nothing from")
        if not str(document.get("role") or "").strip():
            say("names a supporting document without saying what it supplies")
        if document.get("statesTheFigure"):
            say("claims a supporting document states the figure; none of them does")
    if len(set(urls)) != len(urls):
        # One document is one entry: two sentences of one section (the CBO
        # Deputy's and the Director's) ride in one entry, so the entry count
        # is the count of distinct documents the percentage is computed from.
        say("lists one document more than once")
    if urls and not any(is_us_code_document_url(url) for url in urls):
        say("publishes a tier-reference figure with no statute behind it")
    if urls and TIER_REFERENCE_TABLE_URL not in urls:
        say("publishes a tier-reference figure with no OPM table behind it")
    if urls and str(pay.get("url") or "") not in urls:
        say("cites {!r} as its statute, which its own document list does not name".format(pay.get("url")))
    if urls and not is_us_code_document_url(pay.get("url")):
        say("cites a statute on a host this pipeline does not read the Code from")
    for url in urls:
        if url != TIER_REFERENCE_TABLE_URL and not is_us_code_document_url(url):
            say("names a document on {!r}, a host this pipeline does not read the Code from".format(url))

    verification = pay.get("verification")
    if not isinstance(verification, dict):
        say("publishes a tier-reference figure with no statement of how many documents verify it")
    else:
        count = verification.get("documents")
        if count != len(documents) or not isinstance(count, int) or isinstance(count, bool):
            say("says {!r} documents verify it and lists {}".format(count, len(documents)))
        elif verification.get("percent") != DERIVED_PAY_STRENGTH_BY_COUNT.get(count):
            say("publishes {!r}% for {} documents; this project's own scale gives {!r}%".format(
                verification.get("percent"), count, DERIVED_PAY_STRENGTH_BY_COUNT.get(count)))
        if verification.get("documentsStatingTheFigure") != 0:
            say("claims {!r} of its documents state the figure; none of them does".format(
                verification.get("documentsStatingTheFigure")))
        if not str(verification.get("scale") or "").strip():
            say("publishes a percentage without saying what scale it is on")
        if not str(verification.get("caution") or "").strip():
            say("publishes a percentage with no sentence saying what it does not measure")

    if str(pay.get("scopeMatch") or "") != "proxy":
        say("claims scope {!r}; a figure set by reference to a level is never more than a proxy".format(pay.get("scopeMatch")))
    if str(pay.get("financialEvidenceStatus") or "") != "partial":
        say("grades a tier-reference rate {!r}, not 'partial'".format(pay.get("financialEvidenceStatus")))
    checked = str(pay.get("checkedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a tier-reference rate without a past retrieval date ({!r})".format(checked))
    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official"):
        say("carries a tier-reference rate and a measured cost status {!r}".format(node.get("cost_status")))
    method = str(pay.get("method") or "")
    if method and str(node.get("verificationMethod") or "") == method:
        say("verifies its own existence with a pay figure")
    if method and str(node.get("placementMethod") or "") == method:
        say("places itself with a pay figure")
    for source_url in node.get("sourceUrls") or []:
        text = str(source_url)
        if is_us_code_document_url(text) or TIER_REFERENCE_TABLE_URL == text:
            say("counts a pay document among the sources that it exists")
    for other in ("positionStatutoryPay", "positionPayRate", "positionSchedulePay", "positionDerivedPay"):
        if isinstance(node.get(other), dict):
            say("carries a tier-reference rate beside {}; two figures for one post".format(other))
    return out


# Military basic pay: Schedule 8 of the annual pay-adjustment order, which the
# note to 5 U.S.C. 5332 reproduces beside Schedules 5-7, prints the uniformed
# services' basic pay BY THE MONTH. Two routes, both mirrored here from
# military_pay.py and pinned equal to it by tests/test_military_pay_gate.py:
# a post whose GRADE a section of Title 10 or 14 fixes in so many words
# (joined to 37 U.S.C. 201(a)(1), which assigns "General" and "Admiral" to pay
# grade O-10, and to the O-10 row, flat at $18,999.90 across every populated
# column), and a post the schedule's own enlisted footnote NAMES at a stated
# monthly rate. No document states the annual figure: it is the monthly rate
# times twelve, arithmetic the block carries in the open, and the gate
# recomputes it from the figure it re-parses out of the committed bytes with
# its own reader, importing nothing from the module it checks.
MILITARY_PAY_FIELD = "positionMilitaryPay"
MILITARY_PAY_SOURCE = "military_basic_pay_schedule"
MILITARY_PAY_METHOD_GRADE = "grade_fixed_by_statute_joined_to_37_usc_201_and_schedule_8_monthly_basic_pay"
MILITARY_PAY_METHOD_NAMED = "post_named_in_schedule_8_footnote_at_a_stated_monthly_rate"
MILITARY_PAY_KIND_GRADE = "grade_fixed_by_statute"
MILITARY_PAY_KIND_NAMED = "named_in_footnote"
MILITARY_PAY_OPERATION = "monthly_times_12"
MILITARY_PAY_FACTOR = 12
MILITARY_PAY_GRADE = "O-10"
MILITARY_ENLISTED_PAY_GRADE = "E-9"
#: The committed note to 5 U.S.C. 5332 (the same bytes Schedules 5-7 are read
#: from) and the statute that assigns a grade word to a pay grade.
MILITARY_SCHEDULE_FIXTURE = US_CODE_BASIS_FIXTURE_DIR / "pay_schedules_5_usc_5332.html"
MILITARY_MAPPING_FIXTURE = "military_pay_grades_37_usc_201_govinfo2024.html"
MILITARY_MAPPING_CITATION = "37 U.S.C. 201(a)(1)"
MILITARY_MAPPING_SECTION = "37 U.S.C. 201"
MILITARY_SPACE_FORCE_MAPPING_CITATION = "37 U.S.C. 201(a)(2)"
#: The row of 201(a)(1)'s table as the publisher's operative text prints it:
#: an en dash and a U+2060 word joiner between the "O" and the "10".
MILITARY_MAPPING_ROW = "O–⁠10 General Admiral"
#: 201(a)(2), quoted on the two Space Force rows: their officers take the Air
#: Force's equivalent grade for the purpose of computing basic pay.
MILITARY_SPACE_FORCE_SENTENCE = (
    "For the purpose of computing their basic pay, commissioned officers of the Space Force are assigned "
    "to the pay grades in the table in paragraph (1) by grade or rank in the Air Force that is equivalent "
    "to the grade or rank in which such officers are serving in the Space Force."
)
MILITARY_SCHEDULE_NUMBER = "8"
MILITARY_SCHEDULE_TITLE = "Pay of the Uniformed Services"
MILITARY_SCHEDULE_PART_HEADING = "part i-monthly basic pay"
MILITARY_SCHEDULE_SECOND_BLOCK_HEAD = ("Over 20", "Over 22", "Over 24", "Over 26", "Over 28", "Over 30",
                                       "Over 32", "Over 34", "Over 36", "Over 38", "Over 40")
MILITARY_FOOTNOTE_OPEN = "For noncommissioned officers serving as "
MILITARY_FOOTNOTE_RATE_RE = re.compile(r"basic pay for this grade is (\$[\d,]+\.\d{2}) per month")
MILITARY_CAP_FOOTNOTE_OPEN = "Basic pay is limited to the rate of basic pay for level II of the Executive Schedule"
MILITARY_CAP_RATE_RE = re.compile(r"which is (\$[\d,]+\.\d{2}) per month")
#: node id -> (node name the row was written against, office, citation,
#: fixture, the statute's own grade word, the pay grade 201(a)(1) assigns it,
#: the grade sentence the section's operative text prints, the sentence of the
#: same section naming the office where the grade sentence says only "The
#: Chief of Staff" (else None), whether the row is a Space Force post).
#: Mirrors military_pay.GRADE_PROVISIONS by node id.
MILITARY_GRADE_ROWS = {
    "exec-dept-defense-jcs-chairman-of-the-joint-chiefs-of-staff-cjcs": (
        "Chairman of the Joint Chiefs of Staff (CJCS)", "Chairman of the Joint Chiefs of Staff",
        "10 U.S.C. 152(c)", "jcs_10_usc_152_govinfo2024.html", "general or admiral", "O-10",
        "The Chairman, while so serving, holds the grade of general or, in the case of the Navy, admiral, "
        "and outranks all other officers of the armed forces.",
        None, False,
    ),
    "exec-dept-defense-jcs-vice-chairman-of-the-joint-chiefs-of-staff-vcjcs": (
        "Vice Chairman of the Joint Chiefs of Staff (VCJCS)", "Vice Chairman of the Joint Chiefs of Staff",
        "10 U.S.C. 154(f)", "jcs_10_usc_154_govinfo2024.html", "general or admiral", "O-10",
        "The Vice Chairman, while so serving, holds the grade of general or, in the case of an officer of "
        "the Navy, admiral and outranks all other officers of the armed forces except the Chairman.",
        None, False,
    ),
    "exec-dept-defense-jcs-national-guard-bureau-chief": (
        "National Guard Bureau Chief", "Chief of the National Guard Bureau",
        "10 U.S.C. 10502(e)(1)", "ngb_10_usc_10502_govinfo2024.html", "general", "O-10",
        "The Chief of the National Guard Bureau shall be appointed to serve in the grade of general.",
        None, False,
    ),
    "exec-dept-defense-army-chief-of-staff-of-the-army-4-star-general": (
        "Chief of Staff of the Army (4-star General)", "Chief of Staff of the Army",
        "10 U.S.C. 7033(b)", "army_10_usc_7033_govinfo2024.html", "general", "O-10",
        "The Chief of Staff, while so serving, has the grade of general without vacating his permanent grade.",
        "There is a Chief of Staff of the Army", False,
    ),
    "exec-dept-defense-army-vice-chief-of-staff-of-the-army": (
        "Vice Chief of Staff of the Army", "Vice Chief of Staff of the Army",
        "10 U.S.C. 7034(b)", "army_10_usc_7034_govinfo2024.html", "general", "O-10",
        "The Vice Chief of Staff of the Army, while so serving, has the grade of general without vacating "
        "his permanent grade.",
        None, False,
    ),
    "exec-dept-defense-navy-chief-of-naval-operations-4-star-admiral": (
        "Chief of Naval Operations (4-star Admiral)", "Chief of Naval Operations",
        "10 U.S.C. 8033(b)", "navy_10_usc_8033_govinfo2024.html", "admiral", "O-10",
        "The Chief of Naval Operations, while so serving, has the grade of admiral without vacating his "
        "permanent grade.",
        None, False,
    ),
    "exec-dept-defense-navy-vice-chief-of-naval-operations": (
        "Vice Chief of Naval Operations", "Vice Chief of Naval Operations",
        "10 U.S.C. 8035(b)", "navy_10_usc_8035_govinfo2024.html", "admiral", "O-10",
        "The Vice Chief of Naval Operations, while so serving, has the grade of admiral without vacating "
        "his permanent grade.",
        None, False,
    ),
    "exec-dept-defense-marines-commandant-of-the-marine-corps-4-star-general": (
        "Commandant of the Marine Corps (4-star General)", "Commandant of the Marine Corps",
        "10 U.S.C. 8043(b)", "marines_10_usc_8043_govinfo2024.html", "general", "O-10",
        "The Commandant of the Marine Corps, while so serving, has the grade of general without vacating "
        "his permanent grade.",
        None, False,
    ),
    "exec-dept-defense-marines-assistant-commandant-of-the-marine-corps": (
        "Assistant Commandant of the Marine Corps", "Assistant Commandant of the Marine Corps",
        "10 U.S.C. 8044(b)", "marines_10_usc_8044_govinfo2024.html", "general", "O-10",
        "The Assistant Commandant of the Marine Corps, while so serving, has the grade of general without "
        "vacating his permanent grade.",
        None, False,
    ),
    "exec-dept-defense-af-chief-of-staff-of-the-air-force-4-star-general": (
        "Chief of Staff of the Air Force (4-star General)", "Chief of Staff of the Air Force",
        "10 U.S.C. 9033(b)", "af_10_usc_9033_govinfo2024.html", "general", "O-10",
        "The Chief of Staff, while so serving, has the grade of general without vacating his permanent grade.",
        "There is a Chief of Staff of the Air Force", False,
    ),
    "exec-dept-defense-af-vice-chief-of-staff": (
        "Vice Chief of Staff", "Vice Chief of Staff of the Air Force",
        "10 U.S.C. 9034(b)", "af_10_usc_9034_govinfo2024.html", "general", "O-10",
        "The Vice Chief of Staff of the Air Force, while so serving, has the grade of general without "
        "vacating his permanent grade.",
        None, False,
    ),
    "exec-dept-defense-sf-chief-of-space-operations-4-star-general": (
        "Chief of Space Operations (4-star General)", "Chief of Space Operations",
        "10 U.S.C. 9082(b)", "sf_10_usc_9082_govinfo2024.html", "general", "O-10",
        "The Chief, while so serving, has the grade of general without vacating the permanent grade of "
        "the officer.",
        "There is a Chief of Space Operations", True,
    ),
    "exec-dept-defense-sf-vice-chief-of-space-operations": (
        "Vice Chief of Space Operations", "Vice Chief of Space Operations",
        "10 U.S.C. 9083(b)", "sf_10_usc_9083_govinfo2024.html", "general", "O-10",
        "The Vice Chief of Space Operations, while so serving, has the grade of general without vacating "
        "the permanent grade of the officer.",
        None, True,
    ),
    "exec-dept-dhs-uscg-commandant-of-the-coast-guard-4-star-admiral": (
        "Commandant of the Coast Guard (4-star Admiral)", "Commandant of the Coast Guard",
        "14 U.S.C. 302", "uscg_14_usc_302_govinfo2024.html", "admiral", "O-10",
        "The Commandant while so serving shall have the grade of admiral.",
        "one Commandant for a period of four years, who may be reappointed for further periods of four years, "
        "who shall act as Chief of the Coast Guard",
        False,
    ),
    "exec-dept-dhs-uscg-vice-commandant": (
        "Vice Commandant", "Vice Commandant of the Coast Guard",
        "14 U.S.C. 304", "uscg_14_usc_304_govinfo2024.html", "admiral", "O-10",
        "The Vice Commandant shall, while so serving, have the grade of admiral with pay and allowances of that grade.",
        None, False,
    ),
    "exec-dept-defense-cocom-ussocom-commander-ccdr-ussocom": (
        "Commander (CCDR), USSOCOM", "Commander of the United States Special Operations Command",
        "10 U.S.C. 167(c)", "socom_10_usc_167_govinfo2024.html", "general or admiral", "O-10",
        "The commander of the special operations command shall hold the grade of general or, in the case "
        "of an officer of the Navy, admiral while serving in that position, without vacating his permanent "
        "grade.",
        None, False,
    ),
    "exec-dept-defense-cocom-uscybercom-commander-ccdr-uscybercom": (
        "Commander (CCDR), USCYBERCOM", "Commander of the United States Cyber Command",
        "10 U.S.C. 167b(c)", "cybercom_10_usc_167b_govinfo2024.html", "general or admiral", "O-10",
        "The Commander of the United States Cyber Command shall hold the grade of general or, in the case "
        "of an officer of the Navy, admiral while serving in that position, without vacating that "
        "officer's permanent grade.",
        None, False,
    ),
}
#: The one printed item of the enlisted footnote that names two offices at
#: once: "<title> of the Navy or Coast Guard" is read as "<title> of the Navy"
#: and "<title> of the Coast Guard". Mirrors military_pay._NAVY_OR_COAST_GUARD.
MILITARY_FOOTNOTE_ITEM_RULE = re.compile(r"^(?P<title>.+) of the Navy or Coast Guard$")
#: Posts this pipeline deliberately does not price from Schedule 8, each with
#: the reason military_pay.NOT_PRICED records; a block on any of them is
#: refused outright. (The Space Force's generic "Senior Enlisted Advisor"
#: sat here until 2026-10-07, when the owner's rename to the footnote's own
#: "Chief Master Sergeant of the Space Force" let the footnote route price it
#: by equality.) The NGA
#: Director (10 U.S.C. 441(b)(3) fixes a grade only IF an officer holds the
#: post, a fact about a person); the nine combatant commanders whose grade no
#: statute fixes (10 U.S.C. 164 fixes none; 601(a) names no post; the
#: schedule's footnote names them only under the Level II CEILING); and the
#: Joint Chiefs of Staff grouping's second node for each service chief and
#: the Commandant of the Coast Guard, since one salary on two nodes is the
#: rule the Vice President's Senate-leadership node set.
MILITARY_NOT_PRICED_NODE_IDS = frozenset({
    "exec-dept-defense-agency-nga-director-national-geospatial-intelligence-agency-nga",
    "exec-dept-defense-cocom-usafricom-commander-ccdr-usafricom",
    "exec-dept-defense-cocom-uscentcom-commander-ccdr-uscentcom",
    "exec-dept-defense-cocom-useucom-commander-ccdr-useucom",
    "exec-dept-defense-cocom-usindopacom-commander-ccdr-usindopacom",
    "exec-dept-defense-cocom-usnorthcom-commander-ccdr-usnorthcom",
    "exec-dept-defense-cocom-ussouthcom-commander-ccdr-ussouthcom",
    "exec-dept-defense-cocom-usspacecom-commander-ccdr-usspacecom",
    "exec-dept-defense-cocom-usstratcom-commander-ccdr-usstratcom",
    "exec-dept-defense-cocom-ustranscom-commander-ccdr-ustranscom",
    "exec-dept-defense-jcs-chief-of-staff-of-the-army",
    "exec-dept-defense-jcs-chief-of-naval-operations",
    "exec-dept-defense-jcs-commandant-of-the-marine-corps",
    "exec-dept-defense-jcs-chief-of-staff-of-the-air-force",
    "exec-dept-defense-jcs-chief-of-space-operations",
    "exec-dept-defense-jcs-commandant-of-the-coast-guard",
    # The thirteenth research batch's leads whose grade no section fixes
    # (2026-10-08): 14 U.S.C. 305 designates Coast Guard vice admirals and
    # names no Area Commander; 10 U.S.C. 7038, 10506 and 8084 appoint the
    # reserve and National Guard heads "from general officers" and fix no grade.
    "exec-dept-dhs-uscg-commander-atlantic-area",
    "exec-dept-dhs-uscg-commander-pacific-area",
    "exec-dept-defense-army-chief-army-reserve",
    "exec-dept-defense-army-chief-army-national-guard",
    "exec-dept-defense-marines-commanding-general-marine-corps-reserve",
})
_MILITARY_GRADE_LABEL_RE = re.compile(r"^([OWE])[–-]⁠?(\d+E?)$")
_MILITARY_MARK_RE = re.compile(r"^\d$")
_MILITARY_MONEY_RE = re.compile(r"^(\$?)([0-9]{1,3}(?:,[0-9]{3})*\.[0-9]{2})$")
_MILITARY_EFFECTIVE_RE = re.compile(r"^\(Effective January 1, (\d{4})\)$")
_MILITARY_SCHEDULE_CACHE = {}


def military_footnote_titles(items):
    """Each printed item of the enlisted footnote as the office or offices it
    names: {"title", "printedItem"} per office, the Navy-or-Coast-Guard item
    read as two under MILITARY_FOOTNOTE_ITEM_RULE."""
    titles = []
    for item in items:
        match = MILITARY_FOOTNOTE_ITEM_RULE.match(item)
        if match:
            titles.append({"title": "{} of the Navy".format(match.group("title")), "printedItem": item})
            titles.append({"title": "{} of the Coast Guard".format(match.group("title")), "printedItem": item})
        else:
            titles.append({"title": item, "printedItem": item})
    return titles


def _military_grade_key(line):
    """"O–⁠10" -> "O-10"; "E–9" -> "E-9"; anything else -> None."""
    match = _MILITARY_GRADE_LABEL_RE.match(line)
    return "{}-{}".format(match.group(1), match.group(2)) if match else None


def _military_block_rows(lines, start):
    """The rows of one years-of-service block from the line after its last
    column header: a grade label, zero or more single-digit footnote marks,
    then the money cells, until a line that is none of those. Returns
    ({grade: row}, index stopped at); a grade printed twice in one block (the
    enlisted table's E-1) is keyed with its marks the second time."""
    rows = {}
    cursor = start
    while cursor < len(lines):
        grade = _military_grade_key(lines[cursor])
        if grade is None:
            break
        printed_label = lines[cursor]
        cursor += 1
        marks = []
        while cursor < len(lines) and _MILITARY_MARK_RE.match(lines[cursor]) and _military_grade_key(lines[cursor]) is None:
            marks.append(lines[cursor])
            cursor += 1
        figures = []
        while cursor < len(lines):
            money = _MILITARY_MONEY_RE.match(lines[cursor])
            if money is None:
                break
            figures.append({"printed": lines[cursor], "amountRaw": money.group(2), "marked": money.group(1) == "$"})
            cursor += 1
        key = grade if grade not in rows else "{}/{}".format(grade, "+".join(marks) or "unmarked")
        if key in rows:
            return None, cursor
        raws = {figure["amountRaw"] for figure in figures}
        rows[key] = {
            "grade": grade,
            "label": printed_label,
            "marks": marks,
            "figures": figures,
            "populated": len(figures),
            "flat": len(figures) > 0 and len(raws) == 1,
            "amountRaw": figures[0]["amountRaw"] if len(figures) > 0 and len(raws) == 1 else None,
            "rowText": " ".join([printed_label] + marks + [figure["printed"] for figure in figures]),
        }
    return rows, cursor


def military_schedule_8(path=MILITARY_SCHEDULE_FIXTURE):
    """Schedule 8 of the committed note to 5 U.S.C. 5332, read with this
    file's own reader and memoised: the digest recomputed from the bytes and
    compared with the .meta.json, the schedule's heading, title, effective
    line and part heading located, the officer table's Over 20 block parsed
    for its O-10 row (and the first block checked to print nothing for it),
    the enlisted footnote naming the senior enlisted advisers with its monthly
    figure and its printed items, and the officer table's Level II ceiling
    footnote with its own figure. Returns {"error": ...} rather than guessing
    at a reshaped page.
    """
    import html as _html
    import hashlib as _hashlib

    key = str(path)
    if key in _MILITARY_SCHEDULE_CACHE:
        return _MILITARY_SCHEDULE_CACHE[key]

    def fail(reason):
        result = {"error": reason}
        _MILITARY_SCHEDULE_CACHE[key] = result
        return result

    fixture = Path(path)
    meta_path = fixture.with_name(fixture.name + ".meta.json")
    try:
        raw = fixture.read_bytes()
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return fail("the committed note or its .meta.json cannot be read ({})".format(error))
    digest = _hashlib.sha256(raw).hexdigest()
    recorded = str(meta.get("sha256") or "").lower()
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw.decode("utf-8", errors="replace"))
    text = _html.unescape(re.sub(r"<[^>]+>", "\n", text))
    lines = [line.strip() for line in text.split("\n") if line.strip()]

    heads = [i for i, line in enumerate(lines)
             if line == "Schedule" and i + 4 < len(lines) and lines[i + 1] == MILITARY_SCHEDULE_NUMBER]
    if len(heads) != 1:
        return fail("the note prints the Schedule 8 heading {} times, not once".format(len(heads)))
    start = heads[0]
    if lines[start + 2] != MILITARY_SCHEDULE_TITLE:
        return fail("Schedule 8 is titled {!r}".format(lines[start + 2]))
    effective_match = _MILITARY_EFFECTIVE_RE.match(lines[start + 3])
    if effective_match is None:
        return fail("Schedule 8 is not followed by its effective line but by {!r}".format(lines[start + 3]))
    if lines[start + 4] != MILITARY_SCHEDULE_PART_HEADING:
        return fail("Schedule 8's first part is headed {!r}".format(lines[start + 4]))
    ends = [i for i in range(start + 4, len(lines) - 1) if lines[i] == "Schedule" and lines[i + 1] == "9"]
    stop = ends[0] if ends else len(lines)

    def find(label_text, begin):
        for index in range(begin, stop):
            if lines[index] == label_text:
                return index
        return None

    def both_blocks(section_heading):
        section = find(section_heading, start)
        if section is None:
            return None, None, None, "Schedule 8 prints no {!r} table".format(section_heading)
        over_18 = find("Over 18", section)
        over_20 = find("Over 20", section)
        if over_18 is None or over_20 is None or over_20 < over_18:
            return None, None, None, "{}'s year columns are not where this reader expects them".format(section_heading)
        first_rows, _ = _military_block_rows(lines, over_18 + 1)
        head = tuple(lines[over_20: over_20 + len(MILITARY_SCHEDULE_SECOND_BLOCK_HEAD)])
        if head != MILITARY_SCHEDULE_SECOND_BLOCK_HEAD:
            return None, None, None, "{}'s second block is headed {!r}".format(section_heading, head)
        second_rows, second_end = _military_block_rows(lines, over_20 + len(MILITARY_SCHEDULE_SECOND_BLOCK_HEAD))
        if first_rows is None or second_rows is None:
            return None, None, None, "{} prints a pay grade three times in one block".format(section_heading)
        return first_rows, second_rows, second_end, None

    officer_first, officer_second, officer_end, error = both_blocks("Commissioned Officers")
    if error:
        return fail(error)
    o10 = officer_second.get(MILITARY_PAY_GRADE)
    o10_first = officer_first.get(MILITARY_PAY_GRADE)
    if o10 is None:
        return fail("Schedule 8 prints no O-10 row in the Over 20 through Over 40 block")
    o10_flat = bool(o10["flat"] and o10_first is not None and o10_first["populated"] == 0
                    and o10["populated"] == len(MILITARY_SCHEDULE_SECOND_BLOCK_HEAD))
    cap_text = next((lines[i] for i in range(officer_end, stop) if lines[i].startswith(MILITARY_CAP_FOOTNOTE_OPEN)), None)
    if cap_text is None:
        return fail("Schedule 8's officer table carries no Level II ceiling footnote")
    cap_rate = MILITARY_CAP_RATE_RE.search(cap_text)
    if cap_rate is None:
        return fail("the Level II ceiling footnote prints no monthly figure")

    enlisted_first, enlisted_second, enlisted_end, error = both_blocks("Enlisted Members")
    if error:
        return fail(error)
    footnote_text = next((lines[i] for i in range(enlisted_end, stop) if lines[i].startswith(MILITARY_FOOTNOTE_OPEN)), None)
    if footnote_text is None:
        return fail("Schedule 8's enlisted table carries no footnote naming the senior enlisted advisers")
    footnote_rate = MILITARY_FOOTNOTE_RATE_RE.search(footnote_text)
    if footnote_rate is None:
        return fail("the senior enlisted advisers' footnote prints no monthly figure")
    body = footnote_text[len(MILITARY_FOOTNOTE_OPEN):]
    cut = body.find(", basic pay for this grade is")
    if cut < 0:
        return fail("the enlisted footnote no longer states a rate 'for this grade'")
    items = []
    for item in body[:cut].split(","):
        item = item.strip()
        if item.startswith("or "):
            item = item[3:].strip()
        if item:
            items.append(item)
    e9 = enlisted_second.get(MILITARY_ENLISTED_PAY_GRADE)
    result = {
        "sha256": digest,
        "recordedSha256": recorded,
        "digestMatches": bool(recorded) and digest == recorded,
        "url": str(meta.get("url") or ""),
        "fetchedAt": str(meta.get("fetched_at") or ""),
        "effective": lines[start + 3],
        "year": effective_match.group(1),
        "title": MILITARY_SCHEDULE_TITLE,
        "partHeading": MILITARY_SCHEDULE_PART_HEADING,
        "o10": {
            "label": o10["label"],
            "marks": list(o10["marks"]),
            "figures": [figure["printed"] for figure in o10["figures"]],
            "allMarked": all(figure["marked"] for figure in o10["figures"]),
            "populated": o10["populated"],
            "firstBlockPopulated": o10_first["populated"] if o10_first else None,
            "flat": o10_flat,
            "amountRaw": o10["amountRaw"] if o10_flat else None,
            "rowText": o10["rowText"],
        },
        "footnote": {
            "text": footnote_text,
            "amountAsPrinted": footnote_rate.group(1),
            "amountRaw": footnote_rate.group(1)[1:],
            "items": items,
            "titles": military_footnote_titles(items),
            # The footnote is the enlisted table's footnote 1, the mark the
            # E-9 row carries; "E-9" is published only when that still holds.
            "grade": MILITARY_ENLISTED_PAY_GRADE if e9 is not None and e9["marks"] == ["1"] else None,
        },
        "cap": {
            "text": cap_text,
            "amountAsPrinted": cap_rate.group(1),
            "amountRaw": cap_rate.group(1)[1:],
        },
    }
    _MILITARY_SCHEDULE_CACHE[key] = result
    return result


def _military_section_of(citation):
    """"10 U.S.C. 167b(c)" -> "10 U.S.C. 167b", the form us_code_url_names_section takes."""
    match = re.match(r"^(\d+ U\.S\.C\. \d+[A-Za-z]?(?:-\d+)?)", str(citation or ""))
    return match.group(1) if match else ""


def military_pay_violations(node, pay, today, label, tree_parent_name=None):
    """Everything that must be true of a military basic-pay figure.

    Two routes, one field. A GRADE row is mirrored by node id: the node must
    still carry the name the row was written against, the block must name the
    row's office, citation, grade word and pay grade, quote the grade sentence
    (and the office sentence where the row has one) the section's OPERATIVE
    text prints now, quote 37 U.S.C. 201(a)(1)'s own O-10 row as the operative
    text prints it (and 201(a)(2)'s Space Force sentence on a Space Force
    row), and carry the monthly figure this gate re-parses from the O-10 row
    of the committed note. A FOOTNOTE post must be named, by canonical
    equality, by a title the re-parsed footnote lists, quote the footnote
    verbatim and carry its figure. Both routes publish twelve times the
    monthly figure, with the arithmetic in the open and recomputed here, and
    neither may claim that any document states the annual figure.
    """
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(pay, dict):
        say("{} {!r} is not a record".format(MILITARY_PAY_FIELD, pay))
        return out
    type_text = str(node.get("type") or "").casefold()
    if not any(word in type_text for word in ("position", "role", "office holder")):
        say("carries a military basic-pay figure but is a {!r}, not a post".format(node.get("type")))
    out.extend(holders_violations(node, pay, MILITARY_PAY_FIELD, label))
    if str(pay.get("source") or "") != MILITARY_PAY_SOURCE:
        say("prices from source {!r}, which this pipeline does not produce for military basic pay".format(pay.get("source")))
        return out
    node_id = str(node.get("id") or "")
    if node_id in MILITARY_NOT_PRICED_NODE_IDS:
        say("is a post this pipeline deliberately does not price from Schedule 8 (military_pay.NOT_PRICED), and carries a figure from it")
        return out

    schedule = military_schedule_8()
    if schedule.get("error"):
        say("rests on Schedule 8, which this gate cannot read from the committed note: {}".format(schedule["error"]))
        return out
    if not schedule["digestMatches"]:
        say("rests on a committed note whose bytes do not match the digest its fetch recorded")
    identification = pay.get("identification") if isinstance(pay.get("identification"), dict) else {}
    kind = str(identification.get("kind") or "")
    monthly = pay.get("monthly") if isinstance(pay.get("monthly"), dict) else {}
    arithmetic = pay.get("arithmetic") if isinstance(pay.get("arithmetic"), dict) else None
    monthly_raw = str(monthly.get("amountRaw") or "")
    documents = pay.get("documents")
    mapping_operative = uscode_operative_text(US_CODE_BASIS_FIXTURE_DIR / MILITARY_MAPPING_FIXTURE)
    section_citation = None

    if kind == MILITARY_PAY_KIND_GRADE:
        expected_method = MILITARY_PAY_METHOD_GRADE
        expected_documents = 3
        row = MILITARY_GRADE_ROWS.get(node_id)
        if row is None:
            say("carries a grade a statute fixes but is not one of the reviewed grade rows this gate mirrors")
        else:
            node_name, office, citation, fixture, grade_word, pay_grade, quote, office_quote, space_force = row
            section_citation = citation
            if canonical_key(node.get("name")) != canonical_key(node_name):
                say("is now called {!r}, not {!r}, the name its grade row was written against".format(node.get("name"), node_name))
            if str(identification.get("nodeName") or "") != node_name:
                say("does not identify itself as the grade row for {!r}".format(node_name))
            if str(pay.get("office") or "") != office or str(identification.get("office") or "") != office:
                say("names office {!r}; the row is {!r}".format(pay.get("office"), office))
            if str(pay.get("statute") or "") != citation:
                say("cites {!r}; this row's statute is {!r}".format(pay.get("statute"), citation))
            if str(pay.get("grade") or "") != grade_word or str(identification.get("grade") or "") != grade_word:
                say("states grade {!r}; {} says {!r}".format(pay.get("grade"), citation, grade_word))
            if pay_grade != MILITARY_PAY_GRADE or str(pay.get("payGrade") or "") != pay_grade \
                    or str(identification.get("payGrade") or "") != pay_grade:
                say("prices pay grade {!r}; the grade {} fixes is 37 U.S.C. 201(a)(1)'s {}".format(
                    pay.get("payGrade"), citation, MILITARY_PAY_GRADE))
            if str(pay.get("statuteQuote") or "") != quote or str(identification.get("statuteQuote") or "") != quote:
                say("quotes a grade sentence that is not the one {} prints for this post".format(citation))
            operative = uscode_operative_text(US_CODE_BASIS_FIXTURE_DIR / fixture)
            if not operative:
                say("cites {!r}, whose operative text this gate cannot separate from its notes".format(fixture))
            else:
                if quote not in operative:
                    say("rests on a grade sentence {} does not print in its operative text".format(citation))
                if office_quote and office_quote not in operative:
                    say("rests on an office sentence {} does not print in its operative text".format(citation))
            if office_quote:
                if str(identification.get("officeQuote") or "") != office_quote:
                    say("does not quote the sentence of {} that names the office the grade sentence calls only by its post".format(citation))
            elif identification.get("officeQuote"):
                say("quotes an office sentence on a row that has none")
            if str(identification.get("mappingCitation") or "") != MILITARY_MAPPING_CITATION \
                    or str(identification.get("mappingQuote") or "") != MILITARY_MAPPING_ROW:
                say("does not quote {}'s own row assigning the grade to pay grade {}".format(MILITARY_MAPPING_CITATION, MILITARY_PAY_GRADE))
            if space_force:
                if str(identification.get("spaceForceMapping") or "") != MILITARY_SPACE_FORCE_SENTENCE:
                    say("is a Space Force post and does not quote {}'s sentence assigning its officers the Air Force's equivalent grade".format(
                        MILITARY_SPACE_FORCE_MAPPING_CITATION))
                if MILITARY_SPACE_FORCE_SENTENCE not in mapping_operative:
                    say("rests on a Space Force sentence 37 U.S.C. 201 does not print in its operative text")
            elif identification.get("spaceForceMapping"):
                say("quotes the Space Force sentence on a post that is not one")
            expected_digest = fixture_digest(US_CODE_BASIS_FIXTURE_DIR / fixture)
            grade_documents = [d for d in (documents or []) if isinstance(d, dict) and str(d.get("citation") or "") == citation]
            if len(grade_documents) != 1:
                say("names {} documents citing {}, not one".format(len(grade_documents), citation))
            elif expected_digest and str(grade_documents[0].get("documentSha256") or "").lower() != expected_digest:
                say("cites {} under a digest that is not the committed section's".format(citation))
        if not mapping_operative:
            say("rests on 37 U.S.C. 201, whose operative text this gate cannot separate from its notes")
        elif MILITARY_MAPPING_ROW not in mapping_operative:
            say("rests on an O-10 row 37 U.S.C. 201(a)(1) does not print in its operative text")
        mapping_digest = fixture_digest(US_CODE_BASIS_FIXTURE_DIR / MILITARY_MAPPING_FIXTURE)
        mapping_documents = [d for d in (documents or []) if isinstance(d, dict)
                             and str(d.get("citation") or "") in (MILITARY_MAPPING_CITATION, MILITARY_SPACE_FORCE_MAPPING_CITATION)]
        if len(mapping_documents) != 1:
            say("names {} documents citing 37 U.S.C. 201, not one".format(len(mapping_documents)))
        elif mapping_digest and str(mapping_documents[0].get("documentSha256") or "").lower() != mapping_digest:
            say("cites 37 U.S.C. 201 under a digest that is not the committed section's")
        o10 = schedule["o10"]
        if not o10["flat"]:
            say("rests on Schedule 8's O-10 row, which this gate does not read as one figure in every populated column with nothing in the first block")
        elif monthly_raw != o10["amountRaw"]:
            say("states a monthly figure of {!r}; Schedule 8's O-10 row prints {!r}".format(monthly_raw, o10["amountRaw"]))
        if str(pay.get("payGradeAsPrinted") or "") != o10["label"]:
            say("prints the pay grade as {!r}; the schedule prints {!r}".format(pay.get("payGradeAsPrinted"), o10["label"]))
        schedule_row = pay.get("scheduleRow") if isinstance(pay.get("scheduleRow"), dict) else {}
        if str(schedule_row.get("rowText") or "") != o10["rowText"]:
            say("quotes an O-10 row that is not the one Schedule 8 prints")
        if pay.get("footnote") is not None:
            say("carries the enlisted footnote on a grade row")
    elif kind == MILITARY_PAY_KIND_NAMED:
        expected_method = MILITARY_PAY_METHOD_NAMED
        expected_documents = 1
        footnote = schedule["footnote"]
        node_key = canonical_key(node.get("name"))
        matches = [entry for entry in footnote["titles"] if canonical_key(entry["title"]) == node_key]
        if len(matches) != 1:
            say("is named {!r}, which Schedule 8's enlisted footnote does not list as a title ({} match(es))".format(node.get("name"), len(matches)))
        else:
            entry = matches[0]
            if str(identification.get("title") or "") != entry["title"] or str(pay.get("office") or "") != entry["title"]:
                say("names office {!r}; the footnote's title for this post is {!r}".format(pay.get("office"), entry["title"]))
            if str(identification.get("printedItem") or "") != entry["printedItem"]:
                say("quotes printed item {!r}; the footnote names this post in {!r}".format(identification.get("printedItem"), entry["printedItem"]))
            if identification.get("readsTwoOffices") is not (entry["printedItem"] != entry["title"]):
                say("misstates whether its printed item names two offices")
            block = pay.get("footnote") if isinstance(pay.get("footnote"), dict) else {}
            if str(block.get("printedItem") or "") != entry["printedItem"] or str(block.get("title") or "") != entry["title"]:
                say("publishes a footnote block naming another item or title than the one that names it")
        if str(identification.get("printedItem") or "") not in footnote["items"]:
            say("quotes a printed item the enlisted footnote does not carry")
        block = pay.get("footnote") if isinstance(pay.get("footnote"), dict) else {}
        if str(block.get("text") or "") != footnote["text"]:
            say("quotes an enlisted footnote that is not the one Schedule 8 prints")
        if str(block.get("monthlyAsPrinted") or "") != footnote["amountAsPrinted"]:
            say("prints the footnote's figure as {!r}; the footnote prints {!r}".format(block.get("monthlyAsPrinted"), footnote["amountAsPrinted"]))
        if monthly_raw != footnote["amountRaw"]:
            say("states a monthly figure of {!r}; the footnote prints {!r}".format(monthly_raw, footnote["amountRaw"]))
        if footnote["grade"] is None:
            say("rests on an enlisted footnote this gate cannot tie to the E-9 row's mark")
        elif str(pay.get("payGrade") or "") != footnote["grade"] or str(identification.get("grade") or "") != footnote["grade"]:
            say("files the footnote's rate under pay grade {!r}; the footnote is the {} row's".format(pay.get("payGrade"), footnote["grade"]))
        if pay.get("scheduleRow") is not None:
            say("carries an officer row on a footnote post")
    else:
        say("identifies its route as {!r}, which is neither a grade a statute fixes nor a post the footnote names".format(kind))
        return out

    if str(pay.get("method") or "") != expected_method:
        say("prices a {} record under method {!r}, not {!r}".format(kind, pay.get("method"), expected_method))

    # Both routes: the monthly figure, the arithmetic, the annual figure.
    try:
        monthly_amount = float(monthly_raw.replace(",", "")) if monthly_raw else None
    except ValueError:
        monthly_amount = None
    if monthly_amount is None or not _MILITARY_MONEY_RE.match(monthly_raw):
        say("publishes a monthly figure {!r} that is not a printed money figure".format(monthly_raw))
    else:
        if monthly.get("amount") != monthly_amount:
            say("states monthly amount {!r} beside the printed {!r}".format(monthly.get("amount"), monthly_raw))
        if str(monthly.get("text") or "") != "${} per month".format(monthly_raw):
            say("words the monthly figure as {!r}, not as the schedule's '${} per month'".format(monthly.get("text"), monthly_raw))
    expected_annual = round(monthly_amount * MILITARY_PAY_FACTOR, 2) if monthly_amount is not None else None
    amount = pay.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        say("publishes {!r} as a rate of basic pay".format(amount))
    else:
        if monthly_amount is not None and abs(float(amount) - monthly_amount) < 0.005:
            say("publishes the monthly figure {:,.2f} as the annual rate".format(float(amount)))
        if expected_annual is not None and abs(float(amount) - expected_annual) > 0.005:
            say("publishes {:,.2f}; ${} a month times twelve is {:,.2f}".format(float(amount), monthly_raw, expected_annual))
    if arithmetic is None:
        say("publishes an annual figure without the arithmetic that turned a monthly rate into it")
    else:
        if arithmetic.get("operation") != MILITARY_PAY_OPERATION:
            say("publishes arithmetic that is not 'monthly times 12' ({!r})".format(arithmetic.get("operation")))
        if arithmetic.get("factor") != MILITARY_PAY_FACTOR:
            say("multiplies the monthly rate by {!r}, not twelve".format(arithmetic.get("factor")))
        if str(arithmetic.get("baseAmountRaw") or "") != monthly_raw or (
                monthly_amount is not None and arithmetic.get("baseAmount") != monthly_amount):
            say("computes from a base that is not the monthly figure it states")
        if str(arithmetic.get("baseText") or "") != "${} per month".format(monthly_raw):
            say("words its base as {!r}, not as the schedule's monthly figure".format(arithmetic.get("baseText")))
        if expected_annual is not None and (arithmetic.get("result") != expected_annual or arithmetic.get("result") != amount):
            say("publishes a computed result that is not the monthly figure times twelve, or not the amount published")
        if expected_annual is not None and str(arithmetic.get("resultText") or "") != "${:,.2f}".format(expected_annual):
            say("prints the result as {!r}; the computation gives {!r}".format(arithmetic.get("resultText"), "${:,.2f}".format(expected_annual)))
        if not str(arithmetic.get("note") or "").strip():
            say("publishes arithmetic without a sentence saying no document prints the result")
    if expected_annual is not None and str(pay.get("rateText") or "") != "${:,.2f}".format(expected_annual):
        say("prints the rate as {!r}; the computation gives {!r}".format(pay.get("rateText"), "${:,.2f}".format(expected_annual)))
    derivation = str(pay.get("derivation") or "")
    if monthly_raw and ("${} × {} = ".format(monthly_raw, MILITARY_PAY_FACTOR) not in derivation
                        or (expected_annual is not None and "${:,.2f}".format(expected_annual) not in derivation)):
        say("publishes a derivation that does not carry the monthly figure, the factor and the result")

    # The schedule as cited, and the Level II ceiling footnote the block
    # quotes beside the row -- verbatim, and printing its own figure.
    schedule_block = pay.get("schedule") if isinstance(pay.get("schedule"), dict) else {}
    if str(schedule_block.get("effective") or "") != schedule["effective"] or str(schedule_block.get("year") or "") != schedule["year"]:
        say("dates the schedule {!r}, not {!r}".format(schedule_block.get("effective"), schedule["effective"]))
    if str(pay.get("effective") or "") != "{}-01-01".format(schedule["year"]):
        say("dates the rate {!r}, not {}-01-01".format(pay.get("effective"), schedule["year"]))
    if str(pay.get("scheduleUrl") or "") != schedule["url"]:
        say("cites {!r} as the schedule, not the committed note's own URL".format(pay.get("scheduleUrl")))
    cap = pay.get("capFootnote") if isinstance(pay.get("capFootnote"), dict) else {}
    if str(cap.get("text") or "") != schedule["cap"]["text"]:
        say("quotes a Level II ceiling footnote that is not the one Schedule 8 prints")
    elif schedule["cap"]["amountAsPrinted"] not in str(cap.get("text") or ""):
        say("quotes a ceiling footnote that does not print its own figure {}".format(schedule["cap"]["amountAsPrinted"]))
    if str(cap.get("monthlyAsPrinted") or "") != schedule["cap"]["amountAsPrinted"]:
        say("states the ceiling as {!r}; the footnote prints {!r}".format(cap.get("monthlyAsPrinted"), schedule["cap"]["amountAsPrinted"]))
    if not str(cap.get("note") or "").strip():
        say("quotes the ceiling footnote without the sentence recording that it and the row differ")

    # Documents: the statute (grade route), 37 U.S.C. 201 (grade route) and the
    # note; exactly as many distinct URLs as the route rests on, none of them
    # claiming to state the annual figure.
    if not isinstance(documents, list) or len(documents) != expected_documents:
        say("names {!r} documents, not {}".format(len(documents) if isinstance(documents, list) else documents, expected_documents))
        documents = []
    urls = []
    for document in documents:
        if not isinstance(document, dict):
            say("publishes a document entry that is not a record")
            continue
        url = str(document.get("url") or "")
        if url not in urls:
            urls.append(url)
        if not url.startswith("https://"):
            say("names a supporting document with no https citation ({!r})".format(url))
        if not re.fullmatch(r"[0-9a-f]{64}", str(document.get("documentSha256") or "")):
            say("names a supporting document with no digest")
        if not str(document.get("quote") or "").strip():
            say("names a supporting document it quotes nothing from")
        if not str(document.get("role") or "").strip():
            say("names a supporting document without saying what it supplies")
        if document.get("statesTheFigure"):
            say("claims a supporting document states the annual figure; none of them does")
        if url == schedule["url"] and str(document.get("documentSha256") or "").lower() != schedule["sha256"]:
            say("cites the note under a digest that is not the committed file's")
    if documents and len(urls) != expected_documents:
        say("names {} distinct document URLs, not {}".format(len(urls), expected_documents))
    if documents and schedule["url"] not in urls:
        say("publishes a Schedule 8 figure with no citation of the note that prints the schedule")
    if documents and kind == MILITARY_PAY_KIND_GRADE:
        if section_citation and not any(us_code_url_names_section(url, _military_section_of(section_citation)) for url in urls):
            say("publishes a grade a statute fixes with no document addressing {}".format(_military_section_of(section_citation)))
        if not any(us_code_url_names_section(url, MILITARY_MAPPING_SECTION) for url in urls):
            say("publishes a grade joined to a pay grade with no document addressing 37 U.S.C. 201")
        if section_citation and str(pay.get("url") or "") not in urls:
            say("cites {!r} as its statute, which its own document list does not name".format(pay.get("url")))
    if documents and kind == MILITARY_PAY_KIND_NAMED and str(pay.get("url") or "") != schedule["url"]:
        say("cites {!r} as its source, not the note that prints the footnote".format(pay.get("url")))
    for url in urls:
        if url != schedule["url"] and not is_us_code_document_url(url):
            say("names a document on {!r}, a host this pipeline does not read the Code from".format(url))

    verification = pay.get("verification")
    if not isinstance(verification, dict):
        say("publishes a military basic-pay figure with no statement of how many documents verify it")
    else:
        count = verification.get("documents")
        if count != expected_documents or not isinstance(count, int) or isinstance(count, bool):
            say("says {!r} documents verify it and rests on {}".format(count, expected_documents))
        elif verification.get("percent") != DERIVED_PAY_STRENGTH_BY_COUNT.get(count):
            say("publishes {!r}% for {} documents; this project's own scale gives {!r}%".format(
                verification.get("percent"), count, DERIVED_PAY_STRENGTH_BY_COUNT.get(count)))
        if verification.get("documentsStatingTheFigure") != 0:
            say("claims {!r} of its documents state the annual figure; none of them does".format(
                verification.get("documentsStatingTheFigure")))
        if not str(verification.get("scale") or "").strip():
            say("publishes a percentage without saying what scale it is on")
        if not str(verification.get("caution") or "").strip():
            say("publishes a percentage with no sentence saying what it does not measure")

    if str(pay.get("scopeMatch") or "") != "proxy":
        say("claims scope {!r}; a grade's or a footnote's monthly rate times twelve is never more than a proxy".format(pay.get("scopeMatch")))
    if str(pay.get("financialEvidenceStatus") or "") != "partial":
        say("grades a military basic-pay figure {!r}, not 'partial'".format(pay.get("financialEvidenceStatus")))
    checked = str(pay.get("checkedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a military basic-pay figure without a past retrieval date ({!r})".format(checked))
    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official"):
        say("carries a military basic-pay figure and a measured cost status {!r}".format(node.get("cost_status")))
    method = str(pay.get("method") or "")
    if method and str(node.get("verificationMethod") or "") == method:
        say("verifies its own existence with a pay figure")
    if method and str(node.get("placementMethod") or "") == method:
        say("places itself with a pay figure")
    for source_url in node.get("sourceUrls") or []:
        if is_us_code_document_url(str(source_url)):
            say("counts a pay document among the sources that it exists")
    for other in ("positionStatutoryPay", "positionPayRate", "positionGradePay", "positionSchedulePay",
                  "positionDerivedPay", "positionTierReferencePay", "positionTierPay",
                  "positionCurrentPay", "positionReportedPay"):
        if isinstance(node.get(other), dict):
            say("carries a military basic-pay figure beside {}; two figures for one post".format(other))
    return out


def derived_pay_violations(node, pay, today, label):
    """Everything that must be true of a figure NO document states.

    This is the only pay block in the project whose number is a join rather
    than a quotation, so it gets two checks no other block needs: the record
    must name BOTH documents and neither may claim to state the figure, and
    the published percentage must be exactly what the mirrored scale gives
    for the count of documents actually listed. A block that said "2
    documents, 95%" would be inventing a scale, and one that said "2
    documents" while listing one would be inventing a document.

    The third is the one this whole module exists for: the sentence the
    statute prints now, checked against the node's own id. 38 U.S.C. 7253's
    page carries its repealed subsection beneath the law, and the repealed
    text puts this court's chief judge at a different tier.
    """
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(pay, dict):
        say("positionDerivedPay {!r} is not a record".format(pay))
        return out

    type_text = str(node.get("type") or "").casefold()
    if not any(word in type_text for word in ("position", "role", "office holder")):
        say("carries a derived rate of basic pay but is a {!r}, not a post".format(node.get("type")))
    out.extend(holders_violations(node, pay, "positionDerivedPay", label))

    if str(pay.get("source") or "") != DERIVED_PAY_SOURCE:
        say("prices from source {!r}, which this pipeline does not produce for a derived rate".format(pay.get("source")))
        return out
    if str(pay.get("method") or "") != DERIVED_PAY_METHOD:
        say("claims method {!r}, not {!r}".format(pay.get("method"), DERIVED_PAY_METHOD))

    node_id = str(node.get("id") or "")
    provision = DERIVED_PAY_PROVISIONS.get(node_id)
    if provision is None:
        say("carries a derived rate on a node this pipeline has no parity provision for")
        return out
    citation, tier, sentence = provision[:3]
    via = provision[3] if len(provision) > 3 else None
    if str(pay.get("statute") or "") != citation:
        say("cites {!r}; this node's parity provision is {!r}".format(pay.get("statute"), citation))
    quoted_statute = str(pay.get("statuteQuote") or "")
    if quoted_statute != sentence:
        say("quotes a parity sentence that is not the one {} prints now".format(citation))
    if str(pay.get("seatTier") or "") != tier:
        say("prices tier {!r}; {} names {!r}".format(pay.get("seatTier"), citation, tier))

    # The repealed text, refused wherever it appears in this block.
    blob = " ".join(
        str(value) for key, value in pay.items() if key != "documents" and isinstance(value, str)
    )
    documents = pay.get("documents")
    if isinstance(documents, list):
        for document in documents:
            if isinstance(document, dict):
                blob += " " + str(document.get("quote") or "")
    if DERIVED_PAY_REPEALED_TEXT in blob:
        say("quotes 38 U.S.C. 7253's REPEALED subsection, which the page prints beneath the law")

    tier_amount = JUDICIAL_COMPENSATION_TIERS.get(tier)
    percent_of = DERIVED_PAY_PERCENT_OF.get(node_id)
    arithmetic = pay.get("arithmetic")
    if tier_amount is None:
        expected = None
    elif percent_of is not None:
        expected = round(tier_amount * percent_of / 100.0, 2)
    else:
        expected = tier_amount
    amount = pay.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        say("publishes {!r} as a derived rate of basic pay".format(amount))
    elif expected is None:
        say("prices tier {!r}, which the mirrored table does not have".format(tier))
    elif abs(float(amount) - expected) > 0.005:
        if percent_of is not None:
            say("publishes {:,.2f} as {} percent of {!r}, which is {:,.2f}".format(
                float(amount), percent_of, tier, expected))
        else:
            say("publishes {:,.2f} for {!r}, which the table pays {:,.2f}".format(float(amount), tier, expected))
    if expected is not None:
        printed = "${:,.2f}".format(expected) if abs(expected - round(expected)) > 0.005 else "${:,.0f}".format(expected)
        tier_printed = "${:,.0f}".format(tier_amount)
        if str(pay.get("rateText") or "") != printed:
            say("prints the rate as {!r}; {} gives {!r}".format(
                pay.get("rateText"), "the arithmetic" if percent_of is not None else "the table", printed))
        derivation = str(pay.get("derivation") or "")
        if printed not in derivation or sentence not in derivation:
            say("publishes a derivation that does not carry both the statute's sentence and the figure")
        if percent_of is not None and tier_printed not in derivation:
            say("publishes a derivation that does not carry the table's own figure the percentage is taken of")

    # A percentage row carries its arithmetic in the open; a parity row
    # carries none. The block's own percentage is the mirrored one, its base
    # is the table's figure for the tier, and its result is the figure it
    # publishes.
    if percent_of is None:
        if arithmetic is not None or pay.get("percentOf") is not None:
            say("publishes arithmetic on a parity provision that pays the tier's rate itself")
    else:
        if pay.get("percentOf") != percent_of:
            say("claims {!r} percent of the tier; {} says {}".format(pay.get("percentOf"), citation, percent_of))
        if not isinstance(arithmetic, dict):
            say("publishes a percentage of a tier without showing the arithmetic")
        else:
            if str(arithmetic.get("operation") or "") != "percent_of":
                say("shows arithmetic of kind {!r}, not 'percent_of'".format(arithmetic.get("operation")))
            if arithmetic.get("percent") != percent_of:
                say("shows {!r} percent in its arithmetic; {} says {}".format(
                    arithmetic.get("percent"), citation, percent_of))
            base = arithmetic.get("baseAmount")
            if isinstance(base, bool) or not isinstance(base, (int, float)) or tier_amount is None \
                    or abs(float(base) - tier_amount) > 0.005:
                say("takes its percentage of {!r}, not the table's {!r} for {!r}".format(base, tier_amount, tier))
            if str(arithmetic.get("baseTier") or "") != tier:
                say("names {!r} as the tier its percentage is taken of, not {!r}".format(arithmetic.get("baseTier"), tier))
            result = arithmetic.get("result")
            if isinstance(result, bool) or not isinstance(result, (int, float)) or expected is None \
                    or abs(float(result) - expected) > 0.005 or (isinstance(amount, (int, float))
                                                                  and abs(float(result) - float(amount)) > 0.005):
                say("shows a result ({!r}) that is not the percentage of the base, or not the figure it publishes".format(result))
            if not str(arithmetic.get("note") or "").strip():
                say("shows arithmetic without saying that no document prints the result")
        scope = str(pay.get("amountScope") or "")
        if "{} percent".format(percent_of) not in scope:
            say("scopes the figure as {!r}, which does not say it is {} percent of the tier".format(scope, percent_of))

    # A statute that states a CEILING (28 U.S.C. 634(a), "up to" 92 percent)
    # prices nothing on its own; the row rests on the compensation page's own
    # sentence saying what the Judicial Conference fixed under it. That
    # sentence is mirrored by node id, must be on the block with the reading
    # in words, and is re-found in the committed page's bytes -- never copied
    # off the block. Every other row must carry no such basis: a ceiling
    # reading on a provision that states a rate is an unreviewed claim.
    ceiling_sentence = DERIVED_PAY_CEILING_BASIS.get(node_id)
    ceiling_basis = pay.get("ceilingBasis")
    if ceiling_sentence is None:
        if ceiling_basis:
            say("carries a ceilingBasis block on a provision that states the rate itself, not a ceiling")
    elif not isinstance(ceiling_basis, dict):
        say("rests on a statutory ceiling ({}) without the compensation page's sentence that resolves it".format(citation))
    else:
        if str(ceiling_basis.get("quote") or "") != ceiling_sentence:
            say("quotes a ceiling-basis sentence that is not the one the Judicial Compensation page prints")
        elif ceiling_sentence not in derived_pay_table_text():
            say("rests on a sentence the committed Judicial Compensation page does not print")
        if not str(ceiling_basis.get("reading") or "").strip():
            say("publishes a ceiling-basis sentence without saying in words how the ceiling is read")
        if str(ceiling_basis.get("url") or "") != DERIVED_PAY_TABLE_URL:
            say("cites {!r} for its ceiling-basis sentence, not the compensation page this pipeline reads".format(
                ceiling_basis.get("url")))
        if ceiling_basis.get("statuteStatesACeiling") is not True:
            say("publishes a ceiling-basis block that does not say the statute states a ceiling")
        if ceiling_sentence not in str(pay.get("derivation") or ""):
            say("publishes a derivation that does not carry the compensation page's sentence the ceiling is read through")
        if "up to" not in str(pay.get("statuteQuote") or ""):
            say("rests on a ceiling-basis sentence while quoting a statute that states no ceiling")

    if str(pay.get("year") or "") != JUDICIAL_COMPENSATION_YEAR:
        say("prices year {!r}, not {!r}".format(pay.get("year"), JUDICIAL_COMPENSATION_YEAR))
    if str(pay.get("effective") or "") != "{}-01-01".format(JUDICIAL_COMPENSATION_YEAR):
        say("dates the rate {!r}, not {!r}".format(
            pay.get("effective"), "{}-01-01".format(JUDICIAL_COMPENSATION_YEAR)))

    # Every document -- two, or three on a chain -- and none of them
    # claiming to state the figure.
    expected_documents = 3 if via else 2
    if via:
        via_citation, via_sentence = via
        if str(pay.get("viaStatute") or "") != via_citation or str(pay.get("viaQuote") or "") != via_sentence:
            say("prices through {} without quoting the sentence it prints now".format(via_citation))
        middle = [d for d in (documents if isinstance(documents, list) else []) if isinstance(d, dict)
                  and str(d.get("citation") or "") == via_citation]
        if len(middle) != 1 or str(middle[0].get("quote") or "") != via_sentence:
            say("names a chain through {} that its own document list does not carry".format(via_citation))
    elif pay.get("viaStatute") or pay.get("viaQuote"):
        say("claims a chain through {!r} that this node's provision does not make".format(pay.get("viaStatute")))
    if not isinstance(documents, list) or len(documents) != expected_documents:
        say("publishes a derived figure naming {!r} documents, not {}".format(
            len(documents) if isinstance(documents, list) else documents,
            "three" if expected_documents == 3 else "two"))
        documents = []
    urls = []
    for document in documents:
        if not isinstance(document, dict):
            say("publishes a document entry that is not a record")
            continue
        url = str(document.get("url") or "")
        urls.append(url)
        if not url.startswith("https://"):
            say("names a supporting document with no https citation ({!r})".format(url))
        if not re.fullmatch(r"[0-9a-f]{64}", str(document.get("documentSha256") or "")):
            say("names a supporting document with no digest")
        if not str(document.get("quote") or "").strip():
            say("names a supporting document it quotes nothing from")
        if not str(document.get("role") or "").strip():
            say("names a supporting document without saying what it supplies")
        if document.get("statesTheFigure"):
            say("claims a supporting document states the figure; neither of them does")
    if urls and not any(is_us_code_document_url(url) for url in urls):
        say("publishes a derived figure with no parity provision behind it")
    for url in urls:
        if url != DERIVED_PAY_TABLE_URL and not is_us_code_document_url(url):
            say("cites a statute on {!r}, a host this pipeline does not read the Code from".format(url))
    if urls and DERIVED_PAY_TABLE_URL not in urls:
        say("publishes a derived figure with no compensation table behind it")
    if urls and str(pay.get("url") or "") not in urls:
        say("cites {!r} as its statute, which its own document list does not name".format(pay.get("url")))
    if str(pay.get("tableUrl") or "") != DERIVED_PAY_TABLE_URL:
        say("cites {!r} as the compensation table, not the one this pipeline reads".format(pay.get("tableUrl")))

    verification = pay.get("verification")
    if not isinstance(verification, dict):
        say("publishes a derived figure with no statement of how many documents verify it")
    else:
        count = verification.get("documents")
        if count != len(documents) or not isinstance(count, int) or isinstance(count, bool):
            say("says {!r} documents verify it and lists {}".format(count, len(documents)))
        elif verification.get("percent") != DERIVED_PAY_STRENGTH_BY_COUNT.get(count):
            say("publishes {!r}% for {} documents; this project's own scale gives {!r}%".format(
                verification.get("percent"), count, DERIVED_PAY_STRENGTH_BY_COUNT.get(count)))
        if verification.get("documentsStatingTheFigure") != 0:
            say("claims {!r} of its documents state the figure; none of them does".format(
                verification.get("documentsStatingTheFigure")))
        if not str(verification.get("scale") or "").strip():
            say("publishes a percentage without saying what scale it is on")
        if not str(verification.get("caution") or "").strip():
            say("publishes a percentage with no sentence saying what it does not measure")

    if str(pay.get("scopeMatch") or "") != "proxy":
        say("claims scope {!r}; a figure no document states is never more than a proxy".format(pay.get("scopeMatch")))
    if str(pay.get("financialEvidenceStatus") or "") != "partial":
        say("grades a derived rate {!r}, not 'partial'".format(pay.get("financialEvidenceStatus")))

    checked = str(pay.get("checkedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a derived rate without a past retrieval date ({!r})".format(checked))

    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official"):
        say("carries a derived rate and a measured cost status {!r}".format(node.get("cost_status")))
    method = str(pay.get("method") or "")
    if method and str(node.get("verificationMethod") or "") == method:
        say("verifies its own existence with a pay figure no document states")
    if method and str(node.get("placementMethod") or "") == method:
        say("places itself with a pay figure no document states")
    for source_url in node.get("sourceUrls") or []:
        text = str(source_url)
        if is_us_code_document_url(text) or DERIVED_PAY_TABLE_URL == text:
            say("counts a pay document among the sources that it exists")
    return out


def member_seat_chamber(node_id, tree_parents):
    """The chamber grouping among a node's ancestors, off the tree the gate
    is walking; None outside both chambers (a joint committee)."""
    seen = set()
    current = tree_parents.get(node_id) if isinstance(tree_parents, dict) else None
    while current and current not in seen:
        if current in US_CODE_MEMBER_SEAT_ROWS:
            return current
        seen.add(current)
        current = tree_parents.get(current)
    return None


def member_seat_under_joint_root(node_id, tree_parents):
    """Whether the joint committees' grouping is among a node's ancestors,
    off the tree the gate is walking."""
    seen = set()
    current = tree_parents.get(node_id) if isinstance(tree_parents, dict) else None
    while current and current not in seen:
        if current == US_CODE_MEMBER_JOINT_ROOT:
            return True
        seen.add(current)
        current = tree_parents.get(current)
    return False


def member_seat_joint_role(name):
    """The joint-committee role a post's name states (any trailing
    parenthetical set aside), or None -- the module's `joint_role_of`."""
    base = re.sub(r"\s*\([^()]*\)\s*$", "", str(name or "")).strip()
    for role in US_CODE_MEMBER_JOINT_ROLES:
        if base == role or base.startswith(role + ", "):
            return role
    return None


def member_seat_violations(node, pay, label, tree_parents, type_by_id, name_by_id):
    """Everything that must be true of a Schedule 6 block that prices an
    office a Member holds at the SEAT rate rather than at a row naming the
    office: the rule mirrored above, checked off the tree, plus the basis
    the panel prints."""
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    node_id = str(node.get("id") or "")
    name = str(node.get("name") or "")
    if str(pay.get("method") or "") != US_CODE_MEMBER_SEAT_METHOD:
        say("carries a memberSeat block under method {!r}, not the member-seat method".format(pay.get("method")))
    seat = pay.get("memberSeat")
    if not isinstance(seat, dict):
        say("is priced as a Member's seat with no memberSeat block saying whose seat and why")
        return out
    if str(pay.get("source") or "") != "us_code_pay_schedules":
        say("prices a Member's seat from {!r}, not Schedule 6".format(pay.get("source")))
    if node_id in STATUTORY_PAY_NODE_TIERS:
        say("has a Schedule 6 row of its own and may not be priced as a Member's seat")
    if node_id in US_CODE_MEMBER_SEATS_NOT_PRICED:
        say("is a post the member-seat rule refuses by name")
    if node.get("representsPosts"):
        say("stands for several posts and is priced as one Member's seat")
    if not isinstance(tree_parents, dict) or not isinstance(type_by_id, dict):
        say("is priced as a Member's seat and the gate was handed no tree to read its chamber off")
        return out
    chamber = member_seat_chamber(node_id, tree_parents)
    joint = chamber is None and member_seat_under_joint_root(node_id, tree_parents)
    kind = str(seat.get("kind") or "")
    if kind == "joint_committee_post" and not joint:
        say("is filed as a joint committee's post but the tree puts it under {!r}".format(chamber or "no chamber"))
    if joint:
        # A joint committee's post: priced from both seat rows at once, and
        # nothing in the block may say which chamber the holder sits in.
        out.extend(member_seat_joint_violations(node, pay, seat, label, tree_parents, type_by_id, name_by_id))
        return out
    if chamber is None:
        say("sits under neither chamber grouping nor a joint committee and is priced as a Member's seat")
    else:
        expected_row = US_CODE_MEMBER_SEAT_ROWS[chamber]
        if str(seat.get("chamber") or "") != chamber:
            say("says its seat is in {!r}; the tree puts it in {!r}".format(seat.get("chamber"), chamber))
        if str(seat.get("row") or "").casefold() != expected_row:
            say("names row {!r} for a seat in {!r}".format(seat.get("row"), chamber))
        if str(pay.get("seatTier") or "") != expected_row:
            say("prices tier {!r} for a seat in {!r}, whose row is {!r}".format(pay.get("seatTier"), chamber, expected_row))
        if str(pay.get("amountScope") or "").casefold() != expected_row:
            say("scopes the figure to {!r}, not the chamber's row".format(pay.get("amountScope")))
    parent_id = tree_parents.get(node_id) or ""
    parent_type = str(type_by_id.get(parent_id) or "").casefold()
    if node_id in US_CODE_MEMBER_LEADERSHIP_NODES:
        if kind != "leadership_office":
            say("is a listed leadership office filed as {!r}".format(kind))
        if chamber is not None and US_CODE_MEMBER_LEADERSHIP_NODES[node_id] != chamber:
            say("is a leadership office the table places in {!r}, now under {!r}".format(
                US_CODE_MEMBER_LEADERSHIP_NODES[node_id], chamber))
        if str(seat.get("role") or "") != name:
            say("names its office {!r}; the node is {!r}".format(seat.get("role"), name))
    else:
        if kind != "committee_post":
            say("is not a listed leadership office and is filed as {!r}".format(kind))
        prefix = next((p for p in US_CODE_MEMBER_ROLE_PREFIXES if name.startswith(p)), None)
        if prefix is None:
            say("is named {!r}, which begins with no Member-role prefix".format(name))
        else:
            if str(seat.get("role") or "") != prefix[:-2]:
                say("names its role {!r}; the name says {!r}".format(seat.get("role"), prefix[:-2]))
            if str(seat.get("body") or "") != name[len(prefix):].strip():
                say("names its body {!r}; the name says {!r}".format(seat.get("body"), name[len(prefix):].strip()))
        if parent_type not in US_CODE_MEMBER_COMMITTEE_TYPES:
            say("sits under a {!r} ({!r}), not a committee, and is priced as its chair or ranking member".format(
                type_by_id.get(parent_id), (name_by_id or {}).get(parent_id)))
    basis = str(seat.get("basis") or "")
    if US_CODE_MEMBER_SEAT_SEPARATE_RATES not in basis:
        say("gives a basis that does not carry the schedule's own list of the offices it prices separately")
    if US_CODE_MEMBER_SEAT_REVIEWED_WORDS not in basis:
        say("gives a basis that does not say the identification is a reviewed rule")
    if "never read" not in basis:
        say("gives a basis that does not say the holder is never read")
    if chamber == "leg-house" and US_CODE_HOUSE_SEAT_ROWS_NOTE not in basis:
        say("prices a House seat without noting the Delegate and Resident Commissioner rows")
    return out


def member_seat_joint_violations(node, pay, seat, label, tree_parents, type_by_id, name_by_id):
    """A joint committee's chair, vice chair or ranking member, priced at the
    seat rate from BOTH of Schedule 6's seat rows: the block must quote both,
    name neither chamber, name no single row, sit directly under a committee,
    state a joint role and carry the sentence saying the figure is the same
    either way."""
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    node_id = str(node.get("id") or "")
    name = str(node.get("name") or "")
    if str(seat.get("kind") or "") != "joint_committee_post":
        say("sits under a joint committee and is filed as {!r}, not a joint committee's post".format(seat.get("kind")))
    if str(seat.get("chamber") or "") != US_CODE_MEMBER_JOINT_CHAMBER:
        say("is a joint committee's post and names chamber {!r}; which chamber the holder sits in is never read".format(
            seat.get("chamber")))
    if seat.get("row"):
        say("is a joint committee's post and names one chamber's row {!r}".format(seat.get("row")))
    rows = seat.get("rows")
    if not isinstance(rows, list) or tuple(str(r).casefold() for r in rows) != US_CODE_MEMBER_JOINT_SEAT_ROWS:
        say("is a joint committee's post and does not carry both seat rows ({!r})".format(rows))
    if str(pay.get("seatTier") or "") != US_CODE_MEMBER_JOINT_SEAT_TIER:
        say("is a joint committee's post priced at tier {!r}, not both seat rows".format(pay.get("seatTier")))
    if str(pay.get("amountScope") or "").casefold() != US_CODE_MEMBER_JOINT_SEAT_TIER:
        say("is a joint committee's post scoped to {!r}, not both seat rows".format(pay.get("amountScope")))
    quote = str(pay.get("quote") or "").casefold()
    for row in US_CODE_MEMBER_JOINT_SEAT_ROWS:
        figure = US_CODE_SCHEDULE_6_RATES.get(row)
        if figure is None or "{} {:,.0f}".format(row, figure) not in quote:
            say("is a joint committee's post whose quote does not carry the row {!r} with its figure".format(row))
    figures = {US_CODE_SCHEDULE_6_RATES.get(row) for row in US_CODE_MEMBER_JOINT_SEAT_ROWS}
    if len(figures) != 1:
        say("is a joint committee's post and the two seat rows print different figures")
    parent_id = tree_parents.get(node_id) or ""
    parent_type = str((type_by_id or {}).get(parent_id) or "").casefold()
    if parent_type not in US_CODE_MEMBER_COMMITTEE_TYPES:
        say("sits under a {!r} ({!r}), not a joint committee, and is priced as its {}".format(
            (type_by_id or {}).get(parent_id), (name_by_id or {}).get(parent_id), seat.get("role")))
    role = member_seat_joint_role(name)
    if role is None:
        say("is named {!r}, which states no joint-committee role".format(name))
    elif str(seat.get("role") or "") != role:
        say("names its role {!r}; the name says {!r}".format(seat.get("role"), role))
    if str(seat.get("body") or "") != str((name_by_id or {}).get(parent_id) or ""):
        say("names its body {!r}; the tree puts it under {!r}".format(seat.get("body"), (name_by_id or {}).get(parent_id)))
    basis = str(seat.get("basis") or "")
    if US_CODE_MEMBER_SEAT_SEPARATE_RATES not in basis:
        say("gives a basis that does not carry the schedule's own list of the offices it prices separately")
    if US_CODE_MEMBER_SEAT_REVIEWED_WORDS not in basis:
        say("gives a basis that does not say the identification is a reviewed rule")
    if US_CODE_JOINT_SEAT_ROWS_NOTE not in basis:
        say("gives a basis that does not say the figure is the same whichever chamber the holder sits in")
    if "never read" not in basis:
        say("gives a basis that does not say the holder is never read")
    return out


def statutory_pay_violations(node, pay, today, label, tree_parents=None, type_by_id=None, name_by_id=None):
    """Everything that must be true of a single-source statutory pay claim.

    Unlike `table_pay_violations`, there is no archive underneath this to
    check for agreement with — the source names the rate directly — so the
    checks are simpler: the source is a known one, the figure is the mirror's
    own figure for the tier claimed, the quoted text really contains that
    figure and, where the source is a grouped claim about several roles
    (the Senate footnote), the quote actually names the specific role this
    node is.
    """
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))
    if not isinstance(pay, dict):
        say("positionStatutoryPay {!r} is not a record".format(pay))
        return out

    type_text = str(node.get("type") or "").casefold()
    if not any(word in type_text for word in ("position", "role", "office holder")):
        say("carries a statutory rate of basic pay but is a {!r}, not a post".format(node.get("type")))
    out.extend(holders_violations(node, pay, "positionStatutoryPay", label))
    if SENIOR_JUDGE_MARKER.search(str(node.get("name") or "")) and str(pay.get("source") or "") == "uscourts_judicial_compensation":
        say("bundles senior judges, whose salary 28 U.S.C. 371(b)(2) sets by reference to a past year "
            "(adjusted under \u00a7461), not necessarily the tier's current rate")
    if (str(node.get("id") or "") == DISTRICT_STRUCTURE_BENCH_ID
            and SENIOR_JUDGE_MARKER.search(str(node.get("desc") or ""))
            and str(pay.get("source") or "") == "uscourts_judicial_compensation"):
        say("is the district-structure template's bench and its description counts senior judges in, "
            "whose salary 28 U.S.C. 371(b)(2) sets apart from the tier's current rate")

    source = str(pay.get("source") or "")
    mirror = STATUTORY_PAY_SOURCES.get(source)
    if mirror is None:
        say("prices from source {!r}, which this pipeline does not produce".format(source))
        return out
    node_id = str(node.get("id") or "")
    prefixes = mirror["id_prefix"]
    if isinstance(prefixes, str):
        prefixes = (prefixes,)
    if not node_id.startswith(tuple(prefixes)):
        say("prices from {!r}, which names no post outside the {!r} branch".format(source, mirror["id_prefix"]))

    expected_year = mirror["year"]
    if expected_year is None:
        # A source whose record takes the year it was READ in (the Code section prints
        # none): the year is the year of the block's own readOn, which must be a past date.
        read_on = str(pay.get("readOn") or "")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", read_on) and read_on <= today:
            expected_year = read_on[:4]
            # ... and not before the section was retrieved: the block's own checkedAt is the retrieval, and a reading cannot
            # precede it, so a block cannot claim an earlier year than the one it was retrieved in (that retrieval date is
            # the block's own claim; it is checked above for being a past date, and not tied to the fixture's fetch record)
            retrieved = str(pay.get("checkedAt") or "")[:10]
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", retrieved) and read_on < retrieved:
                say("claims to have read the section on {} but its own checkedAt puts the retrieval on {}".format(read_on, retrieved))
        else:
            say("claims a rate for the year it was read in without a past readOn date ({!r})".format(read_on))
    if expected_year is not None:
        if str(pay.get("year") or "") != expected_year:
            say("prices year {!r}, not {!r}".format(pay.get("year"), expected_year))
        if str(pay.get("effective") or "") != "{}-01-01".format(expected_year):
            say("dates the rate {!r}, not {!r}".format(pay.get("effective"), "{}-01-01".format(expected_year)))

    tier = str(pay.get("seatTier") or "")
    member_seat = str(pay.get("method") or "") == US_CODE_MEMBER_SEAT_METHOD or isinstance(pay.get("memberSeat"), dict)
    if member_seat:
        # An office a Member holds, priced at the seat rate: the tier is the
        # chamber's row, read off the tree, and the rule is checked there.
        out.extend(member_seat_violations(node, pay, label, tree_parents, type_by_id, name_by_id))
        chamber = member_seat_chamber(node_id, tree_parents)
        if chamber:
            expected_tier_for_node = US_CODE_MEMBER_SEAT_ROWS.get(chamber)
        elif member_seat_under_joint_root(node_id, tree_parents):
            expected_tier_for_node = US_CODE_MEMBER_JOINT_SEAT_TIER
        else:
            expected_tier_for_node = None
    else:
        expected_tier_for_node = STATUTORY_PAY_NODE_TIERS.get(node_id)
        if source == "us_code_pay_schedules" and (
            tier in US_CODE_MEMBER_SEAT_ROWS.values() or tier == US_CODE_MEMBER_JOINT_SEAT_TIER
        ):
            say("prices a Member's seat row without the member-seat method and its block")
    if expected_tier_for_node is None:
        say("prices a node this pipeline has no known tier for")
    elif tier != expected_tier_for_node:
        say("prices tier {!r} on a node that is a {!r}".format(tier, expected_tier_for_node))
    if tier == US_CODE_MEMBER_JOINT_SEAT_TIER and source == "us_code_pay_schedules":
        # Both seat rows at once: the figure is theirs only while they agree.
        joint_figures = {US_CODE_SCHEDULE_6_RATES.get(row) for row in US_CODE_MEMBER_JOINT_SEAT_ROWS}
        expected = joint_figures.pop() if len(joint_figures) == 1 else None
    else:
        expected = mirror["tiers"].get(tier)
    amount = pay.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        say("publishes {!r} as a rate of basic pay".format(amount))
    elif expected is None:
        say("prices tier {!r}, which the mirrored table does not have".format(tier))
    elif abs(float(amount) - expected) > 0.005:
        say("publishes {:,.2f} for {!r}, which the table pays {:,.2f}".format(float(amount), tier, expected))
    if expected is not None:
        printed = "${:,.0f}".format(expected)
        rate_text = str(pay.get("rateText") or "")
        if not rate_text.startswith(printed):
            say("prints the rate as {!r}; the table prints {!r}".format(rate_text, printed))

    quote = str(pay.get("quote") or "")
    if expected is not None and "${:,.0f}".format(expected) not in quote:
        # Schedule 6 marks its column once, at the head, so every row beneath
        # prints a bare figure; that case is checked against the head below.
        if source != "us_code_pay_schedules":
            say("quotes text that does not contain the figure it prices")
        elif "{:,.0f}".format(expected) not in quote:
            say("quotes text that does not contain the figure it prices")
    if source == "senate_salary_schedule":
        phrase = SENATE_LEADERSHIP_ROLE_PHRASES.get(tier)
        if phrase is None or phrase not in quote.casefold():
            say("prices a Senate leadership role its own quoted footnote does not name")

    if source == "us_code_pay_schedules":
        # A schedule row, not a footnoted table: what stands in for the note
        # is the schedule's own heading and effective line, and the record
        # must quote both. Without the effective line a reader cannot tell
        # which year's order the figure comes from, and the figure alone is
        # the same number every source in this file prints. Which schedule
        # is decided by the tier: Schedule 7's one mirrored row is judicial
        # and nothing judicial may be priced from Schedule 6, or vice versa.
        judicial_tier = tier in US_CODE_SCHEDULE_7_RATES
        if judicial_tier:
            heading, effective, column_head, number = (
                SCHEDULE_7_HEADING, US_CODE_SCHEDULE_7_EFFECTIVE, US_CODE_SCHEDULE_7_COLUMN_HEAD, "7")
            if not node_id.startswith("jud-"):
                say("prices a Schedule 7 judicial salary row on a node outside the judiciary")
            if str(pay.get("schedule") or "") != "7":
                say("prices a Schedule 7 row without saying so")
        else:
            heading, effective, column_head, number = (
                SCHEDULE_6_HEADING, US_CODE_SCHEDULE_6_EFFECTIVE, US_CODE_SCHEDULE_6_COLUMN_HEAD, "6")
            if node_id.startswith("jud-"):
                say("prices a Schedule 6 row on a judicial node, outside the branches Schedule 6 names")
            if str(pay.get("schedule") or "6") != "6":
                say("claims a schedule other than 6 for an office Schedule 6 names")
        if heading.casefold() not in quote.casefold():
            say("prices from Schedule {} without quoting its heading".format(number))
        if effective.casefold() not in quote.casefold():
            say("prices from Schedule {} without quoting the effective line the note prints".format(number))
        if tier == US_CODE_MEMBER_JOINT_SEAT_TIER:
            if any(row not in quote.casefold() for row in US_CODE_MEMBER_JOINT_SEAT_ROWS):
                say("prices a joint committee's post without quoting both seat rows")
        elif tier and tier not in quote.casefold():
            say("prices an office its own quoted schedule row does not name")
        # The bare rows are readable as dollars only because the column's
        # first figure carries the mark; the record must carry it too.
        if expected is not None and "${:,.0f}".format(expected) not in quote:
            if column_head not in quote:
                say("prices a bare schedule figure without quoting the marked head of its column")

    if source == "us_code_stated_rate":
        # The section names the office and states the figure in one sentence,
        # re-read off the committed bytes; the block must say the section
        # names the office, name the mirrored office, and identify the node
        # it is on as the reviewed row's.
        row = US_CODE_STATED_RATE_ROWS.get(node_id)
        if row is None:
            say("prices from a Code section that states a rate for no office this graph has a reviewed row for")
        else:
            node_name, office, row_tier, citation, _amount = row
            if canonical_key(node.get("name")) != canonical_key(node_name):
                say("is now called {!r}, not {!r}, the name its row was written against".format(node.get("name"), node_name))
            identification = pay.get("identification") if isinstance(pay.get("identification"), dict) else {}
            if identification.get("kind") != "reviewed_row" or str(identification.get("nodeName") or "") != node_name:
                say("does not identify itself as the reviewed row for {!r}".format(node_name))
            if str(pay.get("office") or "") != office:
                say("names office {!r}; the row is {!r}".format(pay.get("office"), office))
            if str(pay.get("statute") or "") != citation:
                say("cites {!r}; the row is {!r}".format(pay.get("statute"), citation))
            if tier != row_tier:
                say("prices tier {!r}; the row is {!r}".format(tier, row_tier))
        if pay.get("statesTheOffice") is not True:
            say("prices from a section that names the office without saying so")
        if quote != US_CODE_STATED_RATE_SENTENCE:
            say("quotes a sentence that is not the one 3 U.S.C. 102 prints")
        operative = uscode_operative_text(US_CODE_BASIS_FIXTURE_DIR / US_CODE_STATED_RATE_FIXTURE)
        if not operative:
            say("cites a section whose operative text this gate cannot separate from its notes")
        elif US_CODE_STATED_RATE_SENTENCE not in operative:
            say("rests on a sentence 3 U.S.C. 102 does not print in its operative text")
        if not is_us_code_document_url(pay.get("url")):
            say("cites a statute on a host this pipeline does not read the Code from")
        if pay.get("memberSeat") is not None:
            say("carries a memberSeat block on an office that is not a Member's")
        # Which node the section's "The President" is remains a reviewed
        # identification, so the record is never more than a proxy.
        if str(pay.get("scopeMatch") or "") != "proxy":
            say("claims scope {!r}; a reviewed identification of the office is never more than a proxy".format(pay.get("scopeMatch")))
        if str(pay.get("financialEvidenceStatus") or "") != "partial":
            say("grades a stated-rate record {!r}, not 'partial'".format(pay.get("financialEvidenceStatus")))
    elif pay.get("statesTheOffice"):
        say("claims its source names the office itself; only a Code section stating the rate may")

    footnotes = pay.get("footnotes")
    if not isinstance(footnotes, list):
        say("footnotes is not a list")
    elif mirror["footnotes"] is None:
        # This source's "footnotes" is its own quote, checked above; what
        # must not happen is a record carrying notes from somewhere else.
        if tuple(str(f).strip() for f in footnotes) != (quote.strip(),):
            say("quotes notes that are not the schedule row it prices")
    elif tuple(str(f).strip() for f in footnotes) != mirror["footnotes"]:
        say("quotes notes the source does not carry")

    checked = str(pay.get("checkedAt") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", checked) or checked[:10] > today:
        say("claims a statutory rate without a past retrieval date ({!r})".format(checked))
    url = str(pay.get("url") or "")
    if url != mirror["url"]:
        say("cites {!r}, not the source this pipeline reads for {!r}".format(url, source))
    host = host_of(url)
    if not host.endswith((".gov", ".mil")):
        say("claims a statutory rate with no .gov/.mil document behind it")

    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official"):
        say("carries a statutory rate and a measured cost status {!r}".format(node.get("cost_status")))
    if str(node.get("costVerificationStatus") or "") == "verified":
        say("carries a statutory rate and claims a verified cost")
    method = str(pay.get("method") or "")
    if method and str(node.get("verificationMethod") or "") == method:
        say("verifies its own existence with a statutory pay source that names no post")
    if method and str(node.get("placementMethod") or "") == method:
        say("places itself with a statutory pay source that names no post")
    # Same rule as table_pay_violations, same reason: abstinence from
    # sourceUrls must be enforced from the artefact, not merely practised.
    if url and url in [str(u) for u in (node.get("sourceUrls") or [])]:
        say("cites the statutory pay source among the sources that it exists")
    return out


def alias_match_violations(node, label_of, by_id=None):
    """Everything a published alias match must be, checked against the
    mirrored table rather than against itself.

    The block is the weaker claim this project allows a name to carry, so
    each refusal below answers a way it could be made to read as the
    stronger one: a row moved to another node, a node renamed out from under
    its row, an alternative nobody reviewed, a claim with no basis, a
    `verified` badge resting on alias-derived documents alone, and an alias
    anywhere near a figure.
    """
    out = []
    block = node.get("verificationAliasMatch")
    node_id = str(node.get("id") or "")
    if block is None:
        if str(node.get("verificationMatchRule") or "") == MATCH_RULE_ALIAS:
            out.append("{} claims an alias match rule with no alias block".format(label_of(node)))
        return out
    if not isinstance(block, dict):
        out.append("{} verificationAliasMatch is not an object".format(label_of(node)))
        return out
    by_id = by_id or {}
    owner_id = str(block.get("owner") or "") or node_id
    known = NODE_ALIASES.get(owner_id)
    if known is None:
        out.append("{} publishes an alias match but the committed table has no row for {!r}".format(label_of(node), owner_id))
        return out
    recorded_name, allowed = known
    # The row is written against ONE curated name, and a rename withdraws it.
    # For a node-scoped match that is this node; for an organisation-scoped
    # one it is the ancestor whose name the source printed differently, and
    # the gate reads that node off the graph rather than off the block.
    owner_node = node if owner_id == node_id else by_id.get(owner_id)
    if owner_node is None:
        out.append("{} cites an alias row for {!r}, which is not in the graph".format(label_of(node), owner_id))
        return out
    if str(owner_node.get("name") or "") != recorded_name:
        out.append("{} carries an alias row written against {!r}, and that node is now named {!r}".format(
            label_of(node), recorded_name, owner_node.get("name")))
        return out
    matches = block.get("matches")
    if not isinstance(matches, list) or not matches:
        out.append("{} publishes an alias block with no matches behind it".format(label_of(node)))
        return out
    urls = [str(u) for u in (block.get("urls") or [])]
    node_urls = {str(u) for u in (node.get("sourceUrls") or [])}
    seen = []
    for entry in matches:
        if not isinstance(entry, dict):
            out.append("{} alias match entry is not an object".format(label_of(node)))
            continue
        entry_owner = str(entry.get("owner") or "") or node_id
        entry_known = NODE_ALIASES.get(entry_owner)
        alias = str(entry.get("alias") or "")
        if entry_known is None or alias not in entry_known[1]:
            out.append("{} quotes the alternative {!r}, which the committed table does not carry for {!r}".format(
                label_of(node), alias, entry_owner))
        if not str(entry.get("basis") or "").strip():
            out.append("{} publishes an alias match with no basis".format(label_of(node)))
        scope = str(entry.get("scope") or "")
        if scope not in ALIAS_SCOPES:
            out.append("{} alias match scope {!r} is not one this pipeline produces".format(
                label_of(node), entry.get("scope")))
        elif scope == "node" and entry_owner != node_id:
            out.append("{} claims another node's alternative as its own name".format(label_of(node)))
        elif scope == "organisation" and entry_owner == node_id:
            out.append("{} files its own alternative as its organisation's".format(label_of(node)))
        url = str(entry.get("url") or "")
        if not host_of(url).endswith((".gov", ".mil")):
            out.append("{} alias match cites {!r}, which is not an official host".format(label_of(node), url))
        elif url not in urls:
            out.append("{} alias match cites {!r}, which its own url list omits".format(label_of(node), url))
        elif url not in node_urls:
            out.append("{} alias match cites {!r}, which is not one of the node's sources".format(label_of(node), url))
        seen.append(url)
    if sorted(set(urls)) != sorted(set(seen)):
        out.append("{} alias urls {} are not the urls its matches name".format(label_of(node), urls))
    if str(block.get("alias") or "") not in allowed:
        out.append("{} alias block headline {!r} is not a reviewed alternative for it".format(
            label_of(node), block.get("alias")))
    if not str(block.get("basis") or "").strip():
        out.append("{} alias block headline carries no basis".format(label_of(node)))
    # The cap. A node every one of whose official sources was reached through
    # the table may not read `verified`: that is what two documents naming the
    # unit outright earn, and writing an identification down is not that.
    official = [u for u in node_urls if is_official_site(u)]
    alias_only = bool(official) and set(official) <= set(urls)
    graded = str(block.get("gradedAtMost") or "")
    if alias_only:
        if graded != "partial":
            out.append("{} rests only on alias-matched sources and does not say it is graded at most partial".format(label_of(node)))
        if str(node.get("verificationStatus") or "") == "verified":
            out.append("{} reads verified on alias-matched sources alone".format(label_of(node)))
        try:
            if float(node.get("confidenceScore") or 0.0) > 0.7:
                out.append("{} scores {} on alias-matched sources alone".format(label_of(node), node.get("confidenceScore")))
        except (TypeError, ValueError):
            out.append("{} has an unreadable confidenceScore beside an alias match".format(label_of(node)))
    elif graded:
        out.append("{} claims an alias grading cap while other sources name it too".format(label_of(node)))
    return out


def alias_on_a_figure_violations(node, label_of):
    """An alias may never appear on a block that lands a number."""
    out = []
    for field in ALIAS_FORBIDDEN_BLOCKS:
        blob = node.get(field)
        if blob is None:
            continue
        text = json.dumps(blob, default=str)
        for marker in ALIAS_MARKERS:
            if marker in text:
                out.append("{} carries {!r} inside {}, which lands a figure".format(label_of(node), marker, field))
                break
    return out


# ---------------------------------------------------------------------------
# What each chamber paid out for a committee's account
# (data_pipeline/verification/committee_disbursements.py), re-derived here from
# the committed documents with a reader of this file's own. Stdlib only and
# importing nothing from data_pipeline: the reviewed rows are mirrored by node
# id, and tests/test_committee_disbursements.py pins the mirror, the committee
# key and the parse equal to the module's.

DISBURSEMENT_FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "disbursements"
DISBURSEMENT_HOUSE_CSV = DISBURSEMENT_FIXTURES / "house" / "2026q2_sod_summary_grid.csv"
DISBURSEMENT_HOUSE_PDF = DISBURSEMENT_FIXTURES / "house" / "2026q2_vol3_signed.pdf"
DISBURSEMENT_SENATE_PDF = DISBURSEMENT_FIXTURES / "senate" / "GPO-CDOC-119sdoc6-2.pdf"
DISBURSEMENT_CHAMBER_ROOTS = {"house": "leg-house", "senate": "leg-senate"}
DISBURSEMENT_MATCH_RULES = ("committee_key_equal", "committee_type_words_folded", "reviewed_row")
DISBURSEMENT_MEASURED = ("official", "root_total", "scaled_official")
#: node id -> (chamber, the node's name when the row was written, the labels
#: the document prints). Mirror of committee_disbursements.REVIEWED_ROWS.
COMMITTEE_DISBURSEMENT_ROWS = {
    "leg-house-cmte-energy-commerce": (
        "house", "House Committee on Energy & Commerce",
        ("2026 COMMITTEE ON ENERGY & COMMERCE", "2026 COMM ON ENERGY & COMMERCE-MIN")),
    "leg-house-cmte-education-the-workforce": (
        "house", "House Committee on Education & the Workforce", ("2026 COMMITTEE ON EDUCATION AND WORKFORCE",)),
    "leg-house-cmte-oversight-accountability": (
        "house", "House Committee on Oversight and Government Reform", ("2026 COMMITTEE ON OVERSIGHT AND ACCOUNTABILITY",)),
    "leg-house-cmte-house-administration": (
        "house", "House Committee on House Administration", ("2026 HOUSE ADMINISTRATION",)),
    "leg-house-cmte-transportation-infrastructure": (
        "house", "House Committee on Transportation & Infrastructure", ("2026 TRANSPORTATION-INFRASTRUCTURE",)),
    "leg-house-cmte-science-space-technology": (
        "house", "House Committee on Science, Space & Technology", ("2026 COMM ON SCIENCE SPACE&TECH",)),
    "leg-house-cmte-permanent-select-committee-on-intelligence": (
        "house", "House Permanent Select Committee on Intelligence", ("2026 INTELLIGENCE",)),
    "leg-house-cmte-select-committee-on-the-chinese-communist-party": (
        "house", "Select Committee on the Strategic Competition Between the United States and the Chinese Communist Party",
        ("2026 SELECT COMMITTEE COMPETITION US AND CHINA",)),
    "leg-senate-cmte-budget": ("senate", "Senate Committee on the Budget", ("BUDGET",)),
    "leg-senate-cmte-finance": ("senate", "Senate Committee on Finance", ("FINANCE",)),
    "leg-senate-cmte-judiciary": ("senate", "United States Senate Committee on the Judiciary", ("JUDICIARY",)),
    "leg-senate-cmte-select-committee-on-intelligence": (
        "senate", "Senate Select Committee on Intelligence", ("INTELLIGENCE",)),
    "leg-senate-cmte-select-committee-on-ethics": ("senate", "U.S. Senate Select Committee on Ethics", ("ETHICS",)),
    "leg-senate-cmte-special-committee-on-aging": (
        "senate", "Senate Special Committee on Aging", ("SPECIAL COMMITTEE ON AGING",)),
}
#: The House's own officers and support offices: nodes typed Office whose
#: tree parent is `leg-house-admin`, each reached by a reviewed row only, the
#: block marked `unitKind: house_officer_office`. node id -> (the node's name
#: when the row was written, the labels). Mirror of
#: committee_disbursements.HOUSE_OFFICE_ROWS, pinned equal by a test; the
#: Parliamentarian's row is mirrored though the scale rule refuses its record.
HOUSE_OFFICER_DISBURSEMENT_ROWS = {
    "leg-house-clerk": ("Clerk of the House", ("FISCAL YEAR 2026 CLERK OF THE HOUSE",)),
    "leg-house-saa": ("Sergeant at Arms of the House", ("FISCAL YEAR 2026 SERGEANT AT ARMS",)),
    "leg-house-cao": ("Chief Administrative Officer", ("FISCAL YEAR 2026 CHIEF ADMIN OFCR OF THE HOUSE",)),
    "leg-house-parliamentarian": ("Office of the Parliamentarian", ("FISCAL YEAR 2026 OFFICE OF THE PARLIAMENTARIAN",)),
    "leg-house-counsel": ("Office of the Legislative Counsel", ("FISCAL YEAR 2026 LEGISLATIVE COUNSEL",)),
    "leg-house-physician": ("Office of the Attending Physician", ("FISCAL YEAR 2026 OFFICE OF ATTENDING PHYSICIAN",)),
    "leg-house-ig": ("Inspector General of the House", ("FISCAL YEAR 2026 OFFICE OF INSPECTOR GENERAL",)),
}
HOUSE_OFFICER_PARENT_ID = "leg-house-admin"
HOUSE_OFFICER_UNIT_KIND = "house_officer_office"

_DISBURSEMENT_DOCUMENTS = None


def disbursement_committee_key(name):
    """Mirror of data_pipeline.verification.congress.committee_key."""
    key = canonical_key(name)
    for chamber in ("senate ", "house "):
        if key.startswith(chamber):
            key = key[len(chamber):]
            break
    for prefix in ("committee on permanent select committee", "committee on select committee",
                   "committee on special committee", "committee on joint "):
        if key.startswith(prefix):
            key = key[len("committee on "):]
    if key.startswith("committee on the "):
        key = "committee on " + key[len("committee on the "):]
    return key.strip()


def _disbursement_pdf_pages(raw, marker):
    """One text per content stream: literal strings joined, a positioning
    operator or a wide kerning gap read as a space. Independent of the
    module's reader; the test pins the two to the same sections."""
    import zlib

    token = re.compile(rb"\((?:\\.|[^\\()])*\)|-?\d+(?:\.\d+)?|TJ|Tj|BT|ET|Td|TD|T\*|Tm")
    escapes = {ord("n"): "\n", ord("r"): "\r", ord("t"): "\t", ord("b"): "\b", ord("f"): "\f"}
    pages = []
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", raw, re.S):
        try:
            body = zlib.decompress(match.group(1))
        except zlib.error:
            continue
        if b"BT" not in body or marker not in body:
            continue
        out = []
        for found in token.finditer(body):
            tok = found.group(0)
            if tok.startswith(b"("):
                inner, i, text = tok[1:-1], 0, []
                while i < len(inner):
                    c = inner[i]
                    if c == 0x5C and i + 1 < len(inner):
                        n = inner[i + 1]
                        if n in escapes:
                            text.append(escapes[n])
                            i += 2
                        elif 0x30 <= n <= 0x37:
                            j, digits = i + 1, b""
                            while j < len(inner) and len(digits) < 3 and 0x30 <= inner[j] <= 0x37:
                                digits += bytes([inner[j]])
                                j += 1
                            text.append(chr(int(digits, 8) & 0xFF))
                            i = j
                        else:
                            text.append(chr(n))
                            i += 2
                    else:
                        text.append(chr(c))
                        i += 1
                out.append("".join(text))
            elif tok in (b"Td", b"TD", b"T*", b"Tm", b"ET"):
                out.append(" ")
            elif tok not in (b"TJ", b"Tj", b"BT"):
                try:
                    if float(tok) <= -120:
                        out.append(" ")
                except ValueError:
                    pass
        pages.append(re.sub(r"\s+", " ", "".join(out)).strip())
    return pages


def committee_disbursement_documents():
    """Both chambers' documents, read once per process. Returns a dict with
    `house` and `senate`, or `error` when a document cannot be read."""
    global _DISBURSEMENT_DOCUMENTS
    if _DISBURSEMENT_DOCUMENTS is not None:
        return _DISBURSEMENT_DOCUMENTS
    import csv as _csv
    import hashlib as _hashlib

    def meta_of(path):
        meta = json.loads(path.with_name(path.name + ".meta.json").read_text(encoding="utf-8"))
        return meta

    try:
        docs = {}
        # The House: the summary CSV's office totals, and the signed volume's
        # Statement of Accountability for the period and the marked total.
        csv_raw = DISBURSEMENT_HOUSE_CSV.read_bytes()
        pdf_raw = DISBURSEMENT_HOUSE_PDF.read_bytes()
        house = {
            "sha256": _hashlib.sha256(csv_raw).hexdigest(), "url": meta_of(DISBURSEMENT_HOUSE_CSV).get("url"),
            "volumeSha256": _hashlib.sha256(pdf_raw).hexdigest(), "offices": {}, "runs": {},
        }
        rows = list(_csv.reader(io.StringIO(csv_raw.decode("utf-8-sig"))))
        # An OFFICE TOTALS line closes a run of program TOTALS lines; `runs`
        # keeps each run in file order so an officer office's block, which
        # claims the office total equals its programs' totals, can be checked.
        run, run_org = [], None
        for row in rows[1:]:
            org, program, description, _ytd, qtd = (cell.strip() for cell in row)
            if org != run_org:
                run, run_org = [], org
            if description == "OFFICE TOTALS:":
                house["offices"].setdefault(org, []).append((program, qtd))
                house["runs"].setdefault(org, []).append((program, qtd, tuple(run)))
                run = []
            elif description == program + " TOTALS:":
                run.append((program, qtd))
        for text in _disbursement_pdf_pages(pdf_raw, b"ABILITY"):
            if "STATEMENT OF ACCOUNTABILITY FOR APPROPRIATIONS" not in text:
                continue
            period = re.search(r"STATEMENT OF DISBURSEMENTS OF THE HOUSE FROM ([A-Z]+ \d{1,2}, \d{4}) TO ([A-Z]+ \d{1,2}, \d{4})", text)
            total = re.search(r"Disbursements for salaries and expenses and canceled checks Transfers: Deposited in "
                              r"general fund of the Treasury (\$ ?[\d,]+\.\d\d) ", text)
            if period and total:
                house["periodPrinted"] = period.group(0)
                house["start"] = datetime.strptime(period.group(1).title(), "%B %d, %Y").date().isoformat()
                house["end"] = datetime.strptime(period.group(2).title(), "%B %d, %Y").date().isoformat()
                house["statementTotal"] = total.group(1)
            break
        docs["house"] = house
        # The Senate: one summary block per committee and funding resolution.
        senate_raw = DISBURSEMENT_SENATE_PDF.read_bytes()
        senate = {"sha256": _hashlib.sha256(senate_raw).hexdigest(),
                  "url": meta_of(DISBURSEMENT_SENATE_PDF).get("url"), "sections": {}, "periods": set()}
        heading = re.compile(
            r"STATEMENT OF EXPENDITURES ([A-Z][A-Z ,.'&-]+?) (S\.RES\. \S+ \(\d+TH\)|COMMITTEE ON [A-Z ]+ - FY \d{4}) "
            r"EXPENSES OF INQUIRIES AND INVESTIGATIONS (B-[\d-]+)")
        for text in _disbursement_pdf_pages(senate_raw, b"ORGANIZ"):
            found = heading.findall(text)
            totals = re.findall(r"ORGANIZATION TOTALS (-?\$?[\d,]*\.\d\d) (-?\$[\d,]*\.\d\d) (-?\$[\d,]*\.\d\d)", text)
            if len(found) != 1 or len(totals) != 1:
                continue
            period = re.findall(r"NET EXPENDITURES FOR THE PERIOD OF (\d\d/\d\d/\d{4}) THRU (\d\d/\d\d/\d{4}) \(\$\)", text)
            if len(period) != 1:
                continue
            senate["periods"].add(period[0])
            label_text, funding, page = found[0]
            senate["sections"].setdefault(label_text.strip(), []).append((funding, page, totals[0][1]))
        if len(senate["periods"]) == 1:
            (start, end), = senate["periods"]
            senate["start"] = datetime.strptime(start, "%m/%d/%Y").date().isoformat()
            senate["end"] = datetime.strptime(end, "%m/%d/%Y").date().isoformat()
        docs["senate"] = senate
    except (OSError, ValueError) as error:
        docs = {"error": str(error)}
    _DISBURSEMENT_DOCUMENTS = docs
    return docs


def _disbursement_chamber(node_id, tree_parents):
    current = tree_parents.get(node_id)
    while current:
        for chamber, root_id in DISBURSEMENT_CHAMBER_ROOTS.items():
            if current == root_id:
                return chamber
        current = tree_parents.get(current)
    return None


def disbursement_weight_violations(nodes, tree_parents, label):
    """An estimate divided by committee payouts, checked against the payouts.

    The cascade weights a sibling set of committees by what the chamber's own
    statement says it paid out for each, but only when one statement printed
    every one of them for one period; a sibling it did not print is given an
    implied payout. So: a `disbursement_weight` share sits on a node carrying
    the block it was weighted by; every such share in one sibling set was read
    from one document for one period; an implied payout sits beside at least
    one reported one; and the shares divided by payouts are one rate, since the
    split is proportional (no committee carries a Treasury floor today; one
    that did would make its share a floor plus a proportional part, and this
    check would say so rather than pass it unexamined).
    """
    out = []
    groups = {}
    for node in nodes:
        basis = str(node.get("cost_basis") or "")
        if basis not in ("disbursement_weight", "implied_disbursement_weight"):
            continue
        if str(node.get("cost_status") or "") != "allocated":
            out.append("{} carries a payout weight on a {!r} figure".format(label(node), node.get("cost_status")))
            continue
        groups.setdefault(tree_parents.get(str(node.get("id") or "")), []).append(node)
    for parent_id, members in groups.items():
        reported = [n for n in members if n.get("cost_basis") == "disbursement_weight"]
        if not reported:
            out.append("{} carries an implied payout weight with no sibling's payout to imply it from".format(
                ", ".join(label(n) for n in members)))
            continue
        keys = set()
        rates = []
        for node in reported:
            block = node.get("committeeDisbursements")
            if not isinstance(block, dict):
                out.append("{} is weighted by a payout it does not carry".format(label(node)))
                continue
            document = block.get("document") if isinstance(block.get("document"), dict) else {}
            period = block.get("period") if isinstance(block.get("period"), dict) else {}
            keys.add((document.get("sha256"), period.get("start"), period.get("end")))
            amount = block.get("amount")
            share = node.get("resolved_total_amount")
            if not isinstance(amount, (int, float)) or isinstance(amount, bool) or amount <= 0:
                out.append("{} is weighted by a payout that is not a positive figure".format(label(node)))
                continue
            if isinstance(share, (int, float)) and not isinstance(share, bool):
                rates.append((float(share) / float(amount), node))
        if len(keys) > 1:
            out.append("committees under {} are weighted by payouts from {} different statements or periods".format(
                parent_id, len(keys)))
        if rates:
            low = min(rate for rate, _ in rates)
            high = max(rate for rate, _ in rates)
            if low <= 0 or (high - low) / low > 1e-4:
                out.append("committees under {} are not divided in proportion to their payouts ({:.6g} to {:.6g} per dollar paid)".format(
                    parent_id, low, high))
        for node in members:
            if node.get("cost_basis") == "implied_disbursement_weight" and isinstance(node.get("committeeDisbursements"), dict):
                block = node["committeeDisbursements"]
                document = block.get("document") if isinstance(block.get("document"), dict) else {}
                period = block.get("period") if isinstance(block.get("period"), dict) else {}
                if (document.get("sha256"), period.get("start"), period.get("end")) in keys:
                    out.append("{} carries its own payout from the same statement and is given an implied one".format(label(node)))
    return out


def committee_disbursement_violations(node, block, docs, label, tree_parents, by_id):
    """Everything a `committeeDisbursements` block may claim, re-derived."""
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))  # noqa: E731
    node_id = str(node.get("id") or "")
    node_type = str(node.get("type") or "").strip().casefold()
    unit_kind = str(block.get("unitKind") or "committee")
    officer_row = HOUSE_OFFICER_DISBURSEMENT_ROWS.get(node_id)
    if unit_kind == HOUSE_OFFICER_UNIT_KIND:
        # A House officer's office: typed Office, directly under the House's
        # administrative grouping, mirrored by id, and nothing else.
        if node_type != "office" or node.get("synthetic"):
            say("carries a House officer's disbursements but is typed {!r}".format(node.get("type")))
            return out
        if tree_parents.get(node_id) != HOUSE_OFFICER_PARENT_ID:
            say("carries a House officer's disbursements but does not sit directly under {}".format(HOUSE_OFFICER_PARENT_ID))
            return out
        if officer_row is None:
            say("carries a House officer's disbursements under an id this gate does not mirror")
            return out
    elif unit_kind != "committee":
        say("marks its disbursements with unit kind {!r}, which this gate does not know".format(unit_kind))
        return out
    elif node_type != "committee":
        say("is typed {!r}; a chamber's committee disbursements sit on a node typed Committee only".format(node.get("type")))
        return out
    elif officer_row is not None:
        say("is a House officer's office but carries a committee's block")
        return out
    if str(node.get("cost_status") or "") in DISBURSEMENT_MEASURED:
        say("carries committee disbursements beside a measured cost")
    chamber = str(block.get("chamber") or "")
    if chamber not in DISBURSEMENT_CHAMBER_ROOTS:
        say("names chamber {!r}".format(chamber))
        return out
    if unit_kind == HOUSE_OFFICER_UNIT_KIND and chamber != "house":
        say("carries a House officer's disbursements from the {} document".format(chamber))
        return out
    if _disbursement_chamber(node_id, tree_parents) != chamber:
        say("cites the {} document but is not a committee of that chamber in the tree".format(chamber))
        return out
    if canonical_key(block.get("nodeName")) != canonical_key(node.get("name")):
        say("carries a block written for {!r}".format(block.get("nodeName")))
    if str(block.get("costBasis") or "") != "disbursements":
        say("files its block under basis {!r}".format(block.get("costBasis")))
    if str(block.get("scopeMatch") or "") != "proxy" or str(block.get("financialEvidenceStatus") or "") != "partial":
        say("claims more than a proxy graded partial")
    if not str(block.get("notTheCost") or "").strip():
        say("does not say the figure is not the cost")
    if "error" in docs:
        say("cannot be checked: {}".format(docs["error"]))
        return out
    doc = docs[chamber]
    document = block.get("document") if isinstance(block.get("document"), dict) else {}
    if document.get("sha256") != doc.get("sha256"):
        say("cites a digest the committed {} document does not have".format(chamber))
    if document.get("url") != doc.get("url"):
        say("cites {!r}, not the committed document's address".format(document.get("url")))
    period = block.get("period") if isinstance(block.get("period"), dict) else {}
    if period.get("start") != doc.get("start") or period.get("end") != doc.get("end"):
        say("states a period the document does not print")
    rule = str(block.get("matchRule") or "")
    labels = [str(x) for x in (block.get("listedNames") or [])]
    if rule not in DISBURSEMENT_MATCH_RULES or not labels:
        say("names no rule this gate knows ({!r}) or no label".format(rule))
        return out
    row = COMMITTEE_DISBURSEMENT_ROWS.get(node_id)
    if unit_kind == HOUSE_OFFICER_UNIT_KIND:
        row = ("house",) + officer_row
        if rule != "reviewed_row":
            say("reaches a House officer's office by {}, where only a reviewed row may".format(rule))
            return out
    if rule == "reviewed_row":
        if row is None or row[0] != chamber or tuple(labels) != row[2]:
            say("claims a reviewed identification this gate does not mirror for it")
            return out
        if canonical_key(row[1]) != canonical_key(node.get("name")):
            say("carries a reviewed row written for {!r}".format(row[1]))
    else:
        if row is not None or len(labels) != 1:
            say("is matched by name where a reviewed row governs it, or by name to several labels")
            return out
        printed = labels[0]
        if chamber == "house":
            parsed = re.match(r"^(?:FISCAL YEAR )?\d{4} (.+?)\s*$", printed)
            printed = parsed.group(1) if parsed else ""
        if rule == "committee_key_equal":
            key_of = disbursement_committee_key
        else:
            key_of = lambda name: committee_core_key(canonical_key(name))  # noqa: E731
        key = key_of(printed)
        peers = [
            other for other in by_id.values()
            if str(other.get("type") or "").strip().casefold() == "committee"
            and _disbursement_chamber(str(other.get("id") or ""), tree_parents) == chamber
            and key and key_of(other.get("name")) == key
        ]
        if not key or [str(p.get("id")) for p in peers] != [node_id]:
            say("is matched by {} to {!r}, which does not reduce to this committee alone".format(rule, labels[0]))
    # The components, re-derived from the document by the labels.
    expected = []
    if chamber == "house":
        for printed_label in labels:
            offices = doc["offices"].get(printed_label)
            if not offices:
                say("quotes {!r}, which the House's summary file does not carry".format(printed_label))
                return out
            for program, qtd in offices:
                if float(qtd) != 0:
                    expected.append((printed_label, program, qtd, float(qtd)))
        got = [(str(c.get("label")), str(c.get("program")), str(c.get("printed")), c.get("amount"))
               for c in block.get("components") or []]
        units = block.get("unitsEvidence") if isinstance(block.get("unitsEvidence"), dict) else {}
        if units.get("statementTotal") != doc.get("statementTotal"):
            say("bounds its scale by {!r}, not the statement's own marked total".format(units.get("statementTotal")))
        if not str(block.get("caveat") or "").strip():
            say("does not say the summary file omits the committee's earlier-year accounts")
        if unit_kind == HOUSE_OFFICER_UNIT_KIND:
            # Each component is an OFFICE TOTALS line closing a run of
            # programs; the block lists the run, and the file must print the
            # run and its programs' totals must sum to the office total.
            runs = {}
            for printed_label in labels:
                for program, qtd, programs in doc["runs"].get(printed_label, []):
                    runs[(printed_label, program, qtd)] = programs
            for component in block.get("components") or []:
                key = (str(component.get("label")), str(component.get("program")), str(component.get("printed")))
                listed = tuple((str(p.get("program")), str(p.get("printed")))
                               for p in (component.get("programsInOffice") or []))
                printed_run = runs.get(key)
                if printed_run is None or not listed or listed != printed_run:
                    say("lists programs under its office total {!r} that the file does not print in that run".format(key[2]))
                    continue
                if sum(round(float(q) * 100) for _, q in printed_run) != round(float(key[2]) * 100):
                    say("claims an office total {!r} that is not the sum of its programs' printed totals".format(key[2]))
            if "earlier-year" not in str(block.get("caveat") or ""):
                say("does not say the summary file omits the office's earlier-year accounts")
    else:
        for printed_label in labels:
            sections = doc["sections"].get(printed_label)
            if not sections:
                say("quotes {!r}, which the Senate report prints no summary for".format(printed_label))
                return out
            for funding, _page, net in sections:
                magnitude = float(net.lstrip("-").lstrip("$").replace(",", "") or 0)
                if magnitude != 0:
                    expected.append((printed_label, funding, net, magnitude if net.startswith("-") else -magnitude))
        got = [(str(c.get("label")), str(c.get("funding")), str(c.get("printed")), c.get("amount"))
               for c in block.get("components") or []]
    if sorted(got, key=str) != sorted(expected, key=str):
        say("lists components that are not the totals the document prints for {}".format(labels))
    total = round(sum(e[3] for e in expected), 2)
    amount = block.get("amount")
    if not isinstance(amount, (int, float)) or abs(float(amount) - total) > 0.005:
        say("publishes {} where the printed totals sum to {}".format(amount, total))
    stating = 1 if len(expected) == 1 else 0
    if block.get("documentsStatingTheFigure") != stating or block.get("componentCount") != len(expected):
        say("misstates how many components there are or whether a document prints the sum")
    estimate = node.get("resolved_total_amount")
    if (str(node.get("cost_status") or "") == "allocated" and isinstance(estimate, (int, float))
            and isinstance(amount, (int, float)) and abs(float(estimate) - float(amount)) < 0.005):
        say("publishes its disbursements as its estimate, to the cent")
    for url in node.get("sourceUrls") or []:
        if str(url) in (doc.get("url"), document.get("url")):
            say("puts the disbursement document among its own sources")
    return out


def walk(node, parent=None):
    """Yield (node, parent) for every dict node in the tree."""
    yield node, parent
    for child in node.get("children") or []:
        if isinstance(child, dict):
            yield from walk(child, node)


def amount_of(node):
    value = node.get("resolved_total_amount")
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number


def label(node):
    return "{} ({})".format(node.get("name") or "Unnamed Node", node.get("id") or "no-id")


class Gate:
    def __init__(self):
        self.failures = []

    def check(self, name, violations, detail=""):
        """Record a check. `violations` is a list of human-readable strings."""
        if violations:
            self.failures.append((name, violations))
            print("FAIL  {} — {} violation(s){}".format(name, len(violations), detail))
            for line in violations[:SAMPLE_LIMIT]:
                print("        {}".format(line))
            if len(violations) > SAMPLE_LIMIT:
                print("        … and {} more".format(len(violations) - SAMPLE_LIMIT))
        else:
            print("ok    {}{}".format(name, detail))


def check_review_queue(gate, queue_path, graph, nodes):
    """The review queue is served to the site too. A record the current
    discovery code could not produce must not be there."""
    try:
        records = json.loads(queue_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        gate.check("review queue is readable JSON", ["{}: {}".format(queue_path, error)])
        return
    if not isinstance(records, list):
        gate.check("review queue is a list", ["{} holds a {}".format(queue_path, type(records).__name__)])
        return
    published = {canonical_key(n.get("name")) for n in nodes}
    generated, duplicates, unchecked_dates, bad_parent_ids, duplicate_ids, fragments = [], [], [], [], [], []
    ids = Counter()
    node_ids = {str(n.get("id") or "") for n in nodes}
    for record in records:
        if not isinstance(record, dict):
            continue
        ids[str(record.get("id") or "")] += 1
        urls = [record.get("sourceUrl"), *(record.get("sourceUrls") if isinstance(record.get("sourceUrls"), list) else [])]
        if any(str(u or "").startswith("generated://") for u in urls):
            generated.append(label(record))
        if canonical_key(record.get("name")) in published:
            duplicates.append(label(record))
        elif is_federal_register_only(urls):
            extended = extends_published_name(canonical_key(record.get("name")), published)
            if extended:
                fragments.append("{} extends {!r}".format(label(record), extended))
        if record.get("lastVerified") and not (record.get("sourceUrls") or []):
            unchecked_dates.append(label(record))
        parent_id = record.get("possibleParentId")
        if parent_id and parent_id not in node_ids:
            bad_parent_ids.append("{} names parent id {!r}".format(label(record), parent_id))
    duplicate_ids = ["{} appears {} times".format(i, c) for i, c in ids.items() if c > 1]
    gate.check("review queue has no template-generated records", generated)
    gate.check("review queue has no records duplicating a published node", duplicates)
    gate.check("review queue has no Federal Register fragments extending a published name", fragments)
    gate.check("review queue claims no verification date without a source", unchecked_dates)
    gate.check("review queue parent ids exist in the graph", bad_parent_ids)
    gate.check("review queue has no duplicate ids", duplicate_ids)
    print("  review queue         : {:,} records".format(len(records)))


# A Federal Register notice names the agency it concerns and then goes on:
# "Office of Management and Budget Review", "... (OMB) Circular No". The old
# extractor kept such fragments. A name that is a published node's name plus
# trailing words is one, unless the trailing words open a unit of their own
# ("Department of Energy Office of Science").
ORG_UNIT_LEADING_WORDS = frozenset(
    "office bureau division directorate service administration center centre agency board "
    "commission institute laboratory program programme council corps command department".split()
)


def extends_published_name(name_key, published_keys):
    for published in published_keys:
        if published and name_key.startswith(published + " "):
            remainder = name_key[len(published) + 1 :].split()
            if remainder and remainder[0] not in ORG_UNIT_LEADING_WORDS:
                return published
    return None


PLACEMENT_EVIDENCE_PATH = PROJECT_ROOT / "data" / "verification" / "evidence.json"
PLACEMENT_SITES_PATH = PROJECT_ROOT / "data" / "verification" / "official_sites.json"


def placement_exporter_official(url):
    """`classify_source_url(url) == "official_site"`, mirrored stdlib-only.

    Not `is_official_site`: the exporter reads `urlparse(url).netloc` (so a port
    or userinfo is part of the "host"), and the question this gate asks is what
    the EXPORTER publishes. A `https://a.gov:8080/` page is not an official site
    to the exporter and would be to a hostname-based reading.
    """
    try:
        host = urlparse(str(url or "")).netloc.lower()
    except ValueError:
        return False
    if "federalregister.gov" in host:
        return False
    if any(host == d or host.endswith("." + d) for d in GOVERNMENT_DATASET_HOSTS):
        return False
    return host.endswith(".gov") or host.endswith(".mil")


def placement_sites_file_violations():
    """The sites file the placement checks read must be readable.

    Three checks compare the graph with `official_sites.json`, and with no file
    they have nothing to compare against. That may never happen silently: a
    missing or unparseable file is a violation of its own, so a renamed or
    corrupt file cannot switch the three checks off. `PLACEMENT_SITES_PATH = None`
    is the one way to say "this graph is not the committed one, do not compare
    it" (tests/conftest.py does, for graphs a test builds), and it is explicit.
    """
    chosen = globals()["PLACEMENT_SITES_PATH"]
    if chosen is None:
        return []
    path = Path(chosen)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return ["{} could not be read, so no placement claim was checked against the pages on record for its parent: {}".format(path, error)]
    if not isinstance(payload, dict):
        return ["{} is not an object keyed by node id, so no placement claim was checked against it".format(path)]
    return []


def official_sites_for_placement(sites_path=None):
    """node id -> candidate URLs of `official_sites.json`, or None when there is none to read.

    None means the three checks that use it compare nothing; `placement_sites_file_violations`
    is what refuses a file that should have been there.
    """
    chosen = sites_path if sites_path else globals()["PLACEMENT_SITES_PATH"]
    if chosen is None:
        return None
    path = Path(chosen)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    sites = {}
    for node_id, value in payload.items():
        if str(node_id).startswith("_"):
            continue
        urls = value if isinstance(value, list) else [value]
        cleaned = [u.strip() for u in urls if isinstance(u, str) and u.strip().startswith("http")]
        if cleaned:
            sites[str(node_id)] = cleaned
    return sites


def page_filed_under_parent(url, parent_id, sites):
    """Mirror of `evidence.page_on_record_for_parent`: sites None -> nothing to check."""
    if sites is None:
        return True
    if not parent_id or not url:
        return False
    key = document_key(str(url))
    return any(document_key(str(known)) == key for known in sites.get(str(parent_id), []))


def placement_urls_read_violations(nodes, tree_parents, label, evidence_path=None, sites=None):
    """`placementUrlsRead`: the pages a not-listed placement read, mirrored.

    The verifier records `urlsRead` on a `not_listed` placement block (only
    pages it actually read, never one that failed). The published field must be
    EXACTLY the set of pages the exporter's rule publishes from that record, for
    the parent the tree gives the node: the record's pages, each once, that the
    exporter classifies as an official site and that `official_sites.json` still
    files under that parent. Beside `placementVerified: true` it would say a
    page was read and did not list a unit the same node claims is listed; a URL
    the record does not carry would be a page nobody read; a page the exporter
    would not publish, or one the parent no longer carries, is not the parent's
    page; a block recorded against another parent says nothing about this edge;
    and a node that publishes SOME of the pages but not all is a negative that
    hides part of what was read. A negative with no such page left is not
    published at all. Read stdlib-only off the committed evidence and sites
    files (at call time, so a test may point them elsewhere).
    """
    path = Path(evidence_path) if evidence_path else Path(globals()["PLACEMENT_EVIDENCE_PATH"])
    try:
        records = json.loads(path.read_text(encoding="utf-8")).get("nodes") or {}
    except (OSError, ValueError, AttributeError):
        records = {}
    if sites is None:
        sites = official_sites_for_placement()
    out = []
    for node in nodes:
        node_id = str(node.get("id") or "")
        tree_parent = str(tree_parents.get(node_id) or "")
        record = records.get(node_id)
        block = record.get("placement") if isinstance(record, dict) else None
        carried = []
        if (
            isinstance(block, dict)
            and block.get("status") == "not_listed"
            and tree_parent
            and str(block.get("parentId") or "") == tree_parent
        ):
            carried = [str(u) for u in (block.get("urlsRead") or []) if isinstance(u, str)]
        expected = []
        for u in carried:
            if u and u not in expected and placement_exporter_official(u) and page_filed_under_parent(u, tree_parent, sites):
                expected.append(u)
        published = node.get("placementUrlsRead")
        if published is None:
            if node.get("placementVerified") is False and expected:
                out.append("{} was checked and not listed, and its record carries {} page(s) read that its parent still files, but the node does not publish them".format(label(node), len(expected)))
            elif node.get("placementVerified") is False and carried and sites is not None:
                out.append("{} publishes a negative placement though no page its record read is on record under its parent".format(label(node)))
            continue
        if node.get("placementVerified") is not False:
            out.append("{} publishes pages read beside placementVerified {!r}".format(label(node), node.get("placementVerified")))
            continue
        if not isinstance(published, list) or not published or not all(isinstance(u, str) and u for u in published):
            out.append("{} placementUrlsRead is not a non-empty list of URL strings".format(label(node)))
            continue
        if len(set(published)) != len(published):
            out.append("{} placementUrlsRead repeats a page".format(label(node)))
        if str(node.get("placementParentId") or "") != tree_parent:
            out.append("{} placementUrlsRead sits beside a parent the tree does not give".format(label(node)))
            continue
        if not carried:
            out.append("{} placementUrlsRead has no not-listed record for the parent the tree gives it".format(label(node)))
            continue
        for url in published:
            if not placement_exporter_official(url):
                out.append("{} placementUrlsRead names {!r}, which the exporter does not publish as an official page".format(label(node), url))
            elif url not in carried:
                out.append("{} placementUrlsRead names {!r}, which its record does not carry as read".format(label(node), url))
            elif not page_filed_under_parent(url, tree_parent, sites):
                out.append("{} placementUrlsRead names {!r}, which is not on record under its parent".format(label(node), url))
        missing = [u for u in expected if u not in published]
        if missing:
            out.append("{} placementUrlsRead leaves out {} of the page(s) its record read and its parent still files (e.g. {!r})".format(label(node), len(missing), missing[0]))
    return out


def placement_checkable_violations(nodes, tree_parents, label, sites=None):
    """`placementCheckable: false` is stamped exactly where the exporter stamps it.

    The exporter marks an organisation "could not be checked" only when it carries
    no placement claim and its tree parent has no entry in `official_sites.json`.
    So the stamp beside a parent that HAS pages on record is a lie about what was
    tried, and a node with no claim and no such parent that lacks the stamp reads
    as "no evidence recorded" where the truth is "no page to check against".
    """
    if sites is None:
        sites = official_sites_for_placement()
    if sites is None:
        return []
    out = []
    for node in nodes:
        node_id = str(node.get("id") or "")
        parent = tree_parents.get(node_id)
        if not parent or "position" in str(node.get("type") or "").casefold():
            continue
        stamped = node.get("placementCheckable") is False
        expected = node.get("placementVerified") is None and str(parent) not in sites
        if stamped and not expected:
            if node.get("placementVerified") is not None:
                out.append("{} is marked placement-uncheckable though it carries a placement claim".format(label(node)))
            else:
                out.append("{} is marked placement-uncheckable though its parent has pages on record".format(label(node)))
        elif expected and not stamped:
            out.append("{} has no placement claim and its parent has no page on record, but is not marked placement-uncheckable".format(label(node)))
    return out


def placement_page_on_record_violations(nodes, tree_parents, label, sites=None):
    """A page-derived placement claim needs its page on record for the tree parent.

    `name_labelled_on_parent_official_page` says the parent's own page lists the
    node; the page it cites must still be one `official_sites.json` files under
    the parent the tree gives the node. A parent whose entry was removed, or a
    page moved to another key, leaves a claim about a page nobody files there.
    """
    if sites is None:
        sites = official_sites_for_placement()
    if sites is None:
        return []
    out = []
    for node in nodes:
        if node.get("placementMethod") != "name_labelled_on_parent_official_page":
            continue
        node_id = str(node.get("id") or "")
        tree_parent = str(tree_parents.get(node_id) or "")
        url = node.get("placementUrl")
        if not page_filed_under_parent(url, tree_parent, sites):
            out.append("{} placementUrl {!r} is not a page on record under its parent".format(label(node), url))
    return out


def host_of(url):
    """The URL's real host, lowercased, or "".

    NOT `url.split("/")[2]`. That reads everything up to the first slash as the
    host, so `https://evil.com?x=.gov` and `https://evil.example.com#.gov` both
    passed the gate's `.gov`/`.mil` test, and `https://www.opm.gov@evil.com/`
    was read as opm.gov. `financial_evidence._validate_source_url` documents
    fixing exactly this in its own URL check; the gate still had the split in
    eight places, and a red team walked a non-government URL past the check
    literally named "claims a table rate with no .gov/.mil document behind it".
    """
    try:
        return (urlparse(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""


def is_federal_register_only(urls):
    hosts = []
    for url in urls:
        text = str(url or "")
        if text.startswith(("http://", "https://")):
            hosts.append(host_of(text))
    return bool(hosts) and all(h.endswith("federalregister.gov") for h in hosts)


def _within(curated, official, tolerance):
    """Is the curated string within `tolerance` of the official count? The
    same first-number-with-magnitudes reading the cascade uses, kept local so
    the gate stays stdlib-only; a wildly different figure is the finding, not
    a violation, so this only feeds the report."""
    import re as _re

    text = str(curated or "").replace(",", "")
    match = _re.search(r"(\d+(?:\.\d+)?)\s*(million|thousand|k|m)?", text, _re.I)
    if not match or not official:
        return True
    value = float(match.group(1))
    suffix = (match.group(2) or "").lower()
    value *= {"million": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3}.get(suffix, 1)
    if not value:
        return True
    return abs(value - official) <= tolerance * max(value, official)


def parent_name_of(node, parent_of, by_id):
    parent = by_id.get(parent_of.get(str(node.get("id") or "")))
    return (parent or {}).get("name")


def position_title_keys(name, parent_name):
    """The keys a curated position name answers to: itself, itself without a
    trailing qualifier that is the parent's own name or acronym, and each
    slash-separated alternative. The same reduction
    data_pipeline/verification/positions.py makes, mirrored here so the gate
    stays stdlib-only; tests/test_positions.py pins the two together."""
    text = str(name or "").strip()
    parent_keys = set()
    parent_text = str(parent_name or "").strip()
    if parent_text:
        parent_keys.add(canonical_key(parent_text))
        acronyms = re.findall(r"\(([^)]+)\)", parent_text)
        parent_keys.update(canonical_key(a) for a in acronyms)
        without = canonical_key(re.sub(r"\([^)]*\)", " ", parent_text))
        if without:
            parent_keys.add(without)
    core = text
    if "," in text:
        for index, char in enumerate(text):
            if char != ",":
                continue
            head, tail = text[:index].strip(), text[index + 1:].strip()
            if head and tail and canonical_key(tail) in parent_keys:
                core = head
                break
    keys = set()
    for candidate in (text, core):
        key = canonical_key(candidate)
        if key:
            keys.add(key)
        for part in str(candidate).split("/"):
            part_key = canonical_key(part)
            if part_key:
                keys.add(part_key)
    return keys or {canonical_key(text)}


def directory_name_keys(value):
    """The Federal Register's agency directory writes the head noun last
    ("Prisons Bureau", "Energy Department", "Inspector General Office, Energy
    Department"); the curated file writes "Bureau of Prisons". The same
    rewrite data_pipeline/verification/directories.py matches by, mirrored
    here so the gate stays stdlib-only; tests pin the two together."""
    text = str(value or "")
    if "," in text:
        core, _, tail = text.rpartition(",")
        # A qualifier ("…, Energy Department") is a scope, not part of the name.
        if tail.strip().endswith(("Department", "President", "Congress", "Agency", "Administration", "Commission")):
            text = core
    key = canonical_key(text)
    if not key:
        return set()
    keys = {key}
    tokens = key.split()
    heads = ("department", "office", "bureau", "administration", "agency", "service", "commission", "board",
             "corporation", "council", "institute", "center", "division", "foundation", "authority", "committee")
    if len(tokens) > 1 and tokens[-1] in heads:
        head, rest = tokens[-1], " ".join(tokens[:-1])
        for prep in ("of", "of the", "for", "on"):
            keys.add("{} {} {}".format(head, prep, rest))
    for k in list(keys):
        if k.startswith("united states "):
            keys.add(k[len("united states "):])
        else:
            keys.add("united states " + k)
    return keys


COMMITTEE_TYPES = {"committee", "subcommittee"}
MATCH_RULE_COMMITTEE = "committee_scaffolding_folded"
MATCH_RULE_ALIAS = "matched_on_a_recorded_alternative_name"
ALIAS_SCOPES = {"node", "organisation"}
#: `data/curation/node_aliases.json`, mirrored BY NODE ID for the reason the
#: Executive Schedule and White House tables are: an alias moved to another
#: node keeps a real alternative name and a real basis, and only a check tied
#: to the node's own identity catches it. The name is mirrored too, because
#: the row is written against one curated name and a rename must withdraw it.
#: `tests/test_node_aliases.py` pins this equal to the committed table.
NODE_ALIASES = {
    "exec-ind-misc-americorps": ("AmeriCorps", ("Corporation for National and Community Service",)),
    "exec-dept-doj-bop": ("Bureau of Prisons (BOP)", ("Federal Bureau of Prisons",)),
    "exec-vp": ("The Vice President of the United States", ("The Vice President",)),
    "jud-support-aousc": ("Administrative Office of U.S. Courts (AOUSC)",
                          ("Administrative Office of the United States Courts",)),
    "exec-dept-doc-noaa": ("NOAA — National Oceanic & Atmospheric Administration",
                           ("National Oceanic and Atmospheric Administration",)),
    "exec-dept-dot-fmcsa": ("Federal Motor Carrier Safety Admin (FMCSA)",
                            ("Federal Motor Carrier Safety Administration",)),
    "exec-dept-dot-nhtsa": ("National Highway Traffic Safety Admin (NHTSA)",
                            ("National Highway Traffic Safety Administration",)),
    "exec-dept-dot-phmsa": ("Pipeline & Hazardous Materials Safety Admin (PHMSA)",
                            ("Pipeline and Hazardous Materials Safety Administration",)),
    "exec-dept-defense-agency-darpa": ("DARPA", ("Defense Advanced Research Projects Agency",)),
    "exec-ind-misc-export-import-bank-of-the-u-s": ("Export-Import Bank of the U.S.",
                                                    ("Export-Import Bank",)),
    "exec-regulatory-bureau-of-consumer-financial-protection": (
        "Bureau of Consumer Financial Protection", ("Consumer Financial Protection Bureau",)),
    "exec-ind-misc-odni": ("Office of the Director of National Intelligence",
                           ("Office of the Director for National Intelligence",)),
    "exec-ind-misc-cigie": ("Council of the Inspectors General on Integrity and Efficiency",
                            ("Council of Inspectors General on Integrity and Efficiency",)),
    "exec-ind-misc-privacy-civil-liberties-oversight-board-pclob": (
        "Privacy & Civil Liberties Oversight Board (PCLOB)",
        ("Privacy and Civil Liberties and Oversight Board",)),
    "exec-dept-doj-div-enrd": ("Environment & Natural Resources Division",
                               ("Energy and Natural Resources Division",)),
}
#: The blocks an alias may never appear on. An alias is a claim about two
#: NAMES, and every one of these lands a NUMBER; each already has its own
#: reviewed table where a figure is at stake, and `CLAUDE.md` records why one
#: table serving both kinds of claim is dangerous (FedScope's "DEPARTMENT OF
#: THE ARMY" is a civilian department, the graph's "U.S. Army" the uniformed
#: service). The check is a string scan of the block as published, so a field
#: nobody anticipated cannot smuggle one in.
ALIAS_FORBIDDEN_BLOCKS = (
    "usaspendingOutlays", "auditedNetCost", "ombBudget", "employeesOfficial",
    "employeesOfficialSource", "cost_weight_dispute", "positionPayRate",
    "positionGradePay", "positionStatutoryPay", "positionSchedulePay",
    "positionReportedPay", "positionCurrentPay", "positionDerivedPay",
    "positionTierReferencePay", "positionMilitaryPay", "payrollOfficial",
)
#: Deliberately only this feature's own rule and field. `usaspendingOutlays`
#: carries a `nameAlias` of its OWN -- `USASPENDING_NAME_ALIASES`, a separate
#: reviewed table mirrored by node id in this file -- and that separation is
#: the point rather than a violation: a figure's alias is reviewed where the
#: figure is at stake. What must never appear on a money block is a name
#: reached through the EXISTENCE table, which is what these two strings mean.
ALIAS_MARKERS = (MATCH_RULE_ALIAS, "verificationAliasMatch")


#: `normalize_nodes.GOVERNMENT_DATASET_HOSTS`, mirrored stdlib-only. The
#: grading cap turns on the difference between "a .gov URL" and "an official
#: SITE": a FiscalData dataset URL and a Federal Register agency page are
#: both `.gov` and neither earns the +0.3 that makes a node `verified`, so a
#: node carrying only one of those is exactly the node one aliased document
#: could otherwise carry from 0.4 to 0.8. `tests/test_node_aliases.py` pins
#: this function equal to `classify_source_url` on the published graph.
GOVERNMENT_DATASET_HOSTS = ("fiscaldata.treasury.gov", "api.fiscaldata.treasury.gov", "api.usaspending.gov")


def is_official_site(url):
    host = host_of(url)
    if "federalregister.gov" in host:
        return False
    if any(host == d or host.endswith("." + d) for d in GOVERNMENT_DATASET_HOSTS):
        return False
    return host.endswith((".gov", ".mil"))


def alias_keys_for(node_id, by_id):
    """The canonical keys a node also answers to, or an empty set.

    Empty unless the node still carries the exact name the row was written
    against: a rename withdraws every alternative, here as in the pipeline.
    """
    known = NODE_ALIASES.get(str(node_id or ""))
    if not known:
        return set()
    node = (by_id or {}).get(str(node_id or ""))
    if node is None or str(node.get("name") or "") != known[0]:
        return set()
    return {canonical_key(a) for a in known[1]}
# A post confirmed by a label in its own organisation's page content. Mirrors
# data_pipeline.verification.evidence.METHOD_POST_ON_ORG_PAGE; the checks
# below and the coverage report both key off it.
POST_PAGE_METHOD = "name_labelled_on_its_organisations_official_page"

# OMB's Public Budget Database. The gate re-derives the figures from the
# committed package itself -- a stdlib zip+XML read, importing nothing from
# data_pipeline -- for the reason whitehouse_roster() is independent.
# The Combined Statement of Receipts, Outlays, and Balances, Part Three, the
# Legislative Branch chapter (combined_statement.py, CURATION.md Sec 22.8).
# Mirrored by node id: the printed titles of EVERY account the chapter prints
# for the unit, the phrase that finds them all, the unit total that closes
# them, and whether the Treasury files the account under another section than
# the branch this graph gives the node. Pinned equal to the module's table by
# tests/test_combined_statement.py.
COMBINED_STATEMENT_DIR = PROJECT_ROOT / "tests" / "fixtures" / "treasury" / "combined_statement" / "cs2025"
COMBINED_STATEMENT_CHAPTER = "c01"
COMBINED_STATEMENT_FISCAL_YEAR = 2025
COMBINED_STATEMENT_BRANCH_ID = "legislative-branch"
COMBINED_STATEMENT_SOURCE_TYPE = "treasury_combined_statement"
COMBINED_STATEMENT_UNITS_KIND = "chapter_total_equals_the_monthly_treasury_statements_line_to_the_cent"
COMBINED_STATEMENT_MEASURED = ("official", "root_total", "scaled_official")
COMBINED_STATEMENT_ROWS = {
    "leg-support-aoc-capitol-building": ("Capitol Building", ("Capitol Buildings, Architect of the Capitol",),
                                         "Capitol Buildings", "Architect of the Capitol", False),
    "leg-support-aoc-capitol-grounds": ("Capitol Grounds", ("Capitol Grounds, Architect of the Capitol",),
                                        "Capitol Grounds", "Architect of the Capitol", False),
    "leg-support-aoc-senate-office-buildings": ("Senate Office Buildings",
                                                ("Senate Office Buildings, Architect of the Capitol",),
                                                "Senate Office Buildings", "Architect of the Capitol", False),
    "leg-support-aoc-house-office-buildings": ("House Office Buildings",
                                               ("House Office Buildings, Architect of the Capitol",),
                                               "House Office Buildings", "Architect of the Capitol", False),
    "leg-support-aoc-capitol-power-plant": ("Capitol Power Plant", ("Capitol Power Plant, Architect of the Capitol",),
                                            "Capitol Power Plant", "Architect of the Capitol", False),
    "leg-support-aoc-capitol-visitor-center": ("Capitol Visitor Center", (
        "Capitol Visitor Center, Architect of the Capitol",
        "Capitol Visitor Center Revolving Fund, Architect of the Capitol",
    ), "Capitol Visitor Center", "Architect of the Capitol", False),
    "leg-support-loc-crs": ("Congressional Research Service",
                            ("Salaries and Expenses, Congressional Research Service, Library of Congress",),
                            "Congressional Research Service", "Library of Congress", False),
    "leg-support-loc-copyright": ("Copyright Office", (
        "Salaries and Expenses, Copyright Office, Library of Congress",
        "Payments to Copyright Owners, Copyright Office, Library of Congress",
    ), "Copyright Office", "Library of Congress", False),
    "leg-support-loc-nls": ("National Library Service for the Blind and Print Disabled (NLS)",
                            ("Salaries and Expenses, National Library Service for the Blind and Print Disabled, "
                             "Library of Congress",),
                            "National Library Service for the Blind", "Library of Congress", False),
    "leg-senate-admin-legal": ("Office of Senate Legal Counsel",
                               ("Salaries and Expenses, Office of Senate Legal Counsel, Senate",),
                               "Senate Legal Counsel", "Senate", False),
    "exec-ind-misc-macpac": ("Medicaid and CHIP Payment and Access Commission",
                             ("Medicaid and CHIP Payment and Access Commission",),
                             "Medicaid and CHIP Payment and Access Commission",
                             "Legislative Branch Boards and Commissions", True),
    "exec-ind-misc-medpac": ("Medicare Payment Advisory Commission",
                             ("Salaries and Expenses, Medicare Payment Advisory Commission",),
                             "Medicare Payment Advisory Commission",
                             "Legislative Branch Boards and Commissions", True),
    "leg-support-aoc-library-of-congress-buildings": (
        "Library of Congress Buildings",
        ("Structural and Mechanical Care, Library Buildings and Grounds, Architect of the Capitol",),
        "Library Buildings and Grounds", "Architect of the Capitol", False),
    "leg-support-aoc-capital-construction-and-operations": (
        "Capital Construction and Operations",
        ("Capital Construction and Operations, Architect of the Capitol",),
        "Capital Construction and Operations", "Architect of the Capitol", False),
    "leg-support-aoc-capitol-police-buildings-and-grounds": (
        "Capitol Police Buildings and Grounds",
        ("Capitol Police Buildings and Grounds, Architect of the Capitol",),
        "Capitol Police Buildings and Grounds", "Architect of the Capitol", False),
    "leg-support-uscc": ("U.S.-China Economic and Security Review Commission",
                         ("Salaries and Expenses, United States-China Economic and Security Review Commission",),
                         "China Economic and Security Review Commission", "Legislative Branch Boards and Commissions",
                         False),
}
_COMBINED_STATEMENT_DOCS = None


def _combined_statement_fixture(path):
    data = Path(path).read_bytes()
    meta = json.loads(Path(str(path) + ".meta.json").read_text(encoding="utf-8"))
    digest = hashlib.sha256(data).hexdigest()
    if meta.get("sha256") != digest:
        raise ValueError("{} is not the bytes its fetch recorded".format(Path(path).name))
    return data, meta, digest


def _combined_statement_cents(text):
    text = str(text or "").strip()
    if not re.fullmatch(r"-?[\d,]*\d\.\d\d", text):
        return None
    return int(text.replace(",", "").replace(".", ""))


def combined_statement_documents():
    """The chapter re-read from the committed XLSX with this gate's own
    reader, its arithmetic re-checked, its PDF's printed strings, and the
    September statement's line for the chapter, every digest recomputed."""
    global _COMBINED_STATEMENT_DOCS
    if _COMBINED_STATEMENT_DOCS is not None:
        return _COMBINED_STATEMENT_DOCS
    try:
        xlsx, xlsx_meta, xlsx_digest = _combined_statement_fixture(
            COMBINED_STATEMENT_DIR / (COMBINED_STATEMENT_CHAPTER + ".xlsx"))
        pdf, pdf_meta, pdf_digest = _combined_statement_fixture(
            COMBINED_STATEMENT_DIR / (COMBINED_STATEMENT_CHAPTER + ".pdf"))
        rows = _omb_sheet_rows(xlsx)
        accounts, totals, current = [], [], None
        period = re.compile(r"^(\d{4}(-\d{4})?|No Year|Subtotal)$")

        def close():
            if current is not None:
                current["cells"] = current["closed"] + [c for c in current["pending"] if c[1]]
                current["pending"] = []

        for index, raw in enumerate(rows):
            row = [str(cell or "").strip() for cell in raw] + [""] * 12
            if not any(row):
                continue
            if row[0].startswith("Total, "):
                close()
                current = None
                totals.append({"unit": row[0][len("Total, "):].strip(), "label": row[0], "printed": row[9], "row": index})
                continue
            if period.match(row[1]):
                if current is None:
                    raise ValueError("a data row sits outside any account")
                cell = (index, row[9] if _combined_statement_cents(row[9]) is not None else "")
                if not current["symbol"] and row[3] and row[4]:
                    current["symbol"] = "-".join(x for x in (row[2], row[3], row[4]) if x)
                if row[1] == "Subtotal":
                    current["closed"].append(cell)
                    current["pending"] = []
                else:
                    current["pending"].append(cell)
                continue
            if row[0] in ("Fund Resources:", "Appropriations, Outlays, and Balances"):
                continue
            if sum(1 for cell in row if cell) == 1 and row[0]:
                close()
                # Runs of whitespace collapsed, as the module's reader does: the
                # chapter prints "Capital Construction and Operations,  Architect
                # of the Capitol" with two spaces after the comma.
                current = {"title": " ".join(row[0].split()), "row": index, "closed": [], "pending": [], "symbol": "", "cells": []}
                accounts.append(current)
        close()
        accounts = [a for a in accounts if a["closed"] or a["pending"] or a["cells"]]
        previous, unit_sum, chapter_total = -1, 0, None
        for total in totals:
            members = [a for a in accounts if previous < a["row"] < total["row"]]
            if total is totals[-1] and not members:
                chapter_total = total
                break
            for account in members:
                account["unit"] = total["unit"]
                account["cents"] = sum(_combined_statement_cents(c[1]) or 0 for c in account["cells"])
            # A total that closes no account (the chapter's offsetting receipts,
            # printed as lines of their own) is not an account sum to check.
            if members and sum(a["cents"] for a in members) != _combined_statement_cents(total["printed"]):
                raise ValueError("Total, {} is not the sum of its accounts".format(total["unit"]))
            unit_sum += _combined_statement_cents(total["printed"])
            previous = total["row"]
        if chapter_total is None or unit_sum != _combined_statement_cents(chapter_total["printed"]):
            raise ValueError("the chapter's unit totals do not sum to its own total")
        blobs = []
        for match in re.finditer(rb"stream\r?\n(.*?)endstream", pdf, re.DOTALL):
            try:
                blobs.append(zlib.decompress(match.group(1)))
            except zlib.error:
                continue
        pdf_strings = b"".join(s[1:-1] for s in re.findall(rb"\((?:[^()\\]|\\.)*\)", b"".join(blobs))).decode(
            "latin-1", "ignore")
        statement_path = PROJECT_ROOT / "tests" / "fixtures" / "mts_table5_{}-09-30.json".format(
            COMBINED_STATEMENT_FISCAL_YEAR)
        statement, statement_meta, statement_digest = _combined_statement_fixture(statement_path)
        payload = json.loads(statement.decode("utf-8"))
        wanted = "Total--" + chapter_total["unit"]
        lines = [r for r in payload.get("rows") or [] if str(r.get("classification_desc") or "").strip() == wanted]
        if len(lines) != 1 or str(payload.get("record_date")) != "{}-09-30".format(COMBINED_STATEMENT_FISCAL_YEAR):
            raise ValueError("the September statement does not carry exactly one {!r}".format(wanted))
        line_raw = str(lines[0].get("current_fytd_net_outly_amt") or "").strip()
        if _combined_statement_cents(line_raw) != _combined_statement_cents(chapter_total["printed"]):
            raise ValueError("the chapter's total is not the September statement's line to the cent")
        _COMBINED_STATEMENT_DOCS = {
            "accounts": accounts, "chapterTotal": chapter_total,
            "xlsxSha256": xlsx_digest, "xlsxUrl": xlsx_meta.get("url"),
            "pdfSha256": pdf_digest, "pdfUrl": pdf_meta.get("url"), "pdfStrings": pdf_strings,
            "statement": {"label": wanted, "amountRaw": line_raw, "recordDate": payload.get("record_date"),
                          "documentSha256": statement_digest, "url": statement_meta.get("url")},
        }
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        _COMBINED_STATEMENT_DOCS = {"error": str(error)}
    return _COMBINED_STATEMENT_DOCS


def _combined_statement_branch(node_id, tree_parents):
    current = node_id
    while tree_parents.get(current):
        parent = tree_parents[current]
        if not tree_parents.get(parent):
            return current
        current = parent
    return None


def combined_statement_violations(node, block, docs, label, tree_parents):
    """Everything a `combinedStatementOutlays` block may claim, re-derived."""
    out = []
    say = lambda text: out.append("{} {}".format(label(node), text))  # noqa: E731
    node_id = str(node.get("id") or "")
    row = COMBINED_STATEMENT_ROWS.get(node_id)
    if row is None:
        say("carries a Combined Statement figure under an id this gate does not mirror")
        return out
    name, titles, phrase, unit, another = row
    type_text = str(node.get("type") or "").casefold()
    if node.get("synthetic") or any(w in type_text for w in ("position", "role", "office holder", "committee", "caucus")):
        say("carries a Combined Statement figure but is typed {!r}".format(node.get("type")))
        return out
    if canonical_key(node.get("name")) != canonical_key(name) or canonical_key(block.get("nodeName")) != canonical_key(name):
        say("carries a reviewed row written for {!r}".format(name))
    if str(block.get("costBasis") or "") != "net_outlays" or str(block.get("sourceType") or "") != COMBINED_STATEMENT_SOURCE_TYPE:
        say("files its block under basis {!r} from {!r}".format(block.get("costBasis"), block.get("sourceType")))
    if block.get("fiscalYear") != COMBINED_STATEMENT_FISCAL_YEAR or block.get("periodCoverage") != "full_fiscal_year":
        say("states a period the chapter does not cover")
    if str(block.get("scopeMatch") or "") != "proxy" or str(block.get("financialEvidenceStatus") or "") != "partial":
        say("claims more than a proxy graded partial")
    if str(block.get("matchRule") or "") != "reviewed_row" or not str(block.get("matchBasis") or "").strip():
        say("names no reviewed identification and basis")
    if not str(block.get("notTheCost") or "").strip():
        say("does not say the figure is not the cost")
    if str(block.get("unitsEvidenceKind") or "") != COMBINED_STATEMENT_UNITS_KIND:
        say("rests its scale on {!r}, not the chapter's reconciliation".format(block.get("unitsEvidenceKind")))
    if str(node.get("cost_status") or "") in COMBINED_STATEMENT_MEASURED:
        say("carries a Combined Statement figure beside a measured cost")
    if "error" in docs:
        say("cannot be checked: {}".format(docs["error"]))
        return out
    document = block.get("document") if isinstance(block.get("document"), dict) else {}
    if (document.get("xlsxSha256") != docs["xlsxSha256"] or document.get("pdfSha256") != docs["pdfSha256"]
            or document.get("xlsxUrl") != docs["xlsxUrl"] or document.get("pdfUrl") != docs["pdfUrl"]
            or document.get("chapter") != COMBINED_STATEMENT_CHAPTER
            or document.get("chapterSection") != docs["chapterTotal"]["unit"]):
        say("cites a document, digest or chapter that is not the committed chapter's")
    if block.get("sourceUrl") != docs["xlsxUrl"] or block.get("documentSha256") != docs["xlsxSha256"]:
        say("cites a source the committed chapter is not")
    scale = block.get("scaleReconciliation") if isinstance(block.get("scaleReconciliation"), dict) else {}
    chapter_line = scale.get("chapterTotal") if isinstance(scale.get("chapterTotal"), dict) else {}
    statement_line = scale.get("statementLine") if isinstance(scale.get("statementLine"), dict) else {}
    if (chapter_line.get("label") != docs["chapterTotal"]["label"]
            or chapter_line.get("amountRaw") != docs["chapterTotal"]["printed"]
            or chapter_line.get("documentSha256") != docs["xlsxSha256"]
            or statement_line.get("label") != docs["statement"]["label"]
            or statement_line.get("amountRaw") != docs["statement"]["amountRaw"]
            or statement_line.get("recordDate") != docs["statement"]["recordDate"]
            or statement_line.get("documentSha256") != docs["statement"]["documentSha256"]
            or statement_line.get("field") != "current_fytd_net_outly_amt"):
        say("carries a scale reconciliation that is not the committed chapter's and statement's")
    by_title = {}
    for account in docs["accounts"]:
        by_title.setdefault(account["title"], []).append(account)
    expected = []
    for title in titles:
        found = by_title.get(title) or []
        if len(found) != 1 or found[0].get("unit") != unit or len(found[0]["cells"]) != 1:
            say("names an account the chapter does not print once, under {}, in one cell: {!r}".format(unit, title))
            return out
        index, printed = found[0]["cells"][0]
        if printed not in docs["pdfStrings"]:
            say("quotes {} for {!r}, which the chapter's PDF does not print".format(printed, title))
        expected.append((title, printed, found[0]["symbol"], unit, index))
    unlisted = [a["title"] for a in docs["accounts"] if phrase.casefold() in a["title"].casefold() and a["title"] not in titles]
    if unlisted:
        say("omits an account the chapter prints for the unit: {}".format(unlisted))
    got = [(str(c.get("account")), str(c.get("printed")), str(c.get("accountSymbol")), str(c.get("chapterUnit")),
            c.get("rowIndex")) for c in block.get("components") or []]
    if got != expected:
        say("lists components that are not the accounts the chapter prints for it")
    for component in block.get("components") or []:
        cents = _combined_statement_cents(component.get("printed"))
        if cents is None or not isinstance(component.get("amount"), (int, float)) or round(float(component["amount"]) * 100) != cents:
            say("states a component amount that is not its printed figure")
    total = sum(_combined_statement_cents(e[1]) for e in expected)
    amount = block.get("amount")
    if not isinstance(amount, (int, float)) or isinstance(amount, bool) or round(float(amount) * 100) != total or total == 0:
        say("publishes {!r}, not the sum of its accounts' printed figures".format(amount))
    if _combined_statement_cents(block.get("amountRaw")) != total:
        say("prints an amountRaw that is not the sum")
    if block.get("componentCount") != len(expected) or block.get("documentsStatingTheFigure") != (1 if len(expected) == 1 else 0):
        say("miscounts its accounts or claims a sum is printed")
    section = block.get("treasurySection") if isinstance(block.get("treasurySection"), dict) else {}
    tree_another = _combined_statement_branch(node_id, tree_parents) != COMBINED_STATEMENT_BRANCH_ID
    if section.get("filedInAnotherSection") is not another or tree_another != another:
        say("marks its Treasury section {!r} where the tree and the reviewed row say {!r}".format(
            section.get("filedInAnotherSection"), tree_another))
    if section.get("chapter") != docs["chapterTotal"]["unit"]:
        say("names a chapter section the document does not print")
    if bool(section.get("note")) != another:
        say("says or omits that the Treasury files it under another section, wrongly")
    resolved = node.get("resolved_total_amount")
    if isinstance(resolved, (int, float)) and not isinstance(resolved, bool) and isinstance(amount, (int, float)) \
            and abs(float(resolved) - float(amount)) < 0.005:
        say("publishes its Combined Statement figure as its estimate")
    for url in (docs["xlsxUrl"], docs["pdfUrl"]):
        if url in (node.get("sourceUrls") or []):
            say("puts the chapter among its own sources")
    if "combined_statement" in str(node.get("verificationMethod") or ""):
        say("takes the chapter as its verification method")
    return out


DOLLAR_WEIGHT_CLASSES = ("disbursements", "combined_statement", "dollars")
POST_UNWEIGHTED_BASIS = "post_unweighted_beside_dollar_figures"
IMPLIED_DOLLAR_BASES = ("implied_budget_weight", "implied_combined_statement_weight", "implied_disbursement_weight")


def post_dollar_weight_violations(nodes, tree_parents, label):
    """A post takes no weight in a split by dollar figures, and keeps it elsewhere.

    Since 2026-10-21 (the owner's decision) a sibling set the cascade divides
    by a dollar class -- curated budgets, Combined Statement figures, a
    chamber's payouts -- gives a post no weight, so no share of real money is
    withheld from the units beside it and published as nobody's. In a
    headcount or subtree-size split a post still counts. So, read off the
    parent's own `child_cost_basis`: under a dollar-class parent every living
    post carries the unweighted basis and none carries an implied dollar
    weight; the unweighted basis sits only on a post, only under such a
    parent, and only beside a figure it does not publish.
    """
    by_id = {str(n.get("id") or ""): n for n in nodes}

    def is_post(node):
        type_text = str(node.get("type") or "").casefold()
        return any(w in type_text for w in ("position", "role", "office holder"))

    out = []
    for node in nodes:
        node_id = str(node.get("id") or "")
        basis = str(node.get("cost_basis") or "")
        parent = by_id.get(tree_parents.get(node_id) or "") or {}
        dollar_parent = str(parent.get("child_cost_basis") or "") in DOLLAR_WEIGHT_CLASSES
        living = str(node.get("lifecycle") or "") != "superseded"
        if basis == POST_UNWEIGHTED_BASIS:
            if not is_post(node):
                out.append("{} is a unit carrying the post's no-weight basis".format(label(node)))
            elif not dollar_parent:
                out.append("{} carries the no-weight basis under a parent divided by {!r}, not by dollar figures".format(
                    label(node), parent.get("child_cost_basis")))
            if node.get("resolved_total_amount") is not None:
                out.append("{} carries the no-weight basis beside a figure".format(label(node)))
        elif is_post(node) and living and dollar_parent:
            out.append("{} is a post weighted by {!r} in a split by dollar figures".format(label(node), basis))
        elif is_post(node) and basis in IMPLIED_DOLLAR_BASES and dollar_parent:
            out.append("{} is a post given an implied dollar weight".format(label(node)))
    return out


def combined_statement_weight_violations(nodes, tree_parents, label):
    """An estimate divided by the Combined Statement's figures, both ways.

    The cascade reads them as split weights only where EVERY sibling that is a
    unit (not a post) carries a block from the one chapter and year, the
    Treasury filing it in the graph's own section: then every such sibling
    must be weighted by it, in proportion; otherwise none may be, and a unit's
    share is never implied from them. Siblings are the allocated, living
    children of one tree parent -- the set the cascade divides.
    """
    out = []
    groups = {}
    for node in nodes:
        groups.setdefault(tree_parents.get(str(node.get("id") or "")), []).append(node)

    def is_post(node):
        type_text = str(node.get("type") or "").casefold()
        return any(w in type_text for w in ("position", "role", "office holder"))

    def usable_key(node):
        block = node.get("combinedStatementOutlays")
        if not isinstance(block, dict):
            return None
        section = block.get("treasurySection") if isinstance(block.get("treasurySection"), dict) else {}
        document = block.get("document") if isinstance(block.get("document"), dict) else {}
        amount = block.get("amount")
        if section.get("filedInAnotherSection") is not False or not isinstance(amount, (int, float)) or amount <= 0:
            return None
        key = (document.get("xlsxSha256"), block.get("fiscalYear"))
        return key if all(key) else None

    for parent_id, members in groups.items():
        living = [n for n in members if str(n.get("cost_status") or "") == "allocated"
                  and str(n.get("lifecycle") or "") != "superseded"]
        units = [n for n in living if not is_post(n)]
        weighted = [n for n in members if n.get("cost_basis") == "combined_statement_weight"]
        implied = [n for n in members if n.get("cost_basis") == "implied_combined_statement_weight"]
        # A weighted unit's share is an estimate. Since 2026-10-21 a post beside
        # these figures takes no weight at all (post_dollar_weight_violations),
        # so any implied weight here is refused, on a post or a unit.
        for node in weighted:
            if str(node.get("cost_status") or "") != "allocated":
                out.append("{} carries a Combined Statement weight on a {!r} figure".format(label(node), node.get("cost_status")))
        for node in implied:
            out.append("{} is a {} given a share implied from its siblings' Combined Statement figures".format(
                label(node), "post" if is_post(node) else "unit"))
        keys = {usable_key(n) for n in units}
        licensed = len(units) >= 2 and None not in keys and len(keys) == 1
        if licensed:
            for node in units:
                if node.get("cost_basis") != "combined_statement_weight":
                    out.append("{}: every unit under {} carries the Combined Statement's figure, but it is weighted by {!r}".format(
                        label(node), parent_id, node.get("cost_basis")))
        elif weighted or implied:
            out.append("units under {} are weighted by Combined Statement figures that not every unit beside them carries".format(parent_id))
            continue
        rates = []
        for node in weighted:
            share, block = node.get("resolved_total_amount"), node.get("combinedStatementOutlays") or {}
            if usable_key(node) is None:
                out.append("{} is weighted by a Combined Statement figure it cannot be weighted by".format(label(node)))
            elif isinstance(share, (int, float)) and not isinstance(share, bool):
                rates.append(float(share) / float(block["amount"]))
        if rates:
            low, high = min(rates), max(rates)
            if low <= 0 or (high - low) / low > 1e-4:
                out.append("units under {} are not divided in proportion to their Combined Statement figures ({:.6g} to {:.6g})".format(
                    parent_id, low, high))
    return out


OMB_PACKAGE = "BUDGET-2027-DB"
OMB_FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "omb" / (OMB_PACKAGE + ".zip")
OMB_ESTIMATE_SENTENCE = re.compile(
    r"Budget\s*estimates\s*for\s*the\s*current\s*fiscal\s*year\s*\(\s*((?:\d\s*){4})\)", re.I)


def _omb_sheet_rows(blob):
    """One xlsx member as a list of rows, stdlib only.

    An .xlsx is a zip of XML; the same fact `congress.read_xlsx_rows` uses,
    reimplemented here so the gate does not import the code it checks.
    """
    import xml.etree.ElementTree as _ET
    import zipfile as _zipfile

    book = _zipfile.ZipFile(io.BytesIO(blob))
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    shared = []
    if "xl/sharedStrings.xml" in book.namelist():
        for si in _ET.fromstring(book.read("xl/sharedStrings.xml")):
            shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
    rows = []
    for row in _ET.fromstring(book.read("xl/worksheets/sheet1.xml")).iter(ns + "row"):
        cells = []
        for cell in row.iter(ns + "c"):
            ref = cell.get("r") or ""
            letters = "".join(ch for ch in ref if ch.isalpha())
            index = 0
            for ch in letters:
                index = index * 26 + (ord(ch.upper()) - 64)
            index -= 1
            value = cell.find(ns + "v")
            text = "" if value is None else (value.text or "")
            if cell.get("t") == "s" and text.isdigit() and int(text) < len(shared):
                text = shared[int(text)]
            elif cell.get("t") == "inlineStr":
                node = cell.find(ns + "is")
                text = "".join(t.text or "" for t in node.iter(ns + "t")) if node is not None else ""
            while len(cells) <= index:
                cells.append("")
            cells[index] = text
        rows.append(cells)
    return rows


def _omb_guide_text(pdf):
    """The user's guide as prose. Mirrors omb_budget.guide_text, stdlib only."""
    import zlib as _zlib

    token = re.compile(rb"\((?:\\.|[^\\()])*\)|-?\d+(?:\.\d+)?|TJ|Tj|BT|ET|Td|TD|T\*|Tm")
    out = []
    for stream in re.findall(rb"stream\r?\n(.*?)endstream", pdf, re.S):
        try:
            body = _zlib.decompress(stream)
        except _zlib.error:
            continue
        if b"BT" not in body:
            continue
        for m in token.finditer(body):
            t = m.group(0)
            if t.startswith(b"("):
                text = re.sub(rb"\\([()\\])", rb"\1", t[1:-1])
                out.append(text.replace(b"\\n", b" ").replace(b"\\r", b" ").decode("latin-1"))
            elif t in (b"Td", b"TD", b"T*", b"Tm", b"ET"):
                out.append(" ")
            elif t not in (b"TJ", b"Tj", b"BT"):
                try:
                    if float(t) <= -120:
                        out.append(" ")
                except ValueError:
                    continue
    return re.sub(r"[ \t]+", " ", "".join(out))


def omb_database():
    """(last actual fiscal year, {agency: total}, {(agency, bureau): total}) per measure.

    Raises OSError/ValueError, which the caller turns into a violation.
    """
    if "database" in _OMB_CACHE:
        return _OMB_CACHE["database"]
    import hashlib as _hashlib
    import zipfile as _zipfile

    raw = OMB_FIXTURE.read_bytes()
    digest = _hashlib.sha256(raw).hexdigest()
    meta_path = OMB_FIXTURE.with_suffix(OMB_FIXTURE.suffix + ".meta.json")
    if meta_path.exists():
        recorded = (json.loads(meta_path.read_text(encoding="utf-8")) or {}).get("sha256")
        if recorded and recorded != digest:
            raise ValueError("{}: sha256 on disk {} does not match the fetch record {}".format(
                OMB_FIXTURE.name, digest, recorded))
    archive = _zipfile.ZipFile(io.BytesIO(raw))
    guide = _omb_guide_text(archive.read("{}/pdf/{}-4.pdf".format(OMB_PACKAGE, OMB_PACKAGE)))
    found = OMB_ESTIMATE_SENTENCE.search(guide)
    if not found:
        raise ValueError("the OMB guide does not state which years are estimates")
    last_actual = int(re.sub(r"\s+", "", found.group(1))) - 1

    measures = {}
    for measure, member in (("budget_authority", "1"), ("outlays", "2")):
        rows = _omb_sheet_rows(archive.read("{}/xls/{}-{}.xlsx".format(OMB_PACKAGE, OMB_PACKAGE, member)))
        header = rows[0]
        a_i, b_i = header.index("Agency Name"), header.index("Bureau Name")
        c_i = header.index("CGAC Agency Code")
        y_i = header.index(str(last_actual))
        agency, bureau, counts, cgac = {}, {}, {}, {}
        for row in rows[1:]:
            def get(i):
                return str((row[i] if i < len(row) else "") or "").strip()
            try:
                value = float((get(y_i) or "0").replace(",", ""))
            except ValueError:
                value = 0.0
            agency[get(a_i)] = agency.get(get(a_i), 0.0) + value
            key = (get(a_i), get(b_i))
            bureau[key] = bureau.get(key, 0.0) + value
            counts[get(a_i)] = counts.get(get(a_i), 0) + 1
            counts[key] = counts.get(key, 0) + 1
            if get(c_i):
                cgac.setdefault(get(a_i), set()).add(get(c_i))
        measures[measure] = (agency, bureau, counts, cgac)
    _OMB_CACHE["database"] = (last_actual, measures, digest)
    return _OMB_CACHE["database"]


# A post listed in its own organisation's entry in the United States
# Government Manual. Mirrors data_pipeline.verification.govman.METHOD.
GOVMAN_METHOD = "listed_in_its_organisations_us_government_manual_entry"
GOVMAN_ORG_METHOD = "listed_in_us_government_manual"
GOVMAN_ORG_PLACEMENT_METHOD = "listed_under_parent_in_us_government_manual"
#: The top-level office route (govman.TOP_LEVEL_OFFICE_METHOD) and the one
#: extension a principal row may add to its entry's heading.
GOVMAN_OFFICE_METHOD = "listed_as_its_own_entry_in_us_government_manual"
GOVMAN_OFFICE_STYLE_SUFFIX = "of the united states"
GOVMAN_PACKAGE = "GOVMAN-2025-12-31"
GOVMAN_DETAILS = "https://www.govinfo.gov/app/details"
GOVMAN_FIXTURE = (
    Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "govman" / (GOVMAN_PACKAGE + ".xml")
)
GOVMAN_ENTITY_TAGS = ("Entity", "SubEntityLevelOne", "SubEntityLevelTwo", "SubEntityLevelThree")
GOVMAN_SEPARATORS = set("-\u2013\u2014_ ")


_GOVMAN_CACHE = {}
_OMB_CACHE = {}


def govman_entries():
    """granule id -> (agency name, {canonical title key: printed title}).

    A SECOND, independent extraction of the rule
    `data_pipeline/verification/govman.py` applies, written stdlib-only and
    importing nothing from the module it checks -- the reason
    `whitehouse_roster()` is independent, and the reason the Executive
    Schedule mirror is pinned against the committed sections rather than
    copied from the code. `tests/test_govman.py` asserts the two agree on
    the real fixture, so they cannot drift apart silently.

    Raises OSError/ValueError, which the caller turns into a violation.
    """
    if "entries" in _GOVMAN_CACHE:
        return _GOVMAN_CACHE["entries"]
    import hashlib as _hashlib
    import xml.etree.ElementTree as _ET

    raw = GOVMAN_FIXTURE.read_bytes()
    digest = _hashlib.sha256(raw).hexdigest()
    meta_path = GOVMAN_FIXTURE.with_suffix(GOVMAN_FIXTURE.suffix + ".meta.json")
    if meta_path.exists():
        recorded = (json.loads(meta_path.read_text(encoding="utf-8")) or {}).get("sha256")
        if recorded and recorded != digest:
            raise ValueError(
                "{}: sha256 on disk {} does not match the fetch record {}".format(
                    GOVMAN_FIXTURE.name, digest, recorded))

    def flat(value):
        return " ".join(str(value or "").split())

    def separator(text):
        return bool(text) and set(text) <= GOVMAN_SEPARATORS

    def all_caps(text):
        letters = [c for c in text if c.isalpha()]
        return bool(letters) and all(c.isupper() for c in letters)

    entries = {}
    parents = {}  # granule -> the enclosing entity's printed name, or None at the top
    # granule -> the two texts a description may be read from: the FIRST
    # MissionStatement record's paragraph, and the first non-empty
    # Detail/Paragraph under ProgramAndActivities in document order. Nothing
    # else in the entry is descriptive text, so nothing else is read.
    descriptions = {}

    def description_texts(element):
        mission = None
        statement = element.find("MissionStatement")
        if statement is not None:
            first = statement.find("Record")
            if first is not None:
                mission = flat(first.findtext("Paragraph")) or None
        opening = None
        programmes = element.find("ProgramAndActivities")
        if programmes is not None:
            for paragraph in programmes.findall(".//Detail/Paragraph"):
                text = flat(paragraph.text)
                if text:
                    opening = text
                    break
        return {"mission": mission, "opening": opening}

    def visit(element, parent_name=None):
        if element.tag in GOVMAN_ENTITY_TAGS:
            name = flat(element.findtext("AgencyName"))
            entity_id = (element.get("EntityId") or "").strip()
            if name and entity_id.isdigit():
                parents["{}-{:03d}".format(GOVMAN_PACKAGE, int(entity_id))] = parent_name
                parent_for_children = name
            else:
                parent_for_children = parent_name
        else:
            parent_for_children = parent_name
        if element.tag in GOVMAN_ENTITY_TAGS and (element.get("EntityId") or "").strip().isdigit() and flat(element.findtext("AgencyName")):
                titles = {}
                tables = element.find("LeaderShipTables")
                for table in (tables.findall("LeaderShipTable") if tables is not None else []):
                    if flat(table.findtext("Header")) not in ("", "*"):
                        continue
                    governed = False
                    for row in table.findall("LeaderShipTableValues/Values"):
                        # TitleColumnValue only. NameColumnValue is a living
                        # person and is never read, here or in the module.
                        title = flat(row.findtext("TitleColumnValue"))
                        if not title:
                            continue
                        if separator(title):
                            governed = False
                            continue
                        if all_caps(title):
                            # The caps row is a title in its own right (the
                            # principal's, as printed); it governs what follows.
                            titles.setdefault(canonical_key(title), []).append(title)
                            governed = True
                            continue
                        if governed:
                            continue
                        titles.setdefault(canonical_key(title), []).append(title)
                granule = "{}-{:03d}".format(GOVMAN_PACKAGE, int(entity_id))
                entries[granule] = (name, titles)
                descriptions[granule] = description_texts(element)
        children = element.find("Childrens")
        if children is not None:
            for sub in children:
                visit(sub, parent_for_children)

    for entity in _ET.parse(GOVMAN_FIXTURE).getroot():
        visit(entity, None)
    _GOVMAN_CACHE["entries"] = entries
    _GOVMAN_CACHE["parents"] = parents
    _GOVMAN_CACHE["descriptions"] = descriptions
    _GOVMAN_CACHE["digest"] = digest
    return entries


def govman_parents():
    """granule id -> the name of the entity the Manual files it under, from
    the same independent parse as govman_entries()."""
    govman_entries()
    return _GOVMAN_CACHE.get("parents", {})


def govman_descriptions():
    """granule id -> {"mission": ..., "opening": ...}, the two texts a
    description may be read from, and the package digest, from the same
    independent parse as govman_entries()."""
    govman_entries()
    return _GOVMAN_CACHE.get("descriptions", {}), _GOVMAN_CACHE.get("digest")


# Mirrors data_pipeline.verification.govman: the bound on a published
# description, the two kinds, and the element path each is read from.
GOVMAN_DESCRIPTION_MAX_CHARS = 600
GOVMAN_DESCRIPTION_PATHS = {
    "mission_statement": "MissionStatement/Record[1]/Paragraph",
    "opening_paragraph": "ProgramAndActivities//Detail/Paragraph[first non-empty]",
}
# An opening paragraph about the unit's website rather than the unit, mirrored
# from the module: a closed list that only ever withholds a description.
GOVMAN_NAVIGATION_NOTE_MARKERS = ("organizational chart", "organization chart", "web page", "website")
# A sentence boundary, mirrored from the module: a terminator after a
# lower-case letter, digit or closing mark, then whitespace and a capital.
GOVMAN_SENTENCE_BOUNDARY = re.compile(
    r'(?<=[a-z0-9\)\]"”’])[.!?]["”’)]*(?=\s+[A-Z"“(])'
)


# The signature block of a published Federal Register document. Mirrors
# data_pipeline.verification.federal_register_signatures; the reader below is
# a SECOND, independent stdlib extraction that imports nothing from the module
# it checks, the shape govman_entries() and whitehouse_roster() already use.
FR_SIGNATURE_METHOD = "signed_a_federal_register_document"
FR_SIGNATURE_SOURCE = "federal_register_signature"
FR_SIGNATURE_DIR = (
    Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "federal_register" / "signatures"
)
FR_DOCUMENT_URL = "https://www.federalregister.gov/d/{}"
FR_DOCUMENT_MEDIA_TYPE = "text/plain"
FR_MIN_POST_TOKENS = 2
FR_MAX_BLOCK_LINES = 8
FR_NAME_LINE = re.compile(r"^(?:[A-Z][A-Za-z'’.\-]*\.?)(?:\s+[A-Z][A-Za-z'’.\-]*\.?){0,4},$")
# Mirrors data_pipeline.verification.directories.HEAD_NOUNS /
# HEAD_PREPOSITIONS; tests/test_federal_register_signatures.py pins
# fr_agency_keys equal to federal_register_name_keys on every agency name the
# committed listings print, so the two cannot drift.
FR_HEAD_NOUNS = (
    "department", "office", "bureau", "administration", "agency", "service", "commission", "board",
    "corporation", "council", "institute", "center", "division", "foundation", "authority", "committee",
)
FR_HEAD_PREPOSITIONS = ("of", "of the", "for", "on")

_FR_SIGNATURE_CACHE = {}


def fr_agency_keys(name):
    """The canonical keys a Federal Register agency name may answer to."""
    key = canonical_key(name)
    if not key:
        return set()
    keys = {key}
    tokens = key.split()
    if len(tokens) > 1 and tokens[-1] in FR_HEAD_NOUNS:
        head, rest = tokens[-1], " ".join(tokens[:-1])
        for prep in FR_HEAD_PREPOSITIONS:
            keys.add("{} {} {}".format(head, prep, rest))
    for k in list(keys):
        if k.startswith("united states "):
            keys.add(k[len("united states "):])
        else:
            keys.add("united states " + k)
    return {k for k in keys if k}


def fr_signature_title(text, document_number):
    """The title a document's signature block prints, re-derived here.

    The name line is located ONLY so that the title can be taken from below
    it: what is returned is built from the lines after the name line, so this
    function cannot return the signer's name either.
    """
    marker = "[FR Doc. {} Filed".format(document_number)
    lines = text.split("\n")
    fr_doc_at = None
    for i, line in enumerate(lines):
        if line.strip().startswith(marker):
            fr_doc_at = i
            break
    if fr_doc_at is None:
        return None
    name_at = None
    for j in range(fr_doc_at - 1, max(-1, fr_doc_at - 1 - FR_MAX_BLOCK_LINES), -1):
        stripped = lines[j].strip()
        if not stripped:
            break
        if FR_NAME_LINE.match(stripped):
            name_at = j
            break
    if name_at is None:
        return None
    title = " ".join(" ".join(lines[name_at + 1:fr_doc_at]).split())
    # Mirrors federal_register_signatures.MARKUP_CHARACTERS / HTML_ENTITY: a
    # tag or an HTML entity is markup and refuses the block; a bare ampersand
    # is not, because this graph names units "Health & Human Services".
    if not title or "<" in title or ">" in title or re.search(r"&[#A-Za-z][A-Za-z0-9]*;", title):
        return None
    if not title.endswith("."):
        return None
    return title[:-1].strip() or None


def fr_signature_documents():
    """document number -> what the committed fixtures say about it.

    {"title": the signature title, "agencies": [names the API listing prints],
     "publicationDate", "signingDate", "sha256", "url"}. Every digest is
    recomputed from the bytes. Raises OSError/ValueError for the caller.
    """
    if "documents" in _FR_SIGNATURE_CACHE:
        return _FR_SIGNATURE_CACHE["documents"]
    import hashlib as _hashlib

    def read(path):
        meta_path = path.with_name(path.name + ".meta.json")
        if not meta_path.exists():
            raise ValueError("{} has no .meta.json beside it".format(path.name))
        meta = json.loads(meta_path.read_text(encoding="utf-8")) or {}
        raw = path.read_bytes()
        digest = _hashlib.sha256(raw).hexdigest()
        recorded = str(meta.get("sha256") or "").lower()
        if not recorded or recorded != digest:
            raise ValueError(
                "{}: sha256 on disk {} does not match the fetch record {!r}".format(
                    path.name, digest, recorded))
        return raw, digest, meta

    listed = {}
    for path in sorted((FR_SIGNATURE_DIR / "index").glob("*.json")):
        if path.name.endswith(".meta.json"):
            continue
        raw, _digest, _meta = read(path)
        payload = json.loads(raw.decode("utf-8"))
        for row in payload.get("results") or []:
            number = str((row or {}).get("document_number") or "").strip()
            if not number or number in listed:
                continue
            listed[number] = {
                "agencies": [" ".join(str((a or {}).get("name") or (a or {}).get("raw_name") or "").split())
                             for a in (row.get("agencies") or [])
                             if " ".join(str((a or {}).get("name") or (a or {}).get("raw_name") or "").split())],
                "publicationDate": row.get("publication_date") or None,
                "signingDate": row.get("signing_date") or None,
                "documentTitle": " ".join(str(row.get("title") or "").split()),
                "documentType": " ".join(str(row.get("type") or "").split()),
            }
    documents = {}
    for number, row in listed.items():
        path = FR_SIGNATURE_DIR / "documents" / (number + ".txt")
        if not path.exists():
            continue
        raw, digest, meta = read(path)
        if str(meta.get("content_type") or "").split(";")[0].strip() != FR_DOCUMENT_MEDIA_TYPE:
            continue
        entry = dict(row)
        entry.update({"title": fr_signature_title(raw.decode("utf-8", "replace"), number),
                      "sha256": digest, "url": str(meta.get("url") or "")})
        documents[number] = entry
    _FR_SIGNATURE_CACHE["documents"] = documents
    return documents


def list_subcommittee_key(key):
    """Mirror of data_pipeline.verification.congress.subcommittee_key on an
    already-canonical key: the type word set aside on either side and nothing
    else. 'subcommittee on the constitution' -> 'constitution'; 'east asia and
    pacific subcommittee' -> 'east asia and pacific'; a 'permanent
    subcommittee on ...' is untouched. tests/test_congress.py pins the two
    together."""
    text = str(key or "").strip()
    if text.startswith("subcommittee on "):
        text = text[len("subcommittee on "):]
    if text.startswith("the "):
        text = text[len("the "):]
    if text.endswith(" subcommittee"):
        text = text[: -len(" subcommittee")]
    return text.strip()


#: Mirror of data_pipeline.verification.no_document, stdlib-only by design
#: (this file imports nothing from data_pipeline); tests/test_no_document.py
#: pins every mirror below equal to the module's own.
NO_DOCUMENT_FIELD = "verificationNoDocument"
NO_DOCUMENT_NAME_FLOOR_KINDS = ("curated_count_label", "name_too_generic")
NO_DOCUMENT_LEDGER_KINDS = (
    "editorial_grouping", "covered_by_parent", "no_public_page_known",
    "not_on_a_gov_host", "host_refuses_crawler", "page_read_does_not_name_it",
)
NO_DOCUMENT_PROBE_KINDS = ("host_refuses_crawler", "page_read_does_not_name_it")
NO_DOCUMENT_NOTE_CHARS = 320
NO_DOCUMENT_LEDGER_DIR = PROJECT_ROOT / "data" / "audit" / "nominations"
NO_DOCUMENT_RENAMES_PATH = PROJECT_ROOT / "data" / "curation" / "unit_renames.json"
# Mirrors of evidence.COUNT_LABEL_PATTERN, the count-in-prose segments and
# GENERIC_SINGLE_TOKENS: the verifier's floor on a NAME, recomputed here from
# the node's current name so a block cannot outlive a rename.
_NO_DOCUMENT_COUNT_LABEL = re.compile(r"\(\s*[≈~]?\d[\d,]*\s*\+?\s*(?:[A-Za-z .&-]{0,30})?\)|\(\s*\d+\s*\)|\b\d+\s*\+")
_NO_DOCUMENT_SEGMENT = re.compile(r"\s*[—–]\s*|\s+[-]\s+")
_NO_DOCUMENT_PARENTHETICAL = re.compile(r"\(([^)]*)\)")
_NO_DOCUMENT_CARDINAL = re.compile(r"^\d[\d,]*$")
_NO_DOCUMENT_WORD = re.compile(r"[^\s(),./]+")
NO_DOCUMENT_GENERIC_SINGLE_TOKENS = frozenset(
    "defense energy personnel cybersecurity seapower airland constitution security policy operations "
    "administration management leadership committees districts offices staff research development "
    "science engineering geosciences education health justice labor commerce interior state treasury".split()
)


def no_document_states_a_count(name):
    parts = []
    for segment in _NO_DOCUMENT_SEGMENT.split(str(name or "")):
        parts.append(_NO_DOCUMENT_PARENTHETICAL.sub(" ", segment))
        parts.extend(_NO_DOCUMENT_PARENTHETICAL.findall(segment))
    for segment in parts:
        tokens = _NO_DOCUMENT_WORD.findall(segment)
        for index, token in enumerate(tokens):
            if not _NO_DOCUMENT_CARDINAL.match(token):
                continue
            for later in tokens[index + 1:]:
                if later.isalpha() and later.lower().endswith("s"):
                    return True
    return False


def no_document_name_floor(name):
    """Mirror of evidence.uncheckable_reason for an ORGANISATION's name: the
    kind the floor gives, or None where the name could be a label."""
    text = str(name or "").strip()
    if not text:
        return "empty_name"
    if _NO_DOCUMENT_COUNT_LABEL.search(text):
        return "curated_count_label"
    key = canonical_key(text)
    if not key:
        return "no_canonical_key"
    if no_document_states_a_count(text):
        return "curated_count_label"
    tokens = key.split()
    if len(tokens) == 1 and (len(key) < 4 or key in NO_DOCUMENT_GENERIC_SINGLE_TOKENS):
        return "name_too_generic"
    return None


def no_document_read_ledger(ledger_dir):
    """Mirror of no_document.read_source_ledger: the LATEST record per node by
    nominatedAt, then file order, with the file's name under `_file`."""
    records, stamps = {}, {}
    directory = Path(ledger_dir)
    if not directory.is_dir():
        return records
    for order, path in enumerate(sorted(directory.glob("source-*.jsonl"))):
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("id"):
                node_id = str(record["id"])
                stamp = (str(record.get("nominatedAt") or ""), order)
                if node_id not in stamps or stamp >= stamps[node_id]:
                    stamps[node_id] = stamp
                    record = dict(record)
                    record["_file"] = path.name
                    records[node_id] = record
    return records


def no_document_rename_dates(path):
    out = {}
    table_path = Path(path)
    if not table_path.is_file():
        return out
    try:
        table = json.loads(table_path.read_text(encoding="utf-8"))
    except ValueError:
        return out
    for row in table.get("renames") or []:
        if isinstance(row, dict) and row.get("id") and row.get("addedOn"):
            if str(row["addedOn"]) > out.get(str(row["id"]), ""):
                out[str(row["id"])] = str(row["addedOn"])
    return out


def no_document_is_current_organisation(node):
    if is_post(node):
        return False
    type_text = str(node.get("type") or "").casefold()
    if node.get("synthetic") or "treasury accounting line" in type_text or "caucus" in type_text:
        return False
    return str(node.get("lifecycle") or "") != "superseded"


def no_document_violations(nodes, label, ledger_dir=NO_DOCUMENT_LEDGER_DIR, renames_path=NO_DOCUMENT_RENAMES_PATH, today=None):
    """A recorded reason no official document can be read for a unit is
    checked in both directions: every block is the verifier's own name floor
    recomputed from the node's current name, or the nomination ledger's LATEST
    record for the node quoted field for field; and every organisation whose
    name trips the floor and carries no method and no unread record carries
    the block. Refused: a block on a post, a line or a replaced unit; beside a
    method or an unread record; a kind this pipeline does not produce; a name
    the node no longer carries; a ledger block whose record is not the latest,
    nominates a page, carries another reason, date, run, file or note, was
    written before the node was renamed, or needs a probe and has none, or a
    probe off every .gov/.mil host; and any key the module never writes."""
    from datetime import date

    ledger = no_document_read_ledger(ledger_dir)
    renames = no_document_rename_dates(renames_path)
    today = today or date.today()
    out = []
    # The other direction is owed only by a graph the pass has run over: a
    # graph carrying no block anywhere was built before the field existed (or
    # is a test fixture built by hand), and refusing every count-label name
    # in it would report a missing pass as a hundred missing blocks.
    pass_ran = any(isinstance(n.get(NO_DOCUMENT_FIELD), dict) for n in nodes)
    for node in nodes:
        block = node.get(NO_DOCUMENT_FIELD)
        if block is None:
            if (pass_ran and no_document_is_current_organisation(node) and not node.get("verificationMethod")
                    and not isinstance(node.get("verificationUnread"), dict)
                    and no_document_name_floor(node.get("name")) in NO_DOCUMENT_NAME_FLOOR_KINDS
                    and node.get("id") != "the-constitution-of-the-united-states"):
                out.append("{} trips the verifier's name floor and carries no verificationNoDocument block".format(label(node)))
            continue
        if not isinstance(block, dict):
            out.append("{} verificationNoDocument is not an object".format(label(node)))
            continue
        if not no_document_is_current_organisation(node):
            out.append("{} carries verificationNoDocument on a post, a line or a replaced unit".format(label(node)))
        if node.get("verificationMethod"):
            out.append("{} says no document can be read beside verificationMethod {!r}".format(label(node), node.get("verificationMethod")))
        if isinstance(node.get("verificationUnread"), dict):
            out.append("{} says no document can be read beside an unread record for a queued page".format(label(node)))
        kind = str(block.get("kind") or "")
        if kind not in NO_DOCUMENT_NAME_FLOOR_KINDS + NO_DOCUMENT_LEDGER_KINDS:
            out.append("{} verificationNoDocument.kind {!r} is not one this pipeline produces".format(label(node), kind))
            continue
        if str(block.get("name") or "") != str(node.get("name") or ""):
            out.append("{} verificationNoDocument names {!r}, not the node's name".format(label(node), block.get("name")))
        if kind in NO_DOCUMENT_NAME_FLOOR_KINDS:
            if block.get("basis") != "verifier_name_floor":
                out.append("{} name-floor block claims basis {!r}".format(label(node), block.get("basis")))
            if no_document_name_floor(node.get("name")) != kind:
                out.append("{} claims the name floor {!r}, which the name {!r} does not trip".format(label(node), kind, node.get("name")))
            extra = set(block) - {"kind", "basis", "name"}
            if extra:
                out.append("{} name-floor block carries keys the module never writes: {}".format(label(node), sorted(extra)))
            continue
        if block.get("basis") != "nomination_ledger":
            out.append("{} ledger block claims basis {!r}".format(label(node), block.get("basis")))
        record = ledger.get(str(node.get("id") or ""))
        if not record:
            out.append("{} cites the nomination ledger, which has no record for it".format(label(node)))
            continue
        if not record.get("noCandidate"):
            out.append("{} cites a ledger record that NOMINATES a page rather than declining one".format(label(node)))
        if str(record.get("reason") or "") != kind:
            out.append("{} claims {!r}; the ledger's latest record says {!r}".format(label(node), kind, record.get("reason")))
        recorded = str(block.get("recordedAt") or "")
        if recorded != str(record.get("nominatedAt") or "") or len(recorded) < 10:
            out.append("{} recordedAt {!r} is not the ledger record's nominatedAt".format(label(node), recorded))
        else:
            try:
                if date.fromisoformat(recorded[:10]) > today:
                    out.append("{} recordedAt {!r} is in the future".format(label(node), recorded))
            except ValueError:
                out.append("{} recordedAt {!r} is not an ISO date".format(label(node), recorded))
        renamed_on = renames.get(str(node.get("id") or ""))
        if renamed_on and recorded and renamed_on > recorded[:10]:
            out.append("{} was renamed on {} after the ledger record of {}".format(label(node), renamed_on, recorded[:10]))
        meta = block.get("ledger") if isinstance(block.get("ledger"), dict) else {}
        if str(meta.get("file") or "") != str(record.get("_file") or "") or str(meta.get("run") or "") != str(record.get("run") or ""):
            out.append("{} ledger file/run {!r} is not the record's ({!r}, {!r})".format(label(node), meta, record.get("_file"), record.get("run")))
        if str(block.get("note") or "") != str(record.get("note") or "")[:NO_DOCUMENT_NOTE_CHARS]:
            out.append("{} quotes a note the ledger record does not carry".format(label(node)))
        probe = block.get("probe")
        record_probe = record.get("probe") if isinstance(record.get("probe"), dict) else None
        if kind in NO_DOCUMENT_PROBE_KINDS and not isinstance(probe, dict):
            out.append("{} claims {!r} with no probe".format(label(node), kind))
        if isinstance(probe, dict):
            if not record_probe or str(probe.get("url") or "") != str(record_probe.get("url") or "") or str(probe.get("verdict") or "") != str(record_probe.get("verdict") or ""):
                out.append("{} probe is not the ledger record's".format(label(node)))
            host = urlparse(str(probe.get("url") or "")).netloc.lower()
            if not host.endswith((".gov", ".mil")):
                out.append("{} probe cites a non-official host {!r}".format(label(node), host))
        extra = set(block) - {"kind", "basis", "name", "recordedAt", "ledger", "note", "probe"}
        if extra:
            out.append("{} ledger block carries keys the module never writes: {}".format(label(node), sorted(extra)))
    return out


#: Mirror of data_pipeline.verification.cost_no_document, stdlib-only by
#: design; tests/test_cost_no_document.py pins the vocabulary, the document
#: labels and every universe equal to the module's on the committed fixtures.
COST_NO_DOCUMENT_FIELD = "costNoDocument"
COST_NO_DOCUMENT_KIND_NONE = "no_held_document_names_it"
COST_NO_DOCUMENT_KIND_NAMED = "named_in_a_held_document_without_a_licensed_figure"
COST_NO_DOCUMENT_SOURCED_FIGURES = ("usaspendingOutlays", "combinedStatementOutlays", "ombBudget", "auditedNetCost",
                                    "committeeDisbursements")
COST_NO_DOCUMENT_COMMITTEE_WORDS = ("committee", "subcommittee", "caucus")
COST_NO_DOCUMENT_LABELS = {
    "monthly_treasury_statement": "Monthly Treasury Statement, Table 5 (every line, headers included)",
    "treasury_combined_statement_c01": "Treasury Combined Statement of Receipts, Outlays, and Balances, chapter c01 (unit totals and account titles)",
    "omb_public_budget_database": "OMB Public Budget Database (agency, bureau and account names, budget authority and outlays)",
    "usaspending_agency_lists": "USAspending toptier agency list and the committed bureau (sub-component) lists",
    "treasury_statement_of_net_cost": "Treasury Statement of Net Cost (reporting entities)",
    "house_statement_of_disbursements": "House Statement of Disbursements, summary (organisations, the fiscal-year prefix set aside)",
    "senate_secretary_report": "Report of the Secretary of the Senate, Part II (committee headings)",
}
_COST_NO_DOCUMENT_HOUSE_ORG = re.compile(r"^(?:FISCAL YEAR )?(\d{4}) (.+?)\s*$")
_COST_NO_DOCUMENT_UNIVERSES = {}


def _cost_no_document_keys(values):
    out = {}
    for value in values:
        text = str(value or "").strip()
        key = canonical_key(text)
        if key and key not in out:
            out[key] = text
    return out


def cost_no_document_universes(graph):
    """Mirror of cost_no_document.document_universes: the unit names every held
    money document prints, re-read from the committed fixtures with this
    gate's own readers. Keyed by document id, in the module's order."""
    import csv as _csv
    import hashlib as _hashlib
    import zipfile as _zipfile

    summary = graph.get("__budgetSummary") if isinstance(graph.get("__budgetSummary"), dict) else {}
    record_date = str(summary.get("record_date") or "")[:10]
    cache_key = record_date
    if cache_key in _COST_NO_DOCUMENT_UNIVERSES:
        return _COST_NO_DOCUMENT_UNIVERSES[cache_key]
    fixtures = PROJECT_ROOT / "tests" / "fixtures"
    universes = []
    mts_path = fixtures / "mts_table5_{}.json".format(record_date)
    if record_date and mts_path.is_file():
        raw = mts_path.read_bytes()
        payload = json.loads(raw.decode("utf-8"))
        universes.append({"id": "monthly_treasury_statement", "version": "statement of {}".format(payload.get("record_date") or record_date),
                          "sha256": _hashlib.sha256(raw).hexdigest(),
                          "names": _cost_no_document_keys(r.get("classification_desc") for r in payload.get("rows") or [] if isinstance(r, dict))})
    docs = combined_statement_documents()
    if "error" not in docs:
        values = []
        for account in docs["accounts"]:
            values.append(account.get("title"))
            values.append(account.get("unit"))
        universes.append({"id": "treasury_combined_statement_c01", "version": "FY{}".format(COMBINED_STATEMENT_FISCAL_YEAR),
                          "sha256": docs["xlsxSha256"], "names": _cost_no_document_keys(values)})
    omb_raw = OMB_FIXTURE.read_bytes()
    last_actual = omb_database()[0]
    archive = _zipfile.ZipFile(io.BytesIO(omb_raw))
    values = []
    for member in ("1", "2"):
        rows = _omb_sheet_rows(archive.read("{}/xls/{}-{}.xlsx".format(OMB_PACKAGE, OMB_PACKAGE, member)))
        header = rows[0]
        columns = [header.index(c) for c in ("Agency Name", "Bureau Name", "Account Name") if c in header]
        for row in rows[1:]:
            for index in columns:
                if index < len(row):
                    values.append(row[index])
    universes.append({"id": "omb_public_budget_database",
                      "version": "package {}, last actual year FY{}".format(OMB_PACKAGE, last_actual),
                      "sha256": _hashlib.sha256(omb_raw).hexdigest(), "names": _cost_no_document_keys(values)})
    toptier = fixtures / "usaspending" / "toptier_agencies.json"
    values, digests, files = [], [_hashlib.sha256(toptier.read_bytes()).hexdigest()], 1
    for row in json.loads(toptier.read_text(encoding="utf-8")).get("results") or []:
        values.append(row.get("agency_name"))
        values.append(row.get("abbreviation"))
    for path in sorted((fixtures / "usaspending" / "sub_components").glob("*.json")):
        if path.name.endswith(".meta.json"):
            continue
        files += 1
        digests.append(_hashlib.sha256(path.read_bytes()).hexdigest())
        for row in json.loads(path.read_text(encoding="utf-8")).get("results") or []:
            values.append(row.get("name"))
    universes.append({"id": "usaspending_agency_lists", "version": "{} files".format(files),
                      "sha256": _hashlib.sha256("\n".join(digests).encode("ascii")).hexdigest(),
                      "names": _cost_no_document_keys(values)})
    net_path = fixtures / "treasury" / "net_cost" / "statement_net_cost_2025-09-30.json"
    net_raw = net_path.read_bytes()
    net_rows = (json.loads(net_raw.decode("utf-8")).get("data") or [])
    years = sorted({str(r.get("stmt_fiscal_year") or "") for r in net_rows if isinstance(r, dict) and r.get("stmt_fiscal_year")})
    universes.append({"id": "treasury_statement_of_net_cost", "version": "FY{}".format(years[-1]) if years else "FY2025",
                      "sha256": _hashlib.sha256(net_raw).hexdigest(),
                      "names": _cost_no_document_keys(r.get("agency_nm") for r in net_rows if isinstance(r, dict))})
    house_raw = DISBURSEMENT_HOUSE_CSV.read_bytes()
    values = []
    for row in _csv.reader(io.StringIO(house_raw.decode("utf-8-sig"))):
        if row:
            found = _COST_NO_DOCUMENT_HOUSE_ORG.match(str(row[0] or "").strip())
            if found:
                values.append(found.group(2))
    universes.append({"id": "house_statement_of_disbursements", "version": "April 1 - June 30, 2026",
                      "sha256": _hashlib.sha256(house_raw).hexdigest(), "names": _cost_no_document_keys(values)})
    senate_raw = DISBURSEMENT_SENATE_PDF.read_bytes()
    heading = re.compile(r"STATEMENT OF EXPENDITURES ([A-Z][A-Z ,.'&-]+?) (S\.RES\. \S+ \(\d+TH\)|COMMITTEE ON [A-Z ]+ - FY \d{4}) "
                         r"EXPENSES OF INQUIRIES AND INVESTIGATIONS (B-[\d-]+)")
    period_re = re.compile(r"NET EXPENDITURES FOR THE PERIOD OF \d\d/\d\d/\d{4} THRU \d\d/\d\d/\d{4} \(\$\)")
    labels, printed = [], None
    for text in _disbursement_pdf_pages(senate_raw, b"ORGANIZ"):
        found = heading.findall(text)
        if len(found) != 1:
            continue
        labels.append(found[0][0].strip())
        period = period_re.search(text)
        if period and printed is None:
            printed = period.group(0)
    universes.append({"id": "senate_secretary_report", "version": printed or "October 1, 2025 - March 31, 2026",
                      "sha256": _hashlib.sha256(senate_raw).hexdigest(), "names": _cost_no_document_keys(labels)})
    result = [u for u in universes if u["names"]]
    _COST_NO_DOCUMENT_UNIVERSES[cache_key] = result
    return result


def cost_no_document_takes_block(node):
    if is_post(node):
        return False
    type_text = str(node.get("type") or "").casefold()
    if node.get("synthetic") or "treasury accounting line" in type_text or any(w in type_text for w in COST_NO_DOCUMENT_COMMITTEE_WORDS):
        return False
    if str(node.get("lifecycle") or "") == "superseded":
        return False
    if str(node.get("cost_status") or "") not in ("allocated", "scaled_official"):
        return False
    return not any(isinstance(node.get(f), dict) for f in COST_NO_DOCUMENT_SOURCED_FIGURES)


def cost_no_document_violations(nodes, graph, label):
    """An explained blank is re-derived from the committed money documents:
    every block's document list is the fixtures' (id, label, version, digest,
    distinct names), its name hits are recomputed by canonical-key equality,
    its kind follows from the hits, and it sits only on an organisation left
    with an apportioned estimate and no sourced figure of another kind. In the
    other direction every such organisation carries one, once the pass has run."""
    try:
        universes = cost_no_document_universes(graph)
    except (OSError, ValueError, KeyError, IndexError) as error:
        return ["the money documents could not be re-read for the explained blanks: {}".format(error)]
    expected_docs = [{"id": u["id"], "document": COST_NO_DOCUMENT_LABELS.get(u["id"]), "version": u["version"],
                      "sha256": u["sha256"], "namesChecked": len(u["names"])} for u in universes]
    out = []
    pass_ran = any(isinstance(n.get(COST_NO_DOCUMENT_FIELD), dict) for n in nodes)
    for node in nodes:
        block = node.get(COST_NO_DOCUMENT_FIELD)
        takes = cost_no_document_takes_block(node) and node.get("id") != "the-constitution-of-the-united-states"
        if block is None:
            if pass_ran and takes:
                out.append("{} is left with only an estimate and carries no costNoDocument block".format(label(node)))
            continue
        if not isinstance(block, dict):
            out.append("{} costNoDocument is not an object".format(label(node)))
            continue
        if not takes:
            out.append("{} carries an explained blank on a node that is not an organisation left with only an estimate".format(label(node)))
        if str(block.get("name") or "") != str(node.get("name") or ""):
            out.append("{} costNoDocument names {!r}, not the node's name".format(label(node), block.get("name")))
        key = canonical_key(node.get("name"))
        hits = [{"document": u["id"], "printed": u["names"][key]} for u in universes if key in u["names"]]
        got_hits = block.get("namedIn")
        if not isinstance(got_hits, list) or [(str(h.get("document")), str(h.get("printed"))) for h in got_hits if isinstance(h, dict)] != [(h["document"], h["printed"]) for h in hits]:
            out.append("{} costNoDocument.namedIn is not what the held documents print for this name".format(label(node)))
        kind = str(block.get("kind") or "")
        expected_kind = COST_NO_DOCUMENT_KIND_NAMED if hits else COST_NO_DOCUMENT_KIND_NONE
        if kind != expected_kind:
            out.append("{} costNoDocument.kind {!r}; the documents say {!r}".format(label(node), kind, expected_kind))
        docs = block.get("documents")
        if not isinstance(docs, list):
            out.append("{} costNoDocument lists no documents".format(label(node)))
        else:
            got = [{"id": str(d.get("id")), "document": str(d.get("document")), "version": str(d.get("version")),
                    "sha256": str(d.get("sha256")), "namesChecked": d.get("namesChecked")} for d in docs if isinstance(d, dict)]
            want = [dict(d, document=str(d["document"])) for d in expected_docs]
            if [dict(d) for d in got] != want:
                out.append("{} costNoDocument.documents is not the committed documents' list (ids, labels, versions, digests, counts)".format(label(node)))
            for d in docs:
                if isinstance(d, dict) and set(d) - {"id", "document", "version", "file", "sha256", "namesChecked"}:
                    out.append("{} costNoDocument document carries keys the module never writes".format(label(node)))
                    break
        extra = set(block) - {"kind", "name", "namedIn", "documents"}
        if extra:
            out.append("{} costNoDocument carries keys the module never writes: {}".format(label(node), sorted(extra)))
    return out


#: Mirror of data_pipeline.verification.pay_no_document, stdlib-only by
#: design; tests/test_pay_no_document.py pins the vocabulary, the document
#: labels and every title universe equal to the module's on the committed
#: fixtures.
PAY_NO_DOCUMENT_FIELD = "payNoDocument"
PAY_NO_DOCUMENT_ROOT_FIELD = "__heldPayDocuments"
PAY_NO_DOCUMENT_REF = "heldPayDocuments"
PAY_NO_DOCUMENT_KIND_NONE = "no_held_pay_document_prints_the_title"
PAY_NO_DOCUMENT_KIND_NAMED = "title_printed_in_a_held_pay_document_without_a_row_reaching_this_post"
PAY_NO_DOCUMENT_REASONS = ("unreached", "multiplicity", "listed_no_rate", "beneath_replaced_unit")
PAY_NO_DOCUMENT_LABELS = {
    "executive_schedule_5_usc_5312_5316": "5 U.S.C. §§5312–5316, the Executive Schedule (every position the five sections enumerate)",
    "opm_current_plum_export": "OPM's current Plum Book export (the title of every Filled or Vacant row; incumbent columns never read)",
    "opm_plum_archive": "OPM's PLUM archive of the previous administration (the title of every row; incumbent columns never read)",
    "whitehouse_staff_report": "the White House Office's Annual Report to Congress on White House Staff (the title of every row; names discarded)",
    "us_government_manual_leadership_tables": "the United States Government Manual's leadership tables (every row the complete-title rule admits; names never read)",
    "schedule_8_enlisted_footnote": "Schedule 8 of the pay-adjustment order, the enlisted footnote (the senior enlisted advisers it names)",
}
#: Every pay field a blank may not sit beside. Mirrors pay_documents.PAY_FIELDS;
#: tests/test_pay_no_document.py pins the two equal.
PAY_NO_DOCUMENT_PAY_FIELDS = (
    "positionPayRate", "positionGradePay", "positionCurrentPay", "positionSchedulePay", "positionStatutoryPay",
    "positionDerivedPay", "positionTierPay", "positionTierReferencePay", "positionReportedPay", "positionMilitaryPay",
)
PLUM_ARCHIVE_FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "opm" / "plum" / "plum-archive-biden-administration.csv"
#: The Executive Schedule's body paragraphs as uscode.house.gov marks them up,
#: and the Code's closing footnote-reference element; mirrors
#: statutory_schedule._BODY, _TRAILING_FOOTNOTE_REF, _HEADING, MIN/MAX_TITLE_CHARS.
_PAY_ES_BODY = re.compile(r'<p class="statutory-body[^"]*">(.*?)</p>', re.S)
_PAY_ES_TRAILING_REF = re.compile(r'(?:&nbsp;|\s)*<sup>\s*<a href="#\d{4}_\d+_target" name="\d{4}_\d+">\d+</a>\s*</sup>\s*$')
_PAY_ES_HEADING = re.compile(r"^level\s+[ivx]+\b", re.IGNORECASE)
_PAY_ES_TITLE_CHARS = (6, 140)
_PAY_NO_DOCUMENT_UNIVERSES = {}


def _pay_executive_schedule_titles():
    """Every position the five committed sections enumerate, by the module's
    own shallow rule: a body paragraph ending in a full stop (or closed by the
    Code's footnote-reference element), not a Level heading, 6-140 characters,
    at least two canonical tokens. Returns (titles, joined digest)."""
    import hashlib as _hashlib
    import html as _html

    titles, digests = [], []
    for section in ("5312", "5313", "5314", "5315", "5316"):
        raw = (US_CODE_BASIS_FIXTURE_DIR / "exec_schedule_{}.html".format(section)).read_bytes()
        digests.append(_hashlib.sha256(raw).hexdigest())
        for fragment in _PAY_ES_BODY.findall(raw.decode("utf-8", errors="replace")):
            stripped = _PAY_ES_TRAILING_REF.sub("", fragment, count=1)
            closed_by_mark = stripped != fragment
            text = " ".join(_html.unescape(re.sub(r"<[^>]+>", "", stripped)).split())
            if not text or _PAY_ES_HEADING.match(text):
                continue
            if text.endswith("."):
                title = text[:-1].strip()
            elif closed_by_mark:
                title = text
            else:
                continue
            if not (_PAY_ES_TITLE_CHARS[0] <= len(title) <= _PAY_ES_TITLE_CHARS[1]):
                continue
            key = canonical_key(title)
            if not key or len(key.split()) < 2:
                continue
            titles.append(title)
    return titles, _hashlib.sha256("\n".join(digests).encode("ascii")).hexdigest()


def pay_no_document_universes():
    """Mirror of pay_no_document.document_universes: the titles every held
    title-listing pay document prints, re-read from the committed fixtures
    with this gate's own readers, in the module's order."""
    import csv as _csv
    import hashlib as _hashlib

    if "all" in _PAY_NO_DOCUMENT_UNIVERSES:
        return _PAY_NO_DOCUMENT_UNIVERSES["all"]
    universes = []
    es_titles, es_digest = _pay_executive_schedule_titles()
    universes.append({"id": "executive_schedule_5_usc_5312_5316", "version": "the five sections as committed",
                      "sha256": es_digest, "names": _cost_no_document_keys(es_titles)})
    export = plum_current_export()
    if export:
        universes.append({"id": "opm_current_plum_export", "version": "fetched {}".format(export["fetched_at"][:10]),
                          "sha256": export["sha256"],
                          "names": _cost_no_document_keys(key[2] for key, entry in export["index"].items() if entry["live"])})
    raw = PLUM_ARCHIVE_FIXTURE.read_bytes()
    meta = json.loads(PLUM_ARCHIVE_FIXTURE.with_name(PLUM_ARCHIVE_FIXTURE.name + ".meta.json").read_text(encoding="utf-8"))
    titles = []
    for row in _csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline="")):
        if str(row.get("AgencyName") or "").strip() and str(row.get("PositionTitle") or "").strip():
            titles.append(str(row.get("PositionTitle") or "").strip())
    universes.append({"id": "opm_plum_archive", "version": "fetched {}".format(str(meta.get("fetched_at") or "")[:10]),
                      "sha256": _hashlib.sha256(raw).hexdigest(), "names": _cost_no_document_keys(titles)})
    roster_titles = whitehouse_roster_titles()
    if roster_titles:
        universes.append({"id": "whitehouse_staff_report", "version": "as of {}".format(WHITEHOUSE_REPORT_AS_OF_TEXT),
                          "sha256": _hashlib.sha256(WHITEHOUSE_REPORT_FIXTURE.read_bytes()).hexdigest(),
                          "names": _cost_no_document_keys(roster_titles)})
    entries = govman_entries()
    titles = []
    for _name, by_key in entries.values():
        for printed in by_key.values():
            titles.extend(printed)
    universes.append({"id": "us_government_manual_leadership_tables", "version": "edition {}".format(GOVMAN_PACKAGE[len("GOVMAN-"):]),
                      "sha256": _GOVMAN_CACHE["digest"], "names": _cost_no_document_keys(titles)})
    schedule = military_schedule_8()
    if "error" not in schedule:
        universes.append({"id": "schedule_8_enlisted_footnote", "version": "effective January 1, {}".format(schedule["year"]),
                          "sha256": schedule["sha256"],
                          "names": _cost_no_document_keys(t["title"] for t in schedule["footnote"]["titles"])})
    result = [u for u in universes if u["names"]]
    _PAY_NO_DOCUMENT_UNIVERSES["all"] = result
    return result


def pay_no_document_reason(node, beneath_replaced):
    """The reason a blank carries, or None where none belongs: a post that is
    not a Treasury line, with no pay claim and no employer block. Mirrors
    pay_no_document.takes_block (report_unpriced_positions.classify's order)."""
    if not is_post(node):
        return None
    if node.get("synthetic") or "treasury accounting line" in str(node.get("type") or "").casefold():
        return None
    if any(isinstance(node.get(f), dict) for f in PAY_NO_DOCUMENT_PAY_FIELDS):
        return None
    employer = node.get("positionEmployer")
    if isinstance(employer, dict) and employer.get("federallyPaid") is False:
        return None
    if beneath_replaced:
        return "beneath_replaced_unit"
    if node.get("representsPosts"):
        return "multiplicity"
    if isinstance(node.get("positionListing"), dict) or isinstance(node.get("positionCurrentListing"), dict):
        return "listed_no_rate"
    return "unreached"


def pay_no_document_violations(graph, label):
    """The pay blank is re-derived from the committed pay documents: the root's
    `__heldPayDocuments` list is the fixtures' (id, label, version, digest,
    distinct titles), every block refers to it and counts it, its title hits
    are recomputed by canonical-key equality, its kind follows from the hits,
    its reason is the unpriced report's, and it sits only on a post with no pay
    claim and no employer block. In the other direction every such post carries
    one, once the pass has run."""
    try:
        universes = pay_no_document_universes()
    except (OSError, ValueError, KeyError, IndexError) as error:
        return ["the pay documents could not be re-read for the pay blanks: {}".format(error)]
    expected_docs = [{"id": u["id"], "document": PAY_NO_DOCUMENT_LABELS.get(u["id"]), "version": u["version"],
                      "sha256": u["sha256"], "titlesChecked": len(u["names"])} for u in universes]
    out = []
    # (node, beneath a replaced unit?) for every node, the way the report walks
    stack = [(graph, False)]
    rows = []
    while stack:
        node, replaced = stack.pop()
        replaced = replaced or str(node.get("lifecycle") or "") == "superseded"
        rows.append((node, replaced))
        for child in node.get("children") or []:
            if isinstance(child, dict):
                stack.append((child, replaced))
    pass_ran = any(isinstance(n.get(PAY_NO_DOCUMENT_FIELD), dict) for n, _ in rows)
    held = graph.get(PAY_NO_DOCUMENT_ROOT_FIELD)
    if pass_ran:
        if not isinstance(held, list):
            out.append("the root carries no __heldPayDocuments list while posts carry pay blanks referring to it")
        else:
            got = [{"id": str(d.get("id")), "document": str(d.get("document")), "version": str(d.get("version")),
                    "sha256": str(d.get("sha256")), "titlesChecked": d.get("titlesChecked")} for d in held if isinstance(d, dict)]
            if got != [dict(d, document=str(d["document"])) for d in expected_docs]:
                out.append("the root's __heldPayDocuments is not the committed pay documents' list (ids, labels, versions, digests, counts)")
            for d in held:
                if isinstance(d, dict) and set(d) - {"id", "document", "version", "file", "sha256", "titlesChecked"}:
                    out.append("a __heldPayDocuments entry carries keys the module never writes")
                    break
    elif held is not None:
        out.append("the root carries __heldPayDocuments while no post carries a pay blank")
    for node, replaced in rows:
        block = node.get(PAY_NO_DOCUMENT_FIELD)
        reason = pay_no_document_reason(node, replaced) if node is not graph else None
        if block is None:
            if pass_ran and reason is not None:
                out.append("{} is a post no document prices and carries no payNoDocument block".format(label(node)))
            continue
        if not isinstance(block, dict):
            out.append("{} payNoDocument is not an object".format(label(node)))
            continue
        if reason is None:
            out.append("{} carries a pay blank on a node that is not a post left with no pay claim and no employer block".format(label(node)))
        elif str(block.get("reason") or "") != reason:
            out.append("{} payNoDocument.reason {!r}; the unpriced report's reason is {!r}".format(label(node), block.get("reason"), reason))
        if str(block.get("name") or "") != str(node.get("name") or ""):
            out.append("{} payNoDocument names {!r}, not the node's name".format(label(node), block.get("name")))
        key = canonical_key(node.get("name"))
        hits = [{"document": u["id"], "printed": u["names"][key]} for u in universes if key in u["names"]]
        got_hits = block.get("namedIn")
        if not isinstance(got_hits, list) or [(str(h.get("document")), str(h.get("printed"))) for h in got_hits if isinstance(h, dict)] != [(h["document"], h["printed"]) for h in hits]:
            out.append("{} payNoDocument.namedIn is not what the held pay documents print for this title".format(label(node)))
        expected_kind = PAY_NO_DOCUMENT_KIND_NAMED if hits else PAY_NO_DOCUMENT_KIND_NONE
        if str(block.get("kind") or "") != expected_kind:
            out.append("{} payNoDocument.kind {!r}; the documents say {!r}".format(label(node), block.get("kind"), expected_kind))
        if block.get("documentsRef") != PAY_NO_DOCUMENT_REF:
            out.append("{} payNoDocument does not refer to the root's held-document list".format(label(node)))
        if block.get("documentsChecked") != len(expected_docs):
            out.append("{} payNoDocument says {!r} documents were checked; the committed list holds {}".format(label(node), block.get("documentsChecked"), len(expected_docs)))
        extra = set(block) - {"kind", "reason", "name", "namedIn", "documentsRef", "documentsChecked"}
        if extra:
            out.append("{} payNoDocument carries keys the module never writes: {}".format(label(node), sorted(extra)))
    return out


#: Mirror of data_pipeline.exporter.treasury_sums, stdlib-only; tests/
#: test_treasury_sums.py pins the vocabulary and the published blocks equal to
#: a re-derivation from the committed statement.
TREASURY_SUM_FIELD = "treasury_sum"
TREASURY_SUM_KINDS = ("line", "header", "receipts")
TREASURY_SUM_WHERE = ("child", "descendant", "elsewhere", "none")
TREASURY_SUM_BLOCK_KEYS = {"statementDate", "classificationId", "total", "parts", "partsSum", "notAttributed",
                           "landedOnChildren", "appliedElsewhere", "toNoNode", "estimatedChildren"}
TREASURY_SUM_PART_KEYS = {"name", "amount", "kind", "classificationId", "nodeId", "nodeName", "where"}


def treasury_sum_takes_block(node):
    if is_post(node) or node.get("synthetic") or "treasury accounting line" in str(node.get("type") or "").casefold():
        return False
    return str(node.get("cost_status") or "") == "official" and bool(str(node.get("treasury_classification_id") or "").strip())


def treasury_sum_violations(nodes, graph, label):
    """A measured unit's `treasury_sum` is re-derived from the committed
    statement its date names: the parts are the direct items beneath the
    unit's header (a sub-header at the sum of its lines, a Total-- row never a
    part), in print order with the printed names and exact amounts; each
    part's landing is the node carrying its classification id (a sub-header's
    own or its Total-- row's; a receipts row the unit's receipts child), and
    `where` is read off the tree the gate is walking; the three sums, the
    parts' sum and the not-attributed remainder are recomputed; the estimated
    children are the direct organisation children with an apportioned share.
    In the other direction every measured organisation whose header has parts
    carries a block, once the pass has run."""
    out = []
    parents, by_id, by_cid, receipts_child = {}, {}, {}, {}
    for node, parent in walk(graph):
        node_id = str(node.get("id") or "")
        by_id[node_id] = node
        parents[node_id] = str(parent.get("id") or "") if parent else None
        cid = str(node.get("treasury_classification_id") or "").strip()
        if cid and not node.get("synthetic"):
            by_cid.setdefault(cid, node_id)
        if str(node.get("synthetic") or "") == "treasury_receipts" and parent:
            receipts_child[str(parent.get("id") or "")] = node_id

    def where_of(target, node_id):
        if not target:
            return "none"
        if parents.get(target) == node_id:
            return "child"
        cursor = parents.get(target)
        while cursor:
            if cursor == node_id:
                return "descendant"
            cursor = parents.get(cursor)
        return "elsewhere"

    committed = None
    pass_ran = any(isinstance(n.get(TREASURY_SUM_FIELD), dict) for n in nodes)
    for node in nodes:
        block = node.get(TREASURY_SUM_FIELD)
        node_id = str(node.get("id") or "")
        takes = treasury_sum_takes_block(node) and node is not graph
        if committed is None:
            committed = load_committed_treasury_statements()
        if block is None:
            if pass_ran and takes:
                date = str((graph.get("__budgetSummary") or {}).get("record_date") or "")[:10]
                statement = committed.get(date)
                if statement is not None:
                    reading = statement[1]
                    row = reading.rows.get(str(node.get("treasury_classification_id") or "").strip())
                    header = reading.rows.get(reading.parent_of.get(str(row.get("classification_id")).strip())) if row is not None and reading.is_total(row) else (row if row is not None and reading.is_header(row) else None)
                    if header is not None and any(not reading.is_total(k) for k in reading.kids(header)):
                        out.append("{} is a measured unit whose Table 5 header has parts and carries no treasury_sum".format(label(node)))
            continue
        if not isinstance(block, dict):
            out.append("{} treasury_sum is not an object".format(label(node)))
            continue
        if not takes:
            out.append("{} carries a treasury_sum on a node that is not a measured organisation with a Table 5 classification id".format(label(node)))
            continue
        extra = set(block) - TREASURY_SUM_BLOCK_KEYS
        if extra:
            out.append("{} treasury_sum carries keys the module never writes: {}".format(label(node), sorted(extra)))
        date = str(block.get("statementDate") or "")
        statement = committed.get(date)
        if statement is None:
            out.append("{} treasury_sum cites a statement dated {!r} that is not committed".format(label(node), date))
            continue
        reading = statement[1]
        cid = str(node.get("treasury_classification_id") or "").strip()
        if str(block.get("classificationId") or "") != cid:
            out.append("{} treasury_sum names classification id {!r}, not the node's {!r}".format(label(node), block.get("classificationId"), cid))
        row = reading.rows.get(cid)
        if row is None:
            out.append("{} names classification id {!r}, which the {} statement does not print".format(label(node), cid, date))
            continue
        header = reading.rows.get(reading.parent_of.get(cid)) if reading.is_total(row) else (row if reading.is_header(row) else None)
        if header is None:
            out.append("{} treasury_sum sits on a plain line, which has no parts".format(label(node)))
            continue
        expected_parts = []
        for kid in reading.kids(header):
            if reading.is_total(kid):
                continue
            kid_id = str(kid.get("classification_id") or "").strip()
            if reading.is_receipts(kid):
                kind, landed = "receipts", receipts_child.get(node_id)
            elif reading.is_header(kid):
                kind = "header"
                totals = [k for k in reading.kids(kid) if reading.is_total(k)]
                landed = by_cid.get(kid_id) or (by_cid.get(str(totals[0].get("classification_id") or "").strip()) if len(totals) == 1 else None)
            else:
                kind, landed = "line", by_cid.get(kid_id)
            if landed == node_id:
                landed = None
            expected_parts.append({
                "name": reading.label(kid), "amount": round(reading.value(kid), 2), "kind": kind, "classificationId": kid_id,
                "nodeId": landed, "nodeName": str((by_id.get(landed) or {}).get("name") or "") if landed else None, "where": where_of(landed, node_id),
            })
        parts = block.get("parts")
        if not isinstance(parts, list) or not parts:
            out.append("{} treasury_sum lists no parts".format(label(node)))
            continue
        got = []
        for part in parts:
            if not isinstance(part, dict) or set(part) - TREASURY_SUM_PART_KEYS:
                out.append("{} treasury_sum part carries keys the module never writes".format(label(node)))
                break
            got.append({k: part.get(k) for k in TREASURY_SUM_PART_KEYS})
            if part.get("kind") not in TREASURY_SUM_KINDS or part.get("where") not in TREASURY_SUM_WHERE:
                out.append("{} treasury_sum part {!r} has a kind or landing outside the vocabulary".format(label(node), part.get("name")))
        if got != expected_parts:
            out.append("{} treasury_sum parts are not the statement's direct items beneath the unit's header, as landed in this tree".format(label(node)))
        try:
            total = float(block.get("total"))
        except (TypeError, ValueError):
            out.append("{} treasury_sum carries no total".format(label(node)))
            continue
        if abs(total - float(node.get("resolved_total_amount") or 0.0)) > 0.005:
            out.append("{} treasury_sum total {:,.2f} is not the node's measured {:,.2f}".format(label(node), total, float(node.get("resolved_total_amount") or 0.0)))
        parts_sum = round(sum(p["amount"] for p in expected_parts), 2)
        checks = {
            "partsSum": parts_sum,
            "notAttributed": round(total - parts_sum, 2),
            "landedOnChildren": round(sum(p["amount"] for p in expected_parts if p["where"] in ("child", "descendant")), 2),
            "appliedElsewhere": round(sum(p["amount"] for p in expected_parts if p["where"] == "elsewhere"), 2),
            "toNoNode": round(sum(p["amount"] for p in expected_parts if p["where"] == "none"), 2),
        }
        for key, want in checks.items():
            try:
                have = float(block.get(key))
            except (TypeError, ValueError):
                out.append("{} treasury_sum.{} is missing".format(label(node), key))
                continue
            if abs(have - want) > 0.005:
                out.append("{} treasury_sum.{} is {:,.2f}; the statement and the tree give {:,.2f}".format(label(node), key, have, want))
        expected_estimated = [
            {"id": str(c.get("id") or ""), "name": str(c.get("name") or "")}
            for c in node.get("children") or []
            if isinstance(c, dict) and not is_post(c) and not c.get("synthetic")
            and "treasury accounting line" not in str(c.get("type") or "").casefold() and str(c.get("cost_status") or "") == "allocated"
        ]
        if block.get("estimatedChildren") != expected_estimated:
            out.append("{} treasury_sum.estimatedChildren is not the direct organisation children with an apportioned share".format(label(node)))
    return out


def is_committee(node):
    return str(node.get("type") or "").strip().casefold() in COMMITTEE_TYPES


def committee_core_key(key):
    """Mirror of data_pipeline.verification.evidence.committee_core_key, kept
    stdlib-only here; tests/test_committee_fold.py pins the two together.
    'house committee on armed services' -> 'armed services'; '' when fewer
    than two tokens remain."""
    text = str(key or "").strip()
    for prefix in ("house ", "senate "):
        if text.startswith(prefix):
            text = text[len(prefix):]
            break
    for _ in range(2):
        for prefix in ("permanent select committee on ", "select committee on ", "special committee on ",
                       "joint committee on ", "subcommittee on ", "committee on "):
            if text.startswith(prefix):
                text = text[len(prefix):]
                break
        if text.startswith("the "):
            text = text[len("the "):]
    for suffix in (" subcommittee", " committee"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    text = text.strip()
    return text if len(text.split()) >= 2 else ""


def folded_label_names(node, matched_text):
    """Does the page's label name this committee once the type words are set
    aside on both sides? Only for a committee-typed node, only with two or
    more tokens left, and exact after the fold."""
    import re

    if not is_committee(node):
        return False
    core = committee_core_key(canonical_key(node.get("name")))
    if not core:
        return False
    for part in re.split(r"\s*[—–|·•:>›»/·]\s*|\s+[-–]\s+|\n+", str(matched_text or "")):
        if committee_core_key(canonical_key(part)) == core:
            return True
    return False


def is_post(node):
    """Mirror of data_pipeline.exporter.build_graph.is_post_node, stdlib-only.
    tests/test_position_evidence.py pins the two together."""
    type_text = str(node.get("type") or "").casefold()
    return any(word in type_text for word in ("position", "role", "office holder"))


#: Mirror of data_pipeline.verification.evidence.SCAFFOLD_TOKENS and
#: MAX_SCAFFOLD_TOKENS. tests/test_position_evidence.py pins the two
#: together, as tests/test_committee_fold.py does for the committee fold.
SCAFFOLD_TOKENS = frozenset(
    "about the a an our welcome to home homepage official website site page of us u s united states usa gov "
    "overview mission history contact leadership organization organisation".split()
)
MAX_SCAFFOLD_TOKENS = 5


def label_names(node, matched_text):
    """Is the quoted label this node's name, as the matcher reads a label?

    A stdlib mirror of `evidence.label_matches`, and it has to be that rather
    than plain equality. The first version here demanded equality on the
    whole fragment or one of its separator-split parts, which looked stricter
    and therefore safer — and it refused the Senate's own heading for its own
    officer, "U.S. Senate: About the Sergeant at Arms", because the split
    leaves "about the sergeant at arms" and the scaffolding is still on it.
    A gate that rejects what the matcher correctly accepted is not a stricter
    gate, it is a broken one: the invariant worth enforcing is "this label
    names this node", and the matcher's bounded scaffold allowance is part of
    what that means. What it still refuses is the thing it is for — a label
    that names a DIFFERENT office ("Deputy Secretary" for "Secretary"), since
    "deputy" is not a scaffold word and never becomes one.
    """
    import re

    key = canonical_key(node.get("name"))
    if not key:
        return False
    text = str(matched_text or "")
    # An address is never a label (mirrors the matcher's 2026-09-21 rule).
    if "@" in text:
        return False
    if canonical_key(text) == key:
        return True
    for part in re.split(r"\s*[—–|·•:>›»/·]\s*|\s+[-–]\s+|\n+", text):
        candidate = canonical_key(part)
        if not candidate:
            continue
        if candidate == key:
            return True
        if candidate.endswith(" " + key):
            prefix = candidate[: -len(key) - 1].split()
            if prefix and len(prefix) <= MAX_SCAFFOLD_TOKENS and all(t in SCAFFOLD_TOKENS for t in prefix):
                return True
        if candidate.startswith(key + " "):
            suffix = candidate[len(key) + 1:].split()
            if suffix and len(suffix) <= MAX_SCAFFOLD_TOKENS and all(t in SCAFFOLD_TOKENS for t in suffix):
                return True
    return False


def canonical_key(value):
    # Same reduction the exporter uses (kept local so the gate stays stdlib-only).
    import re

    text = str(value or "").casefold()
    text = re.sub(r"\([^)]*\)", " ", text)
    text = text.replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    text = re.sub(r"\bu s(?: a)?\b", "united states", text)
    for prefix in ("the ", "united states "):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text.strip()


#: Mirror of data_pipeline.exporter.treasury_sections.RECEIPTS_LABELS and
#: UNDISTRIBUTED_LABEL, stdlib-only by design (this file imports nothing from
#: data_pipeline); tests/test_treasury_header_sums.py pins the two equal.
TREASURY_RECEIPTS_LABELS = frozenset(
    {
        "Proprietary Receipts from the Public",
        "Intrabudgetary Transactions",
        "Offsetting Governmental Receipts",
        "Employer Share, Employee Retirement",
        "Interest Received by Trust Funds",
        "Rents and Royalties on the Outer Continental Shelf Lands",
        "Sale of Major Assets",
        "Other Interest",
    }
)
TREASURY_UNDISTRIBUTED_LABEL = "Undistributed Offsetting Receipts"
#: Every verbatim Table 5 response committed under tests/fixtures/, keyed by
#: the record date the response itself carries. A header sum is re-derived
#: from the statement it cites, and a statement nobody committed cannot be
#: re-derived from, so a node dated to one is refused rather than trusted.
TREASURY_STATEMENT_FIXTURE_GLOB = (Path(__file__).resolve().parents[1] / "tests" / "fixtures", "mts_table5_*.json")


#: Mirror of build_graph's TREASURY_HEADER_SUM_ALIAS_KEYS, keyed by the node
#: each alias reaches (TREASURY_ROW_ALIASES): the one header the owner has let
#: reach a node by a reviewed alias rather than by name equality. Every other
#: header must still reduce to its node's own name.
#: "Government National Mortgage Association:" is the corporation 12 U.S.C.
#: 1716b names; the graph's node is "Ginnie Mae". tests/test_treasury_header_
#: sums.py pins this equal to the exporter's table.
TREASURY_HEADER_SUM_ALIASES = {
    "exec-dept-hud-ginnie": "government national mortgage association",
}


def treasury_counted_in_header_sum_note(header_label, holder_name, parent_name):
    """Mirror of build_graph.counted_in_header_sum_note, word for word; the test pins them."""
    return (
        "The statement prints this unit's line beneath the \"{}\" header, and the lines beneath "
        "that header are summed into the published figure of {}, so the same money is already inside it; "
        "it is shown here, measured, and kept out of the arithmetic of {} so it is never counted twice.".format(
            header_label, holder_name, parent_name)
    )


def treasury_header_sum_note(count):
    """Mirror of build_graph.header_sum_note, word for word; the test pins them."""
    noun = "line" if count == 1 else "lines"
    return (
        "The statement prints no total line for this unit; the figure is the sum of the {} {} "
        "it prints beneath the unit's header, listed below.".format(count, noun)
    )


class TreasuryStatementRows:
    """A second, independent reading of a verbatim Table 5 response.

    The exporter's `SectionTree` reads the crawler's rows; this reads the API's
    own fields -- `classification_desc`, `current_fytd_net_outly_amt`,
    `classification_id`, `parent_id`, `print_order_nbr` -- and imports nothing
    from the module it checks. A header is a row whose amount is null; a
    "Total--" row is the sum of its siblings and never a part; a receipts-type
    row is one of the eight netted labels or the government-wide section made
    of them, and everything beneath one is a receipt OF an agency.
    """

    def __init__(self, rows):
        self.rows = {}
        self.children = {}
        self.parent_of = {}
        ordered = sorted(
            (r for r in rows if isinstance(r, dict) and str(r.get("classification_id") or "").strip() not in ("", "null")),
            key=lambda r: int(str(r.get("print_order_nbr") or 0) or 0),
        )
        for row in ordered:
            self.rows[str(row["classification_id"]).strip()] = row
        for row in ordered:
            parent = str(row.get("parent_id") or "").strip()
            if parent in ("", "null") or parent not in self.rows:
                parent = None
            self.parent_of[str(row["classification_id"]).strip()] = parent
            self.children.setdefault(parent, []).append(row)

    @staticmethod
    def printed(row):
        return str(row.get("classification_desc") or "").strip()

    @classmethod
    def label(cls, row):
        text = cls.printed(row)
        if text.startswith("Total--"):
            text = text[len("Total--"):]
        return text.rstrip(":").strip()

    @staticmethod
    def amount(row):
        value = row.get("current_fytd_net_outly_amt")
        if value in (None, "", "null"):
            return None
        try:
            return float(str(value).replace(",", ""))
        except (TypeError, ValueError):
            return None

    @classmethod
    def is_header(cls, row):
        return cls.amount(row) is None

    @classmethod
    def is_total(cls, row):
        return cls.printed(row).startswith("Total--")

    @classmethod
    def is_receipts(cls, row):
        return cls.label(row) in TREASURY_RECEIPTS_LABELS or cls.label(row) == TREASURY_UNDISTRIBUTED_LABEL

    def kids(self, row):
        return list(self.children.get(str(row.get("classification_id") or "").strip(), []))

    def has_total_child(self, row):
        return any(self.is_total(k) for k in self.kids(row))

    def inside_receipts_subtree(self, row):
        """The row itself, or any ancestor, is receipts-type."""
        current = row
        for _ in range(60):
            if self.is_receipts(current):
                return True
            parent = self.parent_of.get(str(current.get("classification_id") or "").strip())
            if parent is None:
                return False
            current = self.rows[parent]
        return False

    def value(self, row):
        """A line's printed amount; a header's is the sum of its non-total children."""
        own = self.amount(row)
        if own is not None:
            return own
        return sum(self.value(k) for k in self.kids(row) if not self.is_total(k))

    def component_rows(self, header):
        """Mirror of SectionTree.header_components, as the rows themselves: the
        lines beneath a header, a receipts-type child as one part, a
        sub-header descended into, a Total-- row never a part."""
        out = []
        for kid in self.kids(header):
            if self.is_total(kid):
                continue
            if self.is_receipts(kid) or not self.is_header(kid):
                out.append(kid)
                continue
            out.extend(self.component_rows(kid))
        return out

    def components(self, header):
        """The same parts as (label, amount), a receipts-type child at its own
        netted amount."""
        return [(self.label(kid), round(self.value(kid), 2)) for kid in self.component_rows(header)]

    def keys(self, row):
        """Mirror of build_graph.treasury_row_keys on the crawler's normalised
        name: the label's key and, where the label carries "--", the key of the
        part before it ("Department of Defense--Military Programs")."""
        name = self.label(row)
        keys = [canonical_key(name)]
        if "--" in name:
            keys.append(canonical_key(name.split("--", 1)[0]))
        return [k for k in keys if k]

    def matchable_key_counts(self):
        """How many rows the exporter puts in front of the matcher carry each
        key: every non-zero printed line outside a receipts subtree, and every
        total-less header with lines beneath it. A header sum may only have
        been chosen where its key is carried once."""
        counts = Counter()
        for row in self.rows.values():
            if self.inside_receipts_subtree(row):
                continue
            if self.is_header(row):
                if self.has_total_child(row) or not self.components(row) or round(self.value(row), 2) == 0:
                    continue
            elif self.amount(row) == 0:
                continue
            for key in self.keys(row):
                counts[key] += 1
        return counts


def load_committed_treasury_statements():
    """{record_date: (path, TreasuryStatementRows)} for every committed Table 5
    response, keyed by the date the response itself carries."""
    out = {}
    directory, pattern = TREASURY_STATEMENT_FIXTURE_GLOB
    for path in sorted(directory.glob(pattern)):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows = payload.get("rows") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not rows:
            continue
        date = str(payload.get("record_date") or "").strip() or str((rows[0] or {}).get("record_date") or "").strip()
        if date and date not in out:
            out[date] = (path, TreasuryStatementRows(rows))
    return out



# --- FedScope payroll (data_pipeline/verification/fedscope_payroll.py) ------
#: Mirrors of the module's constants, pinned equal by tests/test_fedscope_payroll.py.
FEDSCOPE_PAYROLL_ZIP = PROJECT_ROOT / "tests" / "fixtures" / "opm" / "fedscope" / "fedscope_employment_summary_2025-03.zip"
FEDSCOPE_PAYROLL_SOURCE = "opm_fedscope_employment_avgsal"
FEDSCOPE_AVGSAL_DEFINITION = "The average employee annualized adjusted basic pay."
FEDSCOPE_PAYROLL_COVERAGE = (
    "EHRI includes data related to Federal civilian employees in the Executive Branch excluding some agencies "
    "such as the U.S. Postal Service and intelligence agencies. The Employment dataset only includes Federal "
    "employees in an active pay status."
)


def fedscope_payroll_rows(zip_path=None):
    """(period, sub-agency code) -> (EMPCOUNT, AVGSAL) and the zip's digest,
    read with the standard library alone; the digest must be the fetch record's."""
    import csv
    import hashlib
    import zipfile
    path = Path(zip_path or FEDSCOPE_PAYROLL_ZIP)
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    meta = json.loads(path.with_name(path.name + ".meta.json").read_text(encoding="utf-8"))
    if meta.get("sha256") != digest:
        raise ValueError("FedScope summary digest is not the fetch record's")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        name = [n for n in archive.namelist() if n.split("/")[-1].startswith("Status Employment by Agency and SubAgency")][0]
        text = archive.read(name).decode("utf-8-sig")
    rows = {}
    for row in csv.DictReader(io.StringIO(text), delimiter="\t"):
        code = str(row.get("DATECODE") or "").strip()
        rows[("{}-{}".format(code[:4], code[4:]), str(row.get("AGYSUB") or "").strip())] = (
            int(row["EMPCOUNT"]), int(row["AVGSAL"]))
    return rows, digest


def fedscope_payroll_violations(node, block, rows, digest, label, names=None):
    """Everything a `payrollOfficial` block may claim, re-derived from the zip. `names` (the table's rows with the
    agency and sub-element names it prints, by period) ties the block to the node it sits on: its rows must be one
    agency's counted rows or one sub-element, and the node's name must be that unit's."""
    out = []
    who = label(node)
    if not isinstance(block, dict):
        return ["{} carries a payrollOfficial that is not a block".format(who)]
    if "position" in str(node.get("type") or "").casefold() or node.get("synthetic"):
        out.append("{} is a post or a synthetic line and carries a payroll".format(who))
    if block.get("source") != FEDSCOPE_PAYROLL_SOURCE:
        out.append("{} payroll names an unknown source".format(who))
    if block.get("definition") != FEDSCOPE_AVGSAL_DEFINITION:
        out.append("{} payroll does not quote the dictionary's AVGSAL definition".format(who))
    if block.get("coverage") != FEDSCOPE_PAYROLL_COVERAGE:
        out.append("{} payroll lacks the dictionary's coverage sentence".format(who))
    period = block.get("period")
    if not period:
        out.append("{} payroll has no period".format(who))
    if block.get("sha256") != digest:
        out.append("{} payroll cites a digest the committed file does not have".format(who))
    if not str(block.get("url") or "").startswith("https://www.opm.gov/"):
        out.append("{} payroll does not cite OPM".format(who))
    if not isinstance(node.get("employeesOfficial"), int) or isinstance(node.get("employeesOfficial"), bool):
        out.append("{} payroll stands beside no official headcount".format(who))
    components = block.get("rows") if isinstance(block.get("rows"), list) else []
    if not components:
        out.append("{} payroll lists no rows".format(who))
    if names is not None:
        table = names.get(period) or {}
        by_sub = {k[1]: (k[0], v[0], v[1]) for k, v in table.items()}
        codes = [str(c[0]) for c in components if isinstance(c, list) and len(c) == 3]
        known = [by_sub.get(c) for c in codes]
        if not codes or any(k is None for k in known):
            out.append("{} payroll names a unit the table does not carry".format(who))
        elif len({k[0] for k in known}) != 1:
            out.append("{} payroll rows span more than one agency".format(who))
        else:
            agency_name, counted, _total = headcount_counted_rows(table, known[0][0])
            unit_keys = set(headcount_name_keys(agency_name))
            if len(codes) == 1:
                unit_keys |= headcount_name_keys(known[0][2])
            if canonical_key(node.get("name")) not in unit_keys:
                out.append("{} payroll was earned by rows that do not name this node ({})".format(who, agency_name))
            if len(codes) > 1 and sorted(codes) != sorted(k[1] for k in counted):
                out.append("{} payroll rows are not exactly the agency's counted rows".format(who))
    total = 0
    count = 0
    for item in components:
        if not (isinstance(item, list) and len(item) == 3):
            out.append("{} payroll row is malformed".format(who))
            continue
        printed = rows.get((period, str(item[0])))
        if printed is None or (item[1], item[2]) != printed:
            out.append("{} payroll row {} is not what the table prints".format(who, item[0]))
        total += int(item[1]) * int(item[2])
        count += int(item[1])
    if block.get("totalAnnualPay") != total:
        out.append("{} payroll total is not the sum of its rows' count x average".format(who))
    if block.get("employees") != count:
        out.append("{} payroll headcount is not its rows' count".format(who))
    if count and block.get("average") != round(total / count):
        out.append("{} payroll average is not total / count".format(who))
    if len(components) > 1:
        if block.get("rowAverageRange") != [min(c[2] for c in components), max(c[2] for c in components)]:
            out.append("{} payroll range is not its rows' printed averages".format(who))
    elif "rowAverageRange" in block:
        out.append("{} payroll claims a range over one row".format(who))
    if str(node.get("cost_status") or "") in ("official", "root_total", "scaled_official") and \
            node.get("resolved_total_amount") == block.get("totalAnnualPay"):
        out.append("{} payroll equals the measured cost to the cent".format(who))
    return out


# --- OPM headcounts, both sources (data_pipeline/verification/fwd.py and headcounts.py) -----------
#: Mirrors of the modules' constants, pinned equal by tests/test_fwd_adoption.py.
FWD_HEADCOUNT_SOURCE = "opm_fwd_employment"
FEDSCOPE_HEADCOUNT_SOURCE = "opm_fedscope_employment"
FWD_FIXTURE_DIR = PROJECT_ROOT / "tests" / "fixtures" / "opm" / "fwd"
FWD_AGGREGATE_KIND = "opm_fwd_employment_aggregate"
FWD_COUNT_DEFINITION = "The integer value 1, used for counting or aggregating values over the data set."
FWD_COVERAGE = (
    "Status data files include all active employees (in either a pay or non-pay status) for each "
    "agency’s workforce as of the last day of each month."
)
FWD_COVERAGE_SOURCE = "OPM, Federal Workforce Data, Data Sources page, Status dataset"
FWD_EXCLUSION_MARKERS = ("U.S. Postal Service", "Central Intelligence Agency", "Defense Intelligence Agency")
#: node id -> the label the committed Data Sources page prints for an organisation outside the Executive Branch
#: that the dataset includes (fwd.INCLUDED_OUTSIDE_EXECUTIVE).
FWD_INCLUDED_OUTSIDE_EXECUTIVE = {
    "leg-support-gpo": "Government Printing Office",
    "leg-support-uscc": "U.S. – China Economic and Security Review Commission",
    "jud-specialized-tax": "U.S. Tax Court",
}
FEDSCOPE_COVERAGE_SOURCE = "OPM, (Preliminary) March 2025 Employment Dataset data dictionary, Overview"
FEDSCOPE_SUPPRESSED_CODE = "10_OR_LESS"
HEADCOUNT_SOURCE_KEYS = (
    "source", "listedName", "level", "agencyCode", "subagencyCode", "period", "coverage", "coverageSource", "url", "checkedAt",
    "previous", "components", "outsideStatedCoverage", "listedAsIncludedOutsideExecutive", "subtreeRecordsExceedIt",
    "wholeAgency", "agencyMatched",
)
HEADCOUNT_COMPONENT_KEYS = ("subagencyCode", "listedName", "employees")


def headcount_name_keys(name):
    """Mirror of headcounts.headcount_name_keys: the canonical keys a table's name answers to."""
    key = canonical_key(name)
    if not key:
        return set()
    keys = {key}
    if key.startswith("department of the "):
        keys.add("department of " + key[len("department of the "):])
    elif key.startswith("department of "):
        keys.add("department of the " + key[len("department of "):])
    if key.startswith("nat "):
        keys.add("national " + key[len("nat "):])
    return {k for k in keys if k}


def headcount_counted_rows(table, agency_code):
    """Mirror of headcounts.agency_totals for one agency: the agency's name, the rows its headcount is the sum of
    (every row but a self-named row that equals the sum of the others, which is the table's own total) and that
    total row, if any. `table` maps (agency code, sub-element code) -> (agency name, sub-element name, count)."""
    rows = {k: v for k, v in table.items() if k[0] == agency_code}
    if not rows:
        return None, {}, None
    agency_name = next(iter(rows.values()))[0]
    agency_keys = headcount_name_keys(agency_name)
    total_key = None
    if len(rows) > 1:
        for key, (_a, sub_name, count) in rows.items():
            if headcount_name_keys(sub_name) & agency_keys and count == sum(v[2] for k, v in rows.items() if k != key):
                total_key = key
                break
    return agency_name, {k: v for k, v in rows.items() if k != total_key}, total_key


def _headcount_fixture_checked(path):
    import hashlib

    data = path.read_bytes()
    meta = json.loads(path.with_name(path.name + ".meta.json").read_text(encoding="utf-8"))
    if meta.get("sha256") != hashlib.sha256(data).hexdigest():
        raise ValueError("{} digest is not the fetch record's".format(path.name))
    return data, meta


def fwd_headcount_documents():
    """The committed derived aggregate, the dictionary and the Data Sources page, re-read with the standard
    library alone: every digest recomputed against its fetch record, the rows summing to the stream's record
    count, the dictionary defining `count` as the integer 1, the page printing the coverage sentence, the
    exclusion list and the labels of the included bodies. Raises ValueError on any difference."""
    import html as html_module
    import re
    import zipfile

    candidates = sorted(p for p in FWD_FIXTURE_DIR.glob("fwd_employment_agency_subelement_*.json") if not p.name.endswith(".meta.json"))
    if not candidates:
        raise ValueError("no committed FWD aggregate")
    data, meta = _headcount_fixture_checked(candidates[-1])
    payload = json.loads(data.decode("utf-8"))
    if payload.get("kind") != FWD_AGGREGATE_KIND or payload.get("derived") is not True:
        raise ValueError("the committed aggregate is not a derived FWD aggregate")
    stream = payload.get("stream") or {}
    rows = payload.get("rows") or []
    if not rows or sum(int(r["records"]) for r in rows) != stream.get("records"):
        raise ValueError("the aggregate's rows do not sum to the stream's record count")
    dictionary_bytes, _ = _headcount_fixture_checked(FWD_FIXTURE_DIR / "fwd_data_dictionary.xlsx")
    with zipfile.ZipFile(io.BytesIO(dictionary_bytes)) as archive:
        shared = archive.read("xl/sharedStrings.xml").decode("utf-8")
    if FWD_COUNT_DEFINITION not in [html_module.unescape(t) for t in re.findall(r"<t[^>]*>([^<]*)</t>", shared)]:
        raise ValueError("the committed dictionary does not define count as the integer 1")
    page_bytes, _ = _headcount_fixture_checked(FWD_FIXTURE_DIR / "fwd_data_sources.html")
    page_html = page_bytes.decode("utf-8")
    page = re.sub(r"\s+", " ", html_module.unescape(re.sub(r"<[^>]+>", " ", page_html)))
    if re.sub(r"\s+", " ", FWD_COVERAGE) not in page:
        raise ValueError("the committed Data Sources page does not print the coverage sentence")
    for marker in FWD_EXCLUSION_MARKERS:
        if marker not in page:
            raise ValueError("the committed Data Sources page's exclusion list does not carry {}".format(marker))
    start = page_html.find("Legislative branch")
    end = page_html.find("EHRI datasets", start)
    listed = [html_module.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", item))).strip()
              for item in re.findall(r"<li[^>]*>(.*?)</li>", page_html[start:end], flags=re.S)] if start >= 0 and end > start else []
    for node_id, wanted in FWD_INCLUDED_OUTSIDE_EXECUTIVE.items():
        if wanted not in listed:
            raise ValueError("the committed Data Sources page does not list {} (for {}) among the included bodies".format(wanted, node_id))
    snapshot = str(stream.get("snapshot") or "")
    if len(snapshot) != 6 or not snapshot.isdigit():
        raise ValueError("the aggregate's snapshot is not YYYYMM")
    period = "{}-{}".format(snapshot[:4], snapshot[4:])
    table = {(str(r["agency_code"]), str(r["subelement_code"])): (str(r["agency_name"]), str(r["subelement_name"]), int(r["records"])) for r in rows}
    return {
        "source": FWD_HEADCOUNT_SOURCE, "periods": {period: table}, "rows": table, "stream": stream, "period": period,
        "url": stream.get("url"), "fetched_at": meta.get("fetched_at"), "coverage": FWD_COVERAGE,
        "coverage_source": FWD_COVERAGE_SOURCE, "included": dict(FWD_INCLUDED_OUTSIDE_EXECUTIVE), "previous_allowed": False,
    }


def fedscope_headcount_documents():
    """The committed FedScope employment summary, read with the standard library alone (digest recomputed against
    the fetch record): every period's rows with the names the table prints, the suppressed-count row set aside."""
    import csv
    import zipfile

    data, meta = _headcount_fixture_checked(FEDSCOPE_PAYROLL_ZIP)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        name = [n for n in archive.namelist() if n.split("/")[-1].startswith("Status Employment by Agency and SubAgency")][0]
        text = archive.read(name).decode("utf-8-sig")
    periods = {}
    for row in csv.DictReader(io.StringIO(text), delimiter="\t"):
        code = str(row.get("DATECODE") or "").strip()
        agency = str(row.get("AGY") or "").strip()
        if not code or agency == FEDSCOPE_SUPPRESSED_CODE:
            continue
        periods.setdefault("{}-{}".format(code[:4], code[4:]), {})[(agency, str(row.get("AGYSUB") or "").strip())] = (
            str(row.get("AGYT") or "").strip(), str(row.get("AGYSUBT") or "").strip(), int(str(row["EMPCOUNT"]).replace(",", "")))
    return {
        "source": FEDSCOPE_HEADCOUNT_SOURCE, "periods": periods, "url": meta.get("final_url") or meta.get("url"),
        "fetched_at": meta.get("fetched_at"), "coverage": FEDSCOPE_PAYROLL_COVERAGE, "coverage_source": FEDSCOPE_COVERAGE_SOURCE,
        "included": {}, "previous_allowed": True,
    }


def headcount_table_violations(node, docs, label, ctx=None):
    """Everything an `employeesOfficial` of one OPM table may claim, re-derived from that table and tied to the node it
    sits on. `ctx` (read off the tree the gate walks) carries `parents` (id -> parent id), `executive_ids`, `carriers`
    (how many nodes carry each table row) and `beneath` (the sum of the same source's counts under each node)."""
    out = []
    who = label(node)
    node_id = str(node.get("id") or "")
    src = node.get("employeesOfficialSource") if isinstance(node.get("employeesOfficialSource"), dict) else {}
    employees = node.get("employeesOfficial")
    extra = sorted(set(src) - set(HEADCOUNT_SOURCE_KEYS))
    if extra:
        out.append("{} headcount source carries keys the pipeline never writes: {}".format(who, extra))
    if "position" in str(node.get("type") or "").casefold() or node.get("synthetic"):
        out.append("{} is a post or a synthetic line and carries an OPM headcount".format(who))
    if src.get("coverage") != docs["coverage"]:
        out.append("{} headcount does not quote its table's coverage sentence".format(who))
    if src.get("coverageSource") != docs["coverage_source"]:
        out.append("{} headcount names another coverage source".format(who))
    if src.get("url") != docs["url"]:
        out.append("{} headcount cites a file that is not the committed table's".format(who))
    if src.get("checkedAt") != docs["fetched_at"]:
        out.append("{} headcount is dated other than the table's fetch".format(who))
    table = docs["periods"].get(src.get("period"))
    if table is None:
        out.append("{} headcount is for a period the committed table does not carry ({!r})".format(who, src.get("period")))
        return out
    previous = src.get("previous")
    if previous and not docs["previous_allowed"]:
        out.append("{} headcount carries a previous period this table does not have".format(who))
    if previous and docs["previous_allowed"]:
        if not isinstance(previous, dict) or previous.get("period") not in docs["periods"]:
            out.append("{} headcount's previous period is not one the table carries".format(who))
    if not isinstance(employees, int) or isinstance(employees, bool) or employees <= 0:
        out.append("{} headcount {!r} is not a positive count".format(who, employees))
        return out
    agency_code = str(src.get("agencyCode") or "")
    level = src.get("level")
    listed = str(src.get("listedName") or "")
    if canonical_key(node.get("name")) not in headcount_name_keys(listed):
        out.append("{} headcount was earned by the name {!r}, which does not name this node".format(who, listed))
    if level == "subagency":
        row = table.get((agency_code, str(src.get("subagencyCode") or "")))
        if row is None:
            out.append("{} headcount names a row the table does not carry".format(who))
        else:
            if row[2] != employees:
                out.append("{} headcount {} is not the table's {}".format(who, employees, row[2]))
            if listed != row[1]:
                out.append("{} headcount lists a sub-element name the table does not print".format(who))
            if bool(src.get("wholeAgency")) != (sum(1 for k in table if k[0] == agency_code) == 1):
                out.append("{} headcount's wholeAgency flag is not what the table says of its agency".format(who))
        if src.get("components"):
            out.append("{} sub-element headcount lists components".format(who))
    elif level == "agency":
        agency_name, counted, _total = headcount_counted_rows(table, agency_code)
        components = src.get("components") if isinstance(src.get("components"), list) else []
        if not counted or not components:
            out.append("{} agency headcount lists no components of an agency the table carries".format(who))
        else:
            seen = []
            total = 0
            for item in components:
                if not isinstance(item, dict) or set(item) - set(HEADCOUNT_COMPONENT_KEYS):
                    out.append("{} agency headcount carries a malformed component".format(who))
                    continue
                key = (agency_code, str(item.get("subagencyCode") or ""))
                row = counted.get(key)
                if row is None or (item.get("employees"), item.get("listedName")) != (row[2], row[1]):
                    out.append("{} agency component {} is not what the table prints".format(who, key[1]))
                else:
                    total += row[2]
                    seen.append(key)
            if sorted(seen) != sorted(counted):
                out.append("{} agency headcount's components are not exactly the agency's counted rows".format(who))
            if total != employees:
                out.append("{} agency headcount is not the sum of the agency's rows".format(who))
            if listed != agency_name:
                out.append("{} agency headcount lists a name the table does not print".format(who))
        if src.get("subagencyCode") not in (None, ""):
            out.append("{} agency headcount carries a sub-element code".format(who))
    else:
        out.append("{} headcount has an unknown level {!r}".format(who, level))
    if ctx is not None:
        parents = ctx["parents"]
        matched = src.get("agencyMatched")
        if matched:
            up = []
            current = parents.get(node_id)
            while current and current not in up:
                up.append(current)
                current = parents.get(current)
            if matched not in up:
                out.append("{} headcount says its agency matched {!r}, which is not above it in the tree".format(who, matched))
        branch = node_id
        while parents.get(branch) and parents.get(parents.get(branch)):
            branch = parents[branch]
        outside = parents.get(node_id) is not None and branch not in ctx["executive_ids"]
        included = docs["included"].get(node_id)
        if outside and included:
            if src.get("listedAsIncludedOutsideExecutive") != included or src.get("outsideStatedCoverage"):
                out.append("{} sits outside the Executive Branch and the page lists it as included; the record must say so".format(who))
        elif outside:
            if src.get("outsideStatedCoverage") is not True or src.get("listedAsIncludedOutsideExecutive"):
                out.append("{} sits outside the Executive Branch and the table does not list it as included; the record must say so".format(who))
        elif src.get("outsideStatedCoverage") or src.get("listedAsIncludedOutsideExecutive"):
            out.append("{} carries an outside-the-branch flag but sits in the Executive Branch".format(who))
        key = (src.get("source"), level, agency_code, str(src.get("subagencyCode") or ""))
        if ctx["carriers"].get(key, 0) > 1:
            out.append("{} headcount row {} is carried by {} nodes".format(who, key[1:], ctx["carriers"][key]))
        if src.get("source") == FWD_HEADCOUNT_SOURCE:
            beneath = ctx["beneath"].get((src.get("source"), node_id), 0)
            expected = beneath if beneath > employees else None
            if src.get("subtreeRecordsExceedIt") != expected:
                out.append("{} subtreeRecordsExceedIt is {!r}; the units beneath it sum to {}".format(who, src.get("subtreeRecordsExceedIt"), beneath))
        elif src.get("subtreeRecordsExceedIt") is not None and not isinstance(src.get("subtreeRecordsExceedIt"), int):
            out.append("{} subtreeRecordsExceedIt is not a count".format(who))
    return out


#: The name the function was published under; kept for the tests that import it.
fwd_headcount_violations = headcount_table_violations


def headcount_gate_context(nodes, tree_parents, by_id):
    """What headcount_table_violations reads off the walked tree: parents, the Executive Branch's id, how many nodes
    carry each table row, and the sum of each source's counts beneath every node."""
    root_ids = [i for i, p in tree_parents.items() if not p]
    executive = set()
    for root in root_ids:
        executive |= {i for i, p in tree_parents.items()
                      if p == root and canonical_key((by_id.get(i) or {}).get("name")) == "executive branch"}
    carriers = {}
    beneath = {}
    for node in nodes:
        src = node.get("employeesOfficialSource")
        if not isinstance(src, dict) or not isinstance(node.get("employeesOfficial"), int):
            continue
        key = (src.get("source"), src.get("level"), str(src.get("agencyCode") or ""), str(src.get("subagencyCode") or ""))
        carriers[key] = carriers.get(key, 0) + 1
        current = tree_parents.get(str(node.get("id") or ""))
        seen = set()
        while current and current not in seen:
            seen.add(current)
            beneath[(src.get("source"), current)] = beneath.get((src.get("source"), current), 0) + node["employeesOfficial"]
            current = tree_parents.get(current)
    return {"parents": tree_parents, "executive_ids": executive, "carriers": carriers, "beneath": beneath}

# ---------------------------------------------------------------------------
# The source registry (criterion 6), re-derived. A stdlib mirror of
# data_pipeline/freshness.py: the registry's rows, the fixtures' own fetch
# records and the graph's own blocks give each source's copy date and what is
# due, and the root's `__sourceRegistry` must be exactly that. The two are
# pinned equal by tests/test_source_registry.py.
# ---------------------------------------------------------------------------

SOURCE_REGISTRY_ROOT_FIELD = "__sourceRegistry"
SOURCE_REGISTRY_PATH = PROJECT_ROOT / "data" / "source_registry.json"
SOURCE_REGISTRY_FIXTURES = PROJECT_ROOT / "tests" / "fixtures"
SOURCE_REGISTRY_PERIOD_MONTHS = {"period_end_monthly": 1, "period_end_quarterly": 3, "period_end_semiannual": 6, "period_end_annual": 12}
SOURCE_REGISTRY_CADENCES = tuple(SOURCE_REGISTRY_PERIOD_MONTHS) + ("effective_annual", "fixed_month_day", "on_republication", "closed_record")
SOURCE_REGISTRY_COPY_KINDS = ("graph_root", "graph_field_max", "stated", "fixture_meta", "fixture_meta_oldest")
SOURCE_REGISTRY_FETCH_KINDS = ("api_latest_statement", "fixed_url", "refetch_each_fixture_url", "url_changes_each_period", "new_census_by_hand", "closed_record")
SOURCE_REGISTRY_STATUSES = ("current", "newer_edition_expected", "overdue", "recheck_due", "closed_record", "copy_date_unknown")
SOURCE_REGISTRY_ROW_KEYS = ("id", "label", "publisher", "cadence", "copy", "fixtures", "fetch", "graphFields", "note", "perNodeDate")
SOURCE_REGISTRY_ENTRY_KEYS = ("id", "label", "publisher", "cadence", "copy", "expected", "statusAtBuild", "lastReadAfterExpected", "graphFields", "fixtureCount", "fetch", "note", "perNodeDate")


def _sr_date(value):
    text = str(value or "").strip()
    if len(text) < 10:
        return None
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _sr_month_end(year, month):
    return datetime(year, month, calendar.monthrange(year, month)[1]).date()


def _sr_add_months_end(day, months):
    index = day.year * 12 + (day.month - 1) + months
    return _sr_month_end(index // 12, index % 12 + 1)


def _sr_add_days(day, days):
    return day.fromordinal(day.toordinal() + int(days))


def _sr_transform(value, transform):
    text = str(value or "").strip()
    if not text:
        return None
    if transform == "fiscal_year_end":
        return datetime(int(text[:4]), 9, 30).date() if text[:4].isdigit() else None
    if transform == "month_end":
        return _sr_month_end(int(text[:4]), int(text[5:7])) if len(text) >= 7 and text[:4].isdigit() and text[5:7].isdigit() else None
    return _sr_date(text)


def _sr_dotted(value, path):
    cursor = value
    for part in str(path).split("."):
        if not isinstance(cursor, dict):
            return None
        cursor = cursor.get(part)
    return cursor


def _sr_where(block, where):
    if not where:
        return True
    for path, wanted in where:
        actual = _sr_dotted(block, path)
        if isinstance(wanted, dict) and "prefix" in wanted:
            if not str(actual or "").startswith(str(wanted["prefix"])):
                return False
        elif str(actual if actual is not None else "") != str(wanted):
            return False
    return True


def source_registry_node_uses(node, graph_fields):
    for spec in graph_fields:
        if isinstance(spec, str):
            if isinstance(node.get(spec), dict):
                return True
        elif isinstance(spec, dict):
            if "costStatus" in spec:
                if str(node.get("cost_status") or "") in spec["costStatus"]:
                    return True
            elif "nodeWhere" in spec:
                if _sr_where(node, spec["nodeWhere"]):
                    return True
            elif "field" in spec:
                block = node.get(spec["field"])
                if isinstance(block, dict) and _sr_where(block, spec.get("where")):
                    return True
    return False


def _sr_field_max(nodes, spec):
    field = spec.get("field")
    best = None
    for node in nodes:
        holder = node if field in (None, "") else node.get(field)
        if not isinstance(holder, dict) or not _sr_where(holder, spec.get("where")):
            continue
        found = _sr_transform(_sr_dotted(holder, str(spec.get("path") or "")), spec.get("transform"))
        if found and (best is None or found > best):
            best = found
    return best


def _sr_graph_check(nodes, check):
    if not check:
        return None
    field = check.get("field")
    for node in nodes:
        holder = node if field in (None, "") else node.get(field)
        if isinstance(holder, dict) and str(_sr_dotted(holder, str(check.get("path") or "")) or "") == str(check.get("equals")):
            return True
    return False


def _sr_metas(fixtures, root=SOURCE_REGISTRY_FIXTURES):
    out = []
    for rel in fixtures:
        target = root / rel
        if target.is_dir():
            paths = sorted(target.rglob("*.meta.json"))
        elif target.is_file():
            meta = target if target.name.endswith(".meta.json") else target.with_name(target.name + ".meta.json")
            paths = [meta] if meta.is_file() else []
        else:
            paths = []
        for path in paths:
            try:
                meta = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(meta, dict) and meta.get("sha256"):
                out.append({"path": path.relative_to(root).as_posix(), "fetchedAt": str(meta.get("fetched_at") or ""),
                            "url": str(meta.get("url") or ""), "sha256": str(meta.get("sha256") or "")})
    return out


def _sr_validate_row(row, root=SOURCE_REGISTRY_FIXTURES):
    problems = []
    for key in ("id", "label", "publisher", "cadence", "copy", "fixtures", "fetch", "graphFields"):
        if key not in row:
            problems.append("missing " + key)
    if set(row) - set(SOURCE_REGISTRY_ROW_KEYS):
        problems.append("unknown keys")
    cadence = row.get("cadence") or {}
    kind = str(cadence.get("kind") or "")
    if kind not in SOURCE_REGISTRY_CADENCES:
        problems.append("cadence kind")
    if not str(cadence.get("basis") or "").strip():
        problems.append("cadence basis")
    if kind in SOURCE_REGISTRY_PERIOD_MONTHS or kind in ("effective_annual", "fixed_month_day"):
        for key in ("lagDays", "overdueMarginDays"):
            if not isinstance(cadence.get(key), int) or cadence[key] < 0:
                problems.append("cadence " + key)
    if kind == "fixed_month_day" and not (isinstance(cadence.get("month"), int) and isinstance(cadence.get("day"), int)):
        problems.append("fixed_month_day month/day")
    if kind == "on_republication" and not (isinstance(cadence.get("recheckDays"), int) and cadence["recheckDays"] > 0):
        problems.append("recheckDays")
    copy = row.get("copy") or {}
    if str(copy.get("kind")) not in SOURCE_REGISTRY_COPY_KINDS:
        problems.append("copy kind")
    if copy.get("transform") is not None and copy.get("transform") not in ("fiscal_year_end", "month_end"):
        problems.append("copy transform")
    if copy.get("kind") == "stated" and (not _sr_date(copy.get("date")) or not str(copy.get("basis") or "").strip()):
        problems.append("stated copy")
    if not str(copy.get("meaning") or "").strip():
        problems.append("copy meaning")
    fixtures = row.get("fixtures") or []
    if not isinstance(fixtures, list) or not fixtures or not any((root / rel).exists() for rel in fixtures):
        problems.append("fixtures")
    fetch = row.get("fetch") or {}
    if str(fetch.get("kind")) not in SOURCE_REGISTRY_FETCH_KINDS:
        problems.append("fetch kind")
    if fetch.get("kind") in ("api_latest_statement", "fixed_url", "url_changes_each_period", "new_census_by_hand") and not str(fetch.get("url") or "").startswith("https://"):
        problems.append("fetch url")
    if fetch.get("kind") != "closed_record" and not isinstance(fetch.get("contentCheck"), dict):
        problems.append("contentCheck")
    if not isinstance(row.get("graphFields"), list) or not row.get("graphFields"):
        problems.append("graphFields")
    return problems


def _sr_cadence_text(cadence):
    kind = str(cadence.get("kind") or "")
    words = {"period_end_monthly": "monthly", "period_end_quarterly": "quarterly", "period_end_semiannual": "twice a year",
             "period_end_annual": "yearly, after the period ends", "effective_annual": "yearly, effective each January",
             "fixed_month_day": "yearly, by a fixed date", "on_republication": "no fixed cycle; re-checked",
             "closed_record": "a closed record; nothing newer is expected"}
    text = words.get(kind, kind)
    if kind == "fixed_month_day":
        text = "yearly, by {} {}".format(calendar.month_name[int(cadence["month"])], int(cadence["day"]))
    if kind == "on_republication":
        text = "no fixed cycle; re-checked every {} days".format(int(cadence.get("recheckDays") or 0))
    elif kind != "closed_record":
        text += "; published about {} days after the period, overdue {} days after that".format(int(cadence.get("lagDays") or 0), int(cadence.get("overdueMarginDays") or 0))
    return text


def source_registry_expected(graph, registry, as_of, root=SOURCE_REGISTRY_FIXTURES):
    """What the root block must be: the registry re-derived against this graph."""
    nodes = [n for n, _ in walk(graph)]
    entries, refused, unused, seen = [], [], [], set()
    for row in registry.get("sources") or []:
        problems = _sr_validate_row(row, root)
        if str(row.get("id")) in seen:
            problems.append("duplicate id")
        seen.add(str(row.get("id")))
        if problems:
            refused.append({"id": str(row.get("id") or ""), "problems": problems})
            continue
        if not any(source_registry_node_uses(n, list(row.get("graphFields") or [])) for n in nodes):
            unused.append(str(row.get("id") or ""))
            continue
        metas = _sr_metas(list(row.get("fixtures") or []), root)
        spec = row.get("copy") or {}
        kind = str(spec.get("kind") or "")
        copy = {"kind": kind, "date": None, "meaning": str(spec.get("meaning") or ""), "basis": str(spec.get("basis") or "")}
        if spec.get("edition"):
            copy["edition"] = str(spec["edition"])
        found = None
        if kind == "graph_root":
            found = _sr_transform(_sr_dotted(graph, str(spec.get("path") or "")), spec.get("transform"))
        elif kind == "graph_field_max":
            found = _sr_field_max(nodes, spec)
        elif kind == "stated":
            found = _sr_date(spec.get("date"))
            holds = _sr_graph_check(nodes, spec.get("graphCheck"))
            copy["graphCheck"] = "holds" if holds else ("not_made" if holds is None else "fails")
        else:
            dates = [d for d in (_sr_date(m["fetchedAt"]) for m in metas if m.get("fetchedAt")) if d]
            if dates:
                found = min(dates) if kind == "fixture_meta_oldest" else max(dates)
        copy["date"] = found.isoformat() if found else None
        fetched_all = [m["fetchedAt"] for m in metas if m.get("fetchedAt")]
        copy["fetchedAt"] = max(fetched_all)[:10] if fetched_all else None
        if copy.get("graphCheck") == "fails":
            refused.append({"id": str(row.get("id")), "problems": ["graphCheck fails"]})
            continue
        cadence = dict(row.get("cadence") or {})
        ckind = str(cadence.get("kind") or "")
        if found is None and ckind not in ("on_republication", "closed_record"):
            refused.append({"id": str(row.get("id")), "problems": ["no copy date"]})
            continue
        fetched = _sr_date(copy.get("fetchedAt"))
        expected = {"next": None, "expectedBy": None, "overdueAfter": None, "recheckDue": None}
        if ckind == "on_republication":
            base = found or fetched
            if base is not None:
                expected["recheckDue"] = _sr_add_days(base, int(cadence.get("recheckDays") or 0)).isoformat()
        elif ckind != "closed_record" and found is not None:
            if ckind in SOURCE_REGISTRY_PERIOD_MONTHS:
                nxt = _sr_add_months_end(found, SOURCE_REGISTRY_PERIOD_MONTHS[ckind])
            elif ckind == "effective_annual":
                nxt = datetime(found.year + 1, found.month, min(found.day, calendar.monthrange(found.year + 1, found.month)[1])).date()
            else:
                candidate = datetime(found.year, int(cadence["month"]), int(cadence["day"])).date()
                nxt = candidate if candidate > found else datetime(found.year + 1, int(cadence["month"]), int(cadence["day"])).date()
            expected_by = _sr_add_days(nxt, int(cadence.get("lagDays") or 0))
            expected = {"next": nxt.isoformat(), "expectedBy": expected_by.isoformat(),
                        "overdueAfter": _sr_add_days(expected_by, int(cadence.get("overdueMarginDays") or 0)).isoformat(), "recheckDue": None}
        if ckind == "closed_record":
            status = "closed_record"
        elif ckind == "on_republication":
            due = _sr_date(expected.get("recheckDue"))
            status = "copy_date_unknown" if due is None else ("recheck_due" if as_of > due else "current")
        elif found is None or not expected.get("expectedBy"):
            status = "copy_date_unknown"
        elif as_of <= _sr_date(expected["expectedBy"]):
            status = "current"
        elif as_of <= _sr_date(expected["overdueAfter"]):
            status = "newer_edition_expected"
        else:
            status = "overdue"
        expected_by = _sr_date(expected.get("expectedBy"))
        fetch = dict(row.get("fetch") or {})
        entries.append({
            "id": str(row.get("id") or ""), "label": str(row.get("label") or ""), "publisher": str(row.get("publisher") or ""),
            "cadence": dict(cadence, text=_sr_cadence_text(cadence)), "copy": copy, "expected": expected, "statusAtBuild": status,
            "lastReadAfterExpected": (fetched > expected_by) if (fetched and expected_by) else None,
            "graphFields": list(row.get("graphFields") or []), "fixtureCount": len(metas),
            "fetch": {"kind": str(fetch.get("kind") or ""), "url": str(fetch.get("url") or "")},
            "note": str(row.get("note") or ""), "perNodeDate": str(row.get("perNodeDate") or "") or None,
        })
    counts = {s: sum(1 for e in entries if e["statusAtBuild"] == s) for s in SOURCE_REGISTRY_STATUSES}
    return {"asOf": as_of.isoformat(), "cadencesAre": str(registry.get("cadencesAre") or ""), "sources": entries, "unused": unused, "counts": counts}, refused


def source_registry_violations(graph, label, registry_path=SOURCE_REGISTRY_PATH, fixtures_root=SOURCE_REGISTRY_FIXTURES):
    """The root's `__sourceRegistry` is honest: every source it lists is the
    registry's row re-derived against this graph as of the block's own build
    date, used by some node, and in the vocabulary; every registry row is
    either listed or named unused; the counts are the listed entries'; the
    field sits on the root alone. A graph the exporter's final passes did not
    run on (no `__heldPayDocuments` on the root) carries no block and is not
    asked for one. A used source the block omits is not a gate violation --
    a hand-edited test graph can grow a field after its build -- and
    tests/test_source_registry.py asserts `unused` is empty on the published
    graph, which is where that claim belongs."""
    out = []
    block = graph.get(SOURCE_REGISTRY_ROOT_FIELD)
    for node, _ in walk(graph):
        if node is not graph and SOURCE_REGISTRY_ROOT_FIELD in node:
            out.append("{}: carries __sourceRegistry, a root-only field".format(label(node)))
    if block is None:
        if "__heldPayDocuments" in graph:
            out.append("the root carries no __sourceRegistry block while the exporter's final passes ran")
        return out
    if not isinstance(block, dict):
        return out + ["__sourceRegistry is not an object"]
    as_of = _sr_date(block.get("asOf"))
    if as_of is None:
        return out + ["__sourceRegistry.asOf is not a date"]
    if as_of > datetime.now(timezone.utc).date():
        out.append("__sourceRegistry.asOf {} is in the future".format(block.get("asOf")))
    try:
        registry = json.loads(Path(registry_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return out + ["the source registry could not be read: {}".format(error)]
    expected, refused = source_registry_expected(graph, registry, as_of, fixtures_root)
    expected_by_id = {e["id"]: e for e in expected["sources"]}
    refused_ids = {r["id"]: r["problems"] for r in refused}
    registry_ids = [str(r.get("id") or "") for r in registry.get("sources") or []]
    listed = block.get("sources") if isinstance(block.get("sources"), list) else None
    if listed is None:
        return out + ["__sourceRegistry.sources is not a list"]
    listed_ids = []
    for entry in listed:
        if not isinstance(entry, dict):
            out.append("__sourceRegistry carries a source that is not an object")
            continue
        source_id = str(entry.get("id") or "")
        listed_ids.append(source_id)
        if source_id not in registry_ids:
            out.append("__sourceRegistry carries a source the registry does not: {}".format(source_id))
            continue
        if source_id in refused_ids:
            out.append("__sourceRegistry lists {} although its row does not re-adjudicate: {}".format(source_id, "; ".join(refused_ids[source_id])))
            continue
        mine = expected_by_id.get(source_id)
        if mine is None:
            out.append("__sourceRegistry lists {} although no node carries a field it feeds".format(source_id))
            continue
        if entry != mine:
            keys = [k for k in set(entry) | set(mine) if entry.get(k) != mine.get(k)]
            out.append("__sourceRegistry.{} differs from the re-derived entry on {}".format(source_id, ", ".join(sorted(keys))))
        if set(entry) - set(SOURCE_REGISTRY_ENTRY_KEYS):
            out.append("__sourceRegistry.{} carries keys outside the entry vocabulary".format(source_id))
        if entry.get("statusAtBuild") not in SOURCE_REGISTRY_STATUSES:
            out.append("__sourceRegistry.{} status {!r} is not in the vocabulary".format(source_id, entry.get("statusAtBuild")))
    unused = block.get("unused") if isinstance(block.get("unused"), list) else None
    if unused is None:
        out.append("__sourceRegistry.unused is not a list")
    else:
        for source_id in unused:
            if str(source_id) not in registry_ids:
                out.append("__sourceRegistry.unused names a source the registry does not: {}".format(source_id))
            elif str(source_id) in listed_ids:
                out.append("__sourceRegistry names {} both listed and unused".format(source_id))
        accounted = set(listed_ids) | {str(s) for s in unused}
        for source_id in registry_ids:
            if source_id not in accounted and source_id not in refused_ids:
                out.append("__sourceRegistry neither lists nor names unused the registry row {}".format(source_id))
    counts = {s: sum(1 for e in listed if isinstance(e, dict) and e.get("statusAtBuild") == s) for s in SOURCE_REGISTRY_STATUSES}
    if block.get("counts") != counts:
        out.append("__sourceRegistry.counts is not the count of the listed entries by status")
    if block.get("cadencesAre") != expected.get("cadencesAre"):
        out.append("__sourceRegistry.cadencesAre is not the registry's sentence")
    if set(block) - {"asOf", "cadencesAre", "sources", "unused", "counts"}:
        out.append("__sourceRegistry carries keys the derivation does not write: {}".format(sorted(set(block) - {"asOf", "cadencesAre", "sources", "unused", "counts"})))
    return out



# ---------------------------------------------------------------------------
# The change history and the review queue (Part 2 "Change history", criteria
# 5 and 7). The history next to the graph is a record of builds; the gate
# cannot re-derive a diff against a graph it does not have, so it checks that
# the LATEST entry describes THIS graph (its after-counts and anchor), that
# every entry is well formed, and that the review queue's graph-derived
# records are exactly the disagreements this graph publishes.
# ---------------------------------------------------------------------------

CHANGE_HISTORY_FILENAME = "change_history.json"
REVIEW_QUEUE_PATH = PROJECT_ROOT / "data" / "audit" / "review_queue.json"
CHANGE_BUDGET_RULES_ORIGINAL = ("node_count_drops", "measured_cost_moved_without_a_new_statement", "pay_claims_withdrawn_above_5_percent",
                                "anchor_period_goes_backwards", "anchor_lost")
CHANGE_BUDGET_RULES_SIX = CHANGE_BUDGET_RULES_ORIGINAL + ("rebuilt_without_a_statement",)
CHANGE_BUDGET_RULES = CHANGE_BUDGET_RULES_SIX + ("anchor_fiscal_year_changes",)
CHANGE_BUDGET_SIXTH_RULE_FROM = "2026-10-25"
CHANGE_BUDGET_SEVENTH_RULE_FROM = "2026-12-01"
CHANGE_BUDGET_FISCAL_YEAR_RULE = "anchor_fiscal_year_changes"
CHANGE_PAY_FIELDS = ("positionStatutoryPay", "positionSchedulePay", "positionPayRate", "positionGradePay", "positionCurrentPay",
                     "positionReportedPay", "positionDerivedPay", "positionTierPay", "positionTierReferencePay", "positionMilitaryPay")
REVIEW_QUEUE_KINDS = ("budget_hold", "node_removed", "claim_withdrawn", "method_withdrawn", "sourced_figure_withdrawn",
                      "measured_cost_moved_with_new_statement", "placement_directory_disagreement", "cost_weight_dispute",
                      "verification_failure", "source_overdue")
REVIEW_QUEUE_GRAPH_KINDS = ("placement_directory_disagreement", "cost_weight_dispute", "verification_failure", "source_overdue")
REVIEW_QUEUE_STATUSES = ("open", "closed", "resolved")


def review_queue_key(kind, *parts):
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]
    return "{}:{}".format(kind, digest)


def review_queue_expected_keys(graph):
    """The keys of every graph-derived record the queue must hold open."""
    keys = set()
    for node, _ in walk(graph):
        d = node.get("placementDirectoryDisagreement")
        if isinstance(d, dict):
            keys.add(review_queue_key("placement_directory_disagreement", node.get("id"), d.get("source")))
        w = node.get("cost_weight_dispute")
        if isinstance(w, dict):
            keys.add(review_queue_key("cost_weight_dispute", node.get("id"), w.get("source")))
        if node.get("verificationFailure") and not node.get("verificationMethod"):
            keys.add(review_queue_key("verification_failure", node.get("id"), node.get("verificationFailure")))
    registry = graph.get(SOURCE_REGISTRY_ROOT_FIELD) if isinstance(graph.get(SOURCE_REGISTRY_ROOT_FIELD), dict) else {}
    for entry in registry.get("sources") or []:
        if isinstance(entry, dict) and entry.get("statusAtBuild") == "overdue":
            keys.add(review_queue_key("source_overdue", entry.get("id"), (entry.get("expected") or {}).get("next")))
    return keys


NAME_DECISIONS_TABLE = PROJECT_ROOT / "data" / "curation" / "name_decisions.json"
NAME_DECISIONS_DISPOSITIONS = PROJECT_ROOT / "data" / "curation" / "list_dispositions.json"
NAME_DECISION_KINDS = ("graphs_own_grouping", "page_prints_another_wording")


def name_decisions_standing(nodes):
    """Mirror of data_pipeline.verification.name_decisions.decided_ids, stdlib only:
    (ids of nodes a standing decision explains, {id: why} for rows that do not stand)."""
    def collapse(text):
        return " ".join(str(text or "").split())

    def load(path):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    rows = {}
    for row in load(NAME_DECISIONS_DISPOSITIONS).get("curatedNames") or []:
        if isinstance(row, dict) and row.get("nodeId"):
            rows[str(row["nodeId"])] = (collapse(row.get("name")), str(row.get("disposition") or ""), collapse(row.get("basis")), "list_dispositions")
    for row in load(NAME_DECISIONS_TABLE).get("decisions") or []:
        if isinstance(row, dict) and row.get("nodeId"):
            rows[str(row["nodeId"])] = (collapse(row.get("name")), str(row.get("kind") or ""), collapse(row.get("basis")), "name_decisions")
    by_id = {str(n.get("id")): n for n in nodes}
    standing, stale = set(), {}
    for node_id, (name, kind, basis, source) in rows.items():
        node = by_id.get(node_id)
        if node is None:
            why = "the node is not in the graph"
        elif collapse(node.get("name")) != name:
            why = "the node no longer carries the name the row was written against"
        elif not basis:
            why = "a decision with no basis is an assertion"
        elif source == "name_decisions" and kind not in NAME_DECISION_KINDS:
            why = "kind " + repr(kind) + " is not in the vocabulary"
        elif not node.get("verificationFailure"):
            why = "the node carries no negative for the decision to explain"
        else:
            standing.add(node_id)
            continue
        if source == "name_decisions" or (node is not None and node.get("verificationFailure")):
            stale[node_id] = why
    return standing, stale


_CHANGE_RECORD_DATE = re.compile(r"([0-9]{4})-([0-9]{2})(?:-([0-9]{2}))?(?:$|[T ])")  # ASCII digits only, as in data_pipeline.changes


def change_fiscal_year(record_date):
    """Mirror of data_pipeline.changes.fiscal_year_of, stdlib only (tests/test_fiscal_year_rule_review.py pins them equal):
    the federal fiscal year a record date falls in (October to December count to the next year), None unless it is a real date."""
    if not isinstance(record_date, str):
        return None
    match = _CHANGE_RECORD_DATE.match(record_date.strip())
    if match is None:
        return None
    year, month, day = int(match.group(1)), int(match.group(2)), match.group(3)
    if not 1 <= month <= 12:
        return None
    if day is not None:
        try:
            datetime(year, month, int(day))
        except ValueError:
            return None
    return year + (1 if month >= 10 else 0)


def change_stated_fiscal_year(value):
    """Mirror of data_pipeline.changes.stated_fiscal_year, stdlib only (tests/test_fiscal_year_rule_review.py pins them equal):
    the fiscal year a budget summary states, when it is exactly four ASCII digits."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value).strip()
    return int(text) if len(text) == 4 and text.isascii() and text.isdigit() else None


def change_built_stamp(built_at):
    """The UTC instant a history entry's builtAt names, or None when it is not an ISO timestamp (a stamp with no offset is read as UTC)."""
    if not isinstance(built_at, str) or not re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", built_at.strip()):
        return None
    text = built_at.strip()
    try:
        stamp = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def change_built_date(built_at):
    """The UTC calendar date a history entry's builtAt names, or None when it is not an ISO timestamp. The date a rule set is
    required from is the UTC date: an offset written into the timestamp moves it across midnight, and a string prefix would not."""
    stamp = change_built_stamp(built_at)
    return None if stamp is None else stamp.date().isoformat()


def change_fiscal_year_rule_violations(index, entry, rules):
    """The seventh rule must follow from the anchors the entry itself records, in both directions: a statement of another
    fiscal year than the one before it trips it, and so does a summary whose stated fiscal year contradicts its own record date
    (recorded as anchor.after.statedFiscalYear). An entry whose anchors cross a year, or contradict themselves, and whose rule
    passes is a hold hidden; one whose rule tripped with neither is a hold with no cause on its face. The fiscal years an anchor
    records beside its record date must be that date's own, and the stated year an integer or null, as the build writes them."""
    anchor = entry.get("anchor") if isinstance(entry.get("anchor"), dict) else {}
    before = anchor.get("before") if isinstance(anchor.get("before"), dict) else {}
    after = anchor.get("after") if isinstance(anchor.get("after"), dict) else {}
    fy_before, fy_after = change_fiscal_year(before.get("recordDate")), change_fiscal_year(after.get("recordDate"))
    rollover = fy_before is not None and fy_after is not None and fy_before != fy_after
    stated = after.get("statedFiscalYear")
    stated_is_a_year = isinstance(stated, int) and not isinstance(stated, bool)
    contradicted = stated_is_a_year and fy_after is not None and stated != fy_after
    tripped = next((bool(r.get("tripped")) for r in rules if isinstance(r, dict) and r.get("rule") == CHANGE_BUDGET_FISCAL_YEAR_RULE), False)
    out = []
    for side, record in (("before", before), ("after", after)):
        # An integer exactly: 2027.0 equals 2027 and is not what the build writes, and a bool is an int to Python.
        if "fiscalYear" in record and (record["fiscalYear"] != change_fiscal_year(record.get("recordDate"))
                                        or (record["fiscalYear"] is not None and type(record["fiscalYear"]) is not int)):
            out.append("change history entry {}: anchor.{} records fiscalYear {!r}, but its record date {!r} falls in fiscal year {!r}".format(
                index, side, record["fiscalYear"], record.get("recordDate"), change_fiscal_year(record.get("recordDate"))))
        side_stated = record.get("statedFiscalYear")
        if side_stated is not None and type(side_stated) is not int:
            out.append("change history entry {}: anchor.{}.statedFiscalYear {!r} is not an integer or null, so the stated year was not read as the build reads it".format(
                index, side, side_stated))
    if rollover and not tripped:
        out.append("change history entry {}: its anchors move from fiscal year {} ({}) to fiscal year {} ({}) and {} did not trip".format(
            index, fy_before, before.get("recordDate"), fy_after, after.get("recordDate"), CHANGE_BUDGET_FISCAL_YEAR_RULE))
    elif contradicted and not tripped:
        out.append("change history entry {}: its stated fiscal year {} contradicts its record date {} (fiscal year {}) and {} did not trip".format(
            index, stated, after.get("recordDate"), fy_after, CHANGE_BUDGET_FISCAL_YEAR_RULE))
    if tripped and not (rollover or contradicted):
        out.append("change history entry {}: {} tripped with anchors that stay in one fiscal year ({} to {}) and no stated fiscal year that contradicts them".format(
            index, CHANGE_BUDGET_FISCAL_YEAR_RULE, before.get("recordDate"), after.get("recordDate")))
    return out


def change_history_violations(graph, graph_path, label, queue_path=REVIEW_QUEUE_PATH):
    out = []
    history_path = Path(graph_path).parent / CHANGE_HISTORY_FILENAME
    if not history_path.is_file():
        return out
    try:
        history = json.loads(history_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return ["the change history could not be read: {}".format(error)]
    if not isinstance(history, list) or not history:
        return ["the change history is not a non-empty list"]
    for i, entry in enumerate(history):
        if not isinstance(entry, dict):
            out.append("change history entry {} is not an object".format(i))
            continue
        for key in ("builtAt", "summary", "budget", "anchor"):
            if key not in entry:
                out.append("change history entry {} lacks {}".format(i, key))
        budget = entry.get("budget") or {}
        rules = budget.get("rules") if isinstance(budget, dict) else None
        carried = {r.get("rule") for r in rules if isinstance(r, dict)} if isinstance(rules, list) else set()
        # An entry recorded before the sixth rule existed (2026-10-25) carries the
        # original five and no other; one recorded before the seventh (2026-12-01)
        # carries six; every later entry carries all seven. The date is the UTC
        # date of builtAt, and an entry whose builtAt is not a timestamp cannot
        # claim to be old: it is refused, and held to every rule meanwhile.
        built = change_built_date(entry.get("builtAt"))
        if built is None and "builtAt" in entry:
            out.append("change history entry {} has no readable builtAt timestamp ({!r})".format(i, entry.get("builtAt")))
        # `fiscalYear` in an anchor is written by the code that carries the seventh rule and by nothing older (the committed
        # history has it on exactly the entries that carry seven rules): an entry that has it was written by seven-rule code,
        # whatever date it gives itself, and cannot be passed off as an older six-rule one.
        anchor_sides = [entry.get("anchor", {}).get(side) for side in ("before", "after")] if isinstance(entry.get("anchor"), dict) else []
        by_seven_rule_code = any(isinstance(a, dict) and ("fiscalYear" in a or "statedFiscalYear" in a) for a in anchor_sides)
        required = (set(CHANGE_BUDGET_RULES) if built is None or by_seven_rule_code or built >= CHANGE_BUDGET_SEVENTH_RULE_FROM
                    else set(CHANGE_BUDGET_RULES_SIX) if built >= CHANGE_BUDGET_SIXTH_RULE_FROM else set(CHANGE_BUDGET_RULES_ORIGINAL))
        if not isinstance(rules, list) or not (required <= carried <= set(CHANGE_BUDGET_RULES)):
            out.append("change history entry {} does not carry every budget rule".format(i))
        elif budget.get("held") != any(bool(r.get("tripped")) for r in rules):
            out.append("change history entry {}: held disagrees with its rules".format(i))
        elif CHANGE_BUDGET_FISCAL_YEAR_RULE in carried:
            out.extend(change_fiscal_year_rule_violations(i, entry, rules))
        if built is not None and built > datetime.now(timezone.utc).date().isoformat():
            out.append("change history entry {} is dated in the future".format(i))
    # Newest first, no two builds at one instant: the entry the gate checks against the graph is the first, and the update job
    # attributes a hold to the first, so a history that is out of order (a swapped pair, a repeated build, a newer entry left at the
    # tail) would check and blame the wrong build. Compared as instants, not strings: the stamps are written with Z, +00:00 and fractions.
    stamped = [(i, change_built_stamp(entry.get("builtAt"))) for i, entry in enumerate(history) if isinstance(entry, dict)]
    stamped = [(i, stamp) for i, stamp in stamped if stamp is not None]
    for (newer_index, newer), (older_index, older) in zip(stamped, stamped[1:]):
        if not newer > older:
            out.append("change history entry {} (built {}) is not newer than entry {} (built {}): the history is newest first, with no two entries of one instant".format(
                newer_index, history[newer_index].get("builtAt"), older_index, history[older_index].get("builtAt")))
    latest = history[0] if isinstance(history[0], dict) else {}
    nodes = [n for n, _ in walk(graph)]
    measured = sum(1 for n in nodes if str(n.get("cost_status") or "") in ("official", "root_total"))
    posts_priced = sum(1 for n in nodes if is_post(n) and any(isinstance(n.get(f), dict) for f in CHANGE_PAY_FIELDS))
    anchor = str((graph.get("__budgetSummary") or {}).get("record_date") or "")[:10] or None
    after = {
        "nodes.after": ((latest.get("nodes") or {}).get("after"), len(nodes)),
        "measuredCosts.after": ((latest.get("measuredCosts") or {}).get("after"), measured),
        "pay.claimsAfter": ((latest.get("pay") or {}).get("claimsAfter"), posts_priced),
        "anchor.after.recordDate": (((latest.get("anchor") or {}).get("after") or {}).get("recordDate"), anchor),
    }
    # The fiscal years the latest entry records beside its record date are the graph's own: the year of the record date it carries,
    # and the year its summary states. Compared only where the entry has the key (an entry of older code has neither).
    latest_anchor = latest.get("anchor") if isinstance(latest.get("anchor"), dict) else {}
    latest_after = latest_anchor.get("after") if isinstance(latest_anchor.get("after"), dict) else {}
    summary = graph.get("__budgetSummary") if isinstance(graph.get("__budgetSummary"), dict) else {}
    if "fiscalYear" in latest_after:
        after["anchor.after.fiscalYear"] = (latest_after["fiscalYear"], change_fiscal_year(anchor))
    if "statedFiscalYear" in latest_after:
        after["anchor.after.statedFiscalYear"] = (latest_after["statedFiscalYear"], change_stated_fiscal_year(summary.get("fiscal_year")))
    for key, (recorded, actual) in after.items():
        if recorded != actual:
            out.append("the latest change history entry says {} = {!r}; this graph has {!r}".format(key, recorded, actual))
    if latest.get("trimmed"):
        out.append("the latest change history entry is trimmed; the newest entry must be whole")
    if not Path(queue_path).is_file():
        return out
    try:
        queue = json.loads(Path(queue_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return out + ["the review queue could not be read: {}".format(error)]
    if not isinstance(queue, list):
        return out + ["the review queue is not a list"]
    open_graph_keys = set()
    seen = set()
    for record in queue:
        if not isinstance(record, dict):
            out.append("a review queue record is not an object")
            continue
        key = str(record.get("key") or "")
        if key in seen:
            out.append("review queue key {} appears twice".format(key))
        seen.add(key)
        if record.get("kind") not in REVIEW_QUEUE_KINDS:
            out.append("review queue record {} has kind {!r} outside the vocabulary".format(key, record.get("kind")))
        if record.get("status") not in REVIEW_QUEUE_STATUSES:
            out.append("review queue record {} has status {!r} outside the vocabulary".format(key, record.get("status")))
        if not isinstance(record.get("documents"), list) or not record["documents"]:
            out.append("review queue record {} names no document".format(key))
        if not str(record.get("opened") or "")[:10] or str(record.get("opened"))[:10] > datetime.now(timezone.utc).date().isoformat():
            out.append("review queue record {} has no past opening date".format(key))
        if record.get("status") == "closed" and not record.get("closed"):
            out.append("review queue record {} is closed with no closing date".format(key))
        if record.get("kind") in REVIEW_QUEUE_GRAPH_KINDS and record.get("status") in ("open", "resolved"):
            open_graph_keys.add(key)
    expected = review_queue_expected_keys(graph)
    for key in sorted(expected - open_graph_keys):
        out.append("the graph publishes a disagreement the review queue does not hold open: {}".format(key))
    for key in sorted(open_graph_keys - expected):
        out.append("the review queue holds open a disagreement the graph no longer publishes: {}".format(key))
    return out



# ---------------------------------------------------------------------------
# The flat CSV beside the graph (Part 2, "Export / download"): one row per
# node, in tree order, with figures that are the nodes' own. Mirrors
# scripts/export_flat_csv.py's columns; tests/test_export_csv.py pins them equal
# and compares the committed file with a fresh render byte for byte.
# ---------------------------------------------------------------------------

FLAT_CSV_FILENAME = "nodes.csv"
FLAT_CSV_COLUMNS = (
    "id", "name", "type", "parent_id", "parent_name", "depth", "branch", "lifecycle",
    "cost_status", "cost_amount_usd", "cost_basis", "cost_validation", "treasury_row_name", "treasury_section", "cost_source_url", "cost_period",
    "usaspending_gross_outlays_usd", "usaspending_period", "usaspending_url",
    "omb_outlays_usd", "omb_fiscal_year", "omb_url",
    "audited_net_cost_usd", "audited_fiscal_year", "audited_url",
    "combined_statement_net_outlays_usd", "combined_statement_fiscal_year", "combined_statement_url",
    "disbursements_usd", "disbursements_period_start", "disbursements_period_end", "disbursements_url",
    "employees_official", "employees_source", "employees_period", "employees_url",
    "payroll_official_usd", "payroll_employees", "payroll_period",
    "pay_field", "pay_amount_usd", "pay_minimum_usd", "pay_maximum_usd", "pay_source", "pay_url", "pay_documents",
    "verification_method", "verification_url", "verification_date", "verification_no_document_kind",
    "placement_method", "placement_url",
    "cost_blank_kind", "pay_blank_kind", "pay_employer_kind",
)


def flat_csv_violations(graph, graph_path, label):
    import csv

    path = Path(graph_path).parent / FLAT_CSV_FILENAME
    if not path.is_file():
        return []
    out = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != FLAT_CSV_COLUMNS:
            return ["{} does not carry the expected columns".format(FLAT_CSV_FILENAME)]
        rows = list(reader)
    pairs = list(walk(graph))
    nodes = {str(n.get("id") or ""): (n, p) for n, p in pairs}
    if len(rows) != len(pairs):
        out.append("{} has {:,} rows; the graph has {:,} nodes".format(FLAT_CSV_FILENAME, len(rows), len(pairs)))
    seen = set()
    for row in rows:
        node_id = row.get("id") or ""
        if node_id in seen:
            out.append("{}: {} appears twice".format(FLAT_CSV_FILENAME, node_id))
        seen.add(node_id)
        if node_id not in nodes:
            out.append("{}: {} is not a node of the graph".format(FLAT_CSV_FILENAME, node_id))
            continue
        node, parent = nodes[node_id]
        if row.get("name") != str(node.get("name") or ""):
            out.append("{}: {} carries the name {!r}, the graph {!r}".format(FLAT_CSV_FILENAME, node_id, row.get("name"), node.get("name")))
        if row.get("parent_id") != str((parent or {}).get("id") or ""):
            out.append("{}: {} is filed under {!r}, the tree under {!r}".format(FLAT_CSV_FILENAME, node_id, row.get("parent_id"), (parent or {}).get("id")))
        if row.get("cost_status") != str(node.get("cost_status") or ""):
            out.append("{}: {} cost_status {!r} is not the node's {!r}".format(FLAT_CSV_FILENAME, node_id, row.get("cost_status"), node.get("cost_status")))
        status = str(node.get("cost_status") or "")
        amount = node.get("resolved_total_amount")
        expected_amount = "{:.2f}".format(float(amount)) if status in ("official", "root_total", "allocated", "scaled_official") and amount is not None else ""
        if row.get("cost_amount_usd") != expected_amount:
            out.append("{}: {} cost_amount_usd {!r} is not the node's {!r}".format(FLAT_CSV_FILENAME, node_id, row.get("cost_amount_usd"), expected_amount))
        if row.get("cost_amount_usd") == "0.00":
            out.append("{}: {} publishes a zero cost".format(FLAT_CSV_FILENAME, node_id))
        if row.get("verification_method") != str(node.get("verificationMethod") or ""):
            out.append("{}: {} verification_method is not the node's".format(FLAT_CSV_FILENAME, node_id))
        headcount_source = node.get("employeesOfficialSource") if isinstance(node.get("employeesOfficialSource"), dict) else {}
        expected_headcount = str(node.get("employeesOfficial")) if isinstance(node.get("employeesOfficial"), int) else ""
        if (row.get("employees_official"), row.get("employees_source"), row.get("employees_period")) != (
                expected_headcount, str(headcount_source.get("source") or ""), str(headcount_source.get("period") or "")):
            out.append("{}: {} headcount columns are not the node's".format(FLAT_CSV_FILENAME, node_id))
        payroll_block = node.get("payrollOfficial") if isinstance(node.get("payrollOfficial"), dict) else {}
        if (row.get("payroll_employees"), row.get("payroll_period")) != (
                str(payroll_block.get("employees")) if isinstance(payroll_block.get("employees"), int) else "", str(payroll_block.get("period") or "")):
            out.append("{}: {} payroll count or period is not the node's".format(FLAT_CSV_FILENAME, node_id))
        for column in FLAT_CSV_COLUMNS:
            if column.endswith("_url") and row.get(column) and not row[column].startswith(("https://", "http://")):
                out.append("{}: {} {} {!r} is not a URL".format(FLAT_CSV_FILENAME, node_id, column, row[column]))
        if row.get("verification_url") and row["verification_url"] not in (node.get("evidenceUrls") or []):
            out.append("{}: {} verification_url is not one of the node's evidence URLs".format(FLAT_CSV_FILENAME, node_id))
        if row.get("pay_field") and not isinstance(node.get(row["pay_field"]), dict):
            out.append("{}: {} names a pay field {} the node does not carry".format(FLAT_CSV_FILENAME, node_id, row["pay_field"]))
        block = node.get(row.get("pay_field") or "")
        if row.get("pay_amount_usd") and (not isinstance(block, dict) or "{:.2f}".format(float(block.get("amount") or 0)) != row["pay_amount_usd"]):
            out.append("{}: {} pay_amount_usd is not the block's".format(FLAT_CSV_FILENAME, node_id))
    for node_id in set(nodes) - seen:
        out.append("{}: the node {} has no row".format(FLAT_CSV_FILENAME, node_id))
    return out


def main(argv):
    graph_path = Path(argv[1]) if len(argv) > 1 else DEFAULT_GRAPH
    if not graph_path.exists():
        print("FATAL: no graph at {}".format(graph_path))
        return 2

    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    nodes = [node for node, _ in walk(graph)]
    pairs = list(walk(graph))
    # The tree is the authority on placement. `parentId` is stamped only on the
    # exported node list, not on every tree node, so a check that read it would
    # silently pass for most of the graph -- which is exactly what the scoped
    # Executive Schedule claim cannot afford: it identifies a node by its name
    # AND the body above it, and "General Counsel" is the name of 84 nodes.
    tree_parents = {
        str(node.get("id") or ""): str((parent or {}).get("id") or "")
        for node, parent in pairs
    }
    # The parent's NAME, off the same walk, for the current PLUM export's
    # filing check: the export names the organisation it files a title under,
    # and the gate compares that with the parent the tree actually gives.
    name_by_id = {str(node.get("id") or ""): node.get("name") for node, _ in pairs}
    # The parent's TYPE, off the same walk, for the member-seat rule: a
    # committee's chair or ranking member is priced at the seat rate only
    # under a parent typed Committee or Subcommittee.
    type_by_id = {str(node.get("id") or ""): node.get("type") for node, _ in pairs}
    # The same index by node, built here rather than 600 lines down, because
    # the alias checks need to read the OWNER of a row off the graph: an
    # organisation-scoped match belongs to an ancestor, and the rename guard
    # is a fact about that ancestor's current name.
    by_id = {str(node.get("id") or ""): node for node, _ in pairs}
    print("Validating {} ({:,} nodes)\n".format(graph_path, len(nodes)))

    gate = Gate()

    # 1. Root identity.
    root_id = str(graph.get("id") or "")
    gate.check(
        "root id",
        [] if root_id == EXPECTED_ROOT_ID else ["root id is {!r}, expected {!r}".format(root_id, EXPECTED_ROOT_ID)],
    )

    # 2. A measured cost is the Treasury anchor on the root, or a Treasury
    #    outlay line applied to the one node it names (an official rollup with
    #    the FiscalData source on it). Anything else claiming measurement is an
    #    estimate wearing the wrong badge; a root that does not is a missing anchor.
    verified = [n for n in nodes if str(n.get("costVerificationStatus") or "").lower() == "verified"]
    illegitimate = []
    for node in verified:
        if node is graph:
            continue
        types = node.get("sourceTypes") if isinstance(node.get("sourceTypes"), list) else []
        urls_here = node.get("sourceUrls") if isinstance(node.get("sourceUrls"), list) else []
        backed = (
            str(node.get("cost_status") or "") == "official"
            and node.get("rollup_total_amount") is not None
            and "treasury_outlays" in types
            # The type is a label; the URL is the evidence. The evidence module
            # once stripped the FiscalData URL from 26 measured nodes and this
            # check, keyed on the type alone, let the Supreme Court cite a court
            # About page as the source of its outlays.
            and any("fiscaldata.treasury.gov" in str(u) for u in urls_here)
        )
        if not backed:
            illegitimate.append("{} claims a measured cost without a Treasury line and its URL".format(label(node)))
    measured_violations = list(illegitimate)
    if graph not in verified:
        measured_violations.insert(0, "root {} is not measured (no Treasury anchor)".format(label(graph)))
    header_sum_count = sum(1 for n in verified if n is not graph and n.get("treasury_header_sum") is True)
    gate.check(
        "measured costs are the root and Treasury lines only",
        measured_violations,
        " — root + {} Treasury line(s), {} of them the sum of the lines beneath a header the statement totals nowhere".format(
            len(verified) - (1 if graph in verified else 0), header_sum_count)
        if not measured_violations else "",
    )

    # 3. Every amount carries a provenance label.
    gate.check(
        "every amount has a cost_status",
        [label(n) for n in nodes if amount_of(n) is not None and not n.get("cost_status")],
    )

    # 4. attachToRoot together with parentId asserts a discovered reporting line
    #    to the Constitution.
    gate.check(
        "no attachToRoot with a parentId",
        [label(n) for n in nodes if n.get("attachToRoot") and n.get("parentId")],
    )

    # 5. A part cannot cost more than the whole — less the whole's negative
    #    parts. Since the statement's receipts are carried as explicit
    #    negative lines, a positive child may reach the parent's figure plus
    #    what its negative siblings take back (CMS's $2.3T sits inside HHS's
    #    $1.7T net beside −$749B of Medicare premiums and transfers), and no
    #    further. A line the Treasury files under another section is outside
    #    the parent's total altogether and is checked in the report instead.
    def is_external(node):
        # A line the Treasury files under another section, or a printed line
        # that is also one of another node's header-sum components (its money
        # already inside that node's figure; the stamp is re-derived from the
        # statement by its own check below, so a forged one fails the gate).
        return node.get("treasury_external_section") is True or bool(node.get("treasury_counted_in_header_sum"))

    over_parent = []
    for parent, _ in pairs:
        parent_amount = amount_of(parent)
        if parent_amount is None:
            continue
        kids = [c for c in (parent.get("children") or []) if isinstance(c, dict) and not is_external(c)]
        negatives = sum(a for a in (amount_of(c) for c in kids) if a is not None and a < 0)
        pool = parent.get("treasury_pool_negative")
        capacity = parent_amount - negatives + (-float(pool) if isinstance(pool, (int, float)) and pool < 0 else 0.0)
        for child in kids:
            child_amount = amount_of(child)
            if child_amount is None or child_amount <= 0:
                continue
            if child_amount > capacity * (1 + 1e-9) + 0.01:
                over_parent.append(
                    "{} = {:,.2f} > parent {} = {:,.2f} less its negative lines {:,.2f}".format(
                        label(child), child_amount, label(parent), parent_amount, negatives
                    )
                )
    gate.check("no child costs more than its parent less the parent's negative lines", over_parent)

    # 6. Direct children must not sum past the root total.
    root_amount = amount_of(graph)
    child_sum = sum(a for a in (amount_of(c) for c in (graph.get("children") or []) if isinstance(c, dict)) if a is not None)
    if root_amount is None:
        gate.check("children sum within the root total", ["root has no resolved_total_amount"])
    else:
        delta = child_sum - root_amount
        pct = (delta / root_amount * 100) if root_amount else 0.0
        detail = " — children {:,.2f} vs root {:,.2f} (delta {:+,.2f}, {:+.4f}%)".format(
            child_sum, root_amount, delta, pct
        )
        over = child_sum > root_amount * (1 + CHILD_SUM_TOLERANCE)
        gate.check(
            "children sum within the root total",
            ["children exceed the root total by {:,.2f} ({:.4f}%)".format(delta, pct)] if over else [],
            detail,
        )

    # 7. sourceCount and sourceUrls must never disagree.
    disagreements = []
    for node in nodes:
        try:
            count = int(node.get("sourceCount") or 0)
        except (TypeError, ValueError):
            count = 0
        urls = node.get("sourceUrls")
        urls = urls if isinstance(urls, list) else []
        if count > 0 and not urls:
            disagreements.append("{} claims {} source(s) with an empty sourceUrls".format(label(node), count))
        elif urls and count == 0:
            disagreements.append("{} has {} sourceUrls but sourceCount 0".format(label(node), len(urls)))
    gate.check("sourceCount agrees with sourceUrls", disagreements)

    # 7b. A confidence score counts each page once.
    gate.check(
        "a confidence score counts each page once",
        [violation for node in nodes for violation in repeated_page_violations(node, label(node))],
    )

    # 8. Duplicate ids.
    id_counts = Counter(str(n.get("id") or "") for n in nodes)
    gate.check(
        "no duplicate node ids",
        ["{} appears {} times".format(node_id, count) for node_id, count in id_counts.items() if count > 1],
    )

    # 10. An amount of zero (or less) is a claim that the thing is free. A share
    #     the cascade could not resolve must say so with cost_status
    #     'unavailable' and no amount, never with $0.00.
    #     A negative figure is a different thing: net outlays below zero are
    #     what the Treasury reports for the Mint, the FDIC, the Executive
    #     Office of the President, and for the receipts it nets inside every
    #     section. Those may be negative — a Treasury line, a receipts line
    #     the exporter carries explicitly, or an estimate for a grouping whose
    #     measured members net below zero (stamped measured_net_beneath) —
    #     and nothing else may.
    non_positive = []
    unlabelled_missing = []
    for node in nodes:
        amount = amount_of(node)
        if amount is not None and amount == 0:
            non_positive.append("{} = 0.00".format(label(node)))
        elif amount is not None and amount < 0:
            measured_line = node.get("rollup_total_amount") is not None and str(node.get("treasury_row_name") or "")
            receipts_line = str(node.get("synthetic") or "") == "treasury_receipts"
            net_beneath = node.get("measured_net_beneath")
            negative_grouping = isinstance(net_beneath, (int, float)) and net_beneath < 0 and str(node.get("cost_status") or "") == "allocated"
            if not (measured_line or receipts_line or negative_grouping):
                non_positive.append("{} = {:,.2f} is negative without a Treasury line behind it".format(label(node), amount))
        elif amount is None and str(node.get("cost_status") or "") != "unavailable":
            unlabelled_missing.append("{} has no amount and cost_status {!r}".format(label(node), node.get("cost_status")))
    gate.check("no zero amounts, and no negative amount without a Treasury line behind it", non_positive)
    gate.check("a missing amount is labelled unavailable", unlabelled_missing)
    # A Treasury line is a measured figure; while the root is anchored, every
    # one is published, in full or capped, never as "not available". Six lines
    # under the independent-agencies grouping ($3.08B, the Peace Corps among
    # them) were hidden this way once, and the cap summary never counted them
    # because it counts only scaled_official nodes.
    hidden_lines = []
    if str(graph.get("cost_status") or "") == "root_total" and graph.get("resolved_total_amount") is not None:
        for node in nodes:
            if node is graph:
                continue
            line = node.get("rollup_total_amount")
            if isinstance(line, (int, float)) and line != 0 and str(node.get("cost_status") or "") == "unavailable":
                hidden_lines.append("{} carries a Treasury line of {:,.2f} but is published unavailable".format(label(node), line))
    gate.check("no Treasury line is hidden as unavailable", hidden_lines)

    # 11. Check 6, at every level: the parts of any node must fit inside it —
    #     signed, with two named exceptions the node itself declares. A line
    #     the Treasury files under another section is not part of this
    #     parent's total (treasury_external_section). And a netted unit whose
    #     lines exceed its net total by a negative line the graph has no node
    #     for carries treasury_pool_negative, the exact excess, and its
    #     unlined children publish nothing; the excess is allowed, to the cent.
    over_parent_sums = []
    external_lines = []
    negative_pools = []
    for parent, _ in pairs:
        parent_amount = amount_of(parent)
        if parent_amount is None:
            continue
        children = [c for c in (parent.get("children") or []) if isinstance(c, dict)]
        external_lines.extend(c for c in children if is_external(c))
        child_amounts = [a for a in (amount_of(c) for c in children if not is_external(c)) if a is not None]
        if not child_amounts:
            continue
        total = sum(child_amounts)
        allowance = 0.0
        pool = parent.get("treasury_pool_negative")
        if isinstance(pool, (int, float)) and pool < 0:
            allowance = -float(pool)
            negative_pools.append(parent)
        # A netted unit that declares `treasury_unapportioned` is saying, in a
        # figure of its own, exactly how much of its total reaches no node —
        # the statement's lines this graph has no unit for, going nowhere. Then
        # the parts DO account for the whole, and the honest test is the
        # identity rather than an inequality: children + unapportioned must
        # equal the parent, to the cent. That is strictly stronger than the
        # bound below wherever it applies, and it is what lets a unit whose net
        # total is NEGATIVE pass at all — the General Services Administration
        # nets -$1.06bn, carries one receipts line of -$274.8m and declares the
        # remaining -$789.2m unapportioned, and the one-sided bound read the
        # less-negative child sum as overshooting its more-negative parent.
        unapportioned = parent.get("treasury_unapportioned")
        if isinstance(unapportioned, (int, float)):
            drift = abs(total + float(unapportioned) - parent_amount)
            if drift > abs(parent_amount) * CHILD_SUM_TOLERANCE + 0.01:
                over_parent_sums.append(
                    "children of {} sum to {:,.2f} and it declares {:,.2f} unapportioned, "
                    "which comes to {:,.2f}, not its total {:,.2f}".format(
                        label(parent), total, float(unapportioned),
                        total + float(unapportioned), parent_amount)
                )
            continue
        if total > parent_amount + abs(parent_amount) * CHILD_SUM_TOLERANCE + allowance + 0.01:
            over_parent_sums.append(
                "children of {} sum to {:,.2f} > {:,.2f}{}".format(
                    label(parent), total, parent_amount, " + declared negative pool {:,.2f}".format(allowance) if allowance else ""
                )
            )
    gate.check("children sum within every parent's total", over_parent_sums)

    # 12. A cost source count is a claim of evidence for the figure. It needs a
    #     source URL, an official rollup on the node, or — for the root only —
    #     the Treasury summary the graph carries.
    unsupported_cost_sources = []
    for node in nodes:
        try:
            cost_sources = int(node.get("costSourceCount") or 0)
        except (TypeError, ValueError):
            cost_sources = 0
        if cost_sources <= 0:
            continue
        urls = node.get("sourceUrls") if isinstance(node.get("sourceUrls"), list) else []
        has_rollup = node.get("rollup_total_amount") is not None
        is_anchor = node is graph and isinstance(graph.get("__budgetSummary"), dict)
        if not (urls or has_rollup or is_anchor):
            unsupported_cost_sources.append(
                "{} claims {} cost source(s) with no sourceUrls and no rollup".format(label(node), cost_sources)
            )
    gate.check("costSourceCount is backed by evidence", unsupported_cost_sources)

    # 9. Root fan-out. 3,438 top-level children was the symptom that started this.
    top_level = graph.get("children") or []
    # The root's children are the three branches of the federal government.
    # A node published beside them claims to be a fourth. "At most 10" was a
    # size check, not a structural one, and it let one through.
    BRANCH_IDS = ("legislative-branch", "executive-branch", "judicial-branch")
    # One exception, by design: the government-wide offsetting receipts the
    # Treasury nets against Total Outlays without assigning them to any
    # branch. It is a Treasury accounting line, not a fourth branch, and it
    # is the only thing allowed beside the three.
    receipts_at_root = [
        c for c in top_level
        if isinstance(c, dict) and str(c.get("synthetic") or "") == "treasury_receipts"
        and str(c.get("id") or "") == "treasury-undistributed-offsetting-receipts"
    ]
    actual_top = tuple(str(c.get("id") or "") for c in top_level if c not in receipts_at_root)
    if len(receipts_at_root) > 1:
        actual_top = actual_top + ("treasury-undistributed-offsetting-receipts",) * (len(receipts_at_root) - 1)
    gate.check(
        "root's children are exactly the three branches",
        ["root has {}, expected {}".format(list(actual_top), list(BRANCH_IDS))] if actual_top != BRANCH_IDS else [],
        " — {}".format(len(top_level)),
    )

    # 13. A verification claim is a fetch that happened: a check date must be a
    # real, past ISO date, and a node that says how it was verified must carry
    # the URL it was verified against. The site draws "checked and failed"
    # from a date without a URL, so that pairing is allowed; a method without
    # a URL is not.
    today = datetime.now(timezone.utc).date().isoformat()
    bad_dates, method_without_url = [], []
    for node in nodes:
        stamp = node.get("lastVerified")
        if stamp is not None:
            text = str(stamp).strip()
            iso_ok = bool(re.match(r"^\d{4}-\d{2}-\d{2}", text))
            if not iso_ok or text[:10] > today:
                bad_dates.append("{} lastVerified {!r}".format(label(node), stamp))
        if node.get("verificationMethod") and not (node.get("sourceUrls") if isinstance(node.get("sourceUrls"), list) else []):
            method_without_url.append(label(node))
    gate.check("every lastVerified is a past ISO date", bad_dates)
    gate.check("every verification method is backed by a source URL", method_without_url)

    # A failed existence check and a source are contradictory claims about the
    # same node; the merge order between the evidence pass and the Treasury
    # pass is exactly what could produce both. And a node is only allowed to
    # call a source official when a .gov/.mil URL is actually there.
    KNOWN_METHODS = {
        "name_labelled_on_own_official_page",
        "name_labelled_on_parent_official_page",
        "name_labelled_on_its_organisations_official_page",
        "listed_in_federal_register_agency_directory",
        "listed_in_senate_committee_list",
        "listed_in_house_clerk_committee_list",
        "listed_in_opm_plum_archive",
        PLUM_CURRENT_METHOD,
        GOVMAN_METHOD,
        GOVMAN_ORG_METHOD,
        GOVMAN_OFFICE_METHOD,
        FR_SIGNATURE_METHOD,
    }
    # Placement claims that rest on reading a page, as opposed to consulting a
    # separate document. Only these are refused on a post; see below.
    PAGE_PLACEMENT_METHODS = {"name_labelled_on_parent_official_page", POST_PAGE_METHOD}
    KNOWN_FAILURES = {"not_found", "not_in_official_list"}
    # Mirrors evidence.UNREAD_KINDS, stdlib-only by design (this file imports
    # nothing from data_pipeline); tests/test_verification.py pins the two equal.
    UNREAD_KINDS = {
        "host_refuses_crawler", "robots_unreachable", "page_not_found",
        "page_below_readable_floor", "site_failing", "network_error", "other",
    }

    def _past_iso(text):
        from datetime import date  # local, as the lastVerified check above does
        try:
            when = date.fromisoformat(str(text or "")[:10])
        except ValueError:
            return False
        return when <= date.today()
    COMMITTEE_LIST_URLS = ("https://www.senate.gov/", "https://clerk.house.gov/")
    failure_beside_source, unofficial_official, unknown_method = [], [], []
    unread_violations = []
    # Kept apart from unknown_method deliberately: a pay defect printed under
    # "every verification method is one this pipeline can produce" would be
    # reported as the wrong kind of fault.
    bad_table_pay = []
    bad_grade_pay = []
    bad_statutory_pay = []
    bad_tier_pay = []
    bad_derived_pay = []
    bad_tier_reference_pay = []
    bad_military_pay = []
    bad_pay_documents = []
    bad_schedule_pay = []
    bad_reported_pay = []
    bad_usaspending = []
    bad_spending_by_kind = []
    bad_current_listing = []
    bad_current_pay = []
    bad_vacancy_listing = []
    for node in nodes:
        urls = [str(u) for u in (node.get("sourceUrls") or []) if str(u).startswith(("http://", "https://"))]
        official = [u for u in urls if urlparse(u).netloc.lower().endswith((".gov", ".mil"))]
        if node.get("verificationFailure") and urls:
            failure_beside_source.append("{} claims {!r} beside {} source(s)".format(label(node), node["verificationFailure"], len(urls)))
        if node.get("verificationFailure") and str(node.get("verificationFailure")) not in KNOWN_FAILURES:
            unknown_method.append("{} verificationFailure {!r}".format(label(node), node.get("verificationFailure")))
        unread = node.get("verificationUnread")
        if unread is not None:
            # A page that went unread, and why. It may sit beside a directory
            # or Manual method (a different document) but never beside a page
            # method, since a page method means a page WAS read; every field
            # has to be the record's, and the host has to be the URL's own.
            if not isinstance(unread, dict):
                unread_violations.append("{} verificationUnread is not an object".format(label(node)))
            else:
                kind = str(unread.get("kind") or "")
                url = str(unread.get("url") or "")
                host = str(unread.get("host") or "")
                if kind not in UNREAD_KINDS:
                    unread_violations.append("{} verificationUnread.kind {!r} is not one this pipeline produces".format(label(node), kind))
                if not url.startswith("https://") and not url.startswith("http://"):
                    unread_violations.append("{} verificationUnread names no URL".format(label(node)))
                elif not urlparse(url).netloc.lower().endswith((".gov", ".mil")):
                    unread_violations.append("{} verificationUnread cites a non-official host {!r}".format(label(node), urlparse(url).netloc))
                if url and host != urlparse(url).netloc.lower():
                    unread_violations.append("{} verificationUnread.host {!r} is not the URL's host".format(label(node), host))
                if not _past_iso(unread.get("checkedAt")):
                    unread_violations.append("{} verificationUnread.checkedAt {!r} is not a past ISO date".format(label(node), unread.get("checkedAt")))
                if str(node.get("verificationMethod") or "").startswith("name_labelled_on_"):
                    unread_violations.append("{} says its page went unread beside a page method {!r}".format(label(node), node.get("verificationMethod")))
                # not_found means the unit's OWN page was read, which "went
                # unread" contradicts. not_in_official_list is a different
                # document -- a complete list that was read -- and a page that
                # could not be read beside it is two true facts, not one lie.
                if str(node.get("verificationFailure") or "") == "not_found":
                    unread_violations.append("{} says its page went unread beside a failed check on that same page".format(label(node)))
        # A confirmation made by setting the committee type words aside says
        # so, quotes the page, and is granted by the node's kind: the rule on
        # anything but a committee, or without the label, or with a label
        # whose core is not the name's, is refused.
        rule = node.get("verificationMatchRule")
        if rule is not None:
            matched_text = node.get("verificationMatchedText")
            if str(rule) == MATCH_RULE_ALIAS:
                # Checked in full by `alias_match_violations` below, against
                # the mirrored table. Here only the two things that tie it to
                # this node's own claim: the label is quoted, and there is an
                # alias block behind the rule.
                if not matched_text:
                    unknown_method.append("{} claims an alias match without quoting the label".format(label(node)))
                if not isinstance(node.get("verificationAliasMatch"), dict):
                    unknown_method.append("{} claims an alias match with no alias block".format(label(node)))
            elif str(rule) != MATCH_RULE_COMMITTEE:
                unknown_method.append("{} verificationMatchRule {!r}".format(label(node), rule))
            elif not is_committee(node):
                unknown_method.append("{} folds committee scaffolding but is typed {!r}".format(label(node), node.get("type")))
            elif not str(node.get("verificationMethod") or "").startswith("name_labelled_on_"):
                unknown_method.append("{} folds committee scaffolding under a method that read no page".format(label(node)))
            elif not matched_text or not folded_label_names(node, matched_text):
                unknown_method.append("{} folded label {!r} does not name it".format(label(node), matched_text))
        elif node.get("verificationMatchedText") is not None and not is_post(node):
            unknown_method.append("{} quotes a folded label without the rule".format(label(node)))
        # A post confirmed on its organisation's page. Four things are
        # required, and each of them failed at least once in development or
        # would have published something false:
        #   - the node is actually a post. The method's whole justification is
        #     that the page belongs to the post's organisation rather than to
        #     the post; on an organisation it would be a plain parent-page
        #     claim wearing a stronger name.
        #   - the label is quoted. "General Counsel" sits at 84 organisations
        #     and "Inspector General" at 72, so without the text a reader
        #     cannot tell this node's confirmation from another's.
        #   - the label still names the node. Same guard the committee fold
        #     gets: a rename must not inherit a badge earned by another name.
        #   - the match came from the page's body. A job title in site-wide
        #     chrome is the one match this design refuses, and a record that
        #     arrived saying `navigation` would be publishing exactly that.
        if str(node.get("verificationMethod") or "") == POST_PAGE_METHOD:
            matched_text = node.get("verificationMatchedText")
            if not is_post(node):
                unknown_method.append(
                    "{} claims a post's page method but is typed {!r}".format(label(node), node.get("type")))
            elif not matched_text:
                unknown_method.append("{} claims a post's page method without quoting the label".format(label(node)))
            elif not label_names(node, matched_text):
                unknown_method.append("{} post label {!r} does not name it".format(label(node), matched_text))
            elif str(node.get("verificationMatchedIn") or "") != "content":
                unknown_method.append(
                    "{} confirms a post from {!r}, not the page's content".format(
                        label(node), node.get("verificationMatchedIn")))
        if is_post(node) and str(node.get("placementMethod") or "") in PAGE_PLACEMENT_METHODS:
            # One fetch, one claim. The page that names a post is its
            # organisation's, and that read is already published as the
            # post's existence; recording it again as evidence for the edge
            # would present a single observation as two corroborating
            # findings. A placement from a different source is not affected —
            # OPM's PLUM archive filing a post under an organisation is a
            # second document, and 126 positions carry exactly that.
            unknown_method.append(
                "{} is a post whose placement rests on the same page read as its existence".format(label(node)))
        # A negative must be as auditable as a positive: it names the page or
        # the list it was checked against, and when. The panel prints that URL.
        failure_kind = str(node.get("verificationFailure") or "")
        if failure_kind:
            src = node.get("verificationFailureSource") if isinstance(node.get("verificationFailureSource"), dict) else {}
            src_url = str(src.get("url") or "")
            src_host = host_of(src_url)
            src_date = str(src.get("checkedAt") or "")
            if failure_kind == "not_in_official_list" and not src_url.startswith(COMMITTEE_LIST_URLS):
                unknown_method.append("{} claims not_in_official_list without the list's URL".format(label(node)))
            elif failure_kind == "not_found" and not src_host.endswith((".gov", ".mil")):
                unknown_method.append("{} claims its own page did not name it, without naming the page".format(label(node)))
            if not re.match(r"^\d{4}-\d{2}-\d{2}", src_date) or src_date[:10] > today:
                unknown_method.append("{} claims a failed check without a past date ({!r})".format(label(node), src_date))
        # An official headcount is a sourced number beside an uncited one; it
        # needs the file, the period and a past date, or it is just another
        # uncited number with a better name. The coverage sentence is
        # required too: the population is what makes it comparable at all.
        official_headcount = node.get("employeesOfficial")
        if official_headcount is not None:
            src = node.get("employeesOfficialSource") if isinstance(node.get("employeesOfficialSource"), dict) else {}
            src_url = str(src.get("url") or "")
            src_host = host_of(src_url)
            src_date = str(src.get("checkedAt") or "")
            if not isinstance(official_headcount, int) or official_headcount < 0:
                unknown_method.append("{} employeesOfficial {!r}".format(label(node), official_headcount))
            if not src_host.endswith((".gov", ".mil")) or not src.get("period") or not src.get("coverage"):
                unknown_method.append("{} claims an official headcount without a .gov file, a period and its coverage".format(label(node)))
            if not re.match(r"^\d{4}-\d{2}-\d{2}", src_date) or src_date[:10] > today:
                unknown_method.append("{} claims an official headcount without a past date ({!r})".format(label(node), src_date))
        # A position listing is a record of the archive's period, never of now.
        listing = node.get("positionListing")
        if listing is not None:
            if not isinstance(listing, dict):
                unknown_method.append("{} positionListing {!r}".format(label(node), listing))
            else:
                l_url = str(listing.get("url") or "")
                l_host = host_of(l_url)
                l_date = str(listing.get("checkedAt") or "")
                if not l_host.endswith((".gov", ".mil")) or not listing.get("edition"):
                    unknown_method.append("{} claims a position listing without a .gov file and the edition it came from".format(label(node)))
                if not re.match(r"^\d{4}-\d{2}-\d{2}", l_date) or l_date[:10] > today:
                    unknown_method.append("{} claims a position listing without a past date ({!r})".format(label(node), l_date))
                # The archive's LevelGradePay column is a rank for some rows
                # and a rate of basic pay for others. Once split, neither may
                # hold the other's kind of value: a rank that is a dollar
                # figure was the wrong claim about the right number, and a
                # rate that is not a positive number is not a rate at all.
                pay_level = listing.get("payLevel")
                if pay_level is not None and (not isinstance(pay_level, str) or "$" in pay_level):
                    unknown_method.append("{} publishes {!r} as a pay level".format(label(node), pay_level))
                reported_pay = listing.get("reportedPay")
                if reported_pay is not None:
                    if isinstance(reported_pay, bool) or not isinstance(reported_pay, (int, float)) or reported_pay <= 0:
                        unknown_method.append("{} publishes {!r} as a reported rate of pay".format(label(node), reported_pay))
                    elif "$" not in str(listing.get("reportedPayText") or ""):
                        unknown_method.append("{} reports pay without the text the archive prints".format(label(node)))
        # OPM's CURRENT PLUM export: a second listing beside the archive's,
        # re-read from the committed file by the block's own keys, and the
        # rate that export prints for the one row under the title.
        current_listing = node.get("positionCurrentListing")
        if current_listing is not None:
            _parent_id = tree_parents.get(str(node.get("id") or ""))
            _above = []
            _cursor = tree_parents.get(_parent_id or "")
            while _cursor:
                _above.append((_cursor, name_by_id.get(_cursor), alias_keys_for(_cursor, by_id)))
                _cursor = tree_parents.get(_cursor)
            bad_current_listing.extend(current_listing_violations(
                node, current_listing, today, label, name_by_id.get(_parent_id),
                alias_keys_for(_parent_id, by_id), ancestors_above=_above,
                posts_answering_beneath=lambda agency_id, key: plum_posts_answering_beneath(
                    agency_id, key, pairs, tree_parents, name_by_id)))
        current_pay = node.get("positionCurrentPay")
        if current_pay is not None:
            bad_current_pay.extend(current_pay_violations(node, current_pay, current_listing, today, label))
        if str(node.get("placementMethod") or "") == PLUM_CURRENT_PLACEMENT_METHOD and not isinstance(current_listing, dict):
            bad_current_listing.append("{} claims a placement from the current PLUM export with no listing from it".format(label(node)))
        # Which listing a salary-table join hangs off: the one its own claim
        # names (positions.LISTING_FIELD_BY_SOURCE, mirrored here), so a rate
        # looked up for the current export's level is checked against the
        # current listing and never the archive's. A rate stated by the OTHER
        # listing is refused too: two figures for one post.
        listings_by_source = {"opm_plum_archive": listing, PLUM_CURRENT_SOURCE: current_listing}
        # A USAJOBS vacancy listing (usajobs.py, since 2026-10-07): the third
        # document a range may hang off, never a rate, and never a PLUM
        # listing -- so it is outside _other_listing_states_a_rate's reach
        # and it states no rate in any case.
        vacancy_listing = node.get("positionVacancyListing")
        if vacancy_listing is not None:
            _v_parent_id = tree_parents.get(str(node.get("id") or ""))
            _v_grand_id = tree_parents.get(str(_v_parent_id or ""))
            bad_vacancy_listing.extend(vacancy_listing_violations(
                node, vacancy_listing, today, label, by_id.get(_v_parent_id), by_id.get(_v_grand_id)))
        listings_by_source[USAJOBS_SOURCE] = vacancy_listing

        def _other_listing_states_a_rate(chosen):
            return any(
                isinstance(l, dict) and isinstance(l.get("reportedPay"), (int, float))
                for source, l in listings_by_source.items() if source != chosen
            )

        # A rate looked up from the salary table for the level the archive
        # reports. Two documents, neither of which says what this post pays: the
        # checks below are what keep the join from being read as one source.
        pay = node.get("positionPayRate")
        if pay is not None:
            level_source = pay.get("levelSource") if isinstance(pay, dict) and isinstance(pay.get("levelSource"), dict) else {}
            chosen = str(level_source.get("source") or "opm_plum_archive")
            bad_table_pay.extend(table_pay_violations(node, pay, listings_by_source.get(chosen), today, label))
            if _other_listing_states_a_rate(chosen):
                bad_table_pay.append("{} carries a table rate beside a rate a PLUM listing states; two rates for one post".format(label(node)))
        # A base-pay RANGE for the pay plan or grade the archive reports:
        # the same two-document join, a different shape of claim (two bounds
        # and no figure for the post), its own field and its own mirror.
        grade_pay = node.get("positionGradePay")
        if grade_pay is not None:
            listing_source = grade_pay.get("listingSource") if isinstance(grade_pay, dict) and isinstance(grade_pay.get("listingSource"), dict) else {}
            chosen = str(listing_source.get("source") or "opm_plum_archive")
            bad_grade_pay.extend(grade_pay_violations(node, grade_pay, listings_by_source.get(chosen), today, label))
            if chosen == USAJOBS_SOURCE:
                bad_grade_pay.extend(vacancy_grade_pay_violations(node, grade_pay, vacancy_listing, label))
            if _other_listing_states_a_rate(chosen):
                bad_grade_pay.append("{} carries a table range beside a rate a PLUM listing states; two figures for one post".format(label(node)))
        # A single-source statutory rate — judicial or congressional — beside
        # the two-source join above; a different field, a different set of
        # rules, checked against its own mirror.
        statutory_pay = node.get("positionStatutoryPay")
        if statutory_pay is not None:
            bad_statutory_pay.extend(statutory_pay_violations(
                node, statutory_pay, today, label,
                tree_parents=tree_parents, type_by_id=type_by_id, name_by_id=name_by_id))
        # A pay-schedule TIER band: the VA's Title 38 ranges, which name a
        # title and state bounds rather than a rate. Its parent is read off
        # the tree the gate is walking, never off `parentId`, because both of
        # its match rules are scope rules about that parent.
        tier_pay = node.get("positionTierPay")
        if tier_pay is not None:
            _tier_parent = tree_parents.get(str(node.get("id") or ""))
            bad_tier_pay.extend(tier_pay_violations(
                node, tier_pay, today, label, name_by_id.get(_tier_parent), parent_id=_tier_parent))
        # The one figure in this project no document states: a parity
        # provision names the tier, the compensation table prices it. Checked
        # against the section's own current sentence, mirrored by node id,
        # and required to publish its document count and what that count is
        # worth on this project's own scale.
        derived_pay = node.get("positionDerivedPay")
        if derived_pay is not None:
            bad_derived_pay.extend(derived_pay_violations(node, derived_pay, today, label))
        # A rate set by REFERENCE to an Executive Schedule level: the GAO's
        # officers by node id, and an establishment's Inspector General by
        # 5 U.S.C. 401's own list, scoped to the parent the tree gives it.
        tier_reference_pay = node.get("positionTierReferencePay")
        if tier_reference_pay is not None:
            _reference_parent = tree_parents.get(str(node.get("id") or ""))
            bad_tier_reference_pay.extend(tier_reference_pay_violations(
                node, tier_reference_pay, today, label, name_by_id.get(_reference_parent), node_by_id=by_id))
        # Military basic pay: Schedule 8's monthly rate for the grade a statute
        # fixes (reviewed rows by node id) or for the post its footnote names,
        # times twelve, re-parsed from the committed note by this file's own
        # reader and recomputed here.
        military_pay = node.get("positionMilitaryPay")
        if military_pay is not None:
            _military_parent = tree_parents.get(str(node.get("id") or ""))
            bad_military_pay.extend(military_pay_violations(
                node, military_pay, today, label, name_by_id.get(_military_parent)))
        # And, on every pay field alike, how many documents the figure rests
        # on: recomputed from the URLs the block itself carries, so a count
        # is a fact about the block rather than a number somebody wrote down.
        for _pay_field in PAY_DOCUMENT_URL_KEYS:
            _pay_block = node.get(_pay_field)
            if isinstance(_pay_block, dict):
                bad_pay_documents.extend(pay_document_violations(node, _pay_field, _pay_block, label))
        # The same Executive Schedule rate from the other direction: current
        # law names the level, OPM's table prices it. Its own field and its
        # own mirror, keyed by node id.
        schedule_pay = node.get("positionSchedulePay")
        if schedule_pay is not None:
            bad_schedule_pay.extend(schedule_pay_violations(
                node, schedule_pay, today, label,
                tree_parent=tree_parents.get(str(node.get("id") or "")), tree_parents=tree_parents))
        # A roster row — what one listed person is paid — beside both of the
        # above; again its own field, its own mirror, its own rules.
        reported_pay = node.get("positionReportedPay")
        if reported_pay is not None:
            bad_reported_pay.extend(reported_pay_violations(node, reported_pay, today, label))
        # File A gross outlays, in a block of their own beside the cost.
        usaspending = node.get("usaspendingOutlays")
        if usaspending is not None:
            bad_usaspending.extend(usaspending_violations(node, usaspending, today, label))
        spending_by_kind = node.get("spendingByKind")
        if spending_by_kind is not None:
            bad_spending_by_kind.extend(spending_by_kind_violations(node, spending_by_kind, label))
        # The same, for a page read that did not name the node and stands
        # beside a directory listing that did.
        read_not_named = node.get("pageReadNotNamed")
        if read_not_named is not None:
            if not isinstance(read_not_named, dict):
                unknown_method.append("{} pageReadNotNamed {!r}".format(label(node), read_not_named))
            else:
                rn_url = str(read_not_named.get("url") or "")
                rn_host = host_of(rn_url)
                rn_date = str(read_not_named.get("checkedAt") or "")
                if not rn_host.endswith((".gov", ".mil")) or not re.match(r"^\d{4}-\d{2}-\d{2}", rn_date) or rn_date[:10] > today:
                    unknown_method.append("{} records a page read that did not name it, without a .gov URL and a past date".format(label(node)))
        if "official_site" in (node.get("sourceTypes") or []) and not official:
            unofficial_official.append("{} claims an official source with no .gov/.mil URL".format(label(node)))
        method = node.get("verificationMethod")
        if method and str(method) not in KNOWN_METHODS:
            unknown_method.append("{} verificationMethod {!r}".format(label(node), method))
        region = node.get("verificationMatchedIn")
        if region is not None and str(region) not in ("navigation", "content"):
            unknown_method.append("{} verificationMatchedIn {!r}".format(label(node), region))
    # Placement: evidence for the parent -> child edge. A True claim must carry
    # an official URL and a date, and must name the parent the published tree
    # actually gives the node — evidence for a different edge is not evidence.
    placement_unbacked, placement_wrong_parent = [], []
    parent_of = {}
    by_id = {}
    stack_p = [(graph, None)]
    while stack_p:
        n, p = stack_p.pop()
        parent_of[str(n.get("id") or "")] = p
        by_id[str(n.get("id") or "")] = n
        for c in n.get("children", []) or []:
            if isinstance(c, dict):
                stack_p.append((c, str(n.get("id") or "")))
    for node in nodes:
        if node.get("placementVerified") is False:
            # "Read and not listed" is a statement about one parent's page on
            # one date; it must name the parent the tree has and a real date.
            stamp = str(node.get("placementVerifiedAt") or "")
            if not re.match(r"^\d{4}-\d{2}-\d{2}", stamp) or stamp[:10] > today:
                placement_unbacked.append("{} placementVerified false at {!r}".format(label(node), stamp))
            claimed = str(node.get("placementParentId") or "")
            actual = parent_of.get(str(node.get("id") or ""))
            if not claimed or claimed != actual:
                placement_wrong_parent.append("{} not-listed claims parent {!r}, tree has {!r}".format(label(node), claimed, actual))
        if node.get("placementVerified") is not None and node.get("placementCheckable") is False:
            placement_unbacked.append("{} says its placement could not be checked beside a placement result".format(label(node)))
        if node.get("placementVerified") is not True:
            continue
        url = str(node.get("placementUrl") or "")
        host = host_of(url)
        stamp = str(node.get("placementVerifiedAt") or "")
        if not host.endswith((".gov", ".mil")) or not re.match(r"^\d{4}-\d{2}-\d{2}", stamp) or stamp[:10] > today:
            placement_unbacked.append("{} placementUrl {!r} at {!r}".format(label(node), url, stamp))
        if str(node.get("placementMethod") or "") not in (
            "name_labelled_on_parent_official_page",
            "listed_under_parent_in_federal_register_agency_directory",
            GOVMAN_ORG_PLACEMENT_METHOD,
            "listed_under_committee_in_senate_committee_list",
            "listed_under_committee_in_house_clerk_committee_list",
            "listed_under_organization_in_opm_plum_archive",
            PLUM_CURRENT_PLACEMENT_METHOD,
        ):
            placement_unbacked.append("{} placementMethod {!r}".format(label(node), node.get("placementMethod")))
        matched = canonical_key(node.get("placementMatchedText"))
        name_key = canonical_key(node.get("name"))
        if str(node.get("placementMethod") or "") in ("listed_under_committee_in_senate_committee_list", "listed_under_committee_in_house_clerk_committee_list"):
            matched = list_subcommittee_key(matched)
            name_key = list_subcommittee_key(name_key)
        if str(node.get("placementMethod") or "") in ("listed_under_organization_in_opm_plum_archive", PLUM_CURRENT_PLACEMENT_METHOD):
            # A curated position name legitimately carries the parent's own
            # name or acronym ("Director, AHRQ" under AHRQ), and may offer
            # alternatives ("Director / Administrator / Chair"). The plain
            # substring test would refuse 25 of the 91 real matches, so the
            # gate mirrors the module's rule; a test pins the two together.
            # ANY alternative the text carries counts ("Deputy Director / Vice
            # Chair" is named by "DEPUTY DIRECTOR"), and the current export's
            # HTML entities are resolved first ("&amp;" is the file's "&").
            import html as _html

            matched = canonical_key(_html.unescape(str(node.get("placementMatchedText") or "")))
            keys = position_title_keys(node.get("name"), parent_name_of(node, parent_of, by_id))
            name_key = next((k for k in sorted(keys, key=len) if k in matched), min(keys, key=len, default=name_key))
        placement_rule = node.get("placementMatchRule")
        if placement_rule is not None:
            if str(placement_rule) != MATCH_RULE_COMMITTEE:
                placement_unbacked.append("{} placementMatchRule {!r}".format(label(node), placement_rule))
            elif not is_committee(node):
                placement_unbacked.append("{} folds committee scaffolding for placement but is typed {!r}".format(label(node), node.get("type")))
            elif str(node.get("placementMethod") or "") != "name_labelled_on_parent_official_page":
                placement_unbacked.append("{} folds committee scaffolding under a placement method that read no page".format(label(node)))
        if matched and name_key and name_key not in matched and name_key not in directory_name_keys(node.get("placementMatchedText")):
            # The fold is allowed only where the node says it used it, and only
            # for a committee: a mismatch anywhere else is still a mismatch.
            if not (placement_rule == MATCH_RULE_COMMITTEE and folded_label_names(node, node.get("placementMatchedText"))):
                placement_unbacked.append("{} placement text {!r} does not name it".format(label(node), node.get("placementMatchedText")))
        if node.get("placementMatchedIn") is not None and str(node.get("placementMatchedIn")) not in ("navigation", "content"):
            placement_unbacked.append("{} placementMatchedIn {!r}".format(label(node), node.get("placementMatchedIn")))
        claimed = str(node.get("placementParentId") or "")
        actual = parent_of.get(str(node.get("id") or ""))
        if not claimed or claimed != actual:
            placement_wrong_parent.append("{} claims parent {!r}, tree has {!r}".format(label(node), claimed, actual))
    gate.check("every placement claim has an official URL and a date", placement_unbacked)
    gate.check("every placement claim names the parent the tree actually has", placement_wrong_parent)
    gate.check(
        "the pages a not-listed placement read are exactly the committed record's own that the exporter publishes and the parent still files, and never beside a listing",
        placement_urls_read_violations(nodes, tree_parents, label),
    )
    gate.check(
        "the file of pages on record, which the placement checks compare against, is readable",
        placement_sites_file_violations(),
    )
    gate.check(
        "placementCheckable is false exactly where the parent has no page on record and the node carries no placement claim",
        placement_checkable_violations(nodes, tree_parents, label),
    )
    gate.check(
        "a placement that rests on a parent's page cites a page still on record under that parent",
        placement_page_on_record_violations(nodes, tree_parents, label),
    )

    gate.check("no node claims a failed check beside a source", failure_beside_source)
    gate.check("an unread page says which host, why, and when, and never beside a page method", unread_violations)
    gate.check("a recorded reason no document can be read is the name floor or the ledger's latest record, and sits beside no method", no_document_violations(nodes, label))
    gate.check("an official source type has a .gov/.mil URL behind it", unofficial_official)
    gate.check("every verification method is one this pipeline can produce", unknown_method)
    gate.check("a salary-table rate names a level the archive still reports and the rate that table prints", bad_table_pay)
    gate.check("a base-pay range names the pay plan and grade the archive still reports and the bounds that table prints", bad_grade_pay)
    gate.check("a statutory pay rate is the mirrored source's own figure for the tier or role it names", bad_statutory_pay)
    gate.check("a pay-schedule tier band is the schedule's own bounds for the title it names, and is never a rate", bad_tier_pay)
    gate.check(
        "a derived rate names both documents, neither of which states it, and prices the tier its own statute does",
        bad_derived_pay,
    )
    gate.check(
        "a rate set by reference to an Executive Schedule level is the table's rate for the level its statute names, "
        "an Inspector General's only under an establishment 5 U.S.C. 401 lists, with its arithmetic in the open",
        bad_tier_reference_pay,
    )
    gate.check(
        "a military basic-pay figure is Schedule 8's own monthly rate for the grade a statute fixes, or for the post "
        "its footnote names, times twelve, with the arithmetic in the open and no document stating the annual figure",
        bad_military_pay,
    )
    gate.check(
        "every pay figure says how many documents it rests on, counted from the URLs it carries",
        bad_pay_documents,
    )
    # A counted class prices at most N members across the WHOLE graph: the
    # Code says how many such offices exist, and a graph carrying more nodes
    # priced as members than the Code counts is wrong about at least one.
    _counted_members = Counter()
    for _n in nodes:
        _sp = _n.get("positionSchedulePay")
        if isinstance(_sp, dict) and isinstance(_sp.get("countedClass"), dict):
            _counted_members[str(_sp["countedClass"].get("codeTitle") or "")] += 1
    for _title, _members in sorted(_counted_members.items()):
        _found = re.search(r"\((\d+)\)", _title)
        if _found and _members > int(_found.group(1)):
            bad_schedule_pay.append("counted class {!r}: {} nodes are priced as members; the Code counts {}".format(
                _title, _members, _found.group(1)))
    gate.check("an Executive Schedule rate names the post the U.S. Code names, at the level the Code sets", bad_schedule_pay)
    gate.check("a reported pay rate is the roster's own figure for the title it names, and never zero", bad_reported_pay)
    gate.check("a File A gross outlay is the fixture's own figure for the key it names, dated, and never the cost", bad_usaspending)
    gate.check("an object-class breakdown is the committed FY2025 fixtures' own figures for the agency the crosswalk reaches, staff pay their 11.x and 12.x rows, never the cost", bad_spending_by_kind)
    gate.check("a current PLUM listing is a Filled or Vacant row of the committed export, filed under the node's own parent, naming it", bad_current_listing)
    gate.check("a current PLUM rate is the row's own printed figure for the listing beneath it, a proxy, never zero and never a cost", bad_current_pay)
    gate.check(
        "a USAJOBS vacancy listing is a reviewed title family's, on a member of it, resting on at least two committed "
        "announcements that all print one pay plan and grade, verifying nothing, with no salary and no contact",
        bad_vacancy_listing,
    )

    # Who pays a post, where committed documents say it is not the federal
    # government (employment_status.py). The parent is read off the tree this
    # gate walks, never off `parentId`.
    bad_employer = []
    employer_count = 0
    employer_documents = employer_reading()
    for node in nodes:
        if EMPLOYER_FIELD not in node:
            continue
        employer_count += 1
        _e_parent_id = tree_parents.get(str(node.get("id") or ""))
        bad_employer.extend(employer_violations(
            node, node.get(EMPLOYER_FIELD), today, label, _e_parent_id, by_id.get(_e_parent_id), employer_documents))
    gate.check(
        "a 'not federally paid' block sits on a post directly under one of DOE's sixteen contractor-operated "
        "laboratories (never NETL's), rests on the three committed documents as quoted, and carries no pay, no "
        "cost and no source",
        bad_employer,
        " ({} posts)".format(employer_count),
    )

    # A published disagreement is a claim like any other: it must name both
    # figures, sit on the estimate it actually affected, and be a real
    # disagreement. An empty or self-agreeing dispute block would read as a
    # caveat where there is none.
    bad_dispute = []
    for node in nodes:
        dispute = node.get("cost_weight_dispute")
        if dispute is None:
            continue
        if not isinstance(dispute, dict):
            bad_dispute.append("{} cost_weight_dispute is a {}".format(label(node), type(dispute).__name__))
            continue
        curated = dispute.get("curatedEmployeesParsed")
        official = dispute.get("officialEmployees")
        if not isinstance(curated, (int, float)) or isinstance(curated, bool) or curated <= 0:
            bad_dispute.append("{} dispute has no curated figure".format(label(node)))
            continue
        if not isinstance(official, (int, float)) or isinstance(official, bool) or official <= 0:
            bad_dispute.append("{} dispute has no official figure".format(label(node)))
            continue
        if official != node.get("employeesOfficial"):
            bad_dispute.append("{} dispute cites {!r}, the node carries {!r}".format(
                label(node), official, node.get("employeesOfficial")))
        if abs(curated - official) / official <= 0.10:
            bad_dispute.append("{} dispute between {} and {} is within 10%".format(label(node), curated, official))
        if str(node.get("cost_status") or "") != "allocated" or str(node.get("cost_basis") or "") != "employee_weight":
            bad_dispute.append("{} dispute on a {!r} cost with basis {!r}".format(
                label(node), node.get("cost_status"), node.get("cost_basis")))
        if not str(dispute.get("url") or "").startswith("https://"):
            bad_dispute.append("{} dispute has no source URL".format(label(node)))
        official_source = node.get("employeesOfficialSource") if isinstance(node.get("employeesOfficialSource"), dict) else {}
        for field in ("source", "period", "url"):
            if dispute.get(field) != official_source.get(field):
                bad_dispute.append("{} dispute cites a {} ({!r}) other than the headcount beside it ({!r})".format(
                    label(node), field, dispute.get(field), official_source.get(field)))
        if not str(node.get("employees") or "").strip():
            bad_dispute.append("{} dispute cites a curated headcount the node does not carry".format(label(node)))
    gate.check("every published weight dispute names both figures and is one", bad_dispute)

    # A measured cost belongs to an organisation. An outside review of an
    # older checkout of this project reported $463.2M of the Comptroller of
    # the Currency's outlays published on a node typed Position; that is not
    # true on this graph — apply_treasury_outlay_rows has excluded position,
    # committee, role and caucus types from name matching, and none of the
    # measured nodes is one — but nothing here forbade it, so a re-fed payload
    # or a future change could reintroduce exactly that. A Treasury line names
    # an organisation's outlays; publishing one as a post's cost would be a
    # measured figure about the wrong kind of thing.
    non_org_measured = []
    for node in nodes:
        if str(node.get("cost_status") or "") not in ("official", "scaled_official"):
            continue
        type_text = str(node.get("type") or "").casefold()
        if any(word in type_text for word in ("position", "role", "committee", "caucus", "office holder")):
            non_org_measured.append("{} is a {!r} carrying a measured cost".format(label(node), node.get("type")))
    gate.check("a measured cost sits only on an organisation", non_org_measured)

    # A unit the statement prints lines beneath and totals nowhere. Table 5
    # prints some sub-agencies as a header with lines under it and no Total--
    # line of its own ("Veterans Health Administration:" over five lines,
    # $100.4B), and the exporter prices such a unit by the sum of those lines
    # -- the statement's own arithmetic, stamped `treasury_header_sum` with
    # the lines by printed name and amount and a sentence saying exactly that.
    # Every such block is re-derived here from the committed statement it
    # cites, by a second stdlib reading of the API's own rows: the header must
    # be a header (null amount) the statement prints, must reduce to the node's
    # name, must have no Total-- child (then the total is the figure and the
    # ordinary rule reads it), must sit outside every receipts-type subtree (an
    # agency's name there labels a receipt of that agency), must be the only
    # matchable row carrying its name, and the components and their sum must be
    # exactly the statement's. A post never carries one, and the sentence is
    # mirrored word for word so the panel cannot call it a line the Treasury
    # prints. A statement nobody committed cannot be re-derived from, so a
    # block dated to one is refused rather than trusted.
    header_sum_violations = []
    committed_statements = None
    for node in nodes:
        stamped = node.get("treasury_header_sum")
        components = node.get("treasury_component_rows")
        is_receipts_line = str(node.get("synthetic") or "") == "treasury_receipts"
        if not stamped:
            if isinstance(components, list) and components and not is_receipts_line:
                header_sum_violations.append("{} lists component lines without the header-sum stamp".format(label(node)))
            if node.get("treasury_header_sum_note") is not None:
                header_sum_violations.append("{} carries a header-sum sentence without the stamp".format(label(node)))
            continue
        if stamped is not True:
            header_sum_violations.append("{} carries treasury_header_sum {!r}, not True".format(label(node), stamped))
            continue
        if is_post(node):
            header_sum_violations.append("{} is a post priced by a Treasury header sum".format(label(node)))
            continue
        if node.get("synthetic"):
            header_sum_violations.append("{} is a synthetic line carrying a header sum".format(label(node)))
            continue
        if not isinstance(components, list) or not components or not all(isinstance(c, dict) for c in components):
            header_sum_violations.append("{} carries a header sum with no component lines".format(label(node)))
            continue
        expected_note = treasury_header_sum_note(len(components))
        if str(node.get("treasury_header_sum_note") or "") != expected_note:
            header_sum_violations.append("{} lacks the header-sum sentence for {} lines".format(label(node), len(components)))
        try:
            rollup = float(node.get("rollup_total_amount"))
        except (TypeError, ValueError):
            header_sum_violations.append("{} carries a header sum with no Treasury line amount".format(label(node)))
            continue
        if rollup == 0:
            header_sum_violations.append("{} publishes a header sum of zero".format(label(node)))
        block_sum = 0.0
        block_parts = []
        for component in components:
            try:
                part = float(component.get("amount"))
            except (TypeError, ValueError):
                header_sum_violations.append("{} lists a component line with no amount".format(label(node)))
                part = 0.0
            block_sum += part
            block_parts.append((str(component.get("name") or ""), round(part, 2)))
        if abs(block_sum - rollup) > 0.005:
            header_sum_violations.append(
                "{} publishes {:,.2f} but its listed lines sum to {:,.2f}".format(label(node), rollup, block_sum))
        if committed_statements is None:
            committed_statements = load_committed_treasury_statements()
        as_of = str(node.get("budget_as_of") or "")
        statement = committed_statements.get(as_of)
        if statement is None:
            header_sum_violations.append(
                "{} cites a statement dated {!r} that is not committed under tests/fixtures/mts_table5_*.json, "
                "so its header sum cannot be re-derived".format(label(node), as_of))
            continue
        _path, reading = statement
        header = reading.rows.get(str(node.get("treasury_classification_id") or "").strip())
        if header is None:
            header_sum_violations.append(
                "{} names classification id {!r}, which the {} statement does not print".format(
                    label(node), node.get("treasury_classification_id"), as_of))
            continue
        header_key = canonical_key(reading.label(header))
        if header_key != canonical_key(node.get("name")) and TREASURY_HEADER_SUM_ALIASES.get(str(node.get("id") or "")) != header_key:
            header_sum_violations.append(
                "{} carries a header sum for {!r}, a name the node does not reduce to".format(
                    label(node), reading.printed(header)))
        if str(node.get("treasury_row_name") or "") != reading.printed(header):
            header_sum_violations.append(
                "{} quotes {!r} where the statement prints {!r}".format(
                    label(node), node.get("treasury_row_name"), reading.printed(header)))
        if not reading.is_header(header):
            header_sum_violations.append(
                "{} carries a header sum for {!r}, which is a printed line, not a header".format(
                    label(node), reading.printed(header)))
            continue
        if reading.has_total_child(header):
            header_sum_violations.append(
                "{} carries a header sum for {!r}, which has a Total-- line of its own".format(
                    label(node), reading.printed(header)))
        if reading.inside_receipts_subtree(header):
            header_sum_violations.append(
                "{} carries a header sum for {!r}, a header inside a receipts-type subtree".format(
                    label(node), reading.printed(header)))
        derived = reading.components(header)
        if not derived:
            header_sum_violations.append(
                "{} carries a header sum for {!r}, which has no line beneath it".format(label(node), reading.printed(header)))
            continue
        if sorted(derived) != sorted(block_parts):
            header_sum_violations.append(
                "{} lists lines that are not the statement's lines beneath {!r}: listed {}, printed {}".format(
                    label(node), reading.printed(header),
                    [name for name, _ in block_parts], [name for name, _ in derived]))
        derived_sum = round(sum(amount for _, amount in derived), 2)
        if abs(derived_sum - rollup) > 0.005:
            header_sum_violations.append(
                "{} publishes {:,.2f} where the statement's lines beneath {!r} sum to {:,.2f}".format(
                    label(node), rollup, reading.printed(header), derived_sum))
        counts = reading.matchable_key_counts()
        carried = max(counts.get(key, 0) for key in reading.keys(header)) if reading.keys(header) else 0
        if carried != 1:
            header_sum_violations.append(
                "{} carries a header sum for {!r}, a name {} matchable rows of the statement carry".format(
                    label(node), reading.printed(header), carried))
    gate.check("a Treasury header sum is the statement's own lines beneath a header it totals nowhere", header_sum_violations)

    # A printed line that is also one of a header sum's components, applied to
    # a unit the header-sum node does not contain ("Community Oriented Policing
    # Services", printed beneath "Office of Justice Programs:", on the COPS
    # node beside OJP under the Department of Justice). The same dollars are in
    # two published figures, so the node is stamped with the id of the node
    # whose header sum holds them and a sentence saying so, and every parent
    # arithmetic check above leaves it out. Re-derived here from the committed
    # statement: the holder must be a header-sum node; the stamped node's line
    # must be one of the rows the statement prints beneath the holder's header,
    # at the amount the node publishes, and listed among the holder's
    # components; the holder must not contain the node (then the nested
    # arithmetic is already right and a stamp would hide nothing) nor the node
    # the holder; and the sentence must be the mirrored one naming the header,
    # the holder and the parent the tree gives the node. Conversely, a measured
    # node whose line is such a component and which the holder does not
    # contain must carry the stamp, or the money is counted twice unannounced.
    counted_violations = []
    parent_of = {str(n.get("id") or ""): p for n, p in pairs if p is not None}
    by_id = {str(n.get("id") or ""): n for n in nodes}

    def gate_ancestor_ids(node_id):
        out = set()
        current = parent_of.get(node_id)
        while current is not None:
            current_id = str(current.get("id") or "")
            if current_id in out:
                break
            out.add(current_id)
            current = parent_of.get(current_id)
        return out

    holder_components = {}
    for holder in nodes:
        if holder.get("treasury_header_sum") is not True:
            continue
        if committed_statements is None:
            committed_statements = load_committed_treasury_statements()
        statement = committed_statements.get(str(holder.get("budget_as_of") or ""))
        if statement is None:
            continue
        reading = statement[1]
        header = reading.rows.get(str(holder.get("treasury_classification_id") or "").strip())
        if header is None or not reading.is_header(header):
            continue
        holder_components[str(holder.get("id") or "")] = (reading, header, reading.component_rows(header))
    for node in nodes:
        holder_id = node.get("treasury_counted_in_header_sum")
        note = node.get("treasury_counted_in_header_sum_note")
        node_id = str(node.get("id") or "")
        if not holder_id:
            if note is not None:
                counted_violations.append("{} carries a counted-in-header-sum sentence without the stamp".format(label(node)))
            # The converse: an unstamped measured line that is a component of
            # a header sum the tree does not place it inside.
            line_id = str(node.get("treasury_classification_id") or "").strip()
            if line_id and node.get("rollup_total_amount") is not None and node.get("treasury_header_sum") is not True:
                for other_id, (reading, header, rows) in holder_components.items():
                    if other_id == node_id or other_id in gate_ancestor_ids(node_id) or node_id in gate_ancestor_ids(other_id):
                        continue
                    if any(str(r.get("classification_id") or "").strip() == line_id for r in rows):
                        counted_violations.append(
                            "{} publishes a line that is already inside {}'s header sum, without the stamp that keeps it "
                            "out of its parent's arithmetic".format(label(node), label(by_id.get(other_id) or {"id": other_id})))
            continue
        holder_id = str(holder_id)
        holder = by_id.get(holder_id)
        if holder is None or holder.get("treasury_header_sum") is not True:
            counted_violations.append("{} names {!r} as the header sum holding its line, which is not a header-sum node".format(
                label(node), holder_id))
            continue
        if node.get("treasury_header_sum") is True or node.get("synthetic") or is_post(node):
            counted_violations.append("{} carries the counted-in-header-sum stamp on a header sum, a synthetic line or a post".format(label(node)))
            continue
        if holder_id == node_id or holder_id in gate_ancestor_ids(node_id) or node_id in gate_ancestor_ids(holder_id):
            counted_violations.append("{} is inside {} (or contains it) in the tree, so its line needs no counted-in-header-sum stamp".format(
                label(node), label(holder)))
            continue
        if holder_id not in holder_components:
            counted_violations.append("{} names {}, whose header sum cannot be re-derived from a committed statement".format(
                label(node), label(holder)))
            continue
        reading, header, rows = holder_components[holder_id]
        line_id = str(node.get("treasury_classification_id") or "").strip()
        line = next((r for r in rows if str(r.get("classification_id") or "").strip() == line_id), None)
        if line is None:
            counted_violations.append("{} carries classification id {!r}, which is not a line the statement prints beneath {!r}".format(
                label(node), line_id, reading.printed(header)))
            continue
        try:
            rollup = float(node.get("rollup_total_amount"))
        except (TypeError, ValueError):
            counted_violations.append("{} carries the counted-in-header-sum stamp with no Treasury line amount".format(label(node)))
            continue
        printed_amount = reading.value(line)
        if abs(round(printed_amount, 2) - rollup) > 0.005:
            counted_violations.append("{} publishes {:,.2f} where the statement prints {:,.2f} for {!r}".format(
                label(node), rollup, printed_amount, reading.printed(line)))
        if str(node.get("treasury_row_name") or "") != reading.printed(line):
            counted_violations.append("{} quotes {!r} where the statement prints {!r}".format(
                label(node), node.get("treasury_row_name"), reading.printed(line)))
        listed = []
        for component in holder.get("treasury_component_rows") or []:
            if not isinstance(component, dict):
                continue
            try:
                listed.append((str(component.get("name") or ""), round(float(component.get("amount")), 2)))
            except (TypeError, ValueError):
                continue
        if (reading.label(line), round(printed_amount, 2)) not in listed:
            counted_violations.append("{}'s line {!r} is not among the lines {} lists".format(
                label(node), reading.printed(line), label(holder)))
        parent = parent_of.get(node_id)
        expected = treasury_counted_in_header_sum_note(
            reading.label(header), str(holder.get("name") or holder_id), str((parent or {}).get("name") or "its parent"))
        if str(note or "") != expected:
            counted_violations.append("{} lacks the sentence saying its line is already inside {}'s figure".format(
                label(node), label(holder)))
        if str(node.get("cost_status") or "") != "official":
            counted_violations.append("{} carries the counted-in-header-sum stamp on a {!r} cost".format(
                label(node), node.get("cost_status")))
    gate.check("a Treasury line already inside another node's header sum is stamped, sourced and kept out of its parent's arithmetic",
               counted_violations)

    # A unit the government has replaced. Nothing is deleted, so the site keeps
    # drawing it for anyone who asks — which makes the claim "this no longer
    # exists" a published claim like any other, and it needs a source that says
    # so in words the page really carries. It also must not be holding a share
    # of this year's money: the cascade takes a superseded node out of the
    # sibling weights entirely, and a share on one would mean that failed.
    superseded_violations = []
    node_ids = {str(n.get("id") or "") for n in nodes}
    for node in nodes:
        if str(node.get("lifecycle") or "") != "superseded":
            for field in ("supersededOn", "supersededBy", "supersededSource"):
                if node.get(field) is not None:
                    superseded_violations.append(
                        "{} carries {} without being marked superseded".format(label(node), field))
            continue
        source = node.get("supersededSource") or {}
        url = str(source.get("url") or "")
        if not (url.startswith("https://") and (".gov" in url or ".mil" in url)):
            superseded_violations.append("{} cites {!r}, not an official page".format(label(node), url))
        if not str(source.get("quote") or "").strip():
            superseded_violations.append("{} quotes nothing from its source".format(label(node)))
        on = str(node.get("supersededOn") or "")
        if not (len(on) == 10 and on[:4].isdigit() and on <= today):
            superseded_violations.append("{} gives supersededOn {!r}, not a past ISO date".format(label(node), on))
        for replacement in node.get("supersededBy") or []:
            if str(replacement) not in node_ids:
                superseded_violations.append(
                    "{} says it was replaced by {}, which is not a node".format(label(node), replacement))
        if str(node.get("cost_status") or "") == "allocated":
            superseded_violations.append(
                "{} is superseded and still carries an apportioned share".format(label(node)))
    gate.check("a superseded unit says who replaced it and holds no share", superseded_violations)

    # Treasury's audited Statement of Net Cost, published beside the cost and
    # never as it. The figure is re-derived here from the committed fixture --
    # digest recomputed from the bytes, the row found by the agency name the
    # block quotes -- so a block cannot carry a number the statement does not
    # print. It is audited ACCRUAL cost for a fiscal year that has ended, and
    # the graph's measured figure is cash outlays for the year to date, so a
    # block whose amount equals the node's cost to the cent means the two have
    # been confused and is refused outright.
    net_cost_violations = []
    net_cost_rows = {}
    net_cost_digest = None
    net_cost_path = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "treasury" / "net_cost" / "statement_net_cost_2025-09-30.json"
    try:
        import hashlib as _hashlib
        raw = net_cost_path.read_bytes()
        net_cost_digest = _hashlib.sha256(raw).hexdigest()
        payload = json.loads(raw.decode("utf-8"))
        rows = [r for r in (payload.get("data") or []) if isinstance(r, dict)]
        latest = max((str(r.get("stmt_fiscal_year") or "") for r in rows), default="")
        for row in rows:
            if str(row.get("stmt_fiscal_year") or "") == latest and str(row.get("restmt_flag") or "").upper() == "N":
                net_cost_rows[canonical_key(str(row.get("agency_nm") or ""))] = row
    except (OSError, ValueError) as error:
        net_cost_violations.append("the Statement of Net Cost fixture could not be read: {}".format(error))

    for node in nodes:
        block = node.get("auditedNetCost")
        if not isinstance(block, dict):
            continue
        type_text = str(node.get("type") or "").casefold()
        if any(word in type_text for word in ("position", "role", "office holder")):
            net_cost_violations.append("{} is a post carrying an audited net cost".format(label(node)))
            continue
        quoted = str(block.get("agencyName") or "")
        if canonical_key(quoted) != canonical_key(str(node.get("name") or "")):
            net_cost_violations.append(
                "{} carries a block naming {!r}, which is not this node's name".format(label(node), quoted))
            continue
        if net_cost_digest and str(block.get("documentSha256") or "") != net_cost_digest:
            net_cost_violations.append(
                "{} cites a document digest the committed statement does not have".format(label(node)))
        row = net_cost_rows.get(canonical_key(quoted))
        if row is None:
            if net_cost_rows:
                net_cost_violations.append(
                    "{} quotes {!r}, which the statement does not report".format(label(node), quoted))
            continue
        try:
            printed = round(float(row.get("net_cost_bil_amt")) * 1000000000, 2)
        except (TypeError, ValueError):
            printed = None
        if printed is None or abs(float(block.get("netCostUsd") or 0) - printed) > 0.01:
            net_cost_violations.append(
                "{} publishes {} where the statement prints {}".format(
                    label(node), block.get("netCostUsd"), printed))
        if not str(block.get("fiscalYear") or "").strip() or not str(block.get("statementDate") or "").strip():
            net_cost_violations.append("{}'s audited figure does not say which year it covers".format(label(node)))
        if not str(block.get("unitsEvidenceKind") or "").strip():
            net_cost_violations.append("{}'s audited figure does not say how its unit is known".format(label(node)))
        amount = node.get("resolved_total_amount")
        if isinstance(amount, (int, float)) and abs(float(amount) - float(block.get("netCostUsd") or 0)) < 0.01:
            net_cost_violations.append(
                "{} publishes its audited net cost as its cost — different basis, different period".format(label(node)))
    gate.check("an audited net cost is the statement's own figure, and never the cost", net_cost_violations)

    # What a chamber paid out for a committee's account, re-derived from the
    # committed documents: the House's summary CSV and signed volume, the
    # Senate's Part II. Never on a subcommittee, a post or anything not typed
    # Committee, never beside a measured cost, never equal to the estimate.
    disbursement_violations = []
    disbursement_nodes = [n for n in nodes if isinstance(n.get("committeeDisbursements"), dict)]
    if disbursement_nodes:
        disbursement_documents = committee_disbursement_documents()
        for node in disbursement_nodes:
            disbursement_violations.extend(committee_disbursement_violations(
                node, node["committeeDisbursements"], disbursement_documents, label, tree_parents, by_id))
    for node in nodes:
        if "committeeDisbursements" in node and not isinstance(node.get("committeeDisbursements"), dict):
            disbursement_violations.append("{} carries a committeeDisbursements that is not a block".format(label(node)))
    payroll_violations = []
    payroll_nodes = [n for n in nodes if "payrollOfficial" in n]
    if payroll_nodes:
        payroll_rows, payroll_digest = fedscope_payroll_rows()
        payroll_names = fedscope_headcount_documents()["periods"]
        for node in payroll_nodes:
            payroll_violations.extend(fedscope_payroll_violations(node, node["payrollOfficial"], payroll_rows, payroll_digest, label, payroll_names))
    gate.check(
        "a FedScope payroll is the sum of the table's printed rows, beside a headcount, tied to the unit its rows name, and never the cost",
        payroll_violations,
        " — {} organisation(s)".format(len(payroll_nodes)) if not payroll_violations else "",
    )
    headcount_violations = []
    headcount_loaders = {FWD_HEADCOUNT_SOURCE: fwd_headcount_documents, FEDSCOPE_HEADCOUNT_SOURCE: fedscope_headcount_documents}
    headcount_nodes = [n for n in nodes if isinstance(n.get("employeesOfficialSource"), dict)]
    headcount_docs = {}
    for source in sorted({str(n["employeesOfficialSource"].get("source")) for n in headcount_nodes}):
        loader = headcount_loaders.get(source)
        if loader is None:
            headcount_violations.append("a headcount names an unknown source {!r}".format(source))
            continue
        try:
            headcount_docs[source] = loader()
        except (OSError, ValueError, KeyError) as error:
            headcount_violations.append("the committed {} table or the documents it rests on are unreadable: {}".format(source, error))
    headcount_context = headcount_gate_context(nodes, tree_parents, by_id)
    for node in headcount_nodes:
        docs = headcount_docs.get(str(node["employeesOfficialSource"].get("source")))
        if docs:
            headcount_violations.extend(headcount_table_violations(node, docs, label, headcount_context))
    for node in nodes:
        if "employeesOfficial" in node and not isinstance(node.get("employeesOfficialSource"), dict):
            headcount_violations.append("{} carries an official headcount with no source block".format(label(node)))
    gate.check(
        "an OPM headcount is its table's own count for the unit it sits on, under that table's own coverage sentence",
        headcount_violations,
        " — {} organisation(s) ({})".format(len(headcount_nodes), ", ".join("{} {}".format(
            sum(1 for n in headcount_nodes if n["employeesOfficialSource"].get("source") == src), src) for src in sorted(headcount_docs)))
        if not headcount_violations else "",
    )
    payout_weight_violations = disbursement_weight_violations(nodes, tree_parents, label)
    gate.check(
        "committees weighted by payouts are weighted by one statement's, in proportion",
        payout_weight_violations,
        " — {} committee share(s) weighted by a payout, {} implied".format(
            sum(1 for n in nodes if n.get("cost_basis") == "disbursement_weight"),
            sum(1 for n in nodes if n.get("cost_basis") == "implied_disbursement_weight"),
        ) if not payout_weight_violations else "",
    )
    combined_violations = []
    combined_nodes = [n for n in nodes if "combinedStatementOutlays" in n]
    if combined_nodes:
        combined_docs = combined_statement_documents()
        for node in combined_nodes:
            block = node.get("combinedStatementOutlays")
            if not isinstance(block, dict):
                combined_violations.append("{} carries a combinedStatementOutlays that is not a block".format(label(node)))
                continue
            combined_violations.extend(combined_statement_violations(node, block, combined_docs, label, tree_parents))
    gate.check(
        "a Combined Statement figure is the chapter's own printed accounts, reconciled, and never the cost",
        combined_violations,
        " — {} unit(s), {} filed by the Treasury under another section".format(
            len(combined_nodes),
            sum(1 for n in combined_nodes if isinstance(n.get("combinedStatementOutlays"), dict)
                and (n["combinedStatementOutlays"].get("treasurySection") or {}).get("filedInAnotherSection")),
        ) if not combined_violations else "",
    )
    post_weight_violations = post_dollar_weight_violations(nodes, tree_parents, label)
    gate.check(
        "a post takes no weight in a split by dollar figures, and keeps it in a headcount or size split",
        post_weight_violations,
        " — {} post(s) unweighted beside dollar figures".format(
            sum(1 for n in nodes if n.get("cost_basis") == POST_UNWEIGHTED_BASIS),
        ) if not post_weight_violations else "",
    )
    combined_weight_violations = combined_statement_weight_violations(nodes, tree_parents, label)
    gate.check(
        "units are weighted by Combined Statement figures exactly where every unit beside them carries one",
        combined_weight_violations,
        " — {} share(s) weighted by one".format(
            sum(1 for n in nodes if n.get("cost_basis") == "combined_statement_weight"),
        ) if not combined_weight_violations else "",
    )
    officer_office_nodes = [n for n in disbursement_nodes
                            if n["committeeDisbursements"].get("unitKind") == HOUSE_OFFICER_UNIT_KIND]
    gate.check(
        "a committee's disbursements are the chamber's own printed totals, and never the cost",
        disbursement_violations,
        " — {} committee(s): {} House, {} Senate; {} House officer office(s)".format(
            len(disbursement_nodes) - len(officer_office_nodes),
            sum(1 for n in disbursement_nodes if n["committeeDisbursements"].get("chamber") == "house")
            - len(officer_office_nodes),
            sum(1 for n in disbursement_nodes if n["committeeDisbursements"].get("chamber") == "senate"),
            len(officer_office_nodes),
        ) if not disbursement_violations else "",
    )

    # The Government Manual's listing of a post, re-derived from the committed
    # package rather than trusted. The block quotes an agency and a title; the
    # check is that the Manual really prints that title in that agency's own
    # leadership table, that the node is still the post it was matched as, and
    # that the agency is still the node's parent -- read off the tree the gate
    # is walking, never off `parentId`, which is stamped on the exported node
    # list alone and would make the placement half of this check pass
    # vacuously. `General Counsel` names 84 nodes here and `Inspector General`
    # 72, so a record moved to another node keeps a real title, a real agency
    # and a real URL, and only the parent tells them apart.
    govman_violations = []
    govman_index = {}
    try:
        govman_index = govman_entries()
    except (OSError, ValueError) as error:
        govman_violations.append("the Government Manual fixture could not be read: {}".format(error))
    for node in nodes:
        block_data = node.get("govmanListing")
        if not isinstance(block_data, dict):
            continue
        type_text = str(node.get("type") or "").casefold()
        if not any(word in type_text for word in ("position", "role", "office holder")):
            govman_violations.append("{} is not a post but carries a Government Manual listing".format(label(node)))
            continue
        granule = str(block_data.get("granule") or "")
        entry = govman_index.get(granule)
        if govman_index and entry is None:
            govman_violations.append(
                "{} cites granule {!r}, which the committed Manual does not carry".format(label(node), granule))
            continue
        listed_under = str(block_data.get("listedUnder") or "")
        listed_title = str(block_data.get("listedTitle") or "")
        if entry is not None:
            agency, titles = entry
            if canonical_key(listed_under) != canonical_key(agency):
                govman_violations.append(
                    "{} cites {!r} under granule {}, which the Manual names {!r}".format(
                        label(node), listed_under, granule, agency))
                continue
            printed = titles.get(canonical_key(listed_title)) or []
            if not printed:
                govman_violations.append(
                    "{} quotes {!r}, which is not a title the Manual prints on its own face in {}".format(
                        label(node), listed_title, agency))
                continue
            if len(printed) > 1:
                govman_violations.append(
                    "{} quotes {!r}, which {} prints {} times -- it identifies no single row".format(
                        label(node), listed_title, agency, len(printed)))
                continue
        if canonical_key(node.get("name")) != canonical_key(listed_title):
            govman_violations.append(
                "{} carries a listing quoting {!r}, which is not this node's name".format(label(node), listed_title))
            continue
        parent_id = tree_parents.get(str(node.get("id") or "")) or ""
        parent = by_id.get(parent_id)
        parent_names = ({canonical_key(parent.get("name"))} | alias_keys_for(parent_id, by_id)) if parent is not None else set()
        if canonical_key(listed_under) not in parent_names:
            govman_violations.append(
                "{} was listed under {!r}, which is not the organisation the tree gives it".format(
                    label(node), listed_under))
            continue
        expected_url = "{}/{}/{}".format(GOVMAN_DETAILS, GOVMAN_PACKAGE, granule)
        if str(block_data.get("url") or "") != expected_url:
            govman_violations.append(
                "{} cites {!r}, which is not the Manual entry for granule {}".format(
                    label(node), block_data.get("url"), granule))
            continue
        edition = str(block_data.get("edition") or "")
        if not (len(edition) == 10 and edition[:4].isdigit() and edition <= today):
            govman_violations.append(
                "{} carries a Manual edition of {!r}".format(label(node), edition))
            continue
        if expected_url not in [str(u) for u in (node.get("sourceUrls") or [])]:
            govman_violations.append("{} cites the Manual without carrying its URL".format(label(node)))
            continue
        # One document was read and it yields one observation. Publishing
        # existence and placement from it would present a single finding as
        # two corroborating ones -- the rule a post confirmed on its own
        # organisation's page already follows.
        if str(node.get("placementMethod") or "").find("government_manual") >= 0:
            govman_violations.append(
                "{} claims placement from the Government Manual, which reads one entry".format(label(node)))
    gate.check("a Government Manual listing is a title that entry really prints", govman_violations)
    # The organisation route: an entry for the unit itself. Mirrors the post
    # block's discipline -- granule in the manifest, name as the Manual prints
    # it, the publisher's own URL -- and adds the hierarchy: the parent the
    # block quotes must be the one the independent parse finds around that
    # entry, and a placement claimed from it must name the parent the TREE
    # gives the node, read off the tree the gate is walking.
    govman_org_violations = []
    try:
        govman_parent_index = govman_parents()
    except (OSError, ValueError) as error:
        govman_parent_index = {}
        govman_org_violations.append("the Government Manual fixture could not be read: {}".format(error))
    for node in nodes:
        entry_block = node.get("govmanEntry")
        method_is_manual = str(node.get("verificationMethod") or "") == GOVMAN_ORG_METHOD
        if not isinstance(entry_block, dict):
            if method_is_manual:
                govman_org_violations.append("{} takes the Manual as its method and carries no entry block".format(label(node)))
            if str(node.get("placementMethod") or "") == GOVMAN_ORG_PLACEMENT_METHOD:
                govman_org_violations.append("{} is placed by the Manual and carries no entry block".format(label(node)))
            continue
        if is_post(node):
            govman_org_violations.append("{} is a post but carries a Government Manual entry of its own".format(label(node)))
            continue
        granule = str(entry_block.get("granule") or "")
        entry = govman_index.get(granule)
        if govman_index and entry is None:
            govman_org_violations.append("{} cites granule {!r}, which the committed Manual does not carry".format(label(node), granule))
            continue
        listed_name = str(entry_block.get("listedName") or "")
        if entry is not None and canonical_key(listed_name) != canonical_key(entry[0]):
            govman_org_violations.append("{} quotes {!r} for granule {}, which the Manual names {!r}".format(label(node), listed_name, granule, entry[0]))
            continue
        if canonical_key(listed_name) not in ({canonical_key(node.get("name"))} | alias_keys_for(node.get("id"), by_id)):
            govman_org_violations.append("{} carries an entry for {!r}, which is not this node's name".format(label(node), listed_name))
            continue
        expected_url = "{}/{}/{}".format(GOVMAN_DETAILS, GOVMAN_PACKAGE, granule)
        if str(entry_block.get("url") or "") != expected_url:
            govman_org_violations.append("{} cites {!r}, not the publisher's own address {!r}".format(label(node), entry_block.get("url"), expected_url))
            continue
        if not _past_iso(entry_block.get("edition")):
            govman_org_violations.append("{} cites a Manual edition {!r} that has not happened".format(label(node), entry_block.get("edition")))
            continue
        parent_listed = entry_block.get("parentListedName")
        if govman_parent_index and granule in govman_parent_index:
            printed_parent = govman_parent_index.get(granule)
            if canonical_key(str(parent_listed or "")) != canonical_key(str(printed_parent or "")):
                govman_org_violations.append("{} says the Manual files it under {!r}; the Manual files it under {!r}".format(label(node), parent_listed, printed_parent))
                continue
        if str(node.get("placementMethod") or "") == GOVMAN_ORG_PLACEMENT_METHOD:
            tree_parent = by_id.get(tree_parents.get(str(node.get("id") or "")) or "")
            if not parent_listed or tree_parent is None or canonical_key(tree_parent.get("name")) != canonical_key(str(parent_listed)):
                govman_org_violations.append("{} is placed by the Manual under {!r}, which is not the parent the tree gives it".format(label(node), parent_listed))
                continue
            if str(node.get("placementUrl") or "") != expected_url:
                govman_org_violations.append("{} is placed by the Manual but cites {!r} for it".format(label(node), node.get("placementUrl")))
                continue
    gate.check("a Government Manual entry names this unit, its parent as the Manual prints it, and places it only under that parent", govman_org_violations)
    # The narrow third route: a TOP-LEVEL Manual entry that IS an office.
    # Everything the organisation check asks, plus the three things that
    # make this route what it is -- the node is a post, the entry is
    # top-level (the Manual prints no parent for it), and no placement is
    # ever claimed from it, because one entry was read and it yields one
    # observation.
    govman_office_violations = []
    for node in nodes:
        block = node.get("govmanOfficeEntry")
        method_is_office = str(node.get("verificationMethod") or "") == GOVMAN_OFFICE_METHOD
        if not isinstance(block, dict):
            if method_is_office:
                govman_office_violations.append("{} takes a Manual office entry as its method and carries no block".format(label(node)))
            continue
        if not is_post(node):
            govman_office_violations.append("{} is not a post but carries a Manual office entry".format(label(node)))
            continue
        granule = str(block.get("granule") or "")
        entry = govman_index.get(granule)
        if govman_index and entry is None:
            govman_office_violations.append("{} cites granule {!r}, which the committed Manual does not carry".format(label(node), granule))
            continue
        listed_name = str(block.get("listedName") or "")
        if entry is not None and canonical_key(listed_name) != canonical_key(entry[0]):
            govman_office_violations.append("{} quotes {!r} for granule {}, which the Manual names {!r}".format(label(node), listed_name, granule, entry[0]))
            continue
        if govman_parent_index and canonical_key(str(govman_parent_index.get(granule) or "")):
            govman_office_violations.append("{} claims a top-level office entry the Manual files under {!r}".format(label(node), govman_parent_index.get(granule)))
            continue
        matched = str(block.get("matchedName") or "")
        recorded = NODE_ALIASES.get(str(node.get("id") or ""))
        allowed_names = {canonical_key(node.get("name"))}
        if recorded:
            allowed_names.update(canonical_key(a) for a in recorded[1])
        if canonical_key(matched) not in allowed_names:
            govman_office_violations.append("{} carries an office entry matched on {!r}, which is not its name or a reviewed alternative".format(label(node), matched))
            continue
        if canonical_key(matched) != canonical_key(listed_name) and canonical_key(matched) != "{} {}".format(canonical_key(listed_name), GOVMAN_OFFICE_STYLE_SUFFIX):
            govman_office_violations.append("{} matched on {!r}, which is neither the entry's name nor that name in its full style".format(label(node), matched))
            continue
        expected_url = "{}/{}/{}".format(GOVMAN_DETAILS, GOVMAN_PACKAGE, granule)
        if str(block.get("url") or "") != expected_url:
            govman_office_violations.append("{} cites {!r}, not the publisher's own address {!r}".format(label(node), block.get("url"), expected_url))
            continue
        if not _past_iso(block.get("edition")):
            govman_office_violations.append("{} cites a Manual edition {!r} that has not happened".format(label(node), block.get("edition")))
            continue
        if str(node.get("placementMethod") or "").endswith("us_government_manual") or node.get("placementVerified") is True and str(node.get("placementUrl") or "") == expected_url:
            govman_office_violations.append("{} claims a placement from the Manual entry that is its own existence".format(label(node)))
            continue
    gate.check("a Manual office entry is a top-level entry for the office itself, on a post, and never a placement", govman_office_violations)
    # Alternative names: the reviewed table, mirrored by node id, and the
    # grading cap that keeps what it buys from reading as more than it is.
    alias_violations = []
    alias_on_figures = []
    for node in nodes:
        alias_violations.extend(alias_match_violations(node, label, by_id))
        alias_on_figures.extend(alias_on_a_figure_violations(node, label))
    gate.check("an alias match quotes a reviewed alternative for this node, under the name the row was written against, and never reads verified alone", alias_violations)
    gate.check("no money or headcount block rests on an alternative name", alias_on_figures)
    aliased_nodes = [n for n in nodes if isinstance(n.get("verificationAliasMatch"), dict)]
    print("      {} node(s) carry a claim reached through a recorded alternative name; {} of them rest on nothing else".format(
        len(aliased_nodes), sum(1 for n in aliased_nodes if str((n.get("verificationAliasMatch") or {}).get("gradedAtMost") or ""))))
    # The entry's own description, re-derived from the committed package
    # rather than trusted. The block quotes text and names the element it came
    # from; the check is that the text is VERBATIM in exactly that element of
    # exactly that granule -- the whole of it, or a prefix ending at a
    # sentence boundary when the block says it was cut -- that the granule
    # names this node, that the package on disk is the one the block cites,
    # and that the curated prose was left exactly where it was: the Manual's
    # text sits beside `desc`, never in its place.
    govman_desc_violations = []
    govman_desc_index = {}
    govman_digest = None
    try:
        govman_desc_index, govman_digest = govman_descriptions()
    except (OSError, ValueError) as error:
        govman_desc_violations.append("the Government Manual fixture could not be read: {}".format(error))
    for node in nodes:
        block_data = node.get("descriptionOfficial")
        if not isinstance(block_data, dict):
            continue
        if is_post(node):
            govman_desc_violations.append("{} is a post but carries a Government Manual description".format(label(node)))
            continue
        if str(block_data.get("source") or "") != "us_government_manual":
            govman_desc_violations.append("{} carries an official description from {!r}, which is not a source this gate can check".format(label(node), block_data.get("source")))
            continue
        entry_block = node.get("govmanEntry")
        granule = str(block_data.get("granule") or "")
        if not isinstance(entry_block, dict) or str(entry_block.get("granule") or "") != granule:
            govman_desc_violations.append("{} carries a Manual description without the Manual entry it was read from".format(label(node)))
            continue
        text = str(block_data.get("text") or "")
        if not text.strip() or text != " ".join(text.split()):
            govman_desc_violations.append("{} carries an empty or un-normalised Manual description".format(label(node)))
            continue
        if len(text) > GOVMAN_DESCRIPTION_MAX_CHARS:
            govman_desc_violations.append("{} carries a Manual description of {} characters, past the {}-character bound".format(label(node), len(text), GOVMAN_DESCRIPTION_MAX_CHARS))
            continue
        kind = str(block_data.get("kind") or "")
        if kind not in GOVMAN_DESCRIPTION_PATHS:
            govman_desc_violations.append("{} carries a Manual description of kind {!r}".format(label(node), kind))
            continue
        if str(block_data.get("extractedFrom") or "") != GOVMAN_DESCRIPTION_PATHS[kind]:
            govman_desc_violations.append("{} says its {} came from {!r}, which is not where one is read".format(label(node), kind, block_data.get("extractedFrom")))
            continue
        if govman_digest and str(block_data.get("documentSha256") or "") != govman_digest:
            govman_desc_violations.append("{} cites a Manual digest {!r} that is not the committed package's".format(label(node), block_data.get("documentSha256")))
            continue
        entry = govman_index.get(granule)
        if govman_index and entry is None:
            govman_desc_violations.append("{} cites granule {!r}, which the committed Manual does not carry".format(label(node), granule))
            continue
        if entry is not None:
            if canonical_key(str(block_data.get("listedName") or "")) != canonical_key(entry[0]):
                govman_desc_violations.append("{} quotes a description under {!r} for granule {}, which the Manual names {!r}".format(label(node), block_data.get("listedName"), granule, entry[0]))
                continue
            if canonical_key(entry[0]) not in ({canonical_key(node.get("name"))} | alias_keys_for(node.get("id"), by_id)):
                govman_desc_violations.append("{} carries the Manual's description of {!r}, which is not this node's name".format(label(node), entry[0]))
                continue
        if govman_desc_index and granule in govman_desc_index:
            texts = govman_desc_index[granule]
            printed = texts.get("mission") if kind == "mission_statement" else texts.get("opening")
            if kind == "opening_paragraph" and texts.get("mission"):
                govman_desc_violations.append("{} publishes the opening paragraph where the Manual prints a mission statement".format(label(node)))
                continue
            if not printed:
                govman_desc_violations.append("{} quotes a {} that granule {} does not carry".format(label(node), kind, granule))
                continue
            if bool(block_data.get("truncated")):
                boundaries = {m.end() for m in GOVMAN_SENTENCE_BOUNDARY.finditer(printed)}
                if not (printed.startswith(text) and len(text) < len(printed) and len(text) in boundaries):
                    govman_desc_violations.append("{} says its description was cut at a sentence boundary, and the text is not such a prefix of what the Manual prints".format(label(node)))
                    continue
                if int(block_data.get("fullLength") or -1) != len(printed):
                    govman_desc_violations.append("{} states a full length of {!r} for a paragraph of {} characters".format(label(node), block_data.get("fullLength"), len(printed)))
                    continue
            elif text != printed:
                govman_desc_violations.append("{} quotes a {} that is not verbatim what granule {} prints".format(label(node), kind, granule))
                continue
            # Tested on the text PUBLISHED, not the whole paragraph: a name
            # that appears only after the cut is not on the reader's screen.
            if kind == "opening_paragraph" and entry is not None and entry[0] not in text:
                govman_desc_violations.append("{} publishes an opening paragraph that does not name the unit".format(label(node)))
                continue
            if kind == "opening_paragraph" and any(marker in text.casefold() for marker in GOVMAN_NAVIGATION_NOTE_MARKERS):
                govman_desc_violations.append("{} publishes a note about the unit's website as its description".format(label(node)))
                continue
        expected_url = "{}/{}/{}".format(GOVMAN_DETAILS, GOVMAN_PACKAGE, granule)
        if str(block_data.get("url") or "") != expected_url:
            govman_desc_violations.append("{} cites {!r} for its description, not the publisher's own address {!r}".format(label(node), block_data.get("url"), expected_url))
            continue
        if not _past_iso(block_data.get("edition")):
            govman_desc_violations.append("{} cites a Manual edition {!r} that has not happened".format(label(node), block_data.get("edition")))
            continue
        # The curated prose is untouched: it is never the Manual's text and it
        # keeps its own provenance label.
        if str(node.get("desc") or "") == text and not node.get("descriptionSource"):
            govman_desc_violations.append("{}'s curated description IS the Manual's text -- the official description must sit beside the prose, never replace it".format(label(node)))
            continue
    gate.check("a Government Manual description is that entry's own text, verbatim, beside the curated prose", govman_desc_violations)

    # The signature block of a published Federal Register document. Everything
    # is re-derived from the committed fixtures by the block's own document
    # number -- the digest, the title the document prints in its signature
    # position, and the agency list the API listing prints for it -- and the
    # agencies are resolved against the published organisations here, so the
    # scope the claim rests on is checked rather than copied. The parent is
    # read off the TREE this gate is walking and never off `parentId`, which
    # is stamped on the exported node list alone: `General Counsel` names 84
    # nodes here, so a record moved to another node would keep a real title, a
    # real document and a real URL, and only the parent tells them apart.
    fr_signature_violations = []
    fr_documents = {}
    try:
        fr_documents = fr_signature_documents()
    except (OSError, ValueError) as error:
        fr_signature_violations.append("the Federal Register signature fixtures could not be read: {}".format(error))
    fr_orgs_by_key = {}
    for node in nodes:
        if not is_post(node) and not node.get("synthetic"):
            key = canonical_key(node.get("name"))
            if key:
                fr_orgs_by_key.setdefault(key, set()).add(str(node.get("id") or ""))

    def fr_signature_problem(node, block_data):
        """The first thing wrong with this signature block, or None."""
        if not is_post(node):
            return "is not a post but carries a Federal Register signature"
        number = str(block_data.get("documentNumber") or "")
        listed_title = str(block_data.get("listedTitle") or "")
        document = fr_documents.get(number)
        if fr_documents and document is None:
            return "cites document {!r}, which is not in the committed fixtures".format(number)
        if document is not None:
            if document.get("title") != listed_title:
                return "quotes {!r}, which is not the title document {} prints in its signature position ({!r})".format(
                    listed_title, number, document.get("title"))
            if list(block_data.get("agenciesListed") or []) != list(document.get("agencies") or []):
                return "quotes an agency list document {} does not carry".format(number)
            if str(block_data.get("documentSha256") or "") != document["sha256"]:
                return "cites a digest the committed document {} does not have".format(number)
            if str(block_data.get("url") or "") != document["url"]:
                return "cites {!r}, which is not the URL that served document {}".format(block_data.get("url"), number)
            for field in ("publicationDate", "signingDate", "documentTitle", "documentType"):
                if (block_data.get(field) or None) != (document.get(field) or None):
                    return "carries a {} that document {} does not print".format(field, number)
        if canonical_key(node.get("name")) != canonical_key(listed_title):
            return "carries a signature quoting {!r}, which is not this node's name".format(listed_title)
        if len(canonical_key(listed_title).split()) < FR_MIN_POST_TOKENS:
            return "rests on a signature title of under {} tokens".format(FR_MIN_POST_TOKENS)
        for field in ("publicationDate", "signingDate"):
            when = block_data.get(field)
            if when and not _past_iso(when):
                return "cites a {} of {!r}, which has not happened".format(field, when)
        if not block_data.get("publicationDate"):
            return "cites a Federal Register document with no publication date"
        # The scope IS the claim, and it is re-resolved here against the
        # published organisations rather than taken from the block. The parent
        # is read off the TREE this gate is walking, never off `parentId`,
        # which is stamped on the exported node list alone and would make this
        # check pass vacuously while looking like a check.
        reached = set()
        for name in (block_data.get("agenciesListed") or []):
            for key in fr_agency_keys(name):
                reached |= fr_orgs_by_key.get(key, set())
        parent_id = tree_parents.get(str(node.get("id") or "")) or ""
        if len(reached) != 1 or parent_id not in reached:
            return ("rests on a document the Register files under {}, which does not resolve to exactly the "
                    "organisation the tree gives it".format(block_data.get("agenciesListed")))
        if str(block_data.get("documentUrl") or "") != FR_DOCUMENT_URL.format(number):
            return "cites {!r}, not the Register's own address for document {}".format(
                block_data.get("documentUrl"), number)
        if str(block_data.get("url") or "") not in [str(u) for u in (node.get("sourceUrls") or [])]:
            return "cites a Federal Register document without carrying its URL"
        if FR_SIGNATURE_SOURCE not in [str(t) for t in (node.get("sourceTypes") or [])]:
            return "cites a Federal Register document without saying so in its source types"
        # How many committed documents carry this title under this
        # organisation. The panel prints the number, so a block may not
        # inflate it. Bounded rather than pinned to an exact figure: the
        # derive step resolves agencies against the CURATED file and the gate
        # against the PUBLISHED tree, and a unit the export gate pruned would
        # make an exact equality fail for a reason that is not a lie.
        if fr_documents:
            carrying = 0
            for other in fr_documents.values():
                if other.get("title") != listed_title:
                    continue
                other_reached = set()
                for name in other.get("agencies") or []:
                    for key in fr_agency_keys(name):
                        other_reached |= fr_orgs_by_key.get(key, set())
                if reached <= other_reached:
                    carrying += 1
            stated = int(block_data.get("occurrences") or 0)
            if stated < 1 or stated > carrying:
                return "says {} committed documents carry this title under its organisation; at most {} do".format(
                    block_data.get("occurrences"), carrying)
        # One document was read and it yields one observation. Publishing
        # existence and placement from it would present a single finding as
        # two corroborating ones -- the rule the Manual's post route follows.
        if FR_SIGNATURE_SOURCE in str(node.get("placementMethod") or "") or \
                str(node.get("placementMethod") or "") == FR_SIGNATURE_METHOD:
            return "claims placement from a Federal Register signature, which reads one document"
        return None

    for node in nodes:
        block_data = node.get("federalRegisterSignature")
        if not isinstance(block_data, dict):
            if str(node.get("verificationMethod") or "") == FR_SIGNATURE_METHOD:
                fr_signature_violations.append(
                    "{} takes a Federal Register signature as its method and carries no signature block".format(label(node)))
            continue
        problem = fr_signature_problem(node, block_data)
        if problem:
            fr_signature_violations.append("{} {}".format(label(node), problem))
    gate.check(
        "a Federal Register signature is a title that document prints, under an agency list that resolves to the node's own parent",
        fr_signature_violations,
    )

    # OMB's Public Budget Database, re-derived from the committed package
    # rather than trusted. The check that matters most is the fiscal year: the
    # later columns of this file are the President's request, and an estimate
    # published beside figures this project calls measured would be the worst
    # thing this source could do. The boundary is read out of the package's own
    # user's guide here, independently of the module that wrote the block.
    omb_violations = []
    omb_last_actual = None
    omb_measures = {}
    omb_digest = None
    try:
        omb_last_actual, omb_measures, omb_digest = omb_database()
    except (OSError, ValueError, KeyError) as error:
        omb_violations.append("the OMB Public Budget Database fixture could not be read: {}".format(error))
    for node in nodes:
        block_data = node.get("ombBudget")
        if not isinstance(block_data, dict):
            continue
        type_text = str(node.get("type") or "").casefold()
        if any(word in type_text for word in ("position", "role", "office holder")):
            omb_violations.append("{} is a post carrying an OMB budget figure".format(label(node)))
            continue
        year = block_data.get("fiscalYear")
        if omb_last_actual is not None and year != omb_last_actual:
            omb_violations.append(
                "{} publishes FY{} where the guide's last completed year is FY{}".format(
                    label(node), year, omb_last_actual))
            continue
        level = str(block_data.get("level") or "")
        listed_agency = str(block_data.get("listedAgency") or "")
        listed_bureau = str(block_data.get("listedBureau") or "")
        if level not in ("agency", "bureau"):
            omb_violations.append("{} carries an OMB block at level {!r}".format(label(node), level))
            continue
        # The panel prints the name the block quotes. An agency-level block
        # carrying a bureau name would show one unit's name beside another
        # unit's figures, which is the only way this block can lie while every
        # number in it stays right.
        if level == "agency" and listed_bureau:
            omb_violations.append(
                "{} is an agency-level OMB block naming the bureau {!r}".format(label(node), listed_bureau))
            continue
        if level == "bureau" and not listed_bureau:
            omb_violations.append("{} is a bureau-level OMB block naming no bureau".format(label(node)))
            continue
        quoted = listed_bureau if level == "bureau" else listed_agency
        if canonical_key(quoted) != canonical_key(str(node.get("name") or "")):
            omb_violations.append(
                "{} carries a block naming {!r}, which is not this node's name".format(label(node), quoted))
            continue
        if omb_measures:
            ok = True
            for measure, field, rows_field in (("outlays", "outlays", "outlayAccountRows"),
                                               ("budget_authority", "budgetAuthority",
                                                "budgetAuthorityAccountRows")):
                agency_totals, bureau_totals, row_counts, _cgac = omb_measures[measure]
                key = (listed_agency, listed_bureau) if level == "bureau" else listed_agency
                published = bureau_totals.get(key) if level == "bureau" else agency_totals.get(key)
                claimed = block_data.get(field)
                if published is None or not published:
                    # The two member files do not cover the same set of units.
                    # An absent measure must be published as absent, never as
                    # zero, and never as a figure.
                    if claimed is not None:
                        omb_violations.append(
                            "{} publishes {} for {!r}, which the package carries no row for".format(
                                label(node), field, listed_bureau or listed_agency))
                        ok = False
                        break
                    continue
                if not isinstance(claimed, (int, float)) or round(float(claimed), 2) != round(published * 1000, 2):
                    omb_violations.append(
                        "{} publishes {} of {!r} where the package gives {}".format(
                            label(node), field, claimed, round(published * 1000, 2)))
                    ok = False
                    break
                # OMB prints no total row, so the figure is a SUM over account
                # rows and the count is what lets a reader check that claim.
                # A wrong count would make an honest figure read as a different
                # arithmetic than the one performed.
                claimed_rows = block_data.get(rows_field)
                if claimed_rows != row_counts.get(key, 0):
                    omb_violations.append(
                        "{} says its {} sums {} account rows where the package files {}".format(
                            label(node), field, claimed_rows, row_counts.get(key, 0)))
                    ok = False
                    break
            if not ok:
                continue
        measured = node.get("resolved_total_amount")
        if (str(node.get("cost_status") or "") == "official" and isinstance(measured, (int, float))
                and isinstance(block_data.get("outlays"), (int, float))
                and round(float(measured), 2) == round(float(block_data["outlays"]), 2)):
            omb_violations.append(
                "{}'s OMB outlays equal its measured cost to the cent, so the two have been confused".format(
                    label(node)))
            continue
        # The publisher's own statement of the unit, and of how far the figure
        # is actually precise, must ride on the block: without them a reader
        # cannot tell $1,892,935,000,000 from a number with six spurious digits.
        if not str(block_data.get("unitsQuote") or "").strip():
            omb_violations.append("{}'s OMB block does not say how its unit is known".format(label(node)))
            continue
        if not str(block_data.get("precisionNote") or "").strip():
            omb_violations.append("{}'s OMB block does not state its precision".format(label(node)))
            continue
        # A negative figure is normal here and must arrive with the publisher's
        # own explanation of why, or it reads as a bug.
        if not str(block_data.get("netQuote") or "").strip():
            omb_violations.append("{}'s OMB block does not say the figures are net of collections".format(label(node)))
            continue
        if omb_digest and str(block_data.get("documentSha256") or "") != omb_digest:
            omb_violations.append(
                "{}'s OMB block names digest {!r}, not the package's {}".format(
                    label(node), block_data.get("documentSha256"), omb_digest[:16]))
            continue
        if not str(block_data.get("rowSelection") or "").strip():
            omb_violations.append(
                "{}'s OMB block does not declare which rows it summed".format(label(node)))
            continue
        # The CGAC column is per account. OMB's "Agency" groups several
        # Treasury entities, so a code published for an agency that carries
        # more than one would be an identifier the file never assigns it.
        if omb_measures:
            _a, _b, _c, agency_codes = omb_measures["outlays"]
            codes = agency_codes.get(listed_agency) or set()
            claimed_code = block_data.get("cgacAgencyCode")
            if block_data.get("cgacAgencyCodeCount") != len(codes):
                omb_violations.append(
                    "{}'s OMB block says {} CGAC codes where the package has {}".format(
                        label(node), block_data.get("cgacAgencyCodeCount"), len(codes)))
                continue
            if len(codes) == 1:
                if claimed_code != sorted(codes)[0]:
                    omb_violations.append(
                        "{}'s OMB block gives CGAC {!r}, not the package's {!r}".format(
                            label(node), claimed_code, sorted(codes)[0]))
                    continue
            elif claimed_code is not None:
                omb_violations.append(
                    "{}'s OMB block publishes CGAC {!r} for an agency carrying {} codes".format(
                        label(node), claimed_code, len(codes)))
                continue
        url = str(block_data.get("url") or "")
        if not url.startswith("https://www.govinfo.gov/"):
            omb_violations.append("{}'s OMB block cites {!r}, not the package on govinfo".format(label(node), url))
    gate.check("an OMB budget figure is a completed year the package really prints", omb_violations)
    # The explained blank (criterion 1): an organisation left with only an
    # estimate names the money documents checked for its name, re-derived here
    # from the committed fixtures, and every such organisation carries one.
    gate.check("an explained blank lists the held money documents, re-derived, and every bare estimate carries one", cost_no_document_violations(nodes, graph, label))
    blanks = [n for n in nodes if isinstance(n.get(COST_NO_DOCUMENT_FIELD), dict)]
    named = sum(1 for n in blanks if str(n[COST_NO_DOCUMENT_FIELD].get("kind")) == COST_NO_DOCUMENT_KIND_NAMED)
    bare = [n for n in nodes if cost_no_document_takes_block(n) and not isinstance(n.get(COST_NO_DOCUMENT_FIELD), dict) and n.get("id") != "the-constitution-of-the-united-states"]
    print("  explained blanks     : {:,} organisations left with only an estimate name the money documents checked ({:,} of them named in one without a licensed figure); bare estimates with no explanation: {:,} (criterion 1)".format(
        len(blanks), named, len(bare)))
    # The pay analogue (criterion 2): a post no document prices and no employer
    # block explains names the title-listing pay documents checked, re-derived
    # here, and every such post carries one. An explained blank, not a terminal
    # reason; the summary line says so.
    gate.check("a pay blank lists the held pay documents, re-derived, and every post no document prices carries one", pay_no_document_violations(graph, label))
    pay_blanks = [n for n in nodes if isinstance(n.get(PAY_NO_DOCUMENT_FIELD), dict)]
    pay_named = sum(1 for n in pay_blanks if str(n[PAY_NO_DOCUMENT_FIELD].get("kind")) == PAY_NO_DOCUMENT_KIND_NAMED)
    pay_reasons = {}
    for n in pay_blanks:
        reason = str(n[PAY_NO_DOCUMENT_FIELD].get("reason"))
        pay_reasons[reason] = pay_reasons.get(reason, 0) + 1
    # How each measured unit's total adds up (criterion 4(b)): every part the
    # statement prints beneath the unit's header, where it landed, and what is
    # not attributed, re-derived from the committed statement.
    gate.check("a measured unit's parts are the statement's own, landed as the tree lands them, and sum as published", treasury_sum_violations(nodes, graph, label))
    sum_blocks = [n for n in nodes if isinstance(n.get(TREASURY_SUM_FIELD), dict)]
    print("  totals add up        : {:,} measured units list the statement's parts beneath their header ({:,} parts); not attributed on {:,}; ${:,.2f} printed beneath {:,} of them reaches no node and is divided among their estimated children by weight; ${:,.2f} beneath {:,} others is the unit's own lines, not subdivided here; ${:,.2f} is measured under a unit drawn elsewhere (criterion 4b)".format(
        len(sum_blocks), sum(len(n[TREASURY_SUM_FIELD].get("parts") or []) for n in sum_blocks),
        sum(1 for n in sum_blocks if abs(float(n[TREASURY_SUM_FIELD].get("notAttributed") or 0)) > 0.005),
        sum(float(n[TREASURY_SUM_FIELD].get("toNoNode") or 0) for n in sum_blocks if n[TREASURY_SUM_FIELD].get("estimatedChildren")),
        sum(1 for n in sum_blocks if n[TREASURY_SUM_FIELD].get("estimatedChildren") and float(n[TREASURY_SUM_FIELD].get("toNoNode") or 0)),
        sum(float(n[TREASURY_SUM_FIELD].get("toNoNode") or 0) for n in sum_blocks if not n[TREASURY_SUM_FIELD].get("estimatedChildren")),
        sum(1 for n in sum_blocks if not n[TREASURY_SUM_FIELD].get("estimatedChildren") and float(n[TREASURY_SUM_FIELD].get("toNoNode") or 0)),
        sum(float(n[TREASURY_SUM_FIELD].get("appliedElsewhere") or 0) for n in sum_blocks)))
    print("  pay blanks           : {:,} posts no document prices name the {:,} title-listing pay documents checked ({:,} of them a title a held document prints under a filing no rule ties to the post); by reason {}; an explained blank, not a terminal reason (criterion 2)".format(
        len(pay_blanks), len(graph.get(PAY_NO_DOCUMENT_ROOT_FIELD) or []), pay_named,
        ", ".join("{} {:,}".format(k, v) for k, v in sorted(pay_reasons.items(), key=lambda kv: -kv[1])) or "none"))

    # Freshness (criterion 6): the source registry's block on the root is the
    # registry re-derived against this graph, every source it names feeds a
    # field some node carries, and the summary says what is due.
    gate.check("the source registry on the root is re-derived from the registry, the fixtures and the graph, and names only sources the graph uses", source_registry_violations(graph, label))
    registry_block = graph.get(SOURCE_REGISTRY_ROOT_FIELD) if isinstance(graph.get(SOURCE_REGISTRY_ROOT_FIELD), dict) else {"sources": [], "counts": {}, "asOf": "?"}
    by_status = {}
    for entry in registry_block.get("sources") or []:
        by_status.setdefault(str(entry.get("statusAtBuild")), []).append(str(entry.get("id")))
    print("  freshness            : {:,} sources in the registry as of {}; {} (criterion 6)".format(
        len(registry_block.get("sources") or []), registry_block.get("asOf"),
        "; ".join("{} {:,}{}".format(status, len(ids), "" if status == "current" else " (" + ", ".join(ids) + ")") for status, ids in sorted(by_status.items(), key=lambda kv: -len(kv[1]))) or "none"))

    # The change history and the review queue (Part 2, criteria 5 and 7): the
    # latest recorded build describes this graph, every entry carries the
    # budget's verdict rule by rule, and the queue holds open exactly the
    # disagreements the graph publishes.
    gate.check("the change history next to the graph describes this graph, and the review queue holds every open disagreement the graph publishes", change_history_violations(graph, graph_path, label))
    history_file = Path(graph_path).parent / CHANGE_HISTORY_FILENAME
    if history_file.is_file():
        try:
            history_entries = json.loads(history_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            history_entries = []
        queue_entries = json.loads(REVIEW_QUEUE_PATH.read_text(encoding="utf-8")) if REVIEW_QUEUE_PATH.is_file() else []
        latest_entry = history_entries[0] if isinstance(history_entries, list) and history_entries and isinstance(history_entries[0], dict) else {}
        print("  change history       : {:,} builds recorded; the latest ({}) is {}: {}; review queue {:,} open, {:,} resolved, {:,} closed (criteria 5, 7)".format(
            len(history_entries) if isinstance(history_entries, list) else 0, str(latest_entry.get("builtAt", "?"))[:10],
            "HELD" if (latest_entry.get("budget") or {}).get("held") else "within the budget", str(latest_entry.get("summary", ""))[:160],
            sum(1 for r in queue_entries if isinstance(r, dict) and r.get("status") == "open"),
            sum(1 for r in queue_entries if isinstance(r, dict) and r.get("status") == "resolved"),
            sum(1 for r in queue_entries if isinstance(r, dict) and r.get("status") == "closed")))
    else:
        print("  change history       : none recorded beside this graph")

    # The flat CSV beside the graph (Part 2): one row per node, figures the
    # nodes' own, no zero for a missing figure.
    gate.check("the flat CSV beside the graph has one row per node with the nodes' own figures", flat_csv_violations(graph, graph_path, label))
    csv_path = Path(graph_path).parent / FLAT_CSV_FILENAME
    print("  flat csv             : {}".format("{} rows beside the graph ({:,} bytes)".format(sum(1 for _ in csv_path.open(encoding="utf-8")) - 1, csv_path.stat().st_size) if csv_path.is_file() else "none beside this graph"))

    # A name that states how many things it stands for, against what the
    # graph carries. The claim is only ever "the name says N, we carry M";
    # it must be arithmetic, and it must not appear where it is not true.
    bad_counts = []
    for node, parent in walk(graph):
        stated, carried = node.get("statedChildCount"), node.get("carriedChildCount")
        if stated is None and carried is None and not node.get("childrenIncomplete"):
            continue
        if not isinstance(stated, int) or not isinstance(carried, int) or stated < 0 or carried < 0:
            bad_counts.append("{} states {!r} and carries {!r}".format(label(node), stated, carried))
            continue
        real = sum(1 for c in (node.get("children") or []) if isinstance(c, dict) and not c.get("synthetic"))
        if carried != real:
            bad_counts.append("{} says it carries {} children, the tree has {}".format(label(node), carried, real))
        if bool(node.get("childrenIncomplete")) != (carried < stated):
            bad_counts.append("{} flags incomplete={!r} with {} of {}".format(
                label(node), node.get("childrenIncomplete"), carried, stated))
        if str(stated) not in str(node.get("name") or ""):
            bad_counts.append("{} claims a stated count its name does not carry".format(label(node)))
    gate.check("a stated child count is the name's and the tree's", bad_counts)

    # A position standing for several posts. Where the name gives no number,
    # none may be published: an invented count is a figure nobody wrote.
    bad_multiplicity = []
    for node in nodes:
        represents = node.get("representsPosts")
        if represents is None:
            continue
        if not isinstance(represents, dict) or represents.get("kind") not in ("exact", "range", "unstated"):
            bad_multiplicity.append("{} representsPosts {!r}".format(label(node), represents))
            continue
        kind = represents["kind"]
        if kind == "exact" and not (isinstance(represents.get("count"), int) and represents["count"] > 1):
            bad_multiplicity.append("{} states {!r} posts".format(label(node), represents.get("count")))
        if kind == "range":
            low, high = represents.get("low"), represents.get("high")
            if not (isinstance(low, int) and isinstance(high, int) and 0 < low <= high):
                bad_multiplicity.append("{} states a range {!r}-{!r}".format(label(node), low, high))
        if kind == "unstated" and any(k in represents for k in ("count", "low", "high")):
            bad_multiplicity.append("{} invents a number for an unstated multiplicity".format(label(node)))
        if str(represents.get("text") or "") not in str(node.get("name") or ""):
            bad_multiplicity.append("{} quotes {!r}, which is not in its name".format(label(node), represents.get("text")))
    gate.check("a multiplicity is read from the name and never invented", bad_multiplicity)

    # 14. The review queue beside the graph, when there is one.
    queue_path = graph_path.parent / "candidate_nodes.json"
    if queue_path.exists():
        check_review_queue(gate, queue_path, graph, nodes)

    # Reported, never fatal.
    verification = Counter(str(n.get("verificationStatus") or "none") for n in nodes)
    cost_status = Counter(str(n.get("cost_status") or "none") for n in nodes)
    no_source = sum(
        1
        for n in nodes
        if not (n.get("sourceUrls") if isinstance(n.get("sourceUrls"), list) else []) and not n.get("lastVerified")
    )
    print("\n--- reported, not enforced ---")
    print("  nodes                : {:,}".format(len(nodes)))
    # "with a cost" is not "with a known cost". A record naming the node is
    # the only thing that makes a figure that node's own; everything else is
    # its share of an ancestor's total, divided by a weight. Reported as
    # nodes and as dollars, because the two say different things: a handful
    # of measured nodes can cover most of the money, and usually do.
    exact = [n for n in nodes if str(n.get("cost_status") or "") in ("official", "root_total")]
    estimated = [n for n in nodes if str(n.get("cost_status") or "") in ("allocated", "scaled_official")]
    anchor_total = amount_of(graph) or 0.0
    top_exact, seen_exact = [], set()

    def collect_exact(node, inside):
        node_id = str(node.get("id") or "")
        measured = str(node.get("cost_status") or "") == "official"
        if measured and not inside and node_id not in seen_exact:
            seen_exact.add(node_id)
            top_exact.append(node)
        for child in node.get("children") or []:
            if isinstance(child, dict):
                collect_exact(child, inside or measured)

    for branch in graph.get("children") or []:
        if isinstance(branch, dict):
            collect_exact(branch, False)
    # Signed: the government-wide offsetting receipts are a measured, negative
    # top-most line, and taking its magnitude would count $343B of receipts as
    # $343B of covered spending and push the coverage past 100%.
    exact_dollars = sum(amount_of(n) or 0.0 for n in top_exact)
    print("  cost identified for the node itself: {:,} of {:,} nodes ({:.1%}); {:,} are a share of an ancestor's total".format(
        len(exact), len(nodes), len(exact) / len(nodes) if nodes else 0, len(estimated)))
    print("  the measured nodes cover {:.1%} of the anchor ({:,.0f} of {:,.0f}), counting each only once".format(
        exact_dollars / anchor_total if anchor_total else 0, exact_dollars, anchor_total))
    header_sum_nodes = [n for n in nodes if n.get("treasury_header_sum") is True]
    print("  Treasury header sums : {:,} units priced by the sum of the lines the statement prints beneath a header it totals nowhere ({:,} lines, ${:,.0f} in all), each saying so in words; never called a line the Treasury prints".format(
        len(header_sum_nodes),
        sum(len(n.get("treasury_component_rows") or []) for n in header_sum_nodes),
        sum(amount_of(n) or 0.0 for n in header_sum_nodes)))
    counted_nodes = [n for n in nodes if n.get("treasury_counted_in_header_sum")]
    if counted_nodes:
        print("  counted in a header sum: {:,} measured line(s) whose money is already inside another node's header sum (${:,.0f}), shown measured and kept out of the parent's arithmetic: {}".format(
            len(counted_nodes), sum(amount_of(n) or 0.0 for n in counted_nodes),
            ", ".join("{} in {}".format(n.get("id"), n.get("treasury_counted_in_header_sum")) for n in counted_nodes)))
    print("  with a cost          : {:,}".format(sum(1 for n in nodes if amount_of(n) is not None)))
    print("  verification         : {}".format(dict(verification.most_common())))
    print("  cost_status          : {}".format(dict(cost_status.most_common())))
    print("  no source recorded   : {:,}".format(no_source))
    official = sum(
        1 for n in nodes
        if any(
            urlparse(str(u)).netloc.lower().endswith((".gov", ".mil"))
            for u in (n.get("sourceUrls") or [])
            if str(u).startswith(("http://", "https://"))
        )
    )
    methods = Counter(str(n.get("verificationMethod")) for n in nodes if n.get("verificationMethod"))
    checked_failed = sum(1 for n in nodes if n.get("verificationFailure"))
    print("  official source      : {:,} of {:,} ({:.1%})".format(official, len(nodes), official / len(nodes) if nodes else 0))
    print("  verified by          : {}".format(dict(methods) or "nothing yet"))
    print("  checked, not found   : {:,}".format(checked_failed))
    unread_orgs = [n for n in nodes if not is_post(n) and isinstance(n.get("verificationUnread"), dict) and not n.get("verificationMethod")]
    unread_kinds = Counter(str(n["verificationUnread"].get("kind")) for n in unread_orgs)
    print("  page unread          : {:,} organisations have a queued page that could not be read and no other method {}".format(
        len(unread_orgs), dict(unread_kinds) or ""))
    # The definition of done's criterion 3: a method, or a recorded reason no
    # official document can be read. The last line is the gap, by its own
    # number, so it cannot be read as "unread" or as "not yet looked at".
    current_orgs = [n for n in nodes if no_document_is_current_organisation(n) and n.get("id") != "the-constitution-of-the-united-states"]
    no_document_orgs = [n for n in current_orgs if isinstance(n.get(NO_DOCUMENT_FIELD), dict) and not n.get("verificationMethod")]
    no_document_kinds = Counter(str(n[NO_DOCUMENT_FIELD].get("kind")) for n in no_document_orgs)
    print("  no document          : {:,} organisations carry a recorded reason no official document can be read for them {}".format(
        len(no_document_orgs), dict(no_document_kinds) or ""))
    # A document that WAS read and does not carry the name (verificationFailure)
    # is a negative about the graph's wording, not a reason no document can be
    # read, so it is the gap even where a ledger decline sits beside it; the
    # report (scripts/report_evidence_coverage.py) counts the same set.
    neither = [n for n in current_orgs if not n.get("verificationMethod") and not isinstance(n.get("verificationUnread"), dict)
               and (n.get("verificationFailure") or not isinstance(n.get(NO_DOCUMENT_FIELD), dict))]
    # A negative beside a standing reviewed decision to keep the name is decided
    # rather than open (the third route criterion 3 names, beside a rename and a
    # supersession). It is still published as a negative; only the count differs.
    standing, stale_decisions = name_decisions_standing(nodes)
    decided_negatives = [n for n in neither if n.get("verificationFailure") and str(n.get("id")) in standing]
    open_negatives = [n for n in neither if n not in decided_negatives]
    print("  evidence gap         : {:,} of {:,} current organisations carry neither a verification method nor a recorded reason, or were checked and not found and left undecided (criterion 3); {:,} more were checked and not found and carry a standing decision to keep the name".format(
        len(open_negatives), len(current_orgs), len(decided_negatives)))
    gate.check(
        "every name decision still explains a negative the node it names carries",
        ["{}: {}".format(k, v) for k, v in sorted(stale_decisions.items()) if k in {str(n.get("id")) for n in nodes}],
    )
    print("  name decisions       : {:,} row(s) stand, each beside a negative they explain".format(len(standing)))
    if stale_decisions:
        print("  stale decisions      : {:,} decision row(s) no longer stand against the graph: {}".format(len(stale_decisions), sorted(stale_decisions)[:5]))
    # Positions are 85% of this graph and carried no evidence of any kind
    # until 2026-09-15, so their coverage is reported on its own line rather
    # than buried in a total the organisations dominate.
    posts = [n for n in nodes if is_post(n)]
    posts_confirmed = [n for n in posts if str(n.get("verificationMethod") or "") == POST_PAGE_METHOD]
    print("  posts on their org's page: {:,} of {:,} positions confirmed by a label in their organisation's own page content ({:.1%})".format(
        len(posts_confirmed), len(posts), len(posts_confirmed) / len(posts) if posts else 0))
    folded_existence = sum(1 for n in nodes if n.get("verificationMatchRule") == MATCH_RULE_COMMITTEE)
    folded_placement = sum(1 for n in nodes if n.get("placementMatchRule") == MATCH_RULE_COMMITTEE)
    print("  committee labels     : {:,} confirmed and {:,} placed with the graph's \"Committee on\"/\"Subcommittee on\" prefix set aside".format(
        folded_existence, folded_placement))
    org_edges = [n for n in nodes if n is not graph and "position" not in str(n.get("type") or "").lower()]
    placed = sum(1 for n in org_edges if n.get("placementVerified") is True)
    placed_no = sum(1 for n in org_edges if n.get("placementVerified") is False)
    unreachable = sum(1 for n in org_edges if n.get("placementCheckable") is False)
    directory_listed = sum(1 for n in nodes if isinstance(n.get("directoryListing"), dict) and n["directoryListing"].get("source") not in ("senate_committee_list", "house_clerk_committee_list"))
    directory_placed = sum(1 for n in org_edges if str(n.get("placementMethod") or "") == "listed_under_parent_in_federal_register_agency_directory")
    directory_disagree = sum(1 for n in nodes if isinstance(n.get("placementDirectoryDisagreement"), dict))
    directory_ancestor = sum(1 for n in nodes if isinstance(n.get("placementDirectoryAncestor"), dict))
    print("  directory-listed     : {:,} in the Federal Register's agency directory; {:,} placements from it; {:,} filed under an ancestor here; {:,} filed elsewhere by it".format(
        directory_listed, directory_placed, directory_ancestor, directory_disagree))
    senate_listed = sum(1 for n in nodes if isinstance(n.get("directoryListing"), dict) and n["directoryListing"].get("source") == "senate_committee_list")
    senate_placed = sum(1 for n in org_edges if str(n.get("placementMethod") or "") == "listed_under_committee_in_senate_committee_list")
    senate_missing = sum(
        1 for n in nodes
        if str(n.get("verificationFailure") or "") == "not_in_official_list"
        and isinstance(n.get("verificationFailureSource"), dict) and n["verificationFailureSource"].get("source") == "senate_committee_list"
    )
    official_counts = [n for n in nodes if n.get("employeesOfficial") is not None]
    disagree = sum(
        1 for n in official_counts
        if str(n.get("employees") or "").strip() and not _within(n.get("employees"), n["employeesOfficial"], 0.10)
    )
    listings = [n for n in nodes if isinstance(n.get("positionListing"), dict)]
    disputed = [n for n in nodes if isinstance(n.get("cost_weight_dispute"), dict)]
    print("  OPM headcounts       : {:,} nodes carry one; {:,} differ from the curated figure by more than 10%".format(
        len(official_counts), disagree))
    print("  weights disputed     : {:,} allocated shares were apportioned by a headcount OPM's file contradicts".format(
        len(disputed)))
    file_a = [n for n in nodes if isinstance(n.get("usaspendingOutlays"), dict)]
    aliased = [n for n in file_a if isinstance(n["usaspendingOutlays"].get("nameAlias"), dict)]
    print("  USAspending File A   : {:,} organisations carry a gross-outlays figure ({:,} toptier, {:,} bureau), "
          "fiscal-year-to-date, beside the cost and never as it; {:,} of them rest on a recorded name alias "
          "and are graded partial".format(
        len(file_a),
        sum(1 for n in file_a if n["usaspendingOutlays"].get("level") == "toptier"),
        sum(1 for n in file_a if n["usaspendingOutlays"].get("level") == "bureau"),
        len(aliased)))
    with_rate = sum(1 for n in listings if isinstance(n["positionListing"].get("reportedPay"), (int, float)))
    with_level = sum(1 for n in listings if n["positionListing"].get("payLevel"))
    print("  archive pay          : {:,} positions carry a rate of basic pay the archive reports; {:,} carry a level or grade only".format(
        with_rate, with_level))
    table_paid = [n for n in nodes if isinstance(n.get("positionPayRate"), dict)]
    by_level = {}
    for n in table_paid:
        key = str(n["positionPayRate"].get("payLevel") or "?")
        by_level[key] = by_level.get(key, 0) + 1
    # A level may come from either listing -- the archive's or the current
    # export's -- so the unpriced count is taken over both: a node listed at
    # a level by either and priced by neither. (The first version subtracted
    # the priced count from the ARCHIVE's levels alone and printed -37 once
    # the current export supplied more levels than the archive had.)
    level_unpriced = sum(
        1 for n in nodes
        if not isinstance(n.get("positionPayRate"), dict)
        and any(isinstance(n.get(f), dict) and n[f].get("payLevel") for f in ("positionListing", "positionCurrentListing")))
    print("  salary table         : {:,} positions priced from {} for the level a PLUM listing reports ({}); "
          "{:,} listed at a level and not priced (a level on another pay plan, or priced by another route)".format(
              len(table_paid), EXECUTIVE_SCHEDULE_TABLE,
              ", ".join("{} {}".format(k, by_level[k]) for k in sorted(by_level, key=len)) or "none",
              level_unpriced))
    ranged = [n for n in nodes if isinstance(n.get("positionGradePay"), dict)]
    ranged_kinds = Counter(str(n["positionGradePay"].get("kind") or "?") for n in ranged)
    print("  pay ranges           : {:,} positions carry a base-pay RANGE, never a rate, for the pay plan the archive reports "
          "(General Schedule grade {:,}, base pay before locality; SES {:,}; SL/ST {:,})".format(
              len(ranged), ranged_kinds.get("general_schedule_grade", 0),
              ranged_kinds.get("senior_executive_service", 0), ranged_kinds.get("senior_level", 0)))
    vacancy_listed = [n for n in nodes if isinstance(n.get("positionVacancyListing"), dict)]
    if vacancy_listed:
        vacancy_ranged = sum(
            1 for n in vacancy_listed
            if isinstance(n.get("positionGradePay"), dict)
            and (n["positionGradePay"].get("listingSource") or {}).get("source") == USAJOBS_SOURCE)
        print("  vacancy listings     : {:,} positions carry a USAJOBS vacancy listing of their title family's pay plan "
              "and grade ({:,} ranged from it); a listing names no node and verifies nothing".format(
                  len(vacancy_listed), vacancy_ranged))
    schedule_paid = [n for n in nodes if isinstance(n.get("positionSchedulePay"), dict)]
    if schedule_paid or US_CODE_EXECUTIVE_SCHEDULE:
        sched_levels = Counter(str(n["positionSchedulePay"].get("payLevel") or "?") for n in schedule_paid)
        # The mirror holds the posts the Code names AND this graph has a node
        # for, which is a far smaller set than the Code's own list -- it
        # enumerates 415 positions across the five sections. Saying "the Code
        # names N" off the mirror's length would report this graph's coverage
        # as the statute's contents.
        counted_paid = [n for n in schedule_paid if isinstance(n["positionSchedulePay"].get("countedClass"), dict)]
        reviewed_paid = [n for n in schedule_paid if isinstance(n["positionSchedulePay"].get("identification"), dict)
                         and n not in counted_paid]
        print("  U.S. Code schedule   : {:,} positions priced at the level 5 U.S.C. §§{}-{} sets for them ({}); "
              "{:,} are mirrored here, which is how many of the Code's positions this graph has a node for; "
              "{:,} of them rest on a reviewed identification a second statute backs ({:,} rows mirrored); "
              "{:,} are members of a counted class the Code places without naming them ({:,} classes, {:,} members mirrored)".format(
                  len(schedule_paid), US_CODE_SECTIONS[0], US_CODE_SECTIONS[-1],
                  ", ".join("{} {}".format(k, sched_levels[k]) for k in ("I", "II", "III", "IV", "V") if sched_levels.get(k)) or "none",
                  len(US_CODE_EXECUTIVE_SCHEDULE) + len(US_CODE_REVIEWED_IDENTIFICATIONS) + len(US_CODE_REVIEWED_INSTRUMENT_IDENTIFICATIONS) + sum(len(c["members"]) for c in US_CODE_COUNTED_CLASSES.values()),
                  len(reviewed_paid), len(US_CODE_REVIEWED_IDENTIFICATIONS) + len(US_CODE_REVIEWED_INSTRUMENT_IDENTIFICATIONS),
                  len(counted_paid), len(US_CODE_COUNTED_CLASSES), sum(len(c["members"]) for c in US_CODE_COUNTED_CLASSES.values())))
    statutory_paid = [n for n in nodes if isinstance(n.get("positionStatutoryPay"), dict)]
    by_source = Counter(str(n["positionStatutoryPay"].get("source") or "?") for n in statutory_paid)
    member_seats = [n for n in statutory_paid if isinstance(n["positionStatutoryPay"].get("memberSeat"), dict)]
    seat_kinds = Counter(str(n["positionStatutoryPay"]["memberSeat"].get("kind") or "?") for n in member_seats)
    print("  statutory pay         : {:,} positions priced from a single primary source naming the seat directly ({}); "
          "{:,} of them are offices a Member of Congress holds, priced at the SEAT rate by rule ({}; {:,} leadership "
          "offices mirrored by id), not at a row naming the office".format(
        len(statutory_paid), dict(by_source) or "none", len(member_seats), dict(seat_kinds) or "none",
        len(US_CODE_MEMBER_LEADERSHIP_NODES)))
    derived_paid = [n for n in nodes if isinstance(n.get("positionDerivedPay"), dict)]
    if derived_paid or DERIVED_PAY_PROVISIONS:
        derived_counts = Counter(
            int((n["positionDerivedPay"].get("verification") or {}).get("documents") or 0) for n in derived_paid)
        print("  derived pay          : {:,} positions carry a figure NO document states — a statutory parity provision "
              "names the tier, the compensation table prices it ({}); {:,} parity provisions are mirrored here, and the "
              "Court of International Trade is not among them because 28 U.S.C. 252 states no parity".format(
                  len(derived_paid),
                  "; ".join("{} on {} documents, {}% on this project's own source scale".format(
                      derived_counts[count], count, DERIVED_PAY_STRENGTH_BY_COUNT.get(count)) for count in sorted(derived_counts)) or "none",
                  len(DERIVED_PAY_PROVISIONS)))
    reference_paid = [n for n in nodes if isinstance(n.get("positionTierReferencePay"), dict)]
    reference_igs = [n for n in reference_paid if (n["positionTierReferencePay"].get("identification") or {}).get("kind") != "reviewed_row"]
    reference_minus = [n for n in reference_paid
                       if (n["positionTierReferencePay"].get("arithmetic") or {}).get("operation") == "minus_dollars"]
    reference_via = [n for n in reference_paid if n["positionTierReferencePay"].get("viaStatute")]
    print("  tier-reference pay   : {:,} positions priced from a statute that sets pay by reference to an Executive Schedule "
          "level ({:,} reviewed rows mirrored by id — the GAO's, the GPO's and the IES's officers, the FCA's Chairman, the Librarian, and the USAGM's, EAC's and FEC's stamped heads; "
          "{:,} of them through a second statute and {:,} a stated number of dollars below an officer priced here, arithmetic no document prints; "
          "{:,} Inspectors General of an establishment 5 U.S.C. 401(1) lists, each "
          "Level III plus 3 percent, arithmetic no document prints); 0 documents state any figure".format(
              len(reference_paid), len(reference_paid) - len(reference_igs), len(reference_via), len(reference_minus),
              len(reference_igs)))
    reference_instruments = Counter(
        str(n["positionTierReferencePay"]["instrument"].get("kind") or "?") for n in reference_paid
        if isinstance(n["positionTierReferencePay"].get("instrument"), dict))
    print("                         {:,} of them from an instrument the Code prints OUTSIDE its sections, read one "
          "instrument at a time ({}; {:,} rows mirrored by id; every pay-order record carries the caution that a "
          "later order may have changed it)".format(
              sum(reference_instruments.values()), dict(reference_instruments) or "none",
              len(TIER_REFERENCE_INSTRUMENT_ROWS)))
    military_paid = [n for n in nodes if isinstance(n.get("positionMilitaryPay"), dict)]
    military_by_grade = [n for n in military_paid
                         if (n["positionMilitaryPay"].get("identification") or {}).get("kind") == MILITARY_PAY_KIND_GRADE]
    military_by_footnote = [n for n in military_paid
                            if (n["positionMilitaryPay"].get("identification") or {}).get("kind") == MILITARY_PAY_KIND_NAMED]
    print("  military basic pay   : {:,} positions priced from Schedule 8 of the pay-adjustment order, the uniformed services' "
          "MONTHLY basic pay times twelve ({:,} whose grade a section of Title 10 or 14 fixes, joined to 37 U.S.C. 201's pay grade "
          "and the schedule's flat O-10 row — {:,} reviewed rows mirrored by id; {:,} named in the schedule's own enlisted footnote at "
          "its stated monthly rate); 0 documents state any annual figure, and {:,} posts are refused by id as deliberately unpriced".format(
              len(military_paid), len(military_by_grade), len(MILITARY_GRADE_ROWS), len(military_by_footnote),
              len(MILITARY_NOT_PRICED_NODE_IDS)))
    reported_paid = [n for n in nodes if isinstance(n.get("positionReportedPay"), dict)]
    uniform_paid = [n for n in reported_paid
                    if isinstance(n["positionReportedPay"].get("holders"), dict)
                    and n["positionReportedPay"]["holders"].get("uniformRate") is True]
    print("  reported pay         : {:,} White House Office positions carrying what the July 1 roster reports: "
          "{:,} for the one person under that title, {:,} for every one of the N people listed under it at one rate".format(
              len(reported_paid), len(reported_paid) - len(uniform_paid), len(uniform_paid)))
    print("  PLUM archive         : {:,} positions listed in the previous administration's archive; {:,} placements from it".format(
        len(listings), sum(1 for n in nodes if str(n.get("placementMethod") or "") == "listed_under_organization_in_opm_plum_archive")))
    current_listings = [n for n in nodes if isinstance(n.get("positionCurrentListing"), dict)]
    current_paid = [n for n in nodes if isinstance(n.get("positionCurrentPay"), dict)]
    print("  current Plum Book    : {:,} positions listed in OPM's current PLUM export (fetched {}); {:,} placements from it; "
          "{:,} carry the rate of basic pay the export prints for the one row under the title, graded partial".format(
              len(current_listings),
              next((str(n["positionCurrentListing"].get("exportFetchedAt") or "")[:10] for n in current_listings), "n/a"),
              sum(1 for n in nodes if str(n.get("placementMethod") or "") == PLUM_CURRENT_PLACEMENT_METHOD),
              len(current_paid)))
    # Reported on its own line, like every other source, so "740 with an
    # official source" cannot be read as 740 independently confirmed units.
    # The stale-table count is printed beside it because 26 of these tables
    # carry a "Sources of Information were updated" footer older than the
    # edition, and that is the first thing a reader should know about them.
    govman_nodes = [n for n in nodes if isinstance(n.get("govmanListing"), dict)]
    govman_method = sum(1 for n in govman_nodes if str(n.get("verificationMethod") or "") == GOVMAN_METHOD)
    govman_dated = sum(1 for n in govman_nodes if str((n.get("govmanListing") or {}).get("tableFooter") or "").strip())
    manual_orgs = [n for n in nodes if not is_post(n) and isinstance(n.get("govmanEntry"), dict)]
    manual_org_method = sum(1 for n in manual_orgs if str(n.get("verificationMethod") or "") == GOVMAN_ORG_METHOD)
    manual_org_placed = sum(1 for n in manual_orgs if str(n.get("placementMethod") or "") == GOVMAN_ORG_PLACEMENT_METHOD)
    manual_org_disagree = sum(1 for n in manual_orgs if isinstance(n.get("placementDirectoryDisagreement"), dict) and n["placementDirectoryDisagreement"].get("source") == "us_government_manual")
    print("  Manual (organisations): {:,} organisations carry the Manual's own entry for them; {:,} take it as their method; {:,} placed under their parent by the Manual's hierarchy; {:,} filed elsewhere by it".format(
        len(manual_orgs), manual_org_method, manual_org_placed, manual_org_disagree))
    # Reported on its own line so a reader can see how many of the 5,155
    # "uncited prose" descriptions now have the Manual's own words beside
    # them -- beside, never instead: the curated count does not move.
    manual_desc = [n for n in manual_orgs if isinstance(n.get("descriptionOfficial"), dict)]
    manual_desc_mission = sum(1 for n in manual_desc if n["descriptionOfficial"].get("kind") == "mission_statement")
    manual_desc_cut = sum(1 for n in manual_desc if n["descriptionOfficial"].get("truncated"))
    print("  Manual (descriptions): {:,} organisations carry the Manual's own description beside their curated prose ({:,} mission statements, {:,} opening paragraphs, {:,} cut at a sentence boundary); no curated description was replaced".format(
        len(manual_desc), manual_desc_mission, len(manual_desc) - manual_desc_mission, manual_desc_cut))
    print("  Government Manual    : {:,} positions listed in their own organisation's entry across {:,} agencies; {:,} take it as their method and grade partial; {:,} carry the leadership table's own 'updated' footer; no placement is claimed from it".format(
        len(govman_nodes),
        len({str((n.get("govmanListing") or {}).get("listedUnder") or "") for n in govman_nodes}),
        govman_method, govman_dated))
    # The signature blocks, on their own line for the reason the post page
    # method has one: this is a claim about positions, 85% of the graph, and
    # the number it reaches is small enough that burying it in a total would
    # read as more than it is.
    fr_signature_nodes = [n for n in nodes if isinstance(n.get("federalRegisterSignature"), dict)]
    fr_signature_method = sum(
        1 for n in fr_signature_nodes if str(n.get("verificationMethod") or "") == FR_SIGNATURE_METHOD)
    fr_signature_docs = {str((n.get("federalRegisterSignature") or {}).get("documentNumber") or "")
                         for n in fr_signature_nodes}
    print("  FR signatures        : {:,} of {:,} positions carry the title their signing official stated on a published Federal Register document, from {:,} distinct documents; {:,} take it as their method, which scores 0.4 alone because the Register is not the unit's own site; the signer's name is never read and no placement is claimed from it".format(
        len(fr_signature_nodes), len(posts), len(fr_signature_docs), fr_signature_method))
    # Reported on its own line so "133 units with an OMB figure" can never be
    # read as 133 more measured costs. The negative count is printed because a
    # minus sign here is normal -- the figures are net of collections -- and an
    # unexplained one reads as a defect.
    omb_nodes = [n for n in nodes if isinstance(n.get("ombBudget"), dict)]
    if omb_nodes:
        omb_year = omb_nodes[0]["ombBudget"].get("fiscalYear")
        omb_negative = sum(1 for n in omb_nodes if (n["ombBudget"].get("outlays") or 0) < 0)
        omb_uncosted = sum(1 for n in omb_nodes if str(n.get("cost_status") or "") != "official")
        print("  OMB budget database  : {:,} organisations carry FY{} budget authority and outlays ({:,} agency, {:,} bureau), each the sum of the account rows OMB files under it and never the cost; {:,} of them publish no measured cost of their own; {:,} net below zero, which is what 'net of offsetting collections' means".format(
            len(omb_nodes), omb_year,
            sum(1 for n in omb_nodes if n["ombBudget"].get("level") == "agency"),
            sum(1 for n in omb_nodes if n["ombBudget"].get("level") == "bureau"),
            omb_uncosted, omb_negative))
    print("  Senate list          : {:,} committees and subcommittees listed; {:,} placements from it; {:,} curated names the list does not carry".format(
        senate_listed, senate_placed, senate_missing))
    house_listed = sum(1 for n in nodes if isinstance(n.get("directoryListing"), dict) and n["directoryListing"].get("source") == "house_clerk_committee_list")
    house_placed = sum(1 for n in org_edges if str(n.get("placementMethod") or "") == "listed_under_committee_in_house_clerk_committee_list")
    house_missing = sum(
        1 for n in nodes
        if str(n.get("verificationFailure") or "") == "not_in_official_list"
        and isinstance(n.get("verificationFailureSource"), dict) and n["verificationFailureSource"].get("source") == "house_clerk_committee_list"
    )
    print("  House Clerk list     : {:,} committees and subcommittees listed; {:,} placements from it; {:,} curated names the list does not carry".format(
        house_listed, house_placed, house_missing))
    print("  placement evidenced  : {:,} of {:,} organisation edges ({:.1%}); {:,} checked and not listed; {:,} unreachable (parent has no page)".format(
        placed, len(org_edges), placed / len(org_edges) if org_edges else 0, placed_no, unreachable))
    # A capped Treasury line publishes below the figure the statement reported.
    # Each node says so in the panel; this is the total, which nothing showed.
    # Only the top-most capped node in a branch: a capped department and its
    # capped bureaus are the same dollars, and adding both overstates it ~4x.
    cap_nodes = cap_reported = cap_published = 0
    def walk_capped(node, inside):
        nonlocal cap_nodes, cap_reported, cap_published
        capped = str(node.get("cost_status") or "") == "scaled_official"
        if capped and not inside:
            line = node.get("rollup_total_amount")
            try:
                line = float(line)
            except (TypeError, ValueError):
                line = 0.0
            if line > 0:
                cap_nodes += 1
                cap_reported += line
                cap_published += amount_of(node) or 0.0
        for child in node.get("children", []) or []:
            if isinstance(child, dict):
                walk_capped(child, inside or capped)
    walk_capped(graph, False)
    if cap_reported:
        print("  Treasury lines capped: {:,} top-most nodes · ${:,.0f} reported vs ${:,.0f} published · {:.1%} shown, ${:,.0f} withheld".format(
            cap_nodes, cap_reported, cap_published, cap_published / cap_reported, cap_reported - cap_published))
    summary = graph.get("__budgetSummary") if isinstance(graph.get("__budgetSummary"), dict) else {}
    print("  anchor               : {} {}".format(
        summary.get("label") or "none",
        "(reused from a previous build)" if summary.get("reused_from_previous_build") else "",
    ).rstrip())

    print()
    if gate.failures:
        total = sum(len(v) for _, v in gate.failures)
        print("FAILED: {} check(s), {} violation(s) total".format(len(gate.failures), total))
        return 1
    print("PASSED: all checks clean")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
