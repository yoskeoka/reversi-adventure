"""Operate and replay version 2 Strategic genetic optimization."""

from collections import Counter, defaultdict
from pathlib import Path
import hashlib
import json
import os
import sys
import time

import strategic_ga_v2_model as model
import strategic_league as league
from progress_time import format_elapsed

benchmark, report, seats = league.benchmark, league.report, league.seats
training, require = league.training, league.require
VERSION = "strategic-ga-v2"
SOURCES = (*league.SOURCES, *(
    f"tools/reversi-ai-benchmark/{name}.py"
    for name in ("strategic_ga", "strategic_ga_v2", "strategic_ga_v2_model",
                 "strategic_ga_tables", "strategic_ga_report")
), "tools/reversi-ai-training/progress_time.py")


def sealed(body):
    return {**body, "digest": report.value_digest(body)}


def unseal(value):
    body = {key: item for key, item in value.items() if key != "digest"}
    require(value == sealed(body), "checkpoint digest mismatch")
    return body


def profile_identity(path):
    path = path.resolve(strict=True)
    raw = path.read_bytes()
    profile = model.profile_value(json.loads(raw, object_pairs_hook=league.unique_object))
    return {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
            "normalized": profile, "normalized_sha256": training.digest(profile)}


def constraint_identity(path, baseline):
    path = path.resolve(strict=True)
    raw = path.read_bytes()
    value = json.loads(raw, object_pairs_hook=league.unique_object)
    require(isinstance(value, dict) and set(value) == {"cells", "trial_reports"},
            "constraints require cells and trial_reports")
    model.constraint_limits(value["cells"], baseline)
    reports = value["trial_reports"]
    require(isinstance(reports, list) and reports
            and all(isinstance(item, str) and item for item in reports),
            "trial_reports requires one or more paths")
    identities = [league.file_identity(path.parent / item) for item in reports]
    require(len({item["path"] for item in identities}) == len(identities),
            "duplicate trial report path")
    return {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
            "cells": value["cells"], "trial_reports": identities}


def reference_positions(openings):
    return report.reference_positions([openings["standard"], *openings["comparison"][:2]])


def prepare(args):
    output = args.output.resolve()
    with benchmark.exclusive_lock(output):
        require(not any(path.name != ".lock" for path in output.iterdir()), "output is already in use")
        settings = model.preset(args.preset)
        target = args.target_generation or settings["generations"]
        cli = league.file_identity(args.cli)
        require(os.access(cli["path"], os.X_OK), "CLI is not executable")
        start = getattr(args, "start_profile", None)
        constraints = getattr(args, "constraints", None)
        require((start is None) == (constraints is None),
                "--start-profile and --constraints must be supplied together")
        inputs = {
            "cli": dict(cli, source_commit=args.cli_source_commit),
            "baseline": profile_identity(start or model.BASELINE),
            "xot": dict(league.file_identity(league.XOT), list="large", version="original-large-v1"),
            "oracle": seats.oracle_identity(args.oracle_runtime_receipt),
        }
        if constraints is not None:
            inputs["constraints"] = constraint_identity(constraints, inputs["baseline"]["normalized"])
        openings = model.select_openings(league.XOT, settings)
        manifest = sealed({
            "version": VERSION, "score_contract": training.SCORE_CONTRACT,
            "output": str(output), "preset": args.preset, "settings": settings,
            "initial_target": target, "budget": model.game_budget(settings, target),
            "inputs": inputs, "openings": openings,
            "reference_positions": reference_positions(openings),
            "host": league.host_identity(),
            "producer": dict(league.source_identity(SOURCES), commit=league.source_commit()),
        })
        validate_manifest(manifest)
        benchmark.atomic_write(output / "manifest.json", manifest)
    return {"stage": "prepared", "manifest_digest": manifest["digest"],
            "target_generation": target, "budget": manifest["budget"]}


