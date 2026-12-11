"""Freeze and verify Strategic trial position diagnostics and reference sets."""
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import subprocess

import exact_score_contract as independent
import strategic_ga_v2 as v2
import strategic_league as league

benchmark, oracle, report, require, seats = (
    league.benchmark, league.oracle, league.report, league.require, league.seats,
)
VERSION = "strategic-trial-reference-v1"
SOURCES = (*v2.SOURCES, "tools/reversi-ai-benchmark/exact_score_contract.py",
           "tools/reversi-ai-benchmark/strategic_trial.py",
           "tools/reversi-ai-benchmark/strategic_trial_diagnostics.py")
CASES = ("example", "counterexample", "control")
SELECT = {"version": seats.V2_SELECTION, "partition": "trial-diagnostics", "pair_seed": 0}


def topology(board, side):
    return league.training.canonical_position_key(board, side)


def moves_at(moves, empties):
    """Find the pre-placement board after explicit forced passes, or no root."""
    board, side = oracle.initial_board(), "B"
    for move in moves:
        legal = oracle.legal_moves(board, side)
        if move == "pass":
            require(not legal and oracle.legal_moves(board, oracle.other(side)), "illegal source pass")
        else:
            require(move in legal, "illegal source placement")
            if board.count(".") == empties:
                return board, side
            board = oracle.apply_move(board, side, move)
        side = oracle.other(side)
    return None


def sources(records):
    return {identifier: {"game": identifier, "digest": record["digest"],
                         "moves": record["game"]["opening"]["moves"] +
                         [step["move"] for step in record["steps"]]}
            for identifier, record in records.items()}


def check_sources(manifest, records):
    games = sources(records)
    for row in manifest["positions"]:
        source = row["source"]
        require(games.get(source["game"]) == source, "reference source differs from saved card transcript")


def root_position(source, empties, case, reason):
    state = moves_at(source["moves"], empties)
    require(state is not None, f"{source['game']}: no placement root with {empties} empty squares")
    board, side = state
    return {"position_id": f"{source['game']}-e{empties}", "source": source,
            "board": board, "side": side, "empties": empties, "case": case, "reason": reason}


def select_exact(games, first, last, limit):
    require(13 <= first <= last <= 21 and limit > 0,
            "exact references require 13–21 empty squares and a positive per-phase limit")
    selected, visited = [], set()
    for empties in range(first, last + 1):
        count = 0
        for source in sorted(games.values(), key=lambda row: row["game"]):
            state = moves_at(source["moves"], empties)
            if state is None or topology(*state) in visited:
                continue
            visited.add(topology(*state))
            selected.append(root_position(source, empties, "control", "pre-placement endgame reference"))
            count += 1
            if count == limit:
                break
    return selected


def select_cases(games, cases):
    require(isinstance(cases, list) and cases, "position selection must be a nonempty JSON array")
    rows = []
    for case in cases:
        require(isinstance(case, dict) and set(case) == {"game", "empties", "case", "reason"}
                and case["game"] in games and type(case["empties"]) is int and 1 <= case["empties"] <= 60
                and case["case"] in CASES and isinstance(case["reason"], str) and case["reason"].strip(),
                "invalid diagnostic case: expected game, empties, case and reason")
        rows.append(root_position(games[case["game"]], case["empties"], case["case"], case["reason"]))
    return rows


def check_positions(positions, kind):
    require(positions and len({row["position_id"] for row in positions}) == len(positions)
            and len({topology(row["board"], row["side"]) for row in positions}) == len(positions),
            "reference set is empty or contains a duplicate position")
    if kind == "oracle":
        require(len(positions) <= 24 and len({tuple(row["source"]["moves"]) for row in positions}) == len(positions),
                "Oracle reference requires at most 24 positions and unique source transcripts")
    for row in positions:
        require(row["case"] in CASES and isinstance(row["reason"], str) and row["reason"].strip()
                and row == root_position(row["source"], row["empties"], row["case"], row["reason"]),
                "reference position differs from source transcript")
        if kind == "exact":
            require(13 <= row["empties"] <= 21, "reference position lies outside the exact range")


