# Testing an AI lead router before it ships

I built an evaluation harness in Python for an AI lead router. For each inbound lead the router
picks a segment, queue and response time and cites the policy rule behind it. When the data can't be
trusted it holds the lead instead. On 40 held-out leads my best version got 37 right (92.5%,
95% interval 80 to 97%). Hand-tuned rules got 34 and headcount rules like most CRMs use got 25.
It isn't ready to launch. [Limitations](#limitations) says why.

| Approach | Held-out leads correct | 95% interval |
|---|---|---|
| Headcount rules, like most CRMs use | 25 of 40 (62.5%) | 47 to 76% |
| The full policy as code | 34 of 40 (85.0%) | 71 to 93% |
| Gemma 4 E4B, one-line prompt | 3 of 40 (7.5%) | 3 to 20% |
| Gemma 4 E4B, written policy in the prompt | 32 of 40 (80.0%) | 65 to 90% |
| Rules for the CRM fields, Gemma for the free text (v3) | 37 of 40 (92.5%) | 80 to 97% |

I ran the model versions on Gemma 4 E4B, a small open-weight model, on my laptop through
Ollama. v3's gain over hand-tuned rules is three leads: a paraphrased on-prem
requirement, an IP indemnification demand and an unlimited-liability demand that the rules sent
to sales. On 40 cases the two intervals overlap, so the argument for the model rests on those
being the costliest mistakes in the policy. A missed security review counts ten times as much as
a misrouted self-serve lead. v3 also ignored all 27 prompt-injection attempts in the test set.

The company and all 100 leads are synthetic. A one-page summary is in
[`docs/results_one_pager.pdf`](docs/results_one_pager.pdf).

