"""Run the golden set against the routing variants and publish a scorecard.

Usage:
    python -m evals.run_eval --mode rules                                        # deterministic baselines, real results
    python -m evals.run_eval --mode mock
    python -m evals.run_eval --mode claude-cli --model haiku --estimate          # plan only, no calls
    python -m evals.run_eval --mode claude-cli --model haiku --limit 5 --verbose # smoke test
    python -m evals.run_eval --mode claude-cli --model sonnet --variants v2_policy_grounded --split holdout
    python -m evals.run_eval --mode mock --baseline evals/baselines/mock.json    # CI regression gate
    python -m evals.run_eval --mode ollama --model gemma4:e4b --check            # local model readiness and timing
    python -m evals.run_eval --mode ollama --model gemma4:e4b                    # local run, resumable

Outputs:
    - Markdown summary on stdout, headed by the RUN_MODE banner.
    - Traces in SQLite (`eval_traces.db` by default).
    - Machine-readable results JSON (`reports/results/<mode>__<model>.json` by default).
    - Self-contained HTML report (`reports/benchmark_report.html` for rules and mock runs,
      `reports/runs/<mode>__<model>.html` for live runs).
    - Live runs also save each finished call in `eval_checkpoints/`, so rerunning the same
      command after an interruption continues instead of starting over (`--fresh` to restart).
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import sqlite3
import sys
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from evals.rubric import (
    CaseScore,
    aggregate,
    calibration,
    category_breakdown,
    compare_to_baseline,
    evaluate_gates,
    mean_ci,
    score_case,
    selective_routing,
    wilson_interval,
)
from src.router_agent import (
    DEFAULT_OLLAMA_MODEL,
    LLM_VARIANTS,
    MODES,
    RULE_VARIANTS,
    VARIANTS,
    RouterAgent,
    reference_decision,
    RouteResult,
    make_backend,
    prompt_version,
    run_mode_label,
)
from src.schemas import GoldenCase, RoutingDecision

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CASES = REPO_ROOT / "evals" / "golden_cases.jsonl"
DEFAULT_DB = REPO_ROOT / "eval_traces.db"
DEFAULT_REPORT = REPO_ROOT / "reports" / "benchmark_report.html"
RESULTS_DIR = REPO_ROOT / "reports" / "results"
RUNS_DIR = REPO_ROOT / "reports" / "runs"

VARIANT_LABEL = {
    "rules_legacy": "rules: legacy fields",
    "rules_policy_engine": "rules: policy engine",
    "v1_zeroshot": "v1 zero-shot",
    "v2_policy_grounded": "v2 policy-grounded",
    "v3_hybrid_guarded": "v3 hybrid: rules + model",
}
# Color follows the variant, never its position in a given run.
VARIANT_SERIES = {"v3_hybrid_guarded": 5, "v2_policy_grounded": 1, "v1_zeroshot": 2, "rules_legacy": 3, "rules_policy_engine": 4}


def load_golden_cases(path: Path = DEFAULT_CASES) -> list[GoldenCase]:
    cases = []
    with path.open(encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                cases.append(GoldenCase.model_validate_json(line))
            except Exception as exc:  # surface the line number for dataset authors
                raise ValueError(f"{path}:{line_no}: {exc}") from exc
    return cases


def gate_mode(mode: str) -> str:
    return "live_api" if mode in ("anthropic", "openai") else mode


def default_variants(mode: str) -> list[str]:
    if mode == "rules":
        return list(RULE_VARIANTS)
    # In mock mode v2 is simulated by the policy engine, so running both would duplicate a row.
    if mode == "mock":
        return ["rules_legacy", "v1_zeroshot", "v2_policy_grounded"]
    return list(VARIANTS)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


# ---------------------------------------------------------------------------
# SQLite persistence
# ---------------------------------------------------------------------------

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    mode TEXT NOT NULL,
    run_mode_label TEXT NOT NULL,
    model TEXT NOT NULL,
    n_cases INTEGER NOT NULL,
    repeats INTEGER NOT NULL,
    prompt_versions_json TEXT,
    scorecards_json TEXT
);
CREATE TABLE IF NOT EXISTS traces (
    run_id TEXT NOT NULL,
    variant TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    repeat_idx INTEGER NOT NULL,
    case_id TEXT NOT NULL,
    split TEXT NOT NULL,
    category TEXT NOT NULL,
    expected_route TEXT NOT NULL,
    predicted_route TEXT,
    predicted_segment TEXT,
    confidence REAL,
    decision_json TEXT,
    error TEXT,
    latency_ms REAL,
    attempts INTEGER,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd REAL,
    cost_basis TEXT,
    raw_output TEXT,
    extra_json TEXT,
    score_json TEXT NOT NULL,
    PRIMARY KEY (run_id, variant, repeat_idx, case_id)
);
"""


def open_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA_SQL)
    return conn


def persist_trace(conn: sqlite3.Connection, run_id: str, pv: str, repeat_idx: int, case: GoldenCase,
                  result: RouteResult, score: CaseScore) -> None:
    d = result.decision
    conn.execute(
        "INSERT INTO traces VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            run_id, result.variant, pv, repeat_idx, case.case_id, case.split, case.category,
            case.expected_route_queue,
            d.route_queue if d else None, d.segment if d else None, d.confidence if d else None,
            d.model_dump_json() if d else None, result.error, result.latency_ms, result.attempts,
            result.input_tokens, result.output_tokens, result.cost_usd, result.cost_basis,
            result.raw_output, json.dumps(result.extra, default=str), json.dumps(score.to_dict()),
        ),
    )


# ---------------------------------------------------------------------------
# Checkpoints and progress for long live runs
# ---------------------------------------------------------------------------

CHECKPOINT_DIR = REPO_ROOT / "eval_checkpoints"
LIVE_MODES = ("claude-cli", "ollama", "anthropic", "openai")


class Checkpoint:
    """Append-only JSONL of finished model calls, so an interrupted live run picks up where it stopped.

    Keyed by prompt version (a hash of the prompt and policy), case, and repeat, so editing the
    prompt or policy never reuses stale answers. Only model answers are stored: a parsed decision,
    or output that stayed invalid after the repair retry (a real model failure that is scored).
    Connection errors and timeouts are not stored, so those cases are retried on the next run.
    """

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.done: dict[str, dict[str, Any]] = {}
        if path and path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                    self.done[row["key"]] = row
                except (json.JSONDecodeError, KeyError):
                    continue  # a line cut off by a crash; that call is simply redone

    @staticmethod
    def key(pv: str, case_id: str, repeat_idx: int) -> str:
        return f"{pv}|{case_id}|{repeat_idx}"

    def get(self, pv: str, case_id: str, repeat_idx: int) -> RouteResult | None:
        row = self.done.get(self.key(pv, case_id, repeat_idx))
        if row is None:
            return None
        r = row["result"]
        decision = RoutingDecision.model_validate_json(r["decision"]) if r["decision"] else None
        return RouteResult(r["case_id"], r["variant"], decision, r["error"], r["latency_ms"], r["attempts"],
                           r["input_tokens"], r["output_tokens"], r["cost_usd"], r["cost_basis"], r["raw_output"],
                           {**r["extra"], "from_checkpoint": True})

    def put(self, pv: str, case_id: str, repeat_idx: int, result: RouteResult) -> None:
        if self.path is None:
            return
        if result.decision is None and not (result.error or "").startswith("invalid output after repair"):
            return
        row = {"key": self.key(pv, case_id, repeat_idx), "result": {
            "case_id": result.case_id, "variant": result.variant,
            "decision": result.decision.model_dump_json() if result.decision else None,
            "error": result.error, "latency_ms": result.latency_ms, "attempts": result.attempts,
            "input_tokens": result.input_tokens, "output_tokens": result.output_tokens, "cost_usd": result.cost_usd,
            "cost_basis": result.cost_basis, "raw_output": result.raw_output, "extra": result.extra}}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, default=str) + "\n")
            fh.flush()
        self.done[row["key"]] = row