def validate_manifest(manifest):
    unseal(manifest)
    require(manifest["version"] == VERSION and manifest["score_contract"] == training.SCORE_CONTRACT,
            "unsupported v2 GA manifest")
    require(Path(manifest["output"]).is_absolute(), "invalid frozen output path")
    settings = model.preset(manifest["preset"])
    target = training.require_int(manifest["initial_target"], "initial target", 1)
    require(settings == manifest["settings"] and manifest["budget"] == model.game_budget(settings, target),
            "frozen v2 settings or budget mismatch")
    openings = manifest["openings"]
    model.validate_openings(openings, settings)
    require(manifest["reference_positions"] == reference_positions(openings),
            "regret reference positions mismatch")
    baseline = manifest["inputs"]["baseline"]
    profile = model.profile_value(baseline["normalized"])
    require(profile == baseline["normalized"] and training.digest(profile) == baseline["normalized_sha256"],
            "baseline v2 profile digest mismatch")
    constraints = manifest["inputs"].get("constraints")
    if constraints is not None:
        model.constraint_limits(constraints["cells"], profile)
    producer = manifest["producer"]
    require(set(producer["files"]) == set(SOURCES) and producer["sha256"] == training.digest(producer["files"]),
            "v2 source manifest mismatch")


def verify_inputs(manifest, output, executing):
    if executing:
        require(output.resolve() == Path(manifest["output"]), "frozen execution output path differs")
        require(league.host_identity() == manifest["host"], "execution host differs from prepared host")
    producer = manifest["producer"]
    require(league.source_identity(SOURCES) == {key: producer[key] for key in ("files", "sha256")},
            "v2 implementation source changed")
    inputs = manifest["inputs"]
    for name in ("cli", "xot"):
        item = inputs[name]
        require(league.file_identity(Path(item["path"])) == {key: item[key] for key in ("path", "sha256")},
                f"{name} input changed")
    require(not executing or os.access(inputs["cli"]["path"], os.X_OK), "CLI is not executable")
    baseline = inputs["baseline"]
    require(profile_identity(Path(baseline["path"])) == baseline, "baseline v2 input changed")
    constraints = inputs.get("constraints")
    if constraints is not None:
        require(constraint_identity(Path(constraints["path"]), baseline["normalized"]) == constraints,
                "GA constraints or referenced trial reports changed")
    oracle = inputs["oracle"]
    require(seats.oracle_identity(Path(oracle["receipt"]["path"])) == oracle, "Oracle input changed")
    require(model.select_openings(Path(inputs["xot"]["path"]), manifest["settings"]) == manifest["openings"],
            "frozen XOT allocation changed")


class Progress:
    def __init__(self, stage, every, done, total, generation=None):
        self.started = time.monotonic()
        self.every, self.done, self.total = every, done, total
        self.new_games = 0
        self.context = (stage, generation, None)

    def emit(self, event, context=None, suffix=""):
        stage, generation, seed = self.context if context is None else context
        elapsed = int(time.monotonic() - self.started)
        print(f"progress strategic-ga-v2 stage={stage} {event} "
              f"generation={generation if generation is not None else '-'} "
              f"seed={seed if seed is not None else '-'} done={self.done} total={self.total} "
              f"elapsed_seconds={elapsed} elapsed={format_elapsed(elapsed)}{suffix}",
              file=sys.stderr, flush=True)

    def enter(self, stage, generation=None, seed=None):
        context = stage, generation, seed
        if self.context != context:
            if self.context[0] != "run":
                self.emit("status=completed")
            self.context = context
            self.emit("status=started")

    def game(self, identifier):
        self.done += 1
        self.new_games += 1
        if self.new_games % self.every == 0 or self.done == self.total:
            self.emit(f"game={identifier}")