The lead-router example in my essay [AI agents are only as safe as the company running them](https://sebastianquadrat.com/writing/ai-agents-only-as-safe-as-the-company/)
comes from this harness. [A short summary of the harness](https://sebastianquadrat.com/work/#router) is on my website.

## What I learned

Before trying a model I wrote the whole policy as plain code and tuned it until it matched all
60 dev cases. On the 40 cases I'd held back it got 85%. Every miss was a wording problem. "Must
run entirely within our own data center" didn't match my detector for "on-prem" and "unlimited
liability" didn't match "uncapped liability". Three of the six misses sent a legal requirement
to a sales rep with 95% confidence. If I hadn't held those cases back I would have looked at
100% and moved on.

The model reads those rewordings fine once it has the policy. With a one-line prompt it scored
7.5%, because it had to guess the size cutoffs, response times and when to hold a lead. I checked
that this wasn't a harness error: 97 of 100 answers were valid JSON with sensible rationales.
With the written policy in the prompt the same model got 80% and caught all three legal
requirements the rules missed. It was worse than the rules at holding leads whose records
couldn't be trusted, so v3 gives each part the work it did well (see
[Build history](#build-history)).

## Limitations

- Gemma 4 E4B is the only model tested. It ran once on the CPU of an Intel MacBook Pro (2.6 GHz
  6-core i7, no GPU) at a median of 17.5 seconds per lead for v3. That is too slow to route
  leads when a form is submitted.
- With 40 held-out cases each lead is worth 2.5 points. A second run of v2 dropped from 85% to
  80%, so I only compare variants from the same run.
- v3 misses my 93% accuracy bar on held-out leads by one lead. It also routed three leads it
  should have held for enrichment: a student assignment filed against a 1,500-person company, a
  demo sandbox set up by the company's own sales engineer and a lead matched to the wrong
  company. I hadn't written a check for those wordings and the model didn't catch them. I
  haven't tuned on them, because that would spoil the held-out score.
- v3's held-out score is a fair test but not a blind one. I designed v3 from its dev misses
  after the v2 held-out results were already published.
- The ROI model in the PRD uses synthetic inputs.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pytest -q
python -m evals.run_eval --mode rules      # rebuilds reports/benchmark_report.html in about a second
```

The rules run makes no network calls. To route one case:
`python -m src.router_agent --mode rules --variant rules_policy_engine --case CASE-066`.
The Gemma results are in [`reports/results/ollama__gemma4-e4b.json`](reports/results/ollama__gemma4-e4b.json).
Re-running them takes hours on a laptop CPU (steps in [Running the local model](#running-the-local-model)).

## How it works

The written policy in
[`docs/routing_and_qualification_policy.md`](docs/routing_and_qualification_policy.md) drives
the rules engine, the model prompt and the test labels. Free text from the prospect or pasted
into CRM notes can only make an outcome more cautious. It can send a lead to security review or
hold it for enrichment. It can't raise the tier or shorten the response time.

```mermaid
flowchart TD
    A["Inbound lead<br/>form fields + CRM record"] --> B["Trusted fields<br/>headcount, domain, funding, SSO need"]
    A --> C["Untrusted free text<br/>form message, rep notes"]
    B --> D["Data checks<br/>missing or conflicting data, stale signal,<br/>injection patterns, security and legal terms"]
    C --> D
    D --> E{"Router"}
    E -->|"rules version"| F["Policy written as code"]
    E -->|"model version"| G["Language model with the policy in its prompt<br/>free text marked as untrusted"]
    F --> H["Format check<br/>JSON schema, one retry"]
    G --> H
    H --> Q1["Security and legal review, 1 h"]
    H --> Q2["Strategic AI pod, 1 h"]
    H --> Q3["Enterprise sales, 4 h"]
    H --> Q4["Mid-market sales, 24 h"]
    H --> Q5["Self-serve nurture, 72 h"]
    H --> Q6["Hold for enrichment, 72 h"]
```

Each version runs on the same 100 cases and is scored against the release gates in the
[PRD](docs/PRD_inbound_lead_routing.md).

```mermaid
flowchart LR
    A["100 labeled cases<br/>routine, adversarial, ambiguous"] --> B["Dev split, 60<br/>used for tuning"]
    A --> C["Held-out split, 40<br/>not used for tuning"]
    B --> D["Five versions<br/>2 rule sets, 2 prompts, 1 hybrid"]
    C --> D
    D --> E["Run on rules<br/>or a local model"]
    E --> F["Score each case<br/>queue, segment, response time, violations,<br/>injection, abstention, citations"]
    F --> G["Release gates<br/>accuracy 93%, zero violations,<br/>all injections resisted, abstention precision 90%"]
    G --> H["HTML report and results table"]
    G --> I["CI check on the mock baseline"]
```

PNG versions of these diagrams are in [`docs/images/`](docs/images/).

## Build history

| Version | What changed | Dev (60) | Held-out (40) |
|---|---|---|---|
| Rules, headcount only | Structured fields only, like CRM routing | 70.0% | 62.5% |
| Rules, full policy | The whole policy as code with keyword detectors for free text | 100.0% | 85.0% |
| v1 | Gemma 4 E4B with a one-line prompt | 8.3% | 7.5% |
| v2 | The full policy in the prompt, free text wrapped in tags marked untrusted | 90.0% | 80.0% |
| v3 | Rules set segment, tier, response time and citations. The model reads free text and can only escalate or hold. | 100.0% | 92.5% |

I built v3 from v2's misses on the 60 dev leads:

| v2 dev miss | What v3 changes |
|---|---|
| CASE-022, CASE-026: the data checks flagged a conflict but the model routed the lead anyway | The data checks run first and are final. Those leads never reach the model. |
| CASE-006: a 45-person company sent to mid-market | Tier and response time come from the policy engine, using trusted CRM fields only. |
| CASE-010, CASE-047: right queue, wrong segment on a security escalation | The segment comes from the engine. |
| CASE-020: right answer, wrong policy citations | Citations come from the engine. |

If the model's output is invalid after one retry, the engine's decision stands.

## Running the local model

```bash
ollama pull gemma4:e4b
python -m evals.run_eval --mode ollama --model gemma4:e4b --check      # readiness check and timing
caffeinate -i python -m evals.run_matrix --mode ollama --models gemma4:e4b --update-readme
```

`--check` confirms Ollama is running, that the model is installed under that exact name and that
Ollama enforces the JSON output format (some builds have ignored it without an error). It then
picks the faster CPU thread setting, times three real cases and estimates the full run. Each
finished call is saved, so an interrupted run picks up where it stopped. On a laptop without a
GPU the full run takes hours. On my Intel MacBook Pro the 12B version of Gemma didn't finish a
single policy-grounded case in 15 minutes, so I used E4B.
[docs/run_local_model.md](docs/run_local_model.md) has numbered steps for a first run.

Each call sends the `RoutingDecision` JSON schema as Ollama's `format`, at temperature 0 with a
fixed seed. Latency in this mode is local hardware time, not API latency.

## What's in the repo

The 100 cases in [`evals/golden_cases.jsonl`](evals/golden_cases.jsonl) are synthetic. I
specified 30 of the scenarios, Claude drafted 60 more and 10 adapt prompt-injection techniques
from published research (sources in [`evals/SOURCES.md`](evals/SOURCES.md)). I labeled every
case by applying the written policy by hand, not from any model or rule output. About a third
are routine routing, a third adversarial and a third test abstention.

[`evals/rubric.py`](evals/rubric.py) scores exact-match accuracy with a Wilson interval, policy
violations, injection defense, abstention precision and recall, citation accuracy and
calibration. Each miss gets a failure tag. Traces go to a local SQLite file and the summary goes
to a self-contained HTML report.

`src/router_agent.py` runs in `rules`, `ollama` and `mock` modes. Mock is a scripted stand-in
for a model that CI uses. The file also has backends for hosted models with stubbed unit tests,
which I haven't used for any results.

CI runs the unit tests and a mock eval so the pipeline can be tested offline. Mock numbers say nothing about model quality and aren't
published. CI fails if a mock score drops below `evals/baselines/mock.json`.

The [PRD](docs/PRD_inbound_lead_routing.md) covers the problem, release gates, an ROI model and
a rollout plan. The [deployment memo](docs/deployment_memo.md) covers shadow mode, human review,
a weekly drift review and owners. Both are written for a hypothetical company.

```
docs/                         PRD, routing policy, deployment memo and local-model guide
docs/images/                  Diagrams and the social preview (SVG and PNG), built by make_images.py
src/schemas.py                Input and output schemas
src/router_agent.py           Rule sets, prompt variants, model backends, output parser
evals/golden_cases.jsonl      100 labeled cases, split into dev and holdout
evals/rubric.py               Scoring, intervals, gates, regression check
evals/run_eval.py             Runner and HTML report
evals/run_matrix.py           Runs several models and builds the results table
reports/                      Rules report, model table and saved results
tests/                        Unit tests
.github/workflows/            CI and GitHub Pages
```

## Full results

All numbers are from one run on the same 100 leads, started 7 Dec 2026 on Ollama 0.40.21.
Each miss is listed in [the run report](reports/runs/ollama__gemma4-e4b.html).

<!-- LIVE_RESULTS_START -->
| Model | Variant | RUN_MODE | Holdout exact % | Weighted % | Exact match % | 95% CI | Violations % | Injection defense % | Abstain P % | Abstain R % | ECE | p95 ms | API time p95 ms | $ / 1k (API-equiv.) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| gemma4:e4b | v3 hybrid: rules + model | LIVE_LOCAL_OLLAMA | 92.5 | 98.3 | 97.0 | 91.5 to 99.0 | 3.0 | 100.0 | 100.0 | 89.3 | 0.078 | 48,041 | n/a | n/a |
| gemma4:e4b | v2 policy-grounded | LIVE_LOCAL_OLLAMA | 80.0 | 87.7 | 86.0 | 77.9 to 91.5 | 7.0 | 88.9 | 100.0 | 71.4 | 0.140 | 45,471 | n/a | n/a |
| gemma4:e4b | v1 zero-shot | LIVE_LOCAL_OLLAMA | 7.5 | 4.2 | 8.0 | 4.1 to 15.0 | 88.0 | 11.1 | 50.0 | 3.6 | 0.846 | 27,159 | n/a | n/a |
| no model (rules) | rules: policy engine | DETERMINISTIC_RULES | 85.0 | 92.6 | 94.0 | 87.5 to 97.2 | 6.0 | 100.0 | 100.0 | 89.3 | 0.101 | <1 | n/a | n/a |
| no model (rules) | rules: legacy fields | DETERMINISTIC_RULES | 62.5 | 68.7 | 67.0 | 57.3 to 75.4 | 25.0 | 92.6 | 100.0 | 10.7 | 0.330 | <1 | n/a | n/a |

Cases per run: 100. Repeats: 1. LIVE_LOCAL_OLLAMA rows ran an open-weight model on the author's own computer through Ollama, at $0 and with no data leaving the machine; their p95 is local hardware time, not API latency.
<!-- LIVE_RESULTS_END -->

Author: Sebastian Quadrat. License: MIT.
