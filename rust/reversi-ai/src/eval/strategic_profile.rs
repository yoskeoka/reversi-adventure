//! Versioned Strategic weights by move or five-move phase.

use std::path::Path;

use serde::{Deserialize, Deserializer};
use serde_json::value::RawValue;

use super::stable_context_fingerprint;
use super::strategic_features::{BOARD_COUNT, MOVE_COUNT};

const VERSION: u32 = 1;
const PHASE_VERSION: u32 = 2;
const PHASES: usize = 12;
const MOVES_PER_PHASE: usize = 5;
const MOVES: usize = 60;
const MAX_ABS_WEIGHT: i32 = 10_000;
const CONTEXT_TAG: u64 = 0x5354_5241_5445_4749; // "STRATEGI"

#[derive(Debug, Clone, Copy, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct StrategicWeights {
    #[serde(rename = "move")]
    move_number: u32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    pub(super) corner_control: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    pub(super) stability: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    pub(super) mobility: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    pub(super) edge_control: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    pub(super) parity: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    pub(super) piece_count: i32,
}

impl StrategicWeights {
    pub(super) const BASELINE: Self = Self {
        move_number: 0,
        corner_control: 100,
        stability: 20,
        mobility: 10,
        edge_control: 5,
        parity: 15,
        piece_count: 1,
    };

    pub(super) fn coefficients(self) -> [i32; 6] {
        [
            self.corner_control,
            self.stability,
            self.mobility,
            self.edge_control,
            self.parity,
            self.piece_count,
        ]
    }
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct ProfileDocument<'a> {
    version: u32,
    #[serde(borrow)]
    rows: Vec<&'a RawValue>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct PhaseRow {
    phase: u32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    corner_control: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    stability: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    mobility: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    edge_control: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    parity: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    piece_count: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    frontier: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    potential_mobility: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    corner_access: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    wing: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    mountain: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    block: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    bomb: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    edge_reserve: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    odd_region_access: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    even_region_access: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    openness: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    x_corner_reply: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    c_corner_reply: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    xc_underplay: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    xc_opponent_double: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    xc_delayed_corner: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    reserve_preserved: i32,
    #[serde(deserialize_with = "deserialize_coefficient")]
    region_last_move: i32,
}

#[derive(Debug, Clone, Copy)]
pub(super) struct PhaseWeights {
    legacy: StrategicWeights,
    pub board: [i32; BOARD_COUNT],
    pub candidate: [i32; MOVE_COUNT],
}

impl PhaseWeights {
    fn coefficients(&self) -> impl Iterator<Item = i32> + '_ {
        self.legacy
            .coefficients()
            .into_iter()
            .chain(self.board)
            .chain(self.candidate)
    }
}

impl From<PhaseRow> for PhaseWeights {
    fn from(row: PhaseRow) -> Self {
        Self {
            legacy: StrategicWeights {
                move_number: 0,
                corner_control: row.corner_control,
                stability: row.stability,
                mobility: row.mobility,
                edge_control: row.edge_control,
                parity: row.parity,
                piece_count: row.piece_count,
            },
            board: [
                row.frontier,
                row.potential_mobility,
                row.corner_access,
                row.wing,
                row.mountain,
                row.block,
                row.bomb,
                row.edge_reserve,
                row.odd_region_access,
                row.even_region_access,
            ],
            candidate: [
                row.openness,
                row.x_corner_reply,
                row.c_corner_reply,
                row.xc_underplay,
                row.xc_opponent_double,
                row.xc_delayed_corner,
                row.reserve_preserved,
                row.region_last_move,
            ],
        }
    }
}

enum ProfileRows {
    Moves(Box<[StrategicWeights; MOVES]>),
    Phases(Box<[PhaseWeights; PHASES]>),
}

/// A validated Strategic weight table indexed by the evaluated board's occupancy.
pub struct StrategicProfile {
    rows: ProfileRows,
    fingerprint: u64,
}

impl StrategicProfile {
    pub(super) fn default_profile() -> Self {
        Self::from_json(include_str!(
            "../../../../models/strategic/default-0074-v2.json"
        ))
        .expect("bundled default Strategic profile must be valid")
    }

    /// Whether this profile has five-move phases and extended features.
    pub fn is_extended(&self) -> bool {
        matches!(self.rows, ProfileRows::Phases(_))
    }

    pub fn from_path(path: impl AsRef<Path>) -> Result<Self, String> {
        let path = path.as_ref();
        let json = std::fs::read_to_string(path)
            .map_err(|error| format!("Strategic profile {}: {error}", path.display()))?;
        Self::from_json(&json)
            .map_err(|error| format!("Strategic profile {}: {error}", path.display()))
    }

