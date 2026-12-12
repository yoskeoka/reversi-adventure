# Strategic v2 default with midgame frontier

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

## Objective and completion boundary

Make the selected 0071 candidate the default Strategic evaluation profile: add `frontier` coefficient `+10` for placements 16–35 (phases 4–7), preserving every other coefficient from the current `baseline-v2.json`. Default `StrategicEvaluator` users will receive this profile unless they explicitly supply another profile. Keep `baseline-v2.json` unchanged as the frozen 0071 comparison baseline. Update the black-box specification and add a regression test proving the default and the explicit profile use the same weights and fingerprint. The work is complete when the default behavior is implemented, its identity is distinct from the frozen baseline, scoped Rust checks pass, and the implementation PR is ready for human review.

This is an explicit user-directed selection from the same 51-card exploratory sweep. It is a provisional default update, not an independent strength confirmation: the +10 card was selected from those results and its paired interval does not account for selection among cards. Preserve that limitation in the docs and do not claim a validated strength increase.

## Basis and dependency

- Depends on [PR #371](https://github.com/yoskeoka/reversi-adventure/pull/371) merging. It publishes the verified 0071 results and digests used for this selection.
- The selected card is `frontier`, placements 16–35, coefficient +10: 64 wins, 5 draws, 31 losses; score rate 66.5%; paired 95% interval 58.0–75.0%; standard-start 65.0%, XOT 68.0%; candidate feature value was nonzero on 962 of 1,000 selected-move observations. The +5 card on the same feature and interval also exceeded 50% in its paired interval (57 wins, 4 draws, 39 losses; 59.0%; interval 52.5–65.5%), but +10 is the user-selected default.
- The sweep compared 51 cards, so these same-sweep intervals are exploratory and susceptible to selection bias. The user explicitly selected +10 for the default in the task conversation; this plan records that direction.

## Existing references

- `docs/specs/reversi-ai.md`, `StrategicEvaluator`, `Strategic プロファイルリーグ`, and `12 区間の拡張 Strategic プロファイル`: default versus explicit-profile behavior, profile schema, phase mapping, and score/fingerprint contract.
- `models/strategic/baseline-v2.json`: frozen comparison profile; each of its additional-feature coefficients is zero.
- `rust/reversi-ai/src/eval/strategic.rs`, `StrategicEvaluator::new`, `weights`, `phase_weights`, `BoardEvaluator::evaluate`, and `context_fingerprint`: default construction, legacy and phase-based scoring, and transposition-table identity.
- `rust/reversi-ai/src/eval/strategic_profile.rs`, `StrategicProfile::from_json`, `from_phase_rows`, and `fingerprint`: validated extended profiles and score context identity.
- `rust/reversi-ai/src/bin/reversi-ai-cli.rs`, evaluator selection around `StrategicEvaluator::new` and `--strategic-profile`: default selection and explicit override behavior.
- `docs/references/strategic-genetic-optimization.md`, `0071 特徴係数スイープ結果`: verified card results and the multiple-comparison limitation, published by PR #371.
- `docs/design-decisions/core-beliefs.md` and the workspace `docs/design-decisions/README.md`.

## Change map

- (MODIFY) `docs/specs/reversi-ai.md`: specify the default v2 profile, the exact frontier phases and coefficient, unchanged explicit-profile overrides, and the experimental evidence limitation.
- (ADD) `models/strategic/default-v2.json`: copy the frozen baseline-v2 profile and change only `frontier` to +10 for phases 4–7.
- (MODIFY) `rust/reversi-ai/src/eval/strategic.rs`: make `StrategicEvaluator::new` use the embedded default-v2 profile while retaining `with_profile` behavior.
- (MODIFY) `rust/reversi-ai/src/eval/strategic_profile.rs`: provide or expose validated loading for the embedded default profile as needed; the default fingerprint must reflect the new coefficients.
- (MODIFY) `rust/reversi-ai` Strategic evaluator tests: retain coverage for explicit frozen-baseline behavior and assert default profile weights, scoring, phase boundaries, explicit overrides, and fingerprint separation.
- (MODIFY) `docs/references/strategic-genetic-optimization.md`: record which default profile was selected, its exact phase changes, and that this is a same-sweep exploratory selection rather than independent strength evidence.
- (DELETE) this plan after verification and PR preparation.

## Black-box contract

- The default Strategic evaluator uses an extended 12-phase profile. Phases 4–7 use `frontier=10`, corresponding to placements 16–35. Every other coefficient in every phase equals `models/strategic/baseline-v2.json`.
- `StrategicEvaluator::new`, `Default`, and callers that select Strategic without an explicit profile use the same default profile and context fingerprint. The explicit CLI/profile path continues to use the profile it names; the 0071 measurement baseline remains available and unchanged.
- The new default changes only nonterminal heuristic evaluation where `frontier` is active. Terminal winner-empty scoring and exact-search behavior remain unchanged. Existing six `EvalFactors` fields retain their meanings; the additional frontier contribution remains observable through the extended Strategic feature trace.
- The default fingerprint differs from the frozen baseline fingerprint and is stable for the default profile, preventing transposition-table or advisor context reuse across different weights.
- Documentation identifies the +10 selection as exploratory evidence from a 51-card sweep and does not present it as independent validation.

## Execution tasks

1. After PR #371 merges, verify the plan branch is based on current `main` and re-read the merged 0071 card and report digests.
2. Update the black-box specification first. Keep `baseline-v2.json` byte-for-byte unchanged and create `default-v2.json` by changing only the `frontier` values in phases 4–7 to +10.
3. Route default construction through the new validated profile. Keep explicit profile loading and other profile overrides intact. Ensure the profile identity participates in evaluator context and that terminal scoring bypasses heuristic weights.
4. Update or replace compatibility tests that currently assert the old default is identical to `baseline-v2.json`. Preserve a test of that frozen profile through `with_profile`, and add default-profile and phase-boundary coverage.
5. Record the selected card and limitation in the reference. Do not add the +5 coefficient to the same profile; it was an alternative tested value, not a second feature or an additive weight.
6. Run scoped checks for `reversi-ai`: formatting, Clippy for the changed package, and its unit tests. Confirm the JSON has 12 unique phases, the complete 24-feature schema, and exactly the declared coefficient differences from the frozen baseline. Capture the resulting PR evidence.
7. Delete this completed plan after verification and PR preparation, then use `/review-task` for PR creation and bounded latest-head follow-up.

## Verification

- The new profile parses through the existing strict v2 loader and passes exact structural validation.
- A profile-diff check confirms that only `frontier` in phases 4–7 differs from `baseline-v2.json`, with each changed value +10.
- Rust tests confirm the default and embedded profile agree on evaluations and fingerprint, phase 3 and 8 remain at the frozen baseline, explicit baseline/profile overrides still work, and terminal winner-empty results are unchanged.
- Run `cargo fmt --check`, `cargo test -p reversi-ai`, and the scoped `cargo clippy -p reversi-ai --all-targets -- -D warnings`; run applicable repository workflow lint before PR preparation.

## Dependencies and parallelism

The 0071 result publication in PR #371 must merge before implementation, so its evidence is available on current `main`. Then merge this execution plan before starting `feat/strategic-frontier-v2`. Profile, evaluator default, spec, and tests are one serialized change because the profile identity and score behavior must land together.

## Issues

Addresses: N/A - no tracked issue is linked to this change.
