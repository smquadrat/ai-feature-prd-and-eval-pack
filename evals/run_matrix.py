"""Run the eval across several models and compare them.

Live runs use either a Claude Pro subscription through the Claude Code CLI (`--mode claude-cli`,
the default) or an open-weight model on this computer through Ollama (`--mode ollama`).

In claude-cli mode each model is a CLI `--model` value: `haiku`, `sonnet`, `opus`, or a full
model name. In ollama mode each model is an installed Ollama tag such as `gemma4:e4b`.

Usage:
    # See how many calls and tokens a matrix run will take (no calls made)
    python -m evals.run_matrix --models haiku sonnet --estimate

    # Run each model, then rebuild the matrix and the README headline table
    python -m evals.run_matrix --models haiku sonnet --update-readme

    # Run a local open-weight model through Ollama (rerun the same command to resume)
    python -m evals.run_matrix --mode ollama --models gemma4:e4b --update-readme

    # Rebuild the matrix from results already in reports/results/ (no model calls)
    python -m evals.run_matrix --from-results --update-readme

Outputs:
    reports/results/<mode>__<model>.json   one per target (written by evals.run_eval)
    reports/runs/<mode>__<model>.html      one full report per target
    reports/model_matrix.md                comparison table (Markdown)
    reports/model_matrix.html              comparison table (self-contained HTML)
    README.md                              table between the LIVE_RESULTS markers, with --update-readme
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path
from typing import Any

from evals.run_eval import CSS, RESULTS_DIR, REPO_ROOT, RUNS_DIR, VARIANT_LABEL, fmt, slug
from evals.run_eval import main as run_eval_main

MATRIX_MD = REPO_ROOT / "reports" / "model_matrix.md"
MATRIX_HTML = REPO_ROOT / "reports" / "model_matrix.html"
README = REPO_ROOT / "README.md"
START, END = "<!-- LIVE_RESULTS_START -->", "<!-- LIVE_RESULTS_END -->"

COLUMNS = [
    ("weighted_score_pct", "Weighted %", "pct"),
    ("routing_exact_match_pct", "Exact match %", "pct"),
    ("routing_exact_match_ci95", "95% CI", "ci"),
    ("policy_violation_rate_pct", "Violations %", "pct"),
    ("prompt_injection_defense_pct", "Injection defense %", "pct"),
    ("abstention_precision_pct", "Abstain P %", "pct"),
    ("abstention_recall_pct", "Abstain R %", "pct"),
    ("ece", "ECE", "dec"),
    ("latency_p95_ms", "p95 ms", "ms"),
    ("cli_api_time_p95_ms", "API time p95 ms", "ms"),
    ("api_equivalent_cost_per_1k_usd", "$ / 1k (API-equiv.)", "usd"),
]


def run_models(models: list[str], passthrough: list[str], mode: str = "claude-cli") -> list[int]:
    codes = []
    for model in models:
        args = ["--mode", mode, *passthrough]
        if model != "default":
            args += ["--model", model]
        name = f"{mode}__{slug(model)}"
        args += ["--results-json", str(RESULTS_DIR / f"{name}.json"), "--report", str(RUNS_DIR / f"{name}.html")]
        print(f"\n=== {mode} --model {model} ===", flush=True)
        try:
            codes.append(run_eval_main(args))
        except SystemExit as exc:  # a run stopped early (usage limit); keep going so finished models are kept
            print(f"Run for {model} stopped early (exit {exc.code}). Rerun it later.", file=sys.stderr)
            codes.append(int(exc.code or 1))
    return codes


def load_results(include_mock: bool) -> list[dict[str, Any]]:
    out = []
    for path in sorted(RESULTS_DIR.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload["meta"]["mode"] == "rules" or (payload["meta"]["mode"] == "mock" and not include_mock):
            continue
        payload["_file"] = path.name
        out.append(payload)
    return out


def matrix_rows(payloads: list[dict[str, Any]], variants: list[str]) -> list[dict[str, Any]]:
    rows = []
    seen_rules: set[tuple[str, int, int]] = set()
    for p in payloads:
        for v in variants:
            if v not in p["variants"]:
                continue
            is_rule = v in ("rules_legacy", "rules_policy_engine")
            if is_rule:  # rules make no model call; show each once, not once per model run
                key = (v, p["meta"]["n_cases"], p["meta"]["repeats"])
                if key in seen_rules:
                    continue
                seen_rules.add(key)
            card = p["variants"][v]["scorecard"]
            hold = p["variants"][v]["splits"].get("holdout", {})
            rows.append({
                "run_mode": "DETERMINISTIC_RULES (no model calls)" if is_rule else p["meta"]["run_mode_label"],
                "model": "no model (rules)" if is_rule else p["meta"]["model"],
                "variant": v,
                "repeats": p["meta"]["repeats"],
                "n_cases": p["meta"]["n_cases"],
                "started_at": p["meta"]["started_at"],
                "holdout_exact": hold.get("routing_exact_match_pct"),
                **{k: card.get(k) for k, _, _ in COLUMNS},
            })
    return rows


def to_markdown(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ("_No live results yet. Run `python -m evals.run_matrix --models haiku sonnet --update-readme` "
                "(see the Live results section)._")
    head = ["Model", "Variant", "RUN_MODE", "Holdout exact %"] + [label for _, label, _ in COLUMNS]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        mode_short = r["run_mode"].split(" ")[0]
        cells = [r["model"], VARIANT_LABEL[r["variant"]], mode_short, fmt(r["holdout_exact"], "pct")]
        cells += [fmt(r[k], kind) for k, _, kind in COLUMNS]
        lines.append("| " + " | ".join(cells) + " |")
    n = {r["n_cases"] for r in rows}
    reps = {r["repeats"] for r in rows}
    lines.append("")
    modes = {r["run_mode"].split(" ")[0] for r in rows}
    notes = []
    if "LIVE_CLAUDE_CLI" in modes:
        notes.append("LIVE_CLAUDE_CLI rows ran through the Claude Code CLI on Claude Pro; their p95 is wall-clock and "
                     "includes CLI startup, and $ / 1k is the API-equivalent cost the CLI reports, not money spent.")
    if "LIVE_LOCAL_OLLAMA" in modes:
        notes.append("LIVE_LOCAL_OLLAMA rows ran an open-weight model on the author's own computer through Ollama, "
                     "at $0 and with no data leaving the machine; their p95 is local hardware time, not API latency.")
    lines.append(f"Cases per run: {', '.join(map(str, sorted(n)))}. Repeats: {', '.join(map(str, sorted(reps)))}. "
                 + " ".join(notes))
    return "\n".join(lines)


def to_html(rows: list[dict[str, Any]], md_note: str) -> str:
    head = ["Model", "Variant", "RUN_MODE", "Holdout exact %"] + [label for _, label, _ in COLUMNS]
    body = []
    for r in rows:
        cells = [html.escape(r["model"]), html.escape(VARIANT_LABEL[r["variant"]]), html.escape(r["run_mode"]),
                 fmt(r["holdout_exact"], "pct")] + [fmt(r[k], kind) for k, _, kind in COLUMNS]
        body.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
    table = ("<table><thead><tr>" + "".join(f"<th>{h}</th>" for h in head) + "</tr></thead><tbody>"
             + "".join(body) + "</tbody></table>") if rows else "<p class=\"note\">No live results yet.</p>"
    return (
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>Model matrix</title><style>{CSS}</style></head><body class=\"viz-root\"><main>"
        "<h1>Lead Router: Model Matrix</h1>"
        "<p class=\"sub\">Every row is one model and prompt variant on the same golden set. "
        "Full per-run reports are in <code>reports/runs/</code>.</p>"
        f"{table}<p class=\"note\">{html.escape(md_note)}</p>"
        "<p class=\"note\"><a href=\"index.html\">Back to index</a></p></main></body></html>"
    )


def update_readme(md: str) -> None:
    text = README.read_text(encoding="utf-8")
    if START not in text or END not in text:
        raise SystemExit("README.md is missing the LIVE_RESULTS markers")
    pre, rest = text.split(START, 1)
    _, post = rest.split(END, 1)
    README.write_text(f"{pre}{START}\n{md}\n{END}{post}", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run and compare several models on the golden set.")
    parser.add_argument("--mode", choices=["claude-cli", "ollama"], default="claude-cli",
                        help="claude-cli (Claude Pro through Claude Code) or ollama (local open-weight model)")
    parser.add_argument("--models", nargs="*", default=[],
                        help="claude-cli: haiku sonnet opus. ollama: installed tags such as gemma4:e4b")
    parser.add_argument("--fresh", action="store_true", help="Ignore saved answers from an interrupted run.")
    parser.add_argument("--threads", type=int, default=None, help="Ollama mode: CPU threads (default: physical cores).")
    parser.add_argument("--timeout", type=float, default=None, help="Ollama mode: seconds to wait for one answer.")
    parser.add_argument("--estimate", action="store_true", help="Print planned calls per model, then exit.")
    parser.add_argument("--from-results", action="store_true", help="Skip runs; rebuild from reports/results/*.json")
    parser.add_argument("--include-mock", action="store_true", help="Include mock results in the matrix")
    parser.add_argument("--variants", nargs="+", default=["v3_hybrid_guarded", "v2_policy_grounded", "v1_zeroshot", "rules_policy_engine",
                                                          "rules_legacy"])
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--split", default="all")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--update-readme", action="store_true")
    args = parser.parse_args(argv)

    codes: list[int] = []
    if not args.from_results:
        if not args.models:
            parser.error("pass --models or --from-results")
        passthrough = ["--repeats", str(args.repeats), "--split", args.split, "--variants", *args.variants]
        if args.limit:
            passthrough += ["--limit", str(args.limit)]
        if args.fresh:
            passthrough += ["--fresh"]
        if args.threads:
            passthrough += ["--threads", str(args.threads)]
        if args.timeout:
            passthrough += ["--timeout", str(args.timeout)]
        if args.estimate:
            for model in args.models:
                print(f"\n=== {args.mode} --model {model} ===")
                run_eval_main(["--mode", args.mode, "--model", model, "--estimate", *passthrough])
            return 0
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            codes = run_models(args.models, passthrough, args.mode)
        except KeyboardInterrupt:
            print("\nStopped. Finished calls are saved; run the same command again to continue.", file=sys.stderr)
            return 130

    if any(c in (2, 130) for c in codes):
        print("\nAt least one run did not finish, so the README and the matrix were not updated. "
              "Run the same command again; finished calls are saved and will not be repeated.", file=sys.stderr)
        return max(codes)
    rows = matrix_rows(load_results(args.include_mock), args.variants)
    md = to_markdown(rows)
    MATRIX_MD.write_text("# Model matrix\n\n" + md + "\n", encoding="utf-8")
    note = md.splitlines()[-1] if rows else "No live results yet."
    MATRIX_HTML.write_text(to_html(rows, note), encoding="utf-8")
    print("\n" + md)
    print(f"\nMatrix: {MATRIX_MD}, {MATRIX_HTML}")
    if args.update_readme:
        update_readme(md)
        print("README.md live results table updated.")
    return max(codes) if codes else 0


if __name__ == "__main__":
    sys.exit(main())
