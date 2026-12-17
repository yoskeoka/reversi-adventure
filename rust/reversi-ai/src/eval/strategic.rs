use reversi_engine::board::Board;
use reversi_engine::moves;
use reversi_engine::types::{Color, Position};

use super::strategic_features::{
    board_features, move_features, observe_board_features, BoardFeatureObservations,
    BOARD_FEATURE_NAMES, MOVE_FEATURE_NAMES,
};
use super::strategic_profile::{phase_index, PhaseWeights, StrategicProfile, StrategicWeights};
use super::{BoardEvaluator, EvalFactors, EvalResult};

/// One feature as used by the selected phase, before and after weighting.
#[derive(Debug, serde::Serialize)]
pub struct StrategicFeatureTerm {
    pub name: &'static str,
    pub value: i32,
    pub coefficient: i32,
    pub contribution: i32,
}

/// The extended profile's static evaluation of a board.
#[derive(Debug, serde::Serialize)]
pub struct StrategicBoardFeatures {
    pub phase: u32,
    pub total: i32,
    pub terms: Vec<StrategicFeatureTerm>,
    pub observations: BoardFeatureObservations,
}

/// The extended profile's observations for a legal candidate.
#[derive(Debug, serde::Serialize)]
pub struct StrategicMoveFeatures {
    pub phase: u32,
    pub total: i32,
    pub terms: Vec<StrategicFeatureTerm>,
}