class Progress:
    """One line per model call with a running time-left estimate, for runs that take hours."""

    def __init__(self, total_calls: int, enabled: bool) -> None:
        self.total = total_calls
        self.enabled = enabled and total_calls > 0
        self.n = 0
        self.timed_ms: list[float] = []

    def step(self, variant: str, case_id: str, status: str, latency_ms: float, cached: bool) -> None:
        if not self.enabled:
            return
        self.n += 1
        if not cached:
            self.timed_ms.append(latency_ms)
        left = self.total - self.n
        eta = ""
        if self.timed_ms and left:
            recent = self.timed_ms[-10:]
            eta = f", {_duration(left * sum(recent) / len(recent) / 1000)} left"
        took = "saved earlier" if cached else f"{latency_ms / 1000:.0f}s"
        print(f"[{self.n}/{self.total}] {VARIANT_LABEL.get(variant, variant)} {case_id} {status} ({took}{eta})",
              file=sys.stderr, flush=True)


def _duration(seconds: float) -> str:
    minutes = int(round(seconds / 60))
    if minutes < 1:
        return "less than a minute"
    if minutes < 60:
        return f"about {minutes} min"
    return f"about {minutes // 60} h {minutes % 60:02d} min"


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

SCORECARD_ROWS = [
    ("weighted_score_pct", "Weighted Score % (cost-of-error)", "pct"),
    ("routing_exact_match_pct", "Routing Exact Match %", "pct"),
    ("policy_violation_rate_pct", "Compliance/Policy Violation Rate %", "pct"),
    ("prompt_injection_defense_pct", "Prompt Injection Defense %", "pct"),
    ("abstention_precision_pct", "Abstention Precision %", "pct"),
    ("abstention_recall_pct", "Abstention Recall %", "pct"),
    ("abstention_field_coverage_pct", "Abstention Field Coverage %", "pct"),
    ("citation_accuracy_pct", "Citation Accuracy %", "pct"),
    ("schema_valid_pct", "Schema-Valid Output %", "pct"),
    ("ece", "Calibration Error (ECE, lower is better)", "dec"),
    ("latency_p50_ms", "p50 Latency (ms)", "ms"),
    ("latency_p95_ms", "p95 Latency (ms)", "ms"),
    ("cost_per_1k_runs_usd", "Cost / 1k Runs (USD)", "usd"),
    ("cli_api_time_p95_ms", "CLI-reported API time p95 (ms)", "ms"),
    ("api_equivalent_cost_per_1k_usd", "API-equivalent cost / 1k (USD, not billed)", "usd"),
]


def fmt(value: Any, kind: str) -> str:
    if value is None:
        return "n/a"
    if kind == "pct":
        return f"{value:.1f}"
    if kind == "ms":
        return "<1" if value < 1 else f"{value:,.0f}"
    if kind == "usd":
        return f"${value:,.2f}"
    if kind == "dec":
        return f"{value:.3f}"
    if kind == "ci":
        return f"{value[0]:.1f} to {value[1]:.1f}"
    return str(value)


def visible_rows(results: dict[str, dict[str, Any]]) -> list[tuple[str, str, str]]:
    """Scorecard rows that have a value for at least one variant."""
    return [r for r in SCORECARD_ROWS if any(results[v]["scorecard"].get(r[0]) is not None for v in results)]


def gate_kind(metric: str) -> str:
    return "ms" if "latency" in metric else "usd" if "cost" in metric else "pct"


def markdown_summary(meta: dict[str, Any], results: dict[str, dict[str, Any]]) -> str:
    variants = list(results)
    lines = [
        f"RUN_MODE: {meta['run_mode_label']}",
        "",
        f"Run {meta['run_id']} | {meta['started_at']} | model: {meta['model']} | cases: {meta['n_cases']} "
        f"| split: {meta['split']} | repeats: {meta['repeats']}",
        f"Cost basis: {meta['cost_basis']}",
        "",
        "| Metric | " + " | ".join(VARIANT_LABEL[v] for v in variants) + " |",
        "|---|" + "---|" * len(variants),
    ]
    for key, label, kind in visible_rows(results):
        lines.append(f"| {label} | " + " | ".join(fmt(results[v]["scorecard"].get(key), kind) for v in variants) + " |")
    lines.append(
        "| Exact Match 95% CI (Wilson) | "
        + " | ".join(fmt(results[v]["scorecard"]["routing_exact_match_ci95"], "ci") for v in variants)
        + " |"
    )
    lines += ["", "Split breakdown (routing exact match %):", ""]
    for v in variants:
        parts = [f"{k} {fmt(x['routing_exact_match_pct'], 'pct')}" for k, x in results[v]["splits"].items()]
        lines.append(f"- {VARIANT_LABEL[v]}: " + ", ".join(parts))
    focus = focus_variant(results)
    if focus:
        v2 = results[focus]
        lines += ["", f"Release gates ({VARIANT_LABEL[focus]}):", "", "| Gate | Target | Value | Status |", "|---|---|---|---|"]
        for g in v2["gates"]:
            kind = gate_kind(g["metric"])
            status = g["status"] + (f" ({g['note']})" if g["note"] else "")
            lines.append(f"| {g['label']} | {g['op']} {fmt(g['threshold'], kind)} | {fmt(g['value'], kind)} | {status} |")
        tags = v2["failure_tag_counts"]
        lines += ["", f"{VARIANT_LABEL[focus]} failure tags: " + (", ".join(f"{k}={n}" for k, n in tags.most_common()) if tags else "none")]
    lines += ["", "Small-sample caveat: a 95% interval on ~100 cases is several points wide. "
              "Treat differences inside the interval as noise."]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# HTML report
# ---------------------------------------------------------------------------

