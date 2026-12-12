#!/usr/bin/env python3
"""Freeze, run, resume, and verify Strategic genetic optimization."""

from __future__ import annotations

import argparse
from collections import defaultdict
from itertools import groupby
import json
from pathlib import Path
import subprocess
import sys
import time

import strategic_league as league
import strategic_ga_tables as tables
import strategic_ga_report as statistics
from progress_time import format_elapsed

benchmark, report, seats = league.benchmark, league.report, league.seats
training, require = league.training, league.require
VERSION = "strategic-ga-v1"
SOURCES = (*league.SOURCES, *(
    f"tools/reversi-ai-benchmark/{name}.py"
    for name in ("strategic_ga", "strategic_ga_tables", "strategic_ga_report")
), "tools/reversi-ai-training/progress_time.py")
EXPECTED_GAMES = {"smoke": 240, "measurement": 10_272}
POINTS = {"W": 2, "D": 1, "L": 0}
REVERSE_RESULT = {"W": "L", "D": "D", "L": "W"}


def sealed(body: dict) -> dict:
    return {**body, "digest": report.value_digest(body)}


def reference_positions(openings: dict) -> list:
    return report.reference_positions([
        league.opening("standard", "reference", None, "", 0), *openings["decision"][:2],
    ])


def seat_templates(inputs: dict, search: dict) -> dict:
    inputs = dict(inputs, profile=inputs["baseline"])
    return {
        comparison: {
            name: seats.seat_settings(comparison, name, inputs, search)
            for name in ("candidate", *league.PROJECT_OPPONENTS,
                         *(league.ORACLE_OPPONENTS if comparison == "practical" else ()))
        }
        for comparison in league.COMPARISONS
    }


def prepare(args: argparse.Namespace) -> dict:
    output = args.output.resolve()
    with benchmark.exclusive_lock(output):
        require(not any(path.name != ".lock" for path in output.iterdir()), "output is already in use")
        settings = tables.preset(args.preset)
        inputs = league.runtime_inputs(argparse.Namespace(
            cli=args.cli, cli_source_commit=args.cli_source_commit, profile=league.BASELINE,
            trained=league.TRAINED, oracle_runtime_receipt=args.oracle_runtime_receipt,
        ), True, False)
        inputs["baseline"] = inputs.pop("profile")
        openings = tables.select_openings(league.XOT, settings)
        frames = tables.game_frames(settings, openings)
        manifest = sealed({
            "version": VERSION, "score_contract": training.SCORE_CONTRACT,
            "output": str(output), "preset": args.preset, "settings": settings,
            "inputs": inputs, "openings": openings, "frames": frames,
            "seat_templates": seat_templates(inputs, settings["search"]),
            "reference_positions": reference_positions(openings),
            "thresholds": statistics.THRESHOLDS, "host": league.host_identity(),
            "producer": dict(league.source_identity(SOURCES), commit=league.source_commit()),
        })
        validate_manifest(manifest)
        benchmark.atomic_write(output / "manifest.json", manifest)
    return {"stage": "prepared", "manifest_digest": manifest["digest"], "total": len(frames)}


def validate_manifest(manifest: dict) -> None:
    require(manifest == sealed({key: value for key, value in manifest.items() if key != "digest"}),
            "manifest digest mismatch")
    require(manifest["version"] == VERSION and manifest["score_contract"] == training.SCORE_CONTRACT,
            "unsupported GA manifest")
    require(Path(manifest["output"]).is_absolute(), "frozen output path must be absolute")
    settings = tables.preset(manifest["preset"])
    require(manifest["settings"] == settings and manifest["thresholds"] == statistics.THRESHOLDS,
            "frozen GA settings or decision criteria mismatch")
    openings = manifest["openings"]
    tables.validate_openings(openings, settings)
    frames = tables.game_frames(settings, openings)
    require(manifest["frames"] == frames and len(frames) == EXPECTED_GAMES[manifest["preset"]]
            and len({game["id"] for game in frames}) == len(frames), "frozen game table mismatch")
    require(manifest["reference_positions"] == reference_positions(openings), "regret reference positions mismatch")
    inputs = manifest["inputs"]
    require(manifest["seat_templates"] == seat_templates(inputs, settings["search"]),
            "frozen seat templates mismatch")
    baseline = inputs["baseline"]
    normalized = league.profile_value(baseline["normalized"])
    require(normalized == baseline["normalized"] and baseline["normalized_sha256"] == training.digest(normalized)
            and all(tuple(row[name] for name in league.FEATURES) == (100, 20, 10, 5, 15, 1)
                    for row in normalized["rows"]), "baseline profile mismatch")
    producer = manifest["producer"]
    require(set(producer["files"]) == set(SOURCES) and producer["sha256"] == training.digest(producer["files"]),
            "source manifest mismatch")


