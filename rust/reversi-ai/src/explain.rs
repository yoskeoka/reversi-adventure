use reversi_engine::board::Board;
use reversi_engine::moves;
use reversi_engine::types::{Color, Position};

use crate::eval::{BoardEvaluator, EvalFactors};
use crate::search::{SearchOutcome, SearchResult};

/// Tags for the primary strategic reason behind a move.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExplainTag {
    CornerGrab,
    CornerSetup,
    MobilityGain,
    StabilityGain,
    EdgeControl,
    ParityAdvantage,
    PieceAdvantage,
    ForcedMove,
    ExactEndgame,
}

impl ExplainTag {
    /// Returns the tag as a lowercase string for GDScript bridge.
    pub fn as_str(&self) -> &'static str {
        match self {
            ExplainTag::CornerGrab => "corner_grab",
            ExplainTag::CornerSetup => "corner_setup",
            ExplainTag::MobilityGain => "mobility_gain",
            ExplainTag::StabilityGain => "stability_gain",
            ExplainTag::EdgeControl => "edge_control",
            ExplainTag::ParityAdvantage => "parity_advantage",
            ExplainTag::PieceAdvantage => "piece_advantage",
            ExplainTag::ForcedMove => "forced_move",
            ExplainTag::ExactEndgame => "exact_endgame",
        }
    }
}

/// Move explanation with PV and factor breakdown.
#[derive(Debug, Clone)]
pub struct MoveExplanation {
    pub best_move: Position,
    pub pv: Vec<Position>,
    pub score: i32,
    pub factors: EvalFactors,
    pub primary_reason: ExplainTag,
}

