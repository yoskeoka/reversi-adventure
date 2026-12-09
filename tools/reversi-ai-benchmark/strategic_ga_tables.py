"""Deterministic Strategic genomes and frozen logical match slots."""

from __future__ import annotations

import hashlib
from itertools import combinations
from pathlib import Path
from random import Random

import strategic_league as league

VERSION = "strategic-ga-v1"
OPENING_SEED = 6700
FEATURES = league.FEATURES
MUTATION_DELTAS = dict(zip(FEATURES, (25, 5, 3, 2, 4, 1)))
MUTATION_CELLS = tuple((move, feature) for move in range(9, 61) for feature in FEATURES
                       if feature != "piece_count" or move >= 48)
TUNING_GROUPS = ("evolve", "shortlist", "select")


def preset(name: str) -> dict:
    league.require(name in ("smoke", "measurement"), f"unknown GA preset: {name}")
    smoke = name == "smoke"
    return {
        "seeds": [6701] if smoke else [6701, 6702],
        "population": 6 if smoke else 12,
        "generations": 2 if smoke else 4,
        "evolve_openings": 1 if smoke else 8,
        "shortlist_openings": 2 if smoke else 16,
        "select_openings": 1 if smoke else 16,
        "decision_openings": 2 if smoke else 128,
        "ablation_openings": 1 if smoke else 32,
        "opening_seed": OPENING_SEED,
        "search": league.seats.search_settings(smoke),
    }


def _oriented_opening(base: dict, seed: int) -> dict:
    line_id = base["line_id"]
    value = hashlib.sha256(f"{VERSION}:orientation:{seed}:{line_id}".encode("ascii")).digest()[0]
    return league.opening("xot", base["split"], line_id, base["notation"], 2 * (value % 2))


def select_openings(path: Path, settings: dict) -> dict:
    allocation = league.select_xot(path, {
        "seed": settings["opening_seed"],
        "tuning_count": sum(settings[f"{name}_openings"] for name in TUNING_GROUPS),
        "decision_count": settings["decision_openings"],
    })
    groups = {"standard": league.opening("standard", "reference", None, "", 0)}
    index = 0
    for name in (*TUNING_GROUPS, "decision"):
        count = settings[f"{name}_openings"]
        groups[name] = [_oriented_opening(base, settings["opening_seed"])
                        for base in allocation[index:index + count]]
        index += count
    return groups


def validate_openings(groups: dict, settings: dict) -> None:
    league.require(set(groups) == {*TUNING_GROUPS, "decision", "standard"}
                   and groups["standard"] == league.opening("standard", "reference", None, "", 0),
                   "invalid GA opening groups or standard position")
    keys, line_ids = set(), set()
    for name in (*TUNING_GROUPS, "decision"):
        league.require(len(groups[name]) == settings[f"{name}_openings"],
                       f"unexpected GA opening count for {name}")
        split = "decision" if name == "decision" else "tuning"
        for start in groups[name]:
            line_id = league.training.require_int(start["line_id"], "line_id", 0)
            base = {"split": split, "line_id": line_id, "notation": start["notation"]}
            league.require(start == _oriented_opening(base, settings["opening_seed"])
                           and start["key"] not in keys and line_id not in line_ids,
                           "GA opening allocation mismatch or symmetry overlap")
            keys.add(start["key"])
            line_ids.add(line_id)


def slot_id(seed: int, generation: int, index: int) -> str:
    return f"s{seed}-g{generation}-i{index}"


def shortlist_id(seed: int, rank: int) -> str:
    return f"s{seed}-final-{rank}"


def selection_id(seed: int, method: str) -> str:
    return f"s{seed}-{method}"


def _generation_rng(seed: int, generation: int) -> Random:
    digest = hashlib.sha256(f"{VERSION}:{seed}:{generation}".encode("ascii")).digest()
    return Random(int.from_bytes(digest, "big"))


def _draw(rng: Random, bound: int) -> int:
    """Sample in [0, bound) with a versioned rejection rule."""
    value = rng.getrandbits(bound.bit_length())
    while value >= bound:
        value = rng.getrandbits(bound.bit_length())
    return value


def _profile(rows: list[dict]) -> dict:
    return {"version": 1, "rows": rows}


def _mutate(profile: dict, rng: Random) -> tuple[dict, list[dict]]:
    remaining = list(MUTATION_CELLS)
    rows = [dict(row) for row in profile["rows"]]
    changes = []
    for _ in range(24):
        move, feature = remaining.pop(_draw(rng, len(remaining)))
        maximum = MUTATION_DELTAS[feature]
        draw = _draw(rng, maximum * 2)
        delta = draw - maximum if draw < maximum else draw - maximum + 1
        before = rows[move - 1][feature]
        after = max(-10_000, min(10_000, before + delta))
        rows[move - 1][feature] = after
        changes.append({"move": move, "feature": feature, "delta": delta,
                        "before": before, "after": after})
    return _profile(rows), changes


def _individual(slot: str, profile: dict, origin: dict) -> dict:
    return {"slot": slot, "profile": profile, "normalized_sha256": league.training.digest(profile),
            "origin": origin}


