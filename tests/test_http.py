import unittest
from threading import Thread
from urllib.request import urlopen

from rg.probe import exercise, get, wait_for_route
from rg.quotes import Quotes, server


class HTTPTests(unittest.TestCase):
    def start(self, profile):
        service = server(("127.0.0.1", 0), Quotes("candidate", "trial", profile))
        thread = Thread(target=service.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.addCleanup(service.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(service.shutdown)
        return f"http://127.0.0.1:{service.server_port}"

    def test_healthy_and_histogram(self):
        url = self.start("healthy")
        self.assertEqual(wait_for_route(url, "candidate", "trial")["slot"], "candidate")
        self.assertEqual(exercise(url, "trial"), 0)
        with urlopen(url + "/metrics", timeout=2) as response:
            metrics = response.read().decode()
        self.assertIn('quote_duration_seconds_count{slot="candidate",trial="trial"} 50', metrics)
        self.assertIn('le="+Inf"} 50', metrics)

    def test_readiness_misses_partial_failure(self):
        url = self.start("errors")
        self.assertEqual(get(url + "/ready")[0], 200)
        self.assertEqual(exercise(url, "trial"), 10)
        with urlopen(url + "/metrics", timeout=2) as response:
            self.assertIn('quote_errors_total{slot="candidate",trial="trial"} 10',
                          response.read().decode())

    def test_slow_bulk_order(self):
        url = self.start("slow")
        self.assertEqual(get(url + "/quote?items=50")[1]["cents"], 4500)
        with urlopen(url + "/metrics", timeout=2) as response:
            self.assertIn('le="0.25"} 0', response.read().decode())

    def test_metrics_only_outage(self):
        url = self.start("blind")
        self.assertEqual(get(url + "/ready")[0], 200)
        self.assertEqual(get(url + "/metrics")[0], 503)

    def test_route_mismatch(self):
        with self.assertRaises(RuntimeError):
            exercise(self.start("healthy"), "previous")

    def test_baseline_cannot_inject_faults(self):
        with self.assertRaises(ValueError):
            Quotes("stable", "baseline", "slow")
