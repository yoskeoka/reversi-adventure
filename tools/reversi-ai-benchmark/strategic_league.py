#!/usr/bin/env python3
"""Freeze, run, resume, and verify Strategic evaluator league experiments."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import whole_game as benchmark

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/reversi-ai-training"))
import training
import strategic_league_report as report
import strategic_league_seats as seats

oracle = benchmark.oracle
require = benchmark.require
VERSION = "strategic-league-v1"
BASELINE = ROOT / "models/strategic/baseline-v1.json"
TRAINED = ROOT / "models/trained/0019-20261020-02.json"
XOT = ROOT / "rust/reversi-engine/data/xot/openingslarge.txt"
FEATURES = ("corner_control", "stability", "mobility", "edge_control", "parity", "piece_count")
PROJECT_OPPONENTS = ("strategic", "novice", "trained")
ORACLE_OPPONENTS = ("strong-engine-hcap-v1", "oracle-0018-acceptance-v1")
COMPARISONS = ("fixed", "practical")
SOURCES = (
    "tools/reversi-ai-benchmark/strategic_league.py",
    "tools/reversi-ai-benchmark/strategic_league_report.py",
    "tools/reversi-ai-benchmark/strategic_league_seats.py",
    "tools/reversi-ai-benchmark/whole_game.py",
    "tools/reversi-ai-oracle/oracle.py",
    "tools/reversi-ai-training/training.py",
    "tools/reversi-ai-training/reinforcement.py",
    "tools/reversi-ai-playground/server/session.mjs",
    "tools/reversi-ai-playground/web/src/main.ts",
)


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    value = dict(pairs)
    require(len(value) == len(pairs), "duplicate JSON field")
    return value


def profile_value(value: dict) -> dict:
    require(isinstance(value, dict) and set(value) == {"version", "rows"}
            and type(value["version"]) is int and value["version"] == 1
            and isinstance(value["rows"], list) and len(value["rows"]) == 60,
            "Strategic profile requires version 1 and 60 rows")
    ordered = {}
    for row in value["rows"]:
        require(isinstance(row, dict) and set(row) == {"move", *FEATURES},
                "invalid Strategic profile row fields")
        move = training.require_int(row["move"], "move", 1, 60)
        require(move not in ordered, f"duplicate Strategic profile move {move}")
        for name in FEATURES:
            training.require_int(row[name], name, -10_000, 10_000)
        ordered[move] = row
    return {"version": 1, "rows": [ordered[move] for move in range(1, 61)]}


def file_identity(path: Path) -> dict:
    path = path.resolve(strict=True)
    require(path.is_file(), f"expected file: {path}")
    return {"path": str(path), "sha256": benchmark.digest(path)}


def profile_identity(path: Path) -> dict:
    path = path.resolve(strict=True)
    raw = path.read_bytes()
    normalized = profile_value(json.loads(raw, object_pairs_hook=unique_object))
    return {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
            "normalized": normalized, "normalized_sha256": training.digest(normalized)}


def transform_move(move: str, symmetry: int) -> str:
    square = training.transform((int(move[1]) - 1) * 8 + ord(move[0]) - ord("a"), symmetry)
    row, col = divmod(square, 8)
    return f"{chr(ord('a') + col)}{row + 1}"


def opening(kind: str, split: str, line_id: int | None, notation: str, symmetry: int) -> dict:
    require(kind == "standard" and notation == "" or
            kind == "xot" and re.fullmatch(r"(?:[a-h][1-8]){8}", notation) is not None,
            "invalid opening notation")
    board, side = oracle.initial_board(), "B"
    moves = [transform_move(notation[i:i + 2], symmetry) for i in range(0, len(notation), 2)]
    for move in moves:
        require(move in oracle.legal_moves(board, side), f"illegal XOT prefix move: {move}")
        board, side = oracle.apply_move(board, side, move), oracle.other(side)
    require(bool(oracle.legal_moves(board, side)), "opening ends without a legal placement")
    return {"kind": kind, "split": split, "line_id": line_id, "notation": notation,
            "transform": symmetry, "moves": moves, "board": board, "side": side,
            "key": training.canonical_position_key(board, side)}


def select_xot(path: Path, options: dict) -> list[dict]:
    rows = path.read_text(encoding="ascii").splitlines()
    counts = options["tuning_count"], options["decision_count"]
    count = sum(counts)
    require(count <= len(rows), "XOT corpus is too small for the requested split")
    order = sorted(range(len(rows)), key=lambda index: (
        hashlib.sha256(f"strategic-league-xot-v1:{options['seed']}:{index}".encode("ascii")).digest(), index))
    selected, keys = [], set()
    for index in order:
        split = "tuning" if len(selected) < counts[0] else "decision"
        item = opening("xot", split, index, rows[index], 0)
        if item["key"] not in keys:
            selected.append(item)
            keys.add(item["key"])
        if len(selected) == count:
            return selected
    raise benchmark.BenchmarkError("insufficient independent XOT openings")


def selected_openings(allocation: list[dict], options: dict) -> list[dict]:
    result = [opening("standard", "reference", None, "", 0)]
    for base in allocation:
        if options["split"] not in ("all", base["split"]):
            continue
        concrete = set()
        for symmetry in options["transforms"]:
            item = opening("xot", base["split"], base["line_id"], base["notation"], symmetry)
            identity = item["board"], item["side"]
            if identity not in concrete:
                result.append(item)
                concrete.add(identity)
    return result


def game_table(options: dict, inputs: dict, search: dict, openings: list[dict]) -> list[dict]:
    games = []
    for comparison in options["comparisons"]:
        opponents = PROJECT_OPPONENTS + (ORACLE_OPPONENTS if comparison == "practical" else ())
        candidate = seats.seat_settings(comparison, "candidate", inputs, search)
        for opponent in opponents:
            challenger = seats.seat_settings(comparison, opponent, inputs, search)
            for start in openings:
                label = "standard" if start["kind"] == "standard" else f"xot-{start['line_id']}-{start['transform']}"
                for color in "BW":
                    games.append({"id": f"{comparison}-{opponent}-{label}-{color.lower()}",
                                  "comparison": comparison, "opponent": opponent,
                                  "candidate_side": color, "opening": start,
                                  "seats": {color: candidate, oracle.other(color): challenger}})
    return games


def reference_table(options: dict, inputs: dict, search: dict, openings: list[dict]) -> tuple[dict, list[dict]]:
    if not options["regret"]:
        return {}, []
    baseline_inputs = dict(inputs, profile=inputs["baseline"])
    return {
        "baseline": seats.seat_settings("fixed", "candidate", baseline_inputs, search),
        "strategic": seats.seat_settings("fixed", "strategic", inputs, search),
        "oracle": seats.seat_settings("practical", ORACLE_OPPONENTS[0], inputs, search),
    }, report.reference_positions(openings)


def source_identity(sources: tuple[str, ...] = SOURCES) -> dict:
    files = {name: benchmark.digest(ROOT / name) for name in sources}
    return {"files": files, "sha256": training.digest(files)}


def source_commit() -> str:
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def host_identity() -> dict:
    return {"node": socket.gethostname(), "system": platform.platform(), "machine": platform.machine()}


def runtime_inputs(args: argparse.Namespace, oracle_required: bool, regret: bool) -> dict:
    require(not oracle_required or args.oracle_runtime_receipt is not None, "this comparison requires --oracle-runtime-receipt")
    cli = file_identity(args.cli)
    require(os.access(cli["path"], os.X_OK), "CLI is not executable")
    cli["source_commit"] = args.cli_source_commit
    return {"cli": cli, "profile": profile_identity(args.profile), "trained": seats.trained_identity(args.trained),
            "oracle": seats.oracle_identity(args.oracle_runtime_receipt) if oracle_required else None,
            "baseline": profile_identity(BASELINE) if regret else None,
            "xot": dict(file_identity(XOT), list="large", version="original-large-v1")}


def prepare(args: argparse.Namespace) -> dict:
    options = {
        "seed": args.seed, "tuning_count": args.tuning_count, "decision_count": args.decision_count,
        "split": args.split or ("all" if args.smoke else None),
        "transforms": sorted({0, *args.transform}),
        "comparisons": list(COMPARISONS) if args.comparison == "both" else [args.comparison],
        "regret": args.regret or args.smoke,
    }
    require(options["split"] is not None, "select --split tuning or --split decision")
    require(args.smoke or options["split"] != "all", "both splits in one run are reserved for smoke")
    needs_tuning = options["split"] == "decision" and not args.smoke
    require(needs_tuning == (args.tuning_manifest is not None),
            "use --tuning-manifest for a production decision run")
    require(not args.smoke or (args.tuning_count, args.decision_count) == (1, 2),
            "smoke requires one tuning and two decision XOT starts")
    search = seats.search_settings(args.smoke, args.depth, args.exact, args.nodes, args.watchdog_seconds)
    needs_oracle = "practical" in options["comparisons"] or options["regret"]
    with benchmark.exclusive_lock(args.output):
        require(not any(path.name != ".lock" for path in args.output.iterdir()), "output is already in use")
        inputs = runtime_inputs(args, needs_oracle, options["regret"])
        allocation = select_xot(XOT, options)
        tuning_digest = None
        if needs_tuning:
            tuning = benchmark.read_canonical(args.tuning_manifest)
            validate_manifest(tuning)
            tuning_options = tuning["options"]
            require(tuning_options["split"] == "tuning" and not tuning["search"]["smoke"]
                    and all(options[key] == tuning_options[key] for key in
                            ("seed", "tuning_count", "decision_count", "transforms"))
                    and tuning["inputs"]["xot"]["sha256"] == inputs["xot"]["sha256"]
                    and tuning["allocation"] == allocation, "decision opening allocation differs from tuning")
            tuning_digest = tuning["digest"]
        openings = selected_openings(allocation, options)
        reference_seats, reference_positions = reference_table(options, inputs, search, openings)
        manifest = {
            "version": VERSION, "score_contract": training.SCORE_CONTRACT,
            "options": options, "search": search, "inputs": inputs, "allocation": allocation,
            "games": game_table(options, inputs, search, openings), "reference_seats": reference_seats,
            "reference_positions": reference_positions, "host": host_identity(),
            "tuning_manifest_digest": tuning_digest,
            "producer": dict(source_identity(), commit=source_commit()),
        }
        manifest["digest"] = training.digest(manifest)
        validate_manifest(manifest)
        benchmark.atomic_write(args.output / "manifest.json", manifest)
    return {"stage": "prepared", "manifest_digest": manifest["digest"], "total": len(manifest["games"])}


def validate_manifest(manifest: dict) -> None:
    body = dict(manifest)
    digest = body.pop("digest", None)
    require(digest == training.digest(body), "manifest digest mismatch")
    require(body["version"] == VERSION and body["score_contract"] == training.SCORE_CONTRACT, "unsupported league manifest")
    options, inputs, search = body["options"], body["inputs"], body["search"]
    require(options["split"] in ("all", "tuning", "decision")
            and options["comparisons"] in ([*COMPARISONS], ["fixed"], ["practical"])
            and options["transforms"] == sorted({0, *options["transforms"]})
            and set(options["transforms"]) <= {0, 2, 6, 7}, "invalid league table options")
    checked_search = seats.search_settings(search["smoke"], search["depth"], search["exact"],
                                           search["nodes"], search["watchdog_seconds"])
    require(checked_search == search, "invalid frozen search inputs")
    tuning_digest = body["tuning_manifest_digest"]
    if options["split"] == "decision" and not search["smoke"]:
        require(isinstance(tuning_digest, str) and re.fullmatch(r"[0-9a-f]{64}", tuning_digest),
                "missing source tuning manifest digest")
    else:
        require(tuning_digest is None, "unexpected source tuning manifest digest")
    training.require_int(options["seed"], "seed")
    require(type(options["regret"]) is bool and (search["smoke"] or options["split"] != "all"),
            "invalid split or regret settings")
    counts = [training.require_int(options[f"{split}_count"], f"{split}_count", 1) for split in ("tuning", "decision")]
    allocation = body["allocation"]
    require(len(allocation) == sum(counts), "XOT split size mismatch")
    keys, line_ids = set(), set()
    for index, row in enumerate(allocation):
        line_id = training.require_int(row["line_id"], "line_id", 0)
        split = "tuning" if index < counts[0] else "decision"
        require(row == opening("xot", split, line_id, row["notation"], 0)
                and row["key"] not in keys and line_id not in line_ids, "XOT allocation mismatch or symmetry overlap")
        keys.add(row["key"])
        line_ids.add(line_id)
    for name in ("profile", "baseline"):
        item = inputs[name]
        if item is not None:
            normalized = profile_value(item["normalized"])
            require(item["normalized"] == normalized and item["normalized_sha256"] == training.digest(normalized),
                    f"{name} normalized digest mismatch")
    openings = selected_openings(allocation, options)
    require(body["games"] == game_table(options, inputs, search, openings), "game table or seat settings mismatch")
    reference_seats, reference_positions = reference_table(options, inputs, search, openings)
    require(body["reference_seats"] == reference_seats and body["reference_positions"] == reference_positions,
            "regret reference settings mismatch")
    require(body["producer"]["sha256"] == training.digest(body["producer"]["files"]), "source digest mismatch")


def verify_runtime_inputs(manifest: dict, sources: tuple[str, ...] = SOURCES) -> None:
    inputs = manifest["inputs"]
    require(host_identity() == manifest["host"], "execution host differs from prepared host")
    recorded_sources = manifest["producer"]
    require(source_identity(sources) == {key: recorded_sources[key] for key in ("files", "sha256")},
            "league implementation source changed")
    for name in ("cli", "xot"):
        item = inputs[name]
        require(file_identity(Path(item["path"])) == {key: item[key] for key in ("path", "sha256")}, f"{name} input changed")
    require(os.access(inputs["cli"]["path"], os.X_OK), "CLI is not executable")
    for name in ("profile", "baseline"):
        item = inputs.get(name)
        if item is not None:
            require(profile_identity(Path(item["path"])) == item, f"{name} input changed")
    require(seats.trained_identity(Path(inputs["trained"]["path"])) == inputs["trained"], "Trained input changed")
    if inputs["oracle"] is not None:
        item = inputs["oracle"]
        require(seats.oracle_identity(Path(item["receipt"]["path"])) == item, "Oracle input changed")


def verify_runtime(manifest: dict) -> None:
    verify_runtime_inputs(manifest)
    require(select_xot(Path(manifest["inputs"]["xot"]["path"]), manifest["options"]) == manifest["allocation"],
            "XOT selection changed")


class Progress:
    def __init__(self, every: int):
        self.started = time.monotonic()
        self.every = every
        self.total = self.done = 0

    def emit(self, fields: str) -> None:
        elapsed = int(time.monotonic() - self.started)
        minutes, seconds = divmod(elapsed, 60)
        hours, minutes = divmod(minutes, 60)
        days, hours = divmod(hours, 24)
        if days:
            duration = f"{days}d{hours:02}h{minutes:02}m{seconds:02}s"
        elif hours:
            duration = f"{hours}h{minutes:02}m{seconds:02}s"
        elif minutes:
            duration = f"{minutes}m{seconds:02}s"
        else:
            duration = f"{seconds}s"
        print(f"progress strategic-league {fields} done={self.done} total={self.total} "
              f"elapsed_seconds={elapsed} elapsed={duration}", file=sys.stderr, flush=True)

    def stage(self, stage: str, status: str) -> None:
        self.emit(f"stage={stage} status={status}")

    def game(self, game: dict, new_count: int) -> None:
        if new_count % self.every == 0 or self.done == self.total:
            self.emit(f"stage=games game={game['id']} opponent={game['opponent']} opening={game['opening']['kind']}")


def game_path(output: Path, game: dict) -> Path:
    return output / "games" / (game["id"] + ".json")


def read_games(output: Path, manifest: dict, progress: Progress | None = None) -> dict:
    records = {}
    stored = set((output / "games").glob("*.json"))
    for game in manifest["games"]:
        path = game_path(output, game)
        if path not in stored:
            break
        record = benchmark.read_canonical(path)
        require(record["manifest_digest"] == manifest["digest"], f"game belongs to another manifest: {game['id']}")
        report.verify_game(game, {key: value for key, value in record.items() if key != "manifest_digest"})
        records[game["id"]] = record
        stored.remove(path)
        if progress is not None:
            progress.done = len(records)
    require(not stored, "unexpected game ID or missing game in saved prefix")
    return records


def make_report(manifest: dict, records: dict, evidence: object) -> dict:
    require(len(records) == len(manifest["games"]), "incomplete league")
    regret = report.verify_regret(manifest, evidence) if manifest["reference_seats"] else None
    require(manifest["reference_seats"] or evidence is None, "unexpected regret evidence")
    result = {"version": VERSION, "manifest_digest": manifest["digest"], "games": len(records),
              "statistics": report.summarize(manifest, records), "regret": regret, "regret_evidence": evidence}
    result["digest"] = training.digest(result)
    return result


def verify_output(output: Path) -> dict:
    with benchmark.exclusive_lock(output):
        manifest = benchmark.read_canonical(output / "manifest.json")
        validate_manifest(manifest)
        records = read_games(output, manifest)
        require(len(records) == len(manifest["games"]), "incomplete league")
        saved = benchmark.read_canonical(output / "report.json")
        result = make_report(manifest, records, saved["regret_evidence"])
        require(saved == result, "report digest or replayed statistics mismatch")
        return result


def run(args: argparse.Namespace) -> dict:
    progress, stage = Progress(args.progress_every), "validate"
    with benchmark.exclusive_lock(args.output):
        try:
            manifest = benchmark.read_canonical(args.output / "manifest.json")
            progress.total = len(manifest["games"])
            progress.stage(stage, "started")
            validate_manifest(manifest)
            records = read_games(args.output, manifest, progress)
            verify_runtime(manifest)
            progress.stage(stage, "completed")
            stage = "games"
            progress.stage(stage, "started")
            remaining = manifest["games"][progress.done:]
            for new_count, game in enumerate(remaining[:args.max_games], 1):
                record = report.seal_game(game, seats.play_game(game))
                report.verify_game(game, record)
                record["manifest_digest"] = manifest["digest"]
                benchmark.atomic_write(game_path(args.output, game), record)
                records[game["id"]] = record
                progress.done += 1
                progress.game(game, new_count)
            progress.stage(stage, "completed")
            if progress.done != progress.total:
                return {"stage": "partial", "done": progress.done, "total": progress.total}
            stage = "report"
            progress.stage(stage, "started")
            if (args.output / "report.json").exists():
                saved = benchmark.read_canonical(args.output / "report.json")
                result = make_report(manifest, records, saved["regret_evidence"])
                require(result == saved, "saved report differs from replayed report")
            else:
                evidence = report.build_regret(manifest) if manifest["reference_seats"] else None
                result = make_report(manifest, records, evidence)
                benchmark.atomic_write(args.output / "report.json", result)
            progress.stage(stage, "completed")
            return result
        except (Exception, KeyboardInterrupt):
            progress.stage(stage, "failed")
            raise


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description=__doc__)
    sub = command.add_subparsers(dest="action", required=True)
    plan = sub.add_parser("prepare", help="freeze inputs and the ordered game table")
    plan.add_argument("--output", type=Path, required=True)
    plan.add_argument("--cli", type=Path, required=True)
    plan.add_argument("--cli-source-commit", help="optional operator claim of the CLI build commit")
    plan.add_argument("--profile", type=Path, required=True)
    plan.add_argument("--trained", type=Path, default=TRAINED)
    plan.add_argument("--oracle-runtime-receipt", type=Path)
    plan.add_argument("--seed", type=int, required=True)
    plan.add_argument("--tuning-count", type=training.positive_interval, required=True)
    plan.add_argument("--decision-count", type=training.positive_interval, required=True)
    plan.add_argument("--split", choices=("tuning", "decision", "all"))
    plan.add_argument("--tuning-manifest", type=Path, help="source opening allocation for a production decision run")
    plan.add_argument("--comparison", choices=(*COMPARISONS, "both"), default="both")
    plan.add_argument("--transform", type=int, choices=(2, 6, 7), action="append", default=[])
    plan.add_argument("--depth", type=training.positive_interval)
    plan.add_argument("--exact", type=int)
    plan.add_argument("--nodes", type=training.positive_interval)
    plan.add_argument("--watchdog-seconds", type=training.positive_interval)
    plan.add_argument("--smoke", action="store_true", help="use the bounded shallow test settings")
    plan.add_argument("--regret", action="store_true", help="verify baseline equivalence using common Oracle values")
    play = sub.add_parser("run", help="play, checkpoint, and report; resume a saved prefix")
    play.add_argument("--output", type=Path, required=True)
    play.add_argument("--progress-every", type=training.positive_interval, default=1)
    play.add_argument("--max-games", type=training.positive_interval)
    verify = sub.add_parser("verify", help="replay a complete run offline")
    verify.add_argument("--output", type=Path, required=True)
    return command


def main() -> int:
    args = parser().parse_args()
    try:
        if args.action == "prepare":
            result = prepare(args)
        elif args.action == "run":
            result = run(args)
        else:
            result = verify_output(args.output)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"strategic-league: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("strategic-league: interrupted", file=sys.stderr)
        return 130
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
