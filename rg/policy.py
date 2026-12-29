"""Pure release policy. All measurements refer to one bounded, isolated trial."""

import math

SAMPLES = 50
MAX_ERROR_RATIO = 0.02
MAX_P95 = 0.250
MAX_AGE = 5.0
SIGNALS = ("up", "age", "count", "errors", "p95")


def decide(values):
    """Return a reason code. Only 'pass' authorizes promotion."""
    for key in SIGNALS:
        value = values.get(key)
        if type(value) not in (float, int) or not math.isfinite(value):
            return "telemetry"
    if values["up"] != 1 or not 0 <= values["age"] <= MAX_AGE:
        return "telemetry"
    if values["count"] != SAMPLES:
        return "volume"
    errors = values["errors"]
    if not 0 <= errors <= SAMPLES or int(errors) != errors or values["p95"] < 0:
        return "telemetry"
    if errors / SAMPLES > MAX_ERROR_RATIO:
        return "errors"
    if values["p95"] > MAX_P95:
        return "latency"
    return "pass"