class Progress:
    def __init__(self, every: int):
        self.started = time.monotonic()
        self.every = every
        self.total = self.done = self.new_games = 0
        self.stage = "validate"

    def emit(self, event: str) -> None:
        elapsed = int(time.monotonic() - self.started)
        print(f"progress strategic-ga stage={self.stage} {event} done={self.done} total={self.total} "
              f"elapsed_seconds={elapsed} elapsed={format_elapsed(elapsed)}", file=sys.stderr, flush=True)

    def enter(self, stage: str) -> None:
        if stage != self.stage:
            self.emit("status=completed")
            self.stage = stage
            self.emit("status=started")

    def game(self, identifier: str) -> None:
        self.done += 1
        self.new_games += 1
        if self.new_games % self.every == 0 or self.done == self.total:
            self.emit(f"game={identifier}")


class Checkpoints:
    """Read a strict prefix and append only after all earlier artifacts agree."""

    def __init__(self, output: Path, manifest: dict, progress: Progress | None, max_games: int | None):
        self.output = output
        self.frozen_output = Path(manifest["output"])
        self.manifest_digest = manifest["digest"]
        self.progress = progress
        self.max_games = max_games
        self.remaining = {
            path.relative_to(output).as_posix() for path in output.rglob("*.json")
            if path != output / "manifest.json"
        }
        if progress is not None:
            progress.done = sum(f"games/{frame['id']}.json" in self.remaining for frame in manifest["frames"])
        self.audit = {"manifest.json": benchmark.digest(output / "manifest.json")}
        self.projection = {}

    def checkpoint(self, name: str, build, verify=None) -> tuple[dict, bool]:
        path = self.output / name
        new = name not in self.remaining
        if new:
            require(not self.remaining, f"missing checkpoint {name} before {min(self.remaining, default='end')}")
            require(self.progress is not None, f"incomplete GA run: missing {name}")
            value = build()
            benchmark.atomic_write(path, value)
        else:
            value = benchmark.read_canonical(path)
            if verify is None:
                require(benchmark.canonical(value) == benchmark.canonical(build()),
                        f"checkpoint differs from replay: {name}")
            else:
                verify(value)
            self.remaining.remove(name)
        self.audit[name] = report.value_digest(value)
        return value, new

    def profile(self, label: str, value: dict) -> dict:
        name = f"profiles/{label}.json"
        self.checkpoint(name, lambda: value)
        return {"path": str(self.frozen_output / name), "sha256": self.audit[name],
                "normalized_sha256": training.digest(value), "normalized": value}

    def game(self, game: dict) -> tuple[dict, bool]:
        def build():
            return {**report.seal_game(game, seats.play_game(game)), "manifest_digest": self.manifest_digest}

        def verify(record):
            payload = dict(record)
            require(payload.pop("manifest_digest", None) == self.manifest_digest,
                    f"{game['id']}: manifest digest mismatch")
            report.verify_game(game, payload)

        value, new = self.checkpoint(f"games/{game['id']}.json", build, verify)
        if game["comparison"] == "fixed":
            # Compare durable game decisions without timings or machine-specific seat paths.
            steps = []
            for step in value["steps"]:
                search = step["search"]
                diagnostic = benchmark.DIAGNOSTIC.fullmatch(search["diagnostic"])
                steps.append([step["board"], step["side"], step["move"], search["completed_depth"],
                              search["nodes"], search["exact"], diagnostic.group(5),
                              diagnostic.group(8), diagnostic.group(9), diagnostic.group(10)])
            self.projection[game["id"]] = report.value_digest({
                "frame": {key: val for key, val in game.items() if key != "seats"},
                "steps": steps, "result": value["result"],
            })
        if new:
            self.progress.game(game["id"])
        return value, new


