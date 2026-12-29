# RolloutGuard

[![Kubernetes drills](https://github.com/Pekkaban/RolloutGuard/actions/workflows/ci.yml/badge.svg)](https://github.com/Pekkaban/RolloutGuard/actions/workflows/ci.yml)
[![GitLab CI](https://gitlab.com/zhantore2004year/rolloutguard/badges/main/pipeline.svg)](https://gitlab.com/zhantore2004year/rolloutguard/-/pipelines)

**Can a release be ready and still break checkout?** In this Kubernetes lab, v2 discounts bulk orders. Its readiness probe stays green even if every fifth request fails. RolloutGuard measures what happens after traffic moves, then keeps v2 or restores v1 and verifies the route over HTTP.

[GitHub](https://github.com/Pekkaban/RolloutGuard) · [GitLab](https://gitlab.com/zhantore2004year/rolloutguard) · [Release policy](rg/policy.py) · [Alert rules](monitoring/rules.yml)

[![Three rollbacks and one promotion. Errors reached 20%, the slow trial reached 437.5 ms p95 and the healthy trial reached 9.5 ms.](docs/decisions.svg)](https://github.com/Pekkaban/RolloutGuard/actions/runs/52575814615)

Measured in [GitHub Actions run 1](https://github.com/Pekkaban/RolloutGuard/actions/runs/52575814615) · [Raw observations](docs/trials.json) · [Prometheus rule tests](https://gitlab.com/zhantore2004year/rolloutguard/-/pipelines/3261003432)

The slow trial returned **zero HTTP errors**. It still triggered a rollback because the estimated p95 reached **437.5 ms**. Readiness and error rate alone would have missed it.

## Replay the evidence without a cluster

From a checkout, run `python3 -m rg.report docs/trials.json > report.html` and open `report.html` locally. This replays the recorded observations using the current policy. To measure a fresh deployment, follow the cluster instructions below.

## Four releases, one experiment

Each trial sends 40 single-item orders and 10 bulk orders through the same ClusterIP. The fault is configured before the rollout. The policy sees only measurements. The test harness checks the expected decision and the final route separately.

| Profile | What breaks | Expected gate result | Verified destination |
|---|---|---|---|
| errors | Bulk pricing returns HTTP 500 | Roll back on 20% errors | stable |
| slow | Bulk pricing waits 360 ms | Roll back on p95 above 250 ms | stable |
| blind | The metrics endpoint returns HTTP 503 | Roll back on missing telemetry | stable |
| healthy | No fault | Promote after all checks pass | candidate |

A green workflow requires the right rollback reason every time. Rejecting all releases would fail the healthy trial.

```mermaid
flowchart TD
  R["CI runner"] -->|patch selector| S["Service live"]
  C["In-cluster client"] -->|50 orders| S
  S -->|before release or after rollback| B["Stable v1"]
  S -->|during trial or after promotion| G["Candidate v2"]
  P["Prometheus"] -->|scrape| B
  P -->|scrape| G
  C -->|query trial metrics| P
  C -->|evidence| R
```

## Run it

Use a Linux shell with Docker, kind, kubectl, Bash and Python 3.12. The Python code uses the standard library.

```bash
git clone https://github.com/Pekkaban/RolloutGuard.git
cd RolloutGuard
python3 -m unittest discover -s tests -v
bash scripts/demo.sh
```

The script builds the image and creates a uniquely named kind cluster with its own temporary kubeconfig. It deploys the two slots, the live Service and Prometheus. On exit it deletes the cluster it created. The local Docker image remains available. The lab needs no cloud account or registry push credentials.

Open `reports/index.html` in a browser. The raw decisions are in `reports/results.json`. GitHub Actions also writes a job summary and retains the report bundle as **release-evidence** for 14 days. GitLab CI runs the Python suite and tests the alert rules with promtool.

## How a decision works

1. Set the live selector to stable. Deploy one candidate with a fresh trial label. Switch the live selector and wait for three consecutive HTTP responses from that revision.
2. Send a fixed batch. Check the price and the serving revision on every response. Only quote requests enter the histogram. Health and routing checks do not count.
3. Query Prometheus at one timestamp, retrying incomplete scrapes for up to 20 seconds. Require a healthy target, a sample at most five seconds old, exactly 50 observations, at most 2% HTTP errors and a p95 of at most 250 ms. Cross-check the error count against the client.
4. Keep the candidate on success. Otherwise switch back to stable. A probe exception also attempts rollback and fails CI. Confirm the resulting route through the live Service, independent of the selector value.

## Inspect a running cluster

Run `KEEP_CLUSTER=1 bash scripts/demo.sh`. Copy the printed KUBECONFIG export into your shell, then run:

```bash
kubectl -n rolloutguard get deployments,svc,pods
kubectl -n rolloutguard port-forward service/prometheus 9090:9090
```

Open [Prometheus](http://localhost:9090) and select a range covering the whole experiment. Inspect these expressions in graph mode.

```promql
up{job="quotes"}
quote_errors_total / quote_duration_seconds_count
histogram_quantile(0.95, quote_duration_seconds_bucket{slot="candidate"})
ALERTS{alertstate="firing"}
```

Inspect the raw alerts under **Alerts**. Rules evaluate once per second. Short trials can finish before an alert fires. The release decision queries the metrics directly. When finished, stop port forwarding, run the printed kind deletion command, then unset KUBECONFIG in that shell.

## Boundaries and debugging

- This is blue/green switching in a disposable cluster. The candidate receives all synthetic traffic during its trial. It is not a weighted production canary.
- One image contains two pricing behaviors, selected by slot. Each trial uses one fresh candidate process. Per-trial cumulative histograms are appropriate here. Long-running multi-replica services need windowed rates, bounded labels and aggregation across replicas.
- The p95 is a histogram estimate of server-side quote processing time. The client checks response content separately. Missing data is never treated as zero latency.
- If routing stalls, compare `kubectl -n rolloutguard get endpointslices` with the pod labels. If telemetry is missing, inspect **Status → Target health** and the candidate trial label. A runner crash or an unreachable Kubernetes API can prevent cleanup or rollback. No production resources are involved.
