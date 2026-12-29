"""Control the isolated Service from the runner. Workloads get no API token."""

import argparse
import json
import os
import subprocess
import time
import uuid
from pathlib import Path

from rg.policy import SAMPLES, decide

# Expectations are checked after routing, never passed to the gate.
DRILLS = {"errors": "errors", "slow": "latency", "blind": "telemetry", "healthy": "pass"}


class Cluster:
    def __init__(self, context):
        if not context.startswith("kind-rolloutguard-"):
            raise ValueError("only ephemeral RolloutGuard kind clusters are supported")
        self.command = ["kubectl", "--context", context, "-n", "rolloutguard"]

    def run(self, *args):
        return subprocess.check_output([*self.command, *args], text=True, timeout=100)

    def install(self, profile, trial):
        self.run("set", "env", "deployment/candidate", f"PROFILE={profile}", f"TRIAL={trial}")
        self.run("rollout", "status", "deployment/candidate", "--timeout=80s")

    def probe(self, action, slot, trial):
        output = self.run("exec", "deployment/stable", "--", "python", "-m", "rg.probe",
                          action, slot, trial)
        return json.loads(output)

    def switch(self, slot, trial):
        # Service and namespace are disposable and owned exclusively by this run.
        patch = {"spec": {"selector": {"slot": slot}}}
        self.run("patch", "service/live", "--type=merge", "-p", json.dumps(patch))
        return self.probe("route", slot, trial)


def release(cluster, profile, trial):
    cluster.switch("stable", "baseline")
    cluster.install(profile, trial)
    accepted = False
    started = time.monotonic()
    try:
        cluster.switch("candidate", trial)
        result = cluster.probe("trial", "candidate", trial)
        reason = decide(result["metrics"])
        if reason != result["reason"]:
            raise RuntimeError("policy versions disagree")
        if reason == "pass":
            if result["observed_500"] != result["metrics"]["errors"]:
                raise RuntimeError("client and Prometheus disagree")
            final = cluster.probe("route", "candidate", trial)
            accepted = True
    finally:
        # A failed probe, malformed response or interrupted check must restore v1.
        if not accepted:
            final = cluster.switch("stable", "baseline")
    return {**result, "profile": profile, "trial": trial, "final": final["slot"],
            "action": "promote" if accepted else "rollback",
            "seconds": round(time.monotonic() - started, 2)}


def verify(row):
    profile = row["profile"]
    expected = DRILLS[profile]
    final = "candidate" if expected == "pass" else "stable"
    if row["reason"] != expected or row["final"] != final:
        raise RuntimeError(f"unexpected decision or route: {row}")
    if row["observed_500"] != (SAMPLES // 5 if profile == "errors" else 0):
        raise RuntimeError("client did not observe the expected fault")
    if profile == "blind":
        if row["metrics"]["up"] != 0 or row["metrics"]["count"] is not None:
            raise RuntimeError("expected an actual failed scrape")
    elif row["metrics"]["errors"] != row["observed_500"]:
        raise RuntimeError("Prometheus and client disagree on the error count")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--context", required=True)
    args = parser.parse_args()
    cluster = Cluster(args.context)
    output = Path("reports")
    output.mkdir(exist_ok=True)
    rows = []
    for profile in DRILLS:
        trial = uuid.uuid4().hex[:12]
        print(f"Deploying {profile} revision {trial}", flush=True)
        row = release(cluster, profile, trial)
        rows.append(row)
        print("RESULT " + json.dumps(row, sort_keys=True), flush=True)
        (output / "results.json").write_text(json.dumps(rows, indent=2) + "\n")
        verify(row)
    from rg.report import render, summary
    (output / "index.html").write_text(render(rows))
    md = summary(rows)
    (output / "summary.md").write_text(md)
    print(md)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as dest:
            dest.write(md)


if __name__ == "__main__":
    main()
