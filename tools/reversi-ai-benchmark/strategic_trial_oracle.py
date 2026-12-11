"""Resume and replay level-12 Oracle continuations of a Strategic trial card."""

from collections import defaultdict
from pathlib import Path
import subprocess

import strategic_ga_v2 as v2
import strategic_ga_v2_model as model
import strategic_ga_report as ga_report
import strategic_league as league

benchmark, oracle, report, seats, require = (
    league.benchmark, league.oracle, league.report, league.seats, league.require,
)
VERSION = "strategic-trial-oracle-v1"
STAGE = "oracle-continuation"
PROFILE = oracle.OracleProfile(STAGE, 25, (), 4, 12, legacy_level=12)
SWITCH_PLACEMENT = 15
SOURCES = (*v2.SOURCES, "tools/reversi-ai-benchmark/strategic_trial.py",
           "tools/reversi-ai-benchmark/strategic_trial_diagnostics.py",
           "tools/reversi-ai-benchmark/strategic_trial_oracle.py")


def seat_settings(identity, watchdog):
    require(report.integer(watchdog, 1), "Oracle watchdog must be a positive integer")
    require(oracle.PROFILES.setdefault(PROFILE.name, PROFILE) == PROFILE, "Oracle level 12 profile mismatch")
    return {
        "id": PROFILE.name,
        "kind": "oracle",
        "profile": oracle.profile_metadata(PROFILE),
        "argv": oracle.oracle_argv(Path(identity["binary"]["path"]), PROFILE, gtp=True),
        "cwd": identity["working_directory"],
        "watchdog_seconds": watchdog,
    }


def initialize_oracle(seat, opening):
    seats.initialize_gtp(seat, opening)
    rows = seat.command("showboard")
    require(len(rows) == 9 and rows[0].split() == ["=", *"abcdefgh"],
            "invalid Oracle board response at the handoff")
    cells = []
    for index, row in enumerate(rows[1:], 1):
        fields = row.split()
        require(len(fields) == 9 and fields[0] == str(index) and set(fields[1:]) <= {".", "X", "O"},
                "invalid Oracle board row at the handoff")
        cells.extend(fields[1:])
    board = "".join(cells).translate(str.maketrans("XO", "BW"))
    side = seat.command("gogui-rules_side_to_move")
    require(board == opening["board"] and side == [f"= {seats.gtp_color(opening['side'])}"],
            "Oracle board or side differs from the frozen handoff")


def selected_frames(frames, pairs_per_opening):
    require(report.integer(pairs_per_opening, 1) and pairs_per_opening <= 25,
            "Oracle pairs per opening must be in 1..25")
    groups = defaultdict(list)
    for frame in frames:
        groups[frame["pair_id"]].append(frame)
    selected = {kind: [] for kind in model.KINDS}
    for pair in groups.values():
        require(len(pair) == 2 and {game["candidate_side"] for game in pair} == {"B", "W"}
                and pair[0]["opening"] == pair[1]["opening"], "invalid trial color pair")
        selected[pair[0]["opening"]["kind"]].append(pair)

    require(all(len(pairs) >= pairs_per_opening for pairs in selected.values()),
            "trial has too few pairs for the Oracle continuation")
    return [game for kind in model.KINDS for pair in selected[kind][:pairs_per_opening] for game in pair]


def source_steps(frame, record):
    """Restore the saved game's complete decision sequence from the initial board."""
    opening = frame["opening"]
    board, side = oracle.initial_board(), "B"
    for move in opening["moves"]:
        if not oracle.legal_moves(board, side):
            yield {"board": board, "side": side, "move": "pass"}
            side = oracle.other(side)
        require(move in oracle.legal_moves(board, side), "invalid move in trial opening")
        yield {"board": board, "side": side, "move": move}
        board, side = oracle.apply_move(board, side, move), oracle.other(side)
    require((board, side) == (opening["board"], opening["side"]), "trial opening replay mismatch")
    yield from record["steps"]


