use reversi_engine::board::Board;
use reversi_engine::moves;
use reversi_engine::types::{Color, Position};

use crate::explain::flipped_openness;

pub const BOARD_COUNT: usize = 10;
pub const BOARD_FEATURE_NAMES: [&str; BOARD_COUNT] = [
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
pub const MOVE_COUNT: usize = 8;
pub const MOVE_FEATURE_NAMES: [&str; MOVE_COUNT] = [
    "openness",
    "x_corner_reply",
    "c_corner_reply",
    "xc_underplay",
    "xc_opponent_double",
    "xc_delayed_corner",
    "reserve_preserved",
    "region_last_move",
];

const NOT_A_FILE: u64 = 0xfefe_fefe_fefe_fefe;
const NOT_H_FILE: u64 = 0x7f7f_7f7f_7f7f_7f7f;
const CORNERS: u64 = 0x8100_0000_0000_0081;
const EDGES: u64 = 0xff81_8181_8181_81ff;
const EDGE_POSITIONS: [[u8; 8]; 4] = [
    [0, 1, 2, 3, 4, 5, 6, 7],
    [7, 15, 23, 31, 39, 47, 55, 63],
    [63, 62, 61, 60, 59, 58, 57, 56],
    [56, 48, 40, 32, 24, 16, 8, 0],
];

fn positions(mut mask: u64) -> impl Iterator<Item = Position> {
    std::iter::from_fn(move || {
        if mask == 0 {
            return None;
        }
        let position = Position::from_bit_index(mask.trailing_zeros() as u8);
        mask &= mask - 1;
        Some(position)
    })
}

fn orthogonal(bits: u64) -> u64 {
    (bits << 8) | (bits >> 8) | ((bits & NOT_H_FILE) << 1) | ((bits & NOT_A_FILE) >> 1)
}

fn surrounding(bits: u64) -> u64 {
    let horizontal = ((bits & NOT_H_FILE) << 1) | ((bits & NOT_A_FILE) >> 1);
    let row = bits | horizontal;
    horizontal | (row << 8) | (row >> 8)
}

fn count_difference(own: u64, opponent: u64) -> i32 {
    own.count_ones() as i32 - opponent.count_ones() as i32
}

fn potential(board: &Board, color: Color) -> u64 {
    surrounding(board.pieces(color.opponent())) & board.empty_cells()
}

#[derive(Clone, Copy)]
enum EdgeShape {
    Wing,
    Mountain,
    Block,
    Bomb,
}

fn edge_shape(board: &Board, edge: [u8; 8]) -> Option<(EdgeShape, Color)> {
    use EdgeShape::*;
    let [None, c1, Some(a1), Some(b1), Some(b2), Some(a2), c2, None] =
        edge.map(|square| board.get(Position::from_bit_index(square)))
    else {
        return None;
    };
    if a1 != a2 {
        return None;
    }
    let shape = match (c1, c2) {
        (None, None) if b1 == b2 && b1 != a1 => Bomb,
        _ if b1 != a1 || b2 != a1 => return None,
        (None, None) => Block,
        (Some(left), Some(right)) if left == a1 && right == a1 => Mountain,
        (None, Some(end)) | (Some(end), None) if end == a1 => Wing,
        _ => return None,
    };
    Some((shape, a1))
}

#[derive(Clone, Copy, Default)]
struct RegionAccess {
    difference: i32,
    shared: u32,
    neither: u32,
}

fn regions(empty: u64, own_legal: u64, opponent_legal: u64) -> [RegionAccess; 2] {
    let mut unseen = empty;
    let mut access = [RegionAccess::default(); 2];
    while unseen != 0 {
        let mut region = unseen.isolate_lowest_one();
        loop {
            let next = region | (orthogonal(region) & unseen);
            if next == region {
                break;
            }
            region = next;
        }
        unseen &= !region;
        let entry = &mut access[(region.count_ones() % 2) as usize];
        match (own_legal & region != 0, opponent_legal & region != 0) {
            (true, false) => entry.difference += 1,
            (false, true) => entry.difference -= 1,
            (true, true) => entry.shared += 1,
            (false, false) => entry.neither += 1,
        }
    }
    access
}

#[derive(Debug, serde::Serialize)]
pub struct BoardFeatureObservations {
    pub own_potential: u32,
    pub opponent_potential: u32,
    pub own_potential_already_legal: u32,
    pub opponent_potential_already_legal: u32,
    pub odd_regions_shared: u32,
    pub odd_regions_neither: u32,
    pub even_regions_shared: u32,
    pub even_regions_neither: u32,
}

pub(super) fn observe_board_features(board: &Board, color: Color) -> BoardFeatureObservations {
    let opponent = color.opponent();
    let own_legal = moves::legal_moves(board, color);
    let opponent_legal = moves::legal_moves(board, opponent);
    let own_potential = potential(board, color);
    let opponent_potential = potential(board, opponent);
    let [even, odd] = regions(board.empty_cells(), own_legal, opponent_legal);
    BoardFeatureObservations {
        own_potential: own_potential.count_ones(),
        opponent_potential: opponent_potential.count_ones(),
        own_potential_already_legal: (own_potential & own_legal).count_ones(),
        opponent_potential_already_legal: (opponent_potential & opponent_legal).count_ones(),
        odd_regions_shared: odd.shared,
        odd_regions_neither: odd.neither,
        even_regions_shared: even.shared,
        even_regions_neither: even.neither,
    }
}

pub(super) fn board_features(
    board: &Board,
    color: Color,
    active: &[i32; BOARD_COUNT],
    diagnostics: bool,
) -> [i32; BOARD_COUNT] {
    let [frontier, potential_mobility, corner_access, wing, mountain, block, bomb, edge_reserve, odd_region, even_region] =
        active.map(|weight| diagnostics || weight != 0);
    let opponent = color.opponent();
    let empty = board.empty_cells();

    let frontier = if frontier {
        let near_empty = surrounding(empty);
        count_difference(
            board.pieces(opponent) & near_empty,
            board.pieces(color) & near_empty,
        )
    } else {
        0
    };
    let mut wing_value = 0;
    let mut mountain_value = 0;
    let mut block_value = 0;
    let mut bomb_value = 0;
    if wing || mountain || block || bomb {
        for edge in EDGE_POSITIONS {
            if let Some((shape, owner)) = edge_shape(board, edge) {
                let sign = if owner == color { 1 } else { -1 };
                match shape {
                    EdgeShape::Wing => wing_value += sign,
                    EdgeShape::Mountain => mountain_value += sign,
                    EdgeShape::Block => block_value += sign,
                    EdgeShape::Bomb => bomb_value += sign,
                }
            }
        }
    }

    let (own_legal, opponent_legal) =
        if potential_mobility || corner_access || edge_reserve || odd_region || even_region {
            (
                moves::legal_moves(board, color),
                moves::legal_moves(board, opponent),
            )
        } else {
            (0, 0)
        };
    let potential_value = if potential_mobility {
        count_difference(
            potential(board, color) & !own_legal,
            potential(board, opponent) & !opponent_legal,
        )
    } else {
        0
    };
    let [even, odd] = if odd_region || even_region {
        regions(empty, own_legal, opponent_legal)
    } else {
        [RegionAccess::default(); 2]
    };

    [
        frontier,
        potential_value,
        count_difference(own_legal & CORNERS, opponent_legal & CORNERS),
        wing_value,
        mountain_value,
        block_value,
        bomb_value,
        count_difference(
            own_legal & !opponent_legal & EDGES,
            opponent_legal & !own_legal & EDGES,
        ),
        odd.difference,
        even.difference,
    ]
}

#[derive(Clone, Copy)]
enum NearCorner {
    X,
    C,
}

fn near_corner(board: &Board, candidate: Position) -> Option<(Position, NearCorner)> {
    for corner in positions(CORNERS & board.empty_cells()) {
        let kind = match (
            corner.row.abs_diff(candidate.row),
            corner.col.abs_diff(candidate.col),
        ) {
            (1, 1) => NearCorner::X,
            (0, 1) | (1, 0) => NearCorner::C,
            _ => continue,
        };
        return Some((corner, kind));
    }
    None
}

fn underplays(board: &Board, corner_child: &Board, mover: Color, corner: Position) -> i32 {
    let mut count = 0;
    for mut edge in EDGE_POSITIONS {
        if edge[7] == corner.bit_index() {
            edge.reverse();
        }
        if edge[0] != corner.bit_index() || edge_shape(board, edge).is_none() {
            continue;
        }
        let c = Position::from_bit_index(edge[1]);
        // A legal C placement puts a mover's disc on the shaped edge.
        count += i32::from(moves::is_legal_move(corner_child, mover, c));
    }
    count
}

/// A zero mask is a forced pass if the next side has the target move.
fn all_continuations_allow(board: &Board, mover: Color, target: Position) -> bool {
    let side = mover.opponent();
    let legal = moves::legal_moves(board, mover);
    if legal == 0 {
        return moves::is_legal_move(board, side, target);
    }
    positions(legal).all(|reply| {
        let after = moves::make_move(board, mover, reply);
        moves::is_legal_move(&after, side, target)
    })
}

fn opponent_doubles(child: &Board, mover: Color, replies: u64, corner: Position) -> i32 {
    let adjacent = orthogonal(corner.bit_mask());
    let mut count = 0;
    for c in positions(adjacent) {
        for (first, target) in [(corner, c), (c, corner)] {
            if replies & first.bit_mask() != 0 {
                let reply = moves::make_move(child, mover.opponent(), first);
                count += i32::from(all_continuations_allow(&reply, mover, target));
            }
        }
    }
    count
}

fn has_delayed_corner(child: &Board, mover: Color, replies: u64, corner: Position) -> bool {
    let opponent = mover.opponent();
    positions(replies & !CORNERS).any(|reply| {
        let after = moves::make_move(child, opponent, reply);
        let legal = moves::legal_moves(&after, mover);
        if legal == 0 {
            moves::is_legal_move(&after, opponent, corner)
        } else {
            positions(legal).any(|continuation| {
                let next = moves::make_move(&after, mover, continuation);
                moves::is_legal_move(&next, opponent, corner)
            })
        }
    })
}

fn preserved_reserves(
    board: &Board,
    child: &Board,
    mover: Color,
    old_opponent_legal: u64,
    opponent_replies: u64,
) -> i32 {
    let mut reserves = moves::legal_moves(board, mover) & !old_opponent_legal;
    reserves &= moves::legal_moves(child, mover) & !opponent_replies;
    for reply in positions(opponent_replies) {
        if reserves == 0 {
            break;
        }
        let after = moves::make_move(child, mover.opponent(), reply);
        reserves &=
            moves::legal_moves(&after, mover) & !moves::legal_moves(&after, mover.opponent());
    }
    reserves.count_ones() as i32
}

pub(super) fn move_features(
    board: &Board,
    mover: Color,
    candidate: Position,
    active: &[i32; MOVE_COUNT],
    diagnostics: bool,
) -> Option<[i32; MOVE_COUNT]> {
    if candidate.row >= 8 || candidate.col >= 8 || board.occupied() & candidate.bit_mask() != 0 {
        return None;
    }
    let flips = moves::flipped_pieces(board, mover, candidate);
    if flips == 0 {
        return None;
    }

    let [openness, x_corner, c_corner, underplay, double, delayed, reserve, last] =
        active.map(|weight| diagnostics || weight != 0);
    let child = moves::make_move_with_flips(board, mover, candidate, flips);
    let openness = if openness {
        -(flipped_openness(child.empty_cells(), flips) as i32)
    } else {
        0
    };
    let last = i32::from(last && orthogonal(candidate.bit_mask()) & board.empty_cells() == 0);

    let near = if x_corner || c_corner || underplay || double || delayed {
        near_corner(board, candidate)
    } else {
        None
    };
    if near.is_none() && !reserve {
        return Some([openness, 0, 0, 0, 0, 0, 0, last]);
    }
    let replies = moves::legal_moves(&child, mover.opponent());
    let before = if x_corner || c_corner || reserve {
        moves::legal_moves(board, mover.opponent())
    } else {
        0
    };
    let mut x_reply = 0;
    let mut c_reply = 0;
    let mut underplay_value = 0;
    let mut double_value = 0;
    let mut delayed_value = 0;
    if let Some((corner, kind)) = near {
        let immediate = replies & corner.bit_mask() != 0;
        if immediate && before & corner.bit_mask() == 0 {
            match kind {
                NearCorner::X if x_corner => x_reply = -1,
                NearCorner::C if c_corner => c_reply = -1,
                _ => {}
            }
        }
        if underplay && immediate {
            let reply = moves::make_move(&child, mover.opponent(), corner);
            underplay_value = underplays(board, &reply, mover, corner);
        }
        if double {
            double_value = -opponent_doubles(&child, mover, replies, corner);
        }
        if delayed && !immediate && has_delayed_corner(&child, mover, replies, corner) {
            delayed_value = -1;
        }
    }
    let reserve_value = if reserve {
        preserved_reserves(board, &child, mover, before, replies)
    } else {
        0
    };
    Some([
        openness,
        x_reply,
        c_reply,
        underplay_value,
        double_value,
        delayed_value,
        reserve_value,
        last,
    ])
}
