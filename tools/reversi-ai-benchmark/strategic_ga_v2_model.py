"""Deterministic v2 genomes, paired schedules, and match statistics."""

from __future__ import annotations

from collections import Counter
import hashlib
from itertools import combinations
from pathlib import Path
from random import Random

import strategic_ga_report as ga_report
from strategic_ga_tables import _draw, _individual, slot_id
import strategic_league as league

VERSION = "strategic-ga-v2"
BASELINE = league.ROOT / "models/strategic/baseline-v2.json"
FEATURES = (*league.FEATURES, "frontier", "potential_mobility", "corner_access",
            "wing", "mountain", "block", "bomb", "edge_reserve", "odd_region_access",
            "even_region_access", "openness", "x_corner_reply", "c_corner_reply",
            "xc_underplay", "xc_opponent_double", "xc_delayed_corner", "reserve_preserved",
            "region_last_move")
CELLS = tuple((phase, name) for phase in range(1, 13) for name in FEATURES)
MUTATION_WIDTHS = dict(zip(FEATURES, (25, 5, 3, 2, 4, 1, *(4 for _ in range(18))), strict=True))
KINDS = ("standard", "xot")
POINTS = {"W": 2, "D": 1, "L": 0}
COMPARISON_SEED = 6904
JUDGMENT_SEED = 6903


def preset(name: str) -> dict:
    league.require(name in ("smoke-v2", "measurement-v2"), f"unknown v2 GA preset: {name}")
    smoke = name == "smoke-v2"
    return {
        "seeds": [6901] if smoke else [6901, 6902],
        "population": 4 if smoke else 8,
        "generations": 2 if smoke else 10,
        "tuning_openings": 2 if smoke else 32,
        "tuning_per_generation": 1 if smoke else 2,
        "comparison_openings": 1 if smoke else 16,
        "judgment_openings": 2 if smoke else 256,
        "parent_pool": 2 if smoke else 4,
        "opening_seed": 6900,
        "search": league.seats.search_settings(False, 4, 12, 1_000_000, 60),
    }


def profile_value(value: dict) -> dict:
    league.require(isinstance(value, dict) and set(value) == {"version", "rows"}
                   and type(value["version"]) is int and value["version"] == 2
                   and isinstance(value["rows"], list) and len(value["rows"]) == 12,
                   "Strategic profile requires version 2 and 12 rows")
    ordered = {}
    for row in value["rows"]:
        league.require(isinstance(row, dict) and set(row) == {"phase", *FEATURES},
                       "invalid Strategic v2 profile row fields")
        phase = league.training.require_int(row["phase"], "phase", 1, 12)
        league.require(phase not in ordered, f"duplicate Strategic profile phase {phase}")
        for name in FEATURES:
            league.training.require_int(row[name], name, -10_000, 10_000)
        ordered[phase] = row
    return {"version": 2, "rows": [ordered[phase] for phase in range(1, 13)]}


def constraint_limits(cells: list, baseline: dict) -> dict:
    league.require(isinstance(cells, list) and cells, "constraints require at least one cell")
    limits = {}
    for cell in cells:
        league.require(isinstance(cell, dict) and set(cell) == {"phase", "feature", "min", "max"},
                       "invalid constraint cell fields")
        phase = league.training.require_int(cell["phase"], "constraint phase", 1, 12)
        name = cell["feature"]
        league.require(name in FEATURES, f"unknown constraint feature: {name}")
        low = league.training.require_int(cell["min"], "constraint min", -10_000, 10_000)
        high = league.training.require_int(cell["max"], "constraint max", low + 1, 10_000)
        key = phase, name
        league.require(key not in limits, f"duplicate constraint cell: {phase}/{name}")
        league.require(low <= baseline["rows"][phase - 1][name] <= high,
                       f"start value outside constraint: {phase}/{name}")
        limits[key] = (low, high)
    return {cell: limits[cell] for cell in CELLS if cell in limits}


def select_openings(path: Path, settings: dict) -> dict:
    tuning = settings["tuning_openings"]
    comparison_end = tuning + settings["comparison_openings"]
    judgment_size = settings["judgment_openings"]
    allocation = league.select_xot(path, {
        "seed": settings["opening_seed"],
        "tuning_count": comparison_end,
        "decision_count": judgment_size * 2,
    })
    return {
        "standard": league.opening("standard", "reference", None, "", 0),
        "tuning": allocation[:tuning],
        "comparison": allocation[tuning:comparison_end],
        "judgment": [allocation[comparison_end:comparison_end + judgment_size],
                     allocation[comparison_end + judgment_size:]],
    }


