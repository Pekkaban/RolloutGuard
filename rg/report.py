"""Produce a GitHub job summary and a standalone, offline release report."""

from html import escape
from rg.policy import SAMPLES, MAX_P95, MAX_ERROR_RATIO


def formatted(row):
    metrics = row["metrics"]
    count, errors, seconds = (metrics[k] for k in ("count", "errors", "p95"))
    ratio = f"{errors / count:.0%}" if count and errors is not None else "n/a"
    p95 = f"{seconds * 1000:.1f} ms" if seconds is not None else "n/a"
    return (row["profile"], str(row["observed_500"]), ratio, p95, row["reason"],
            row["action"], row["final"])


HEADERS = ("Drill", "HTTP 500", "Error rate", "p95", "Gate", "Action", "Live route")


def summary(rows):
    lines = ["## RolloutGuard / verified routes", "",
             "| " + " | ".join(HEADERS) + " |", "|" + "---|" * len(HEADERS)]
    lines += ["| " + " | ".join(formatted(row)) + " |" for row in rows]
    lines += ["", f"{SAMPLES} requests per drill. Limits: {MAX_ERROR_RATIO:.0%} errors, "
              f"{MAX_P95 * 1000:g} ms p95. Missing measurements block promotion.", ""]
    return "\n".join(lines)


STYLE = """
* {box-sizing:border-box}
body {margin:0;background:#101b2b;color:#f4f8ff;font:16px/1.55 system-ui,sans-serif}
main {max-width:1050px;margin:6vh auto;padding:28px}
header {display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
h1 {font-size:clamp(34px,6vw,64px);letter-spacing:-.045em;margin:.25em 0}
h2 {font-size:16px;text-transform:uppercase;letter-spacing:.1em;color:#acbed3}
small {font:14px monospace;color:#9bd6fd}
p {max-width:72ch;color:#bcc9da}
section {border-top:1px solid #41536a;margin-top:30px;padding-top:12px}
article {background:#19293f;padding:20px;border-radius:12px;margin:12px 0}
b {font-size:19px}
strong {color:#ffc28a;font:600 15px monospace}
.pass {color:#6de7bb}
.grid {display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:14px;margin:18px 0 4px}
label {display:block;color:#b4c6da;font-size:13px}
meter {display:block;width:100%;height:12px}
"""


def render(rows):
    cards = []
    for row in rows:
        profile, failures, ratio, p95, reason, action, final = map(escape, formatted(row))
        color = "pass" if reason == "pass" else "warn"
        value = row["metrics"]["p95"]
        bar = "" if value is None else (
            f'<meter min="0" max="500" high="250" optimum="0" value="{float(value)*1000}"></meter>'
        )
        cards.append(f"""<article>
          <header><b>{profile.capitalize()}</b><small>{escape(row['trial'])}</small>
          <strong class="{color}">{action.upper()} / {reason}</strong></header>
          <div class="grid">
          <div><label>HTTP 500 responses</label>{failures} / {SAMPLES}</div>
          <div><label>Prometheus errors</label>{ratio}</div>
          <div><label>p95 duration</label>{p95}{bar}</div>
          <div><label>Verified route</label>{final}</div>
          <div><label>Elapsed</label>{row['seconds']:.2f} s</div>
          </div></article>""")
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>RolloutGuard / release evidence</title><style>{STYLE}</style>
    <main><small>ROLLOUTGUARD / KIND + PROMETHEUS</small><h1>Release decisions</h1>
    <p>Each revision served {SAMPLES} synthetic orders. Promotion requires at most
    {MAX_ERROR_RATIO:.0%} errors, p95 at or below {MAX_P95*1000:g} ms and fresh telemetry.
    The probe verified the final route through the live Service.</p>
    <section><h2>Verified trials</h2>{''.join(cards)}</section>
    <p>HTTP 500 counts come from the client. Rates and latency come from Prometheus.
    Missing samples appear as n/a. Elapsed time includes routing and scrape waits.</p></main></html>"""


def replay(rows):
    """Re-evaluate one archived batch and reject incomplete or inconsistent evidence."""
    from rg.policy import decide
    from rg.release import DRILLS, verify

    if sorted(row["profile"] for row in rows) != sorted(DRILLS):
        raise ValueError("expected one trial per profile")
    for row in rows:
        reason = decide(row["metrics"])
        action = "promote" if reason == "pass" else "rollback"
        if reason != row["reason"] or action != row["action"]:
            raise ValueError("evidence disagrees with current policy")
        verify(row)
    return render(rows)


if __name__ == "__main__":
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description="Replay a RolloutGuard JSON report as HTML")
    parser.add_argument("results", type=Path)
    print(replay(json.loads(parser.parse_args().results.read_text())))