    pub fn from_json(json: &str) -> Result<Self, String> {
        // Serde also accepts positional arrays for structs. This format
        // requires named fields, and the typed parse rejects duplicate fields.
        if !json.trim_start().starts_with('{') {
            return Err("Strategic profile must be a JSON object".into());
        }
        let ProfileDocument { version, rows } =
            serde_json::from_str(json).map_err(|error| error.to_string())?;
        if version == PHASE_VERSION {
            return Self::from_phase_rows(rows);
        }
        if version != VERSION {
            return Err(format!("unknown Strategic profile version {version}"));
        }
        if rows.len() != MOVES {
            return Err(format!("Strategic profile requires exactly {MOVES} rows"));
        }

        let mut rows = rows
            .into_iter()
            .enumerate()
            .map(|(index, row)| {
                if !row.get().starts_with('{') {
                    return Err(format!(
                        "Strategic profile row {} must be a JSON object",
                        index + 1
                    ));
                }
                serde_json::from_str::<StrategicWeights>(row.get())
                    .map_err(|error| format!("Strategic profile row {}: {error}", index + 1))
            })
            .collect::<Result<Vec<_>, _>>()?;
        rows.sort_unstable_by_key(|row| row.move_number);
        let rows: [StrategicWeights; MOVES] = rows.try_into().expect("row count was validated");
        for (index, row) in rows.iter().enumerate() {
            let expected_move = index as u32 + 1;
            if row.move_number != expected_move {
                return Err(format!(
                    "Strategic profile requires one row per move from 1 to {MOVES}; expected {expected_move}, found {}",
                    row.move_number
                ));
            }
            if row
                .coefficients()
                .iter()
                .any(|weight| !(-MAX_ABS_WEIGHT..=MAX_ABS_WEIGHT).contains(weight))
            {
                return Err(format!(
                    "Strategic profile move {expected_move} has a coefficient outside -{MAX_ABS_WEIGHT}..={MAX_ABS_WEIGHT}"
                ));
            }
        }

        let fingerprint = if rows
            .iter()
            .all(|row| row.coefficients() == StrategicWeights::BASELINE.coefficients())
        {
            Self::baseline_fingerprint()
        } else {
            let mut parts = Vec::with_capacity(3 + 6 * MOVES);
            parts.extend([CONTEXT_TAG, 2, u64::from(version)]);
            parts.extend(
                rows.iter()
                    .flat_map(|row| row.coefficients().map(as_context_part)),
            );
            stable_context_fingerprint(&parts)
        };
        Ok(Self {
            rows: ProfileRows::Moves(Box::new(rows)),
            fingerprint,
        })
    }

    fn from_phase_rows(rows: Vec<&RawValue>) -> Result<Self, String> {
        if rows.len() != PHASES {
            return Err(format!(
                "Strategic profile requires exactly {PHASES} phases"
            ));
        }
        let mut rows = rows
            .into_iter()
            .enumerate()
            .map(|(index, row)| {
                if !row.get().starts_with('{') {
                    return Err(format!(
                        "Strategic profile phase row {} must be a JSON object",
                        index + 1
                    ));
                }
                serde_json::from_str::<PhaseRow>(row.get())
                    .map_err(|error| format!("Strategic profile phase row {}: {error}", index + 1))
            })
            .collect::<Result<Vec<_>, _>>()?;
        rows.sort_unstable_by_key(|row| row.phase);
        let mut phases = Vec::with_capacity(PHASES);
        for (index, row) in rows.into_iter().enumerate() {
            let expected = index as u32 + 1;
            if row.phase != expected {
                return Err(format!(
                    "Strategic profile requires one row per phase from 1 to {PHASES}; expected {expected}, found {}",
                    row.phase
                ));
            }
            let weights = PhaseWeights::from(row);
            if weights
                .coefficients()
                .any(|weight| !(-MAX_ABS_WEIGHT..=MAX_ABS_WEIGHT).contains(&weight))
            {
                return Err(format!(
                    "Strategic profile phase {expected} has a coefficient outside -{MAX_ABS_WEIGHT}..={MAX_ABS_WEIGHT}"
                ));
            }
            phases.push(weights);
        }
        let phases: [PhaseWeights; PHASES] = phases.try_into().expect("phase count was validated");
        let fingerprint = if phases.iter().all(|weights| {
            weights.legacy.coefficients() == StrategicWeights::BASELINE.coefficients()
                && weights
                    .board
                    .iter()
                    .chain(&weights.candidate)
                    .all(|&weight| weight == 0)
        }) {
            Self::baseline_fingerprint()
        } else {
            let mut parts = vec![CONTEXT_TAG, 2, u64::from(PHASE_VERSION)];
            parts.extend(
                phases
                    .iter()
                    .flat_map(PhaseWeights::coefficients)
                    .map(as_context_part),
            );
            stable_context_fingerprint(&parts)
        };
        Ok(Self {
            rows: ProfileRows::Phases(Box::new(phases)),
            fingerprint,
        })
    }

