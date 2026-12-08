use reversi_ai::explain::{observe_candidate, CandidateNext};
use reversi_engine::board::Board;
use reversi_engine::moves::{flipped_pieces, legal_moves, make_move_with_flips};
use reversi_engine::types::{Color, Position};
use serde_json::Value;
use std::collections::HashSet;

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

fn replay(mut state: State, moves: &Value, transform: Transform) -> (State, Option<Placement>) {
    let mut last = None;
    for placement in moves.as_array().unwrap() {
        if placement.as_str().unwrap() == "pass" {
            state = state.pass();
            last = None;
        } else {
            let (child, position) = state.place(transform.position(square(placement)));
            state = child;
            last = Some(position);
        }
    }
    (state, last)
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

fn check(state: State, last: Option<Placement>, expect: &Value, transform: Transform) -> u32 {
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
    let data: Value = serde_json::from_str(include_str!(
        "../../../docs/references/reversi-ai-tactics-fixtures.json"
    ))
    .unwrap();
    assert_eq!(data["schema"], 1);
    let cases = data["positions"].as_array().unwrap();
    assert!(cases.len() >= 18, "tactics catalog lost positions");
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
                        reply_count += check(state, last, expect, transform);
                    }
                    if let Some(branches) = branches {
                        for branch in branches {
                            assert!(!branch["reason"].as_str().unwrap().is_empty());
                            let moves = branch["moves"].as_array().unwrap();
                            assert!(moves.iter().filter(|value| *value != "pass").count() <= 4);
                            let expect = branch.get("expect").expect("branch must specify checks");
                            let (child, last) = replay(state, &branch["moves"], transform);
                            reply_count += check(child, last, expect, transform);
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
    assert!(total_branches >= 46, "tactics catalog lost branches");
    assert!(
        total_replies >= 23 * 16,
        "tactics catalog lost reply coverage"
    );
    println!(
        "Verified {} positions and {total_branches} branches across 16 transforms, \
         with {} original replies ({total_replies} transformed replies).",
        cases.len(),
        total_replies / 16
    );
}
