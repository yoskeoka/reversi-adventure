# Strategic legacy feature ablation by placement band

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

## Objective and completion boundary

Determine whether zeroing one currently active legacy Strategic coefficient in one 15-placement band improves match results against the current default profile. Hold the current `frontier=+10` phases 4–7 and every other coefficient fixed. Test each of the six legacy features in each of four bands, for 24 one-feature ablation cards.

Use the existing resumable Strategic trial harness. Run every screen card for 100 games: 25 color-swapped standard-opening pairs and 25 color-swapped XOT pairs. Use the same tuning opening allocation for all 24 cards and compare each candidate with the current default. Select at most the highest-scoring eligible card from the screen for one separate 100-game confirmation block, using its independent opening allocation. This is a maximum of 2,500 games.

Success means all completed cards pass offline replay and provenance verification, the comparison results and limitations are recorded in the reference, and the original default profile remains unchanged. A screen result alone is exploratory. Confirmation is independent of the screen but remains a 100-game sample; intervals that include 50% are inconclusive. This plan does not automatically adopt an ablation or claim that an element is harmful or beneficial based only on the screen.

## Basis and scope

- PR #373 merged the current default `models/strategic/default-v2.json`: legacy weights are unchanged, and `frontier=+10` applies in phases 4–7 (placements 16–35). Use that exact profile as the comparison baseline.
- The six active legacy coefficients are `corner_control`, `stability`, `mobility`, `edge_control`, `parity`, and `piece_count`. The other 18 extended coefficients are zero in the current default and therefore have no effect to remove. Do not activate them in this ablation.
- The requested 15-placement bands map onto the existing five-placement profile phases as follows:

| Placement band | Profile phases |
| --- | --- |
| 1–15 | 1–3 |
| 16–30 | 4–6 |
| 31–45 | 7–9 |
| 46–60 | 10–12 |

- For a candidate card, set exactly one legacy coefficient to zero in exactly the three profile phases in its band. Preserve its values in the other nine phases. Preserve `frontier=+10` in phases 4–7, including phase 7 where it overlaps the 31–45 band.
- Placement 46–60 includes positions where `piece_count` may be active only during heuristic search and exact search bypasses heuristic weights. The current verified trial report does not expose exact-search counts. Use its target-placement and baseline selected-feature nonzero-value/contribution counts to establish whether the ablated coefficient affected a selected move; do not invent an exact-search count or treat an unexposed feature as a negative result.

## Existing references

- `docs/specs/reversi-ai.md`, `StrategicEvaluator` and `12 区間の拡張 Strategic プロファイル` (around lines 635–681): the six legacy features, profile phase mapping, current default, and exact-search scoring boundary.
- `models/strategic/default-v2.json`: current 12-phase comparison profile and the fixed `frontier` values.
- `tools/reversi-ai-benchmark/strategic_trial.py`, `target`, `profile_changes`, `prepare`, and verified-report generation (around lines 70–83, 185–195): accepts one changed feature, placement bands, explicit baseline/candidate files, and separate `tuning` / `confirmation` opening blocks.
- `tools/reversi-ai-benchmark/strategic_trial.py prepare --help`: `--baseline`, `--candidate`, `--root-start`, `--root-end`, and `--block` inputs.
- `docs/references/strategic-genetic-optimization.md`, `段階的な試行` and `特徴係数の強度スイープ（0071）` (around lines 49–66 and 132–170): frozen paired matches, XOT and standard starts, reporting, resumability, and selection-bias limitations.
- `docs/references/strategic-genetic-optimization.md`, `0071 特徴係数スイープ結果` (around lines 181–187): context and limitations for the selected frontier default.

## Change map

- (MODIFY) `docs/references/strategic-genetic-optimization.md`: add the ablation procedure and verified results, including all 24 screen cards and the independent confirmation card if one is run.
- (NEW) `.local/reversi-ai-runs/0073-strategic-feature-ablation/` run artifacts: retain each prepared manifest, candidate profile, game records, verified report, and checksum for reproduction; leave these artifacts untracked and do not commit them.
- (DELETE) this plan after verification and PR preparation.

## Black-box contract changes

N/A. This plan measures the existing evaluator and trial tooling without changing runtime behavior or a harness contract. The reference document will hold the experimental protocol and results.

## Execution tasks

1. Build the CLI from the merged implementation and record its source commit and digest. Freeze `models/strategic/default-v2.json` as the explicit baseline for every card.
2. Generate 24 candidate profiles from the default: for each of the six legacy features and four placement bands, set only that feature's coefficient to zero in the corresponding three phases. Keep all other coefficients identical, especially `frontier` in phases 4–7. Validate each JSON has 12 unique phases and exactly the three intended coefficient differences.
3. Prepare each card with `tools/reversi-ai-benchmark/strategic_trial.py prepare`, passing the default profile as `--baseline`, the candidate profile, and its placement band as `--root-start` / `--root-end`. Use the same `tuning` opening allocation across all cards. Confirm each card has 100 games, balanced standard/XOT starts, color-swapped pairs, and the fixed measurement-v2 search settings.
4. Run cards with bounded progress and resume support. Keep each card's output isolated. Offline-verify every completed card; do not aggregate a partial card or a card with failed games or missing pairs as a result.
5. Report each card's W/D/L, score rate, paired 95% interval, standard/XOT and candidate-color splits, failed games, completed depths, target placements, and selected/legal feature observation and nonzero-value/contribution counts for both seats. Include move changes and representative roots where available. A card is eligible for confirmation only when its tuning score rate is above 50% and the baseline's `selected_feature_nonzero_values` is greater than zero. Nominate the eligible card with the highest score rate; use the fixed feature order in the profile schema and then the lower placement band to break a tie. If none is eligible, omit confirmation. Retain all screen outcomes as exploratory results.
6. If an eligible screen card is nominated, prepare and complete it with `--block confirmation`, which uses a distinct 100-game opening allocation. Offline-verify it independently. Report a lower interval above 50% as evidence supporting the ablation, an upper interval below 50% as evidence against it, and an interval including 50% as inconclusive. State that this one independent block is not an automatic production-profile change.
7. Update the reference with the exact profile differences, inputs and digests, all results, any confirmation decision, and the multiple-comparison and sample-size limitations. Delete this completed plan after the results and PR are prepared.

## Verification

- Every candidate differs from `default-v2.json` in one legacy feature only, set to zero in phases 1–3, 4–6, 7–9, or 10–12 as appropriate; `frontier` and all remaining coefficients are byte-for-value identical.
- Every screen card is complete at 100 games and passes `strategic_trial.py verify` with no failures, missing color pairs, or identity mismatches. The optional confirmation is complete at 100 games and passes the same verification using its separate block. Confirmation eligibility uses the verified baseline `selected_feature_nonzero_values` field; exact-search counts are not required because the current report does not publish them.
- The published summary keeps screen and confirmation results distinct and states the result as positive, negative, or inconclusive according to the confirmation interval. No new default profile is produced or selected by this plan.
- Run applicable documentation checks and `tools/workflow-lint.sh --mode=pre-push`; resolve fixable findings before the plan PR.

## Dependencies and parallelism

PR #373 is merged on current `main`. The profile generation and 24 cards are structurally independent, but all cards must use the same frozen CLI, explicit baseline, tuning opening block, and search settings. Serialize use of each output directory. Run the one confirmation only after selecting its candidate from the completed tuning screen, and do not use confirmation results to alter or rerun the screen.

## Issues

Addresses: N/A - no tracked issue is linked to this experiment.