def initial_population(baseline: dict, settings: dict, seed: int) -> list[dict]:
    baseline = league.profile_value(baseline)
    rng = _generation_rng(seed, 1)
    individuals = [_individual(slot_id(seed, 1, 1), baseline, {"kind": "baseline"})]
    adjustments = ({"mobility": 15}, {"corner_control": 125, "edge_control": 3})
    for index, changes in enumerate(adjustments, 2):
        profile = _profile([dict(row, **changes) if 9 <= row["move"] <= 40 else dict(row)
                            for row in baseline["rows"]])
        individuals.append(_individual(slot_id(seed, 1, index), profile, {
            "kind": "manual", "changes": profile_diff(baseline, profile),
        }))
    for index in range(4, settings["population"] + 1):
        profile, changes = _mutate(baseline, rng)
        individuals.append(_individual(slot_id(seed, 1, index), profile, {
            "kind": "mutation", "parents": [slot_id(seed, 1, 1)], "mutations": changes,
        }))
    return individuals


def next_population(population: list[dict], ranking: list[str], settings: dict,
                    seed: int, generation: int) -> list[dict]:
    """Generate the requested 1-based generation from the preceding ranking."""
    profiles = {item["slot"]: item["profile"] for item in population}
    rng = _generation_rng(seed, generation)
    individuals = [_individual(slot_id(seed, generation, index), profiles[parent],
                               {"kind": "elite", "parents": [parent]})
                   for index, parent in enumerate(ranking[:2], 1)]
    for index in range(3, settings["population"] + 1):
        parents = [ranking[_draw(rng, 4)] for _ in range(2)]
        parent_rows = zip(*(profiles[parent]["rows"] for parent in parents), strict=True)
        crossed = _profile([{"move": rows[0]["move"],
                             **{name: rows[_draw(rng, 2)][name] for name in FEATURES}}
                            for rows in parent_rows])
        profile, changes = _mutate(crossed, rng)
        individuals.append(_individual(slot_id(seed, generation, index), profile, {
            "kind": "crossover-mutation", "parents": parents, "mutations": changes,
        }))
    return individuals


def rank_population(population: list[dict], points: dict) -> list[str]:
    # Stable sorting preserves the caller's slot order after a digest tie.
    return [item["slot"] for item in sorted(
        population, key=lambda item: (-points[item["slot"]], item["normalized_sha256"]))]


def ablate(profile: dict, feature: str) -> dict:
    league.require(feature in FEATURES, f"unknown ablation feature: {feature}")
    return _profile([dict(row, **{feature: 0}) for row in profile["rows"]])


def profile_diff(baseline: dict, profile: dict) -> list[dict]:
    return [{"move": after["move"], "feature": feature, "before": before[feature],
             "after": after[feature], "delta": after[feature] - before[feature]}
            for before, after in zip(baseline["rows"], profile["rows"], strict=True)
            for feature in FEATURES if before[feature] != after[feature]]


def _pair(stage: str, candidate: str, opponent: str, starts: list[dict], *,
          comparison: str = "fixed", seed: int | None = None, generation: int | None = None,
          method: str | None = None):
    for start in starts:
        opening = ("standard" if start["kind"] == "standard"
                   else f"xot-{start['line_id']}-{start['transform']}")
        for color in "BW":
            parts = (stage, method, comparison, candidate, opponent, opening, color.lower())
            yield {"id": "-".join(part for part in parts if part is not None),
                   "stage": stage, "seed": seed, "generation": generation, "method": method,
                   "candidate": candidate, "opponent": opponent, "comparison": comparison,
                   "candidate_side": color, "opening": start}


def game_frames(settings: dict, groups: dict) -> list[dict]:
    frames = []
    for seed in settings["seeds"]:
        for generation in range(1, settings["generations"] + 1):
            for index in range(1, settings["population"] + 1):
                for opponent in league.PROJECT_OPPONENTS:
                    frames.extend(_pair("evolve", slot_id(seed, generation, index), opponent,
                                        groups["evolve"], seed=seed, generation=generation))
    for seed in settings["seeds"]:
        shortlist = [shortlist_id(seed, rank) for rank in range(1, 5)]
        starts = groups["shortlist"]
        for candidate in shortlist:
            for opponent in league.PROJECT_OPPONENTS:
                frames.extend(_pair("shortlist", candidate, opponent, starts[:len(starts) // 2],
                                    seed=seed, method="a"))
        for candidate, opponent in combinations(shortlist, 2):
            frames.extend(_pair("shortlist", candidate, opponent, starts, seed=seed, method="b"))
    for seed in settings["seeds"]:
        for method in ("a", "b"):
            for opponent in league.PROJECT_OPPONENTS:
                frames.extend(_pair("select", selection_id(seed, method), opponent, groups["select"],
                                    seed=seed, method=method))
    for comparison in league.COMPARISONS:
        opponents = league.PROJECT_OPPONENTS + (league.ORACLE_OPPONENTS if comparison == "practical" else ())
        for candidate in ("candidate", "baseline"):
            for opponent in opponents:
                frames.extend(_pair("decision", candidate, opponent, [*groups["decision"], groups["standard"]],
                                    comparison=comparison))
    for feature in FEATURES:
        frames.extend(_pair("ablation", feature, "candidate", groups["decision"][:settings["ablation_openings"]]))
    return frames


def bind_game(frame: dict, inputs: dict, search: dict, profiles: dict) -> dict:
    def seat(label: str) -> dict:
        if label in (*league.PROJECT_OPPONENTS, *league.ORACLE_OPPONENTS):
            return league.seats.seat_settings(frame["comparison"], label, inputs, search)
        return league.seats.seat_settings(frame["comparison"], "candidate",
                                          dict(inputs, profile=profiles[label]), search)

    color = frame["candidate_side"]
    return {**frame, "seats": {color: seat(frame["candidate"]),
                               league.oracle.other(color): seat(frame["opponent"])}}
