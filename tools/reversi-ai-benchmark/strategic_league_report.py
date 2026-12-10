"""Replay and summarize a frozen Strategic evaluator league."""

from __future__ import annotations

from collections import defaultdict
import hashlib
from pathlib import Path
import random

from whole_game import DIAGNOSTIC, SCORE_CONTRACT, canonical, oracle, require


BOOTSTRAP_SEED = 66001
BOOTSTRAP_RESAMPLES = 10_000
SEARCH_FIELDS = ("completed_depth", "exact", "nodes", "elapsed_us", "diagnostic")


def value_digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def validate_search(identifier, move, board, seat, search):
    require(isinstance(search, dict) and set(search) == set(SEARCH_FIELDS),
            f"{identifier}: invalid search telemetry")
    if seat["kind"] == "oracle":
        require(all(search[field] is None for field in SEARCH_FIELDS),
                f"{identifier}: GTP response lacks search telemetry")
        return

    raw = search["diagnostic"]
    match = DIAGNOSTIC.fullmatch(raw) if isinstance(raw, str) else None
    require(match is not None, f"{identifier}: invalid CLI search diagnostic")
    position, micros, nodes, exact, score, depth, outcome, probes, hits, _ = match.groups()
    require(position == identifier and outcome == ("pass" if move == "pass" else "move"),
            f"{identifier}: CLI diagnostic identity mismatch")
    require(type(search["exact"]) is bool
            and all(integer(search[field]) for field in ("completed_depth", "nodes", "elapsed_us"))
            and (int(depth), exact == "true", int(nodes), int(micros)) ==
                (search["completed_depth"], search["exact"], search["nodes"], search["elapsed_us"])
            and int(hits) <= int(probes),
            f"{identifier}: CLI search telemetry differs from response")

    config = seat["search_config"]
    empty = board.count(".")
    inside_exact = empty <= config["exact_solver_empty_squares"]
    node_limit = seat["budget"]["node_limit"]
    require(node_limit is None or int(nodes) <= node_limit, f"{identifier}: node budget exceeded")
    if search["exact"]:
        require(inside_exact and int(depth) == empty and score != "none" and -64 <= int(score) <= 64,
                f"{identifier}: invalid exact search completion")
    else:
        if config["phase_policy"] == "decision-move":
            phase = "opening" if 64 - empty <= 23 else "midgame"
        else:
            phase = oracle.phase_for(board)
        upper_depth = 0 if inside_exact or move == "pass" else config[f"{phase}_depth"]
        require(int(depth) <= upper_depth and (score == "none") == (int(depth) == 0),
                f"{identifier}: invalid incomplete search depth or score")


def replay_game(game: dict, steps: list, *, verify_step=None) -> dict:
    """Recompute the result from legal placements and forced passes."""
    identifier = game["id"]
    opening = game["opening"]
    board, side = opening["board"], opening["side"]
    require(isinstance(steps, list) and 1 <= len(steps) <= 120,
            f"{identifier}: invalid number of decisions")
    for index, step in enumerate(steps):
        step_id = f"{identifier}-turn{index}"
        fields = {"id", "board", "side", "move", "search", "decision_elapsed_ns"}
        if verify_step is not None:
            fields.add("selection")
        require(isinstance(step, dict) and set(step) == fields
                and (step["id"], step["board"], step["side"]) == (step_id, board, side),
                f"{identifier}: decision state mismatch at turn {index}")
        legal = oracle.legal_moves(board, side)
        move = step["move"]
        other = oracle.other(side)
        require(move in legal if legal else move == "pass" and bool(oracle.legal_moves(board, other)),
                f"{step_id}: illegal move or pass")
        seat = game["seats"][side]
        elapsed = step["decision_elapsed_ns"]
        require(elapsed is None if seat["kind"] == "oracle" and move == "pass" else integer(elapsed),
                f"{step_id}: invalid response time")
        if verify_step is None:
            validate_search(step_id, move, board, seat, step["search"])
        else:
            verify_step(game, step, board, side, step_id)
        if move != "pass":
            board = oracle.apply_move(board, side, move)
        side = other

    require(not oracle.legal_moves(board, "B") and not oracle.legal_moves(board, "W"),
            f"{identifier}: transcript ends before the game is over")
    score = oracle.terminal_score(board, "B")
    candidate_score = score if game["candidate_side"] == "B" else -score
    return {"terminal_board": board, "black_discs": board.count("B"), "white_discs": board.count("W"),
            "score_black": score, "score_contract": SCORE_CONTRACT,
            "candidate_result": "W" if candidate_score > 0 else "L" if candidate_score < 0 else "D"}


def seal_game(game: dict, steps: list, *, verify_step=None) -> dict:
    payload = {"version": 1, "game": game, "steps": steps, "result": replay_game(game, steps, verify_step=verify_step)}
    return {**payload, "digest": value_digest(payload)}


def verify_game(game: dict, record: dict, *, verify_step=None) -> None:
    require(isinstance(record, dict) and record.get("game") == game,
            f"{game['id']}: game identity or settings mismatch")
    require(canonical(record) == canonical(seal_game(game, record.get("steps"), verify_step=verify_step)),
            f"{game['id']}: game record, result or digest mismatch")


