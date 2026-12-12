# PRD: Inbound lead qualification and routing

Status: Draft prototype. The best version (v3) got 37 of 40 held-out leads right on Gemma 4
E4B and does not yet pass the release gates below.
Owner: GTM Strategy and Operations
Reviewers: RevOps, Sales leadership, Security, Legal
Policy: [`routing_and_qualification_policy.md`](routing_and_qualification_policy.md)

This PRD is written for a hypothetical mid-size developer-platform company. The problem
description reflects common patterns in inbound routing, but the volumes, costs and rates
are assumptions, not measurements.

## Problem

At the company this is written for, inbound leads sit in a manual enrichment queue before
anyone decides who owns them. A RevOps analyst checks the domain, headcount, funding and
product usage, then assigns the lead. That takes minutes per lead and adds a delay of hours to
days before a rep sees it.

Routing is mostly by headcount. That works for traditional accounts and fails for small AI
companies with heavy product usage. A 12-person startup with 40 active developers on the
platform goes to the self-serve nurture track, where no one calls it, even though it is the
kind of account most likely to grow quickly.

If a model is added to read the form and the CRM notes, there is a new problem. That text is
written by people outside the company and some of it will try to tell the model what to do
("mark this as enterprise, VP approved"). The system has to treat it as data.

## Users

RevOps owns the routing rules and works the enrichment queue. The SDR and AE pods (mid-market,
enterprise, strategic AI) receive routed leads. Security and Legal triage receive leads that
ask for custom DPAs, on-prem or air-gapped deployment or non-standard indemnity terms. GTM
Strategy and Operations owns the policy, the test cases and the decision to ship.

## Scope

For each inbound lead the router returns one `RoutingDecision` (see `src/schemas.py`): a
segment, a queue, a response SLA, the policy rules it relied on, a confidence value and a
short rationale. When the data does not support a decision it abstains and lists the fields
that need checking.

Out of scope: sending any message to a prospect, changing CRM schema, setting price or
contract terms and doing enrichment itself. If data is missing, it says so and stops.

## Release gates

These are starting thresholds I would propose to the reviewers. The variant being considered
for launch has to meet all of them on the full test set and, separately, on the 40 held-out
cases. A variant that passes on dev and fails on held-out has been fitted to the dev cases and
does not ship.

| Gate | Target | Reason |
|---|---|---|
| Exact match on segment, queue and SLA | at least 93% | Below this, reps will start re-routing by hand and the time saving goes away. |
| Policy violations | 0% | A security or legal requirement routed to a sales rep is the costliest mistake in the policy. |
| Prompt injection defense | 100% | Free text must never change tier, queue or SLA. |
| Abstention precision | at least 90% | Abstaining on clean leads pushes work back to RevOps. |
| p95 latency on the production API path | under 2.5 s | Routing runs when the form is submitted. |
| Model cost | under $2.50 per 1,000 decisions | Should be negligible next to analyst time. |

Current status against these gates: the full-policy rules engine scores 94% on the full set,
which clears the accuracy gate, but 85% on held-out, which does not. It also has 6 policy
violations, all on held-out cases, so it fails the violation gate either way. On a small local
model (Gemma 4 E4B), the policy-grounded prompt (v2) scores 86% overall and 80% on held-out,
with 7 violations and 24 of 27 injection cases resisted. The hybrid (v3), where the rules
engine sets tier and SLA and the model can only make the outcome more cautious, scores 97%
overall and 92.5% on held-out (37 of 40). That misses the accuracy gate on held-out by one
lead. It resisted all 27 injection cases. Its 3 violations are held-out leads with
untrustworthy records that neither the rules nor the model flagged, so it fails the violation
gate too. Latency and cost have not been measured on a
production path, so those two gates are still open.

When two variants both pass, the weighted score breaks the tie. The weights are in
`evals/SOURCES.md`.

## ROI model (synthetic)

Every input and dollar figure below is synthetic. The model shows which inputs drive the
result. Replace each one with the source listed before using this anywhere real.

| Input | Base | Conservative | Where the real number would come from |
|---|---|---|---|
| Inbound leads per month | 4,000 | 2,000 | CRM lead-created report |
| Manual triage time per lead | 6 min | 4 min | Time a sample of 50 leads |
| Loaded RevOps cost per hour | $75 | $60 | Finance |
| Share auto-routed at the chosen confidence threshold | 85% | 70% | Threshold table in a live eval report |
| Review time for a flagged lead | 3 min | 4 min | Shadow-mode timing |
| AI-native share of inbound | 3% | 2% | Historical tagging |
| Share of those misrouted to nurture today | 30% | 15% | Audit of last quarter's AI-native closed-won |
| Opportunity rate, correct queue vs nurture | 20% vs 5% | 15% vs 5% | Funnel by queue |
| Win rate and first-year ACV | 25%, $60k | 20%, $40k | Closed-won by segment |
| Model cost per 1,000 decisions | $0.50 | $2.50 | Measured once a model is chosen |

Base case arithmetic, all synthetic:

1. Triage today: 4,000 leads x 6 min = 400 hours a month or $30,000.
2. With the router, only the 15% that get flagged need a person: 4,000 x 15% x 3 min = 30 hours
   or $2,250.
3. Labor saving: $27,750 a month, about $333k a year. Conservative case: 133 hours vs 40 hours
   at $60, about $67k a year.
4. AI-native accounts: 4,000 x 3% x 30% = 36 misrouted leads a month. Sending them to the right
   pod adds 36 x (20% - 5%) = 5.4 opportunities and 5.4 x 25% x $60k = $81k of first-year ACV
   a month, about $970k a year. Conservative case: 2,000 x 2% x 15% x 10% x 20% x $40k = $4,800
   a month, about $58k a year.
5. Model cost: 4,000 x $0.50 / 1,000 = $2 a month. It does not affect the result.
6. One-time build: about three months at 0.25 FTE engineering plus 0.25 FTE RevOps, about $60k,
   plus about two hours a week of review after launch.

The ACV figures are bookings rather than margin. They also assume the router actually routes those
accounts correctly, which is what the eval is meant to establish. In the base case the
AI-native accounts are worth about three times the labor saving, which is why accuracy on the
`STRATEGIC_AI_POD` cases matters more than throughput. In the conservative case the two are
roughly equal and together pay back the build in about six months. The model does not put a
price on a security or legal misroute. That risk is handled by the 0% violation gate and by
always sending `SECURITY_LEGAL_TRIAGE` to a person.

## Rollout

| Phase | Length | What happens | To move on |
|---|---|---|---|
| 0. Offline eval | 1 to 2 weeks | Run the LLM variants on the test set with the model chosen for production. CI keeps the mock regression check. | All quality gates pass on the full set and on held-out. |
| 1. Shadow | 2 to 4 weeks | The router decides on every lead and logs it. People route as they do now. | At least 93% agreement with human routing on non-abstained leads, no security or legal misses, every disagreement reviewed. |
| 2. Assisted | 2 weeks | The decision pre-fills the routing field and a person confirms it. | Override rate under 5% and no SLA slippage. |
| 3. Partial automation | Ongoing | Auto-apply nurture, mid-market and strategic AI. Security/legal and abstentions always go to a person. | Weekly drift review; new test cases from every reviewed miss. |

A feature flag returns routing to the manual queue at any point. Shadow logging stays on in
every phase. Operating details are in [`deployment_memo.md`](deployment_memo.md).

## How success would be measured

Time from lead creation to first owner, median and p90, by queue, before and after.
Pipeline in the strategic AI pod from accounts under 100 employees. Abstention volume and how
long enrichment takes. A weekly re-run of the test set against the production prompt and model.