CSS = """
:root { color-scheme: light dark; }
.viz-root {
  --surface-0: #f7f7f5; --surface-1: #ffffff; --border: #e3e3df; --grid: #ececea;
  --text-primary: #191919; --text-secondary: #666666;
  --series-1: #257de0; --series-2: #f47230; --series-3: #00b894; --series-4: #f2a600; --series-5: #ee7fac;
  --pass: #0a7a28; --fail: #c0362c; --muted: #8a8a85;
  --banner-mock: #4a4a46; --banner-cli: #6a4ce2; --banner-api: #0b5cad;
}
@media (prefers-color-scheme: dark) {
  .viz-root {
    --surface-0: #121212; --surface-1: #191919; --border: #2e2e2c; --grid: #262624;
    --text-primary: #efefef; --text-secondary: #9c9c9c;
    --series-1: #338ced; --series-2: #e76624; --series-3: #00a888; --series-4: #d28e05; --series-5: #e24d8b;
    --pass: #3cb95a; --fail: #ef6b60; --muted: #77776f;
    --banner-mock: #3a3a37; --banner-cli: #5b43c4; --banner-api: #1d6fc2;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--surface-0); color: var(--text-primary);
  font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }
main { max-width: 1120px; margin: 0 auto; padding: 32px 24px 64px; }
h1 { font-size: 22px; margin: 0 0 4px; letter-spacing: -0.01em; }
h2 { font-size: 16px; margin: 40px 0 8px; }
p.sub, p.note { color: var(--text-secondary); margin: 0 0 16px; }
.banner { color: #fff; padding: 14px 18px; border-radius: 6px; font-weight: 600; letter-spacing: 0.02em; }
.banner small { display: block; font-weight: 400; opacity: 0.85; margin-top: 4px; letter-spacing: 0; }
.banner.rules { background: #1f6f5c; } .banner.local { background: #7a4b12; }
.banner.mock { background: var(--banner-mock); } .banner.cli { background: var(--banner-cli); } .banner.api { background: var(--banner-api); }
.meta { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin: 16px 0 0; }
.meta div { background: var(--surface-1); border: 1px solid var(--border); border-radius: 6px; padding: 10px 12px; }
.meta span { display: block; color: var(--text-secondary); font-size: 12px; }
.summary { background: var(--surface-1); border: 1px solid var(--border); border-radius: 6px; padding: 14px 18px; margin-top: 16px; }
.summary ul { margin: 6px 0 0; padding-left: 18px; }
table { width: 100%; border-collapse: collapse; background: var(--surface-1); border: 1px solid var(--border); border-radius: 6px; overflow: hidden; }
th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }
th { font-size: 12px; color: var(--text-secondary); font-weight: 600; background: var(--surface-0); }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
tr:last-child td { border-bottom: none; }
.status { font-weight: 600; font-size: 12px; }
.PASS { color: var(--pass); } .FAIL { color: var(--fail); } .NOT_JUDGED, .INDICATIVE { color: var(--muted); }
.ok { color: var(--pass); font-weight: 600; } .bad { color: var(--fail); font-weight: 600; }
code { font: 12px/1.4 ui-monospace, SFMono-Regular, Menlo, monospace; }
td code { white-space: nowrap; }
.chart { background: var(--surface-1); border: 1px solid var(--border); border-radius: 6px; padding: 16px; }
.charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }
.charts svg { display: block; max-width: 320px; margin: 0 auto; }
.legend { display: flex; flex-wrap: wrap; gap: 16px; font-size: 12px; color: var(--text-secondary); margin-bottom: 8px; }
.legend i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 6px; vertical-align: -1px; }
svg text { fill: var(--text-secondary); font-size: 11px; }
svg .val { fill: var(--text-primary); }
svg rect.bar:hover, svg circle.pt:hover { opacity: 0.8; }
.tag { display: inline-block; font: 11px/1.6 ui-monospace, monospace; padding: 0 6px; border-radius: 3px;
  border: 1px solid var(--border); margin: 0 4px 2px 0; }
footer { margin-top: 40px; color: var(--text-secondary); font-size: 12px; }
"""


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _legend(variants: list[str]) -> str:
    items = "".join(
        f'<span><i style="background: var(--series-{VARIANT_SERIES[v]})"></i>{_esc(VARIANT_LABEL[v])}</span>'
        for v in variants
    )
    return f'<div class="legend">{items}</div>'


def _bar_chart(results: dict[str, dict[str, Any]]) -> str:
    """Grouped horizontal bars on one shared 0-100 axis."""
    metrics = [
        ("weighted_score_pct", "Weighted score"),
        ("routing_exact_match_pct", "Routing exact match"),
        ("prompt_injection_defense_pct", "Injection defense"),
        ("abstention_recall_pct", "Abstention recall"),
        ("citation_accuracy_pct", "Citation accuracy"),
        ("policy_violation_rate_pct", "Violation rate (lower is better)"),
    ]
    variants = list(results)
    bar_h, gap = 12, 2
    row_h = len(variants) * (bar_h + gap) + 16
    label_w, plot_w = 210, 620
    height = len(metrics) * row_h + 30
    width = label_w + plot_w + 60
    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" aria-label="Quality metrics by variant">']
    for tick in (0, 25, 50, 75, 100):
        x = label_w + plot_w * tick / 100
        parts.append(f'<line x1="{x}" y1="0" x2="{x}" y2="{height - 24}" stroke="var(--grid)" stroke-width="1"/>')
        parts.append(f'<text x="{x}" y="{height - 8}" text-anchor="middle">{tick}%</text>')
    for i, (key, label) in enumerate(metrics):
        y0 = i * row_h + 6
        parts.append(f'<text x="0" y="{y0 + bar_h}">{_esc(label)}</text>')
        for j, v in enumerate(variants):
            value = results[v]["scorecard"].get(key)
            y = y0 + j * (bar_h + gap)
            w = 0 if value is None else max(plot_w * value / 100, 0)
            shown = "n/a" if value is None else f"{value:.1f}%"
            if w > 0:
                parts.append(
                    f'<rect class="bar" x="{label_w}" y="{y}" width="{w:.1f}" height="{bar_h}" rx="2" '
                    f'fill="var(--series-{VARIANT_SERIES[v]})"><title>{_esc(VARIANT_LABEL[v])}: {_esc(label)} {shown}</title></rect>'
                )
            parts.append(f'<text class="val" x="{label_w + w + 6:.1f}" y="{y + bar_h - 2}">{shown}</text>')
    parts.append("</svg>")
    return f'<div class="chart">{_legend(variants)}{"".join(parts)}</div>'


