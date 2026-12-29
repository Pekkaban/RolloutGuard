import json
import subprocess
import unittest
from unittest.mock import Mock, patch

from rg.policy import SIGNALS, decide
from rg.probe import measure, queries, query
from rg.release import Cluster, release, verify
from rg.report import render, summary

GOOD = dict(count=50, errors=0, p95=0.01, up=1, age=0.5)


class PolicyTests(unittest.TestCase):
    def test_inclusive_limits(self):
        self.assertEqual(decide(dict(GOOD, errors=1, p95=0.25, age=5)), "pass")

    def test_each_signal_is_required_and_finite(self):
        for name in SIGNALS:
            for value in (None, float("nan"), float("inf"), True, "0"):
                with self.subTest(name=name, value=value):
                    self.assertEqual(decide({**GOOD, name: value}), "telemetry")

    def test_rejects_wrong_volume(self):
        for count in (0, 49, 51):
            self.assertEqual(decide(dict(GOOD, count=count)), "volume")

    def test_bad_counters_and_unhealthy_target(self):
        for changes in (dict(age=-1), dict(age=6), dict(up=0), dict(errors=-1),
                        dict(errors=51), dict(errors=0.5), dict(p95=-0.1)):
            self.assertEqual(decide({**GOOD, **changes}), "telemetry")

    def test_concrete_regressions(self):
        self.assertEqual(decide(dict(GOOD, errors=2)), "errors")
        self.assertEqual(decide(dict(GOOD, p95=0.251)), "latency")


class PrometheusTests(unittest.TestCase):
    def test_queries_scope_each_measurement(self):
        for key, expr in queries("new-123").items():
            if key != "up":
                self.assertIn('trial="new-123"', expr)
        with self.assertRaises(ValueError):
            queries('unknown"')

    @patch("rg.probe.get")
    def test_empty_ambiguous_or_nan_is_missing(self, get):
        for rows in ([], [{}, {}], [{"value": [0, "NaN"]}]):
            get.return_value = 200, {"status": "success", "data": {"result": rows}}
            self.assertIsNone(query("up", 1))

    @patch("rg.probe.query")
    def test_single_time_per_snapshot(self, query):
        query.side_effect = [1, 50, 0, 0.1, 0.02]
        self.assertEqual(decide(measure("new")), "pass")
        self.assertEqual(len({call.args[1] for call in query.call_args_list}), 1)


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.cluster = Mock()
        self.cluster.switch.side_effect = lambda slot, trial: {"slot": slot, "trial": trial}

    def test_context_guard(self):
        with self.assertRaises(ValueError):
            Cluster("production")

    def test_success(self):
        self.cluster.probe.side_effect = [
            dict(metrics=GOOD, reason="pass", observed_500=0),
            dict(slot="candidate", trial="test"),
        ]
        row = release(self.cluster, "healthy", "test")
        verify(row)
        self.assertEqual(row["action"], "promote")
        self.assertIn("candidate", summary([row]))
        self.assertIn("PROMOTE", render([row]))
        json.dumps(row, allow_nan=False)

    def test_regression_restores_stable(self):
        self.cluster.probe.return_value = dict(metrics=dict(GOOD, errors=10),
                                               reason="errors", observed_500=10)
        row = release(self.cluster, "errors", "test")
        verify(row)
        self.cluster.switch.assert_called_with("stable", "baseline")
        self.assertEqual(row["action"], "rollback")

    def test_outage_rolls_back_and_fails_ci(self):
        self.cluster.probe.side_effect = subprocess.TimeoutExpired(["probe"], 1)
        with self.assertRaises(subprocess.TimeoutExpired):
            release(self.cluster, "healthy", "test")
        self.cluster.switch.assert_called_with("stable", "baseline")

    def test_client_and_metrics_disagree(self):
        self.cluster.probe.return_value = dict(metrics=GOOD, reason="pass", observed_500=10)
        with self.assertRaises(RuntimeError):
            release(self.cluster, "errors", "test")
        self.cluster.switch.assert_called_with("stable", "baseline")

    def test_wrong_rollback_reason_is_not_success(self):
        with self.assertRaises(RuntimeError):
            verify(dict(profile="slow", final="stable", reason="telemetry"))

    def test_metrics_loss_is_not_zero_errors(self):
        metrics = {**dict.fromkeys(SIGNALS), "up": 0}
        self.cluster.probe.return_value = dict(metrics=metrics, reason="telemetry", observed_500=0)
        row = release(self.cluster, "blind", "test")
        verify(row)
        self.assertIn("n/a", render([row]))
        self.assertEqual(row["final"], "stable")
