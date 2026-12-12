# Deployment memo: inbound lead router

To: VP Revenue Operations, Head of Sales Development, Security, Legal
From: GTM Strategy and Operations
Ask: approve a four-week shadow pilot with v3. Moving past shadow mode depends on a re-run
against fresh held-out cases.

This is a sample memo for the hypothetical company in the PRD. It describes how I would run
the pilot, not something that has happened.

## Where things stand

The rules-only version of the policy gets 85% of held-out test cases right and sends three
security or legal requirements to a sales queue. That is not good enough to put in front of
reps, even with review. The hybrid version (`v3_hybrid_guarded`), run on a small local model,
gets 37 of 40 held-out cases right (92.5%) and sends no security or legal requirement to a
sales queue. It resisted all 27 injection cases. It still routed three untrustworthy records
instead of holding them, so it is a candidate for the shadow pilot below and not for live
routing.

My recommendation is to start the shadow pilot with v3, since in shadow mode it changes
nothing in the CRM. It should not move past shadow until it clears every PRD gate on a fresh
held-out set. That means adding dev cases for records that look clean but aren't, writing new
held-out cases and re-running first.

## Shadow mode

During the pilot, every inbound lead gets a decision that is written to an audit table along
with the full JSON, the prompt version hash, the model, latency and cost. People keep routing
leads the way they do today. Each day the router's decision is compared with what the person
did. The router does not change any CRM field and does not contact anyone.

## Review rules once decisions are applied

Once we move past shadow mode, anything routed to `SECURITY_LEGAL_TRIAGE` is always reviewed
by that team and never applied automatically. Abstentions go to the RevOps enrichment queue
and the listed fields tell the analyst what to look up. A decision below the confidence
threshold goes to a RevOps reviewer. A decision that cites `POL-SEC-01`, meaning the free text
had instructions in it, can be auto-routed but goes into the weekly sample. Everything else is
auto-routed.

I would start the confidence threshold at 0.80 and then set it from the threshold table in the
eval report, picking the lowest value where auto-routed accuracy is at least 97% with no
violations. It has to be reset whenever the model or prompt changes, because confidence values
are not comparable across models. The rules engine uses fixed confidence values and
reported 0.95 on all three security/legal misses, which is a reminder that a threshold only
helps if confidence is checked against outcomes first.

## Weekly review

A 30-minute meeting owned by GTM Strategy and Operations, with the RevOps lead and one AE from
each pod. We look at agreement with human routing by queue against the prior four weeks and at each
override and its reason. We check abstention volume and which fields are most often missing.
We also read each lead where `POL-SEC-01` was cited to confirm the text did not change the outcome. A drop in
average confidence is worth watching too. Every reviewed miss becomes a candidate test case,
added to dev if it will inform a prompt change and to held-out if it will not.

## Changes

Any change to the prompt, policy or model is run against the test set before merge and must
not score below the saved baseline (`--baseline`). CI runs the same check in mock mode. Policy
changes start in `docs/routing_and_qualification_policy.md` and are reviewed by RevOps and by
Legal when they touch the security/legal override.

## Owners

| Area | Owner | Backup |
|---|---|---|
| Policy and test cases | GTM Strategy and Operations | RevOps lead |
| Prompt, model choice, eval runs | GTM Strategy and Operations | Data/AI engineering |
| CRM integration, audit log, feature flag | RevOps systems | Data/AI engineering |
| Security/legal triage queue | Legal operations | Security |
| Suspected injection or misroute | RevOps lead | GTM Strategy and Operations |

## Leaving shadow mode

At least 1,000 leads observed, with at least 93% agreement with human routing on leads the
router did not abstain on. No case where it would have sent a security or legal requirement to
sales and no case where free text changed the tier, queue or SLA. Abstentions under 10% of
inbound, with at least 90% of a sampled set judged correct. Latency and cost within the PRD
gates, measured on the production path.

## Rollback

A feature flag sends all routing back to the manual queue. We would flip it for any confirmed
injection, any security/legal misroute or agreement below 85% two days in a row.