class Files:
    """Consume checkpoints once in replay order and find unaccounted artifacts."""

    def __init__(self, output, manifest):
        self.output = output
        self.manifest = manifest
        self.pending = {
            path.relative_to(output).as_posix() for path in output.rglob("*.json")
            if path != output / "manifest.json"
        }

    def assert_consumed(self):
        require(not self.pending, f"unexpected checkpoint or missing predecessor: {min(self.pending, default='')}")

    def read(self, name):
        if name not in self.pending:
            return None
        self.pending.remove(name)
        value = benchmark.read_canonical(self.output / name)
        require(isinstance(value, dict), f"invalid JSON checkpoint: {name}")
        return value

    def derived(self, name, value, write):
        saved = self.read(name)
        if saved is None:
            if not write:
                return False
            benchmark.atomic_write(self.output / name, value)
        else:
            require(benchmark.canonical(saved) == benchmark.canonical(value),
                    f"checkpoint differs from replay: {name}")
        return True

    def game(self, frame, progress, max_games):
        name = f"games/{frame['id']}.json"
        record = self.read(name)
        if record is None:
            if progress is None or (max_games is not None and progress.new_games >= max_games):
                return None
            payload = report.seal_game(frame, seats.play_game(frame), verify_step=seats.verify_v2_step)
            benchmark.atomic_write(self.output / name, {**payload, "manifest_digest": self.manifest["digest"]})
            progress.game(frame["id"])
        else:
            require(record.pop("manifest_digest", None) == self.manifest["digest"],
                    f"{name}: manifest digest mismatch")
            report.verify_game(frame, record, verify_step=seats.verify_v2_step)
            payload = record
        return compact_game(frame, payload)


def compact_game(frame, record):
    """Keep results and counters in memory while transcripts remain on disk."""
    search_counts = {color: defaultdict(Counter) for color in "BW"}
    feature_counts = {color: defaultdict(Counter) for color in "BW"}
    decisions = []
    for step in record["steps"]:
        side, move, search, selection = (step[key] for key in ("side", "move", "search", "selection"))
        decisions.append([step["board"], side, move, search["completed_depth"], search["scores"], selection])
        if move == "pass":
            continue
        stats = search_counts[side]
        stats["completed_depth"][search["completed_depth"]] += 1
        stats["legal_moves"][len(search["scores"])] += 1
        stats["eligible_moves"][len(selection["candidates"])] += 1
        stats["reason"][selection["reason"]] += 1
        for key in ("best_value", "selected_gap"):
            if selection[key] is not None:
                stats[key][selection[key]] += 1
        trace = search.get("feature_trace")
        if not trace:
            continue
        site = feature_counts[side]
        for label, item in [("root-board", trace["board_features"]),
                            *(("root-candidate", row["features"]) for row in trace["candidates"])]:
            if item is None:
                continue
            for term in item["terms"]:
                key = f"{label}:{item['phase']}:{term['name']}"
                site[key]["observations"] += 1
                site[key]["nonzero_values"] += term["value"] != 0
                site[key]["nonzero_contributions"] += term["contribution"] != 0
    projection = report.value_digest({"frame": {key: value for key, value in frame.items() if key != "seats"},
                                      "decisions": decisions, "result": record["result"]})
    return {"result": record["result"], "steps": [{"move": move} for _, _, move, *_ in decisions],
            "search": search_counts, "features": feature_counts,
            "digest": record["digest"], "projection": projection}


def game_evidence(records):
    return {"game_digests": {name: record["digest"] for name, record in records.items()},
            "play_projection": {name: record["projection"] for name, record in records.items()}}


def diagnostics(frames, records):
    combined = {seat: {key: defaultdict(Counter) for key in ("search", "features")}
                for seat in ("candidate", "opponent")}
    for frame in frames:
        record = records.get(frame["id"])
        if record is None:
            continue
        for seat, color in (("candidate", frame["candidate_side"]),
                            ("opponent", league.oracle.other(frame["candidate_side"]))):
            for key in ("search", "features"):
                for label, histogram in record[key][color].items():
                    combined[seat][key][label].update(histogram)
    # JSON objects have string keys. Convert before canonical sorting/verification.
    return {seat: {key: {label: {str(value): count for value, count in histogram.items()}
                         for label, histogram in groups.items()}
                   for key, groups in counts.items()}
            for seat, counts in combined.items()}


