use reversi_ai::config::{AiConfig, DecisionMoveConfig};
use reversi_ai::eval::strategic::StrategicEvaluator;
use reversi_ai::eval::strategic_profile::StrategicProfile;
use reversi_ai::eval::BoardEvaluator;
use reversi_ai::explain::{observe_candidate, CandidateNext};
use reversi_ai::search::{SearchBudget, SearchEngine, SearchOutcome};
use reversi_engine::board::Board;
use reversi_engine::moves::{flipped_pieces, legal_moves, make_move_with_flips};
use reversi_engine::types::{Color, Position};
use serde_json::Value;
use std::collections::{HashMap, HashSet};

const COLORS: [Color; 2] = [Color::Black, Color::White];
const CORNERS: u64 = 0x8100_0000_0000_0081;

fn positions(bits: u64) -> impl Iterator<Item = Position> {
    (0..64)
        .map(Position::from_bit_index)
        .filter(move |p| bits & p.bit_mask() != 0)
}

fn square(value: &Value) -> Position {
    let bytes = value.as_str().unwrap().as_bytes();
    assert_eq!(bytes.len(), 2);
    assert!((b'a'..=b'h').contains(&bytes[0]));
    assert!((b'1'..=b'8').contains(&bytes[1]));
    Position::new(bytes[1] - b'1', bytes[0] - b'a')
}

fn color(value: &str) -> Color {
    match value {
        "B" => Color::Black,
        "W" => Color::White,
        _ => panic!("invalid color {value}"),
    }
}

fn color_code(color: Option<Color>) -> char {
    match color {
        Some(Color::Black) => 'B',
        Some(Color::White) => 'W',
        None => '.',
    }
}

#[derive(Clone, Copy)]
struct Transform {
    turns: u8,
    reflect: bool,
    swap: bool,
}

impl Transform {
    fn position(self, pos: Position) -> Position {
        let mut row = pos.row;
        let mut col = pos.col;
        if self.reflect {
            col = 7 - col;
        }
        for _ in 0..self.turns {
            (row, col) = (col, 7 - row);
        }
        Position::new(row, col)
    }

    fn color(self, color: Color) -> Color {
        if self.swap {
            color.opponent()
        } else {
            color
        }
    }

    fn board(self, board: Board) -> Board {
        let mut result = Board::empty();
        for side in COLORS {
            for pos in positions(board.pieces(side)) {
                result.set(self.position(pos), self.color(side));
            }
        }
        result
    }

    fn squares(self, values: &Value) -> u64 {
        let moves = values.as_array().unwrap();
        let bits = moves
            .iter()
            .map(|value| self.position(square(value)).bit_mask())
            .fold(0, |mask, bit| mask | bit);
        assert_eq!(bits.count_ones() as usize, moves.len());
        bits
    }
}

fn neighbors(pos: Position) -> impl Iterator<Item = Position> {
    positions(u64::MAX).filter(move |neighbor| {
        *neighbor != pos
            && neighbor.row.abs_diff(pos.row) <= 1
            && neighbor.col.abs_diff(pos.col) <= 1
    })
}

fn potential(board: Board, side: Color) -> u64 {
    positions(board.empty_cells())
        .filter(|pos| neighbors(*pos).any(|neighbor| board.get(neighbor) == Some(side.opponent())))
        .fold(0, |mask, pos| mask | pos.bit_mask())
}

fn frontier(board: Board, side: Color) -> u32 {
    positions(board.pieces(side))
        .filter(|pos| neighbors(*pos).any(|neighbor| board.get(neighbor).is_none()))
        .count() as u32
}

fn ray_flips(board: Board, side: Color, pos: Position) -> u64 {
    let mut flips = 0;
    for (dr, dc) in [
        (-1, -1),
        (-1, 0),
        (-1, 1),
        (0, -1),
        (0, 1),
        (1, -1),
        (1, 0),
        (1, 1),
    ] {
        let (mut row, mut col) = (i32::from(pos.row) + dr, i32::from(pos.col) + dc);
        let mut line = 0;
        while (0..8).contains(&row) && (0..8).contains(&col) {
            let square = Position::new(row as u8, col as u8);
            match board.get(square) {
                Some(piece) if piece == side => {
                    flips |= line;
                    break;
                }
                Some(_) => line |= square.bit_mask(),
                None => break,
            }
            (row, col) = (row + dr, col + dc);
        }
    }
    flips
}

#[derive(Clone, Copy)]
struct State {
    board: Board,
    side: Color,
}

