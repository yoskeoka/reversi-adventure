use godot::prelude::*;
use reversi_ai::config::AiConfig;
use reversi_ai::eval::novice::NoviceEvaluator;
use reversi_ai::eval::strategic::StrategicEvaluator;
use reversi_ai::player::AiPlayer;
use reversi_ai::search::{SearchBudget, SearchOutcome};
use reversi_engine::board::Board;
use reversi_engine::game::Game;
use reversi_engine::types::{Color, GameStatus, Position};
use std::time::Duration;

fn explicit_ai_config(opening: i64, midgame: i64, endgame: i64, exact: i64) -> Option<AiConfig> {
    if ![opening, midgame, endgame]
        .iter()
        .all(|depth| (1..=64).contains(depth))
        || !(0..=30).contains(&exact)
    {
        return None;
    }
    Some(
        AiConfig::new(opening as u8, midgame as u8, endgame as u8)
            .with_exact_solver_empty_squares(exact as u32),
    )
}

#[cfg(test)]
mod config_tests {
    use super::*;

    #[test]
    fn explicit_settings_preserve_values_and_reject_before_conversion() {
        for exact in [0, 16, 18, 20, 22, 24, 30] {
            let config = explicit_ai_config(1, 18, 64, exact).unwrap();
            assert_eq!(
                (
                    config.opening_depth,
                    config.midgame_depth,
                    config.endgame_depth
                ),
                (1, 18, 64)
            );
            assert_eq!(config.exact_solver_empty_squares, exact as u32);
        }
        for invalid in [i64::MIN, -1, 0, 65, 256, 1 << 32, i64::MAX] {
            assert!(explicit_ai_config(invalid, 12, 12, 16).is_none());
            assert!(explicit_ai_config(12, invalid, 12, 16).is_none());
            assert!(explicit_ai_config(12, 12, invalid, 16).is_none());
        }
        for invalid in [i64::MIN, -1, 31, 1 << 32, i64::MAX] {
            assert!(explicit_ai_config(12, 12, 12, invalid).is_none());
        }
        assert_eq!(AiConfig::new(12, 12, 12).exact_solver_empty_squares, 16);
    }
}

/// GDScript-callable wrapper for the Reversi game engine.
#[derive(GodotClass)]
#[class(base=RefCounted)]
pub struct ReversiGame {
    game: Game,
    ai: Option<AiPlayer>,
    base: Base<RefCounted>,
}

#[godot_api]
impl IRefCounted for ReversiGame {
    fn init(base: Base<RefCounted>) -> Self {
        Self {
            game: Game::new(),
            ai: None,
            base,
        }
    }
}

#[godot_api]
impl ReversiGame {
    /// Returns the cell state: 0=empty, 1=black, 2=white.
    #[func]
    fn get_cell(&self, row: i32, col: i32) -> i32 {
        if !(0..8).contains(&row) || !(0..8).contains(&col) {
            return 0;
        }
        match self.game.board().get(Position::new(row as u8, col as u8)) {
            None => 0,
            Some(Color::Black) => 1,
            Some(Color::White) => 2,
        }
    }

    /// Returns legal moves as an Array of Vector2i (row, col).
    #[func]
    fn get_legal_moves(&self) -> Array<Vector2i> {
        let moves_mask = self.game.legal_moves();
        let mut arr = Array::new();
        let mut bits = moves_mask;
        while bits != 0 {
            let index = bits.trailing_zeros() as u8;
            let pos = Position::from_bit_index(index);
            arr.push(Vector2i::new(pos.row as i32, pos.col as i32));
            bits &= bits - 1;
        }
        arr
    }

    /// Returns the current turn: 1=black, 2=white.
    #[func]
    fn get_current_turn(&self) -> i32 {
        match self.game.current_turn() {
            Color::Black => 1,
            Color::White => 2,
        }
    }

    /// Returns the score as Vector2i (black_count, white_count).
    #[func]
    fn get_score(&self) -> Vector2i {
        let (b, w) = self.game.score();
        Vector2i::new(b as i32, w as i32)
    }

    /// Returns true if the game is over.
    #[func]
    fn is_game_over(&self) -> bool {
        self.game.is_game_over()
    }

    /// Returns the game status: 0=in_progress, 1=passed, 2=game_over.
    #[func]
    fn get_status(&self) -> i32 {
        match self.game.status() {
            GameStatus::InProgress => 0,
            GameStatus::Passed => 1,
            GameStatus::GameOver(_) => 2,
        }
    }

    /// Returns the winner: 0=none/not over, 1=black, 2=white, 3=draw.
    #[func]
    fn get_winner(&self) -> i32 {
        match self.game.winner() {
            None => 0,
            Some(reversi_engine::types::GameResult::Win(Color::Black)) => 1,
            Some(reversi_engine::types::GameResult::Win(Color::White)) => 2,
            Some(reversi_engine::types::GameResult::Draw) => 3,
        }
    }

    /// Makes a move. Returns the status (0/1/2) or -1 on error.
    #[func]
    fn play(&mut self, row: i32, col: i32) -> i32 {
        if !(0..8).contains(&row) || !(0..8).contains(&col) {
            return -1;
        }
        match self.game.play(Position::new(row as u8, col as u8)) {
            Ok(status) => match status {
                GameStatus::InProgress => 0,
                GameStatus::Passed => 1,
                GameStatus::GameOver(_) => 2,
            },
            Err(_) => -1,
        }
    }

