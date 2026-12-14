# proofloop-agent · implementation A

Use the Python standard library to produce small scheduling plans and verify them against source constraints. Measure solver quality, counterexample repair, and frozen skills. [中文](README.md)

## 1. Problem

Valid JSON can still omit precedence, eligibility, or hard deadlines. A solver proves properties of its input; the final evaluator checks against an independently saved source snapshot to catch parsing omissions. Feasibility, optimization quality, and costs need separate denominators.

This original synthetic testbed implements project one of the local design document. Four job-description signals map to modules in [source and problem](docs/01_source_and_problem.md). There is no claimed reproduction of external paper scores. The contract allows 4–8 tasks, 2–3 resources, and a horizon of at most 12. No training, GPU, or third-party packages are required.

## 2. Reproduction

Use Python 3.10+ from the repository root (observed runs used 3.12.3). One command reproduces the complete offline comparison:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/offline_reproduction
```

The destination must be new. Outputs include comparison.md, metrics.csv, denominators, failures, compressed full traces, and frozen skills. Defaults run B0, mock-driven B1/B2/B3, and B4 at 0% / 10% / 25% faults. No network or credentials are needed. Repeating these seeds is a reproducibility check, not a new blind holdout or evidence for skill selection.

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 python3 examples/run_agent_loop.py
PYTHONDONTWRITEBYTECODE=1 python3 -m src.audit_results
```

These run tests, the repair demo, and the first formal archive audit. See the [tutorial](docs/tutorial.md) and [reproduction guide](docs/02_reproduction.md). .env.example contains only an empty variable placeholder; the program does not load .env. Real credentials are read only from process variable OPENMINDS_API_KEY. S4 made no API calls.

## 3. Changes

| Change | Purpose | Evidence |
|---|---|---|
| Typed contract, seed generator, source snapshots | Fix semantics and keep paraphrases in the same split | 1200 cases / 3600 utterances; constraint SHA-256 recorded |
| Branch-and-bound, MRV, precedence propagation, optimistic bound | Prove small instances within a bounded budget | Three proof states; independent tiny-case exhaustive checks; [three-method comparison](docs/solver_method_comparison.md) |
| Independent checker and source-based final evaluator | Catch search errors and shared parsing omissions | Demo catches END_MISMATCH / OBJECTIVE_MISMATCH and reaches objective 27 after one repair |
| At most two counterexample repairs | Measure bounded feedback | Mock holdout success B1 81.50% → B2 98.22% (+16.72pp) |
| Development candidates, three paired validation runs, frozen skills | Require evidence before enabling memory | All four candidates failed +5pp; B3 froze an empty active set, with no gain over B2 |
| S4 mutation sampling and boundary regressions | Find real gaps in existing tests | [Mutation report](results/mutation_report.md) records initial/final kills and survivor analysis |
| Archive audit and offline replay comparison | Check reports against actual execution | [S4 verification](results/s4_replay_verification.json) compares stable fields record by record; runtime costs remain separate |

See [implementation guide](docs/03_my_changes.md), [TEACHING](TEACHING.md), and [LEARNING_CHECK](LEARNING_CHECK.md). The learning check identifies the Codex-written draft for Yuki to revise.

## 4. Evaluation comparison

This table uses the **first formal** holdout archive, results/offline_s3_final/metrics.csv. **B1–B4 are mock-driven mechanism checks, not measurements of real-model language understanding.** B0 receives canonical constraints, a parsing upper bound.

| System | Holdout N | Parse micro-F1 | First checker pass | Final success | Mean gap | Repair success | p95 ms | Tokens/success |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B0 greedy (canonical input) | 600 | 1.0000 | 100.00% | 73.33% | 16.41% | — | 0.50 | — |
| B1 mock + solver | 1800 | 0.9535 | 86.04% | 81.50% | 0.00% | — | 10.18 | — |
| B2 mock repair | 1800 | 0.9535 | 86.04% | 98.22% | 0.00% | 90.39% | 11.83 | — |
| B3 mock + frozen skills | 1800 | 0.9535 | 86.04% | 98.22% | 0.00% | 90.39% | 12.26 | — |
| B4 mock, 0% faults | 1800 | 1.0000 | 100.00% | 100.00% | 0.00% | — | 9.34 | — |
| B4 mock, 10% faults | 1800 | 0.9813 | 94.55% | 99.33% | 0.00% | 91.24% | 10.47 | — |
| B4 mock, 25% faults | 1800 | 0.9535 | 86.04% | 98.22% | 0.00% | 90.39% | 12.51 | — |

