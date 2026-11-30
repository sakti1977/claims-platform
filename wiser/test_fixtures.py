"""Runs every synthetic claim in fixtures/wiser_claims.json through check_claim."""
import json
import unittest
from datetime import date
from pathlib import Path

from claim_check import Claim, ClaimLine, check_claim
from utn import ClaimFormat

FIXTURES = Path(__file__).parent / "fixtures" / "wiser_claims.json"
FORMATS = {f.value: f for f in ClaimFormat}


def _date(value):
    return date.fromisoformat(value) if value else None


def load_cases():
    return json.loads(FIXTURES.read_text())["cases"]


def build_claim(raw):
    return Claim(
        claim_format=FORMATS[raw["claim_format"]],
        state=raw["state"],
        lines=tuple(ClaimLine(l["hcpcs"], _date(l["dos"])) for l in raw["lines"]),
        diagnoses=frozenset(raw["diagnoses"]),
        utns=tuple(raw["utns"]),
        decision_date=_date(raw["decision_date"]),
    )


class FixtureTests(unittest.TestCase):
    def test_every_fixture(self):
        for case in load_cases():
            with self.subTest(case=case["id"]):
                exp = case["expected"]
                result = check_claim(build_claim(case["claim"]))
                self.assertEqual(result.verdict.value, exp["verdict"], result.issues)
                self.assertEqual(result.utn_required, exp["utn_required"], result.issues)
                for fragment in exp.get("issues_contain", []):
                    self.assertTrue(
                        any(fragment in issue for issue in result.issues),
                        f"expected an issue containing {fragment!r}, got {result.issues}",
                    )

    def test_fixture_ids_unique(self):
        ids = [c["id"] for c in load_cases()]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_verdict_is_exercised(self):
        verdicts = {c["expected"]["verdict"] for c in load_cases()}
        self.assertEqual(verdicts, {"ready", "needs_review", "blocked"})

    def test_every_claim_format_is_exercised(self):
        formats = {c["claim"]["claim_format"] for c in load_cases()}
        self.assertEqual(formats, set(FORMATS))


if __name__ == "__main__":
    unittest.main()