def oracle_profile(depth):
    require(type(depth) is int and 1 <= depth <= 60, "Oracle depth must be in 1..60")
    name = f"strategic-trial-reference-depth-{depth}"
    profile = oracle.OracleProfile(name, 25, (oracle.DepthProbabilityRange(1, 60, depth, "100"),), 4, 12)
    require(oracle.PROFILES.setdefault(name, profile) == profile, "Oracle depth profile mismatch")
    return profile


def exact_seat(manifest):
    settings = seats.search_settings(False, 4, 21, manifest["settings"]["nodes"],
                                     manifest["settings"]["watchdog_seconds"])
    return seats.v2_seat_settings("strategic", {"cli": manifest["cli"]}, settings)


def oracle_settings(identity, depth):
    profile = oracle_profile(depth)
    return {"depth": depth, "profile": oracle.profile_metadata(profile),
            "argv_prefix": oracle.oracle_argv(Path(identity["binary"]["path"]), profile, child_query=True),
            "cwd": identity["working_directory"]}


def load_cases(path):
    return json.loads(path.read_bytes(), object_pairs_hook=league.unique_object)


def prepare_reference(args):
    from strategic_trial import load_card

    card = args.card.resolve()
    trial, _, records = load_card(card)
    games = sources(records)
    output = args.output.resolve()
    require(args.watchdog_seconds > 0, "reference watchdog must be positive")
    manifest = {"version": VERSION, "kind": args.kind, "card": str(card),
                "card_digest": trial["digest"], "score_contract": benchmark.SCORE_CONTRACT,
                "producer": dict(league.source_identity(SOURCES), commit=league.source_commit())}
    settings = {"watchdog_seconds": args.watchdog_seconds}
    if args.kind == "exact":
        require(args.nodes is not None and 0 < args.nodes < 1 << 64, "exact reference requires --nodes as a positive u64")
        require(args.positions is None and args.oracle_runtime_receipt is None and args.oracle_depth is None
                and args.oracle_check_depth is None, "Oracle options cannot be used with exact reference")
        manifest["positions"] = select_exact(games, args.min_empty, args.max_empty, args.positions_per_empty)
        manifest["cli"] = trial["inputs"]["cli"]
        settings["nodes"] = args.nodes
    else:
        require(args.positions is not None and args.oracle_runtime_receipt is not None and args.oracle_depth is not None,
                "Oracle reference requires --positions, --oracle-runtime-receipt and --oracle-depth")
        require(args.nodes is None and (args.oracle_check_depth is None or args.oracle_check_depth > args.oracle_depth)
                and args.near_best_gap >= 0, "invalid Oracle reference budget or near-best gap")
        manifest["positions"] = select_cases(games, load_cases(args.positions))
        manifest["selection"] = league.file_identity(args.positions)
        identity = seats.oracle_identity(args.oracle_runtime_receipt)
        manifest["oracle"] = identity
        depths = [args.oracle_depth] + ([args.oracle_check_depth] if args.oracle_check_depth else [])
        settings.update(oracle=[oracle_settings(identity, depth) for depth in depths],
                        near_best_gap=args.near_best_gap)
    manifest["settings"] = settings
    if args.kind == "exact":
        settings["seat"] = exact_seat(manifest)
    check_positions(manifest["positions"], args.kind)
    manifest = v2.sealed(manifest)
    with benchmark.exclusive_lock(output):
        require(not any(path.name != ".lock" for path in output.iterdir()), "reference output is already in use")
        benchmark.atomic_write(output / "manifest.json", manifest)
    return {"status": "prepared", "manifest_digest": manifest["digest"], "positions": len(manifest["positions"])}


