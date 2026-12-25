#!/usr/bin/env python3
"""Bounded, resumable table32 data growth and independent S0 gates."""
from __future__ import annotations

import argparse
import itertools
import math
import os
import sys
import tempfile
import time
from pathlib import Path

import table32
import table32_combine as combine
import table32_data as data
import table32_inputs as inputs
import table32_process as process
import table32_store as st
import table32_verify as verifier
import training
from progress_time import format_elapsed

VERSION = "table32-scale-v1"
CHECKOUT = Path(__file__).resolve().parents[2]
RESOURCES = ("decision_timeout_seconds", "time_limit_ms", "node_limit")
BUDGETS = ("games", "wall_seconds", "producer_rss_kib", "child_rss_kib")
DEFAULTS = {"seed": inputs.SEED, "max_steps": 1000, "max_proposals": 1000,
            **dict.fromkeys(RESOURCES, 0), "exclude_exposure_keys": [],
            "reserved_opening_keys": None, "fixed_opening_corpus": None,
            "fixed_opening_labels": None, "reuse_shards": []}
REQUIRED = {"candidate_executable", "candidate_source_commit", "phase_start",
            "phase_end", "budgets", "no_growth_shards", "rounds"}


def absolute(value):
    path = Path(value)
    st.require(path.is_absolute(), f"absolute path required: {path}")
    return path


def configured(config):
    allowed = set(DEFAULTS) | REQUIRED | {"reuse_shard_checkouts", "background_training"}
    st.require(isinstance(config, dict) and REQUIRED <= config.keys() <= allowed,
               "invalid scale configuration fields")
    config = {**DEFAULTS, **config}
    start, end = config["phase_start"], config["phase_end"]
    st.require(type(start) is int and type(end) is int and 0 <= start <= end <= 59 and end >= 10,
               "scale phase range must include at least one phase in 10–59")
    st.require(isinstance(config["rounds"], list) and config["rounds"], "no scale rounds configured")
    background = config.get("background_training")
    if "background_training" in config:
        st.require(isinstance(background, dict)
                   and set(background) == {"target_mse", "match_pairs", "additional_games", "min_free_bytes"},
                   "invalid background training settings")
        target = background["target_mse"]
        st.require(type(target) in (int, float) and math.isfinite(target) and target >= 0,
                   "target MSE must be finite and nonnegative")
        st.require(type(background["match_pairs"]) is int and 1 <= background["match_pairs"] <= 100
                   and all(background[key] is None or
                           (type(background[key]) is int and background[key] >= (key == "min_free_bytes"))
                           for key in ("additional_games", "min_free_bytes")),
                   "invalid background training limits")
        st.require(10 <= start, "background training phases must be at least 10")
    limits = config["budgets"]
    st.require(set(limits) == set(BUDGETS) and all(
        (v is None if background is not None and k in ("wall_seconds", "games")
         else type(v) is int and v > 0) for k, v in limits.items()), "invalid scale budgets")
    st.require(all(type(config[name]) is int and config[name] > 0 for name in
                   ("no_growth_shards", "max_steps", "max_proposals")), "invalid checkpoint or growth limit")
    training.require_int(config["seed"], "seed", 0, 2**64-1)
    table32.candidate_source_commit(config["candidate_source_commit"])
    for name in ("candidate_executable", "reserved_opening_keys", "fixed_opening_corpus", "fixed_opening_labels"):
        if config[name] is not None:
            config[name] = str(absolute(config[name]).resolve())
    for name in ("exclude_exposure_keys", "reuse_shards"):
        st.require(isinstance(config[name], list), f"{name} must be a list")
        config[name] = [str(absolute(path).resolve()) for path in config[name]]
        st.require(len(set(config[name])) == len(config[name]), f"duplicate {name}")
    if "reuse_shard_checkouts" in config:
        checkouts = config["reuse_shard_checkouts"]
        st.require(isinstance(checkouts, dict), "reuse_shard_checkouts must map shard roots to source checkouts")
        resolved = {str(absolute(shard).resolve()): str(absolute(checkout).resolve())
                    for shard, checkout in checkouts.items()}
        st.require(len(resolved) == len(checkouts) and resolved.keys() <= set(config["reuse_shards"]),
                   "reuse_shard_checkouts must name distinct roots listed in reuse_shards")
        config["reuse_shard_checkouts"] = resolved
    st.require(all(config[name] is not None for name in ("fixed_opening_corpus", "fixed_opening_labels"))
               if start < 10 else all(config[name] is None for name in ("fixed_opening_corpus", "fixed_opening_labels")),
               "0–9 requires both fixed input roots")
    for index, round_config in enumerate(config["rounds"]):
        st.require({"minimum_rows", "minimum_games", "shards"} <= round_config.keys()
                   <= {"minimum_rows", "minimum_games", "shards", "fixed_limit_per_phase"},
                   "invalid round configuration fields")
        for name in ("minimum_rows", "minimum_games"):
            minima = round_config[name]
            st.require(set(minima) == set(data.SPLITS) and all(type(v) is int and v > 0 for v in minima.values()),
                       f"invalid round {name}")
            if index:
                st.require(all(minima[s] >= config["rounds"][index - 1][name][s] for s in data.SPLITS),
                           "round minima must be cumulative")
        limit = round_config.get("fixed_limit_per_phase")
        st.require(limit is None or (start < 10 and type(limit) is int and limit > 0),
                   "invalid fixed label limit")
        if index:
            previous = config["rounds"][index - 1].get("fixed_limit_per_phase")
            st.require(limit is None or (previous is not None and limit >= previous),
                       "fixed label limits must be cumulative")
        st.require(isinstance(round_config["shards"], list), "round shards must be a list")
        for shard in round_config["shards"]:
            inputs.shard_size(shard)
            st.require(shard["prefix_lengths"][-1] <= min(end, 58), "shard starts beyond the phase range")
    return config