def _percentile(ordered, percentage):
    position = (len(ordered) - 1) * percentage / 100
    lower = int(position)
    return ordered[lower] + (ordered[lower + 1] - ordered[lower]) * (position - lower)


def _rates(wins, draws, losses):
    total = wins + draws + losses
    if total == 0:
        return None, None
    return wins / total, (wins + draws / 2) / total


def bootstrap_samples(clusters):
    rng = random.Random(BOOTSTRAP_SEED)
    for _ in range(BOOTSTRAP_RESAMPLES):
        yield rng.choices(clusters, k=len(clusters))


def percentile_interval(samples):
    ordered = sorted(samples)
    return [_percentile(ordered, 2.5), _percentile(ordered, 97.5)]


def summarize_clusters(clusters, *, include_intervals=True):
    wins, draws, losses = (sum(cluster[key] for cluster in clusters) for key in range(3))
    win_rate, point_rate = _rates(wins, draws, losses)
    output = {"wins": wins, "draws": draws, "losses": losses, "completed_games": wins + draws + losses,
              "independent_openings": len(clusters), "win_rate": win_rate, "point_rate": point_rate,
              "win_interval_95": None, "point_interval_95": None}
    if not include_intervals or len(clusters) < 2:
        return output

    win_samples, point_samples = [], []
    for sample in bootstrap_samples(clusters):
        sample_wins, sample_draws, sample_losses = map(sum, zip(*sample))
        win, point = _rates(sample_wins, sample_draws, sample_losses)
        win_samples.append(win)
        point_samples.append(point)
    for key, samples in (("win_interval_95", win_samples), ("point_interval_95", point_samples)):
        output[key] = percentile_interval(samples)
    return output


def summarize(manifest, records):
    """Compute candidate results from complete color pairs, grouped by start family."""
    pairs = defaultdict(dict)
    groups = defaultdict(dict)
    for game in manifest["games"]:
        opening = game["opening"]
        group = (game["comparison"], game["opponent"], opening["kind"], opening["split"])
        pair = pairs[group, canonical(opening)]
        require(game["candidate_side"] not in pair, "duplicate league seat in pair")
        pair[game["candidate_side"]] = game
        groups.setdefault(group, {})

    for (group, _), pair in pairs.items():
        require(set(pair) == {"B", "W"}, "manifest missing a league pair seat")
        identifiers = [pair[side]["id"] for side in "BW"]
        if not all(identifier in records for identifier in identifiers):
            continue
        key = pair["B"]["opening"]["key"]
        cluster = groups[group].setdefault(key, {"B": [], "W": []})
        for side in "BW":
            result = records[pair[side]["id"]]["result"]["candidate_result"]
            cluster[side].append(result)

    summaries = []
    for (comparison, opponent, kind, split), clusters in sorted(groups.items()):
        summary = {"comparison": comparison, "opponent": opponent, "opening": kind, "split": split}
        for color, label in (("B", "black"), ("W", "white"), ("BW", "all")):
            samples = []
            for _, results in sorted(clusters.items()):
                outcomes = [outcome for side in color for outcome in results[side]]
                samples.append(tuple(outcomes.count(result) for result in "WDL"))
            summary[label] = summarize_clusters(samples)
        summaries.append(summary)
    return {"score_contract": SCORE_CONTRACT, "saved_games": len(records),
            "total_games": len(manifest["games"]), "groups": summaries,
            "bootstrap": {"method": "independent-opening-percentile", "seed": BOOTSTRAP_SEED,
                          "resamples": BOOTSTRAP_RESAMPLES}}


def reference_positions(openings) -> list[dict]:
    """One Oracle corpus query per independent opening and one four-empty root."""
    positions, visited = [], set()
    for opening in openings:
        key = opening["key"]
        if key not in visited:
            visited.add(key)
            positions.append(oracle.make_corpus_record(
                f"start-{len(positions) + 1}", opening["board"], opening["side"],
                list(opening["moves"]), f"strategic-league-{opening['kind']}-{opening['split']}",
            ))
    positions.append(next(row for row in oracle.generate_corpus() if row["position_id"] == "stones-60"))
    return positions


def _candidate_value_kind(position, reference):
    """Classify score units using the observed depth and remaining placements."""
    exactness = set()
    for row in reference["analysis"]["evaluations"]:
        child = oracle.apply_move(position["board"], position["side_to_move"], row["move"])
        terminal = not oracle.legal_moves(child, "B") and not oracle.legal_moves(child, "W")
        exact = terminal or row["completed_depth"] >= child.count(".")
        require(row["exact"] is exact, f"{position['position_id']}: incorrect Oracle exactness")
        exactness.add(exact)
    require(exactness, f"{position['position_id']}: missing Oracle candidate values")
    return ("exact" if exactness == {True} else "heuristic" if exactness == {False} else "mixed")


