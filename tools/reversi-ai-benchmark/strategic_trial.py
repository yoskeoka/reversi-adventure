#!/usr/bin/env python3
"""Prepare, resume, and verify bounded Strategic feature comparisons."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import strategic_ga_v2 as v2
import strategic_ga_v2_model as model
import strategic_league as league
import strategic_trial_diagnostics
import strategic_trial_oracle
from progress_time import format_elapsed

benchmark, report, seats = league.benchmark, league.report, league.seats
training, require = league.training, league.require
VERSION = "strategic-trial-v1"
PAIRS = 25
LEGACY_BLOCKS = ("tuning", "confirmation")
COEFFICIENT_CONFIRMATION = "coefficient-confirmation"
BLOCKS = (*LEGACY_BLOCKS, COEFFICIENT_CONFIRMATION)
LEGACY_SOURCES = (*v2.SOURCES, "tools/reversi-ai-benchmark/strategic_trial.py")
SOURCES = (*LEGACY_SOURCES,
           "tools/reversi-ai-benchmark/strategic_trial_diagnostics.py",
           "tools/reversi-ai-benchmark/strategic_trial_oracle.py")


class Progress:
    def __init__(self, stage, every, done, total):
        self.started = time.monotonic()
        self.stage, self.every, self.done, self.total = stage, every, done, total
        self.new_units = 0

    def emit(self, status):
        elapsed = int(time.monotonic() - self.started)
        print(f"progress strategic-trial stage={self.stage} status={status} "
              f"done={self.done} total={self.total} elapsed_seconds={elapsed} "
              f"elapsed={format_elapsed(elapsed)}", file=sys.stderr, flush=True)

    def saved(self):
        self.done += 1
        self.new_units += 1
        if self.new_units % self.every == 0 and self.done < self.total:
            self.emit("progress")


def allocation_blocks(block):
    if block == COEFFICIENT_CONFIRMATION:
        return (*LEGACY_BLOCKS, COEFFICIENT_CONFIRMATION)
    return LEGACY_BLOCKS


def select_allocation(path, block="tuning"):
    blocks = allocation_blocks(block)
    ga = model.preset("measurement-v2")
    before_judgment = ga["tuning_openings"] + ga["comparison_openings"]
    reserved = 2 * ga["judgment_openings"]
    selected = league.select_xot(path, {
        "seed": ga["opening_seed"], "tuning_count": before_judgment,
        "decision_count": reserved + PAIRS * len(blocks),
    })
    allocation = {
        "ga_judgment": selected[before_judgment:before_judgment + reserved],
    }
    start = before_judgment + reserved
    for group in blocks:
        allocation[group] = selected[start:start + PAIRS]
        start += PAIRS
    return allocation


def target(first, last):
    training.require_int(first, "first placement", 1, 60)
    training.require_int(last, "last placement", first, 60)
    return {"first_placement": first, "last_placement": last,
            "min_empty": 61 - last, "max_empty": 61 - first}


def profile_changes(baseline, candidate):
    changes = [{"phase": a["phase"], "feature": name, "before": a[name], "after": b[name]}
               for a, b in zip(baseline["rows"], candidate["rows"], strict=True)
               for name in model.FEATURES if a[name] != b[name]]
    require(len({row["feature"] for row in changes}) == 1,
            "a trial candidate must change exactly one feature")
    return changes


def trial_frames(block, openings):
    standard = league.opening("standard", "reference", None, "", 0)
    return model._card("trial", block, standard, openings, range(PAIRS),
                       None, None, "candidate", "baseline")


def make_frames(manifest):
    block = manifest["block"]
    frames = trial_frames(block, manifest["allocation"][block])
    profiles = {key: manifest["inputs"][key] for key in ("candidate", "baseline")}
    return [v2.bind(frame, manifest, profiles) for frame in frames]


def validate_manifest(manifest):
    v2.unseal(manifest)
    require(manifest["version"] == VERSION and manifest["score_contract"] == training.SCORE_CONTRACT,
            "unsupported Strategic trial manifest")
    require(Path(manifest["output"]).is_absolute() and manifest["block"] in BLOCKS,
            "invalid trial output or opening block")
    require(isinstance(manifest["hypothesis"], str) and manifest["hypothesis"].strip(),
            "a trial hypothesis is required")
    settings = manifest["settings"]
    require(settings == {"search": model.preset("measurement-v2")["search"]}, "trial search settings differ")
    interval = manifest["target"]
    require(interval == target(interval["first_placement"], interval["last_placement"]),
            "trial target placement range differs")
    producer = manifest["producer"]
    require(set(producer["files"]) in (set(LEGACY_SOURCES), set(SOURCES))
            and producer["sha256"] == training.digest(producer["files"]),
            "trial source manifest differs")

    inputs = manifest["inputs"]
    for name in ("baseline", "candidate"):
        profile = model.profile_value(inputs[name]["normalized"])
        require(profile == inputs[name]["normalized"]
                and training.digest(profile) == inputs[name]["normalized_sha256"], f"{name} profile digest differs")
    require(manifest["changes"] == profile_changes(inputs["baseline"]["normalized"],
                                                   inputs["candidate"]["normalized"]),
            "trial coefficient difference disagrees with profiles")
    keys, lines = set(), set()
    ga = model.preset("measurement-v2")
    blocks = allocation_blocks(manifest["block"])
    counts = {"ga_judgment": 2 * ga["judgment_openings"], **dict.fromkeys(blocks, PAIRS)}
    require(manifest["allocation"].keys() == counts.keys(), "invalid trial opening allocation")
    for group, count in counts.items():
        rows = manifest["allocation"][group]
        require(len(rows) == count, f"invalid opening count for {group}")
        for row in rows:
            line = training.require_int(row["line_id"], "XOT line ID", 0)
            require(row == league.opening("xot", "decision", line, row["notation"], 0)
                    and row["key"] not in keys and line not in lines,
                    "trial opening overlaps another block or does not replay")
            keys.add(row["key"])
            lines.add(line)
    standard_seeds = set()
    for block in blocks:
        seeds = {frame["pair_seed"] for frame in trial_frames(block, manifest["allocation"][block])
                 if frame["opening"]["kind"] == "standard"}
        require(len(seeds) == PAIRS and standard_seeds.isdisjoint(seeds),
                "trial standard pair seeds overlap")
        standard_seeds.update(seeds)
    require(manifest["games"] == make_frames(manifest), "trial game table differs from its frozen inputs")


def prepare(args, *, xot=None):
    output = args.output.resolve()
    with benchmark.exclusive_lock(output):
        require(not any(path.name != ".lock" for path in output.iterdir()), "output is already in use")
        cli = league.file_identity(args.cli)
        require(os.access(cli["path"], os.X_OK), "CLI is not executable")
        inputs = {"cli": dict(cli, source_commit=args.cli_source_commit),
                  "baseline": v2.profile_identity(args.baseline), "candidate": v2.profile_identity(args.candidate),
                  "xot": league.file_identity(league.XOT if xot is None else xot),
                  "coefficient_evidence": (league.file_identity(args.coefficient_evidence)
                                           if args.coefficient_evidence else None)}
        manifest = {
            "version": VERSION, "score_contract": training.SCORE_CONTRACT, "output": str(output),
            "block": args.block, "hypothesis": args.hypothesis, "target": target(args.root_start, args.root_end),
            "changes": profile_changes(inputs["baseline"]["normalized"], inputs["candidate"]["normalized"]),
            "inputs": inputs, "allocation": select_allocation(Path(inputs["xot"]["path"]), args.block),
            "settings": {"search": model.preset("measurement-v2")["search"]},
            "host": league.host_identity(),
            "producer": dict(league.source_identity(SOURCES), commit=league.source_commit()),
        }
        manifest = v2.sealed(dict(manifest, games=make_frames(manifest)))
        validate_manifest(manifest)
        benchmark.atomic_write(output / "manifest.json", manifest)
    return {"stage": "prepared", "games": len(manifest["games"]), "manifest_digest": manifest["digest"]}


def verify_inputs(output, manifest):
    require(output.resolve() == Path(manifest["output"]), "execution output differs from prepared location")
    require(league.host_identity() == manifest["host"], "execution host differs from prepared host")
    producer = manifest["producer"]
    require(league.source_identity(tuple(producer["files"]))
            == {key: producer[key] for key in ("files", "sha256")},
            "trial implementation source changed")
    inputs = manifest["inputs"]
    for name in ("cli", "xot", "coefficient_evidence"):
        item = inputs[name]
        if item is not None:
            require(league.file_identity(Path(item["path"])) == {key: item[key] for key in ("path", "sha256")},
                    f"{name} input changed")
    for name in ("baseline", "candidate"):
        item = inputs[name]
        require(v2.profile_identity(Path(item["path"])) == item, f"{name} input changed")
    require(os.access(inputs["cli"]["path"], os.X_OK), "CLI is not executable")
    require(select_allocation(Path(inputs["xot"]["path"]), manifest["block"]) == manifest["allocation"],
            "trial XOT allocation changed")


def compact_record(manifest, game, record):
    """Retain comparable root evidence and the transcript without all legal-move traces in memory."""
    feature = manifest["changes"][0]["feature"]
    phases = {row["phase"] for row in manifest["changes"]}
    interval = manifest["target"]
    counts = {seat: {"nodes": 0, "max_nodes": 0, "target_placements": 0, "completed_depths": Counter(),
                     "selected_feature_observations": 0, "selected_feature_nonzero_values": 0,
                     "selected_feature_nonzero_contributions": 0, "legal_feature_observations": 0,
                     "legal_feature_nonzero_values": 0, "legal_feature_nonzero_contributions": 0}
              for seat in ("candidate", "baseline")}
    roots, steps = [], []
    for step in record["steps"]:
        board, side, move, search = (step[key] for key in ("board", "side", "move", "search"))
        steps.append({key: step[key] for key in ("id", "board", "side", "move")})
        if move == "pass":
            continue
        seat = "candidate" if side == game["candidate_side"] else "baseline"
        row = counts[seat]
        row["nodes"] += search["nodes"]
        row["max_nodes"] = max(row["max_nodes"], search["nodes"])
        row["completed_depths"][str(search["completed_depth"])] += 1
        empty = board.count(".")
        if not interval["min_empty"] <= empty <= interval["max_empty"]:
            continue
        row["target_placements"] += 1
        trace = search["feature_trace"]
        selected_terms = []
        if trace:
            selected_terms = count_features(trace, row, move, feature, phases)
        roots.append({"id": step["id"], "board": board, "side": side, "move": move,
                      "placement": 61 - empty, "profile": seat, "selected_terms": selected_terms,
                      "selected_gap": step["selection"]["selected_gap"]})
    return {**{key: record[key] for key in ("digest", "result", "game")},
            "steps": steps, "observations": counts, "roots": roots}


def count_features(trace, counts, move, feature, phases):
    selected_terms = []
    sites = [("board", trace["board_features"], True)]
    sites.extend(("candidate-move", item["features"], item["move"] == move)
                 for item in trace["candidates"])
    for site, item, selected in sites:
        if item is None or item["phase"] not in phases:
            continue
        for term in item["terms"]:
            if term["name"] != feature:
                continue
            counts["legal_feature_observations"] += 1
            counts["legal_feature_nonzero_values"] += term["value"] != 0
            counts["legal_feature_nonzero_contributions"] += term["contribution"] != 0
            if selected:
                counts["selected_feature_observations"] += 1
                counts["selected_feature_nonzero_values"] += term["value"] != 0
                counts["selected_feature_nonzero_contributions"] += term["contribution"] != 0
                selected_terms.append({"site": site, "phase": item["phase"], **term})
    return selected_terms


def game_path(output, game):
    return output / "games" / (game["id"] + ".json")


def read_games(output, manifest):
    records = {}
    stored = set((output / "games").glob("*.json"))
    for game in manifest["games"]:
        path = game_path(output, game)
        if path not in stored:
            break
        record = benchmark.read_canonical(path)
        require(record.pop("manifest_digest", None) == manifest["digest"],
                f"{game['id']}: game belongs to another trial")
        report.verify_game(game, record, verify_step=seats.verify_v2_step)
        records[game["id"]] = compact_record(manifest, game, record)
        stored.remove(path)
    require(not stored, "unexpected game ID or missing game in the saved trial prefix")
    return records


def load_card(output):
    """Return offline-verified trial inputs, game frames, and compact saved records."""
    with benchmark.exclusive_lock(output):
        manifest = benchmark.read_canonical(output / "manifest.json")
        validate_manifest(manifest)
        records = read_games(output, manifest)
        check_saved_report(output, manifest, records)
    return manifest, manifest["games"], records


def representative_roots(games, records):
    results = {"changed": [], "unchanged": []}
    for by_pair in model._paired_games(games, records).values():
        for pair in by_pair.values():
            left, right = pair
            prior = {(root["placement"], root["board"], root["side"]): root for root in records[left["id"]]["roots"]}
            for root in records[right["id"]]["roots"]:
                other = prior.get((root["placement"], root["board"], root["side"]))
                if other is None:
                    continue
                candidate, baseline = (root, other) if root["profile"] == "candidate" else (other, root)
                category = "changed" if candidate["move"] != baseline["move"] else "unchanged"
                if len(results[category]) < 3:
                    results[category].append({"opening": left["opening"]["kind"], "pair_id": left["pair_id"],
                                              "candidate": candidate, "baseline": baseline})
    return results


def aggregate_observations(games, records):
    groups = {kind: {seat: {} for seat in ("candidate", "baseline")} for kind in model.KINDS}
    for game in games:
        record = records.get(game["id"])
        if record is None:
            continue
        for seat, observation in record["observations"].items():
            out = groups[game["opening"]["kind"]][seat]
            for field, value in observation.items():
                if field == "completed_depths":
                    out.setdefault(field, Counter()).update(value)
                elif field == "max_nodes":
                    out[field] = max(out.get(field, 0), value)
                else:
                    out[field] = out.get(field, 0) + value
    return groups


def failure_events(output, manifest, done):
    path = output / "failures.json"
    if not path.exists():
        return []
    saved = benchmark.read_canonical(path)
    v2.unseal(saved)
    require(saved["manifest_digest"] == manifest["digest"], "trial failure log manifest differs")
    limit = {game["id"] for game in manifest["games"][:done + 1]}
    require(all(set(row) == {"game_id", "error"} and row["game_id"] in limit
                and isinstance(row["error"], str) and row["error"] for row in saved["events"]),
            "invalid trial failure event")
    return saved["events"]


def make_report(manifest, records, failures):
    games = manifest["games"]
    return v2.sealed({
        "version": VERSION, "manifest_digest": manifest["digest"],
        "stage": "completed" if len(records) == len(games) else "partial",
        "hypothesis": manifest["hypothesis"], "changes": manifest["changes"], "target": manifest["target"],
        "statistics": model.performance(games, records),
        "observations": aggregate_observations(games, records),
        "representative_roots": representative_roots(games, records),
        "failures": failures, "game_digests": {name: record["digest"] for name, record in records.items()},
    })


def check_saved_report(output, manifest, records):
    failures = failure_events(output, manifest, len(records))
    path = output / "report.json"
    if path.exists():
        saved = benchmark.read_canonical(path)
        v2.unseal(saved)
        done = training.require_int(saved["statistics"]["saved_games"], "reported games", 0, len(records))
        attempts = len(saved["failures"])
        prefix = dict(list(records.items())[:done])
        require(saved == make_report(manifest, prefix, failures[:attempts]), "trial report differs from replay")
        return saved
    return None


def verify(args):
    with benchmark.exclusive_lock(args.output):
        manifest = benchmark.read_canonical(args.output / "manifest.json")
        validate_manifest(manifest)
        records = read_games(args.output, manifest)
        failures = failure_events(args.output, manifest, len(records))
        expected = make_report(manifest, records, failures)
        saved = check_saved_report(args.output, manifest, records)
        require(saved == expected, "missing or stale trial report; resume to save the report")
        return expected


def run(args):
    output = args.output
    progress = Progress("games", args.progress_every, 0, 0)
    with benchmark.exclusive_lock(output):
        try:
            manifest = benchmark.read_canonical(output / "manifest.json")
            validate_manifest(manifest)
            games = manifest["games"]
            progress.total = len(games)
            records = read_games(output, manifest)
            progress.done = len(records)
            check_saved_report(output, manifest, records)
            failures = failure_events(output, manifest, len(records))
            verify_inputs(output, manifest)
            progress.emit("started")
            remaining = games[progress.done:]
            for game in remaining[:args.max_games]:
                try:
                    record = report.seal_game(game, seats.play_game(game), verify_step=seats.verify_v2_step)
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                    failures.append({"game_id": game["id"], "error": str(error)})
                    benchmark.atomic_write(output / "failures.json",
                                           v2.sealed({"manifest_digest": manifest["digest"], "events": failures}))
                    raise
                benchmark.atomic_write(game_path(output, game), dict(record, manifest_digest=manifest["digest"]))
                records[game["id"]] = compact_record(manifest, game, record)
                progress.saved()
            summary = make_report(manifest, records, failures)
            benchmark.atomic_write(output / "report.json", summary)
            progress.emit("completed" if progress.done == progress.total else "paused")
            return summary
        except (Exception, KeyboardInterrupt):
            progress.emit("failed")
            raise


def parser():
    command = argparse.ArgumentParser(description=__doc__)
    sub = command.add_subparsers(dest="action", required=True)
    plan = sub.add_parser("prepare", help="freeze a 100-game trial card")
    plan.set_defaults(handler=prepare)
    plan.add_argument("--output", type=Path, required=True)
    plan.add_argument("--cli", type=Path, required=True)
    plan.add_argument("--cli-source-commit", help="optional operator claim of the CLI build commit")
    plan.add_argument("--baseline", type=Path, default=model.BASELINE)
    plan.add_argument("--candidate", type=Path, required=True)
    plan.add_argument("--hypothesis", required=True)
    plan.add_argument("--root-start", type=int, required=True)
    plan.add_argument("--root-end", type=int, required=True)
    plan.add_argument("--block", choices=BLOCKS, default="tuning")
    plan.add_argument("--coefficient-evidence", type=Path)
    play = sub.add_parser("run", help="play and checkpoint missing games")
    play.set_defaults(handler=run)
    play.add_argument("--output", type=Path, required=True)
    play.add_argument("--max-games", type=training.positive_interval)
    play.add_argument("--progress-every", type=training.positive_interval, default=16)
    offline = sub.add_parser("verify", help="replay a saved trial and report offline")
    offline.set_defaults(handler=verify)
    offline.add_argument("--output", type=Path, required=True)
    strategic_trial_diagnostics.register(sub)
    strategic_trial_oracle.register(sub)
    return command


def main():
    args = parser().parse_args()
    try:
        result = args.handler(args)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"strategic-trial: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("strategic-trial: interrupted", file=sys.stderr)
        return 130
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