#[derive(Clone, Copy)]
struct Placement {
    from: State,
    pos: Position,
    flips: u64,
}

impl State {
    fn place(self, pos: Position) -> (Self, Placement) {
        let State { board, side } = self;
        assert_ne!(
            legal_moves(&board, side) & pos.bit_mask(),
            0,
            "{side:?} {pos:?}"
        );
        let flips = flipped_pieces(&board, side, pos);
        assert_eq!(flips, ray_flips(board, side, pos));
        let child = make_move_with_flips(&board, side, pos, flips);
        (
            State {
                board: child,
                side: side.opponent(),
            },
            Placement {
                from: self,
                pos,
                flips,
            },
        )
    }

    fn pass(self) -> Self {
        assert_eq!(legal_moves(&self.board, self.side), 0);
        assert_ne!(
            legal_moves(&self.board, self.side.opponent()),
            0,
            "terminal"
        );
        Self {
            board: self.board,
            side: self.side.opponent(),
        }
    }
}

fn replay_steps(
    state: State,
    moves: &Value,
    transform: Transform,
) -> impl Iterator<Item = (State, Option<Placement>)> + '_ {
    moves
        .as_array()
        .unwrap()
        .iter()
        .scan(state, move |state, step| {
            let (child, placement) = if step.as_str().unwrap() == "pass" {
                (state.pass(), None)
            } else {
                let (child, placement) = state.place(transform.position(square(step)));
                (child, Some(placement))
            };
            *state = child;
            Some((child, placement))
        })
}

fn replay(state: State, moves: &Value, transform: Transform) -> (State, Option<Placement>) {
    replay_steps(state, moves, transform)
        .last()
        .unwrap_or((state, None))
}

fn edge_positions(edge: &str) -> impl Iterator<Item = Position> + '_ {
    (0..8).map(move |i| match edge {
        "top" => Position::new(0, i),
        "right" => Position::new(i, 7),
        "bottom" => Position::new(7, i),
        "left" => Position::new(i, 0),
        _ => panic!("invalid edge {edge}"),
    })
}

fn edge_label(cells: &str) -> Option<(&'static str, char)> {
    for (own, other) in [('B', 'W'), ('W', 'B')] {
        let geometry = cells.replace(own, "S").replace(other, "O");
        match geometry.as_str() {
            "..SSSSS." | ".SSSSS.." => return Some(("wing", own)),
            ".SSSSSS." => return Some(("mountain", own)),
            "..SSSS.." => return Some(("block", own)),
            "..SOOS.." => return Some(("bomb", own)),
            _ => {}
        }
    }
    None
}

fn expected_board(value: &Value, transform: Transform) -> Board {
    transform.board(Board::from_string(&value.as_str().unwrap().replace('/', "\n")).unwrap())
}

fn orthogonal_neighbors(pos: Position) -> impl Iterator<Item = Position> {
    [(0, -1), (0, 1), (-1, 0), (1, 0)]
        .into_iter()
        .filter_map(move |(dr, dc)| {
            let row = pos.row as i8 + dr;
            let col = pos.col as i8 + dc;
            ((0..8).contains(&row) && (0..8).contains(&col))
                .then(|| Position::new(row as u8, col as u8))
        })
}

fn empty_regions(board: Board) -> HashSet<u64> {
    let mut remaining = board.empty_cells();
    let mut regions = HashSet::new();
    while let Some(seed) = positions(remaining).next() {
        let mut region = seed.bit_mask();
        let mut pending = vec![seed];
        remaining &= !region;
        while let Some(pos) = pending.pop() {
            for next in orthogonal_neighbors(pos) {
                let bit = next.bit_mask();
                if remaining & bit != 0 {
                    remaining &= !bit;
                    region |= bit;
                    pending.push(next);
                }
            }
        }
        regions.insert(region);
    }
    regions
}

fn check_regions(board: Board, regions: &Value, transform: Transform) {
    let mut actual = empty_regions(board);
    let black = legal_moves(&board, transform.color(Color::Black));
    let white = legal_moves(&board, transform.color(Color::White));
    for region in regions.as_array().unwrap() {
        let squares = transform.squares(&region["squares"]);
        assert!(actual.remove(&squares), "unexpected region {region}");
        assert_eq!(black & squares, transform.squares(&region["black"]));
        assert_eq!(white & squares, transform.squares(&region["white"]));
        let parity = if squares.count_ones().is_multiple_of(2) {
            "even"
        } else {
            "odd"
        };
        assert_eq!(region["parity"], parity);
    }
    assert!(actual.is_empty(), "unlisted regions: {actual:?}");
}