def ranked(games: list, records: dict, population: list, round_robin: bool = False) -> list:
    points = defaultdict(int)
    for game in games:
        result = records[game["id"]]["result"]["candidate_result"]
        points[game["candidate"]] += POINTS[result]
        if round_robin:
            points[game["opponent"]] += POINTS[REVERSE_RESULT[result]]
    return tables.rank_population(population, points)


def slot_performance(games: list, records: dict, slot: str, round_robin: bool = False) -> dict:
    focal_games = []
    focal_records = dict(records)
    for game in games:
        if game["candidate"] == slot:
            focal_games.append(game)
        elif round_robin and game["opponent"] == slot:
            focal_games.append({**game, "candidate": slot, "opponent": game["candidate"],
                                "candidate_side": league.oracle.other(game["candidate_side"])})
            identifier = game["id"]
            record = records[identifier]
            result = record["result"]
            focal_records[identifier] = {**record, "result": {
                **result, "candidate_result": REVERSE_RESULT[result["candidate_result"]],
            }}
    return statistics.performance(focal_games, focal_records)


def fit_record(games: list, records: dict, population: list, round_robin: bool = False) -> dict:
    return {
        "ranking": ranked(games, records, population, round_robin),
        "performance": {item["slot"]: slot_performance(games, records, item["slot"], round_robin)
                        for item in population},
    }


def alias_population(ids: list, identities: dict) -> list:
    return [{"slot": slot, "normalized_sha256": identities[slot]["normalized_sha256"]} for slot in ids]


def regret_manifest(manifest: dict, identity: dict) -> dict:
    inputs = manifest["inputs"]
    search = manifest["settings"]["search"]
    return {"reference_positions": manifest["reference_positions"], "reference_seats": {
        "strategic": seats.seat_settings("fixed", "strategic", inputs, search),
        "candidate": seats.seat_settings("fixed", "candidate", dict(inputs, profile=identity), search),
        "oracle": seats.seat_settings("practical", league.ORACLE_OPPONENTS[0], inputs, search),
    }}