    pub(super) fn phase_weights(&self, occupied: u32) -> Option<&PhaseWeights> {
        match &self.rows {
            ProfileRows::Moves(_) => None,
            ProfileRows::Phases(rows) => Some(&rows[phase_index(occupied)]),
        }
    }

    pub(super) fn weights(&self, occupied: u32) -> StrategicWeights {
        match &self.rows {
            ProfileRows::Moves(rows) => rows[move_index(occupied)],
            ProfileRows::Phases(rows) => rows[phase_index(occupied)].legacy,
        }
    }

    pub(super) fn baseline_fingerprint() -> u64 {
        let [corner, stability, mobility, edge, parity, piece_count] = StrategicWeights::BASELINE
            .coefficients()
            .map(as_context_part);
        stable_context_fingerprint(&[
            CONTEXT_TAG,
            1,
            corner,
            stability,
            mobility,
            edge,
            parity,
            piece_count,
        ])
    }

    pub(super) fn fingerprint(&self) -> u64 {
        self.fingerprint
    }
}

fn move_index(occupied: u32) -> usize {
    occupied.saturating_sub(3).clamp(1, MOVES as u32) as usize - 1
}

pub(super) fn phase_index(occupied: u32) -> usize {
    move_index(occupied) / MOVES_PER_PHASE
}

fn as_context_part(weight: i32) -> u64 {
    i64::from(weight) as u64
}

fn deserialize_coefficient<'de, D: Deserializer<'de>>(deserializer: D) -> Result<i32, D::Error> {
    // Parse the JSON integer spelling directly so -0 is accepted, while
    // fractional and exponential spellings continue to be rejected.
    let value = <&RawValue>::deserialize(deserializer)?;
    value
        .get()
        .parse()
        .map_err(|_| serde::de::Error::custom("expected an integer coefficient"))
}

#[cfg(test)]
pub(super) mod tests {
    use super::*;
    use serde_json::Value;

    pub(in crate::eval) const BASELINE_JSON: &str =
        include_str!("../../../../models/strategic/baseline-v1.json");

    pub(in crate::eval) const PHASE_BASELINE_JSON: &str =
        include_str!("../../../../models/strategic/baseline-v2.json");

    pub(in crate::eval) const DEFAULT_PHASE_JSON: &str =
        include_str!("../../../../models/strategic/default-0074-v2.json");

    pub(in crate::eval) const PREVIOUS_DEFAULT_PHASE_JSON: &str =
        include_str!("../../../../models/strategic/default-v2.json");

    pub(in crate::eval) fn baseline_document() -> Value {
        serde_json::from_str(BASELINE_JSON).unwrap()
    }

    #[test]
    fn row_order_is_normalized_and_offsets_clamp() {
        let mut document = baseline_document();
        document["rows"][0]["mobility"] = 1_234.into();
        document["rows"][59]["mobility"] = (-1_234).into();
        let sorted = StrategicProfile::from_json(&document.to_string()).unwrap();
        document["rows"].as_array_mut().unwrap().reverse();
        let reversed = StrategicProfile::from_json(&document.to_string()).unwrap();
        assert_eq!(sorted.fingerprint(), reversed.fingerprint());
        for (occupied, mobility) in [(0, 1_234), (4, 1_234), (5, 10), (63, -1_234), (64, -1_234)] {
            assert_eq!(sorted.weights(occupied).mobility, mobility);
            assert_eq!(reversed.weights(occupied).mobility, mobility);
        }
    }

