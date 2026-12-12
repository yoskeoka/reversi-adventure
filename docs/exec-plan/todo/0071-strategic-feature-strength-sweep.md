# Strategic feature strength sweep

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

## Objective and completion boundary

Run a fixed, reproducible 100-game strength sweep for the seven previously tested Strategic features, the two remaining move-level hypotheses, and positive and negative edge-shape weights. Publish every card's verified summary and digests, committing each completed card separately. The work is complete when all 51 cards have 100 valid games, each card has passed offline verification, results and failures are summarized, and the resulting PR is ready for human review. This is exploratory evidence only: it does not adopt features or change the baseline profile.

## Existing references

- `docs/references/strategic-genetic-optimization.md`, “段階的な試行” and “初回100局の結果”: `strategic_trial.py prepare/run/verify`, frozen baseline/candidate profiles, search settings, paired openings, result fields and verification precedent. The new 0071 matrix is recorded under “特徴係数の強度スイープ（0071）”.
- `docs/specs/reversi-ai.md`, “Strategic 特徴仮説カードの係数スイープ (0071)”: fixed sample, pairing, report, verification and no-adoption contract.
- `tools/reversi-ai-benchmark/strategic_trial.py`, `prepare`, `run`, `verify` and resumable remaining-game selection (run implementation around lines 367–378): reuse the saved verified prefix and complete the 100-game card without a 20-game stopping gate.
- `models/strategic/baseline-v2.json`: frozen comparison profile.
- `rust/reversi-ai/src/eval/strategic_features.rs`, `board_features` around lines 168–186 and following feature calculations: board-feature sign and activation behavior for `frontier`, `potential_mobility`, `corner_access`, `wing`, `mountain`, `block`, `bomb`, and region access.
- `rust/reversi-ai/src/eval/strategic_features.rs`, `move_features` and helpers: move-level `reserve_preserved` and `xc_delayed_corner` observations and their sign convention.
- `rust/reversi-ai/src/eval/strategic_profile.rs`, `ProfileRows`, `from_phase_rows` around lines 236–295, and `rust/reversi-ai/src/eval/strategic.rs`, `phase_index`: the extended profile accepts 12 five-placement rows; coefficient ranges in this sweep must align to those rows.
- `docs/design-decisions/core-beliefs.md` and the workspace `docs/design-decisions/README.md`: correctness-first and the current design-decision index.

## Frozen card matrix

Every coefficient below changes exactly one feature over exactly one phase-aligned placement range; all other profile fields remain equal to the frozen baseline. The extended Strategic profile has 12 rows, one per five placements, so the exact eligible ranges are 1–15, 16–35, 16–50, 1–30, and 41–50. Every card requests 100 games, with 50 standard-start games and 50 XOT games and complete candidate-color-swapped pairs. Use the same pinned CLI and search settings for every card.

| Feature | Placements | Coefficients | Card count |
| --- | ---: | --- | ---: |
| `frontier` | 1–15 | +1, +5, +10 | 3 |
| `potential_mobility` | 16–35 | +1, +5, +10 | 3 |
| `corner_access` | 1–25 | +1, +5, +10 | 3 |
| `frontier` | 16–35 | +1, +5, +10 | 3 |
| `odd_region_access` | 41–50 | +1, +5, +10 | 3 |
| `even_region_access` | 41–50 | +1, +5, +10 | 3 |
| `potential_mobility` | 1–15 | +1, +5, +10 | 3 |
| `reserve_preserved` | 41–50 | +1, +5, +10 | 3 |
| `xc_delayed_corner` | 1–30 | +1, +5, +10 | 3 |
| `wing` | 16–50 | -1, -5, -10, +1, +5, +10 | 6 |
| `mountain` | 16–50 | -1, -5, -10, +1, +5, +10 | 6 |
| `block` | 16–50 | -1, -5, -10, +1, +5, +10 | 6 |
| `bomb` | 16–50 | -1, -5, -10, +1, +5, +10 | 6 |
| **Total** |  |  | **51** |