def profile_file(files, individual, write):
    profile = individual["profile"]
    name = f"profiles/{individual['slot']}.json"
    if not files.derived(name, profile, write):
        return None
    return {"path": str(Path(files.manifest["output"]) / name), "sha256": report.value_digest(profile),
            "normalized": profile, "normalized_sha256": individual["normalized_sha256"]}


def bind(frame, manifest, profiles):
    inputs, search = manifest["inputs"], manifest["settings"]["search"]
    current = frame["candidate_side"]
    assignments = {}
    for color, slot in ((current, frame["candidate"]), (league.oracle.other(current), frame["opponent"])):
        assignments[color] = (seats.v2_seat_settings("strategic", inputs, search) if slot == "strategic"
                              else seats.v2_seat_settings("candidate", dict(inputs, profile=profiles[slot]), search))
    return {**frame, "seats": assignments}


class Run:
    def __init__(self, files, targets, progress=None, max_games=None):
        self.files, self.manifest = files, files.manifest
        self.targets, self.progress, self.max_games = targets, progress, max_games
        self.settings, self.openings = self.manifest["settings"], self.manifest["openings"]
        self.done = 0
        self.completed = {}
        self.profiles = {}
        self.previous = {}
        self.first = {}
        self.first_cards = defaultdict(dict)
        self.screen_cards = {}
        self.comparison_records = {}
        self.series = defaultdict(list)
        self.milestones = {}

    def play_card(self, frames):
        if not frames:
            return {}
        first = frames[0]
        if self.progress is not None and any(
            f"games/{frame['id']}.json" not in self.files.pending for frame in frames
        ):
            self.progress.enter(first["stage"], first["generation"], first["seed"])
        records = {}
        for frame in frames:
            game = bind(frame, self.manifest, self.profiles)
            record = self.files.game(game, self.progress, self.max_games)
            if record is None:
                return None
            self.done += 1
            records[frame["id"]] = record
        return records

    def comparison(self, frames, records):
        winner, opponent = frames[0]["candidate"], frames[0]["opponent"]
        return {"performance": model.performance(frames, records),
                "same_profile": opponent in self.profiles and
                self.profiles[winner]["normalized_sha256"] == self.profiles[opponent]["normalized_sha256"],
                "diagnostics": diagnostics(frames, records)}

    def generation(self, seed, generation):
        baseline = self.manifest["inputs"]["baseline"]["normalized"]
        previous = self.previous.get(seed)
        constraints = self.manifest["inputs"].get("constraints")
        limits = model.constraint_limits(constraints["cells"], baseline) if constraints is not None else None
        population_data = model.generation_population(
            baseline, self.settings, seed, generation, previous, limits,
        )
        population = population_data["population"]
        for individual in population:
            identity = profile_file(self.files, individual, self.progress is not None)
            if identity is None:
                return False
            self.profiles[individual["slot"]] = identity

        frames = model.evolve_frames(self.settings, self.openings, seed, generation)
        records = self.play_card(frames)
        if records is None:
            return False
        points = model.round_robin_points(frames, records)
        ranking = model.rank_population(population, points)
        winner = ranking[0]
        previous_winner = previous["ranking"][0] if previous else None
        self.first.setdefault(seed, winner)
        comparisons = model.comparison_frames(
            self.settings, self.openings, seed, generation, winner, previous_winner, self.first[seed],
        )

        comparison = {}
        evidence = game_evidence(records)
        for stage in ("previous", "first", "screen"):
            card = [frame for frame in comparisons if frame["stage"] == stage]
            if not card:
                continue
            saved = self.play_card(card)
            if saved is None:
                return False
            comparison[stage] = self.comparison(card, saved)
            for key, digests in game_evidence(saved).items():
                evidence[key].update(digests)
            self.comparison_records.update({
                name: {"result": record["result"], "steps": record["steps"]} for name, record in saved.items()
            })
            if stage == "first" or (stage == "previous" and generation == 2):
                self.first_cards[seed][generation] = card
            if stage == "screen":
                if seed in self.screen_cards:
                    comparison[stage]["change_from_previous_milestone"] = model.paired_difference(
                        card, self.screen_cards[seed], self.comparison_records,
                    )
                self.screen_cards[seed] = card

        if generation == 2:
            comparison["first"] = comparison["previous"]
        points_possible = 4 * len(frames) // len(population)
        checkpoint = {
            **population_data, **evidence, "seed": seed, "generation": generation, "ranking": ranking,
            "standings": {slot: {"points_doubled": points[slot], "point_rate": points[slot] / points_possible}
                          for slot in ranking},
            "evolve_diagnostics": diagnostics(frames, records), "comparison": comparison,
        }
        path = f"generations/s{seed}-g{generation}.json"
        if not self.files.derived(path, sealed(checkpoint), self.progress is not None):
            return False
        self.previous[seed] = checkpoint
        self.series[seed].append({"generation": generation, "winner": winner,
                                  "normalized_sha256": self.profiles[winner]["normalized_sha256"],
                                  "comparison": {stage: {key: val for key, val in row.items() if key != "diagnostics"}
                                                 for stage, row in comparison.items()}})
        return True

    def milestone(self, generation):
        rows = []
        for seed in self.settings["seeds"]:
            checkpoint = self.previous[seed]
            slot = checkpoint["ranking"][0]
            rows.append({"seed": seed, "slot": slot,
                         "normalized_sha256": self.profiles[slot]["normalized_sha256"],
                         "performance": checkpoint["comparison"]["screen"]["performance"]})
        candidate = model.select_challenger(rows)
        return {"generation": generation, "screens": rows, "candidate": candidate,
                "selection_status": "candidate-fixed" if candidate else "no-candidate-passed-screen",
                "convergence": (model.convergence(self.first_cards, self.comparison_records, generation)
                                if generation >= 5 else None)}

    def walk(self):
        for generation in range(1, self.targets[-1] + 1):
            for seed in self.settings["seeds"]:
                if not self.generation(seed, generation):
                    return self.status("paused" if self.progress else "incomplete")

            if model.is_milestone(self.settings, generation):
                milestone = self.milestone(generation)
                if not self.files.derived(f"milestones/{generation}.json", sealed(milestone), self.progress is not None):
                    return self.status("incomplete")
                self.milestones[generation] = milestone

            midpoint_new = False
            if generation == 5:
                midpoint_new = "midpoint.json" not in self.files.pending
                midpoint = sealed({"generation": 5, "done": self.done, "series": dict(self.series),
                                   "milestone": self.milestones[5]})
                if not self.files.derived("midpoint.json", midpoint, self.progress is not None):
                    return self.status("incomplete")
                if self.progress is not None and midpoint_new:
                    self.progress.emit("status=completed", ("midpoint", 5, None), " report=midpoint.json")

            if generation in self.targets:
                target_report = {"generation": generation, "done": self.done,
                                 "milestones": list(self.milestones.values()), "series": dict(self.series),
                                 "candidate": self.milestones.get(generation, {}).get("candidate"),
                                 "selection_status": self.milestones.get(generation, {}).get(
                                     "selection_status", "target-is-not-a-milestone")}
                if not self.files.derived(f"targets/{generation}.json", sealed(target_report), self.progress is not None):
                    return self.status("incomplete")
                self.completed[generation] = target_report

            if self.progress is not None and midpoint_new and generation < self.targets[-1]:
                return self.status("midpoint")
        return self.status("completed")

    def status(self, stage):
        target = self.targets[-1]
        info = self.completed.get(target, {})
        return {"stage": stage, "target_generation": target, "done": self.done,
                "total": model.game_budget(self.settings, target)["run"],
                "candidate": info.get("candidate"), "selection_status": info.get("selection_status")}