def load_reference(output, *, executing=False, progress=None):
    manifest = benchmark.read_canonical(output / "manifest.json")
    if progress is not None and manifest.get("kind") in ("exact", "oracle"):
        progress.stage = f"{manifest['kind']}-reference"
    v2.unseal(manifest)
    kind, settings = manifest["kind"], manifest["settings"]
    require(manifest["version"] == VERSION and manifest["score_contract"] == benchmark.SCORE_CONTRACT
            and kind in ("exact", "oracle"), "invalid reference manifest")
    require(type(settings["watchdog_seconds"]) is int and settings["watchdog_seconds"] > 0,
            "invalid reference watchdog")
    check_positions(manifest["positions"], kind)
    if kind == "exact":
        require(settings["seat"] == exact_seat(manifest), "frozen exact reference settings differ")
    else:
        identity = manifest["oracle"]
        oracle.validate_saved_runtime({key: identity[key] for key in
                                      ("binary", "working_directory", "resources", "resources_digest")})
        depths = [row["depth"] for row in settings["oracle"]]
        require(1 <= len(depths) <= 2 and depths == sorted(set(depths))
                and settings["oracle"] == [oracle_settings(identity, depth) for depth in depths]
                and report.integer(settings["near_best_gap"]), "frozen Oracle reference settings differ")
    if executing:
        producer = manifest["producer"]
        require(league.source_identity(SOURCES) == {key: producer[key] for key in ("files", "sha256")},
                "reference implementation source changed")
        if kind == "exact":
            identity = manifest["cli"]
            require(league.file_identity(Path(identity["path"])) == {key: identity[key] for key in ("path", "sha256")}
                    and os.access(identity["path"], os.X_OK), "reference CLI input changed")
        else:
            require(seats.oracle_identity(Path(identity["receipt"]["path"])) == identity,
                    "reference Oracle runtime changed")
            selection = manifest["selection"]
            require(league.file_identity(Path(selection["path"])) == selection, "Oracle selection input changed")
    return manifest


def validate_exact_search(row, search, settings):
    board, side = row["board"], row["side"]
    seats._validate_v2_analysis(search, settings, row["position_id"], board, side)
    own, opponent = independent.bits(board, side)
    legal = independent.legal(own, opponent)
    moves = {independent.move_name(1 << bit): 1 << bit for bit in range(64) if legal & (1 << bit)}
    seats.select_v2_move(search, moves, SELECT, side, 60 - row["empties"])
    require(search["exact"] and search["completed_depth"] == row["empties"], "reference root lacks exact proof")
    for item in search["scores"]:
        value = item["value"]
        require(item["exact"] and -64 <= value <= 64 and value % 2 == 0, "invalid winner-empty exact score")
        child = independent.play(own, opponent, moves[item["move"]])
        if not independent.legal(*child) and not independent.legal(*reversed(child)):
            # The independent scorer's Oracle rule awards empty squares to the winner.
            require(value == independent.terminal_score(*child, "oracle"), "terminal child score differs from independent scorer")


def solve_exact(row, manifest):
    settings = manifest["settings"]["seat"]
    query = f"{row['position_id']}\t{row['board']}\t{row['side']}\n"
    result = subprocess.run(settings["argv"], text=True, input=query, capture_output=True,
                            timeout=settings["watchdog_seconds"], check=False)
    if result.returncode == 1 and "advisor exact analysis did not complete all legal moves" in result.stderr:
        return {"status": "missing", "reason": "node-limit"}
    require(result.returncode == 0 and not result.stderr, f"exact reference CLI failure: {result.stderr.strip()}")
    search = json.loads(result.stdout, object_pairs_hook=league.unique_object)
    validate_exact_search(row, search, settings)
    return {"status": "complete", "search": search}


def corpus_record(row):
    return oracle.make_corpus_record(row["position_id"], row["board"], row["side"],
                                     row["source"]["moves"], row["source"]["game"])