fn is_terminal(board: Board) -> bool {
    COLORS.iter().all(|&side| legal_moves(&board, side) == 0)
}

fn reserve_access(board: Board, owner: Color, target: Position) -> &'static str {
    let bit = target.bit_mask();
    match (
        legal_moves(&board, owner) & bit != 0,
        legal_moves(&board, owner.opponent()) & bit != 0,
    ) {
        (true, false) => "exclusive",
        (true, true) => "shared",
        (false, _) => "unavailable",
    }
}

fn check_reserve(state: State, expected: &Value, transform: Transform) -> u32 {
    let mut replies_checked = 0;
    for case in expected.as_array().unwrap() {
        let target = transform.position(square(&case["square"]));
        assert_eq!(reserve_access(state.board, state.side, target), "exclusive");
        let moves = case["moves"].as_array().unwrap();
        assert_eq!(moves.len(), 1);
        let alternative = transform.position(square(&moves[0]));
        assert_ne!(alternative, target);
        let (child, _) = state.place(alternative);
        let access = reserve_access(child.board, state.side, target);
        assert_eq!(case["immediate"], access);

        let mut replies = HashMap::new();
        for reply in positions(legal_moves(&child.board, child.side)) {
            let (after, _) = child.place(reply);
            let access = if is_terminal(after.board) {
                "terminal"
            } else {
                reserve_access(after.board, state.side, target)
            };
            replies.insert(Some(reply), access);
        }
        if replies.is_empty() && !is_terminal(child.board) {
            let after = child.pass();
            replies.insert(None, reserve_access(after.board, after.side, target));
        }
        let preserved = access == "exclusive"
            && !replies.is_empty()
            && replies.values().all(|&access| access == "exclusive");
        assert_eq!(case["preserved"], preserved);
        for (reply, expected) in case["replies"].as_object().unwrap() {
            let reply =
                (reply != "pass").then(|| transform.position(square(&Value::from(reply.as_str()))));
            assert_eq!(Some(expected.as_str().unwrap()), replies.remove(&reply));
            replies_checked += 1;
        }
        assert!(replies.is_empty(), "unlisted reserve replies: {replies:?}");
    }
    replies_checked
}

fn full_width_score(state: State) -> i32 {
    let legal = legal_moves(&state.board, state.side);
    if legal != 0 {
        return positions(legal)
            .map(|pos| -full_width_score(state.place(pos).0))
            .max()
            .unwrap();
    }
    if !is_terminal(state.board) {
        return -full_width_score(state.pass());
    }
    let difference =
        state.board.count(state.side) as i32 - state.board.count(state.side.opponent()) as i32;
    difference + difference.signum() * state.board.empty_cells().count_ones() as i32
}

fn check_exact(state: State, expected: &Value, transform: Transform) {
    assert!(state.board.empty_cells().count_ones() <= 6);
    let mut scores: HashMap<_, _> = positions(legal_moves(&state.board, state.side))
        .map(|pos| (pos, -full_width_score(state.place(pos).0)))
        .collect();
    let best = *scores
        .values()
        .max()
        .expect("exact fixture must have a candidate");
    let best_moves = scores
        .iter()
        .filter(|&(_, &score)| score == best)
        .fold(0, |mask, (pos, _)| mask | pos.bit_mask());
    assert_eq!(best_moves, transform.squares(&expected["best"]));
    for (pos, score) in expected["scores"].as_object().unwrap() {
        let pos = transform.position(square(&Value::from(pos.as_str())));
        assert_eq!(
            scores.remove(&pos).map(i64::from),
            Some(score.as_i64().unwrap()),
            "{pos:?}"
        );
    }
    assert!(scores.is_empty(), "unlisted exact candidates: {scores:?}");
}

struct Line<'a> {
    root: State,
    placements: &'a [Placement],
}

fn expected_placement(value: &Value, transform: Transform) -> Option<(Position, Color)> {
    (!value.is_null()).then(|| {
        (
            transform.position(square(&value["move"])),
            transform.color(color(value["color"].as_str().unwrap())),
        )
    })
}