def switch_state(frame, record, placement):
    board, side = oracle.initial_board(), "B"
    transcript, moves = [], []
    for step in source_steps(frame, record):
        require((board, side) == (step["board"], step["side"]), "trial decision replay mismatch")
        move = step["move"]
        transcript.append({"side": side, "move": move})
        if move != "pass":
            moves.append(move)
            board = oracle.apply_move(board, side, move)
        side = oracle.other(side)
        if len(moves) == placement:
            break

    terminal = not oracle.legal_moves(board, "B") and not oracle.legal_moves(board, "W")
    reason = ("ended-before-switch" if len(moves) < placement else
              "ended-at-switch" if terminal else None)
    return {
        "source_game": frame["id"],
        "source_game_digest": record["digest"],
        "transcript": transcript,
        "position": {"board": board, "side": side, "moves": moves},
        "exclusion": reason,
    }


def schedule(frames, records, pairs_per_opening, placement):
    require(report.integer(placement, 1) and placement <= 60, "switch placement must be in 1..60")
    selection = selected_frames(frames, pairs_per_opening)
    require(all(frame["id"] in records for frame in selection),
            "selected trial color pairs must be complete before Oracle preparation")
    return selection, [switch_state(frame, records[frame["id"]], placement) for frame in selection]


def continuation_game(frame, switch, seat):
    return {
        "id": frame["id"],
        "candidate_side": frame["candidate_side"],
        "opening": switch["position"],
        "seats": {color: seat for color in "BW"},
    }


def prepare(args):
    from strategic_trial import load_card

    output, source = args.output.resolve(), args.trial.resolve(strict=True)
    require(output != source and not output.is_relative_to(source) and not source.is_relative_to(output),
            "trial and Oracle continuation need separate output directories")
    trial, frames, records = load_card(source)
    _, switches = schedule(frames, records, args.pairs_per_opening, args.switch_placement)
    identity = seats.oracle_identity(args.oracle_receipt)
    seat = seat_settings(identity, args.watchdog_seconds)
    manifest = benchmark.sealed({
        "version": VERSION,
        "score_contract": benchmark.SCORE_CONTRACT,
        "output": str(output),
        "trial": {"path": str(source), "digest": trial["digest"]},
        "producer": league.source_identity(SOURCES),
        "watchdog_seconds": args.watchdog_seconds,
        "oracle": identity,
        "seat": seat,
        "pairs_per_opening": args.pairs_per_opening,
        "switch_placement": args.switch_placement,
        "switches": switches,
        "total_games": sum(switch["exclusion"] is None for switch in switches),
    }, "digest")
    with benchmark.exclusive_lock(output):
        require(not any(path.name != ".lock" for path in output.iterdir()), "output is already in use")
        benchmark.atomic_write(output / "manifest.json", manifest)
    return {"status": "prepared", "manifest_digest": manifest["digest"], "total_games": manifest["total_games"]}


def read_manifest(output):
    manifest = benchmark.read_canonical(output / "manifest.json")
    require(manifest == benchmark.sealed(manifest, "digest")
            and manifest["version"] == VERSION and manifest["score_contract"] == benchmark.SCORE_CONTRACT
            and report.integer(manifest["total_games"]),
            "invalid Oracle continuation manifest")
    producer = manifest.get("producer")
    if producer is not None:
        require(set(producer["files"]) == set(SOURCES)
                and league.source_identity(SOURCES) == {key: producer[key] for key in ("files", "sha256")},
                "Oracle continuation implementation source changed")
    return manifest