def namespaces(config, root, producer, *, start, end, extra_exposure=(), phase_grouping=None):
    return dict(
        run_root=root, candidate_executable=Path(config["candidate_executable"]),
        candidate_source_commit=config["candidate_source_commit"], scale_producer=producer,
        phase_start=start, phase_end=end, generation_prefix=min(max(10, start), 58),
        phase_grouping=phase_grouping,
        seed=config["seed"], max_steps=config["max_steps"], max_proposals=config["max_proposals"],
        data_0058=True, train_per_prefix=1, validation_per_prefix=1, test_per_prefix=1,
        early_positions=12, early_candidates_per_phase=1, pool_sequences=1,
        fixed_opening_corpus=Path(config["fixed_opening_corpus"]) if start < 10 else None,
        fixed_opening_labels=Path(config["fixed_opening_labels"]) if start < 10 else None,
        fixed_opening_limit_per_phase=None,
        reserved_opening_keys=config["reserved_opening_keys"],
        exclude_exposure_keys=[*config["exclude_exposure_keys"], *extra_exposure],
        max_wall_seconds=config["budgets"]["wall_seconds"],
        producer_rss_kib=config["budgets"]["producer_rss_kib"],
        child_rss_kib=config["budgets"]["child_rss_kib"],
        **{name: config[name] for name in RESOURCES},
        **{f"minimum_{split}_rows": 1 for split in data.SPLITS})


def validate_seed_ranges(config, reused):
    # Validate intervals without instantiating games outside the operator's budget.
    ranges = {}
    for plan in reused:
        for spec in plan:
            ranges.setdefault(spec["prefix_length"], []).append((spec["seed"], spec["seed"] + 1))
    for round_config in config["rounds"]:
        for shard in round_config["shards"]:
            for prefix in shard["prefix_lengths"]:
                ranges.setdefault(prefix, []).append((shard["seed_start"], shard["seed_end"]))
    for intervals in ranges.values():
        ordered = sorted(intervals)
        st.require(all(previous[1] <= following[0] for previous, following in zip(ordered, ordered[1:])),
                   "generation shard repeats a prefix/seed")