def target_history(files):
    base = files.manifest["initial_target"]
    targets = [base]
    extensions = sorted(
        (int(Path(name).stem), name) for name in files.pending
        if Path(name).parent == Path("extensions") and Path(name).stem.isascii() and Path(name).stem.isdecimal()
    )
    for target, name in extensions:
        old = targets[-1]
        value = files.read(name)
        require(target > old and name == f"extensions/{target}.json"
                and value == extension_record(files.manifest, old, target),
                f"invalid extension history: {name}")
        require(f"targets/{old}.json" in files.pending, "extension precedes completion of previous target")
        targets.append(target)
    return targets


def extension_record(manifest, old, target):
    return sealed({"manifest_digest": manifest["digest"], "from": old, "to": target,
                   "budget": model.game_budget(manifest["settings"], target)})


def reference_diagnostic(manifest, identity, path, files, execute):
    inputs, search = manifest["inputs"], manifest["settings"]["search"]
    references = {
        "strategic": seats.v2_seat_settings("strategic", inputs, search),
        "candidate": seats.v2_seat_settings("candidate", dict(inputs, profile=identity), search),
        "oracle": seats.oracle_seat(inputs["oracle"], league.ORACLE_OPPONENTS[0], search["watchdog_seconds"]),
    }
    reference = {"reference_positions": manifest["reference_positions"], "reference_seats": references}

    def fields(position, name):
        identifier = f"regret-{position['position_id']}-{name}"
        board, side = position["board"], position["side_to_move"]
        key = f"{VERSION}:reference:{position['position_id']}".encode("ascii")
        selection = {"version": VERSION, "partition": "oracle-regret",
                     "pair_seed": int.from_bytes(hashlib.sha256(key).digest(), "big")}
        return identifier, board, side, selection

    def query(position, name):
        identifier, board, side, selection = fields(position, name)
        move, response, choice = seats.query_cli_v2(references[name], identifier, board, side, selection)
        return {"move": move, "search": response, "selection": choice, "seed": selection}

    def verify(position, name, saved):
        identifier, board, side, selection = fields(position, name)
        require(set(saved) == {"move", "search", "selection", "seed"} and saved["seed"] == selection,
                f"{identifier}: invalid regret selection evidence")
        step = {**saved, "id": identifier, "board": board, "side": side}
        seats.verify_v2_step({"seats": {side: references[name]}, "selection": selection},
                             step, board, side, identifier)

    evidence = files.read(path)
    if evidence is None and execute:
        evidence = report.build_regret(reference, query_choice=query, verify_choice=verify)
        benchmark.atomic_write(files.output / path, evidence)
    if evidence is None:
        return None
    return report.verify_regret(reference, evidence, verify_choice=verify)


