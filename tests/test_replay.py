import json
import unittest
from pathlib import Path

from rg.report import replay


class ReplayTests(unittest.TestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[1] / "docs" / "trials.json"
        self.rows = json.loads(source.read_text())

    def test_archived_run_matches_release_policy(self):
        html = replay(self.rows)
        self.assertEqual(html.count("ROLLBACK /"), 3)
        self.assertEqual(html.count("PROMOTE /"), 1)

    def test_missing_trial_is_rejected(self):
        with self.assertRaises(ValueError):
            replay(self.rows[1:])

    def test_tampered_decision_is_rejected(self):
        self.rows[0]["action"] = "promote"
        with self.assertRaises(ValueError):
            replay(self.rows)