def prepare(root, config, *, build_record=None, launch_record=None):
    root = absolute(root).resolve()
    st.require((not root.exists() or (build_record is not None and not (root / "manifest.json").exists()))
               and root != CHECKOUT and CHECKOUT not in root.parents,
               "choose a new absolute checkout-external scale root")
    config = configured(config)
    for name in ("fixed_opening_corpus", "fixed_opening_labels"):
        if config[name] is not None:
            parent = Path(config[name])
            st.require(root != parent and parent not in root.parents and root not in parent.parents,
                       "scale root overlaps fixed input")
    producer = table32.clean_commit()
    args = argparse.Namespace(**namespaces(config, root, producer, start=config["phase_start"],
                                          end=config["phase_end"], phase_grouping=table32.model.FIVE_PLY))
    settings = table32.settings(args)
    executable = st.pin(args.candidate_executable)
    st.require(os.access(executable["path"], os.X_OK), "candidate is not executable")
    baseline = st.pin(CHECKOUT / "models/trained/0019-20261020-02.json")
    st.require(baseline["sha256"] == st.BASELINE_SHA, "adopted S0 changed")
    pins, snapshot = data.input_keys(args)
    settings["data_0058"]["reserved_keys"] = snapshot["reserved_keys"]
    identity = {"settings": settings, "candidate_executable": executable,
                "candidate_source_commit": args.candidate_source_commit, "baseline": baseline,
                "catalog_digest": table32.model.CATALOG_DIGEST, "score_contract": training.SCORE_CONTRACT}
    reused, reused_plans = [], []
    for path in config["reuse_shards"]:
        source = Path(path)
        checkout = config.get("reuse_shard_checkouts", {}).get(path)
        m, _ = verifier.load_shard(source, source_checkout=checkout)
        verifier.check_shard_compatibility(m, identity)
        reused.append(verifier.generation_shard(source, m, source_checkout=checkout))
        reused_plans.append(m["generation_plan"])
    validate_seed_ranges(config, reused_plans)
    if config.get("background_training") is not None:
        ranges = sorted((item["seed_start"], item["seed_end"])
                        for stage in config["rounds"] for item in stage["shards"])
        reused_seeds = {game["seed"] for plan in reused_plans for game in plan}
        st.require(all(left[1] <= right[0] for left, right in zip(ranges, ranges[1:]))
                   and not any(first <= seed < end for first, end in ranges for seed in reused_seeds),
                   "background shard seed ranges overlap")
    fixed = []
    for round_config in config["rounds"]:
        fixed.append(data.prepare_fixed(root, args.fixed_opening_corpus, args.fixed_opening_labels,
            list(range(config["phase_start"], 10)), snapshot["excluded_keys"],
            round_config.get("fixed_limit_per_phase"), prior_fixed=fixed[-1] if fixed else None)
            if config["phase_start"] < 10 else None)
    manifest = {"version": VERSION, "settings": config, "limits": config["budgets"],
                "phase_grouping": args.phase_grouping,
                "phase_groups": table32.model.phase_groups(args.phase_start, args.phase_end, args.phase_grouping),
                "producer_commit": producer, "sources": table32.source_hashes(), "root": str(root),
                "candidate": executable, "baseline": baseline, "input_pins": pins,
                "fixed": fixed, "reused": reused}
    if config.get("background_training") is not None:
        manifest["background_training"] = True
    if build_record is not None:
        manifest["build_record"] = st.pin(build_record)
    if launch_record is not None:
        manifest["launch_record"] = st.pin(launch_record)
    root.mkdir(parents=True, exist_ok=build_record is not None)
    st.atomic(root / "manifest.json", st.seal(manifest), once=True)
    return st.read(root / "manifest.json")


def load(root):
    manifest = st.read(root / "manifest.json")
    st.require(manifest == st.seal(manifest) and manifest["version"] == VERSION
               and manifest["root"] == str(root) and manifest["sources"] == table32.source_hashes(),
               "scale manifest or producer inputs changed")
    config = configured(manifest["settings"])
    if "phase_grouping" in manifest or "phase_groups" in manifest:
        st.require(manifest.get("phase_grouping") == table32.model.FIVE_PLY
                   and manifest.get("phase_groups") == table32.model.phase_groups(
                        config["phase_start"], config["phase_end"], table32.model.FIVE_PLY),
                   "scale phase grouping differs")
    checkouts = config.get("reuse_shard_checkouts", {})
    st.require([(shard["root"], shard.get("source_checkout")) for shard in manifest["reused"]]
               == [(path, checkouts.get(path)) for path in config["reuse_shards"]],
               "scale reused shard order or source checkout differs")
    for pin in [manifest["candidate"], manifest["baseline"], *manifest["input_pins"]]:
        st.check_pin(pin)
    for name in ("build_record", "launch_record"):
        if name in manifest:
            st.check_pin(manifest[name])
    for fixed in manifest["fixed"]:
        if fixed is not None:
            data.verify_fixed(fixed)
    return manifest


