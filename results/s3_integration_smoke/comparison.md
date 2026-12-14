# Offline S3 comparison

All values below are generated from the event CSV. Latency is milliseconds.

| System | Split | N | Parse F1 | First pass | Final pass | Mean gap | Repair success | p95 ms | Tokens/success |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| B0_greedy | development | 4 | 1.0000 | 0.7500 | 0.7500 | 0.1497 | 0.0000 | 0.6383 | — |
| B0_greedy | holdout | 6 | 1.0000 | 0.8333 | 0.8333 | 0.1578 | 0.0000 | 1.8310 | — |
| B0_greedy | validation | 2 | 1.0000 | 1.0000 | 1.0000 | 0.0667 | — | 0.3964 | — |
| B1_mock_solver | development | 12 | 0.9013 | 0.8333 | 0.8333 | 0.0000 | 0.0000 | 17.2862 | — |
| B1_mock_solver | holdout | 18 | 0.9754 | 0.7222 | 0.7222 | 0.0000 | 0.0000 | 7.7464 | — |
| B1_mock_solver | validation | 6 | 0.9400 | 0.8333 | 0.8333 | 0.0000 | 0.0000 | 13.7199 | — |
| B2_mock_loop | development | 12 | 0.9013 | 0.8333 | 1.0000 | 0.0000 | 1.0000 | 17.2331 | — |
| B2_mock_loop | holdout | 18 | 0.9754 | 0.7222 | 1.0000 | 0.0000 | 1.0000 | 12.9393 | — |
| B2_mock_loop | validation | 18 | 0.9377 | 0.7222 | 1.0000 | 0.0000 | 1.0000 | 63.4954 | — |
| B3_mock_skills | development | 12 | 0.9013 | 0.8333 | 1.0000 | 0.0000 | 1.0000 | 16.6470 | — |
| B3_mock_skills | holdout | 18 | 0.9754 | 0.7222 | 1.0000 | 0.0000 | 1.0000 | 14.2001 | — |
| B3_mock_skills | validation | 18 | 0.9377 | 0.7222 | 1.0000 | 0.0000 | 1.0000 | 64.4793 | — |
| B4_mock_0% | development | 12 | 1.0000 | 1.0000 | 1.0000 | 0.0000 | — | 17.0761 | — |
| B4_mock_0% | holdout | 18 | 1.0000 | 1.0000 | 1.0000 | 0.0000 | — | 7.4908 | — |
| B4_mock_0% | validation | 6 | 1.0000 | 1.0000 | 1.0000 | 0.0000 | — | 14.2630 | — |
| B4_mock_10% | development | 12 | 0.9013 | 0.8333 | 1.0000 | 0.0000 | 1.0000 | 17.6684 | — |
| B4_mock_10% | holdout | 18 | 0.9988 | 0.9444 | 1.0000 | 0.0000 | 1.0000 | 11.0610 | — |
| B4_mock_10% | validation | 6 | 0.9400 | 0.8333 | 1.0000 | 0.0000 | 1.0000 | 14.3841 | — |
| B4_mock_25% | development | 12 | 0.9013 | 0.8333 | 1.0000 | 0.0000 | 1.0000 | 16.5928 | — |
| B4_mock_25% | holdout | 18 | 0.9754 | 0.7222 | 1.0000 | 0.0000 | 1.0000 | 13.4221 | — |
| B4_mock_25% | validation | 6 | 0.9400 | 0.8333 | 1.0000 | 0.0000 | 1.0000 | 14.0851 | — |

First/final pass count valid original-constraint schedules or correct proven-infeasible decisions.
Checker-only submitted-plan rates and every denominator are in metrics.csv and denominators.csv.
Objective gap uses valid submitted plans with OPTIMAL source oracles; missing plans remain explicit.
UNKNOWN_BUDGET is excluded from optimality and known-infeasibility denominators.
B1/B2/B3 are mock-driven mechanism checks, not real-model language-understanding results.
B0 uses canonical input; its parsing numbers are a canonical-input upper bound. Mock token values are unavailable, never imputed as real API usage.