def validate_openings(groups: dict, settings: dict) -> None:
    league.require(set(groups) == {"standard", "tuning", "comparison", "judgment"}
                   and groups["standard"] == league.opening("standard", "reference", None, "", 0)
                   and len(groups["judgment"]) == 2, "invalid v2 GA opening groups")
    keys, line_ids = set(), set()
    for starts, count, split in (
        (groups["tuning"], settings["tuning_openings"], "tuning"),
        (groups["comparison"], settings["comparison_openings"], "tuning"),
        *((block, settings["judgment_openings"], "decision") for block in groups["judgment"]),
    ):
        league.require(len(starts) == count, "invalid v2 GA opening count")
        for start in starts:
            line = league.training.require_int(start["line_id"], "line_id", 0)
            league.require(start == league.opening("xot", split, line, start["notation"], 0)
                           and start["key"] not in keys and line not in line_ids,
                           "v2 GA opening allocation mismatch or symmetry overlap")
            keys.add(start["key"])
            line_ids.add(line)


def _hash_int(key: str) -> int:
    return int.from_bytes(hashlib.sha256(key.encode("ascii")).digest(), "big")


def _mutate(rows: list[dict], rng: Random, limits: dict | None) -> list[dict]:
    remaining = list(CELLS if limits is None else limits)
    changes = []
    for _ in range(min(24, len(remaining))):
        phase, name = remaining.pop(_draw(rng, len(remaining)))
        width = MUTATION_WIDTHS[name]
        draw = _draw(rng, 2 * width)
        delta = draw - width if draw < width else draw - width + 1
        before = rows[phase - 1][name]
        low, high = (-10_000, 10_000) if limits is None else limits[phase, name]
        after = max(low, min(high, before + delta))
        rows[phase - 1][name] = after
        changes.append({"phase": phase, "feature": name, "before": before, "after": after,
                        "delta": delta})
    return changes


def generation_population(baseline: dict, settings: dict, seed: int, generation: int,
                          previous: dict | None = None, limits: dict | None = None) -> dict:
    """Generate a generation from its own RNG and the immediately preceding ranking."""
    league.require(generation >= 1 and (generation == 1) == (previous is None),
                   "v2 GA generation requires its preceding ranking")
    rng_key = f"{VERSION}:evolve:{seed}:{generation}"
    rng = Random(_hash_int(rng_key))
    population = []
    baseline_digest = league.training.digest(baseline)
    seen = {baseline_digest}
    parent_profiles = {}
    if previous is not None:
        parent_profiles = {item["slot"]: item["profile"]["rows"] for item in previous["population"]}
        for index, parent in enumerate(previous["ranking"][:2], 1):
            item = _individual(slot_id(seed, generation, index),
                               {"version": 2, "rows": parent_profiles[parent]},
                               {"kind": "elite", "parents": [parent]})
            seen.add(item["normalized_sha256"])
            population.append(item)

    for index in range(len(population) + 1, settings["population"] + 1):
        slot = slot_id(seed, generation, index)
        for attempt in range(1, 101):
            if previous is None:
                parents = ["baseline"]
                rows = [dict(row) for row in baseline["rows"]]
            else:
                parents = [previous["ranking"][_draw(rng, settings["parent_pool"])] for _ in range(2)]
                choices = zip(*(parent_profiles[parent] for parent in parents), strict=True)
                rows = [{"phase": left["phase"],
                         **{name: (left, right)[_draw(rng, 2)][name]
                            if limits is None or (left["phase"], name) in limits else left[name]
                            for name in FEATURES}}
                        for left, right in choices]
            mutations = _mutate(rows, rng, limits)
            item = _individual(slot, {"version": 2, "rows": rows}, {
                "kind": "mutation" if previous is None else "crossover-mutation",
                "parents": parents, "mutations": mutations, "attempt": attempt,
            })
            if item["normalized_sha256"] not in seen:
                seen.add(item["normalized_sha256"])
                population.append(item)
                break
        else:
            raise league.benchmark.BenchmarkError(f"{slot}: no unique profile after 100 attempts")
    version, state, gaussian = rng.getstate()
    return {"population": population, "rng_key": rng_key,
            "next_rng_key": f"{VERSION}:evolve:{seed}:{generation + 1}",
            "rng_state": [version, list(state), gaussian]}


