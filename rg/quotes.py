"""Quote API with deterministic regressions limited to the bulk-order path."""

import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from time import perf_counter, sleep


class Quotes:
    bounds = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0)

    def __init__(self, slot, trial, profile):
        if slot not in ("stable", "candidate") or not re.fullmatch("[a-z0-9-]{1,40}", trial):
            raise ValueError("invalid identity")
        if profile not in {"healthy", "errors", "slow", "blind"}:
            raise ValueError("unknown fault profile")
        if slot == "stable" and profile != "healthy":
            raise ValueError("faults are only supported on the candidate")
        self.identity = {"slot": slot, "trial": trial}
        self.profile = profile
        self.lock = Lock()
        self.total = self.errors = 0
        self.elapsed = 0.0
        self.buckets = [0] * len(self.bounds)

    def quote(self, items):
        start = perf_counter()
        if items >= 50 and self.profile == "slow":
            sleep(0.36)
        failed = items >= 50 and self.profile == "errors"
        # v2 gives a 10% discount for bulk purchases. Amounts are in cents.
        price = 90 if self.identity["slot"] == "candidate" and items >= 50 else 100
        result = {"error": "pricing unavailable"} if failed else {"cents": items * price}
        duration = perf_counter() - start
        with self.lock:
            self.total += 1
            self.errors += int(failed)
            self.elapsed += duration
            for i, limit in enumerate(self.bounds):
                self.buckets[i] += int(duration <= limit)
        return (500 if failed else 200), {**self.identity, **result}

    def metrics(self):
        labels = ",".join(f'{key}="{val}"' for key, val in self.identity.items())
        name = "quote_duration_seconds"
        with self.lock:
            lines = [
                "# TYPE quote_errors_total counter",
                f"quote_errors_total{{{labels}}} {self.errors}",
                f"# TYPE {name} histogram",
            ]
            for limit, count in zip(self.bounds, self.buckets):
                lines.append(f'{name}_bucket{{{labels},le="{limit}"}} {count}')
            lines.extend([
                f'{name}_bucket{{{labels},le="+Inf"}} {self.total}',
                f"{name}_sum{{{labels}}} {self.elapsed}",
                f"{name}_count{{{labels}}} {self.total}",
            ])
        return "\n".join(lines) + "\n"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        app = self.server.quotes
        if self.path in ("/ready", "/version"):
            self.respond(200, app.identity)
        elif self.path == "/metrics":
            if app.profile == "blind":
                self.respond(503, {"error": "telemetry unavailable"})
            else:
                self.respond(200, app.metrics(), "text/plain; version=0.0.4")
        elif self.path in ("/quote?items=1", "/quote?items=50"):
            self.respond(*app.quote(int(self.path.split("=")[1])))
        else:
            self.respond(404, {"error": "try /quote?items=1 or /quote?items=50"})

    def respond(self, status, body, mime="application/json"):
        data = (json.dumps(body) if mime == "application/json" else body).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def server(addr, quotes):
    httpd = ThreadingHTTPServer(addr, Handler)
    httpd.quotes = quotes
    return httpd


if __name__ == "__main__":
    app = Quotes(os.environ["SLOT"], os.environ["TRIAL"], os.getenv("PROFILE", "healthy"))
    with server(("0.0.0.0", 8080), app) as httpd:
        print("Serving", app.identity, app.profile)
        httpd.serve_forever()
