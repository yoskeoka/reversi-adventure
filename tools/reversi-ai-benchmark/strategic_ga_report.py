"""Aggregate frozen Strategic GA games and apply the independent decision rules."""

from collections import Counter, defaultdict

import strategic_league as league
import strategic_league_report as report

THRESHOLDS = {
    "fixed_strategic_point_rate": 0.55,
    "fixed_strategic_lower_95": 0.5,
    "practical_strategic_point_rate": 0.5,
    "practical_paired_lower_95": -0.10,
}

FEATURE_SCOPE = {
    "corner_control": "Corner occupancy and C/X-square penalties beside empty corners.",
    "stability": "Corner-anchored stable discs.",
    "mobility": "Difference in legal placement counts.",
    "edge_control": "Controlled edges.",
    "parity": "Sign determined by remaining-empty parity, independent of color.",
    "piece_count": "Disc difference at 51 or more occupied squares (rows 48–60).",
}


def _group_games(games, key):
    groups = defaultdict(list)
    for game in games:
        groups[key(game)].append(game)
    return groups


def _complete_pairs(games, records):
    groups = _group_games(games, lambda game: (game["candidate"], game["opponent"],
                                             game["opening"]["key"], game["opening"]["transform"]))
    for pair in groups.values():
        league.require(len(pair) == 2 and {game["candidate_side"] for game in pair} == {"B", "W"},
                       "invalid GA color pair")
        if all(game["id"] in records for game in pair):
            yield pair


def _clusters(games, records):
    clusters = defaultdict(lambda: {"B": Counter(), "W": Counter()})
    for pair in _complete_pairs(games, records):
        for game in pair:
            outcome = records[game["id"]]["result"]["candidate_result"]
            clusters[game["opening"]["key"]][game["candidate_side"]][outcome] += 1
    return dict(sorted(clusters.items()))


def _outcome_counts(clusters, colors):
    return [tuple(sum(by_side[side][outcome] for side in colors) for outcome in "WDL")
            for by_side in clusters.values()]


def _search_statistics(games, records, include_elapsed):
    statistics = {}
    for seat in ("candidate", "opponent"):
        depths = Counter()
        decisions = nodes = exact_completions = 0
        timed_decisions = response_ns = 0
        for game in games:
            for step in records[game["id"]]["steps"]:
                is_candidate = step["side"] == game["candidate_side"]
                if is_candidate != (seat == "candidate"):
                    continue
                decisions += 1
                if include_elapsed and step["decision_elapsed_ns"] is not None:
                    timed_decisions += 1
                    response_ns += step["decision_elapsed_ns"]
                search = step["search"]
                if search["nodes"] is not None:
                    nodes += search["nodes"]
                    depths[search["completed_depth"]] += 1
                    exact_completions += search["exact"]
        statistics[seat] = {"decisions": decisions, "observed": sum(depths.values()),
                            "nodes": nodes if depths else None,
                            "depths": {str(depth): count for depth, count in sorted(depths.items())},
                            "exact_completions": exact_completions if depths else None}
        if include_elapsed:
            statistics[seat]["timed_decisions"] = timed_decisions
            statistics[seat]["response_elapsed_ns"] = response_ns if timed_decisions else None
    return statistics


def _performance(games, records, include_intervals):
    clusters = _clusters(games, records)
    result = report.summarize_clusters(_outcome_counts(clusters, "BW"), include_intervals=include_intervals)
    complete = [game for pair in _complete_pairs(games, records) for game in pair]
    result.update(search=_search_statistics(complete, records, include_intervals), expected_games=len(games))
    if include_intervals:
        for color, label in (("B", "black"), ("W", "white")):
            result[label] = report.summarize_clusters(_outcome_counts(clusters, color))
    return result


def _opening_performance(games, records):
    groups = _group_games(games, lambda game: game["opening"]["key"])
    return {key: _performance(group, records, False) for key, group in sorted(groups.items())}


def performance(games, records, *, include_intervals=False):
    """Count complete pairs and retain per-opponent, per-opening telemetry."""
    result = _performance(games, records, include_intervals)
    opponents = _group_games(games, lambda game: game["opponent"])
    result["by_opening"] = _opening_performance(games, records)
    result["by_opponent"] = {
        opponent: dict(_performance(group, records, False), by_opening=_opening_performance(group, records))
        for opponent, group in sorted(opponents.items())
    }
    return result