def rank_population(population: list[dict], points: dict) -> list[str]:
    return [item["slot"] for item in sorted(population, key=lambda item: (
        -points[item["slot"]], item["normalized_sha256"], int(item["slot"].rsplit("-i", 1)[1]),
    ))]


def _card(stage, partition, standard, xot, indices, seed, generation, candidate, opponent):
    frames = []
    for kind, openings in (("standard", [standard] * len(xot)), ("xot", xot)):
        for index, opening in zip(indices, openings, strict=True):
            pair_id = f"{partition}:{kind}:{index}"
            pair_seed = _hash_int(f"{VERSION}:pair:{pair_id}")
            for color in "BW":
                identifier = f"{stage}-{candidate}-{opponent}-{kind}-{index}-{color.lower()}"
                frames.append({
                    "id": identifier, "stage": stage, "seed": seed, "generation": generation,
                    "comparison": "fixed", "candidate": candidate, "opponent": opponent,
                    "candidate_side": color, "opening": opening, "pair_id": pair_id,
                    "pair_seed": pair_seed, "partition": partition,
                    "selection": {"version": VERSION, "partition": partition, "pair_seed": pair_seed},
                })
    return frames


def evolve_frames(settings: dict, groups: dict, seed: int, generation: int) -> list[dict]:
    per_generation = settings["tuning_per_generation"]
    indices = range((generation - 1) * per_generation, generation * per_generation)
    xot = [groups["tuning"][index % len(groups["tuning"])] for index in indices]
    slots = [slot_id(seed, generation, index) for index in range(1, settings["population"] + 1)]
    return [game for candidate, opponent in combinations(slots, 2)
            for game in _card("evolve", "tuning", groups["standard"], xot, indices,
                              seed, generation, candidate, opponent)]


def is_milestone(settings: dict, generation: int) -> bool:
    return generation % 5 == 0 or (len(settings["seeds"]) == 1 and generation == 2)


def comparison_frames(settings: dict, groups: dict, seed: int, generation: int, champion: str,
                      previous: str | None = None, first: str | None = None) -> list[dict]:
    xot = groups["comparison"]
    cards = []
    if generation >= 2:
        league.require(previous is not None, "missing previous-generation champion")
        cards.append(("previous", previous))
    if generation >= 3:
        league.require(first is not None, "missing first-generation champion")
        cards.append(("first", first))
    if is_milestone(settings, generation):
        cards.append(("screen", "strategic"))
    return [game for stage, opponent in cards
            for game in _card(stage, "comparison", groups["standard"], xot, range(len(xot)),
                              seed, generation, champion, opponent)]


def judge_frames(groups: dict, block: int, candidate: str, seed: int, generation: int) -> list[dict]:
    league.require(0 <= block < len(groups["judgment"]), "invalid judgment block")
    xot = groups["judgment"][block]
    stage = f"judgment-{block + 1}"
    return _card(stage, stage, groups["standard"], xot, range(len(xot)),
                 seed, generation, candidate, "strategic")