    #[test]
    fn five_move_phases_normalize_and_share_baseline_identity() {
        let baseline = StrategicProfile::from_json(PHASE_BASELINE_JSON).unwrap();
        assert!(baseline.is_extended());
        assert_eq!(
            baseline.fingerprint(),
            StrategicProfile::baseline_fingerprint()
        );
        let mut document: Value = serde_json::from_str(PHASE_BASELINE_JSON).unwrap();
        for (phase, row) in document["rows"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .enumerate()
        {
            row["mobility"] = (phase as i32 - 6).into();
            row["frontier"] = (-10_000).into();
            row["openness"] = 10_000.into();
        }
        let profile = StrategicProfile::from_json(&document.to_string()).unwrap();
        document["rows"].as_array_mut().unwrap().reverse();
        let reversed = StrategicProfile::from_json(&document.to_string()).unwrap();
        assert_ne!(profile.fingerprint(), baseline.fingerprint());
        assert_eq!(profile.fingerprint(), reversed.fingerprint());
        for occupied in 0u32..=64 {
            let phase = (occupied.saturating_sub(4).min(59) / 5) as i32;
            assert_eq!(profile.weights(occupied).mobility, phase - 6);
            assert_eq!(reversed.weights(occupied).mobility, phase - 6);
        }
    }

    #[test]
    fn phase_profile_rejects_invalid_rows_and_coefficients() {
        for (key, invalid) in [
            ("phase", 2.into()),
            ("phase", 0.into()),
            ("phase", 13.into()),
            ("phase", 1.0.into()),
            ("openness", 10_001.into()),
            ("frontier", (-10_001).into()),
            ("frontier", 1.0.into()),
            ("wing", Value::Null),
            ("extra", 0.into()),
        ] {
            let mut document: Value = serde_json::from_str(PHASE_BASELINE_JSON).unwrap();
            document["rows"][0][key] = invalid;
            assert!(
                StrategicProfile::from_json(&document.to_string()).is_err(),
                "{key}"
            );
        }
        let mut document: Value = serde_json::from_str(PHASE_BASELINE_JSON).unwrap();
        document["rows"][0]
            .as_object_mut()
            .unwrap()
            .remove("x_corner_reply");
        assert!(StrategicProfile::from_json(&document.to_string()).is_err());
        document["rows"].as_array_mut().unwrap().remove(0);
        assert!(StrategicProfile::from_json(&document.to_string()).is_err());
        assert!(StrategicProfile::from_json(&PHASE_BASELINE_JSON.replacen(
            r#""wing": 0,"#,
            r#""wing": 0, "wing": 1,"#,
            1
        ))
        .is_err());
    }

    #[test]
    fn integer_negative_zero_normalizes_to_zero() {
        let signed = StrategicProfile::from_json(
            &BASELINE_JSON.replace(r#""mobility": 10"#, r#""mobility": -0"#),
        )
        .unwrap();
        let unsigned = StrategicProfile::from_json(
            &BASELINE_JSON.replace(r#""mobility": 10"#, r#""mobility": 0"#),
        )
        .unwrap();
        assert_eq!(signed.fingerprint(), unsigned.fingerprint());
    }

    #[test]
    fn rejects_incompatible_profile_documents() {
        let mut documents = Vec::new();
        let mut unknown_version = baseline_document();
        unknown_version["version"] = 2.into();
        documents.push(unknown_version);
        let mut missing_row = baseline_document();
        missing_row["rows"].as_array_mut().unwrap().pop();
        documents.push(missing_row);
        let mut duplicate_row = baseline_document();
        duplicate_row["rows"][0]["move"] = 2.into();
        documents.push(duplicate_row);
        let mut excess_row_number = baseline_document();
        excess_row_number["rows"][59]["move"] = 61.into();
        documents.push(excess_row_number);
        let mut missing_feature = baseline_document();
        missing_feature["rows"][0]
            .as_object_mut()
            .unwrap()
            .remove("mobility");
        documents.push(missing_feature);
        let mut unknown_feature = baseline_document();
        unknown_feature["rows"][0]["corner_access"] = 23.into();
        documents.push(unknown_feature);
        let mut unknown_field = baseline_document();
        unknown_field["seed"] = 42.into();
        documents.push(unknown_field);
        for invalid in [
            serde_json::json!(2.0),
            serde_json::json!(1.25),
            serde_json::json!(true),
            serde_json::json!("2"),
            (-10_001).into(),
            10_001.into(),
        ] {
            let mut invalid_weight = baseline_document();
            invalid_weight["rows"][0]["mobility"] = invalid;
            documents.push(invalid_weight);
        }
        let mut positional_row = baseline_document();
        positional_row["rows"][0] = serde_json::json!([1, 100, 20, 10, 5, 15, 1]);
        documents.push(positional_row);
        for document in documents {
            assert!(StrategicProfile::from_json(&document.to_string()).is_err());
        }
        assert!(StrategicProfile::from_json("{").is_err());
        assert!(StrategicProfile::from_json(
            &BASELINE_JSON.replace(r#""move": 1,"#, r#""move": 1, "move": 1,"#)
        )
        .is_err());
    }
}