def load(output, manifest):
    from strategic_trial import load_card

    source = Path(manifest["trial"]["path"]).resolve(strict=True)
    trial, frames, original = load_card(source)
    require(trial["digest"] == manifest["trial"]["digest"], "source trial digest mismatch")
    frames, switches = schedule(frames, original, manifest["pairs_per_opening"], manifest["switch_placement"])
    require(switches == manifest["switches"], "source trial handoff or transcript changed")
    seat = seat_settings(manifest["oracle"], manifest["watchdog_seconds"])
    require(seat == manifest["seat"], "frozen Oracle seat settings differ")
    games = [continuation_game(frame, switch, seat) for frame, switch in zip(frames, switches, strict=True)
             if switch["exclusion"] is None]
    require(len(games) == manifest["total_games"], "Oracle game count differs from its manifest")

    files = {path.stem: path for path in (output / "games").glob("*.json")}
    completed = {}
    for game in games:
        identifier = game["id"]
        path = files.pop(identifier, None)
        if path is None:
            break
        record = benchmark.read_canonical(path)
        require(record.pop("manifest_digest", None) == manifest["digest"],
                f"{identifier}: Oracle game belongs to a different manifest")
        report.verify_game(game, record)
        completed[identifier] = record
    require(not files, "unexpected game ID or missing game in the saved Oracle continuation prefix")
    return frames, original, games, completed


def candidate_disc_margin(board, color):
    return board.count(color) - board.count(oracle.other(color))


def mean(values):
    return sum(values) / len(values) if values else None


def placed_moves(steps, color):
    played = {}
    for step in steps:
        move = step["move"]
        if move != "pass":
            before = step["board"]
            after = oracle.apply_move(before, step["side"], move)
            played[61 - before.count(".")] = {
                "board": before, "side": step["side"], "move": move,
                "disc_margin_shift": candidate_disc_margin(after, color) - candidate_disc_margin(before, color),
            }
    return played


def reversal(frame, strategic, continuation, switch):
    strategic_suffix = list(source_steps(frame, strategic))[len(switch["transcript"]):]
    oracle_suffix = continuation["steps"]
    different = None
    for old, new in zip(strategic_suffix, oracle_suffix):
        if old["move"] != new["move"]:
            different = {
                "board": new["board"], "side": new["side"], "empty_squares": new["board"].count("."),
                "strategic_move": old["move"], "oracle_move": new["move"],
            }
            break
    color = frame["candidate_side"]
    strategic_moves, oracle_moves = placed_moves(strategic_suffix, color), placed_moves(oracle_suffix, color)
    shared_placements = sorted(strategic_moves.keys() & oracle_moves.keys())
    gap_shifts = [(oracle_moves[n]["disc_margin_shift"] - strategic_moves[n]["disc_margin_shift"], n)
                  for n in shared_placements]
    swing = None
    if gap_shifts:
        change, placement = max(gap_shifts, key=lambda item: abs(item[0]))
        swing = {"placement": placement, "disc_margin_gap_shift": change,
                 "strategic": strategic_moves[placement], "oracle": oracle_moves[placement]}
    return {
        "game": frame["id"],
        "opening": frame["opening"]["kind"],
        "candidate_side": color,
        "strategic_result": strategic["result"]["candidate_result"],
        "oracle_result": continuation["result"]["candidate_result"],
        "strategic_disc_margin": candidate_disc_margin(strategic["result"]["terminal_board"], color),
        "oracle_disc_margin": candidate_disc_margin(continuation["result"]["terminal_board"], color),
        "first_divergence": different,
        "largest_common_placement_margin_swing": swing,
    }