def solve_oracle(row, manifest):
    settings = manifest["settings"]
    table = []
    for item in settings["oracle"]:
        def run(argv, *, cwd, timeout):
            result = subprocess.run(argv, cwd=cwd, timeout=timeout, capture_output=True, text=True, check=False)
            require(result.returncode == 0, f"Oracle reference process failed: {result.stderr.strip()}")
            return result

        def solve(queries, binary, cwd, profile, timeout, *, child_query):
            return oracle.run_solve(queries, binary, cwd, profile, timeout, child_query=child_query, runner=run)

        try:
            value, = oracle.analyze_records([corpus_record(row)], Path(item["argv_prefix"][0]),
                                            Path(item["cwd"]), oracle_profile(item["depth"]),
                                            settings["watchdog_seconds"], None, solve=solve)
            for estimate in value["analysis"]["evaluations"]:
                child = oracle.apply_move(row["board"], row["side"], estimate["move"])
                estimate["exact"] = (estimate["completed_depth"] >= child.count(".")
                                     or not oracle.legal_moves(child, "B") and not oracle.legal_moves(child, "W"))
            table.append({"status": "complete", "table": value})
        except subprocess.TimeoutExpired:
            table.append({"status": "missing", "reason": "watchdog"})
    return table


def reference_row(row, manifest):
    if manifest["kind"] == "exact":
        try:
            return solve_exact(row, manifest)
        except subprocess.TimeoutExpired:
            return {"status": "missing", "reason": "watchdog"}
    return {"estimates": solve_oracle(row, manifest)}


def ranking(value, gap):
    evaluations = value["analysis"]["evaluations"]
    ranked = sorted(evaluations, key=lambda item: (-item["value"], item["move"]))
    scores = sorted({item["value"] for item in evaluations}, reverse=True)
    best = scores[0]
    return {"ranks": [{"value": score, "moves": sorted(item["move"] for item in ranked if item["value"] == score)}
                      for score in scores],
            "near_best": sorted(item["move"] for item in ranked if best - item["value"] <= gap),
            "next_distinct_gap": best - scores[1] if len(scores) > 1 else None}


def validate_reference_row(row, result, manifest):
    if manifest["kind"] == "exact":
        if result["status"] == "missing":
            require(set(result) == {"status", "reason"} and result["reason"] in ("watchdog", "node-limit"),
                    "invalid exact reference omission")
            return {"status": "missing", "reason": result["reason"]}
        require(result["status"] == "complete" and set(result) == {"status", "search"}, "invalid exact reference record")
        validate_exact_search(row, result["search"], manifest["settings"]["seat"])
        scores = result["search"]["scores"]
        best = max(item["value"] for item in scores)
        return {"status": "complete", "best": sorted(item["move"] for item in scores if item["value"] == best)}

    settings = manifest["settings"]
    require(set(result) == {"estimates"} and len(result["estimates"]) == len(settings["oracle"]),
            "invalid Oracle reference record")
    summary = []
    for estimate, profile in zip(result["estimates"], settings["oracle"]):
        if estimate == {"status": "missing", "reason": "watchdog"}:
            summary.append({"depth": profile["depth"], **estimate})
            continue
        require(estimate["status"] == "complete" and set(estimate) == {"status", "table"}, "invalid Oracle estimate")
        table = estimate["table"]
        require(table["profile"] == profile["profile"] and all(report.integer(item.get("elapsed_ms"))
                for item in table["analysis"]["evaluations"]), "Oracle estimate profile or timing mismatch")
        corpus = corpus_record(row)
        oracle.verify_saved_golden([corpus], oracle.golden_projection([table]))
        summary.append({"depth": profile["depth"], "status": "complete",
                        "value_kind": report._candidate_value_kind(corpus, table),
                        **ranking(table, settings["near_best_gap"])})
    complete = [item for item in summary if item["status"] == "complete"]
    unstable, unstable_near_best = None, None
    if len(complete) == 2:
        unstable = [item["moves"] for item in complete[0]["ranks"]] != [item["moves"] for item in complete[1]["ranks"]]
        unstable_near_best = complete[0]["near_best"] != complete[1]["near_best"]
    return {"status": "complete" if complete else "missing", "estimates": summary,
            "unstable_ranking": unstable, "unstable_near_best": unstable_near_best}