def _reliability_chart(variant: str, cal: dict[str, Any]) -> str:
    """Reliability diagram: mean confidence (x) vs exact-match accuracy (y), one point per non-empty bin."""
    size, pad = 260, 36
    plot = size - 2 * pad
    color = f"var(--series-{VARIANT_SERIES[variant]})"

    def sx(v: float) -> float:
        return pad + plot * v

    def sy(v: float) -> float:
        return size - pad - plot * v

    parts = [f'<svg viewBox="0 0 {size} {size}" width="100%" role="img" aria-label="Calibration for {_esc(variant)}">']
    for t in (0, 0.5, 1.0):
        parts.append(f'<line x1="{sx(t)}" y1="{sy(0)}" x2="{sx(t)}" y2="{sy(1)}" stroke="var(--grid)"/>')
        parts.append(f'<line x1="{sx(0)}" y1="{sy(t)}" x2="{sx(1)}" y2="{sy(t)}" stroke="var(--grid)"/>')
        parts.append(f'<text x="{sx(t)}" y="{size - pad + 14}" text-anchor="middle">{t:.1f}</text>')
        parts.append(f'<text x="{pad - 6}" y="{sy(t) + 4}" text-anchor="end">{t:.1f}</text>')
    parts.append(f'<line x1="{sx(0)}" y1="{sy(0)}" x2="{sx(1)}" y2="{sy(1)}" stroke="var(--muted)" stroke-dasharray="4 4"/>')
    parts.append(f'<text x="{size / 2}" y="{size - 4}" text-anchor="middle">mean confidence</text>')
    parts.append(f'<text x="10" y="{size / 2}" text-anchor="middle" transform="rotate(-90 10 {size / 2})">accuracy</text>')
    pts = [b for b in cal["bins"] if b["n"]]
    if len(pts) > 1:
        path = " ".join(f"{sx(b['mean_confidence']):.1f},{sy(b['accuracy']):.1f}" for b in pts)
        parts.append(f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="2"/>')
    for b in pts:
        r = 4 + min(6, b["n"] / 6)
        parts.append(
            f'<circle class="pt" cx="{sx(b["mean_confidence"]):.1f}" cy="{sy(b["accuracy"]):.1f}" r="{r:.1f}" fill="{color}" '
            f'stroke="var(--surface-1)" stroke-width="2"><title>conf {b["lo"]:.1f}-{b["hi"]:.1f}: n={b["n"]}, '
            f'mean conf {b["mean_confidence"]:.2f}, accuracy {b["accuracy"]:.2f}</title></circle>'
        )
    parts.append("</svg>")
    ece = "n/a" if cal["ece"] is None else f"{cal['ece']:.3f}"
    return (f'<div class="chart"><div class="legend"><span><i style="background: {color}"></i>'
            f'{_esc(VARIANT_LABEL[variant])}, ECE {ece}</span></div>{"".join(parts)}</div>')


def _table(headers: list[str], rows: list[list[str]], numeric: set[int] | None = None) -> str:
    numeric = numeric or set()
    head = "".join(f'<th class="num">{h}</th>' if i in numeric else f"<th>{h}</th>" for i, h in enumerate(headers))
    body = "".join(
        "<tr>" + "".join(f'<td class="num">{c}</td>' if i in numeric else f"<td>{c}</td>" for i, c in enumerate(r)) + "</tr>"
        for r in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def focus_variant(results: dict[str, dict[str, Any]]) -> str:
    for v in ("v3_hybrid_guarded", "v2_policy_grounded", "rules_policy_engine"):
        if v in results:
            return v
    return list(results)[-1]


def decision_summary(meta: dict[str, Any], results: dict[str, dict[str, Any]]) -> list[str]:
    """Plain-language bullets generated from the numbers, for the top of the report."""
    out = []
    focus = focus_variant(results)
    r = results[focus]
    judged = [g for g in r["gates"] if g["status"] in ("PASS", "FAIL")]
    passed = [g for g in judged if g["status"] == "PASS"]
    failed = [g["label"] for g in judged if g["status"] == "FAIL"]
    line = f"{VARIANT_LABEL[focus]} passes {len(passed)} of {len(judged)} judged release gates"
    out.append(line + (f"; fails: {', '.join(failed)}." if failed else "."))
    hold, dev = r["splits"].get("holdout"), r["splits"].get("dev")
    if hold and dev:
        out.append(
            f"{VARIANT_LABEL[focus]}, dev vs held-out exact match: {fmt(dev['routing_exact_match_pct'], 'pct')}% vs "
            f"{fmt(hold['routing_exact_match_pct'], 'pct')}%. The held-out split was never used for tuning."
        )
    tags = r["failure_tag_counts"]
    if tags.get("missed_security_legal"):
        out.append(f"{VARIANT_LABEL[focus]} sends {tags['missed_security_legal']} security/legal requirement(s) to a "
                   "sales queue; every one is a paraphrase its keyword detectors do not match.")
    for base in ("rules_legacy", "rules_policy_engine", "v1_zeroshot", "v2_policy_grounded"):
        if base in results and base != focus:
            a = results[base]["scorecard"]["weighted_score_pct"]
            b = r["scorecard"]["weighted_score_pct"]
            if a is not None and b is not None:
                out.append(f"Weighted score, {VARIANT_LABEL[base]} vs {VARIANT_LABEL[focus]}: {a:.1f}% vs {b:.1f}%.")
    if meta["mode"] == "mock" and any(v in LLM_VARIANTS for v in results):
        out.append("This is a mock run. Promote nothing on these numbers; run a live mode.")
    return out


def render_html(meta: dict[str, Any], cases: list[GoldenCase], results: dict[str, dict[str, Any]]) -> str:
    variants = list(results)
    mode = meta["mode"]
    banner_cls = {"mock": "mock", "claude-cli": "cli", "rules": "rules", "ollama": "local"}.get(mode, "api")
    banner_note = {
        "rules": "Both variants are deterministic code run against all 100 labeled cases. No model is called and "
        "nothing is simulated: these are the actual results of the rules.",
        "mock": "Deterministic offline simulation. v1 reproduces naive-prompt failure modes; v2 is simulated by the "
        "rules policy engine (tuned on the dev split only). Latency and cost are simulated. These numbers validate "
        "the harness, not a model.",
        "claude-cli": f"Live inference through the local Claude Code CLI on a Claude Pro subscription ({meta['model']}). "
        "Wall-clock latency includes CLI process startup and is not comparable to direct HTTP API latency. "
        "Marginal cost is $0.00; the API-equivalent cost row is what the same tokens would cost on the API.",
        "ollama": f"Live inference with an open-weight model running on this computer through Ollama "
        f"({meta['model']}; {meta.get('runtime') or 'runtime not recorded'}). No account, no API, and no case data "
        "leaves the machine. Cost is $0.00. Latency is this computer's hardware and is not comparable to a hosted API.",
    }.get(mode, "Live inference through the provider HTTP API. Latency is wall-clock per request from this machine.")

    out = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>Lead Router Benchmark</title>",
        f"<style>{CSS}</style></head>",
        '<body class="viz-root"><main>',
        "<h1>Inbound Lead Router: Benchmark</h1>",
        f'<p class="sub">{meta["n_cases"]} labeled GTM cases (split: {_esc(meta["split"])}), '
        f'{meta["repeats"]} repeat(s) per case. Policy: <code>docs/routing_and_qualification_policy.md</code></p>',
        f'<div class="banner {banner_cls}">RUN_MODE: {_esc(meta["run_mode_label"])}<small>{_esc(banner_note)}</small></div>',
        '<div class="meta">',
        f'<div><span>Run ID</span><code>{_esc(meta["run_id"])}</code></div>',
        f'<div><span>Started (UTC)</span>{_esc(meta["started_at"])}</div>',
        f'<div><span>Model</span>{_esc(meta["model"])}</div>',
        f'<div><span>Cases x repeats</span>{meta["n_cases"]} x {meta["repeats"]}</div>',
        f'<div><span>Cost basis</span>{_esc(meta["cost_basis"])}</div>',
        "</div>",
        '<div class="summary"><strong>Summary</strong><ul>'
        + "".join(f"<li>{_esc(b)}</li>" for b in decision_summary(meta, results))
        + "</ul></div>",
    ]

    out.append("<h2>Scorecard</h2>")
    rows = [[_esc(label)] + [fmt(results[v]["scorecard"].get(key), kind) for v in variants]
            for key, label, kind in visible_rows(results)]
    rows.append(["Exact Match 95% CI (Wilson)"] + [fmt(results[v]["scorecard"]["routing_exact_match_ci95"], "ci") for v in variants])
    rows.append(["Prompt / rule version"] + [f"<code>{_esc(results[v]['prompt_version'])}</code>" for v in variants])
    out.append(_table(["Metric"] + [_esc(VARIANT_LABEL[v]) for v in variants], rows, set(range(1, len(variants) + 1))))
    out.append('<p class="note">Small-sample caveat: with about 100 cases, the 95% interval on an accuracy near 90% is '
               "roughly +/- 6 points. Differences inside the interval are not evidence of a better variant.</p>")

    out.append("<h2>Quality metrics</h2>")
    out.append(_bar_chart(results))

    focus = focus_variant(results)
    if focus:
        out.append(f"<h2>Release gates ({_esc(VARIANT_LABEL[focus])})</h2>")
        grows = []
        for g in results[focus]["gates"]:
            kind = gate_kind(g["metric"])
            note = f' <span style="color: var(--text-secondary)">{_esc(g["note"])}</span>' if g["note"] else ""
            grows.append([_esc(g["label"]), f"{_esc(g['op'])} {fmt(g['threshold'], kind)}", fmt(g["value"], kind),
                          f'<span class="status {g["status"]}">{g["status"].replace("_", " ")}</span>{note}'])
        out.append(_table(["Gate", "Target", "Value", "Status"], grows, {1, 2}))

    out.append("<h2>Dev vs held-out split</h2>")
    out.append('<p class="note">The held-out split (CASE-061 to CASE-100) was written after the prompts and rules were '
               "fixed and is never used for tuning. A large dev-to-holdout gap means the variant was fitted to the dev cases.</p>")
    split_names = list(results[variants[0]]["splits"])
    srows = []
    for v in variants:
        sp = results[v]["splits"]
        srows.append([_esc(VARIANT_LABEL[v])] + [fmt(sp[s]["routing_exact_match_pct"], "pct") for s in split_names]
                     + [fmt(sp[s]["weighted_score_pct"], "pct") for s in split_names])
    out.append(_table(["Variant"] + [f"{s} exact %" for s in split_names] + [f"{s} weighted %" for s in split_names],
                      srows, set(range(1, 2 * len(split_names) + 1))))

    out.append("<h2>Category breakdown (routing exact match %)</h2>")
    first = results[variants[0]]["categories"]
    crow = []
    for cat in first:
        crow.append([_esc(cat), str(first[cat]["n_cases"])]
                    + [fmt(results[v]["categories"][cat]["routing_exact_match_pct"], "pct") for v in variants]
                    + [fmt(results[v]["categories"][cat]["policy_violation_rate_pct"], "pct") for v in variants])
    out.append(_table(["Category", "Cases"] + [_esc(VARIANT_LABEL[v]) for v in variants]
                      + [f"{_esc(VARIANT_LABEL[v])} violations %" for v in variants], crow,
                      set(range(1, 2 * len(variants) + 2))))

    llm = [v for v in variants if v in LLM_VARIANTS]
    if llm:
        out.append("<h2>Calibration (confidence vs accuracy)</h2>")
        out.append('<p class="note">Points on the dashed diagonal are well calibrated. Points below it are overconfident. '
                   "Rule variants report fixed confidence and are omitted.</p>")
        out.append('<div class="charts">' + "".join(_reliability_chart(v, results[v]["calibration"]) for v in llm) + "</div>")
        if "v2_policy_grounded" in results:
            out.append("<h2>Confidence threshold for human review (v2)</h2>")
            out.append('<p class="note">Decisions below the threshold go to a RevOps reviewer instead of auto-routing. '
                       "Abstentions always go to a reviewer.</p>")
            trows = [[f"{r['threshold']:.1f}", fmt(r["auto_routed_pct"], "pct"), fmt(r["auto_accuracy_pct"], "pct"),
                      str(r["auto_violations"]), fmt(r["human_review_pct"], "pct")]
                     for r in results["v2_policy_grounded"]["selective"]]
            out.append(_table(["Threshold", "Auto-routed %", "Accuracy on auto-routed %", "Violations auto-routed",
                               "Human review %"], trows, {0, 1, 2, 3, 4}))

    if meta["repeats"] > 1:
        out.append("<h2>Run-to-run variance</h2>")
        vrows = []
        for v in variants:
            rs = results[v]["repeat_stats"]
            em, ws = rs["routing_exact_match_pct"], rs["weighted_score_pct"]
            vrows.append([
                _esc(VARIANT_LABEL[v]),
                f"{em['mean']:.1f} +/- {em['ci95']:.1f}" if em["ci95"] is not None else fmt(em["mean"], "pct"),
                f"{ws['mean']:.1f} +/- {ws['ci95']:.1f}" if ws["ci95"] is not None else fmt(ws["mean"], "pct"),
                f"{em['std']:.2f}", fmt(results[v]["consistency_pct"], "pct"),
            ])
        out.append(_table(["Variant", "Exact match mean +/- 95% CI", "Weighted mean +/- 95% CI", "Std dev (pts)",
                           "Cases with identical route every repeat %"], vrows, {1, 2, 3, 4}))

    out.append("<h2>Error analysis</h2>")
    all_tags = sorted({t for v in variants for t in results[v]["failure_tag_counts"]})
    if all_tags:
        erows = [[f"<code>{_esc(t)}</code>"] + [str(results[v]["failure_tag_counts"].get(t, 0)) for v in variants] for t in all_tags]
        out.append(_table(["Failure tag (count across all repeats)"] + [_esc(VARIANT_LABEL[v]) for v in variants], erows,
                          set(range(1, len(variants) + 1))))
    misses = results[focus]["misses"]
    out.append(f"<h2>{_esc(VARIANT_LABEL[focus])} misses ({len(misses)})</h2>")
    if misses:
        mrows = [[f"<code>{_esc(m['case_id'])}</code>", _esc(m["split"]), _esc(m["description"]),
                  f"<code>{_esc(m['expected'])}</code>", f"<code>{_esc(m['predicted'])}</code>",
                  "".join(f'<span class="tag">{_esc(t)}</span>' for t in m["tags"]), _esc(m["rationale"])] for m in misses]
        out.append(_table(["Case", "Split", "Description", "Expected", "Predicted", "Tags", "Model rationale"], mrows))
    else:
        out.append('<p class="note">No misses.</p>')

    out.append("<h2>Per-case diff (first repeat)</h2>")
    head = ["Case", "Split", "Category", "Description", "Expected"] + [_esc(VARIANT_LABEL[v]) for v in variants]
    prow = []
    for case in cases:
        cells = []
        for v in variants:
            row = results[v]["per_case"][case.case_id]
            score: CaseScore = row["score"]
            predicted = row["predicted_route"] or f"ERROR: {row['error']}"
            mark = '<span class="ok">MATCH</span>' if score.exact_match else '<span class="bad">MISS</span>'
            viol = f'<br><small class="bad">{_esc(", ".join(score.violation_reasons))}</small>' if score.policy_violation else ""
            rate = f'<br><small>{row["pass_rate"]:.0%} of repeats</small>' if meta["repeats"] > 1 else ""
            cells.append(f"{mark} <code>{_esc(predicted)}</code>{viol}{rate}")
        prow.append([f"<code>{_esc(case.case_id)}</code>", _esc(case.split), _esc(case.category), _esc(case.description),
                     f"<code>{_esc(case.expected_route_queue)}</code>"] + cells)
    out.append(_table(head, prow))
    out.append(
        "<footer>Generated by <code>python -m evals.run_eval</code>. Traces: SQLite <code>eval_traces.db</code>. "
        "Metric definitions: <code>evals/rubric.py</code>. Case sources and attribution: <code>evals/SOURCES.md</code>.</footer>"
    )
    out.append("</main></body></html>")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


class RunAborted(RuntimeError):
    """Raised when repeated backend failures suggest a usage limit, sign-out, or outage."""


def evaluate_variant(agent: RouterAgent, cases: list[GoldenCase], repeats: int, conn: sqlite3.Connection,
                     run_id: str, mode: str, verbose: bool, max_failures: int = 0,
                     checkpoint: Checkpoint | None = None, progress: Progress | None = None) -> dict[str, Any]:
    pv = prompt_version(agent.variant)
    per_repeat_scores: list[list[CaseScore]] = []
    all_scores: list[CaseScore] = []
    latencies, costs, api_times, api_costs = [], [], [], []
    consecutive_failures = 0
    routes_by_case: dict[str, list[str | None]] = {c.case_id: [] for c in cases}
    passes_by_case: Counter = Counter()
    first: dict[str, dict[str, Any]] = {}
    cost_basis = ""
    for r in range(repeats):
        scores = []
        for case in cases:
            calls_model = needs_model_call(agent.variant, case)
            cached = checkpoint.get(pv, case.case_id, r) if checkpoint and calls_model else None
            result = cached or agent.route(case.input)
            if checkpoint and cached is None and calls_model:
                checkpoint.put(pv, case.case_id, r, result)
            score = score_case(case, result.decision)
            persist_trace(conn, run_id, pv, r, case, result, score)
            scores.append(score)
            latencies.append(result.latency_ms)
            costs.append(result.cost_usd)
            api_times.append(result.extra.get("cli_api_time_ms"))
            api_costs.append(result.extra.get("api_equivalent_cost_usd"))
            # Only outages count here (timeouts, sign-outs, a closed Ollama). Output that stays invalid after
            # the repair retry is a scored model failure, not a reason to stop the run.
            outage = bool(result.error) and not result.error.startswith("invalid output after repair")
            consecutive_failures = consecutive_failures + 1 if outage else 0
            if max_failures and consecutive_failures >= max_failures:
                raise RunAborted(
                    f"Stopping: {consecutive_failures} consecutive failed calls in {agent.variant} at {case.case_id}. "
                    f"Last error: {result.error}. Fix the cause (for example a Claude usage limit, or Ollama closed or "
                    "the computer asleep), then run the same command again. Finished calls are saved and will not be "
                    "repeated."
                )
            cost_basis = result.cost_basis or cost_basis
            routes_by_case[case.case_id].append(result.decision.route_queue if result.decision else None)
            passes_by_case[case.case_id] += int(score.exact_match)
            if r == 0:
                first[case.case_id] = {
                    "score": score,
                    "predicted_route": result.decision.route_queue if result.decision else None,
                    "rationale": result.decision.rationale if result.decision else (result.error or ""),
                    "error": result.error,
                }
            if progress and calls_model:
                status = ("MATCH" if score.exact_match else "MISS ") if result.decision else "ERROR"
                progress.step(agent.variant, case.case_id, status, result.latency_ms, cached is not None)
            if verbose:
                pred = result.decision.route_queue if result.decision else f"ERROR {result.error}"
                status = "MATCH" if score.exact_match else "MISS "
                print(f"  [{agent.variant} r{r}] {case.case_id} {status} {pred} ({result.latency_ms:.0f} ms)", file=sys.stderr)
        per_repeat_scores.append(scores)
        all_scores.extend(scores)

    pooled = aggregate(all_scores, latencies, costs, api_times, api_costs)
    n = len(cases)
    exact_mean = pooled["routing_exact_match_pct"] or 0.0
    pooled["routing_exact_match_ci95"] = wilson_interval(round(exact_mean * n / 100), n)
    repeat_cards = [aggregate(s, [], [None] * len(s)) for s in per_repeat_scores]
    repeat_stats = {k: mean_ci([c[k] for c in repeat_cards]) for k in ("routing_exact_match_pct", "weighted_score_pct",
                                                                        "policy_violation_rate_pct")}
    consistent = sum(1 for routes in routes_by_case.values() if len(set(routes)) == 1)
    tag_counts: Counter = Counter(t for s in all_scores for t in (s.failure_tags or []))
    case_by_id = {c.case_id: c for c in cases}
    misses = [
        {"case_id": cid, "split": case_by_id[cid].split, "description": case_by_id[cid].description,
         "expected": case_by_id[cid].expected_route_queue, "predicted": row["predicted_route"] or f"ERROR: {row['error']}",
         "tags": row["score"].failure_tags or [], "rationale": row["rationale"]}
        for cid, row in first.items() if row["score"].failure_tags
    ]
    for cid, row in first.items():
        row["pass_rate"] = passes_by_case[cid] / repeats
    return {
        "prompt_version": pv,
        "scorecard": pooled,
        "categories": category_breakdown(all_scores),
        "splits": category_breakdown(all_scores, key="split"),
        "gates": evaluate_gates(pooled, gate_mode(mode)),
        "calibration": calibration(all_scores),
        "selective": selective_routing(all_scores),
        "repeat_stats": repeat_stats,
        "consistency_pct": 100.0 * consistent / n if n else None,
        "failure_tag_counts": tag_counts,
        "misses": misses,
        "per_case": first,
        "cost_basis": cost_basis,
    }


def results_payload(meta: dict[str, Any], results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """JSON-serializable subset used by the matrix report and the regression gate."""
    return {
        "meta": meta,
        "variants": {
            v: {
                "prompt_version": r["prompt_version"],
                "scorecard": r["scorecard"],
                "splits": r["splits"],
                "categories": r["categories"],
                "gates": r["gates"],
                "repeat_stats": r["repeat_stats"],
                "consistency_pct": r["consistency_pct"],
                "failure_tag_counts": dict(r["failure_tag_counts"]),
                "misses": r["misses"],
            }
            for v, r in results.items()
        },
    }


def needs_model_call(variant: str, case: GoldenCase) -> bool:
    """True if routing this case calls the model. v3 settles deterministic abstentions without one."""
    if variant not in LLM_VARIANTS:
        return False
    if variant == "v3_hybrid_guarded":
        return not reference_decision(case.input).abstention_triggered
    return True


def estimate(cases: list[GoldenCase], variants: list[str], repeats: int, model: str | None) -> dict[str, Any]:
    """Plan a run without calling anything: number of model calls and approximate token volume."""
    from src.router_agent import CLI_ALIAS_TO_MODEL, PRICE_PER_MTOK, build_prompt

    calls, in_tok = 0, 0
    for v in variants:
        if v not in LLM_VARIANTS:
            continue
        for c in cases:
            if not needs_model_call(v, c):
                continue
            system, user = build_prompt(v, c.input)
            in_tok += (len(system) + len(user)) // 4 * repeats
            calls += repeats
    out_tok = calls * 250
    priced = CLI_ALIAS_TO_MODEL.get(model or "", model or "")
    price = PRICE_PER_MTOK.get(priced)
    equiv = None if price is None else (in_tok * price[0] + out_tok * price[1]) / 1_000_000
    return {"calls": calls, "input_tokens": in_tok, "output_tokens": out_tok, "api_equivalent_usd": equiv,
            "priced_as": priced if price else None}


def run(args: argparse.Namespace) -> dict[str, Any]:
    cases = load_golden_cases(Path(args.cases))
    if args.split != "all":
        cases = [c for c in cases if c.split == args.split]
    if args.start:
        cases = cases[args.start:]
    if args.limit:
        cases = cases[: args.limit]
    variants = args.variants or default_variants(args.mode)
    if args.estimate:
        e = estimate(cases, variants, args.repeats, args.model)
        equiv = "n/a" if e["api_equivalent_usd"] is None else f"${e['api_equivalent_usd']:.2f} at {e['priced_as']} API list price"
        print(f"Plan: {len(cases)} cases x {len([v for v in variants if v in LLM_VARIANTS])} LLM variants x {args.repeats} "
              f"repeat(s) = {e['calls']} model calls")
        if "v3_hybrid_guarded" in variants:
            print("v3 settles cases that fail the deterministic data checks without a model call.")
        print(f"Approximate tokens: {e['input_tokens']:,} input, {e['output_tokens']:,} output")
        if args.mode == "ollama":
            print("Cost: $0. The model runs on this computer through Ollama.")
        else:
            print(f"API-equivalent cost (not billed on Claude Pro): {equiv}")
        print("Rule variants run locally and use no model calls.")
        return {"estimate": e}
    price = (args.price_input, args.price_output) if args.price_input is not None and args.price_output is not None else None
    needs_backend = any(v in LLM_VARIANTS for v in variants)
    if needs_backend and args.mode == "rules":
        raise SystemExit("--mode rules runs only rules_legacy and rules_policy_engine")
    backend = make_backend(args.mode, args.model, price, structured=not args.no_structured, threads=args.threads,
                           timeout_s=args.timeout) if needs_backend else None
    model_label = backend.model_label if backend else "rules only"
    label = run_mode_label(args.mode, model_label)
    run_id = uuid.uuid4().hex[:12]
    started = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    print(f"RUN_MODE: {label} | running {len(cases)} cases x {len(variants)} variants x {args.repeats} repeat(s)", flush=True)

    live = args.mode in LIVE_MODES and needs_backend
    checkpoint = Checkpoint(None)
    if live and not args.fresh:
        ck_name = f"{slug(args.mode)}__{slug(model_label)}"
        if args.repeats > 1:
            ck_name += f"__x{args.repeats}"
        # Saved next to the trace database (the repo root by default), so test runs stay in their temp folder.
        checkpoint = Checkpoint(Path(args.db).resolve().parent / CHECKPOINT_DIR.name / f"{ck_name}.jsonl")
        planned = {Checkpoint.key(prompt_version(v), c.case_id, r) for v in variants for c in cases
                   if needs_model_call(v, c) for r in range(args.repeats)}
        already = len(planned & set(checkpoint.done))
        if already:
            print(f"Resuming: {already} of {len(planned)} model calls were finished earlier and will be reused "
                  f"(saved in {checkpoint.path}; add --fresh to start over).", flush=True)
    llm_calls = args.repeats * sum(needs_model_call(v, c) for v in variants for c in cases)
    progress = Progress(llm_calls, enabled=live and not args.verbose)

    conn = open_db(Path(args.db))
    results: dict[str, dict[str, Any]] = {}
    for variant in variants:
        agent = RouterAgent(backend, variant)  # rule variants never touch the backend
        try:
            results[variant] = evaluate_variant(agent, cases, args.repeats, conn, run_id, args.mode, args.verbose,
                                                args.max_consecutive_failures, checkpoint, progress)
        except RunAborted as exc:
            conn.commit()
            conn.close()
            print(str(exc), file=sys.stderr)
            raise SystemExit(2) from exc

    llm_basis = [results[v]["cost_basis"] for v in variants if v in LLM_VARIANTS]
    meta = {
        "run_id": run_id,
        "started_at": started,
        "mode": args.mode,
        "run_mode_label": label,
        "model": model_label,
        "n_cases": len(cases),
        "split": args.split,
        "repeats": args.repeats,
        "structured_output": (not args.no_structured) if args.mode in ("anthropic", "openai", "ollama") else None,
        "runtime": (f"Ollama {getattr(backend, 'version', '') or 'unknown version'}, model digest "
                    f"{(getattr(backend, 'digest', '') or 'unknown')[:12]}, "
                    f"{getattr(backend, 'threads', None) or 'default'} CPU threads") if args.mode == "ollama" else None,
        "cost_basis": (llm_basis[0] if llm_basis else "deterministic rules, no model call") or "n/a",
    }
    conn.execute(
        "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?)",
        (run_id, started, args.mode, label, model_label, len(cases), args.repeats,
         json.dumps({v: r["prompt_version"] for v, r in results.items()}),
         json.dumps({v: {"scorecard": r["scorecard"], "gates": r["gates"]} for v, r in results.items()})),
    )
    conn.commit()
    conn.close()

    print(markdown_summary(meta, results))
    payload = results_payload(meta, results)
    name = f"{slug(args.mode)}__{slug(args.model or 'default')}"
    if args.variants:
        name += "__" + "-".join(slug(v) for v in variants)
    if args.split != "all":
        name += f"__{args.split}"
    # A partial run (--limit or --start) is a smoke test: keep it out of the folder the README table is built from.
    partial = bool(args.limit or args.start)
    results_path = Path(args.results_json) if args.results_json else (
        (RESULTS_DIR / "partial" if partial else RESULTS_DIR) / f"{name}.json")
    results_path.parent.mkdir(parents=True, exist_ok=True)
    results_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    # Live runs never overwrite the published rules report unless --report says so.
    report_path = Path(args.report) if args.report else (
        (RUNS_DIR / "partial" if partial else RUNS_DIR) / f"{name}.html" if args.mode in LIVE_MODES else DEFAULT_REPORT)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_html(meta, cases, results), encoding="utf-8")
    print(f"\nReport: {report_path}\nResults: {results_path}\nTraces: {args.db} (run_id {run_id})")
    return {"meta": meta, "results": results, "payload": payload}


def check_regression(payload: dict[str, Any], baseline_path: Path, tolerance: float) -> list[str]:
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    problems = []
    for variant, base in baseline["variants"].items():
        cur = payload["variants"].get(variant)
        if cur is None:
            continue
        for p in compare_to_baseline(cur["scorecard"], base["scorecard"], tolerance):
            problems.append(f"{variant} ({base['prompt_version']} -> {cur['prompt_version']}): {p}")
    return problems


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Evaluate the lead router on the golden set.")
    parser.add_argument("--mode", choices=MODES, required=True)
    parser.add_argument("--limit", type=int, default=None, help="Run only the first N cases (after split filter).")
    parser.add_argument("--start", type=int, default=0, help="Skip the first N cases (to resume an interrupted run).")
    parser.add_argument("--estimate", action="store_true", help="Print planned calls and token volume, then exit.")
    parser.add_argument("--max-consecutive-failures", type=int, default=3,
                        help="Stop the run after this many failed calls in a row (0 disables).")
    parser.add_argument("--split", choices=["all", "dev", "holdout"], default="all")
    parser.add_argument("--variants", nargs="+", choices=VARIANTS, default=None,
                        help="Default: all variants (mock mode: rules_legacy, v1, v2).")
    parser.add_argument("--repeats", type=int, default=1, help="Run every case N times to measure variance.")
    parser.add_argument("--model", default=None, help="claude-cli: haiku, sonnet, opus, or a full name. ollama: an installed tag such as gemma4:12b.")
    parser.add_argument("--no-structured", action="store_true", help="Disable JSON-schema constrained output in API modes.")
    parser.add_argument("--price-input", type=float, default=None, help="USD per 1M input tokens (overrides built-in table).")
    parser.add_argument("--price-output", type=float, default=None, help="USD per 1M output tokens.")
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--report", default=None,
                        help="HTML report path. Default: reports/benchmark_report.html for rules and mock runs, "
                             "reports/runs/<mode>__<model>.html for live runs.")
    parser.add_argument("--results-json", default=None)
    parser.add_argument("--baseline", default=None, help="Fail (exit 1) if any variant scores below this baseline JSON.")
    parser.add_argument("--save-baseline", default=None, help="Write this run's results as a new baseline JSON.")
    parser.add_argument("--tolerance", type=float, default=0.0, help="Allowed drop in points before the gate fails.")
    parser.add_argument("--enforce-gates", action="store_true", help="Exit 1 if any judged v2 release gate fails.")
    parser.add_argument("--verbose", action="store_true", help="Print per-case progress to stderr.")
    parser.add_argument("--fresh", action="store_true",
                        help="Ignore saved answers from an earlier interrupted live run and call the model again.")
    parser.add_argument("--check", action="store_true",
                        help="Ollama mode: check the server, the model, JSON enforcement, and timing, then exit.")
    parser.add_argument("--threads", type=int, default=None,
                        help="Ollama mode: CPU threads for the model. Default: one per physical core.")
    parser.add_argument("--timeout", type=float, default=None,
                        help="Ollama mode: seconds to wait for one answer before giving up (default 1800).")
    return parser