- Seeds 200000–201199 contain 1200 cases split into 400 development, 200 validation, and 600 holdout cases, each with three same-split utterances. Full oracle counts: 901 OPTIMAL / 299 PROVEN_INFEASIBLE / 0 UNKNOWN_BUDGET; holdout: 471 / 129 / 0.
- B0 N counts cases; other rows count utterances. First checker pass uses submitted first-round plans. Final success uses all inputs and includes valid plans or correct infeasibility decisions. B1/B2/B3 overall first-round success is 81.50%, distinct from the conditional checker rate of 86.04%.
- Mean gap includes valid plans with an OPTIMAL oracle only: B0 440 / 471 (31 missing), B1 1109 / 1413 (304 missing), B2/B3 1384 / 1413 (29 missing). Zero gap does not imply every feasible input was solved. UNKNOWN_BUDGET is excluded from optimality and known-infeasibility denominators and reported separately.
- Objective: Σ weight_i*C_i + 2*weight_i*max(0,C_i-due_i), with no tardiness term when soft due is absent. Hard deadlines and horizon are feasibility constraints; ending at H is legal. Mock tokens per success are unavailable.
- The first formal S3 run saved 25200 primary events, took 176.097 seconds, reached 141080 KiB peak RSS, and made zero API calls. S4 replays the full matrix into results/offline_s4_replay/ for reproducibility; its runtime and RSS are in the verification report. The main table retains the first-run latency.
- The full replay after resuming the interrupted F1 run covered 1200 cases and 25200 primary events, with 1242 final failures; measured runtime was 202.270 seconds, peak RSS 140952 KiB, and API calls zero. The archive audit passed after rechecking 20204 saved plans, 28447 trace attempts, and 7200 validation candidate events; see [resume audit](results/offline_f1_resume/audit.json). The new run has zero stable-field differences across 13 artifact types versus the prior F1 archive; see [resume replay comparison](results/f1_resume_replay_verification.json). The 12 field differences against the older S3 archive come only from the added `objective_gap_comparable` marker and remain recorded in [the earlier comparison](results/f1_replay_verification.json). These are replay costs on exposed data, not replacement scores or a new blind holdout.
- Candidate validation gains were +0.222 / +0.000 / +0.500 / +0.667pp, all below +5pp. Skills were frozen before the first formal holdout; S4 made no selection from replay outcomes. Historical results/offline_s3/ retains an earlier six-seed smoke exposure and post-hoc exclusion analysis; neither is a new blind evaluation.
- F2 fixes oracle label tampering, cyclic `Instance` validation bypass, and unequal skill gap denominators; see the [itemized resolution](docs/reviews/adversarial-2.md). All 130 tests pass. The [offline replay](results/offline_f2_replay/comparison.md) still has 1200 cases, 25200 primary events, 1242 final failures, and zero enabled skills; runtime was 200.554 seconds, peak RSS 151964 KiB, API calls zero. Individual and combined skill gates use shared case identities, with paired gap counts 425 / 421 / 427 and gap zero in both groups. The first-run main table remains the score reference.
- The F2 [archive audit](results/offline_f2_replay/audit.json) passes with 20204 saved plans rechecked. The [independent artifact check](results/f2_artifact_check.json) confirms unchanged events, scores, denominators and frozen snapshot. The [raw comparison](results/f2_replay_verification.json) retains `failed`: three metadata records / 117 added fields differ; all additions were checked independently, with zero unexpected differences.
- The merge replay in `results/offline_merge_replay_final/` has 1,200 cases, 25,200 primary events, 9,000 candidate events, 1,242 final failures, and zero enabled skills; runtime was 191.781 seconds, peak RSS 152,188 KiB, and API calls zero. All 135 tests pass. It adds per-seed gap eligible / denominator / missing counts and saves each solver `claimed_objective` in its trace; the new archive audit passes and rechecks these claims against source and runtime constraints. See the [F4 resolution](docs/reviews/adversarial-4.md) and [A/B comparison](docs/dual_implementation_comparison.md). This replays exposed fixed data, not a new blind holdout.
- The loader pins trusted whole-file digests for both published inputs. Custom inputs require independent oracle label and proof verification; a constraint hash or a self-updated sidecar digest cannot authenticate labels. Custom proofs require the default 500000-node / 2-second policy. Verification uses its own fixed 500000-node / 60-second cap and rejects on timeout; wall-time-only UNKNOWN labels cannot be authenticated this way. See the [data contract](docs/data_contract.md).

| Future API evidence | Status |
|---|---|
| Real B1/B2/B3 parsing, success, gap, latency, tokens per success | 待全量实测回填 (pending full API measurement) |
| At least 10 API repeats per group: mean and dispersion | 待全量实测回填 (pending full API measurement) |
| Three API failure iterations, including regressions | 待全量实测回填; coordinator will run later |

The historical connectivity smoke is excluded from full evaluation. [Evaluation guide](docs/04_evaluation.md) explains failures and limits; [EXECUTION_LOG](EXECUTION_LOG.md) records actual commands. Layout follows the template: docs/01–04, src/, tests/, examples/, results/.