def checkpoint_path(output, index):
    return output / "positions" / f"{index:04d}.json"


def read_rows(output, manifest):
    paths = sorted((output / "positions").glob("*.json"))
    require(paths == [checkpoint_path(output, i) for i in range(len(paths))]
            and len(paths) <= len(manifest["positions"]), "unexpected or non-contiguous reference checkpoint")
    records = []
    for row, path in zip(manifest["positions"], paths):
        body = v2.unseal(benchmark.read_canonical(path))
        require(set(body) == {"manifest_digest", "position_id", "result"}
                and body["manifest_digest"] == manifest["digest"] and body["position_id"] == row["position_id"],
                "reference checkpoint identity mismatch")
        validate_reference_row(row, body["result"], manifest)
        records.append(body["result"])
    return records


def reference_report(manifest, records):
    by_empty = defaultdict(Counter)
    positions = []
    for row, result in zip(manifest["positions"], records):
        summary = validate_reference_row(row, result, manifest)
        positions.append({"position_id": row["position_id"], "empties": row["empties"], **summary})
        counts = by_empty[str(row["empties"])]
        counts[summary["status"]] += 1
        if "reason" in summary:
            counts[summary["reason"]] += 1
        for estimate in summary.get("estimates", []):
            if estimate["status"] == "missing":
                counts[estimate["reason"]] += 1
    total = len(manifest["positions"])
    return v2.sealed({"version": VERSION, "kind": manifest["kind"], "manifest_digest": manifest["digest"],
                      "status": "completed" if len(records) == total else "paused",
                      "done": len(records), "total": total, "by_empty": dict(by_empty), "positions": positions})


def run_reference(args):
    from strategic_trial import Progress

    output = args.output.resolve()
    require(args.progress_every > 0 and (args.max_positions is None or args.max_positions >= 0),
            "invalid reference progress interval or work limit")
    progress = Progress("exact-reference", args.progress_every, 0, 0)
    with benchmark.exclusive_lock(output):
        try:
            manifest = load_reference(output, progress=progress)
            total = progress.total = len(manifest["positions"])
            records = read_rows(output, manifest)
            progress.done = len(records)
            load_reference(output, executing=True)
            progress.emit("started")
            path = output / "report.json"
            if path.exists():
                saved = benchmark.read_canonical(path)
                require(report.integer(saved.get("done")) and saved["done"] <= len(records)
                        and saved == reference_report(manifest, records[:saved["done"]]),
                        "saved reference report differs from checkpoint prefix")
            stop = total if args.max_positions is None else min(total, len(records) + args.max_positions)
            for index in range(len(records), stop):
                row = manifest["positions"][index]
                result = reference_row(row, manifest)
                validate_reference_row(row, result, manifest)
                benchmark.atomic_write(checkpoint_path(output, index), v2.sealed({
                    "manifest_digest": manifest["digest"], "position_id": row["position_id"], "result": result,
                }))
                records.append(result)
                progress.saved()
            result = reference_report(manifest, records)
            benchmark.atomic_write(output / "report.json", result)
        except (Exception, KeyboardInterrupt):
            progress.emit("failed")
            raise
        progress.emit(result["status"])
    return result


def verify_reference(args):
    with benchmark.exclusive_lock(args.output):
        manifest = load_reference(args.output)
        result = reference_report(manifest, read_rows(args.output, manifest))
        require(benchmark.read_canonical(args.output / "report.json") == result, "reference report differs from offline replay")
    return result