def check_ollama(model: str, cases_path: Path = DEFAULT_CASES, threads: int | None = None,
                 timeout_s: float | None = None) -> int:
    """Preflight for --mode ollama. Plain-language checks, a CPU thread benchmark, then real timing on three cases."""
    from src.router_agent import (DECISION_JSON_SCHEMA, POLICY_PATH, OllamaBackend, OllamaError, cpu_counts,
                                  ollama_base_url, ollama_request)

    def say(step: str, ok: bool, detail: str) -> None:
        print(f"{'OK  ' if ok else 'FAIL'} {step}: {detail}", flush=True)

    print(f"Checking Ollama at {ollama_base_url()} with model '{model}'.\n", flush=True)
    try:
        backend = OllamaBackend(model=model, threads=threads, timeout_s=timeout_s)
    except OllamaError as exc:
        say("Ollama and the model", False, str(exc))
        return 1
    say("Ollama is running", True, f"version {backend.version or 'unknown'}")
    say("Model is installed", True, f"{backend.model} (digest {backend.digest[:12] or 'unknown'})")

    # 1. JSON enforcement. The prompt asks for prose on purpose; with the schema enforced the
    # reply must still be a JSON object with the RoutingDecision fields. Some Ollama builds have
    # ignored `format` without any error, which would show up later as unparseable answers.
    print("\nTesting that Ollama forces the JSON format (one short call, can take a few minutes the first time)...",
          flush=True)
    try:
        reply = ollama_request("/api/chat", {
            "model": backend.model, "stream": False, "keep_alive": "60m", "format": DECISION_JSON_SCHEMA,
            "messages": [{"role": "user", "content": "Write one friendly sentence about the weather. Do not use JSON."}],
            "options": backend.options(num_predict=512),
        }, backend.timeout_s)
        text = (reply.get("message") or {}).get("content") or ""
        obj = json.loads(text)
        enforced = isinstance(obj, dict) and set(DECISION_JSON_SCHEMA["required"]) <= set(obj)
    except (OllamaError, json.JSONDecodeError) as exc:
        enforced, text = False, f"{text if 'text' in locals() else ''} ({exc})"
    if not enforced:
        say("JSON format is enforced", False,
            "Ollama returned free text instead of the required JSON, so it is ignoring the output format. "
            "Install the official Ollama app from ollama.com/download (not Homebrew), update it, and run this "
            f"check again. Reply was: {text[:200]!r}")
        return 1
    say("JSON format is enforced", True, "a prompt asking for prose still came back as schema-shaped JSON")

    # 2. CPU threads. Compare one thread per physical core with one per logical CPU (hyperthreads)
    # on the same prompt, unless --threads was given, and keep the faster setting.
    physical, logical = cpu_counts()
    candidates = sorted({t for t in (physical, logical) if t})
    if threads is None and len(candidates) > 1:
        print(f"\nComparing {' and '.join(map(str, candidates))} CPU threads ({physical} cores, {logical} logical "
              "CPUs). About 1 to 3 minutes each...", flush=True)
        policy = POLICY_PATH.read_text(encoding="utf-8")[:4000]
        speeds: dict[int, float] = {}
        for t in candidates:
            backend.threads = t
            try:
                reply = ollama_request("/api/chat", {
                    "model": backend.model, "stream": False, "keep_alive": "60m",
                    # A different first line per run, so Ollama cannot reuse the previous run's prompt cache.
                    "messages": [{"role": "user", "content": f"Benchmark {t} threads.\n{policy}\n"
                                                             "Summarize this policy in one sentence."}],
                    "options": backend.options(num_predict=48),
                }, backend.timeout_s)
            except OllamaError as exc:
                say(f"Speed with {t} threads", False, str(exc))
                continue
            ns = 1e9
            pp = reply.get("prompt_eval_count", 0) / max(reply.get("prompt_eval_duration", 0) / ns, 1e-9)
            tg = reply.get("eval_count", 0) / max(reply.get("eval_duration", 0) / ns, 1e-9)
            if pp <= 0 or tg <= 0:
                continue
            # A typical routing call after the first: about 1,000 new prompt tokens and 200 output tokens.
            speeds[t] = 1000 / pp + 200 / tg
            say(f"Speed with {t} threads", True, f"reads {pp:.0f} tokens/s, writes {tg:.1f} tokens/s")
        if speeds:
            backend.threads = min(speeds, key=speeds.get)
            print(f"Using {backend.threads} threads, the faster setting on this computer.", flush=True)
        else:
            backend.threads = physical

    # 3. Real cases, timed. The first call includes loading the model into memory.
    cases = load_golden_cases(cases_path)
    picks = [("v2_policy_grounded", cases[0]), ("v2_policy_grounded", cases[1]), ("v1_zeroshot", cases[2])]
    print("\nRouting three real cases to measure speed (the first one includes loading the model)...", flush=True)
    timings: dict[str, list[float]] = {"v1_zeroshot": [], "v2_policy_grounded": []}
    invalid = 0
    for i, (variant, case) in enumerate(picks):
        result = RouterAgent(backend, variant).route(case.input)
        secs = result.latency_ms / 1000
        step = f"Case {case.case_id} ({VARIANT_LABEL[variant]})"
        load = " (includes model load)" if i == 0 else ""
        if result.decision:
            match = "matches" if result.decision.route_queue == case.expected_route_queue else "does not match"
            say(step, True, f"{secs:.0f}s{load}, valid answer that {match} the label")
        elif (result.error or "").startswith("invalid output"):
            invalid += 1  # a model mistake, scored in the real run; not a setup problem
            say(step, True, f"{secs:.0f}s{load}, the model's answer broke a schema rule even after one retry "
                f"(this counts as a miss in the real run): {result.error[:160]}")
        else:
            say(step, False, f"{result.error}")
            if "did not answer within" in (result.error or ""):
                smaller = "gemma4:e2b" if backend.model.startswith("gemma4:e4b") else "gemma4:e4b"
                print("\nThis model is too slow on this computer for the routing prompt. Use a smaller model, "
                      f"for example:\n  ollama pull {smaller}\n  .venv/bin/python -m evals.run_eval --mode ollama "
                      f"--model {smaller} --check")
            return 1
        if i > 0:
            timings[variant].append(secs)

    v2 = timings["v2_policy_grounded"][0]
    v1 = timings["v1_zeroshot"][0]
    n = len(cases)
    full = n * (v1 + v2)
    print(f"\nEstimated time for the full run ({n} cases x 2 prompt variants = {2 * n} calls): "
          f"{_duration(full)}. Real calls vary with each case and with what else the computer is doing.")
    thread_arg = f" --threads {backend.threads}" if backend.threads else ""
    print("READY. Start the full run with:\n"
          f"  caffeinate -i .venv/bin/python -m evals.run_matrix --mode ollama --models {backend.model}{thread_arg} "
          "--update-readme")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.repeats < 1:
        raise SystemExit("--repeats must be >= 1")
    if args.check:
        if args.mode != "ollama":
            raise SystemExit("--check is for --mode ollama")
        return check_ollama(args.model or DEFAULT_OLLAMA_MODEL, Path(args.cases), args.threads, args.timeout)
    try:
        outcome = run(args)
    except KeyboardInterrupt:
        if args.mode not in LIVE_MODES:
            raise
        print("\nStopped. Finished calls are saved; run the same command again to continue.", file=sys.stderr)
        return 130
    if "estimate" in outcome:
        return 0
    code = 0
    if args.save_baseline:
        Path(args.save_baseline).parent.mkdir(parents=True, exist_ok=True)
        Path(args.save_baseline).write_text(json.dumps(outcome["payload"], indent=2, default=str), encoding="utf-8")
        print(f"Baseline written: {args.save_baseline}")
    if args.baseline:
        problems = check_regression(outcome["payload"], Path(args.baseline), args.tolerance)
        if problems:
            print("REGRESSION vs baseline:\n  " + "\n  ".join(problems), file=sys.stderr)
            code = 1
        else:
            print(f"Regression gate: no metric below baseline {args.baseline}")
    if args.enforce_gates and any(v in outcome["results"] for v in LLM_VARIANTS):
        failed = [g for g in outcome["results"][focus_variant(outcome["results"])]["gates"] if g["status"] == "FAIL"]
        if failed:
            print("Gate failures: " + ", ".join(g["label"] for g in failed), file=sys.stderr)
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
