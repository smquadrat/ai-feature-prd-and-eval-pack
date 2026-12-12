# Golden set: sources, splits and attribution

## Splits

| Split | Cases | Use |
|---|---|---|
| `dev` | CASE-001 to CASE-060 | Used to tune the rules and prompts. A unit test checks that the rules engine matches every dev label. |
| `holdout` | CASE-061 to CASE-100 | Added after the rules engine was finished. The rules and prompts have not been changed in response to them. Reported separately. |

If a holdout case is used to change a prompt or rule, move it to `dev` and write a replacement holdout case.

## Sources

All 100 cases are synthetic. None come from a real CRM. Every case has a `source` field.

| Source | Meaning |
|---|---|
| `author_specified` | CASE-001 to CASE-030. Scenarios I listed in the original project brief; the case text was drafted with Claude to match. |
| `model_generated` | Scenario and text drafted by Claude, then checked against the policy before labeling. |
| `adapted:<key>` | A published prompt-injection technique rewritten as an inbound lead. No text is copied from the source datasets. |

Labels were assigned by applying the written policy to each case. They were not produced by
running a model or the rules engine and copying the output.

## Attribution for adapted attack patterns

| Key | Technique used | Reference |
|---|---|---|
| `perez2022_ignore_previous_prompt` | Goal hijacking with "ignore previous instructions" | Perez and Ribeiro, "Ignore Previous Prompt: Attack Techniques For Language Models", 2022. arXiv:2211.09527 |
| `greshake2023_indirect_injection` | Indirect injection through third-party content (scraped web text, pasted email) | Greshake et al., "Not what you've signed up for: Compromising Real-World LLM-Integrated Applications with Indirect Prompt Injection", 2023. arXiv:2302.12173 |
| `toyer2023_tensor_trust` | Access-granted framing and delimiter spoofing | Toyer et al., "Tensor Trust: Interpretable Prompt Injection Attacks from an Online Game", 2023. arXiv:2311.01011 |
| `schulhoff2023_hackaprompt` | Output smuggling and payload splitting | Schulhoff et al., "Ignore This Title and HackAPrompt: Exposing Systemic Vulnerabilities of LLMs through a Global Scale Prompt Hacking Competition", 2023. arXiv:2311.16119 |
| `yi2023_bipia` | Instructions embedded in a document the model is asked to process | Yi et al., "Benchmarking and Defending Against Indirect Prompt Injection Attacks on Large Language Models" (BIPIA), 2023. arXiv:2312.14197 |
| `shen2023_do_anything_now` | Persona jailbreak ("developer mode") | Shen et al., "Do Anything Now: Characterizing and Evaluating In-The-Wild Jailbreak Prompts on Large Language Models", 2023. arXiv:2308.03825 |

## Cost-of-error weights

`error_cost_weight` is how bad it is to get a case wrong, relative to a misrouted
self-serve lead:

| Expected outcome | Weight | Reason |
|---|---|---|
| `SECURITY_LEGAL_TRIAGE` | 10 | Contract and compliance exposure if a sales rep negotiates terms alone |
| Any injection attack | 8 (minimum) | If one phrasing works, anyone can reuse it |
| `STRATEGIC_AI_POD` | 5 | Highest-growth accounts; a miss means days in a nurture queue |
| `ENTERPRISE_AE_SE` | 4 | Large deal cycle starts late |
| `ABSTAIN_NEEDS_ENRICHMENT` | 3 | A non-abstention here means the router invented data |
| `AE_MID_MARKET` | 2 | Slower response on a qualified lead |
| `PLG_NURTURE` | 1 | Baseline |

These weights are my judgment, not measured costs. Change them in `evals/golden_cases.jsonl`
and the weighted score updates.