def _regret_result(manifest, rows, verify_choice=None):
    references = manifest["reference_seats"]
    challenger = "candidate" if "candidate" in references else "baseline"
    seat_names = "strategic", challenger
    positions = manifest["reference_positions"]
    require(isinstance(rows, list) and len(rows) == len(positions), "regret position count mismatch")
    tables = []
    for row in rows:
        require(isinstance(row, dict) and set(row) == {"oracle", "choices"},
                "invalid regret reference evidence")
        table = row["oracle"]
        require(isinstance(table, dict) and table.get("profile") == references["oracle"]["profile"]
                and table.get("score_contract") == SCORE_CONTRACT,
                "regret reference profile or score contract mismatch")
        tables.append(table)
    oracle.verify_saved_golden(positions, oracle.golden_projection(tables))

    summary = {"exact": [], "heuristic": [], "mixed": []}
    for position, row in zip(positions, rows):
        position_id = position["position_id"]
        board, side = position["board"], position["side_to_move"]
        choice = row["choices"]
        require(isinstance(choice, dict) and set(choice) == set(seat_names),
                f"{position_id}: missing a regret comparison choice")
        table = row["oracle"]
        values = {}
        for item in table["analysis"]["evaluations"]:
            require(integer(item.get("elapsed_ms")), f"{position_id}: missing Oracle response time")
            values[item["move"]] = item["value"]
        value_kind = _candidate_value_kind(position, table)
        result = {"position_id": position_id, "exact": value_kind == "exact",
                  "profile": table["profile"]["name"], "score_contract": SCORE_CONTRACT}
        for name in seat_names:
            selection = choice[name]
            require(isinstance(selection, dict) and selection.get("move") in values,
                    f"{position_id}: invalid {name} selection")
            move = selection["move"]
            if verify_choice is None:
                require(set(selection) == {"move", "search"}, f"{position_id}: invalid choice fields")
                validate_search(f"regret-{position_id}-{name}", move, board, references[name], selection["search"])
            else:
                verify_choice(position, name, selection)
            result[name] = {"move": move, "value": values[move],
                            "regret": None if value_kind == "mixed" else max(values.values()) - values[move]}
        result["same_move"] = result["strategic"]["move"] == result[challenger]["move"]
        result["same_regret"] = value_kind != "mixed" and result["strategic"]["regret"] == result[challenger]["regret"]
        summary[value_kind].append(result)
    if challenger == "baseline":
        require(all(row["same_move"] for group in summary.values() for row in group),
                "baseline and built-in Strategic chose different moves in the regret check")
    result_by_kind = {}
    for group, values in summary.items():
        result = {"positions": values, "count": len(values),
                  "same_move": sum(row["same_move"] for row in values),
                  "same_regret": sum(row["same_regret"] for row in values)}
        if challenger == "candidate":
            result.update(changed_move=len(values) - result["same_move"],
                          improved=None, worsened=None, mean_regret=None)
            if group != "mixed" and values:
                candidate = [row["candidate"]["regret"] for row in values]
                strategic = [row["strategic"]["regret"] for row in values]
                result.update(improved=sum(new < old for new, old in zip(candidate, strategic)),
                              worsened=sum(new > old for new, old in zip(candidate, strategic)),
                              mean_regret={"candidate": sum(candidate) / len(values),
                                           "strategic": sum(strategic) / len(values)})
        result_by_kind[group] = result
    return result_by_kind


def build_regret(manifest, *, query_choice=None, verify_choice=None):
    from strategic_league_seats import query_cli, seat_oracle_profile

    positions = manifest["reference_positions"]
    references = manifest["reference_seats"]
    challenger = "candidate" if "candidate" in references else "baseline"
    settings = references["oracle"]
    profile = seat_oracle_profile(settings["profile"]["name"])
    tables = oracle.analyze_records(
        positions, Path(settings["argv"][0]), Path(settings["cwd"]), profile, settings["watchdog_seconds"], None,
    )
    rows = []
    for position, table in zip(positions, tables):
        identifier = position["position_id"]
        board, side = position["board"], position["side_to_move"]
        # Recompute exactness from all remaining placements. The existing
        # adapter's depth check may mark a configured shallow search complete.
        for item in table["analysis"]["evaluations"]:
            child = oracle.apply_move(board, side, item["move"])
            terminal = not oracle.legal_moves(child, "B") and not oracle.legal_moves(child, "W")
            item["exact"] = terminal or item["completed_depth"] >= child.count(".")
        choices = {}
        for name in ("strategic", challenger):
            if query_choice is None:
                move, search = query_cli(references[name], f"regret-{identifier}-{name}", board, side)
                choices[name] = {"move": move, "search": search}
            else:
                choices[name] = query_choice(position, name)
        rows.append({"oracle": table, "choices": choices})
    payload = {"version": 1, "rows": rows, "summary": _regret_result(manifest, rows, verify_choice)}
    return {**payload, "digest": value_digest(payload)}


def verify_regret(manifest, evidence, *, verify_choice=None):
    require(isinstance(evidence, dict), "invalid regret evidence")
    rows = evidence.get("rows")
    payload = {"version": 1, "rows": rows, "summary": _regret_result(manifest, rows, verify_choice)}
    require(canonical(evidence) == canonical({**payload, "digest": value_digest(payload)}),
            "regret result or digest mismatch")
    return payload["summary"]
