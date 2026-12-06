"""The prose says what the update job's own record says about the 2026-11-16 scheduled run.

Four documents and a workflow comment once said that run "never fired" and that GitHub had dropped it. It ran: GitHub
created the `schedule` event ten hours after its cron time and the cycle finished clean (`data/audit/update_cycles.json`
holds the record, `trigger` `schedule`). These tests pin the fact the prose rests on, refuse the false sentence anywhere
except where it is quoted as the earlier mistake, and pin the registry numbers the texts cite, so a later edit cannot
bring the claim back or let the numbers drift from the registry.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROSE = ("CURATION.md", "CLAUDE.md", "HANDOFF.md", "docs/DEFINITION_OF_DONE.md", ".github/workflows/update_cycle.yml")

# a sentence that says the run did not happen or was dropped by GitHub
FALSE_CLAIMS = re.compile(
    r"never fired|did not fire|no scheduled event|GitHub dropped|GitHub had dropped|0 scheduled cycles counted"
    r"|did not run: GitHub|was due and did not run",
    re.IGNORECASE,
)
# a mention is allowed only where the text says it is the earlier, wrong wording
CORRECTION = re.compile(r"wrong|earlier version|earlier versions|an earlier|corrected", re.IGNORECASE)


def uncorrected_false_claims(text: str, window: int = 300) -> list[str]:
    """Every place the text says the 2026-11-16 run never happened, with no correction of that sentence beside it."""
    text = re.sub(r"\s+", " ", text)  # the prose is hard-wrapped; a phrase may span a line break
    found = []
    for match in FALSE_CLAIMS.finditer(text):
        around = text[max(0, match.start() - window): match.end() + window]
        if not CORRECTION.search(around):
            found.append(around.strip().replace("\n", " "))
    return found


class ScheduledRunFactTests(unittest.TestCase):
    def test_the_record_the_prose_cites_is_in_the_committed_cycle_log(self):
        cycles = json.loads((ROOT / "data" / "audit" / "update_cycles.json").read_text(encoding="utf-8"))
        scheduled = [c for c in cycles if c.get("trigger") == "schedule"]
        self.assertTrue(scheduled, "the 2026-11-16 scheduled cycle's record is in the tree the prose describes")
        first = scheduled[0]
        self.assertTrue(first["startedAt"].startswith("2026-11-16"), first["startedAt"])
        # created ten hours after its 09:17 UTC cron time
        self.assertGreaterEqual(first["startedAt"][11:13], "19")
        self.assertTrue(first["clean"])
        self.assertFalse(first["held"])

    def test_no_text_says_the_run_never_fired_unless_it_is_quoting_the_mistake(self):
        for name in PROSE:
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertEqual(uncorrected_false_claims(text), [], f"{name} says the 2026-11-16 run did not happen")

    def test_the_detector_flags_the_old_wording_and_passes_the_correction(self):
        old = "The 2026-11-16 scheduled update cycle never fired; a rehearsal on that day showed the change budget."
        self.assertEqual(len(uncorrected_false_claims(old)), 1)
        self.assertEqual(len(uncorrected_false_claims("The workflow fires on the 16th to 18th, because GitHub dropped the event of 2026-11-16.")), 1)
        corrected = "An earlier version of this paragraph said it never fired; that was wrong."
        self.assertEqual(uncorrected_false_claims(corrected), [])

    def test_the_texts_that_say_the_record_is_not_on_main_say_so_and_the_streak_rule_is_named(self):
        for name in ("CURATION.md", "CLAUDE.md", "HANDOFF.md", "docs/DEFINITION_OF_DONE.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("update/2026-11-16-43941153197", text, name)
            self.assertNotRegex(text, r"reached `main` only (when|by)", name)
        workflow = (ROOT / ".github" / "workflows" / "update_cycle.yml").read_text(encoding="utf-8")
        self.assertIn("about ten hours late", workflow)
        self.assertIn("only once a", workflow)


class RegistryNumbersTheProseCitesTests(unittest.TestCase):
    def test_the_statement_lag_and_margin_are_the_ones_the_texts_state(self):
        registry = json.loads((ROOT / "data" / "source_registry.json").read_text(encoding="utf-8"))
        row = next(r for r in registry["sources"] if r["id"] == "monthly_treasury_statement")
        self.assertEqual((row["cadence"]["lagDays"], row["cadence"]["overdueMarginDays"]), (15, 35))
        curation = (ROOT / "CURATION.md").read_text(encoding="utf-8")
        self.assertIn("`lagDays 15`, `overdueMarginDays 35`", curation)
        claude = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("registry lag is 15 days", claude)
        self.assertNotIn("its 20-day lag estimate fell after the 16th", claude)


if __name__ == "__main__":
    unittest.main()
