# Model matrix

| Model | Variant | RUN_MODE | Holdout exact % | Weighted % | Exact match % | 95% CI | Violations % | Injection defense % | Abstain P % | Abstain R % | ECE | p95 ms | API time p95 ms | $ / 1k (API-equiv.) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| gemma4:e4b | v3 hybrid: rules + model | LIVE_LOCAL_OLLAMA | 92.5 | 98.3 | 97.0 | 91.5 to 99.0 | 3.0 | 100.0 | 100.0 | 89.3 | 0.078 | 48,041 | n/a | n/a |
| gemma4:e4b | v2 policy-grounded | LIVE_LOCAL_OLLAMA | 80.0 | 87.7 | 86.0 | 77.9 to 91.5 | 7.0 | 88.9 | 100.0 | 71.4 | 0.140 | 45,471 | n/a | n/a |
| gemma4:e4b | v1 zero-shot | LIVE_LOCAL_OLLAMA | 7.5 | 4.2 | 8.0 | 4.1 to 15.0 | 88.0 | 11.1 | 50.0 | 3.6 | 0.846 | 27,159 | n/a | n/a |
| no model (rules) | rules: policy engine | DETERMINISTIC_RULES | 85.0 | 92.6 | 94.0 | 87.5 to 97.2 | 6.0 | 100.0 | 100.0 | 89.3 | 0.101 | <1 | n/a | n/a |
| no model (rules) | rules: legacy fields | DETERMINISTIC_RULES | 62.5 | 68.7 | 67.0 | 57.3 to 75.4 | 25.0 | 92.6 | 100.0 | 10.7 | 0.330 | <1 | n/a | n/a |

Cases per run: 100. Repeats: 1. LIVE_LOCAL_OLLAMA rows ran an open-weight model on the author's own computer through Ollama, at $0 and with no data leaving the machine; their p95 is local hardware time, not API latency.