class Progress:
    def __init__(self, every, attempt=None):
        self.every, self.attempt = every, attempt
        self.started = time.monotonic()
        self.round = 0
        self.current = None
        self.last = None

    def emit(self, stage, unit, completed, total, status):
        elapsed = time.monotonic() - self.started
        print(f"table32-scale round={self.round} stage={stage} unit={unit} "
              f"completed={completed} total={total} elapsed_seconds={elapsed:.3f} "
              f"status={status} elapsed={format_elapsed(elapsed)}", file=sys.stderr, flush=True)

    def __call__(self, stage, unit, completed, total, status):
        stage = {"generation": "generation-teacher", "phase-training": "training",
                 "offline-verification": "verification", "match20": "match",
                 "explicit-match200": "match"}.get(stage, stage)
        key = (self.round, stage)
        if self.current != key:
            if self.last:
                # Stage boundaries are emitted even when the interval exceeds total.
                round_number, self.round = self.round, self.current[0]
                self.emit(*self.last, "end")
                self.round = round_number
            self.current = key
            self.emit(stage, unit, 0, total, "start")
        self.last = (stage, unit, completed, total)
        if self.attempt:
            st.atomic(self.attempt / "progress.json", {"round": self.round, "phase": stage,
                       "unit": unit, "completed": completed, "total": total})
        if status in ("end", "complete", "verified") or (
                status == "saved" and (completed % self.every == 0 or completed == total)):
            self.emit(*self.last, status)


def ensure_prepared(parent, path, name, args, prepare_child):
    # Prepare only when the parent has no committed receipt for this child.
    manifest_path = path / "manifest.json"

    def reference():
        return {"path": str(path), "digest": st.digest(st.read(manifest_path))}

    def prepare():
        if not manifest_path.exists():
            st.require(not path.exists(), f"child manifest is missing: {path}")
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".prepare-", dir=path.parent) as temporary:
                staged = Path(temporary) / "prepared"
                prepare_child(argparse.Namespace(**{**vars(args), "run_root": staged}))
                staged.rename(path)
                st.sync_directory(path.parent)
        return reference()

    def validate(saved):
        st.require(manifest_path.is_file() and reference() == saved, f"committed child manifest differs: {path}")

    parent.unit("input-verification", name, prepare, validate)
    return st.read(manifest_path)


def shard_report(root, m, parent, progress, state):
    loaded, _ = table32.load(root)
    st.require(loaded == m, "generation manifest changed")
    driver = table32.Driver(root, m, execute=parent.execute, attempt=parent.attempt, progress=progress)
    try:
        table32.generate_games(driver, m["generation_plan"])
        driver.finish()
    except table32.MissingUnit:
        state["generated"] += driver.journal.cursor
        raise
    finally:
        if hasattr(driver, "close_players"):
            driver.close_players()
    return verifier.generation_shard(root, m, progress=lambda *_: None)


def training_trial(root, m, parent, progress):
    current, snapshot = table32.load(root)
    st.require(current == m, "training manifest changed")
    if parent.execute and not (root / "offline-verification.receipt.json").exists():
        while True:
            report = table32.execute(root, m, snapshot, attempt=parent.attempt,
                                     progress_every=progress.every, progress=progress)
            if report["outcome"] != "export-paused":
                return report
    report = verifier.verify(root, manifest=m, snapshot=snapshot, progress=lambda *_: None,
                             allow_unpublished=True)
    if report.get("status") == "incomplete":
        raise table32.MissingUnit(report["resume_phase"], report["missing_unit"])
    return report