def summarize(manifest, frames, original, completed, failures):
    pairs = model._paired_games(frames, completed)
    common = [frame for kind in model.KINDS for pair in pairs[kind].values() for frame in pair]
    original_common = {frame["id"]: original[frame["id"]] for frame in common}
    rates = {kind: [] for kind in model.KINDS}
    discs = {kind: {"strategic": [], "oracle": []} for kind in model.KINDS}
    reverse = []
    switches = {switch["source_game"]: switch for switch in manifest["switches"]}
    for kind in model.KINDS:
        for pair in pairs[kind].values():
            old_points, new_points, old_margin, new_margin = [], [], [], []
            for frame in pair:
                identifier = frame["id"]
                color = frame["candidate_side"]
                old, new = original[identifier]["result"], completed[identifier]["result"]
                old_points.append(model.POINTS[old["candidate_result"]] / 2)
                new_points.append(model.POINTS[new["candidate_result"]] / 2)
                old_margin.append(candidate_disc_margin(old["terminal_board"], color))
                new_margin.append(candidate_disc_margin(new["terminal_board"], color))
                if {old["candidate_result"], new["candidate_result"]} == {"W", "L"}:
                    reverse.append(reversal(frame, original[identifier], completed[identifier], switches[identifier]))
            rates[kind].append((mean(new_points) - mean(old_points), mean(new_margin) - mean(old_margin)))
            discs[kind]["strategic"].extend(old_margin)
            discs[kind]["oracle"].extend(new_margin)
    intervals = model._bootstrap_rates(rates, model.COMPARISON_SEED)
    changes = {}
    for kind in model.KINDS:
        interval = intervals[kind]
        changes[kind] = {
            "pairs": len(rates[kind]),
            "strategic_mean_disc_margin": mean(discs[kind]["strategic"]),
            "oracle_mean_disc_margin": mean(discs[kind]["oracle"]),
            "point_rate_difference": mean([row[0] for row in rates[kind]]),
            "point_rate_difference_interval_95": interval[0] if interval else None,
            "disc_margin_difference": mean([row[1] for row in rates[kind]]),
            "disc_margin_difference_interval_95": interval[1] if interval else None,
        }
    both_kinds = all(rates.values())
    changes["combined"] = {
        field: (mean([changes[kind][field] for kind in model.KINDS]) if both_kinds else None)
        for field in ("strategic_mean_disc_margin", "oracle_mean_disc_margin",
                      "point_rate_difference", "disc_margin_difference")
    }
    for index, name in enumerate(("point_rate_difference_interval_95", "disc_margin_difference_interval_95")):
        changes["combined"][name] = intervals["combined"][index] if intervals["combined"] else None

    excluded = [{"game": switch["source_game"], "reason": switch["exclusion"],
                 "strategic_result": original[switch["source_game"]]["result"]}
                for switch in manifest["switches"] if switch["exclusion"] is not None]
    reverse.sort(key=lambda game: -abs(game["oracle_disc_margin"] - game["strategic_disc_margin"]))
    return benchmark.sealed({
        "version": VERSION,
        "manifest_digest": manifest["digest"],
        "status": "completed" if len(completed) == manifest["total_games"] else "paused",
        "total_games": manifest["total_games"],
        "saved_games": len(completed),
        "excluded_games": excluded,
        "source_only_pairs": len(frames) // 2 - len(common) // 2,
        "oracle_only_pairs": 0,
        "oracle_incomplete_color_pairs": sum(
            sum(frame["id"] in completed for frame in selection) == 1
            for selection in ga_report._group_games(frames, lambda frame: frame["pair_id"]).values()
        ),
        "strategic": model.performance(frames, original_common),
        "oracle": model.performance(frames, completed),
        "paired_differences": changes,
        "reversal_count": len(reverse),
        "representative_reversals": reverse[:5],
        "oracle_response_elapsed_ns": sum(step["decision_elapsed_ns"] or 0
                                          for record in completed.values() for step in record["steps"]),
        "failures": failures,
        "game_digests": {identifier: game["digest"] for identifier, game in completed.items()},
    }, "digest")


def failure_events(output, manifest, games, saved_count):
    path = output / "failures.json"
    if not path.exists():
        return []
    saved = benchmark.read_canonical(path)
    require(saved == benchmark.sealed(saved, "digest") and saved["manifest_digest"] == manifest["digest"],
            "Oracle failure log belongs to a different manifest")
    valid = {game["id"] for game in games[:saved_count + 1]}
    require(all(set(row) == {"game", "error"} and row["game"] in valid
                and isinstance(row["error"], str) and row["error"] for row in saved["events"]),
            "invalid Oracle continuation failure event")
    return saved["events"]