fn check(
    state: State,
    last: Option<Placement>,
    expect: &Value,
    transform: Transform,
    line: Option<Line<'_>>,
) -> u32 {
    let State { board, side } = state;
    let legal = legal_moves(&board, side);
    let other_legal = legal_moves(&board, side.opponent());
    for color in COLORS {
        let moves = legal_moves(&board, color);
        let expected = positions(board.empty_cells())
            .filter(|pos| ray_flips(board, color, *pos) != 0)
            .fold(0, |mask, pos| mask | pos.bit_mask());
        assert_eq!(moves, expected);
        assert_eq!(moves & !potential(board, color), 0);
    }
    let observation = last.map(|last| {
        let observation = observe_candidate(&last.from.board, last.from.side, last.pos).unwrap();
        let next = match (legal, other_legal) {
            (0, 0) => CandidateNext::GameOver,
            (0, _) => CandidateNext::OpponentPass,
            _ => CandidateNext::OpponentMove,
        };
        assert_eq!(observation.next, next);
        assert_eq!(observation.flipped_discs, last.flips.count_ones());
        assert_eq!(observation.opponent_legal_moves, legal.count_ones());
        let observed_corners = observation
            .opponent_corners
            .iter()
            .fold(0, |mask, corner| mask | corner.bit_mask());
        assert_eq!(observed_corners, legal & CORNERS);
        observation
    });
    let expectations = expect
        .as_object()
        .expect("expected checks must be an object");
    assert!(
        !expectations.is_empty(),
        "expected checks must not be empty"
    );
    let mut replies_checked = 0;
    for (key, value) in expectations {
        match key.as_str() {
            "board" => assert_eq!(board, expected_board(value, transform)),
            "to_move" => assert_eq!(side, transform.color(color(value.as_str().unwrap()))),
            "legal_moves" => assert_eq!(legal, transform.squares(value)),
            "illegal_moves" => assert_eq!(legal & transform.squares(value), 0),
            "other_legal_moves" => assert_eq!(other_legal, transform.squares(value)),
            "regions" => check_regions(board, value, transform),
            "reserve" => replies_checked += check_reserve(state, value, transform),
            "exact" => check_exact(state, value, transform),
            "region_closures" => {
                let actual: Vec<_> = line
                    .as_ref()
                    .unwrap()
                    .placements
                    .iter()
                    .filter(|placed| {
                        orthogonal_neighbors(placed.pos)
                            .all(|pos| placed.from.board.get(pos).is_some())
                    })
                    .map(|placed| Some((placed.pos, placed.from.side)))
                    .collect();
                let expected: Vec<_> = value
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|entry| expected_placement(entry, transform))
                    .collect();
                assert_eq!(actual, expected);
            }
            "tracked_closures" => {
                let line = line.as_ref().unwrap();
                let mut regions = empty_regions(line.root.board);
                for entry in value.as_array().unwrap() {
                    let squares = transform.squares(&entry["squares"]);
                    assert!(
                        regions.remove(&squares),
                        "unexpected tracked region {entry}"
                    );
                    let actual = if board.empty_cells() & squares == 0 {
                        let placed = line
                            .placements
                            .iter()
                            .rev()
                            .find(|placed| placed.pos.bit_mask() & squares != 0)
                            .expect("filled region must have a placement");
                        Some((placed.pos, placed.from.side))
                    } else {
                        None
                    };
                    assert_eq!(actual, expected_placement(&entry["last"], transform));
                }
                assert!(regions.is_empty(), "unlisted tracked regions");
            }
            "final_move" => {
                let actual = if is_terminal(board) {
                    let placed = line
                        .as_ref()
                        .unwrap()
                        .placements
                        .last()
                        .expect("terminal line must have a final placement");
                    Some((placed.pos, placed.from.side))
                } else {
                    None
                };
                assert_eq!(actual, expected_placement(value, transform));
            }
            "flips" => assert_eq!(last.unwrap().flips, transform.squares(value)),
            "openness" | "distinct_openness" => {
                let last = last.unwrap();
                let empty_neighbors = positions(last.flips)
                    .flat_map(neighbors)
                    .filter(|p| board.get(*p).is_none());
                let actual = if key == "openness" {
                    let count = empty_neighbors.count();
                    assert_eq!(observation.as_ref().unwrap().openness as usize, count);
                    count
                } else {
                    empty_neighbors.collect::<HashSet<_>>().len()
                };
                assert_eq!(actual as u64, value.as_u64().unwrap());
            }
            "frontier" | "potential" | "legal_count" => {
                for (code, count) in value.as_object().unwrap() {
                    let subject = transform.color(color(code));
                    let actual = match key.as_str() {
                        "frontier" => frontier(board, subject),
                        "potential" => potential(board, subject).count_ones(),
                        _ => legal_moves(&board, subject).count_ones(),
                    };
                    assert_eq!(
                        u64::from(actual),
                        count.as_u64().unwrap(),
                        "metric {key} {code}"
                    );
                }
            }
            "potential_contains" | "potential_excludes" => {
                for (code, coords) in value.as_object().unwrap() {
                    let subject = transform.color(color(code));
                    let target = transform.squares(coords);
                    let expected = if key == "potential_contains" {
                        target
                    } else {
                        0
                    };
                    assert_eq!(potential(board, subject) & target, expected);
                }
            }
            "edges" => {
                for edge in value.as_array().unwrap() {
                    // Transform each square in fixture order, including for reflected edges.
                    let cells: String = edge_positions(edge["edge"].as_str().unwrap())
                        .map(|pos| color_code(board.get(transform.position(pos))))
                        .collect();
                    let mut expected = edge["cells"].as_str().unwrap().to_owned();
                    if transform.swap {
                        expected = expected
                            .replace('B', "x")
                            .replace('W', "B")
                            .replace('x', "W");
                    }
                    assert_eq!(cells, expected);
                    if let Some(label) = edge["label"].as_str() {
                        let expected_color = color_code(Some(
                            transform.color(color(edge["color"].as_str().unwrap())),
                        ));
                        assert_eq!(edge_label(&cells), Some((label, expected_color)));
                        let reversed: String = cells.chars().rev().collect();
                        assert_eq!(edge_label(&reversed), Some((label, expected_color)));
                    }
                }
            }
            "corner_replies" => assert_eq!(legal & CORNERS, transform.squares(value)),
            "new_corner_replies" => assert_eq!(
                legal & CORNERS & !legal_moves(&last.unwrap().from.board, side),
                transform.squares(value)
            ),
            "near_corner" => {
                let last = last.unwrap();
                let corner = transform.position(square(&value["corner"]));
                assert_ne!(CORNERS & corner.bit_mask(), 0);
                assert_eq!(last.from.board.get(corner), None);
                let mut delta = [
                    last.pos.row.abs_diff(corner.row),
                    last.pos.col.abs_diff(corner.col),
                ];
                delta.sort_unstable();
                let expected = match value["type"].as_str().unwrap() {
                    "X" => [1, 1],
                    "C" => [0, 1],
                    other => panic!("unknown geometry {other}"),
                };
                assert_eq!(delta, expected);
            }
            "all_replies_allow" => {
                let target = transform.position(square(value));
                if legal == 0 {
                    state.pass();
                    assert_ne!(other_legal & target.bit_mask(), 0);
                    replies_checked += 1;
                }
                for reply in positions(legal) {
                    let (child, _) = state.place(reply);
                    assert_ne!(
                        legal_moves(&child.board, child.side) & target.bit_mask(),
                        0,
                        "reply {reply:?}"
                    );
                    replies_checked += 1;
                }
            }
            unknown => panic!("unknown check field {unknown}"),
        }
    }
    replies_checked
}