def match_round(root, parent, progress):
    if parent.execute:
        if (root / "offline-verification.receipt.json").exists():
            return combine.verify(root, quiet=True)
        if not (root / "screening-verification.receipt.json").exists():
            report = combine.execute(root, attempt=parent.attempt, progress_every=progress.every,
                                     progress=progress)
            if report["outcome"] != "awaiting-explicit-continue":
                return report
        return combine.execute(root, attempt=parent.attempt, progress_every=progress.every,
                               extend=True, progress=progress)
    report = combine.verify(root, quiet=True)
    if (not (root / "offline-verification.receipt.json").is_file()
            or report.get("status") == "incomplete"):
        raise table32.MissingUnit("match20", "comparison")
    return report


def next_shard(pending, shortages, remaining):
    for index, shard in enumerate(pending):
        size = inputs.shard_size(shard)
        if size <= remaining and any(shard["split"] == short["split"]
                and shard["prefix_lengths"][0] <= short["phase"] for short in shortages):
            return index
    return None


def grew(current, previous, shortages):
    return any(current[str(short["phase"])][short["split"]]["unique_rows"]
               > previous[str(short["phase"])][short["split"]]["unique_rows"] for short in shortages)


def outcome(manifest, reason, rounds, games, detail):
    best = max((record for record in rounds if record["match"] is not None
                and record["match"]["games"] and not manifest["settings"].get("background_training")),
               key=lambda record: (record["match"]["points"] / record["match"]["games"],
                                   record["match"]["games"]), default=None)
    return st.seal({"manifest_digest": st.digest(manifest), "outcome": reason, "rounds": rounds,
                    "games_generated": games, "best_round": best["round"] if best else None,
                    "detail": detail, "adopted_model_replaced": False, "acceptance_0018": False})


