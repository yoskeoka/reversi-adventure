use reversi_engine::board::Board;
use reversi_engine::moves;
use reversi_engine::types::{Color, Position};
use serde_json::Value;
use std::io::Write;
use std::process::{Command, Stdio};

const INITIAL: &str = "...........................WB......BW...........................";

#[test]
fn explicit_v2_baseline_overrides_default_during_midgame() {
    let (board, side) = midgame_position();
    let settings = [
        "--advisor-analysis",
        "--opening-depth",
        "2",
        "--node-limit-only",
        "1000000",
    ];
    let (ok, expected) = invoke_position(&settings, &board, side);
    assert!(ok);
    let mut profiled = settings.to_vec();
    profiled.extend([
        "--strategic-profile",
        concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../../models/strategic/baseline-v2.json"
        ),
    ]);
    let (ok, actual) = invoke_position(&profiled, &board, side);
    assert!(ok);
    let mut expected: Value = serde_json::from_str(&expected).unwrap();
    let mut actual: Value = serde_json::from_str(&actual).unwrap();
    let default_config_id = expected.as_object_mut().unwrap().remove("config_id");
    let baseline_config_id = actual.as_object_mut().unwrap().remove("config_id");
    assert_ne!(default_config_id, baseline_config_id);
    assert_ne!(
        actual["scores"], expected["scores"],
        "default={expected}, baseline={actual}"
    );
    assert_eq!(actual["board"], expected["board"]);
    assert_eq!(actual["side"], expected["side"]);
    assert_eq!(actual["outcome"], expected["outcome"]);
    assert_eq!(actual["completed_depth"], expected["completed_depth"]);
}

#[test]
fn project_cli_rejects_malformed_profiles_and_non_strategic_evaluators_at_startup() {
    let malformed = concat!(env!("CARGO_MANIFEST_DIR"), "/Cargo.toml");
    let baseline = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../models/strategic/baseline-v1.json"
    );
    for args in [
        vec!["--strategic-profile", malformed],
        vec!["--evaluator", "novice", "--strategic-profile", baseline],
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_reversi-ai-cli"))
            .args(args)
            .stdin(Stdio::null())
            .output()
            .unwrap();
        assert!(!output.status.success());
        assert!(output.stdout.is_empty());
    }
}

#[test]
fn maximum_match_and_advisor_settings_remain_budget_bounded() {
    for mode in ["--decision-move-phases", "--advisor-analysis"] {
        let (ok, output) = invoke(&[
            mode,
            "--opening-depth",
            "12",
            "--midgame-depth",
            "16",
            "--exact-solver-empty-squares",
            "30",
            "--node-limit",
            "200",
        ]);
        assert!(ok, "{mode}");
        if mode == "--advisor-analysis" {
            let value: Value = serde_json::from_str(&output).unwrap();
            assert_eq!(value["exact"], false);
            let depth = value["completed_depth"].as_u64().unwrap();
            assert!((1..12).contains(&depth));
            assert_eq!(value["scores"].as_array().unwrap().len(), 4);
        } else {
            assert!(matches!(
                output.trim(),
                "p1\tc4" | "p1\td3" | "p1\te6" | "p1\tf5"
            ));
        }
    }
}

fn invoke(args: &[&str]) -> (bool, String) {
    invoke_position(args, INITIAL, "B")
}

fn midgame_position() -> (String, &'static str) {
    let mut board = Board::new();
    let mut turn = Color::Black;
    while board.count(Color::Black) + board.count(Color::White) < 24 {
        let legal = moves::legal_moves(&board, turn);
        if legal == 0 {
            turn = turn.opponent();
            continue;
        }
        board = moves::make_move(
            &board,
            turn,
            Position::from_bit_index(legal.trailing_zeros() as u8),
        );
        turn = turn.opponent();
    }
    if moves::legal_moves(&board, turn) == 0 {
        turn = turn.opponent();
    }
    assert_ne!(moves::legal_moves(&board, turn), 0);
    let side = if turn == Color::Black { "B" } else { "W" };
    (board.to_board_string().replace('\n', ""), side)
}

fn invoke_position(args: &[&str], board: &str, side: &str) -> (bool, String) {
    let mut child = Command::new(env!("CARGO_BIN_EXE_reversi-ai-cli"))
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    writeln!(child.stdin.take().unwrap(), "p1\t{board}\t{side}").unwrap();
    let output = child.wait_with_output().unwrap();
    (
        output.status.success(),
        String::from_utf8(output.stdout).unwrap(),
    )
}