def reserve(files, run, target, block):
    candidate = run.completed[target]["candidate"]
    return sealed({
        "manifest_digest": files.manifest["digest"], "generation": target, "block": block,
        "candidate": candidate, "total": model.game_budget(run.settings, target)["judgment"],
    })


def judge_block(files, run, reservation, progress=None, max_games=None):
    block, generation, candidate = (reservation[key] for key in ("block", "generation", "candidate"))
    prefix = f"judgments/{block}"
    frames = model.judge_frames(run.openings, block - 1, candidate["slot"], candidate["seed"], generation)
    records = {}
    for frame in frames:
        game = bind(frame, files.manifest, run.profiles)
        record = files.game(game, progress, max_games)
        if record is None:
            break
        records[frame["id"]] = record

    performance = model.performance(frames, records, bootstrap_seed=model.JUDGMENT_SEED)
    decision = model.decision(performance)
    status = {"stage": "incomplete", "block": block, "target_generation": generation,
              "candidate": candidate, "done": len(records), "total": len(frames), "decision": decision}
    if len(records) == len(frames):
        if progress is not None:
            progress.enter("oracle-regret", generation, candidate["seed"])
        identity = run.profiles[candidate["slot"]]
        regret = reference_diagnostic(files.manifest, identity, f"{prefix}/oracle-regret.json", files,
                                      execute=progress is not None)
        if regret is not None:
            completed = {**status, "stage": "completed", "oracle_regret": regret,
                         "diagnostics": diagnostics(frames, records), **game_evidence(records)}
            if files.derived(f"{prefix}/report.json", sealed(completed), progress is not None):
                return completed
    return status