def paired_point_difference(candidate_games, baseline_games, records):
    """Resample candidate and baseline color pairs together at each original opening."""
    candidate = _clusters(candidate_games, records)
    baseline = _clusters(baseline_games, records)
    shared = sorted(candidate.keys() & baseline.keys())
    differences = []
    for key in shared:
        second_points = []
        sizes = []
        for profiles in (candidate, baseline):
            outcomes = profiles[key]["B"] + profiles[key]["W"]
            second_points.append(2 * outcomes["W"] + outcomes["D"])
            sizes.append(outcomes.total())
        league.require(sizes[0] == sizes[1], "unequal GA paired comparison sizes")
        differences.append((second_points[0] - second_points[1], 2 * sizes[0]))

    def rate(sample):
        return sum(points for points, _ in sample) / sum(size for _, size in sample)

    interval = None
    if len(shared) >= 2:
        interval = report.percentile_interval(rate(sample) for sample in report.bootstrap_samples(differences))
    return {"point_difference": rate(differences) if differences else None,
            "interval_95": interval, "independent_openings": len(shared)}


def _point_check(value, threshold):
    status = "incomplete" if value is None else "met" if value >= threshold else "unmet"
    return {"point_rate": value, "threshold": threshold, "status": status}


def _lower_check(interval, threshold, *, strict=False):
    if interval is None:
        status = "inconclusive"
    elif interval[0] > threshold or (not strict and interval[0] == threshold):
        status = "met"
    elif interval[1] < threshold:
        status = "unmet"
    else:
        status = "inconclusive"
    return {"interval_95": interval, "threshold": threshold, "strict": strict, "status": status}


def decision(games, records, thresholds):
    """Report frozen independent matches and the adoption-review decision."""
    partitions = _group_games(games, lambda game: (game["candidate"], game["comparison"],
                                                  game["opponent"], game["opening"]["kind"]))
    statistics = {key: _performance(group, records, True) for key, group in sorted(partitions.items())}

    def lookup(comparison):
        return statistics.get(("candidate", comparison, "strategic", "xot"), {})

    fixed = lookup("fixed")
    practical = lookup("practical")
    points = {
        "fixed_strategic": _point_check(fixed.get("point_rate"), thresholds["fixed_strategic_point_rate"]),
        "practical_strategic": _point_check(practical.get("point_rate"), thresholds["practical_strategic_point_rate"]),
    }
    lower = _lower_check(fixed.get("point_interval_95"), thresholds["fixed_strategic_lower_95"], strict=True)
    paired = {}
    for opponent in league.PROJECT_OPPONENTS + league.ORACLE_OPPONENTS:
        suffix = ("practical", opponent, "xot")
        difference = paired_point_difference(partitions[("candidate", *suffix)],
                                             partitions[("baseline", *suffix)], records)
        paired[opponent] = dict(difference, check=_lower_check(difference["interval_95"],
                                                              thresholds["practical_paired_lower_95"]))

    intervals = {lower["status"], *(row["check"]["status"] for row in paired.values())}
    point_statuses = {row["status"] for row in points.values()}
    needed = {("candidate", "fixed", "strategic", "xot"),
              *((profile, "practical", opponent, "xot") for profile in ("candidate", "baseline")
                for opponent in league.PROJECT_OPPONENTS + league.ORACLE_OPPONENTS)}
    if not needed <= statistics.keys() or any(game["id"] not in records for game in games):
        status = "incomplete"
    elif "unmet" in intervals:
        status = "unmet"
    elif "inconclusive" in intervals:
        status = "inconclusive"
    elif "unmet" in point_statuses:
        status = "unmet"
    else:
        status = "eligible"
    return {"status": status, "point_checks": points, "fixed_strategic_lower_check": lower,
            "practical_paired": paired,
            "bootstrap": {"method": "independent-opening-percentile", "seed": report.BOOTSTRAP_SEED,
                          "resamples": report.BOOTSTRAP_RESAMPLES},
            "statistics": [{"profile": profile, "comparison": comparison, "opponent": opponent,
                            "opening": kind, **statistics[profile, comparison, opponent, kind]}
                           for profile, comparison, opponent, kind in statistics]}


def ablation(games, records):
    """Compare each removed column with the selected, unmodified candidate."""
    groups = _group_games(games, lambda game: game["candidate"])
    return {feature: {"scope": FEATURE_SCOPE[feature],
                      "applies_to": "Static evaluations only; complete search and terminal scoring use disc margins.",
                      **_performance(groups[feature], records, True)}
            for feature in league.FEATURES}