def walk(manifest: dict, store: Checkpoints) -> dict:
    settings, inputs = manifest["settings"], manifest["inputs"]
    search = settings["search"]
    baseline = inputs["baseline"]["normalized"]
    progress = store.progress
    if progress is not None:
        progress.enter("evolve")
    profiles = {"baseline": store.profile("baseline", baseline)}
    generations, final_rounds, finalists = {}, {}, []
    comparisons = decision = ablation = selection = None
    frames = manifest["frames"]
    for (stage, seed, generation), batch in groupby(
        frames, key=lambda item: (item["stage"], None if item["stage"] == "select" else item["seed"],
                                  item["generation"]),
    ):
        if progress is not None:
            progress.enter(stage)
        if stage == "evolve":
            if generation == 1:
                population = tables.initial_population(baseline, settings, seed)
            else:
                previous = generations[(seed, generation - 1)]
                population = tables.next_population(previous["population"], previous["ranking"],
                                                    settings, seed, generation)
            for item in population:
                profiles[item["slot"]] = store.profile(item["slot"], item["profile"])
        elif stage == "shortlist":
            ranking = generations[(seed, settings["generations"])]["ranking"]
            ids = [tables.shortlist_id(seed, index) for index in range(1, 5)]
            profiles.update({alias: profiles[slot] for alias, slot in zip(ids, ranking[:4])})
            population = alias_population(ids, profiles)
        elif stage == "ablation":
            chosen = profiles["candidate"]["normalized"]
            for feature in league.FEATURES:
                profiles[feature] = store.profile(f"ablate-{feature}", tables.ablate(chosen, feature))

        games, records = [], {}
        for frame in batch:
            game = tables.bind_game(frame, inputs, search, profiles)
            record, new = store.game(game)
            games.append(game)
            records[game["id"]] = record
            if new and progress.new_games == store.max_games and progress.done < progress.total:
                progress.emit("status=paused")
                return {"stage": "partial", "done": progress.done, "total": progress.total}

        if stage == "evolve":
            # Store the generator inputs and actual changes, including cells clamped at a bound.
            result = sealed({"seed": seed, "generation": generation, "population": population,
                             "changes_from_baseline": {
                                 item["slot"]: tables.profile_diff(baseline, item["profile"]) for item in population
                             }, **fit_record(games, records, population)})
            generations[(seed, generation)], _ = store.checkpoint(
                f"generations/s{seed}-g{generation}.json", lambda: result,
            )
        elif stage == "shortlist":
            rounds = {}
            for method in ("a", "b"):
                method_games = [game for game in games if game["method"] == method]
                rounds[method] = fit_record(method_games, records, population, round_robin=method == "b")
                alias = tables.selection_id(seed, method)
                winner = rounds[method]["ranking"][0]
                profiles[alias] = profiles[winner]
                finalists.append(alias)
            final_rounds[str(seed)], _ = store.checkpoint(f"shortlist/s{seed}.json", lambda: sealed({
                "seed": seed, "profiles": {slot: profiles[slot]["normalized_sha256"] for slot in ids},
                "games": len(games), "methods": rounds,
            }))
        elif stage == "select":
            by_slot = {slot: slot_performance(games, records, slot) for slot in finalists}
            ordered = sorted(finalists, key=lambda slot: (-by_slot[slot]["point_rate"],
                             profiles[slot]["normalized_sha256"], finalists.index(slot)))
            winner = ordered[0]
            comparisons, _ = store.checkpoint("common-comparison.json", lambda: sealed({
                "games": len(games), "performance": by_slot, "ranking": ordered,
                "profiles": {slot: profiles[slot]["normalized_sha256"] for slot in finalists},
            }))
            profiles["candidate"] = store.profile("candidate", profiles[winner]["normalized"])
            selection, _ = store.checkpoint("selection.json", lambda: sealed({
                "slot": winner, "profile": profiles["candidate"], "manifest_digest": manifest["digest"],
                "from_comparison": comparisons["digest"],
                "changes_from_baseline": tables.profile_diff(baseline, profiles["candidate"]["normalized"]),
            }))
        elif stage == "decision":
            decision, _ = store.checkpoint("decision.json", lambda: sealed(
                statistics.decision(games, records, manifest["thresholds"]),
            ))
        elif stage == "ablation":
            ablation, _ = store.checkpoint("ablation.json", lambda: sealed({
                "statistics": statistics.ablation(games, records),
                "profiles": {feature: profiles[feature] for feature in league.FEATURES},
                "changes_from_candidate": {
                    feature: tables.profile_diff(profiles["candidate"]["normalized"], profiles[feature]["normalized"])
                    for feature in league.FEATURES
                },
            }))

    if progress is not None:
        progress.enter("oracle-regret")
    regret = regret_manifest(manifest, profiles["candidate"])
    evidence, _ = store.checkpoint("oracle-regret.json", lambda: report.build_regret(regret),
                                   lambda value: report.verify_regret(regret, value))
    regret_summary = report.verify_regret(regret, evidence)
    if progress is not None:
        progress.enter("report")
    result, _ = store.checkpoint("report.json", lambda: sealed({
        "version": VERSION, "manifest_digest": manifest["digest"], "games": len(frames),
        "selection": selection, "common_comparison": comparisons, "decision": decision,
        "ablation": ablation, "regret": regret_summary, "regret_digest": evidence["digest"],
        "shortlist_digests": {seed: item["digest"] for seed, item in final_rounds.items()},
        "generation_digests": {f"s{seed}-g{gen}": item["digest"] for (seed, gen), item in generations.items()},
        "fixed_projection": report.value_digest(store.projection),
        "coverage": {
            "xot_initial_occupied": 12,
            "excluded_mutation_rows": {"all": [1, 8], "piece_count": [1, 47]},
            "piece_count_minimum_occupied": 51,
            "exact_and_terminal_scores_independent_of_profile": True,
        },
        "artifact_sha256": dict(store.audit),
    }))
    require(not store.remaining, f"unexpected checkpoint {min(store.remaining, default='')}")
    if progress is not None:
        progress.emit("status=completed")
    return result