def game_budget(settings: dict, target: int) -> dict:
    seeds = len(settings["seeds"])
    n = settings["population"]
    evolve = seeds * target * (n * (n - 1) // 2) * settings["tuning_per_generation"] * 4
    comparison_card = settings["comparison_openings"] * 4 * seeds
    previous = max(target - 1, 0) * comparison_card
    first = max(target - 2, 0) * comparison_card
    milestones = target // 5 + int(seeds == 1 and target >= 2)
    screen = milestones * comparison_card
    judgment = settings["judgment_openings"] * 4
    run = evolve + previous + first + screen
    return {"evolve": evolve, "previous": previous, "first": first, "screen": screen,
            "run": run, "judgment": judgment, "total": run + judgment}


def round_robin_points(frames: list[dict], records: dict) -> dict:
    points = Counter()
    for game in frames:
        result = records[game["id"]]["result"]["candidate_result"]
        points[game["candidate"]] += POINTS[result]
        points[game["opponent"]] += 2 - POINTS[result]
    return dict(points)


def _pair_number(pair_id: str) -> int:
    return int(pair_id.rsplit(":", 1)[1])


def _paired_games(frames: list[dict], records: dict) -> dict:
    groups = ga_report._group_games(frames, lambda game: game["pair_id"])
    pairs = {kind: {} for kind in KINDS}
    for pair_id in sorted(groups, key=_pair_number):
        games = sorted(groups[pair_id], key=lambda game: game["candidate_side"])
        league.require(len(games) == 2 and [game["candidate_side"] for game in games] == ["B", "W"],
                       f"{pair_id}: invalid v2 GA color pair")
        black, white = games
        league.require(black["opening"] == white["opening"] and black["selection"] == white["selection"],
                       f"{pair_id}: pairing conditions differ")
        if all(game["id"] in records for game in games):
            pairs[black["opening"]["kind"]][pair_id] = games
    return pairs


def _results(games: list[dict], records: dict) -> tuple[str, str]:
    return tuple(records[game["id"]]["result"]["candidate_result"] for game in games)


def _bootstrap_rates(strata: dict, seed: int) -> dict:
    """Resample each stratum independently, preserving both colors and any paired difference."""
    intervals = {key: None for key in ("combined", *KINDS)}
    if not all(len(strata[kind]) >= 2 for kind in KINDS):
        return intervals

    samples = {key: [] for key in intervals}
    rng = Random(seed)
    # Sampling integer outcome classes is equivalent to sampling the individual
    # pairs via the same ordered index population. Keep all columns together.
    for _ in range(league.report.BOOTSTRAP_RESAMPLES):
        means = []
        for kind in KINDS:
            pairs = strata[kind]
            draw = rng.choices(pairs, k=len(pairs))
            means.append(tuple(sum(column) / len(pairs) for column in zip(*draw)))
            samples[kind].append(means[-1])
        samples["combined"].append(tuple((left + right) / 2 for left, right in zip(*means)))
    return {kind: [league.report.percentile_interval(column) for column in zip(*draws)]
            for kind, draws in samples.items()}


def _summary(results, sides: tuple[int, ...], interval: list[float] | None) -> dict:
    clusters = [tuple(sum(pair[side] == result for side in sides) for result in "WDL")
                for pair in results]
    summary = league.report.summarize_clusters(clusters, include_intervals=False)
    summary["point_interval_95"] = interval
    summary.pop("win_interval_95")
    summary.pop("independent_openings")
    return summary


def performance(frames: list[dict], records: dict, bootstrap_seed: int = COMPARISON_SEED) -> dict:
    pairs = _paired_games(frames, records)
    results = {kind: [_results(games, records) for games in pairs[kind].values()] for kind in KINDS}
    rates = {kind: [((POINTS[b] + POINTS[w]) / 4, POINTS[b] / 2, POINTS[w] / 2)
                    for b, w in results[kind]] for kind in KINDS}
    intervals = _bootstrap_rates(rates, bootstrap_seed)
    channels = (("all", (0, 1)), ("black", (0,)), ("white", (1,)))
    statistics = {}
    for kind in KINDS:
        interval = intervals[kind] or (None, None, None)
        data = {label: _summary(results[kind], sides, interval[index])
                for index, (label, sides) in enumerate(channels)}
        starts = pairs[kind].values()
        data["pairs"] = len(starts)
        data["independent_openings"] = len({pair[0]["opening"]["key"] for pair in starts})
        if kind == "standard":
            data["seed_count"] = len({pair[0]["pair_seed"] for pair in starts})
            data["distinct_transcripts"] = len({
                tuple(step["move"] for step in records[game["id"]].get("steps", ()))
                for pair in starts for game in pair
            })
        statistics[kind] = data

    complete = [result for kind in KINDS for result in results[kind]]
    combined = {}
    for index, (label, sides) in enumerate(channels):
        interval = intervals["combined"]
        summary = _summary(complete, sides, interval[index] if interval else None)
        rates_by_opening = [statistics[kind][label]["point_rate"] for kind in KINDS]
        summary["point_rate"] = (sum(rates_by_opening) / 2
                                 if all(rate is not None for rate in rates_by_opening) else None)
        combined[label] = summary
    return {**combined["all"], "black": combined["black"], "white": combined["white"],
            "expected_games": len(frames), "saved_games": sum(game["id"] in records for game in frames),
            "pairs": sum(data["pairs"] for data in statistics.values()),
            "by_opening": statistics,
            "bootstrap": {"method": "stratified-pair-percentile", "seed": bootstrap_seed,
                          "resamples": league.report.BOOTSTRAP_RESAMPLES}}


def paired_difference(new_frames: list[dict], old_frames: list[dict], records: dict) -> dict:
    new = _paired_games(new_frames, records)
    old = _paired_games(old_frames, records)
    differences = {kind: [] for kind in KINDS}
    for kind in KINDS:
        for key in sorted(new[kind].keys() & old[kind].keys(), key=_pair_number):
            left, right = new[kind][key], old[kind][key]
            league.require(left[0]["opening"] == right[0]["opening"]
                           and left[0]["pair_seed"] == right[0]["pair_seed"],
                           f"{key}: mismatched paired difference")
            old_points = sum(POINTS[result] for result in _results(right, records))
            new_points = sum(POINTS[result] for result in _results(left, records))
            differences[kind].append(((new_points - old_points) / 4,))
    intervals = _bootstrap_rates(differences, COMPARISON_SEED)
    complete = all(differences.values())
    return {"point_difference": (sum(sum(row[0] for row in entries) / len(entries)
                                     for entries in differences.values()) / 2 if complete else None),
            "interval_95": intervals["combined"][0] if intervals["combined"] else None,
            "pairs": {kind: len(entries) for kind, entries in differences.items()}}


def _fell_within(interval: list[float] | None) -> bool:
    return interval is not None and interval[0] >= -0.05 and interval[1] <= 0.05


def convergence(first_cards: dict, records: dict, generation: int) -> dict:
    """Report the trajectory versus generation one and the paired last-two comparisons."""
    by_seed = {}
    for seed, cards in first_cards.items():
        summary = performance(cards[generation], records)
        interval = summary["point_interval_95"]
        improved = interval is not None and summary["point_rate"] >= 0.55 and interval[0] > 0.5
        changes = {}
        for older in (generation - 1, generation - 2):
            row = paired_difference(cards[generation], cards[older], records)
            estimate = row["point_difference"]
            if _fell_within(row["interval_95"]):
                status = "small"
            elif estimate is None or -0.05 <= estimate <= 0.05:
                status = "insufficient_precision"
            else:
                status = "increase" if estimate > 0 else "decrease"
            changes[str(older)] = {**row, "status": status}
        by_seed[str(seed)] = {"improved": improved, "rate": summary["point_rate"],
                              "interval_95": interval, "changes": changes}
    statuses = {change["status"] for row in by_seed.values() for change in row["changes"].values()}
    if statuses == {"small"}:
        status = ("convergence_after_improvement" if all(row["improved"] for row in by_seed.values())
                  else "plateau_without_confirmed_improvement")
    elif statuses & {"increase", "decrease"}:
        status = "change_outside_band"
    else:
        status = "insufficient_precision"
    return {"generation": generation, "status": status, "by_seed": by_seed}


def select_challenger(rows: list[dict]) -> dict | None:
    eligible = [row for row in rows
                if row["performance"]["point_rate"] is not None and row["performance"]["point_rate"] >= 0.5
                and row["performance"]["completed_games"] == row["performance"]["expected_games"]]
    return min(eligible, key=lambda row: (-row["performance"]["point_rate"],
                                         row["normalized_sha256"], row["seed"]), default=None)


def decision(summary: dict) -> dict:
    combined = summary["point_interval_95"]
    strata = [summary["by_opening"][kind]["all"] for kind in KINDS]
    if summary["completed_games"] != summary["expected_games"]:
        status = "incomplete"
    elif (summary["point_rate"] >= 0.55 and combined is not None and combined[0] > 0.5
          and all(item["point_rate"] >= 0.5 for item in strata)):
        status = "eligible"
    elif ((combined is not None and combined[1] < 0.55)
          or any(interval is not None and interval[1] < 0.5
                 for interval in (item["point_interval_95"] for item in strata))):
        status = "unmet"
    else:
        status = "inconclusive"
    return {"status": status, "performance": summary}