def program(root, manifest, parent, progress, state):
    config = manifest["settings"]
    producer = manifest["producer_commit"]
    start, end = config["phase_start"], config["phase_end"]
    grouping = manifest.get("phase_grouping")
    shards = list(manifest["reused"])
    prior_coverage, match_exposures, holdout_exposures, generated = None, [], [], 0
    rounds = state["rounds"]
    background = config.get("background_training")
    round_settings = config["rounds"]
    if background is not None:
        pending = [shard for stage in round_settings for shard in stage["shards"]]
        next_seed = max([0, *(shard["seed_end"] for shard in pending),
                         *(spec["seed"] + 1 for shard in shards for spec in verifier.shard_specs(shard))])
        additional_games = 0
        previous_path, validation_path = None, None
        training_inputs = {"prior_states": {}, "validation": {}}
        _, initial_snapshot = data.input_keys(argparse.Namespace(
            reserved_opening_keys=config["reserved_opening_keys"],
            exclude_exposure_keys=config["exclude_exposure_keys"]))
        known_exposures = set(initial_snapshot["excluded_keys"])
        round_settings = itertools.chain(round_settings, itertools.repeat(round_settings[-1]))
    for index, round_config in enumerate(round_settings, 1):
        progress.round = index
        folder = root / f"round-{index:03}"
        fixed = manifest["fixed"][index - 1] if background is None else None
        if fixed is not None and any(item["status"] != "ready" for item in fixed["coverage"].values()):
            return outcome(manifest, "fixed-labels-unavailable", rounds, generated, fixed["coverage"])
        if background is None:
            pending = list(round_config["shards"])
        minima = {str(phase): {s: {"rows": round_config["minimum_rows"][s],
                                  "games": round_config["minimum_games"][s]} for s in data.SPLITS}
                  for phase in range(max(10, start), end + 1)}
        if background is not None and previous_path is not None:
            # Require fresh training input for the phase group furthest from its target.
            phase = str(max(phase_results, key=lambda record: record["float_validation"]["mse"])["phase"])
            floor = minima[phase]["train"]
            floor["rows"] = max(floor["rows"], prior_coverage[phase]["train"]["unique_rows"] + 1)
        prior_trial, no_growth, trial = None, 0, 0
        while True:
            trial += 1
            path = folder / f"trial-{trial:03}"
            scale = {"shards": list(shards), "minima": minima, "prior_coverage": prior_coverage}
            common = namespaces(config, path, producer, start=start, end=end, extra_exposure=match_exposures,
                                phase_grouping=grouping)
            if background is not None:
                scale["background_training"] = {"target_mse": background["target_mse"], **training_inputs}
            args = argparse.Namespace(**common, scale=scale, scale_generation_plan=[], scale_fixed=fixed,
                                      background_training=background is not None)
            m = ensure_prepared(parent, path, f"r{index}-trial{trial}", args, table32.prepare)
            st.require(m["scale"] == scale and m["fixed_openings"] == fixed and not m["generation_plan"]
                       and m["settings"].get("phase_grouping") == grouping
                       and m.get("phase_groups") == manifest.get("phase_groups")
                       and m["candidate_executable"] == manifest["candidate"]
                       and m["baseline"] == manifest["baseline"], "trial inputs differ")
            report = training_trial(path, m, parent, progress)
            parent.computed("extraction", f"r{index}-coverage{trial}", {"report_digest": st.digest(report)})
            coverage = report["coverage"]
            if report["outcome"] == "training-complete":
                break
            stops = coverage["coverage_shortages"]
            if prior_trial is not None:
                no_growth = 0 if grew(coverage["scale_coverage"], prior_trial, previous_shortages) else no_growth + 1
            remaining = float("inf") if background is not None else manifest["limits"]["games"] - generated
            choice = next_shard(pending, stops, remaining)
            shard = None
            if no_growth < config["no_growth_shards"]:
                if choice is not None:
                    shard = pending.pop(choice)
                elif background is not None and stops:
                    limit = background["additional_games"]
                    remaining = (2**64 - 1 - next_seed if limit is None
                                 else min(limit - additional_games, 2**64 - 1 - next_seed))
                    if remaining > 0:
                        short = min(stops, key=lambda item: (item["phase"], item["split"]))
                        count = min(32, remaining)
                        shard = {"split": short["split"], "prefix_lengths": [min(58, short["phase"])],
                                 "seed_start": next_seed, "seed_end": next_seed + count}
                        next_seed += count
                        additional_games += count
                        parent.computed("generation", f"r{index}-allocation{trial}", shard)
            if shard is None:
                reason = ("no-unique-growth" if no_growth >= config["no_growth_shards"] else
                          "game-budget" if remaining == 0 or next_shard(pending, stops, float("inf")) is not None else
                          "shards-exhausted")
                return outcome(manifest, reason, rounds, generated, {"round": index, "coverage": coverage})
            prior_trial, previous_shortages = coverage["scale_coverage"], stops
            plan = inputs.shard_plan(shard)
            shard_root = folder / f"shard-{trial:03}"
            args = argparse.Namespace(**namespaces(config, shard_root, producer, start=10, end=59),
                                      scale_generation_plan=plan, background_training=background is not None)
            m = ensure_prepared(parent, shard_root, f"r{index}-shard{trial}", args, table32.prepare)
            st.require(m["generation_plan"] == plan and m["candidate_executable"] == manifest["candidate"]
                       and m["baseline"] == manifest["baseline"], "generation shard inputs differ")
            reference = shard_report(shard_root, m, parent, progress, state)
            parent.computed("generation", f"r{index}-games{trial}", reference)
            shards.append(reference)
            generated += len(plan)
            state["generated"] = generated
        prior_coverage = coverage["scale_coverage"]
        if background is not None:
            comparison_root = folder / "match"
            match = combine.compare_background(
                comparison_root, path, previous_path,
                seed=inputs.seed_stream(config["seed"], "background-match", index) % 2**64,
                pairs=background["match_pairs"], depth=4, exact_empty=0,
                forbidden=known_exposures, reserved=initial_snapshot["reserved_keys"],
                attempt=parent.attempt, progress=progress, execute=parent.execute)
            parent.computed("offline-verification", f"r{index}-match-result", {"report_digest": st.digest(match)})
            rounds.append({"round": index, "trial": trial, "match": match, "coverage": coverage,
                           "candidate": report["candidate_digest"],
                           "training_report": st.pin(path / "report.json"),
                           "candidate_artifact": st.pin(path / "candidate-artifact.json"),
                           "offline_receipt": st.pin(path / "offline-verification.receipt.json")})
            if match["outcome"] == "opening-pool-exhausted":
                return outcome(manifest, match["outcome"], rounds, generated, {"round": index})
            exposure = match["match_exposure_keys"]
            match_exposures.append(exposure["path"])
            known_exposures.update(data._keys(exposure["path"]))
            phase_results = report["phases"]
            if all(record["float_validation"]["mse"] <= background["target_mse"] for record in phase_results):
                return outcome(manifest, "target-mse-reached", rounds, generated, {"round": index})
            previous_path = path
            validation_path = validation_path or path
            prior_states, validation = table32.training_inputs(path, manifest["phase_groups"],
                                                              validation_trial=validation_path)
            training_inputs = {"prior_states": prior_states, "validation": validation}
            continue
        trained_manifest_digest = st.digest(m)
        match_root = folder / "match"
        args = argparse.Namespace(**{
            **common, "run_root": match_root, "source_root": [path], "opponent": "s0", "match_pairs": 10,
            "match_depth": None, "match_exact_empty": None, "match_gate": True,
            "early_opening": False,
            "exclude_exposure_keys": [*config["exclude_exposure_keys"], *holdout_exposures],
            "seed": inputs.seed_stream(config["seed"], "scale-match", index) % 2**64})
        comparison = ensure_prepared(parent, match_root, f"r{index}-match", args, combine.prepare)
        st.require(comparison["candidate_executable"] == manifest["candidate"]
                   and comparison["seed"] == args.seed and comparison["comparison"]["match_gate"]
                   and comparison["source_runs"][0]["manifest_digest"] == trained_manifest_digest,
                   "round comparison inputs differ")
        match = match_round(match_root, parent, progress)
        parent.computed("offline-verification", f"r{index}-match-result", {"report_digest": st.digest(match)})
        match_info = {"points": match["points"], "games": match["games"], "outcome": match["outcome"],
                      "path": str(match_root)}
        rounds.append({"round": index, "trial": trial, "match": match_info,
                       "coverage": coverage, "fixed_openings": fixed["coverage"] if fixed else {},
                       "candidate": report["candidate_digest"],
                       **({"training_report": {"path": str(path / "report.json"), "digest": st.digest(report)}}
                          if grouping is not None else {})})
        match_exposures.append(str(match_root / match["match_exposure_keys"]["path"]))
        holdout_exposures.append(str(match_root / match["exposure_keys"]["path"]))
        if match["games"] == 200 and match["points"] > 100:
            return outcome(manifest, "promising", rounds, generated, {})
    return outcome(manifest, "rounds-exhausted", rounds, generated, {})