/// Corner bit indices.
const CORNERS: [u8; 4] = [0, 7, 56, 63];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CandidateNext {
    OpponentMove,
    OpponentPass,
    GameOver,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CandidateObservation {
    pub opponent_legal_moves: u32,
    pub opponent_corners: Vec<Position>,
    pub flipped_discs: u32,
    pub openness: u32,
    pub next: CandidateNext,
}

/// Describes the board immediately after a legal candidate move.
pub fn observe_candidate(
    board: &Board,
    mover: Color,
    candidate: Position,
) -> Option<CandidateObservation> {
    if candidate.row >= 8 || candidate.col >= 8 || board.occupied() & candidate.bit_mask() != 0 {
        return None;
    }
    let flips = moves::flipped_pieces(board, mover, candidate);
    if flips == 0 {
        return None;
    }

    let flipped_discs = flips.count_ones();
    let child = moves::make_move_with_flips(board, mover, candidate, flips);
    let replies = moves::legal_moves(&child, mover.opponent());
    let opponent_corners = CORNERS
        .into_iter()
        .map(Position::from_bit_index)
        .filter(|corner| replies & corner.bit_mask() != 0)
        .collect();
    let next = if replies != 0 {
        CandidateNext::OpponentMove
    } else if moves::has_legal_move(&child, mover) {
        CandidateNext::OpponentPass
    } else {
        CandidateNext::GameOver
    };

    Some(CandidateObservation {
        opponent_legal_moves: replies.count_ones(),
        opponent_corners,
        flipped_discs,
        openness: flipped_openness(child.empty_cells(), flips),
        next,
    })
}

pub(crate) fn flipped_openness(empty: u64, mut flips: u64) -> u32 {
    let mut openness = 0;
    while flips != 0 {
        let disc = Position::from_bit_index(flips.trailing_zeros() as u8);
        flips &= flips - 1;
        for row in disc.row.saturating_sub(1)..=(disc.row + 1).min(7) {
            for col in disc.col.saturating_sub(1)..=(disc.col + 1).min(7) {
                // The flipped disc itself is occupied.
                openness += u32::from(empty & Position::new(row, col).bit_mask() != 0);
            }
        }
    }

    openness
}

/// Generate explanation for a search result.
pub fn generate_explanation(
    board: &Board,
    color: Color,
    search_result: &SearchResult,
    evaluator: &dyn BoardEvaluator,
) -> Option<MoveExplanation> {
    let SearchOutcome::Move(best) = search_result.outcome else {
        return None;
    };
    let score = search_result.score?;

    // Exact endgame scores use winner-empty-v1 margins, not heuristic values. Do
    // not call the evaluator or manufacture factor deltas for this path.
    if search_result.exact {
        return Some(MoveExplanation {
            best_move: best,
            pv: search_result.pv.clone(),
            score,
            factors: EvalFactors::default(),
            primary_reason: ExplainTag::ExactEndgame,
        });
    }

    let leaf_eval = search_result.leaf_eval.as_ref()?;
    let legal = moves::legal_moves(board, color);

    // Check for forced move (only one legal move)
    if legal.count_ones() == 1 {
        return Some(MoveExplanation {
            best_move: best,
            pv: search_result.pv.clone(),
            score,
            factors: leaf_eval.factors,
            primary_reason: ExplainTag::ForcedMove,
        });
    }

    // Check if best move is a corner
    if CORNERS.contains(&best.bit_index()) {
        return Some(MoveExplanation {
            best_move: best,
            pv: search_result.pv.clone(),
            score,
            factors: leaf_eval.factors,
            primary_reason: ExplainTag::CornerGrab,
        });
    }

    // Check if PV leads to a corner take (corner setup)
    for pv_move in &search_result.pv {
        if CORNERS.contains(&pv_move.bit_index()) {
            return Some(MoveExplanation {
                best_move: best,
                pv: search_result.pv.clone(),
                score,
                factors: leaf_eval.factors,
                primary_reason: ExplainTag::CornerSetup,
            });
        }
    }

    // Compare factors: current position vs PV leaf
    let current_eval = evaluator.evaluate(board, color);
    let delta = leaf_eval.factors - current_eval.factors;

    // Find the factor with the largest positive delta
    let primary_reason = determine_primary_reason(&delta);

    Some(MoveExplanation {
        best_move: best,
        pv: search_result.pv.clone(),
        score,
        factors: leaf_eval.factors,
        primary_reason,
    })
}

fn determine_primary_reason(delta: &EvalFactors) -> ExplainTag {
    let candidates = [
        (delta.corner_control, ExplainTag::CornerGrab),
        (delta.stability, ExplainTag::StabilityGain),
        (delta.mobility, ExplainTag::MobilityGain),
        (delta.edge_control, ExplainTag::EdgeControl),
        (delta.parity, ExplainTag::ParityAdvantage),
        (delta.piece_count, ExplainTag::PieceAdvantage),
    ];

    candidates
        .iter()
        .max_by_key(|(value, _)| *value)
        .map(|(_, tag)| *tag)
        .unwrap_or(ExplainTag::MobilityGain)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::eval::EvalResult;

    fn fixture(cells: &str) -> Board {
        assert_eq!(cells.len(), 64);
        let mut board = Board::empty();
        for (index, cell) in cells.bytes().enumerate() {
            let color = match cell {
                b'B' => Color::Black,
                b'W' => Color::White,
                _ => continue,
            };
            board.set(Position::from_bit_index(index as u8), color);
        }
        board
    }

    #[test]
    fn candidate_openness_counts_each_flipped_neighbor_without_wrapping() {
        let cells = "WWWWWWW.WWWWWW..WWWWW...BWWWB...BWWBBB..B.......................";
        let candidate = Position::new(6, 0);
        let expected = CandidateObservation {
            opponent_legal_moves: 0,
            opponent_corners: vec![],
            flipped_discs: 3,
            // b7 borders a6, while the empty b6 borders both a5 and a6.
            openness: 3,
            next: CandidateNext::OpponentPass,
        };
        let board = fixture(cells);
        assert_eq!(
            observe_candidate(&board, Color::White, candidate),
            Some(expected.clone())
        );
        let swapped = fixture(&cells.replace('B', "x").replace('W', "B").replace('x', "W"));
        assert_eq!(
            observe_candidate(&swapped, Color::Black, candidate),
            Some(expected)
        );
        assert_eq!(
            observe_candidate(&board, Color::White, Position::new(5, 0)),
            None
        );
    }

    #[test]
    fn corner_replies_follow_the_board_and_keep_their_geometry() {
        let board = fixture(".........W.......BWB.......WB......BW...........................");
        for transform in [
            |position: Position| position,
            |position: Position| Position::new(position.col, 7 - position.row),
            |position: Position| Position::new(position.row, 7 - position.col),
        ] {
            let mut transformed = Board::empty();
            for index in 0..64 {
                let position = Position::from_bit_index(index);
                for color in [Color::Black, Color::White] {
                    if board.pieces(color) & position.bit_mask() != 0 {
                        transformed.set(transform(position), color);
                    }
                }
            }
            let observation =
                observe_candidate(&transformed, Color::Black, transform(Position::new(0, 1)))
                    .unwrap();
            assert_eq!(
                observation.opponent_corners,
                vec![transform(Position::new(0, 0))]
            );
            assert_eq!(
                (observation.opponent_legal_moves, observation.openness),
                (7, 5)
            );
        }
        let safe_x = fixture(".................BBB.......WB......BW...........................");
        assert!(
            observe_candidate(&safe_x, Color::White, Position::new(1, 1))
                .unwrap()
                .opponent_corners
                .is_empty()
        );
    }

    #[test]
    fn candidate_can_end_the_game_with_empty_squares() {
        let board = fixture(".WB.....BW........B.............................................");
        let observation = observe_candidate(&board, Color::Black, Position::new(0, 0)).unwrap();
        assert_eq!(observation.opponent_legal_moves, 0);
        assert_eq!(observation.next, CandidateNext::GameOver);
    }

    #[test]
    fn test_forced_move() {
        let mut board = Board::empty();
        board.set(Position::new(0, 0), Color::Black);
        board.set(Position::new(0, 1), Color::White);
        // Only one legal move for black (if any)

        let _search_result = SearchResult {
            outcome: SearchOutcome::Move(Position::new(0, 2)),
            score: Some(10),
            pv: vec![Position::new(0, 2)],
            leaf_eval: Some(EvalResult {
                score: 10,
                factors: EvalFactors::default(),
            }),
            completed_depth: 1,
            nodes_searched: 1,
            elapsed: std::time::Duration::ZERO,
            exact: true,
            exact_pvs: Default::default(),
            exact_cache: Default::default(),
            root_scores: Vec::new(),
        };

        // Simulate forced move: legal_moves has exactly 1 bit set
        // This test verifies the tag mapping
        let tag = ExplainTag::ForcedMove;
        assert_eq!(tag.as_str(), "forced_move");
    }

    #[test]
    fn test_corner_grab_tag() {
        let tag = ExplainTag::CornerGrab;
        assert_eq!(tag.as_str(), "corner_grab");
    }

    #[test]
    fn test_exact_endgame_does_not_require_a_heuristic_leaf() {
        let board = Board::new();
        let result = SearchResult {
            outcome: SearchOutcome::Move(Position::new(2, 3)),
            score: Some(12),
            pv: vec![Position::new(2, 3)],
            leaf_eval: None,
            completed_depth: 12,
            nodes_searched: 1,
            elapsed: std::time::Duration::ZERO,
            exact: true,
            exact_pvs: Default::default(),
            exact_cache: Default::default(),
            root_scores: Vec::new(),
        };
        let explanation = generate_explanation(
            &board,
            Color::Black,
            &result,
            &crate::eval::strategic::StrategicEvaluator::new(),
        )
        .unwrap();
        assert_eq!(explanation.primary_reason, ExplainTag::ExactEndgame);
        assert_eq!(explanation.score, 12);
    }

    #[test]
    fn test_determine_primary_reason() {
        let delta = EvalFactors {
            corner_control: 5,
            stability: 20,
            mobility: 10,
            edge_control: 3,
            parity: 1,
            piece_count: 0,
        };
        assert_eq!(determine_primary_reason(&delta), ExplainTag::StabilityGain);
    }

    #[test]
    fn test_determine_primary_reason_mobility() {
        let delta = EvalFactors {
            corner_control: 0,
            stability: 0,
            mobility: 15,
            edge_control: 0,
            parity: 0,
            piece_count: 0,
        };
        assert_eq!(determine_primary_reason(&delta), ExplainTag::MobilityGain);
    }
}