#[test]
fn tactics_fixtures_replay_with_symmetry_and_color_exchange() {
    let data = catalog();
    assert_eq!(data["schema"], 1);
    let cases = data["positions"].as_array().unwrap();
    assert!(cases.len() >= 29, "tactics catalog lost positions");
    let mut ids = HashSet::new();
    let mut total_branches = 0;
    let mut total_replies = 0;
    for fixture in cases {
        let id = fixture["id"].as_str().unwrap();
        assert!(ids.insert(id), "duplicate fixture {id}");
        println!("Checking {id}");
        assert!(!fixture["source"].as_str().unwrap().is_empty());
        assert!(!fixture["reason"].as_str().unwrap().is_empty());
        let mut reply_count = 0;
        let branches = fixture["branches"].as_array();
        let branches_count = branches.map_or(0, Vec::len);
        for turns in 0..4 {
            for reflect in [false, true] {
                for swap in [false, true] {
                    let transform = Transform {
                        turns,
                        reflect,
                        swap,
                    };
                    let board = expected_board(&fixture["board"], transform);
                    let side = transform.color(color(fixture["to_move"].as_str().unwrap()));
                    let (state, last) = if fixture.get("transcript").is_some() {
                        let initial = State {
                            board: transform.board(Board::new()),
                            side: transform.color(Color::Black),
                        };
                        replay(initial, &fixture["transcript"], transform)
                    } else {
                        (State { board, side }, None)
                    };
                    assert_eq!(state.board, board, "{id}");
                    assert_eq!(state.side, side, "{id}");
                    if let Some(expect) = fixture.get("expect") {
                        reply_count += check(state, last, expect, transform, None);
                    }
                    if let Some(branches) = branches {
                        for branch in branches {
                            assert!(!branch["reason"].as_str().unwrap().is_empty());
                            let moves = branch["moves"].as_array().unwrap();
                            assert!(moves.iter().filter(|value| *value != "pass").count() <= 4);
                            let expect = branch.get("expect").expect("branch must specify checks");
                            let mut placements = Vec::new();
                            let (child, last) = replay_steps(state, &branch["moves"], transform)
                                .inspect(|&(_, placed)| placements.extend(placed))
                                .last()
                                .unwrap_or((state, None));
                            reply_count += check(
                                child,
                                last,
                                expect,
                                transform,
                                Some(Line {
                                    root: state,
                                    placements: &placements,
                                }),
                            );
                        }
                    }
                }
            }
        }
        println!(
            "{id}: 16 transforms, {branches_count} branches, {reply_count} enumerated replies"
        );
        total_branches += branches_count;
        total_replies += reply_count;
    }
    assert!(total_branches >= 73, "tactics catalog lost branches");
    assert!(
        total_replies >= 42 * 16,
        "tactics catalog lost reply coverage"
    );
    println!(
        "Verified {} positions and {total_branches} branches across 16 transforms, \
         with {} original replies ({total_replies} transformed replies).",
        cases.len(),
        total_replies / 16
    );
}

