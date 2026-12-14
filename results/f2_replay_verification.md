# F2 replay verification

All 130 unit tests passed (9.200 seconds). The complete offline replay in `offline_f2_replay/` has 1200 cases, 25200 primary events, 7200 candidate events and 1242 final failures. Runtime was 200.554029183 seconds, peak RSS 151964 KiB, API calls 0. Input verification took another 0.460562577 seconds.

The archive audit passed, including 20204 saved plans. Scores, gap denominators, failures and the empty frozen skill snapshot match F1. Each candidate and the combined gate use shared validation identities, with paired gap counts 425 / 421 / 427 and gap 0 in both groups. No skill was promoted.

`f2_replay_verification.json` retains its raw `failed` result: 3 metadata records / 117 fields differ (skills 72, skill_validation 43, manifest 2). These are the newly stored per-outcome samples, paired statistics, combined decision and oracle authentication fields. Runtime and memory measurements are excluded as volatile values.

`f2_artifact_check.json` independently validates the additions against saved events: 5 decisions, 30 run reports and 18000 samples. It verifies all 26 source artifact hashes, 60776 unchanged records in the other 10 artifact types, and the existing fields after explicit validation of the additions. Result: passed, unexpected differences 0. The raw comparison remains available without hiding schema differences.

This is a replay of an already published input, not a new blind evaluation. See `../docs/reviews/adversarial-2.md` and `../EXECUTION_LOG.md` for fixes, regressions, commands and limitations.