fn terms<const N: usize>(
    names: [&'static str; N],
    values: [i32; N],
    coefficients: [i32; N],
) -> impl Iterator<Item = StrategicFeatureTerm> {
    names
        .into_iter()
        .zip(values)
        .zip(coefficients)
        .map(|((name, value), coefficient)| StrategicFeatureTerm {
            name,
            value,
            coefficient,
            contribution: value * coefficient,
        })
}

fn occupied(board: &Board) -> u32 {
    board.count(Color::Black) + board.count(Color::White)
}

fn legacy_terms(
    values: [i32; 6],
    weights: StrategicWeights,
) -> impl Iterator<Item = StrategicFeatureTerm> {
    terms(
        [
            "corner_control",
            "stability",
            "mobility",
            "edge_control",
            "parity",
            "piece_count",
        ],
        values,
        weights.coefficients(),
    )
    .map(|mut term| {
        if term.name == "corner_control" {
            term.contribution /= 30;
        }
        term
    })
}

fn weighted_sum<const N: usize>(values: [i32; N], weights: [i32; N]) -> i32 {
    values
        .into_iter()
        .zip(weights)
        .map(|(value, weight)| value * weight)
        .sum()
}

/// Hand-tuned evaluator based on known Othello strategy.
pub struct StrategicEvaluator {
    profile: Option<StrategicProfile>,
}

impl Default for StrategicEvaluator {
    fn default() -> Self {
        Self::new()
    }
}

impl StrategicEvaluator {
    pub fn new() -> Self {
        Self {
            profile: Some(StrategicProfile::default_profile()),
        }
    }

    /// Evaluate the existing features with the specified weights.
    pub fn with_profile(profile: StrategicProfile) -> Self {
        Self {
            profile: Some(profile),
        }
    }

    /// Evaluate corner control. Corners are permanent and extremely valuable.
    /// Also penalizes C-squares and X-squares adjacent to empty corners.
    fn eval_corners(&self, board: &Board, color: Color) -> i32 {
        let own = board.pieces(color);
        let opp = board.pieces(color.opponent());

        let corners: [u8; 4] = [0, 7, 56, 63]; // A1, H1, A8, H8

        // C-squares: adjacent to corners along edges
        // X-squares: diagonally adjacent to corners
        let c_squares: [(u8, &[u8]); 4] = [
            (0, &[1, 8]),    // C-squares for corner A1
            (7, &[6, 15]),   // C-squares for corner H1
            (56, &[48, 57]), // C-squares for corner A8
            (63, &[55, 62]), // C-squares for corner H8
        ];
        let x_squares: [(u8, u8); 4] = [
            (0, 9),   // X-square for corner A1
            (7, 14),  // X-square for corner H1
            (56, 49), // X-square for corner A8
            (63, 54), // X-square for corner H8
        ];

        let mut score = 0i32;

        // Corner ownership
        for &corner in &corners {
            let bit = 1u64 << corner;
            if own & bit != 0 {
                score += 30;
            } else if opp & bit != 0 {
                score -= 30;
            }
        }

        // Penalize C-squares and X-squares when adjacent corner is empty
        for &(corner, c_sqs) in &c_squares {
            let corner_bit = 1u64 << corner;
            if (own | opp) & corner_bit == 0 {
                // Corner is empty — penalize owning C-squares
                for &sq in c_sqs {
                    let bit = 1u64 << sq;
                    if own & bit != 0 {
                        score -= 12;
                    } else if opp & bit != 0 {
                        score += 12;
                    }
                }
            }
        }

        for &(corner, x_sq) in &x_squares {
            let corner_bit = 1u64 << corner;
            if (own | opp) & corner_bit == 0 {
                let bit = 1u64 << x_sq;
                if own & bit != 0 {
                    score -= 15;
                } else if opp & bit != 0 {
                    score += 15;
                }
            }
        }

        score
    }

    /// Evaluate stability: count discs that can never be flipped.
    /// Simplified version: only counts corner-anchored stable discs along edges.
    fn eval_stability(&self, board: &Board, color: Color) -> i32 {
        let own = board.pieces(color);
        let opp = board.pieces(color.opponent());
        let mut own_stable = 0i32;
        let mut opp_stable = 0i32;

        // Check each corner and propagate stability along edges
        let corner_edges: [(u8, &[(i8, i8)]); 4] = [
            (0, &[(0, 1), (1, 0)]),    // A1: right and down
            (7, &[(0, -1), (1, 0)]),   // H1: left and down
            (56, &[(0, 1), (-1, 0)]),  // A8: right and up
            (63, &[(0, -1), (-1, 0)]), // H8: left and up
        ];

        for &(corner, directions) in &corner_edges {
            let corner_bit = 1u64 << corner;
            // Check if corner is owned
            let corner_color = if own & corner_bit != 0 {
                Some(true) // own
            } else if opp & corner_bit != 0 {
                Some(false) // opponent
            } else {
                None
            };

            if let Some(is_own) = corner_color {
                if is_own {
                    own_stable += 1;
                } else {
                    opp_stable += 1;
                }

                // Propagate along each edge direction from the corner
                for &(dr, dc) in directions {
                    let corner_row = corner / 8;
                    let corner_col = corner % 8;
                    let mut r = corner_row as i8 + dr;
                    let mut c = corner_col as i8 + dc;

                    let pieces = if is_own { own } else { opp };

                    while (0..8).contains(&r) && (0..8).contains(&c) {
                        let bit = 1u64 << (r as u8 * 8 + c as u8);
                        if pieces & bit != 0 {
                            if is_own {
                                own_stable += 1;
                            } else {
                                opp_stable += 1;
                            }
                        } else {
                            break;
                        }
                        r += dr;
                        c += dc;
                    }
                }
            }
        }

        own_stable - opp_stable
    }

    /// Evaluate mobility: legal move count differential.
    fn eval_mobility(&self, board: &Board, color: Color) -> i32 {
        let own_moves = moves::legal_moves(board, color).count_ones() as i32;
        let opp_moves = moves::legal_moves(board, color.opponent()).count_ones() as i32;
        own_moves - opp_moves
    }

    /// Evaluate edge control: count edge discs.
    fn eval_edges(&self, board: &Board, color: Color) -> i32 {
        let own = board.pieces(color);
        let opp = board.pieces(color.opponent());

        // Edge masks (excluding corners which are counted separately)
        let top_edge: u64 = 0b0111_1110; // bits 1-6
        let bottom_edge: u64 = 0b0111_1110 << 56; // bits 57-62
        let left_edge: u64 =
            (1u64 << 8) | (1u64 << 16) | (1u64 << 24) | (1u64 << 32) | (1u64 << 40) | (1u64 << 48); // bits 8,16,24,32,40,48
        let right_edge: u64 =
            (1u64 << 15) | (1u64 << 23) | (1u64 << 31) | (1u64 << 39) | (1u64 << 47) | (1u64 << 55); // bits 15,23,31,39,47,55

        let edges = top_edge | bottom_edge | left_edge | right_edge;

        let own_edges = (own & edges).count_ones() as i32;
        let opp_edges = (opp & edges).count_ones() as i32;
        own_edges - opp_edges
    }

    /// Evaluate parity: the player who moves last in a region has advantage.
    /// Simplified: count empty cells. If odd, current player (mover) has advantage.
    fn eval_parity(&self, board: &Board, _color: Color) -> i32 {
        let empty_count = board.empty_cells().count_ones() as i32;
        // Odd number of empties = advantage for current mover
        if empty_count % 2 == 1 {
            1
        } else {
            -1
        }
    }

    /// Evaluate piece count differential.
    fn eval_piece_count(&self, board: &Board, color: Color, stone_count: u32) -> i32 {
        // Piece count only matters in endgame (>50 stones)
        if stone_count > 50 {
            board.count(color) as i32 - board.count(color.opponent()) as i32
        } else {
            0
        }
    }
    fn weights(&self, occupied: u32) -> StrategicWeights {
        self.profile
            .as_ref()
            .map_or(StrategicWeights::BASELINE, |profile| {
                profile.weights(occupied)
            })
    }

    fn phase_weights(&self, occupied: u32) -> Option<&PhaseWeights> {
        self.profile.as_ref()?.phase_weights(occupied)
    }

    fn legacy_values(&self, board: &Board, color: Color, occupied: u32) -> [i32; 6] {
        [
            self.eval_corners(board, color),
            self.eval_stability(board, color),
            self.eval_mobility(board, color),
            self.eval_edges(board, color),
            self.eval_parity(board, color),
            self.eval_piece_count(board, color, occupied),
        ]
    }
}

impl BoardEvaluator for StrategicEvaluator {
    fn evaluate(&self, board: &Board, color: Color) -> EvalResult {
        let occupied = occupied(board);
        let weights = self.weights(occupied);
        let [corner, stability, mobility, edge, parity, piece_count] =
            self.legacy_values(board, color, occupied);

        let factors = EvalFactors {
            corner_control: corner * weights.corner_control / 30, // normalize
            stability: stability * weights.stability,
            mobility: mobility * weights.mobility,
            edge_control: edge * weights.edge_control,
            parity: parity * weights.parity,
            piece_count: piece_count * weights.piece_count,
        };

        let extra = self.phase_weights(occupied).map_or(0, |weights| {
            if weights.board.iter().all(|&weight| weight == 0) {
                return 0;
            }
            weighted_sum(
                board_features(board, color, &weights.board, false),
                weights.board,
            )
        });
        EvalResult {
            score: factors.total() + extra,
            factors,
        }
    }

    fn has_candidate_terms(&self, board: &Board) -> bool {
        self.phase_weights(occupied(board))
            .is_some_and(|weights| weights.candidate.iter().any(|&weight| weight != 0))
    }

    fn candidate_adjustment(&self, board: &Board, color: Color, pos: Position) -> i32 {
        let Some(weights) = self.phase_weights(occupied(board)) else {
            return 0;
        };
        move_features(board, color, pos, &weights.candidate, false)
            .map_or(0, |values| weighted_sum(values, weights.candidate))
    }

    fn strategic_board_features(
        &self,
        board: &Board,
        color: Color,
    ) -> Option<StrategicBoardFeatures> {
        let occupied = occupied(board);
        let weights = self.phase_weights(occupied)?;
        let values = board_features(board, color, &weights.board, true);
        let terms: Vec<_> = legacy_terms(
            self.legacy_values(board, color, occupied),
            self.weights(occupied),
        )
        .chain(terms(BOARD_FEATURE_NAMES, values, weights.board))
        .collect();
        Some(StrategicBoardFeatures {
            phase: phase_index(occupied) as u32 + 1,
            total: terms.iter().map(|term| term.contribution).sum(),
            terms,
            observations: observe_board_features(board, color),
        })
    }

    fn strategic_move_features(
        &self,
        board: &Board,
        color: Color,
        pos: Position,
    ) -> Option<StrategicMoveFeatures> {
        let occupied = occupied(board);
        let weights = self.phase_weights(occupied)?;
        let values = move_features(board, color, pos, &weights.candidate, true)?;
        Some(StrategicMoveFeatures {
            phase: phase_index(occupied) as u32 + 1,
            total: weighted_sum(values, weights.candidate),
            terms: terms(MOVE_FEATURE_NAMES, values, weights.candidate).collect(),
        })
    }

    fn name(&self) -> &str {
        "strategic"
    }

    fn context_fingerprint(&self) -> u64 {
        self.profile.as_ref().map_or_else(
            StrategicProfile::baseline_fingerprint,
            StrategicProfile::fingerprint,
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{AiConfig, DecisionMoveConfig};
    use crate::eval::strategic_profile::tests::{
        baseline_document, BASELINE_JSON, DEFAULT_PHASE_JSON, PHASE_BASELINE_JSON,
        PREVIOUS_DEFAULT_PHASE_JSON,
    };
    use crate::search::{SearchBudget, SearchEngine, SearchOutcome};
    use reversi_engine::types::Position;

    fn sample_positions() -> Vec<Board> {
        let mut board = Board::new();
        let mut turn = Color::Black;
        let mut samples = Vec::new();
        let samples_at = [4, 23, 24, 50, 51, 63, 64];
        loop {
            let occupied = board.count(Color::Black) + board.count(Color::White);
            if samples_at.contains(&occupied) {
                samples.push(board);
            }
            if !moves::has_legal_move(&board, turn) {
                turn = turn.opponent();
            }
            let legal = moves::legal_moves(&board, turn);
            if legal == 0 {
                break;
            }
            let position = Position::from_bit_index(legal.trailing_zeros() as u8);
            board = moves::make_move(&board, turn, position);
            turn = turn.opponent();
        }
        assert_eq!(samples.len(), samples_at.len());
        samples
    }

    fn factor_values(factors: EvalFactors) -> [i32; 6] {
        [
            factors.corner_control,
            factors.stability,
            factors.mobility,
            factors.edge_control,
            factors.parity,
            factors.piece_count,
        ]
    }

    fn one_move_left() -> Board {
        Board::from_string(
            "WB.WWWWW\nWWWWWWWW\nWWWWWWWW\nWWWWWWWW\nWWWWWWWW\nWWWWWWWW\nWWWWWWWW\nWWWWWWWW",
        )
        .unwrap()
    }

    #[test]
    fn explicit_baselines_preserve_factors_scores_and_search() {
        let baseline =
            StrategicEvaluator::with_profile(StrategicProfile::from_json(BASELINE_JSON).unwrap());
        let phase_baseline = StrategicEvaluator::with_profile(
            StrategicProfile::from_json(PHASE_BASELINE_JSON).unwrap(),
        );
        assert_eq!(
            baseline.context_fingerprint(),
            phase_baseline.context_fingerprint()
        );
        let mut baseline_search = SearchEngine::new();
        let mut phase_search = SearchEngine::new();
        let settings = AiConfig::new(2, 2, 2).with_exact_solver_empty_squares(4);
        for board in sample_positions().into_iter().chain([one_move_left()]) {
            for color in [Color::Black, Color::White] {
                let expected = baseline.evaluate(&board, color);
                let actual = phase_baseline.evaluate(&board, color);
                assert_eq!(
                    factor_values(actual.factors),
                    factor_values(expected.factors)
                );
                assert_eq!(actual.score, expected.score);

                let expected = baseline_search.search(&board, color, &baseline, &settings);
                let actual = phase_search.search(&board, color, &phase_baseline, &settings);
                assert_eq!(actual.outcome, expected.outcome);
                assert_eq!(actual.pv, expected.pv);
                assert_eq!(actual.score, expected.score);
                assert_eq!(actual.exact, expected.exact);
                assert_eq!(actual.nodes_searched, expected.nodes_searched);
            }
        }
    }

    #[test]
    fn default_uses_the_adopted_profile_and_distinct_fingerprint() {
        let embedded = StrategicEvaluator::with_profile(
            StrategicProfile::from_json(DEFAULT_PHASE_JSON).unwrap(),
        );
        let previous_default = StrategicEvaluator::with_profile(
            StrategicProfile::from_json(PREVIOUS_DEFAULT_PHASE_JSON).unwrap(),
        );
        let default = StrategicEvaluator::new();
        let via_default_trait = StrategicEvaluator::default();
        assert_eq!(
            default.context_fingerprint(),
            embedded.context_fingerprint()
        );
        assert_eq!(
            default.context_fingerprint(),
            via_default_trait.context_fingerprint()
        );
        assert_ne!(
            default.context_fingerprint(),
            StrategicProfile::from_json(PHASE_BASELINE_JSON)
                .unwrap()
                .fingerprint(),
        );
        assert_ne!(
            default.context_fingerprint(),
            previous_default.context_fingerprint(),
        );
        for occupied in 4..=64 {
            assert_eq!(
                default.weights(occupied).coefficients(),
                embedded.weights(occupied).coefficients(),
            );
            let previous_weights = previous_default.weights(occupied);
            let default_weights = default.weights(occupied);
            let expected_corner_control = if (34..=48).contains(&occupied) {
                80
            } else {
                previous_weights.corner_control
            };
            assert_eq!(default_weights.corner_control, expected_corner_control);
            assert_eq!(
                &default_weights.coefficients()[1..],
                &previous_weights.coefficients()[1..],
            );
            let default_phase = default.phase_weights(occupied).unwrap();
            let embedded_phase = embedded.phase_weights(occupied).unwrap();
            assert_eq!(default_phase.board, embedded_phase.board);
            assert_eq!(default_phase.candidate, embedded_phase.candidate);
            let previous_phase = previous_default.phase_weights(occupied).unwrap();
            assert_eq!(default_phase.board, previous_phase.board);
            assert_eq!(default_phase.candidate, previous_phase.candidate);
        }
        for (occupied, corner_control) in [(33, 100), (34, 80), (48, 80), (49, 100)] {
            assert_eq!(default.weights(occupied).corner_control, corner_control);
        }
        assert_eq!(default.phase_weights(18).unwrap().board[0], 0);
        assert_eq!(default.phase_weights(19).unwrap().board[0], 10);
        assert_eq!(default.phase_weights(38).unwrap().board[0], 10);
        assert_eq!(default.phase_weights(39).unwrap().board[0], 0);
        for board in sample_positions() {
            for color in [Color::Black, Color::White] {
                let expected = embedded.evaluate(&board, color);
                let actual = default.evaluate(&board, color);
                assert_eq!(actual.score, expected.score);
                assert_eq!(
                    factor_values(actual.factors),
                    factor_values(expected.factors)
                );
                assert_eq!(
                    default
                        .strategic_board_features(&board, color)
                        .map(|trace| trace.total),
                    embedded
                        .strategic_board_features(&board, color)
                        .map(|trace| trace.total),
                );
            }
        }
    }

    #[test]
    fn changed_row_applies_only_at_its_occupancy_for_both_colors() {
        let mut document = baseline_document();
        document["rows"][47]["parity"] = (-10_000).into();
        let custom = StrategicEvaluator::with_profile(
            StrategicProfile::from_json(&document.to_string()).unwrap(),
        );
        let default = StrategicEvaluator::with_profile(
            StrategicProfile::from_json(PHASE_BASELINE_JSON).unwrap(),
        );
        for board in sample_positions().into_iter().chain([one_move_left()]) {
            let occupied = board.count(Color::Black) + board.count(Color::White);
            for color in [Color::Black, Color::White] {
                let mut expected = default.evaluate(&board, color).factors;
                if occupied <= 50 {
                    assert_eq!(expected.piece_count, 0);
                } else {
                    assert_eq!(
                        expected.piece_count,
                        board.count(color) as i32 - board.count(color.opponent()) as i32
                    );
                }
                if occupied == 51 {
                    assert_eq!(expected.parity, 15);
                    expected.parity = -10_000;
                }
                let actual = custom.evaluate(&board, color);
                assert_eq!(factor_values(actual.factors), factor_values(expected));
                assert_eq!(actual.score, expected.total());
            }
        }
    }

    #[test]
    fn extreme_coefficients_preserve_corner_normalization_and_score_bounds() {
        let mut board = Board::empty();
        for idx in [1, 6, 8, 9, 14, 15, 48, 49, 54, 55, 57, 62] {
            board.set(Position::from_bit_index(idx), Color::Black);
        }
        let mut document = baseline_document();
        for weight in [
            "corner_control",
            "stability",
            "mobility",
            "edge_control",
            "parity",
            "piece_count",
        ] {
            document["rows"][8][weight] = (-10_000).into();
        }
        let custom = StrategicEvaluator::with_profile(
            StrategicProfile::from_json(&document.to_string()).unwrap(),
        );
        for (color, corner_expected) in [(Color::Black, 52_000), (Color::White, -52_000)] {
            let result = custom.evaluate(&board, color);
            assert_eq!(result.factors.corner_control, corner_expected);
            assert!(result.score.abs() <= 2_182_000);
        }
    }

    #[test]
    fn profile_context_prevents_heuristic_table_reuse_and_leaves_exact_scores_unchanged() {
        let mut document = baseline_document();
        for row in document["rows"].as_array_mut().unwrap() {
            row["parity"] = 10_000.into();
        }
        let custom = StrategicEvaluator::with_profile(
            StrategicProfile::from_json(&document.to_string()).unwrap(),
        );
        let default = StrategicEvaluator::new();
        let advisor = DecisionMoveConfig::new(2, 2, 4).unwrap();
        assert_ne!(
            SearchEngine::advisor_config_id(&custom, &advisor),
            SearchEngine::advisor_config_id(&default, &advisor),
        );

        let board = Board::new();
        let mut reused = SearchEngine::new();
        let mut fresh = SearchEngine::new();
        let settings = AiConfig::new(2, 2, 2).with_exact_solver_empty_squares(4);
        let budget = SearchBudget::with_node_limit_only(10_000);
        let baseline =
            reused.search_with_budget(&board, Color::Black, &default, &settings, &budget);
        let after_switch =
            reused.search_with_budget(&board, Color::Black, &custom, &settings, &budget);
        let expected = fresh.search_with_budget(&board, Color::Black, &custom, &settings, &budget);
        assert_ne!(baseline.score, expected.score);
        assert_eq!(after_switch.score, expected.score);
        assert_eq!(after_switch.outcome, expected.outcome);
        assert_eq!(after_switch.nodes_searched, expected.nodes_searched);

        for evaluator in [&default, &custom] {
            let exact = reused.search(&one_move_left(), Color::White, evaluator, &settings);
            assert_eq!(exact.outcome, SearchOutcome::Move(Position::new(0, 2)));
            assert_eq!(exact.score, Some(64));
            assert!(exact.exact);
            assert_eq!(
                reused
                    .search(&one_move_left(), Color::Black, evaluator, &settings)
                    .outcome,
                SearchOutcome::Pass,
            );
        }
    }

    #[test]
    fn test_initial_position_balanced() {
        let board = Board::new();
        let eval = StrategicEvaluator::new();
        let black_result = eval.evaluate(&board, Color::Black);
        let white_result = eval.evaluate(&board, Color::White);
        // Initial position should be roughly symmetrical
        // Mobility might differ slightly due to who moves first
        assert!((black_result.score + white_result.score).abs() < 50);
    }

    #[test]
    fn test_corner_ownership_valued() {
        let eval = StrategicEvaluator::new();
        let mut board = Board::empty();
        // Give black a corner
        board.set(Position::new(0, 0), Color::Black);
        board.set(Position::new(3, 3), Color::White);

        let result = eval.evaluate(&board, Color::Black);
        assert!(result.factors.corner_control > 0);
    }

    #[test]
    fn test_x_square_penalized() {
        let eval = StrategicEvaluator::new();
        let mut board = Board::empty();
        // Place own piece on X-square (1,1) with empty corner (0,0)
        board.set(Position::new(1, 1), Color::Black);
        board.set(Position::new(3, 3), Color::White);

        let result = eval.evaluate(&board, Color::Black);
        // X-square with empty corner should be penalized
        assert!(result.factors.corner_control < 0);
    }

    #[test]
    fn test_mobility_positive_when_more_moves() {
        let eval = StrategicEvaluator::new();
        let board = Board::new();
        // From initial position, both sides have 4 moves — mobility should be 0
        let result = eval.evaluate(&board, Color::Black);
        assert_eq!(result.factors.mobility, 0);
    }
}