const BOARD_TERMS: [&str; 10] = [
    "frontier",
    "potential_mobility",
    "corner_access",
    "wing",
    "mountain",
    "block",
    "bomb",
    "edge_reserve",
    "odd_region_access",
    "even_region_access",
];
const MOVE_TERMS: [&str; 8] = [
    "openness",
    "x_corner_reply",
    "c_corner_reply",
    "xc_underplay",
    "xc_opponent_double",
    "xc_delayed_corner",
    "reserve_preserved",
    "region_last_move",
];

fn evaluator_with_weights(weights: &[(&str, i32)]) -> StrategicEvaluator {
    let mut row = serde_json::json!({
        "corner_control": 0,
        "stability": 0,
        "mobility": 0,
        "edge_control": 0,
        "parity": 0,
        "piece_count": 0,
    });
    for name in BOARD_TERMS.into_iter().chain(MOVE_TERMS) {
        row[name] = 0.into();
    }
    for &(name, value) in weights {
        assert!(row.get(name).is_some(), "unknown fixture term {name}");
        row[name] = value.into();
    }
    let rows: Vec<_> = (1..=12)
        .map(|phase| {
            let mut row = row.clone();
            row["phase"] = phase.into();
            row
        })
        .collect();
    let document = serde_json::json!({ "version": 2, "rows": rows });
    StrategicEvaluator::with_profile(StrategicProfile::from_json(&document.to_string()).unwrap())
}

fn catalog() -> Value {
    serde_json::from_str(include_str!(
        "../../../docs/references/reversi-ai-tactics-fixtures.json"
    ))
    .unwrap()
}

fn fixture_by_id<'a>(catalog: &'a Value, id: &str) -> &'a Value {
    catalog["positions"]
        .as_array()
        .unwrap()
        .iter()
        .find(|fixture| fixture["id"] == id)
        .unwrap_or_else(|| panic!("missing tactics fixture {id}"))
}

fn transforms() -> impl Iterator<Item = Transform> {
    (0..4).flat_map(|turns| {
        [false, true].into_iter().flat_map(move |reflect| {
            [false, true].into_iter().map(move |swap| Transform {
                turns,
                reflect,
                swap,
            })
        })
    })
}

fn fixture_state(fixture: &Value, transform: Transform) -> State {
    State {
        board: expected_board(&fixture["board"], transform),
        side: transform.color(color(fixture["to_move"].as_str().unwrap())),
    }
}