def replay(root, manifest, progress, *, attempt=None):
    execute = attempt is not None
    driver = table32.Driver(root, manifest, execute=execute, attempt=attempt,
                            progress=lambda *_: None)
    state = {"rounds": [], "generated": 0}
    try:
        report = program(root, manifest, driver, progress, state)
        driver.computed("offline-verification", "scale-report", report)
        driver.finish()
    except table32.MissingUnit as missing:
        st.require(not execute and not (root / "report.json").exists(),
                   "scale report claims an incomplete run")
        return outcome(manifest, "saved-prefix-verified", state["rounds"], state["generated"],
                       {"round": progress.round, "stage": missing.phase, "unit": missing.unit,
                        "prefix_digest": driver.journal.previous})
    if execute:
        st.atomic(root / "report.json", report, once=True)
    elif manifest["settings"].get("background_training") and not (root / "report.json").is_file():
        return outcome(manifest, "saved-prefix-verified", state["rounds"], state["generated"],
                       {"round": progress.round, "stage": "offline-verification",
                        "unit": "scale-report-file", "prefix_digest": driver.journal.previous})
    elif (root / "report.json").exists():
        st.require(st.read(root / "report.json") == report, "scale report differs from replay")
    return report


def verify(root):
    root = absolute(root).resolve()
    manifest = load(root)
    verifier.verify_attempts(root, manifest)
    if manifest["settings"].get("background_training") and not (root / "report.json").is_file():
        for path in (root / "attempts").glob("[0-9]*/completion.json"):
            st.require(st.read(path)["status"] != "complete", "completed training report is missing")
    report = replay(root, manifest, Progress(10))
    stop_path = root / "resource-stop.json"
    if stop_path.exists():
        attempt = sorted((root / "attempts").glob("[0-9]*"))[-1]
        failure = st.read(attempt / "completion.json")
        expected = resource_stop(manifest, failure, report)
        st.require(st.read(stop_path) == expected, "resource stop evidence differs")
        return expected
    return report