def report_state(output, manifest, frames, original, completed, failures, *, write):
    result = summarize(manifest, frames, original, completed, failures)
    path = output / "report.json"
    if path.exists():
        require(result["status"] == "completed" and benchmark.read_canonical(path) == result,
                "saved Oracle continuation report differs from replay")
    elif result["status"] == "completed":
        require(write, "completed Oracle continuation is missing its report")
        benchmark.atomic_write(path, result)
    return result


def run(args):
    from strategic_trial import Progress

    output = args.output.resolve(strict=True)
    require(report.integer(args.progress_every, 1), "progress interval must be positive")
    require(args.max_games is None or report.integer(args.max_games, 1), "game limit must be positive")
    with benchmark.exclusive_lock(output):
        progress = Progress(STAGE, args.progress_every, 0, 0)
        try:
            manifest = read_manifest(output)
            progress.total = manifest["total_games"]
            frames, original, games, completed = load(output, manifest)
            progress.done = len(completed)
            failures = failure_events(output, manifest, games, len(completed))
            require(str(output) == manifest["output"], "frozen Oracle execution output path differs")
            progress.emit("started")
            if (output / "report.json").exists():
                result = report_state(output, manifest, frames, original, completed, failures, write=False)
            else:
                identity = manifest["oracle"]
                require(seats.oracle_identity(Path(identity["receipt"]["path"])) == identity, "Oracle input changed")
                for game in games:
                    identifier = game["id"]
                    if identifier in completed:
                        continue
                    if args.max_games is not None and progress.new_units >= args.max_games:
                        break
                    try:
                        steps = seats.play_game(game, initialize_oracle=initialize_oracle)
                        record = report.seal_game(game, steps)
                    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                        failures.append({"game": identifier, "error": str(error)})
                        benchmark.atomic_write(output / "failures.json", benchmark.sealed({
                            "manifest_digest": manifest["digest"], "events": failures,
                        }, "digest"))
                        raise
                    benchmark.atomic_write(output / "games" / f"{identifier}.json",
                                           dict(record, manifest_digest=manifest["digest"]))
                    completed[identifier] = record
                    progress.saved()
                result = report_state(output, manifest, frames, original, completed, failures, write=True)
        except (Exception, KeyboardInterrupt):
            progress.emit("failed")
            raise
        progress.emit(result["status"])
        return result


def verify(args):
    output = args.output.resolve(strict=True)
    with benchmark.exclusive_lock(output):
        manifest = read_manifest(output)
        frames, original, games, completed = load(output, manifest)
        failures = failure_events(output, manifest, games, len(completed))
        return report_state(output, manifest, frames, original, completed, failures, write=False)


def register(subparsers):
    planner = subparsers.add_parser("oracle-prepare", help="freeze level-12 Oracle handoffs")
    planner.add_argument("--trial", type=Path, required=True)
    planner.add_argument("--output", type=Path, required=True)
    planner.add_argument("--oracle-receipt", type=Path, required=True)
    planner.add_argument("--pairs-per-opening", type=int, default=5)
    planner.add_argument("--switch-placement", type=int, default=SWITCH_PLACEMENT)
    planner.add_argument("--watchdog-seconds", type=int, default=120)
    planner.set_defaults(handler=prepare)
    runner = subparsers.add_parser("oracle-run", help="run or resume Oracle continuations")
    runner.add_argument("--output", type=Path, required=True)
    runner.add_argument("--max-games", type=int)
    runner.add_argument("--progress-every", type=int, default=16)
    runner.set_defaults(handler=run)
    verifier = subparsers.add_parser("oracle-verify", help="verify Oracle continuations without engines")
    verifier.add_argument("--output", type=Path, required=True)
    verifier.set_defaults(handler=verify)