#[test]
fn advisor_cli_emits_complete_json_and_match_mode_stays_tab_delimited() {
    let (ok, output) = invoke(&[
        "--advisor-analysis",
        "--opening-depth",
        "2",
        "--midgame-depth",
        "3",
        "--exact-solver-empty-squares",
        "0",
    ]);
    assert!(ok);
    assert_eq!(output.lines().count(), 1);
    let value: Value = serde_json::from_str(&output).unwrap();
    assert_eq!(value["schema_version"], 2);
    assert_eq!(value["score_contract"], "winner-empty-v1");
    assert!(value["config_id"]
        .as_str()
        .unwrap()
        .starts_with("project-ai-advisor-v2:"));
    assert_eq!(value["position_id"], "p1");
    assert_eq!(value["board"], INITIAL);
    assert_eq!(value["side"], "B");
    assert_eq!(value["outcome"], "move");
    assert_eq!(value["completed_depth"], 2);
    let scores = value["scores"].as_array().unwrap();
    assert_eq!(scores.len(), 4);
    assert!(scores.iter().all(|score| score["completed_depth"] == 2));
    for score in scores {
        assert_eq!(
            score["observation"],
            serde_json::json!({
                "opponent_legal_moves": 3, "opponent_corners": [], "flipped_discs": 1,
                "openness": 4, "next": "opponent_move",
            })
        );
    }
    let (ok, output) = invoke(&[
        "--opening-depth",
        "1",
        "--midgame-depth",
        "1",
        "--endgame-depth",
        "1",
        "--exact-solver-empty-squares",
        "0",
    ]);
    assert!(ok);
    assert!(output.starts_with("p1\t"));
}

#[test]
fn strategic_observations_preserve_exactness_and_mover_perspective() {
    let board = ".WB.....BW........B.............................................";
    let swapped = board.replace('B', "x").replace('W', "B").replace('x', "W");
    let args = [
        "--advisor-analysis",
        "--opening-depth",
        "2",
        "--exact-solver-empty-squares",
        "0",
    ];
    let mut reference = None;
    for (board, side) in [(board, "B"), (&swapped, "W")] {
        let (ok, output) = invoke_position(&args, board, side);
        assert!(ok);
        let value: Value = serde_json::from_str(&output).unwrap();
        assert_eq!(value["side"], side);
        let scores = value["scores"].as_array().unwrap();
        let terminal = scores.iter().find(|score| score["move"] == "a1").unwrap();
        assert_eq!(terminal["value"], 64);
        assert_eq!(terminal["exact"], true);
        assert_eq!(terminal["observation"]["next"], "game_over");
        assert!(scores
            .iter()
            .any(|score| score["exact"] == false && score["observation"].is_object()));
        if let Some(black_scores) = &reference {
            assert_eq!(scores, black_scores);
        } else {
            reference = Some(scores.clone());
        }
    }
}

#[test]
fn advisor_cli_rejects_incomplete_initial_iteration_without_output() {
    let (ok, output) = invoke(&["--advisor-analysis", "--node-limit", "1"]);
    assert!(!ok);
    assert!(output.is_empty());
}

#[test]
fn printed_advisor_config_id_matches_analysis_and_validates_mode() {
    let settings = [
        "--advisor-analysis",
        "--opening-depth",
        "2",
        "--midgame-depth",
        "3",
        "--exact-solver-empty-squares",
        "0",
    ];
    let (ok, analysis) = invoke(&settings);
    assert!(ok);
    let analysis: Value = serde_json::from_str(&analysis).unwrap();
    let output = Command::new(env!("CARGO_BIN_EXE_reversi-ai-cli"))
        .args(settings)
        .arg("--print-advisor-config-id")
        .output()
        .unwrap();
    assert!(output.status.success());
    assert_eq!(
        String::from_utf8(output.stdout).unwrap(),
        format!("{}\n", analysis["config_id"].as_str().unwrap())
    );
    for invalid in [
        vec!["--print-advisor-config-id"],
        vec![
            "--advisor-analysis",
            "--print-advisor-config-id",
            "--opening-depth",
            "13",
        ],
        vec![
            "--advisor-analysis",
            "--print-advisor-config-id",
            "--evaluator",
            "trained",
            "--trained-artifact",
            "/nonexistent/reversi-ai-artifact.json",
        ],
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_reversi-ai-cli"))
            .args(invalid)
            .output()
            .unwrap();
        assert!(!output.status.success());
        assert!(output.stdout.is_empty());
    }
}