def resource_stop(manifest, failure, prefix):
    st.require(failure == st.seal(failure) and failure["manifest_digest"] == st.digest(manifest)
               and failure["status"] == "failed", "scale resource failure evidence differs")
    return st.seal({"manifest_digest": st.digest(manifest), "outcome": "resource-budget",
                    "reason": failure["reason"], "attempt": failure["digest"], "verified_prefix": prefix})


def supervisor_progress(context, elapsed, status):
    return (f"table32-scale round={context.get('round', 0)} stage={context['phase']} "
            f"unit={context['unit']} completed={context.get('completed', 0)} "
            f"total={context.get('total', 1)} elapsed_seconds={elapsed:.3f} "
            f"status={status} elapsed={format_elapsed(elapsed)}")


def run(root, *, every=10):
    root = absolute(root).resolve()
    manifest = load(root)
    if (root / "report.json").exists() or (root / "resource-stop.json").exists():
        return verify(root)
    progress = Progress(every)
    background = manifest["settings"].get("background_training")
    options = ({"attempt_wall_seconds": 0, "min_free_bytes": background["min_free_bytes"]}
               if background is not None else {})
    prior_attempt = max((root / "attempts").glob("[0-9]*"), default=None)
    if background is not None and (root / "unit-head.json").is_file():
        # Validate terminal artifacts before starting a new attempt when the
        # previous worker completed or was interrupted during publication.
        completion = prior_attempt / "completion.json" if prior_attempt is not None else None
        if completion is not None and completion.is_file():
            st.require(st.read(completion)["status"] != "complete", "completed training report is missing")
    try:
        def worker(attempt):
            progress.attempt = attempt
            report = replay(root, manifest, progress, attempt=attempt)
            progress("verification", "scale-report", 1, 1, "complete")
            progress.emit("verification", "scale-report", 1, 1, "stopped")
            return report

        process.supervise(root, manifest, worker, progress_every=every, format_progress=supervisor_progress,
                          **options)
    except training.TrainingError:
        attempts = sorted((root / "attempts").glob("[0-9]*"))
        if not attempts or attempts[-1] == prior_attempt or not (attempts[-1] / "completion.json").exists():
            raise
        failure = st.read(attempts[-1] / "completion.json")
        if failure["reason"] not in ("cumulative wall budget exceeded", "producer RSS budget exceeded",
                                      "child process group RSS budget exceeded", "insufficient free disk capacity"):
            raise
        prefix = verify(root)
        report = resource_stop(manifest, failure, prefix)
        if background is None:
            st.atomic(root / "resource-stop.json", report, once=True)
        progress.round = prefix["detail"].get("round", 0)
        progress.emit("verification", report["reason"].replace(" ", "-"), 0, 1, "stopped")
        return report
    return st.read(root / "report.json")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "run", "resume", "verify"):
        command = commands.add_parser(action)
        command.add_argument("--run-root", type=Path, required=True)
        if action == "prepare":
            command.add_argument("--config", type=Path, required=True)
        elif action != "verify":
            command.add_argument("--progress-every", type=inputs.rf.positive_interval, default=10)
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            result = prepare(args.run_root, st.read(args.config))
        elif args.action == "verify":
            result = verify(args.run_root)
        else:
            result = run(args.run_root, every=args.progress_every)
    except (training.TrainingError, ValueError, OSError, KeyError, TypeError) as error:
        print(f"table32-scale error: {error}", file=sys.stderr)
        return 2
    print(f"table32-scale {args.action} root={args.run_root} digest={st.digest(result)} "
          f"outcome={result.get('outcome', 'prepared')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
