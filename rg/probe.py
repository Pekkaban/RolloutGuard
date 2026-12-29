"""Run inside the cluster to exercise Service routing and query Prometheus."""

import json
import math
import re
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from rg.policy import SAMPLES, decide

LIVE = "http://live:8080"
PROM = "http://prometheus:9090/api/v1"


def get(url):
    try:
        response = urlopen(url, timeout=3)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, json.load(response)


def wait_for_route(base, slot, trial, timeout=30):
    deadline = time.monotonic() + timeout
    last = None
    streak = 0
    while time.monotonic() < deadline:
        try:
            code, last = get(base + "/version")
            if code == 200 and last == {"slot": slot, "trial": trial}:
                streak += 1
                if streak == 3:
                    return last
            else:
                streak = 0
        except (OSError, ValueError) as exc:
            last, streak = str(exc), 0
        time.sleep(0.25)
    raise RuntimeError(f"route did not settle on {slot}/{trial}, last response {last}")


def exercise(base, trial):
    failures = 0
    for i in range(SAMPLES):
        size = 50 if i % 5 == 4 else 1
        code, body = get(f"{base}/quote?items={size}")
        if (body.get("slot"), body.get("trial")) != ("candidate", trial):
            raise RuntimeError("traffic reached the wrong revision")
        if code == 500:
            failures += 1
        elif code != 200 or body.get("cents") != (4500 if size == 50 else 100):
            raise RuntimeError(f"unexpected quote {code} {body}")
    return failures


def queries(trial):
    if not re.fullmatch("[a-z0-9-]{1,40}", trial):
        raise ValueError("bad trial identifier")
    labels = '{job="quotes",slot="candidate",trial="' + trial + '"}'
    count = "quote_duration_seconds_count" + labels
    buckets = "quote_duration_seconds_bucket" + labels
    return {
        "up": 'up{job="quotes",instance="candidate:8080"}',
        "count": count,
        "errors": "quote_errors_total" + labels,
        "age": f"time() - timestamp({count})",
        "p95": f"histogram_quantile(0.95, {buckets})",
    }


def query(expression, when):
    params = urlencode({"query": expression, "time": when})
    status, body = get(f"{PROM}/query?{params}")
    if status != 200 or body["status"] != "success":
        raise RuntimeError(f"Prometheus query failed: {body}")
    rows = body["data"]["result"]
    if len(rows) != 1:
        return None
    value = float(rows[0]["value"][1])
    return value if math.isfinite(value) else None


def measure(trial, timeout=20):
    expressions = queries(trial)
    deadline = time.monotonic() + timeout
    while True:
        # One evaluation timestamp prevents mixing two different scrapes.
        now = time.time()
        values = {name: query(expr, now) for name, expr in expressions.items()}
        if values["count"] == SAMPLES and values["up"] == 1:
            return values
        if time.monotonic() >= deadline:
            return values
        time.sleep(0.75)


def main(action, slot, trial):
    if action == "route":
        return wait_for_route(LIVE, slot, trial)
    if action != "trial" or slot != "candidate":
        raise ValueError("expected route or trial")
    failures = exercise(LIVE, trial)
    values = measure(trial)
    return {"observed_500": failures, "metrics": values, "reason": decide(values)}


if __name__ == "__main__":
    print(json.dumps(main(*sys.argv[1:]), allow_nan=False))
