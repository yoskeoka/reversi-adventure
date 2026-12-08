//! Versioned, per-move weights for the existing Strategic features.

use std::path::Path;

use serde::{Deserialize, Deserializer};
use serde_json::value::RawValue;

use super::stable_context_fingerprint;

const VERSION: u32 = 1;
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

    fn coefficients(self) -> [i32; 6] {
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

/// A validated Strategic weight table indexed by the evaluated board's occupancy.
pub struct StrategicProfile {
    rows: Box<[StrategicWeights; MOVES]>,
    fingerprint: u64,
}

impl StrategicProfile {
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
            rows: Box::new(rows),
            fingerprint,
        })
    }

    pub(super) fn weights(&self, occupied: u32) -> StrategicWeights {
        let move_number = occupied.saturating_sub(3).clamp(1, MOVES as u32);
        self.rows[move_number as usize - 1]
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