def process(output: Path, progress: Progress | None = None, max_games: int | None = None) -> dict:
    with benchmark.exclusive_lock(output):
        try:
            manifest = benchmark.read_canonical(output / "manifest.json")
            store = Checkpoints(output, manifest, progress, max_games)
            if progress is not None:
                progress.total = len(manifest["frames"])
                progress.emit("status=started")
            validate_manifest(manifest)
            if progress is not None:
                require(output.resolve() == Path(manifest["output"]), "frozen execution output path differs")
                league.verify_runtime_inputs(manifest, SOURCES)
                require(tables.select_openings(Path(manifest["inputs"]["xot"]["path"]), manifest["settings"])
                        == manifest["openings"], "frozen XOT allocation changed")
            return walk(manifest, store)
        except (Exception, KeyboardInterrupt):
            if progress is not None:
                progress.emit("status=failed")
            raise


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description=__doc__)
    sub = command.add_subparsers(dest="action", required=True)
    for action in ("prepare", "run", "verify", "extend", "judge"):
        sub.add_parser(action).add_argument("--output", type=Path, required=True)
    plan, play = sub.choices["prepare"], sub.choices["run"]
    plan.add_argument("--start-profile", type=Path)
    plan.add_argument("--constraints", type=Path)
    plan.add_argument("--cli", type=Path, required=True)
    plan.add_argument("--cli-source-commit", help="optional operator claim of the CLI build commit")
    plan.add_argument("--oracle-runtime-receipt", type=Path, required=True)
    plan.add_argument("--preset", choices=(*EXPECTED_GAMES, "smoke-v2", "measurement-v2"), required=True)
    for bounded in (play, sub.choices["judge"]):
        bounded.add_argument("--max-games", type=training.positive_interval)
        bounded.add_argument("--progress-every", type=training.positive_interval, default=16)
    for targeted in ("prepare", "extend", "judge"):
        sub.choices[targeted].add_argument("--target-generation", type=training.positive_interval,
                                           required=targeted == "extend")
    return command


def main() -> int:
    args = parser().parse_args()
    try:
        if args.action == "prepare":
            require((args.start_profile is None) == (args.constraints is None),
                    "--start-profile and --constraints must be supplied together")
            if args.preset in EXPECTED_GAMES:
                require(args.constraints is None, "constraints require a v2 preset")
                require(args.target_generation is None, "--target-generation requires a v2 preset")
                result = prepare(args)
            else:
                import strategic_ga_v2
                result = strategic_ga_v2.prepare(args)
        elif benchmark.read_canonical(args.output / "manifest.json").get("version") == "strategic-ga-v2":
            import strategic_ga_v2
            result = strategic_ga_v2.process(
                args.output, args.action, target_generation=getattr(args, "target_generation", None),
                max_games=getattr(args, "max_games", None), progress_every=getattr(args, "progress_every", 16),
            )
        elif args.action == "run":
            result = process(args.output, Progress(args.progress_every), args.max_games)
        else:
            require(args.action == "verify", f"{args.action} requires a v2 manifest")
            result = process(args.output)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"strategic-ga: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("strategic-ga: interrupted", file=sys.stderr)
        return 130
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