#[test]
fn isolated_board_terms_use_the_catalog_positions() {
    let data = catalog();
    for (name, id, expected) in [
        ("frontier", "m", 2),
        ("potential_mobility", "initial-potential", 0),
        ("potential_mobility", "shared-potential", 8),
        ("corner_access", "bomb-counterexample", -2),
        ("wing", "wing", -1),
        ("wing", "wing-counterexample", -1),
        ("mountain", "mountain", -1),
        ("mountain", "mountain-counterexample", -1),
        ("block", "block-a", -1),
        ("block", "block-b", -1),
        ("bomb", "bomb", -1),
        ("bomb", "bomb-counterexample", 1),
        ("edge_reserve", "reserve-middle-edge", 6),
        ("odd_region_access", "endgame-parity-counterexample", -1),
        ("even_region_access", "wing", 1),
        ("even_region_access", "endgame-diagnostics-55", 0),
    ] {
        let evaluator = evaluator_with_weights(&[(name, -7)]);
        let fixture = fixture_by_id(&data, id);
        for transform in transforms() {
            let State { board, side } = fixture_state(fixture, transform);
            for (color, expected) in [(side, expected), (side.opponent(), -expected)] {
                let details = evaluator.strategic_board_features(&board, color).unwrap();
                let term = details.terms.iter().find(|term| term.name == name).unwrap();
                assert_eq!(
                    (term.value, term.coefficient, term.contribution),
                    (expected, -7, -7 * expected),
                    "{id}: {name}"
                );
                assert!(details
                    .terms
                    .iter()
                    .filter(|term| term.name != name)
                    .all(|term| term.coefficient == 0 && term.contribution == 0));
                assert_eq!(details.total, -7 * expected, "{id}: {name}");
                assert_eq!(evaluator.evaluate(&board, color).score, details.total);
                if name == "potential_mobility" {
                    let obs = details.observations;
                    let opponent = color.opponent();
                    assert_eq!(obs.own_potential, potential(board, color).count_ones());
                    assert_eq!(
                        obs.opponent_potential,
                        potential(board, opponent).count_ones()
                    );
                    assert_eq!(
                        obs.own_potential_already_legal,
                        legal_moves(&board, color).count_ones()
                    );
                    assert_eq!(
                        obs.opponent_potential_already_legal,
                        legal_moves(&board, opponent).count_ones()
                    );
                }
            }
        }
    }
}

#[test]
fn isolated_candidate_terms_follow_legal_replies() {
    let data = catalog();
    for (name, id, candidate, expected) in [
        ("openness", "m", "e3", 0),
        ("openness", "m", "c2", -6),
        ("openness", "openness-pass", "a7", -3),
        ("x_corner_reply", "x-immediate", "b2", -1),
        ("x_corner_reply", "x-no-corner", "b2", 0),
        ("x_corner_reply", "bomb-counterexample", "b7", -1),
        ("c_corner_reply", "c-immediate", "b1", -1),
        ("c_corner_reply", "c-no-corner", "g1", 0),
        ("c_corner_reply", "c-delayed", "h2", 0),
        ("xc_underplay", "wing", "b7", 1),
        ("xc_underplay", "wing-counterexample", "b7", 0),
        ("xc_underplay", "block-a", "b7", 1),
        ("xc_underplay", "block-b", "b7", 0),
        ("xc_underplay", "bomb", "b7", 1),
        ("xc_underplay", "bomb-counterexample", "b7", 0),
        ("xc_opponent_double", "block-a", "b7", 0),
        ("xc_opponent_double", "block-b", "b7", -1),
        ("xc_opponent_double", "bomb-counterexample", "b7", -1),
        ("xc_delayed_corner", "x-no-corner", "b2", -1),
        ("xc_delayed_corner", "c-no-corner", "g1", 0),
        ("xc_delayed_corner", "c-delayed", "h2", -1),
        ("reserve_preserved", "reserve-middle-edge", "h4", 5),
        ("reserve_preserved", "reserve-middle-edge", "h5", 4),
        ("reserve_preserved", "endgame-diagnostics-56", "h8", 3),
        ("reserve_preserved", "endgame-diagnostics-58", "f8", 0),
        ("region_last_move", "endgame-diagnostics-56", "h8", 1),
        ("region_last_move", "endgame-diagnostics-56", "d8", 0),
        ("region_last_move", "endgame-region-split", "b1", 0),
    ] {
        let evaluator = evaluator_with_weights(&[(name, -7)]);
        let fixture = fixture_by_id(&data, id);
        let candidate = square(&Value::from(candidate));
        for transform in transforms() {
            let State { board, side } = fixture_state(fixture, transform);
            let details = evaluator
                .strategic_move_features(&board, side, transform.position(candidate))
                .unwrap();
            let term = details.terms.iter().find(|term| term.name == name).unwrap();
            assert_eq!(
                (term.value, term.coefficient, term.contribution),
                (expected, -7, -7 * expected),
                "{id}: {name} at {candidate:?}"
            );
            assert!(details
                .terms
                .iter()
                .filter(|term| term.name != name)
                .all(|term| term.coefficient == 0 && term.contribution == 0));
            assert_eq!(details.total, -7 * expected, "{id}: {name}");
        }
    }
}