    /// Passes the current player's turn. Returns status or -1 on error.
    #[func]
    fn pass_turn(&mut self) -> i32 {
        match self.game.pass_turn() {
            Ok(status) => match status {
                GameStatus::InProgress => 0,
                GameStatus::Passed => 1,
                GameStatus::GameOver(_) => 2,
            },
            Err(_) => -1,
        }
    }

    /// Returns the board as an 8-line string (B=black, W=white, .=empty).
    #[func]
    fn get_board_string(&self) -> GString {
        GString::from(&self.game.board().to_board_string())
    }

    /// Sets the board from a string. Returns true on success.
    #[func]
    fn set_board_from_string(&mut self, s: GString) -> bool {
        match Board::from_string(&s.to_string()) {
            Ok(board) => {
                self.game = Game::from_board(board, self.game.current_turn());
                true
            }
            Err(_) => false,
        }
    }

    /// Returns the number of moves played.
    #[func]
    fn get_move_count(&self) -> i32 {
        self.game.move_history().len() as i32
    }

    /// Returns the move history in standard Othello notation.
    #[func]
    fn get_move_history(&self) -> GString {
        GString::from(&self.game.move_history_string())
    }

    /// Sets up the AI with the given evaluator and depth configuration.
    /// evaluator_name: "strategic" or "novice".
    /// Returns false if evaluator_name is unknown.
    #[func]
    fn set_ai(
        &mut self,
        evaluator_name: GString,
        opening_depth: i32,
        midgame_depth: i32,
        endgame_depth: i32,
    ) -> bool {
        let config = AiConfig::new(
            opening_depth as u8,
            midgame_depth as u8,
            endgame_depth as u8,
        );
        self.install_ai(&evaluator_name.to_string(), config)
    }

    /// Validate explicit search settings before replacing the AI.
    #[func]
    fn set_ai_with_exact_threshold(
        &mut self,
        evaluator_name: GString,
        opening_depth: i64,
        midgame_depth: i64,
        endgame_depth: i64,
        exact: i64,
    ) -> bool {
        let Some(config) = explicit_ai_config(opening_depth, midgame_depth, endgame_depth, exact)
        else {
            return false;
        };
        self.install_ai(&evaluator_name.to_string(), config)
    }
    fn install_ai(&mut self, name: &str, config: AiConfig) -> bool {
        let evaluator: Box<dyn reversi_ai::eval::BoardEvaluator> = match name {
            "strategic" => Box::new(StrategicEvaluator::new()),
            "novice" => Box::new(NoviceEvaluator::new()),
            _ => return false,
        };
        self.ai = Some(AiPlayer::new(evaluator, config));
        true
    }

    /// Returns the AI's best move as Vector2i (row, col).
    /// Returns (-1, -1) if no AI is set or game is over.
    #[func]
    fn ai_think(&mut self) -> Vector2i {
        self.ai_think_with_budget(500, 0)
    }

    /// Returns the AI's best move within a caller-provided turn budget.
    /// `node_limit <= 0` leaves the deterministic node ceiling disabled.
    #[func]
    fn ai_think_with_budget(&mut self, time_limit_millis: i64, node_limit: i64) -> Vector2i {
        let Some(ai) = &mut self.ai else {
            return Vector2i::new(-1, -1);
        };
        if self.game.is_game_over() {
            return Vector2i::new(-1, -1);
        }
        let board = *self.game.board();
        let color = self.game.current_turn();
        let budget =
            SearchBudget::with_time_limit(Duration::from_millis(time_limit_millis.max(0) as u64));
        let budget = if node_limit > 0 {
            budget.with_node_limit(node_limit as u64)
        } else {
            budget
        };
        match ai.think(&board, color, &budget).outcome {
            SearchOutcome::Move(position) => {
                Vector2i::new(position.row as i32, position.col as i32)
            }
            SearchOutcome::Pass | SearchOutcome::GameOver => Vector2i::new(-1, -1),
        }
    }

    /// Returns the AI's move explanation as a VarDictionary.
    /// Returns empty VarDictionary if no AI is set or game is over.
    #[func]
    fn ai_explain_move(&mut self) -> VarDictionary {
        let Some(ai) = &mut self.ai else {
            return VarDictionary::new();
        };
        if self.game.is_game_over() {
            return VarDictionary::new();
        }
        let board = *self.game.board();
        let color = self.game.current_turn();
        let budget = SearchBudget::with_time_limit(Duration::from_millis(500));
        let Some(explanation) = ai.explain(&board, color, &budget) else {
            return VarDictionary::new();
        };

        let mut pv_arr = Array::<Vector2i>::new();
        for pos in &explanation.pv {
            pv_arr.push(Vector2i::new(pos.row as i32, pos.col as i32));
        }

        let mut factors = VarDictionary::new();
        factors.set("corner_control", explanation.factors.corner_control);
        factors.set("stability", explanation.factors.stability);
        factors.set("mobility", explanation.factors.mobility);
        factors.set("edge_control", explanation.factors.edge_control);
        factors.set("parity", explanation.factors.parity);
        factors.set("piece_count", explanation.factors.piece_count);

        let mut dict = VarDictionary::new();
        dict.set(
            "best_move",
            Vector2i::new(
                explanation.best_move.row as i32,
                explanation.best_move.col as i32,
            ),
        );
        dict.set("pv", &pv_arr.to_variant());
        dict.set("score", explanation.score);
        dict.set(
            "primary_reason",
            &GString::from(explanation.primary_reason.as_str()).to_variant(),
        );
        dict.set("factors", &factors.to_variant());
        dict
    }
}