PR #369 is a documentation PR and its raw run roots and source-snapshotted CLI are outside the repository. Reuse an existing `+1` card only after its run root, executable, manifest and games are supplied to the execution environment and verify unchanged; confirm its candidate profile changed precisely the phase rows in the aligned range above. In particular, the historical late-region `41–48` labels do not establish which five-placement profile rows were changed. If a required artifact or identity is unavailable or its profile differs, preserve the historical report but prepare and run a new 100-game card for the aligned range; do not describe an inaccessible run as reused or resume it with a different producer. The complete matrix represents 5,100 card-games; only verified, matching game artifacts are reused.

`reserve_preserved` gets a positive weight because the feature observes retained exclusive legal moves. `xc_delayed_corner` also gets a positive weight because its raw negative feature value marks a delayed corner risk. Each of the four edge shapes is tested on both signs: shape features encode own-minus-opponent, so positive coefficients reward the same shape for us and negative coefficients penalize it for us while rewarding it for the opponent. Include `mountain` on both sides despite its usual description as a good shape; do not encode that qualitative label as the experimental outcome.

## Change map

- (MODIFY) `docs/specs/reversi-ai.md`: add the 0071 black-box card protocol and report/verification requirements.
- (MODIFY) `docs/references/strategic-genetic-optimization.md`: publish the full matrix, sign interpretations, and an independently committed summary and verified digest after each card.
- (DELETE) this plan after the implementation has completed, all cards are verified, and the implementation PR is prepared.

## Execution tasks

1. Recheck the current merged base and the seven existing 0070/PR #369 card manifests, outputs and source-snapshotted CLI identities. The operator must supply these checkout-external artifacts before reuse. Verify each source and candidate profile's exact phase-row differences. Resume a partial card only if its frozen producer, binary and settings are available and unchanged; otherwise preserve it as historical evidence and run a fresh 100-game card. Never rewrite completed games or alter their manifests.
2. Build the pinned release CLI and prepare a separate profile/run root for each remaining coefficient card. Ensure only the named feature and coefficient differ in the phase rows matching the declared range. For shape trials, the target range is placements 16–50.
3. Run or resume each card to 100 games without applying a 20-game early-stop decision. Preserve standard/XOT allocation and both candidate seats for each opening pair. If a card fails or cannot reach 100 with valid pairs, preserve the failed artifacts and do not report it as a completed score.
4. After each card reaches 100, run `strategic_trial.py verify` offline before aggregation. Append and commit that card's win/draw/loss, score rate, 95% paired interval, standard/XOT and candidate-color breakdowns, failure count, nonzero feature exposure, manifest digest and report digest in a separate commit. For the seven `+1` cards, update the existing result row only after verified continuation; retain original trial identity and report both prior 20-game checkpoint and final 100-game result.
5. Summarize all 51 cards together, explicitly calling out uncertain intervals, low feature exposure and the multiple-comparison limitation. Do not choose or adopt a coefficient from this same sweep; any follow-up validation uses a new plan and an independent sample.

## Verification

- Run the documented `strategic_trial.py verify --output <card-root>` for every card, including each reused/resumed `+1` card. Require the report's requested and completed counts to equal 100, no failures, full paired seats, and matching source/profile/search/opening digests.
- Independently recalculate the matrix count (51), game count (5,100), coefficients and placement ranges from the recorded card manifests and compare them to the table and summaries.
- Run only scoped non-AI lint/doc checks required for changed files. No full repository test suite is needed for documentation-only changes; the offline verification is required experimental evidence.
- Before pushing, confirm the PR remains open and use `/review-task` for the bounded latest-head follow-up.

## Dependencies and parallelism

Requires this plan to be merged before execution. Cards are independent, but run serially so Git writes and per-card result commits remain ordered in one worktree. The same candidate binary, baseline profile, search limits and opening policy are shared inputs across cards.

## Issues

Addresses: N/A - no tracked issue is linked to this experiment.