#[test]
fn tactical_endgames_keep_exact_terminal_and_pass_results() {
    let data = catalog();
    let weights: Vec<_> = BOARD_TERMS
        .into_iter()
        .chain(MOVE_TERMS)
        .map(|term| (term, 10_000))
        .collect();
    let evaluator = evaluator_with_weights(&weights);
    let exact_config = DecisionMoveConfig::new(1, 1, 6).unwrap();
    let heuristic_config = AiConfig::new(1, 1, 1).with_exact_solver_empty_squares(0);
    let exact_search_config = heuristic_config.with_exact_solver_empty_squares(6);
    let budget = SearchBudget::unbounded();
    let mut search = SearchEngine::new();
    for transform in transforms() {
        for id in [
            "endgame-diagnostics-56",
            "endgame-parity-counterexample",
            "endgame-parity-reply",
            "endgame-rose-reverse-parity",
        ] {
            let fixture = fixture_by_id(&data, id);
            let State { board, side } = fixture_state(fixture, transform);
            let exact = &fixture["expect"]["exact"];
            let result = search
                .analyze_with_budget(&board, side, &evaluator, &exact_config, &budget)
                .unwrap();
            assert!(result.exact, "{id}");
            let selected =
                search.search_with_budget(&board, side, &evaluator, &exact_search_config, &budget);
            assert!(selected.exact, "{id}");
            let SearchOutcome::Move(best) = selected.outcome else {
                panic!("expected an exact move for {id}");
            };
            assert_ne!(transform.squares(&exact["best"]) & best.bit_mask(), 0);
            let scores = exact["scores"].as_object().unwrap();
            assert_eq!(
                selected.score.map(i64::from),
                scores.values().filter_map(Value::as_i64).max(),
                "{id}"
            );
            assert_eq!(result.scores.len(), scores.len(), "{id}");
            for (coord, expected) in scores {
                let pos = transform.position(square(&Value::from(coord.as_str())));
                let actual = result
                    .scores
                    .iter()
                    .find(|score| score.position == pos)
                    .unwrap();
                assert!(actual.exact, "{id}: {coord}");
                assert_eq!(actual.adjustment, 0, "{id}: {coord}");
                assert_eq!(
                    i64::from(actual.value),
                    expected.as_i64().unwrap(),
                    "{id}: {coord}"
                );
            }
        }

        let pass_fixture = fixture_by_id(&data, "openness-pass");
        let start = fixture_state(pass_fixture, transform);
        let (forced_pass, _) = replay(start, &pass_fixture["branches"][0]["moves"], transform);
        let pass = search.search_with_budget(
            &forced_pass.board,
            forced_pass.side,
            &evaluator,
            &heuristic_config,
            &budget,
        );
        assert_eq!(pass.outcome, SearchOutcome::Pass);
        assert_eq!(pass.score, None);
        let before = evaluator
            .strategic_board_features(&forced_pass.board, forced_pass.side)
            .unwrap();
        let passed = forced_pass.pass();
        let after = evaluator
            .strategic_board_features(&passed.board, passed.side)
            .unwrap();
        assert_eq!(before.phase, after.phase);

        let terminal_fixture = fixture_by_id(&data, "terminal-with-empties");
        let start = fixture_state(terminal_fixture, transform);
        let (terminal, placement) =
            replay(start, &terminal_fixture["branches"][0]["moves"], transform);
        let move_config = DecisionMoveConfig::new(1, 1, 0).unwrap();
        let result = search
            .analyze_with_budget(&start.board, start.side, &evaluator, &move_config, &budget)
            .unwrap();
        let candidate = result
            .scores
            .iter()
            .find(|score| score.position == placement.unwrap().pos)
            .unwrap();
        assert_eq!(candidate.value, -full_width_score(terminal));
        assert_eq!(candidate.adjustment, 0);
        let game_over = search.search_with_budget(
            &terminal.board,
            terminal.side,
            &evaluator,
            &heuristic_config,
            &budget,
        );
        assert_eq!(game_over.outcome, SearchOutcome::GameOver);
        assert_eq!(game_over.score, Some(full_width_score(terminal)));
    }
}