def diagnostic_settings(trial):
    return {name: seats.v2_seat_settings("candidate", {"cli": trial["inputs"]["cli"],
                                                       "profile": trial["inputs"][name]},
                                         trial["settings"]["search"])
            for name in ("baseline", "candidate")}


def fixture_cases(path, cases):
    fixtures = {item["id"]: item for item in load_cases(path)["positions"]}
    rows = []
    for kind, identifier in cases:
        require(kind in CASES and identifier in fixtures, "unknown fixture or fixture case category")
        item = fixtures[identifier]
        board, side = oracle.initial_board(), "B"
        for move in item["transcript"]:
            legal = oracle.legal_moves(board, side)
            if move != "pass" and not legal:
                # Tactics fixtures use placement-only notation in some examples.
                side = oracle.other(side)
                legal = oracle.legal_moves(board, side)
            if move == "pass":
                require(not legal and oracle.legal_moves(board, oracle.other(side)), "illegal fixture pass")
            else:
                require(move in legal, "illegal fixture placement")
                board = oracle.apply_move(board, side, move)
            side = oracle.other(side)
        require((board, side) == (item["board"].replace("/", ""), item["to_move"]), "fixture replay differs")
        require(oracle.legal_moves(board, side), "fixture must have a legal move")
        rows.append({"position_id": identifier, "board": board, "side": side, "empties": board.count("."),
                     "case": kind, "reason": item["reason"]})
    require(len({row["position_id"] for row in rows}) == len(rows), "duplicate fixture position")
    return rows


def analyze_position(row, settings):
    with seats.cli_session(settings) as seat:
        _, search, _ = seat.choose_v2(row["position_id"], row["board"], row["side"], SELECT, settings)
    return search


def compare_exact(selections, scores):
    values = {item["move"]: item["value"] for item in scores}
    best = max(values.values())
    result = {name: {"value": values[move], "optimal": best == values[move], "regret": best - values[move],
                     "missed_win": best > 0 >= values[move]} for name, move in selections.items()}
    delta = result["candidate"]["value"] - result["baseline"]["value"]
    result.update(value_change=delta, improved=delta > 0, worsened=delta < 0)
    return result


def compare_oracle(selections, estimates, gap):
    results = []
    for item in estimates:
        if item["status"] != "complete":
            results.append(item)
            continue
        value = ranking(item["table"], gap)
        ranks = {move: index for index, rank in enumerate(value["ranks"], 1) for move in rank["moves"]}
        results.append({"status": "complete", "selected": {name: {"rank": ranks[move],
                        "near_best": move in value["near_best"]} for name, move in selections.items()}})
    return results


def verify_terms(features, names, phase, weights):
    terms = features["terms"]
    require(features["phase"] == phase and len(terms) == len(names)
            and {term["name"] for term in terms} == set(names), "invalid feature trace terms or phase")
    for term in terms:
        name, value = term["name"], term["value"]
        require(type(value) is int and term["coefficient"] == weights[name], "invalid traced feature coefficient")
        contribution = value * weights[name]
        if name == "corner_control":
            # Rust divides signed integers toward zero.
            contribution = abs(contribution) // 30 * (-1 if contribution < 0 else 1)
        require(term["contribution"] == contribution, "invalid traced feature contribution")
    require(features["total"] == sum(term["contribution"] for term in terms), "invalid feature trace total")