def replay_judgments(files, run):
    reservations, statuses = [], []
    hashes = set()
    for block in range(1, len(run.openings["judgment"]) + 1):
        entry = files.read(f"judgments/{block}/reservation.json")
        if entry is None:
            break
        generation = entry["generation"]
        require(generation in run.completed and run.completed[generation]["candidate"] is not None
                and entry == reserve(files, run, generation, block), "invalid judgment reservation")
        profile_hash = entry["candidate"]["normalized_sha256"]
        require(profile_hash not in hashes, "candidate used more than one judgment block")
        hashes.add(profile_hash)
        reservations.append(entry)
        statuses.append(judge_block(files, run, entry))
    return reservations, statuses


def run_live(output, manifest, targets, previous, max_games, every):
    progress = Progress("run", every, previous["done"], previous["total"])
    progress.emit("status=started")
    files = Files(output, manifest)
    target_history(files)
    try:
        result = Run(files, targets, progress, max_games).walk()
    except (Exception, KeyboardInterrupt):
        progress.emit("status=failed")
        raise
    marker = "completed" if result["stage"] == "completed" else "paused"
    if progress.context[0] != "run":
        stage_marker = "completed" if result["stage"] in ("completed", "midpoint") else "paused"
        progress.emit(f"status={stage_marker}")
    progress.emit(f"status={marker}", ("run", None, None))
    return result


def judge_live(output, manifest, run, reservations, statuses, target, max_games, every):
    require(target in run.completed, f"target generation {target} is not complete")
    completed = run.completed[target]
    candidate = completed["candidate"]
    if candidate is None:
        return {"stage": "no-candidate", "target_generation": target,
                "selection_status": completed["selection_status"], "done": 0, "total": 0}
    known = next((entry for entry in reservations
                  if entry["candidate"]["normalized_sha256"] == candidate["normalized_sha256"]), None)
    if known is not None and statuses[known["block"] - 1]["stage"] == "completed":
        return {**statuses[known["block"] - 1], "requested_generation": target}
    files = Files(output, manifest)
    if known is None:
        block = len(reservations) + 1
        require(block <= len(run.openings["judgment"]), "all independent judgment blocks are reserved")
        known = reserve(files, run, target, block)
        benchmark.atomic_write(output / f"judgments/{block}/reservation.json", known)
        done = 0
    else:
        done = statuses[known["block"] - 1]["done"]

    progress = Progress("judge", every, done, known["total"], known["generation"])
    progress.context = ("judge", known["generation"], known["candidate"]["seed"])
    progress.emit("status=started")
    try:
        result = judge_block(files, run, known, progress, max_games)
    except (Exception, KeyboardInterrupt):
        progress.emit("status=failed")
        raise
    progress.emit("status=completed" if result["stage"] == "completed" else "status=paused")
    return {**result, "requested_generation": target}


def process(output, action="verify", *, target_generation=None, max_games=None, progress_every=16):
    with benchmark.exclusive_lock(output):
        manifest = benchmark.read_canonical(output / "manifest.json")
        validate_manifest(manifest)
        verify_inputs(manifest, output, executing=action != "verify")
        files = Files(output, manifest)
        targets = target_history(files)
        run = Run(files, targets)
        run_status = run.walk()
        reservations, judgments = replay_judgments(files, run)
        files.assert_consumed()
        if action == "verify":
            return {"manifest_digest": manifest["digest"], "run": run_status,
                    "targets": targets, "judgments": judgments}
        if action == "run":
            return run_live(output, manifest, targets, run_status, max_games, progress_every)
        if action == "extend":
            old = targets[-1]
            require(run_status["stage"] == "completed", "finish the current target before extending")
            require(target_generation > old, "extension target must increase")
            record = extension_record(manifest, old, target_generation)
            benchmark.atomic_write(output / f"extensions/{target_generation}.json", record)
            return {"stage": "extended", "target_generation": target_generation,
                    "done": run_status["done"], "budget": record["budget"]}
        require(action == "judge", f"unknown v2 GA operation: {action}")
        return judge_live(output, manifest, run, reservations, judgments, target_generation or targets[-1],
                          max_games, progress_every)
