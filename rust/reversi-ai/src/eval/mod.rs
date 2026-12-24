pub mod novice;
mod opening_dictionary;
pub mod pattern;
pub mod strategic;
pub mod strategic_features;
pub mod strategic_profile;
pub mod table32;
pub mod trained;

use reversi_engine::board::Board;
use reversi_engine::types::{Color, Position};
use sha2::{Digest, Sha256};
use std::fmt::Write as _;

/// Returns the lowercase hexadecimal SHA-256 digest of the bytes.
pub fn sha256_hex(bytes: impl AsRef<[u8]>) -> String {
    let digest = Sha256::digest(bytes);
    let mut hex = String::with_capacity(digest.len() * 2);
    for byte in digest {
        write!(&mut hex, "{byte:02x}").expect("writing to String cannot fail");
    }
    hex
}

/// Score breakdown for human-readable explanation.
#[derive(Debug, Clone, Copy, Default)]
pub struct EvalFactors {
    pub corner_control: i32,
    pub stability: i32,
    pub mobility: i32,
    pub edge_control: i32,
    pub parity: i32,
    pub piece_count: i32,
}

impl EvalFactors {
    /// Returns the sum of all factors.
    pub fn total(&self) -> i32 {
        self.corner_control
            + self.stability
            + self.mobility
            + self.edge_control
            + self.parity
            + self.piece_count
    }
}

/// Compute a deterministic fingerprint from context components.
pub(crate) fn stable_context_fingerprint(parts: &[u64]) -> u64 {
    const FNV_OFFSET_BASIS: u64 = 0xcbf2_9ce4_8422_2325;
    const FNV_PRIME: u64 = 0x0000_0100_0000_01b3;

    parts
        .iter()
        .fold(FNV_OFFSET_BASIS, |mut fingerprint, part| {
            for byte in part.to_le_bytes() {
                fingerprint ^= u64::from(byte);
                fingerprint = fingerprint.wrapping_mul(FNV_PRIME);
            }
            fingerprint
        })
}

impl std::ops::Sub for EvalFactors {
    type Output = EvalFactors;

    fn sub(self, rhs: EvalFactors) -> EvalFactors {
        EvalFactors {
            corner_control: self.corner_control - rhs.corner_control,
            stability: self.stability - rhs.stability,
            mobility: self.mobility - rhs.mobility,
            edge_control: self.edge_control - rhs.edge_control,
            parity: self.parity - rhs.parity,
            piece_count: self.piece_count - rhs.piece_count,
        }
    }
}

/// Evaluation result: score + explanation factors.
#[derive(Debug, Clone, Copy)]
pub struct EvalResult {
    pub score: i32,
    pub factors: EvalFactors,
}

/// Unit of an evaluated or solved position.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ScoreUnit {
    Discs,
    EvaluationPoints,
}

impl ScoreUnit {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Discs => "disc_margin",
            Self::EvaluationPoints => "evaluation_points",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PositionScore {
    pub value: i32,
    pub unit: ScoreUnit,
    pub exact: bool,
}

/// Pluggable board evaluation strategy.
pub trait BoardEvaluator: Send + Sync {
    /// Evaluate the board from the perspective of `color`.
    /// Positive score = good for `color`.
    fn evaluate(&self, board: &Board, color: Color) -> EvalResult;

    /// Current-position score for a table32 Advisor, independent of its search.
    fn table32_position_score(&self, _board: &Board, _color: Color) -> Option<PositionScore> {
        None
    }

    /// Whether an embedded opening lookup is enabled for this unlearned phase.
    fn opening_dictionary_covers_phase(&self, _phase: usize) -> bool {
        false
    }

    /// Retrieve an opening value from the position's next player's perspective.
    fn opening_score(&self, _board: &Board, _turn: Color) -> Option<i32> {
        None
    }

    /// Score unit used by ordinary heuristic search.
    fn heuristic_score_unit(&self) -> ScoreUnit {
        ScoreUnit::EvaluationPoints
    }

    /// Whether the current root phase uses move-dependent scoring.
    fn has_candidate_terms(&self, _board: &Board) -> bool {
        false
    }

    /// An adjustment for a legal root move, from the mover's perspective.
    fn candidate_adjustment(&self, _board: &Board, _color: Color, _pos: Position) -> i32 {
        0
    }

    /// Static terms and context for an extended Strategic profile.
    fn strategic_board_features(
        &self,
        _board: &Board,
        _color: Color,
    ) -> Option<strategic::StrategicBoardFeatures> {
        None
    }

    /// Candidate observations before search decides whether to apply them.
    fn strategic_move_features(
        &self,
        _board: &Board,
        _color: Color,
        _pos: Position,
    ) -> Option<strategic::StrategicMoveFeatures> {
        None
    }

    /// Returns the name of this evaluator.
    fn name(&self) -> &str;

    /// Returns a stable identity for score-affecting evaluator context.
    fn context_fingerprint(&self) -> u64;
}