def diagnostic_summary(positions, settings, profiles, analyses, reference, refs):
    require(len(refs) <= len(positions) if reference is not None else not refs,
            "diagnostic reference result count differs from its positions")
    result, exact = [], Counter()
    for index, (row, analysis) in enumerate(zip(positions, analyses, strict=True)):
        current = {"position_id": row["position_id"], "case": row["case"], "reason": row["reason"], "seats": {}}
        selected = {}
        for name, search in analysis.items():
            board, side = row["board"], row["side"]
            seats._validate_v2_analysis(search, settings[name], row["position_id"], board, side)
            legal = oracle.legal_moves(board, side)
            seats.select_v2_move(search, legal, SELECT, side, 60 - row["empties"])
            seats._validate_feature_trace(search, True)
            phase = (60 - row["empties"]) // 5 + 1
            weights = profiles[name]["rows"][phase - 1]
            trace = search["feature_trace"]
            require(trace["phase"] == phase, "invalid root feature trace phase")
            verify_terms(trace["board_features"], v2.model.FEATURES[:16], phase, weights)
            for item in trace["candidates"]:
                verify_terms(item["features"], v2.model.FEATURES[16:], phase, weights)
            selected[name] = search["selected_move"]
            depth = search["completed_depth"]
            # The advisor keeps depth across forced passes. Completed iterative
            # depths can evaluate leaves through the last completed placement depth.
            first = 61 - row["empties"]
            shallowest = min(60, first + 1)
            deepest = min(60, first + depth)
            current["seats"][name] = {"move": selected[name], "nodes": search["nodes"], "depth": depth,
                                      "root_phase": search["feature_trace"]["phase"],
                                      "completed_iteration_leaf_phases": None if search["exact"] else
                                      [(shallowest - 1) // 5 + 1, (deepest - 1) // 5 + 1]}
        require(set(selected) == {"candidate", "baseline"}, "diagnostic must contain both profiles")
        current["changed"] = selected["candidate"] != selected["baseline"]
        if reference is not None:
            if index >= len(refs):
                current["reference_status"] = "pending"
            else:
                evidence = refs[index]
                status = validate_reference_row(row, evidence, reference)["status"]
                current["reference_status"] = status
                if reference["kind"] == "exact" and status == "complete":
                    scores = compare_exact(selected, evidence["search"]["scores"])
                    current["exact_reference"] = scores
                    exact.update(complete=1, changed=current["changed"], improved=scores["improved"],
                                 worsened=scores["worsened"])
                    for name in selected:
                        for measure in ("optimal", "regret", "missed_win"):
                            exact[f"{name}_{measure}"] += scores[name][measure]
                elif reference["kind"] == "oracle":
                    current["oracle_estimates"] = compare_oracle(selected, evidence["estimates"],
                                                                 reference["settings"]["near_best_gap"])
        result.append(current)
    return {"positions": result, "exact": dict(exact), "changed": sum(item["changed"] for item in result)}


def diagnose(args):
    from strategic_trial import load_card

    modes = sum((args.reference is not None, bool(args.fixture), args.positions is not None))
    require(modes == 1, "choose one of --reference, --positions or --fixture")
    trial, _, records = load_card(args.card.resolve())
    inputs = trial["inputs"]
    cli = inputs["cli"]
    require(league.file_identity(Path(cli["path"])) == {key: cli[key] for key in ("path", "sha256")}
            and os.access(cli["path"], os.X_OK), "diagnostic CLI input changed")
    for name in ("baseline", "candidate"):
        item = inputs[name]
        require(v2.profile_identity(Path(item["path"])) == item, f"diagnostic {name} profile changed")
    reference, refs = None, []
    if args.reference is not None:
        with benchmark.exclusive_lock(args.reference):
            reference = load_reference(args.reference)
            refs = read_rows(args.reference, reference)
        require(reference["card_digest"] == trial["digest"], "reference was prepared for another card")
        check_sources(reference, records)
        positions = reference["positions"]
    elif args.fixture:
        positions = fixture_cases(args.fixtures, args.fixture)
    else:
        positions = select_cases(sources(records), load_cases(args.positions))
        check_positions(positions, "cases")
    settings = diagnostic_settings(trial)
    analyses = [{name: analyze_position(row, seat) for name, seat in settings.items()} for row in positions]
    profiles = {name: inputs[name]["normalized"] for name in settings}
    summary = diagnostic_summary(positions, settings, profiles, analyses, reference, refs)
    value = v2.sealed({"version": "strategic-trial-diagnosis-v1", "card_digest": trial["digest"],
                       "inputs": {name: inputs[name] for name in ("cli", "baseline", "candidate")},
                       "search": trial["settings"]["search"], "positions": positions, "analyses": analyses,
                       "reference": reference, "reference_results": refs, "summary": summary})
    with benchmark.exclusive_lock(args.output.resolve()):
        require(not any(path.name != ".lock" for path in args.output.iterdir()), "diagnostic output is already in use")
        benchmark.atomic_write(args.output / "diagnosis.json", value)
    return {"digest": value["digest"], **summary}


def verify_diagnosis(args):
    value = benchmark.read_canonical(args.output / "diagnosis.json")
    v2.unseal(value)
    require(value["version"] == "strategic-trial-diagnosis-v1", "unsupported diagnostic version")
    settings = diagnostic_settings({"inputs": value["inputs"], "settings": {"search": value["search"]}})
    profiles = {name: v2.model.profile_value(value["inputs"][name]["normalized"]) for name in settings}
    reference = value["reference"]
    if reference is not None:
        v2.unseal(reference)
        require(reference["card_digest"] == value["card_digest"] and reference["positions"] == value["positions"],
                "diagnostic reference identity differs")
    summary = diagnostic_summary(value["positions"], settings, profiles, value["analyses"],
                                 reference, value["reference_results"])
    require(summary == value["summary"], "diagnostic report differs from offline replay")
    return {"digest": value["digest"], **summary}


def register(subparsers):
    prepare = subparsers.add_parser("prepare-reference", help="freeze an exact or Oracle reference set")
    prepare.add_argument("--output", type=Path, required=True)
    prepare.add_argument("--card", type=Path, required=True)
    prepare.add_argument("--kind", choices=("exact", "oracle"), required=True)
    prepare.add_argument("--nodes", type=int)
    prepare.add_argument("--watchdog-seconds", type=int, required=True)
    prepare.add_argument("--min-empty", type=int, default=13)
    prepare.add_argument("--max-empty", type=int, default=13)
    prepare.add_argument("--positions-per-empty", type=int, default=1)
    prepare.add_argument("--positions", type=Path)
    prepare.add_argument("--oracle-runtime-receipt", type=Path)
    prepare.add_argument("--oracle-depth", type=int)
    prepare.add_argument("--oracle-check-depth", type=int)
    prepare.add_argument("--near-best-gap", type=int, default=2)
    prepare.set_defaults(handler=prepare_reference)
    run = subparsers.add_parser("run-reference", help="compute or resume a frozen reference set")
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--max-positions", type=int)
    run.add_argument("--progress-every", type=int, default=1)
    run.set_defaults(handler=run_reference)
    verify = subparsers.add_parser("verify-reference", help="verify reference checkpoints and report offline")
    verify.add_argument("--output", type=Path, required=True)
    verify.set_defaults(handler=verify_reference)
    analysis = subparsers.add_parser("diagnose", help="compare both profiles at saved reference or example positions")
    analysis.add_argument("--output", type=Path, required=True)
    analysis.add_argument("--card", type=Path, required=True)
    analysis.add_argument("--reference", type=Path)
    analysis.add_argument("--positions", type=Path)
    analysis.add_argument("--fixtures", type=Path, default=league.ROOT / "docs/references/reversi-ai-tactics-fixtures.json")
    analysis.add_argument("--fixture", nargs=2, metavar=("CASE", "ID"), action="append")
    analysis.set_defaults(handler=diagnose)
    verify = subparsers.add_parser("verify-diagnosis", help="rebuild a saved position diagnosis offline")
    verify.add_argument("--output", type=Path, required=True)
    verify.set_defaults(handler=verify_diagnosis)
