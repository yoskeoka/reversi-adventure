"""Prepare/run/resume the isolated table32 cycle; real execution is human-operated."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import table32_data
import table32_extract as extraction
import table32_inputs as inputs
import table32_model as model
import table32_optimizer as optimizer
import table32_oracle_compat as oracle_compat
import table32_store as st
from progress_time import format_elapsed
import training


def source_hashes(checkout=None):
    root = Path(__file__).resolve().parents[2] if checkout is None else Path(checkout)
    paths = list((root / "tools/reversi-ai-training").glob("*.py"))
    paths += list((root / "rust/reversi-ai").rglob("*.rs"))
    paths += [root / "rust/reversi-ai/data/table32-catalog.json", root / "Cargo.lock",
              root / "tools/reversi-ai-oracle/oracle.py"]
    return {str(p.relative_to(root)): training.sha256_file(p) for p in sorted(paths)}


def clean_commit():
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(["git", "-C", str(root), "status", "--porcelain"],
                            capture_output=True, text=True, check=True)
    st.require(not result.stdout.strip(), "table32 prepare/run requires a clean producer checkout")
    return subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()


def historical(source_manifest, comparison_root, evaluation_root, *, runtime_receipt,
               expected_oracle_identity=None, seed=inputs.SEED):
    """Read completed saved evidence without reconstructing previous runs."""
    source_manifest = Path(source_manifest).resolve()
    source_root = source_manifest.parent
    comparison_root, evaluation_root = Path(comparison_root), Path(evaluation_root)
    oracle_identity = oracle_compat.verify_source_identity(source_manifest, runtime_receipt)
    if expected_oracle_identity is not None:
        st.require(oracle_identity == expected_oracle_identity, "Oracle identity differs")
    source = st.read(source_manifest)
    source_report = st.read(source_root / "report.json")
    st.require(source_report.get("run_status") == "complete"
               and source_report.get("selected_artifact") == "candidate", "source run incomplete")
    receipt_digest = source_report["phase_receipts"]["self-play"]
    attempts = []
    for path in sorted((source_root / "phases/self-play").glob("attempt-*/receipt.json")):
        receipt = st.read(path)
        if (receipt.get("phase") == "self-play" and receipt.get("status") == "complete"
                and receipt.get("receipt_digest") == receipt_digest):
            attempts.append(path)
    st.require(len(attempts) == 1, "completed self-play receipt missing or ambiguous")
    games_path = attempts[0].parent / "games.jsonl"
    games = training.read_jsonl(games_path)
    exposures = set()
    for values in source_report["exposure_keys"].values():
        exposures.update(values)
    verified = source["verified_bundle"]
    for values in verified["exposure_keys"].values():
        exposures.update(values)
    exposures.update(verified["acceptance_reservation"]["keys"])
    rows = {name: st.read(comparison_root / f"{name}.json")
            for name in ("teachers", "validation", "held_out")}
    for values in rows.values():
        exposures.update(inputs.position_key(row["board"], row["side"]) for row in values)
    files = [source_manifest, source_root / "report.json", attempts[0], games_path,
             comparison_root / "prepare.receipt.json"]
    files.extend(comparison_root / f"{name}.json" for name in rows)
    for root in (comparison_root, evaluation_root):
        report_path = root / "report.json"
        st.require(st.read(report_path).get("status") == "complete", "historical runs incomplete")
        files.extend((report_path, root / "manifest.json", root / "offline-verification.receipt.json"))
        for name in ("games.jsonl", "oracle-games.jsonl"):
            path = root / "matches" / name
            if path.is_file():
                files.append(path)
    for root in (comparison_root, evaluation_root):
        exposures.update(verified_match_exposure_keys(root))
        manifest = training.read_json(Path(root) / "manifest.json")
        for name, pairs in manifest.get("matches", {}).get("openings", {}).items():
            for pair in pairs:
                for opening in pair:
                    exposures.add(inputs.position_key(opening["board"], opening["side"]))
    corpus_path = Path(source["inputs"]["corpus"]["path"])
    golden_path = Path(source["inputs"]["golden"]["path"])
    files.extend((corpus_path, golden_path))
    snapshot = {"preflight_roots": inputs.preflight_roots(games,seed=seed),
                "validation": rows["validation"], "held_out": rows["held_out"],
                "corpus": training.read_jsonl(corpus_path), "golden": training.read_jsonl(golden_path),
                "excluded_keys": sorted(exposures)}
    return {"policy": "saved-completed-v1", "files": [st.pin(p) for p in files],
            "oracle_source_identity": oracle_identity,
            "source_manifest": st.pin(source_manifest),
            "comparison_report": st.pin(Path(comparison_root) / "report.json"),
            "evaluation_report": st.pin(Path(evaluation_root) / "report.json")}, snapshot


def verified_match_exposure_keys(root):
    """Collect positions recorded in completed historical match artifacts."""
    keys=set()
    for name in ("games.jsonl","oracle-games.jsonl"):
        path=Path(root)/"matches"/name
        if not path.is_file():
            continue
        for game in training.read_jsonl(path):
            keys.add(inputs.position_key(game["start_board"],game["start_side"]))
            keys.update(inputs.position_key(row["board"],row["side"]) for row in game["decisions"])
            keys.update(inputs.position_key(game["terminal_board"],side) for side in ("B","W"))
    return keys


def settings(args):
    names = ("train_per_prefix", "validation_per_prefix", "test_per_prefix", "early_positions",
             "early_candidates_per_phase", "pool_sequences", "max_steps", "max_proposals",
             "decision_timeout_seconds", "time_limit_ms", "node_limit")
    value = {name: getattr(args, name) for name in names}
    for split in ("validation", "test"):
        key = f"{split}_per_prefix"
        if value[key] is None:
            value[key] = 32 if getattr(args, "data_0058", False) else inputs.SPLIT_COUNTS[split]
    resources = ("decision_timeout_seconds", "time_limit_ms", "node_limit")
    st.require(all(type(v) is int and (v >= 0 if k in resources else v > 0)
                   for k, v in value.items()), "invalid settings")
    for name in resources:
        if value[name] == 0:
            value[name] = None
    st.require(value["early_positions"] >= 12, "invalid early position limit")
    bounded = value["time_limit_ms"] is not None
    st.require((value["node_limit"] is not None) == bounded
               and (value["decision_timeout_seconds"] is not None) == bounded
               and (not bounded or value["decision_timeout_seconds"] * 1000 > value["time_limit_ms"]),
               "search limits must all be zero or all positive with timeout exceeding search time")
    grouping = getattr(args, "phase_grouping", None)
    if grouping is not None:
        st.require(grouping == model.FIVE_PLY, "unknown table32 phase grouping")
        value["phase_grouping"] = grouping
    if getattr(args, "data_0058", False):
        return table32_data.settings(args, value)
    st.require(not getattr(args, "exclude_exposure_keys", None) and
        all(getattr(args, name, None) is None for name in
            ("fixed_opening_corpus", "fixed_opening_labels", "fixed_opening_limit_per_phase",
             "reserved_opening_keys", *(f"minimum_{s}_rows" for s in table32_data.SPLITS))),
        "0058 inputs require --data-0058")
    start = getattr(args, "phase_start", None)
    end = getattr(args, "phase_end", None)
    prefix = getattr(args, "generation_prefix", None)
    if any(v is not None for v in (start, end, prefix)):
        st.require(all(type(v) is int for v in (start, end, prefix))
                   and 0 <= prefix <= start <= end <= 59 and prefix <= 58,
                   "partial training requires valid phase-start, phase-end and generation-prefix")
        st.require(end >= 12 or getattr(args, "training_only", False), "partial evaluation requires phase-end >= 12: "
                   "depth-4 matches require independent openings at phase 8 or later")
        value["target_phases"] = list(range(start, end + 1))
        value["generation_prefix"] = prefix
        value["teacher_exact_solver_empty_squares"] = 20
    if getattr(args, "training_only", False):
        st.require("target_phases" in value, "training-only requires partial phase selection")
        value["training_only"] = True
    if getattr(args, "opening_coverage", False):
        st.require(value.get("training_only", False), "opening coverage requires training-only partial selection")
        duplicate_limit = getattr(args, "duplicate_limit", 10)
        attempt_limit = getattr(args, "coverage_attempt_limit", 10000)
        st.require(type(duplicate_limit) is int and duplicate_limit > 0
                   and type(attempt_limit) is int and attempt_limit > 0,
                   "coverage limits must be positive")
        value["opening_coverage"] = {"version": "opening-coverage-v1",
                                     "duplicate_limit": duplicate_limit, "attempt_limit": attempt_limit}
    return value


def configured_phase_groups(config):
    phases = config.get("target_phases", list(range(model.PHASE_COUNT)))
    grouping = config.get("phase_grouping")
    if grouping is None:
        return [[phase] for phase in phases]
    groups = model.phase_groups(phases[0], phases[-1], grouping)
    st.require([phase for group in groups for phase in group] == phases, "non-contiguous grouped phases")
    return groups


def phase_group_fields(config):
    return {"phase_groups": configured_phase_groups(config)} if "phase_grouping" in config else {}


def prepare(args):
    import table32_players as players

    root = args.run_root.resolve()
    checkout = Path(__file__).resolve().parents[2]
    st.require(args.run_root.is_absolute() and root != checkout and checkout not in root.parents,
               "run root must be an absolute checkout-external path")
    st.require(not root.exists(), "run root exists; resume it or choose a new root")
    config = settings(args)
    candidate_commit = candidate_source_commit(args.candidate_source_commit)
    candidate = st.pin(args.candidate_executable)
    st.require(os.access(candidate["path"], os.X_OK), "candidate executable is not executable")
    if "target_phases" in config:
        help_result = subprocess.run([candidate["path"], "--help"], capture_output=True,
                                     text=True, timeout=10, check=False)
        st.require(help_result.returncode == 0 and "trained-table32-partial" in help_result.stdout
                   and "--fallback-artifact" in help_result.stdout,
                   "candidate executable does not support partial table32 and fallback")
    seed=training.require_int(args.seed,"seed",0,2**64-1)
    producer = getattr(args, "scale_producer", None) or clean_commit()
    baseline = st.pin(checkout / "models/trained/0019-20261020-02.json")
    st.require(baseline["sha256"] == st.BASELINE_SHA, "adopted S0 changed")
    if "data_0058" in config:
        return table32_data.prepare(root, args, config, baseline, candidate, candidate_commit,
                                    producer, seed, source_hashes(), phase_group_fields=phase_group_fields(config))
    st.require(all(getattr(args, name) is not None for name in ("source_manifest",
        "source_comparison_root", "source_evaluation_root", "oracle_runtime_receipt")),
        "0054/0056 prepare requires historical roots and an Oracle runtime receipt")
    originals, snapshot = historical(args.source_manifest, args.source_comparison_root,
                                      args.source_evaluation_root,
                                      runtime_receipt=args.oracle_runtime_receipt, seed=seed)
    oracle_identity = originals["oracle_source_identity"]
    runtime = oracle_identity["runtime"]
    prefixes = (config["generation_prefix"],) if "target_phases" in config else inputs.PREFIX_LENGTHS
    coverage = None
    if "opening_coverage" in config:
        # Sampling is journaled under the execution attempt, not performed by prepare.
        specs = []
    else:
        specs = inputs.generation_plan(seed, config["train_per_prefix"],
                                       config["validation_per_prefix"], config["test_per_prefix"], prefixes)
    limits = {**st.LIMITS, "games": config["opening_coverage"]["attempt_limit"] if "opening_coverage" in config else len(specs), "early_labels": config["early_positions"],
              "training_steps_per_phase": config["max_steps"],
              "export_proposals_per_phase": config["max_proposals"],
              "wall_seconds": args.max_wall_seconds, "producer_rss_kib": args.producer_rss_kib,
              "child_rss_kib": args.child_rss_kib}
    st.require(all(type(v) is int and v > 0 for v in limits.values()), "invalid explicit resource budget")
    manifest = {"version": st.VERSION, "score_contract": training.SCORE_CONTRACT,
                "producer_commit": producer, "sources": source_hashes(), "seed": seed,
                "catalog_digest": model.CATALOG_DIGEST, "baseline": baseline,
                "candidate_executable": candidate,
                "candidate_source_commit": candidate_commit,
                "oracle_runtime_receipt": st.pin(args.oracle_runtime_receipt),
                "oracle_runtime": runtime, "oracle_source_identity": oracle_identity,
                "oracle_profile": players.oracle.profile_metadata(players.full_solve_profile()),
                "historical": originals, "snapshot_digest": st.digest(snapshot),
                "settings": config, "limits": limits, "generation_plan": specs,
                **phase_group_fields(config),
                "input_kind": "production", "acceptance_reservation": "not-yet-selected",
                "production_authorized": False}
    import_root = getattr(args, "import_games_from", None)
    if import_root is not None:
        st.require("target_phases" in config, "import requires partial training")
        st.require("opening_coverage" not in config, "opening coverage does not support imported games")
        import table32_import
        manifest["imported_games"] = table32_import.completed_games(
            import_root, teacher_settings=inputs.search_settings(inputs.TEACHER_SETTINGS, config),
            baseline=baseline, target_phases=config["target_phases"])
        imported_ids = {game["spec"]["game_id"]
                        for game in manifest["imported_games"]["games"]}
        overlap = sorted(imported_ids.intersection(spec["game_id"] for spec in specs))
        st.require(not overlap,
                   "imported game IDs collide with planned games: " + ", ".join(overlap))
    root.mkdir(parents=True, exist_ok=False)
    st.atomic(root / "snapshot.json", snapshot, once=True)
    st.atomic(root / "manifest.json", manifest, once=True)
    st.atomic(root / "prepare.receipt.json", st.seal({"manifest_digest": st.digest(manifest),
               "snapshot_digest": st.digest(snapshot)}), once=True)
    return manifest


def load(root, *, verify_originals=True, _expected_sources=None):
    root = Path(root)
    manifest = st.read(root / "manifest.json")
    candidate_source_commit(manifest.get("candidate_source_commit"))
    st.require(manifest["version"] == st.VERSION and manifest["score_contract"] == training.SCORE_CONTRACT
               and type(manifest["seed"]) is int and 0<=manifest["seed"]<2**64
               and manifest["catalog_digest"] == model.CATALOG_DIGEST
               and manifest["sources"] == (source_hashes() if _expected_sources is None else _expected_sources),
               "table32 producer/feature/seed identity changed; use a new root")
    st.require(st.read(root / "prepare.receipt.json") == st.seal({"manifest_digest": st.digest(manifest),
               "snapshot_digest": manifest["snapshot_digest"]}), "prepare receipt differs")
    st.require(manifest.get("phase_groups") == phase_group_fields(manifest["settings"]).get("phase_groups"),
               "table32 phase group membership differs")
    if "data_0058" in manifest["settings"]:
        return manifest, table32_data.load(root, manifest)
    for name in ("baseline", "candidate_executable", "oracle_runtime_receipt"):
        st.check_pin(manifest[name])
    st.require(os.access(manifest["candidate_executable"]["path"], os.X_OK),
               "candidate executable is not executable")
    st.require(manifest["baseline"]["sha256"] == st.BASELINE_SHA, "baseline pin differs")
    source_manifest_path = manifest["historical"]["source_manifest"]["path"]
    oracle_identity = oracle_compat.verify_source_identity(
        source_manifest_path, manifest["oracle_runtime_receipt"]["path"])
    st.require(oracle_identity == manifest["oracle_source_identity"]
               and oracle_identity["runtime"] == manifest["oracle_runtime"],
               "table32 Oracle source/runtime identity differs")
    snapshot = st.read(root / "snapshot.json")
    st.require(st.digest(snapshot) == manifest["snapshot_digest"], "snapshot digest differs")
    if verify_originals:
        original = manifest["historical"]
        st.require(original.get("policy") == "saved-completed-v1", "unsupported historical evidence policy")
    return manifest, snapshot


def candidate_source_commit(value):
    st.require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value) is not None,
               "candidate source commit must be a 40-character lowercase Git commit ID")
    return value


class MissingUnit(Exception):
    def __init__(self, phase, unit):
        self.phase, self.unit = phase, unit
        super().__init__(f"missing unit phase={phase} unit={unit}")


class Driver:
    """One event program used by execution and process-free semantic replay."""
    def __init__(self, root, manifest, *, execute=False, every=1, attempt=None, providers=None, resume_from=None, progress=None):
        self.root, self.m = Path(root), manifest
        self.journal = st.Journal(root, manifest, every, progress=progress)
        self.existing = iter(self.journal.entries())
        self.execute, self.attempt, self.providers = execute, attempt, providers
        self.at_end = False
        self.resume_from = resume_from

    def unit(self, phase, name, produce, validate, n=1, total=1, *, completed=None):
        self.journal.progress(phase, name, max(0, n-1), total,
                              "running" if n == 1 or self.journal.phase != phase else "saved")
        if self.attempt and self.journal.report_progress is None:
            st.atomic(self.attempt / "progress.json", {"phase": phase, "unit": name})
        try:
            entry = next(self.existing) if not self.at_end else None
        except StopIteration:
            self.at_end, entry = True, None
        if entry is not None:
            st.require(entry["phase"] == phase and entry["unit"] == name,
                       f"completed prefix differs at {phase}/{name}")
            validate(entry["value"])
            return entry["value"]
        if not self.execute:
            raise MissingUnit(phase, name)
        if self.resume_from is not None:
            st.require(st.PHASES.index(phase) >= st.PHASES.index(self.resume_from),
                       f"cannot skip missing {phase}/{name}; resume from {phase}")
            self.resume_from = None
        try:
            if self.attempt:
                import resource
                started=time.monotonic()
                own_before=resource.getrusage(resource.RUSAGE_SELF)
                child_before=resource.getrusage(resource.RUSAGE_CHILDREN)
            value = produce()
            validate(value)
            self.journal.save(phase, name, value, completed(value) if completed else n, total)
            if self.attempt:
                own=resource.getrusage(resource.RUSAGE_SELF)
                children=resource.getrusage(resource.RUSAGE_CHILDREN)
                with (self.attempt/"unit-resources.jsonl").open("ab") as stream:
                    stream.write(st.blob({"phase":phase,"unit":name,"receipt_index":self.journal.cursor-1,
                        "wall_seconds":time.monotonic()-started,
                        "producer_cpu_seconds":own.ru_utime+own.ru_stime-own_before.ru_utime-own_before.ru_stime,
                        "reaped_children_cpu_seconds":children.ru_utime+children.ru_stime-child_before.ru_utime-child_before.ru_stime,
                        "producer_peak_rss_kib":own.ru_maxrss,
                        "child_peak_rss_kib":children.ru_maxrss,
                        "resource_note":"child CPU/peak includes reaped children; live process-group samples are in resources.json"}))
            return value
        except BaseException as error:
            error.phase, error.unit = phase, name
            raise

    def computed(self, phase, name, value, n=1, total=1):
        return self.unit(phase, name, lambda: value,
                         lambda saved: st.require(st.blob(saved) == st.blob(value), f"{phase}/{name} arithmetic differs"), n, total)

    def finish(self):
        if not self.at_end:
            try:
                next(self.existing)
                raise ValueError("unexpected completed units after final state")
            except StopIteration:
                pass


def _events(root, start, end, field=None):
    for index in range(start, end):
        value = st.read(Path(root) / "units" / f"{index:07d}.json")["value"]
        yield value if field is None else value[field]


def phase_metric(rows, weights):
    return optimizer.loss(rows, weights, integer=True)


def phase_precision_metrics(rows, floats, integers):
    """Measure parameter quantization, prediction clipping, and runtime rounding."""
    names = ("float_raw32", "export_raw32", "float_to_export_raw32",
             "float_clipped_disc", "export_clipped_disc", "runtime_disc",
             "export_to_runtime_disc")
    sums = {name: {"squared_error": 0.0, "absolute_error": 0.0} for name in names}
    clipped_float, clipped_export = 0, 0
    for row in rows:
        raw_float = sum(floats.get(i, 0) for i in row["features"])
        raw_export = sum(integers.get(i, 0) for i in row["features"])
        clipped_float += abs(raw_float) > optimizer.RAW_LIMIT
        clipped_export += abs(raw_export) > optimizer.RAW_LIMIT
        float_disc = max(-optimizer.RAW_LIMIT, min(optimizer.RAW_LIMIT, raw_float)) / 32
        export_disc = max(-optimizer.RAW_LIMIT, min(optimizer.RAW_LIMIT, raw_export)) / 32
        runtime = optimizer.runtime_score(raw_export)
        target = row["target"]
        errors = {"float_raw32": target * 32 - raw_float,
                  "export_raw32": target * 32 - raw_export,
                  "float_to_export_raw32": raw_float - raw_export,
                  "float_clipped_disc": target - float_disc,
                  "export_clipped_disc": target - export_disc,
                  "runtime_disc": target - runtime,
                  "export_to_runtime_disc": export_disc - runtime}
        for name, error in errors.items():
            sums[name]["squared_error"] += error * error
            sums[name]["absolute_error"] += abs(error)
    count = len(rows)
    for name, value in sums.items():
        value.update({"count": count, "units": "raw32" if name.endswith("raw32") else "disc",
                      "mse": value["squared_error"] / count if count else None,
                      "mae": value["absolute_error"] / count if count else None})
    return {"errors": sums,
            "prediction_clipping": {"rows": count,
                "float_count": clipped_float, "export_count": clipped_export,
                "float_rate": clipped_float / count if count else None,
                "export_rate": clipped_export / count if count else None}}


class OpeningPoolExhausted(ValueError):
    pass


def opening_plan(seed, forbidden, *, prefix_min=12, prefix_max=30, pairs=100, reserved=()):
    import random
    rng = random.Random(inputs.seed_stream(seed, "independent-match"))
    result, seen = [], set(forbidden)
    for attempt in range(10000):
        spec = {"prefix_length": prefix_min + rng.randrange(prefix_max - prefix_min + 1),
                "stream_seed": rng.getrandbits(256)}
        try:
            opening = inputs.random_prefix(spec)
        except training.TrainingError:
            continue
        key = inputs.position_key(opening["board"], opening["side"])
        if (key in seen or not inputs.rf.legal_moves(opening["board"], opening["side"])
                or inputs.intersects_reservation(opening, reserved)):
            continue
        result.append({**opening, "canonical_key": key, "attempt": attempt})
        seen.add(key)
        if len(result) == pairs:
            return result
    raise OpeningPoolExhausted("independent match opening pool exhausted")


def match_game(index, opening, choose, config=None):
    board, side, decisions = opening["board"], opening["side"], []
    if config is None:
        config = {**inputs.TEACHER_SETTINGS, "opening_depth": 12, "midgame_depth": 12,
                  "endgame_depth": 12, "exact_solver_empty_squares": 16}
    while inputs.rf.legal_moves(board, side) or inputs.rf.legal_moves(board, inputs.rf.other(side)):
        st.require(len(decisions) < 120, "match decision cap exceeded")
        player = "candidate" if (side == "B") == (index % 2 == 0) else "baseline"
        identifier = f"match-{index:03d}-{len(decisions):03d}"
        decision = choose(player, identifier, board, side, config)
        decisions.append({"board": board, "side": side, "player": player, **decision})
        board, side = inputs.advance(board, side, decision["move"])
    score = training.terminal_score(board, "B") * (1 if index % 2 == 0 else -1)
    return {"index": index, "pair": index//2, "opening": opening, "decisions": decisions,
            "terminal_board": board, "score_candidate": score,
            "points": 1 if score > 0 else .5 if score == 0 else 0}


def learning_rows(folder, split, phases):
    return [row for phase in phases for row in extraction.phase_rows(folder, split, phase)]


def learning_checkpoint(driver, grouped, stage, name, calculate, n=1, total=1, *, completed=None):
    if grouped and driver.execute:
        # The manifest and extraction receipts pin inputs and membership. Resume
        # reads the chained checkpoints; offline replay recalculates the arithmetic.
        return driver.unit(stage, name, calculate, lambda _: None, n, total, completed=completed)
    return driver.computed(stage, name, calculate(), n, total)


def trained_state_paths(trial, phase):
    folder = Path(trial) / "trained-phases"
    return folder / f"p{phase:02}.json", folder / f"p{phase:02}-train-keys.json"


def training_inputs(trial, groups, *, validation_trial=None):
    """Pin each group's trained state, cumulative keys and frozen validation rows."""
    source = Path(trial if validation_trial is None else validation_trial) / "extracted"
    prior, validation = {}, {}
    for phases in groups:
        state_path, keys_path = trained_state_paths(trial, phases[0])
        prior[str(phases[0])] = {"state": st.pin(state_path), "keys": st.pin(keys_path),
                                 "steps": st.read(state_path)["background"]["steps"]}
        validation.update({str(phase): st.pin(source / f"validation-{phase:02}.jsonl") for phase in phases})
    return prior, validation


def validation_rows(folder, phases, background):
    if background is None or not background["validation"]:
        return learning_rows(folder, "validation", phases)
    rows = []
    for phase in phases:
        path = st.check_pin(background["validation"][str(phase)])
        st.require(path.name == f"validation-{phase:02}.jsonl", "frozen validation phase differs")
        rows.extend(extraction.phase_rows(path.parent, "validation", phase))
    return rows


def learn_background_phase(driver, phases, train, validation, background, global_step):
    phase = phases[0]
    max_steps = driver.m["settings"]["max_steps"]
    target = background["target_mse"]
    st.require(type(target) in (int, float) and math.isfinite(target) and target >= 0,
               "background target MSE must be finite and nonnegative")
    st.require(validation, f"validation input unavailable for phase {phase:02}-{phases[-1]:02}")
    current_keys = {row["canonical_key"] for row in train}
    previous_ref = background["prior_states"].get(str(phase))
    previous, old_keys, progress = None, [], {"steps": 0, "train_rows_seen": 0}
    if previous_ref is not None:
        previous = st.read(st.check_pin(previous_ref["state"]))
        old_keys = st.read(st.check_pin(previous_ref["keys"]))
        progress = previous["background"]
        st.require(previous["phase"] == phase and previous["complete"]
                   and previous["max_steps"] == max_steps
                   and progress["steps"] == previous_ref["steps"]
                   and progress["validation_input_digest"] == st.digest(validation)
                   and progress["train_unique"] == len(old_keys)
                   and progress["seen_keys_digest"] == st.digest(old_keys),
                   "previous trained phase inputs differ")
    previous_steps = progress["steps"]
    all_keys = sorted(current_keys.union(old_keys))
    st.require(current_keys.isdisjoint(row["canonical_key"] for row in validation),
               f"frozen validation overlaps training in phase {phase:02}-{phases[-1]:02}")
    identity = {"train_input_digest": st.digest(train), "validation_input_digest": st.digest(validation),
                "train_unique": len(all_keys), "seen_keys_digest": st.digest(all_keys)}

    def initialize():
        if previous is not None and progress["train_input_digest"] == identity["train_input_digest"]:
            return previous
        state = optimizer.initial_state(train, validation, phase=phase, max_steps=max_steps, previous=previous)
        state["background"] = {**progress, **identity, "global_step": global_step}
        return state

    state = learning_checkpoint(driver, True, "phase-training", f"p{phase:02}-initial", initialize, 0, max_steps)
    while not state["complete"]:
        ordinal = state["step"] + 1
        state = learning_checkpoint(driver, True, "phase-training", f"p{phase:02}-s{ordinal:04}",
            lambda: optimizer.background_step(state, train, validation, target), ordinal, max_steps,
            completed=lambda saved: saved["step"])
        if driver.execute and driver.at_end and state["step"] == ordinal:
            progress = state["background"]
            mse = state["validation_loss"]["mse"]
            elapsed = format_elapsed(time.monotonic() - driver.journal.started)
            print(f"table32-training phase={phase:02}-{phases[-1]:02} step={progress['global_step']} "
                  f"train_unique={progress['train_unique']} train_rows_seen={progress['train_rows_seen']} "
                  f"validation_rows={len(validation)} validation_mse={mse:.3f} target_mse={target:.3f} "
                  f"mse_gap={mse-target:.3f} elapsed={elapsed}", flush=True)
    if driver.execute:
        driver.journal.progress("phase-training", f"p{phase:02}-{state['stop_reason']}",
                                state["step"], max_steps, "complete")
    state_path, keys_path = trained_state_paths(driver.root, phase)
    values = {state_path: state, keys_path: all_keys}

    def publish():
        for path, value in values.items():
            st.atomic(path, value, once=True)
        return {path.name: st.pin(path) for path in values}

    def validate(pins):
        st.require(set(pins) == {path.name for path in values}, "trained phase file pins differ")
        for path, value in values.items():
            st.require(st.check_pin(pins[path.name]) == path and st.read(path) == value,
                       f"committed trained phase file differs: {path}")

    driver.unit("phase-training", f"p{phase:02}-final-state", publish, validate)
    return global_step + state["background"]["steps"] - previous_steps


def learn_phases(driver, folder, group_inputs=()):
    """Learn each group before export, retaining one float state at a time.

    Final state files are materializations of the verified receipt chain, not
    independent authority.  Export wall slices charge only newly executed
    proposals; revalidating an existing prefix cannot consume that slice.
    """
    m, config = driver.m, driver.m["settings"]
    states = driver.root / "trained-phases"
    grouped = "phase_grouping" in config
    background = (m.get("scale") or {}).get("background_training")
    groups = configured_phase_groups(config)
    if grouped:
        st.require([record["phases"] for record in group_inputs] == groups, "grouped extraction membership differs")
    if background is not None:
        st.require(grouped and (not background["prior_states"] or
                   set(background["prior_states"]) == {str(group[0]) for group in groups})
                   and (not background["validation"] or
                   set(background["validation"]) == {str(phase) for group in groups for phase in group})
                   and bool(background["prior_states"]) == bool(background["validation"]),
                   "background phase inputs differ")
        global_step = sum(record["steps"] for record in background["prior_states"].values())
    for phases in groups:
        phase = phases[0]
        if phase == 0 and "opening_coverage" in config:
            driver.computed("phase-training", "p00-fixed-zero", {"phase": 0, "source": "fixed-zero", "trained": False})
            continue
        train = learning_rows(folder, "train", phases)
        validation = validation_rows(folder, phases, background)
        if background is not None:
            global_step = learn_background_phase(driver, phases, train, validation, background, global_step)
            continue
        state = learning_checkpoint(driver, grouped, "phase-training", f"p{phase:02}-initial",
            lambda: optimizer.initial_state(train, validation, phase=phase, max_steps=config["max_steps"]),
            0 if grouped else 1, config["max_steps"] if grouped else 1)
        while not state["complete"]:
            # Early stopping is deterministic from the saved state and rows.
            # Use a step ordinal in grouped receipts so resume can fetch the
            # checkpoint before calculating the next Adam update.
            if grouped:
                ordinal = state["step"] + 1
                state = learning_checkpoint(driver, True, "phase-training", f"p{phase:02}-s{ordinal:04}",
                    lambda: optimizer.train_step(state, train, validation), ordinal, config["max_steps"],
                    completed=lambda saved: saved["step"])
            else:
                following = optimizer.train_step(state, train, validation)
                updated = following["step"] > state["step"]
                name = f"p{phase:02}-s{following['step']:04}" if updated else f"p{phase:02}-validation-stop"
                state = driver.computed("phase-training", name, following,
                                        following["step"], config["max_steps"])
        if grouped and driver.execute:
            driver.journal.progress("phase-training", f"p{phase:02}-{state['stop_reason']}",
                                    state["step"], config["max_steps"], "complete")
        path = states / f"p{phase:02}.json"
        if driver.execute:
            st.atomic(path, state, once=True)
        else:
            if not path.is_file():
                raise MissingUnit("phase-training", f"p{phase:02}-final-state")
            st.require(st.read(path) == state, f"final trained phase materialization differs: {phase}")
        del state, train, validation
    phase_weights, phase_diagnostics = {}, []
    for phases in groups:
        phase = phases[0]
        if phase == 0 and "opening_coverage" in config:
            fixed = {"phase": 0, "source": "fixed-zero", "trained": False, "weights": {}}
            driver.computed("export", "p00-fixed-zero", fixed)
            phase_weights["0"] = {}
            phase_diagnostics.append(fixed)
            continue
        train = learning_rows(folder, "train", phases)
        validation = validation_rows(folder, phases, background)
        state = st.read(states / f"p{phase:02}.json")
        exported = learning_checkpoint(driver, grouped, "export", f"p{phase:02}-initial",
            lambda: optimizer.initial_export(state, train, seed=inputs.seed_stream(m["seed"], "export", phase),
                                             max_proposals=config["max_proposals"]),
            0 if grouped else 1, config["max_proposals"] if grouped else 1)
        slice_started = None
        while not exported["complete"]:
            proposal_started = time.monotonic() if driver.execute else None
            ordinal = exported["tries"] + 1
            exported = learning_checkpoint(driver, grouped, "export", f"p{phase:02}-t{ordinal:04}",
                       lambda: optimizer.export_step(exported, train), ordinal, config["max_proposals"])
            if driver.execute and driver.at_end:
                if slice_started is None:
                    slice_started = proposal_started
                if time.monotonic()-slice_started >= 60 and not exported["complete"]:
                    return phase_weights, phase_diagnostics, phase
        if grouped and driver.execute:
            driver.journal.progress("export", f"p{phase:02}-complete",
                                    exported["tries"], config["max_proposals"], "complete")
        weights = optimizer.exported_weights(exported)
        phase_weights.update({str(member): weights for member in phases})
        floats = dict(zip(state["indices"], state["weights"]))
        occurrence, capped_occurrence = {}, {}
        for count, capped in zip(state["counts"], state["capped_counts"]):
            occurrence[str(count)] = occurrence.get(str(count), 0) + 1
            capped_occurrence[str(capped)] = capped_occurrence.get(str(capped), 0) + 1
        unobserved = model.PARAMETER_COUNT - len(state["indices"])
        occurrence["0"], capped_occurrence["0"] = unobserved, unobserved
        table_coverage = []
        for table, (offset, size) in enumerate(zip(model.OFFSETS, model.SIZES)):
            indices = [i for i in state["indices"] if offset <= i < offset + size]
            table_coverage.append({"table": table, "parameters": size,
                "observed": len(indices), "nonzero_float": sum(floats[i] != 0 for i in indices),
                "nonzero_export": sum(weights.get(i, 0) != 0 for i in indices)})
        phase_diagnostics.append({"phase": phase, "float_state_digest": optimizer.state_digest(state),
            "export_digest": optimizer.state_digest(exported),
            "counts": {str(i):n for i,n in zip(state["indices"], state["counts"])},
            "capped_counts": {str(i):n for i,n in zip(state["indices"], state["capped_counts"])},
            "count_contract": "source-feature-and-reversal-including-self-twice",
            "observed_parameters": len(state["indices"]), "unobserved_parameters": unobserved,
            "nonzero_float_parameters": sum(w != 0 for w in floats.values()),
            "nonzero_export_parameters": len(weights),
            "occurrence_histogram": occurrence, "capped_occurrence_histogram": capped_occurrence,
            "table_coverage": table_coverage,
            "float_train": optimizer.loss(train, floats), "integer_train": optimizer.loss(train, weights, integer=True),
            "float_validation": optimizer.loss(validation, floats),
            "integer_validation": optimizer.loss(validation, weights, integer=True),
            "train_precision": phase_precision_metrics(train, floats, weights),
            "validation_precision": phase_precision_metrics(validation, floats, weights),
            "validation_status": state["validation_status"]})
        if grouped:
            metrics = {}
            test = learning_rows(folder, "test", phases)
            for member in phases:
                metrics[str(member)] = {
                    split: optimizer.loss(validation_rows(folder, [member], background) if split == "validation"
                                          else extraction.phase_rows(folder, split, member), weights, integer=True)
                    for split in table32_data.SPLITS}
            phase_diagnostics[-1].update({
                "phases": phases,
                "integer_test": optimizer.loss(test, weights, integer=True),
                "phase_metrics": metrics,
                "optimizer_steps": state["step"],
                "optimizer_stop_reason": state["stop_reason"],
                "export_proposals": exported["tries"],
            })
            del test
        if background is not None:
            phase_diagnostics[-1]["background_training"] = state["background"]
        del state, exported, floats, train, validation
    return phase_weights, phase_diagnostics, None


def decision_check(driver, identifier, board, side, value, setting, kind="teacher", *, candidate_pin=None):
    import table32_players as players

    m, config = driver.m, driver.m["settings"]
    partial = "target_phases" in config
    effective = {**setting,"time_limit_ms":config["time_limit_ms"],"node_limit":config["node_limit"]}
    if kind == "teacher" and "teacher_exact_solver_empty_squares" in config:
        effective["exact_solver_empty_squares"] = config["teacher_exact_solver_empty_squares"]
    pins = ({"executable":m["candidate_executable"],
             "artifact":candidate_pin if kind=="candidate" else m["baseline"]}
            if m["input_kind"]=="production" else None)
    if pins is not None and kind == "candidate" and partial:
        pins["fallback"] = m["baseline"]
    return players.validate_raw_decision(identifier,board,side,value,effective,expected_pins=pins,
                expected_evaluator=("trained-table32-partial" if partial else "trained-table32")
                if kind=="candidate" else "trained")


def generate_games(driver, generation_plan, *, choose=None):
    m, root, config = driver.m, driver.root, driver.m["settings"]
    if choose is None:
        choose, _ = production_providers(driver)
    def check(identifier, board, side, value, setting):
        return decision_check(driver, identifier, board, side, value, setting)

    gen_start = driver.journal.cursor
    for index, spec in enumerate(generation_plan):
        def generate():
            import table32_game_checkpoint
            checkpoint = table32_game_checkpoint.GameDecisions(
                root, m, spec, lambda i,b,s,c: choose("teacher",i,b,s,c), check)
            return inputs.generate_game(spec, checkpoint, limits=config)
        def validate_game(game):
            st.require(game["spec"] == spec, "game plan changed")
            inputs.replay_game(game, limits=config)
            for turn, row in enumerate(game["decisions"]):
                check(f"{spec['game_id']}-{turn:03}",row["board"],row["side"],row,inputs.TEACHER_SETTINGS)
        driver.unit("generation", spec["game_id"], generate, validate_game,index+1,len(generation_plan))
    return gen_start, driver.journal.cursor


def cycle(driver, snapshot, *, extend=False):
    import table32_players as players

    m, root, config = driver.m, driver.root, driver.m["settings"]
    candidate_pin = None
    def check(identifier, board, side, value, setting, kind="teacher"):
        return decision_check(driver, identifier, board, side, value, setting, kind,
                              candidate_pin=candidate_pin)
    choose, solve = (driver.providers if driver.providers is not None else production_providers(driver))
    driver.computed("input-verification", "snapshot", {"snapshot_digest": m["snapshot_digest"],
                     "limits": m["limits"], "acceptance_reservation": m.get("acceptance_reservation", "not-yet-selected")})
    target_phases = config.get("target_phases")
    partial = target_phases is not None
    coverage_plan = None
    generation_plan = m["generation_plan"]
    if "opening_coverage" in config:
        policy = config["opening_coverage"]
        st.require(not generation_plan, "opening coverage generation plan must be sampled during execution")
        def saved_opening(spec):
            def validate(opening):
                board, side = inputs.rf.INITIAL, "B"
                placements = 0
                for turn in opening["turns"]:
                    st.require(turn == {"board": board, "side": side, "move": turn["move"],
                                        "kind": "random-prefix"}, "opening turn differs")
                    board, side = inputs.advance(board, side, turn["move"])
                    placements += turn["move"] != "pass"
                st.require(opening["board"] == board and opening["side"] == side
                           and placements <= spec["prefix_length"], "saved opening differs")
                if not driver.execute:
                    st.require(opening == inputs.random_prefix(spec, allow_terminal=True),
                               "saved opening sampling differs")
            opening = driver.unit("generation", f"opening-{spec['game_id']}",
                lambda: inputs.random_prefix(spec, allow_terminal=True), validate,
                len(sampled) + 1, policy["attempt_limit"])
            sampled.append(opening)
            return opening
        sampled = []
        coverage_plan = inputs.coverage_plan(m["seed"], target_phases,
            {split: config[f"{split}_per_prefix"] for split in ("train", "validation", "test")},
            policy["duplicate_limit"], policy["attempt_limit"], opening_provider=saved_opening)
        generation_plan = coverage_plan["games"]
        driver.computed("generation", "opening-coverage-plan", coverage_plan)
    if driver.attempt and not partial:
        st.atomic(driver.attempt / "progress.json", {"phase": "teacher-preflight", "unit": "early-pool"})
    pool = ({"roots": [], "candidates": []} if partial else
            inputs.early_pool(m["seed"], max_sequences=config["pool_sequences"],
                              total_limit=config["early_positions"], candidate_limit=config["early_candidates_per_phase"]))
    if not partial:
        driver.computed("teacher-preflight", "early-pool", pool)
    roots = [] if partial else snapshot["preflight_roots"]
    decisions, queries, labels = [], [], []
    for index, position in enumerate(roots):
        identifier, board, side = position["id"], position["board"], position["side"]
        decision = driver.unit("teacher-preflight", identifier,
            lambda: choose("teacher", identifier, board, side, inputs.TEACHER_SETTINGS),
            lambda value: check(identifier, board, side, value, inputs.TEACHER_SETTINGS), index+1, 12)
        decisions.append(decision)
        for query in (inputs.oracle_query(position), inputs.oracle_query(position, child_move=decision["move"])):
            queries.append(driver.unit("teacher-preflight", query["id"], lambda: solve(query),
                lambda saved: players.verify_query(query, saved, m["oracle_runtime"], config["decision_timeout_seconds"]),
                len(queries)+1, 24))
    for position in pool["roots"][:2]:
        def create_label():
            return inputs.label_early(position, lambda i,b,s,c: choose("early", i,b,s,c), limits=config)
        def validate_label(label):
            st.require(label["root"] == position, "early root changed")
            check(position["id"],position["board"],position["side"],label["decision"],inputs.EARLY_SETTINGS)
            inputs.early_row(label, limits=config)
        labels.append(driver.unit("teacher-preflight", position["id"], create_label, validate_label))
    if not partial:
        driver.computed("teacher-preflight", "complete", inputs.validate_preflight(roots, decisions, queries, labels, limits=config))
    if hasattr(driver,"close_players"):
        driver.close_players()
    gen_start, gen_end = generate_games(driver, generation_plan, choose=choose)
    if hasattr(driver,"close_players"):
        driver.close_players()
    label_start = driver.journal.cursor
    for index, position in enumerate(pool["roots"][2:], 2):
        def create_label():
            return inputs.label_early(position, lambda i,b,s,c: choose("early", i,b,s,c), limits=config)
        def validate_label(label):
            st.require(label["root"] == position, "early root changed")
            check(position["id"],position["board"],position["side"],label["decision"],inputs.EARLY_SETTINGS)
            inputs.early_row(label, limits=config)
        driver.unit("early-labels", position["id"], create_label, validate_label,index+1,len(pool["roots"]))
    label_end = driver.journal.cursor
    if hasattr(driver,"close_players"):
        driver.close_players()
    if scale := m.get("scale"):
        from table32_verify import shard_games, shard_specs

        imported_specs = [spec for shard in scale["shards"] for spec in shard_specs(shard)]

        def imported():
            for shard in scale["shards"]:
                yield from shard_games(shard, m)
    else:
        imported_games = m.get("imported_games", {}).get("games", [])
        imported_specs = [game["spec"] for game in imported_games]
        if imported_games:
            import table32_import
            table32_import.validate_splits([*imported_games, *_events(root, gen_start, gen_end)])

        def imported():
            return iter(imported_games)
    policy = config.get("data_0058")
    def scale_extraction_options(folder):
        if scale is None:
            return {}
        options = {"scale_minima": scale["minima"], "prior_coverage": scale["prior_coverage"],
                   "excluded_keys": snapshot["excluded_keys"]}
        if driver.execute and folder == root / "extracted":
            def on_phase(unit, count, total):
                driver.journal.progress("extraction", unit, count, total, "saved")
            options["on_phase"] = on_phase
        return options

    def data_build(folder):
        import itertools
        return extraction.build(itertools.chain(imported(), _events(root, gen_start, gen_end)),
            itertools.chain(labels, _events(root, label_start, label_end)),
            imported_specs + generation_plan, folder,
            early_limit=config["early_positions"], limits=config, target_phases=target_phases,
            expected_prefixes=sorted({spec["prefix_length"] for spec in generation_plan}),
            trusted_import_count=len(imported_specs),
            train_collision_priority=config.get("training_only", False) and policy is None,
            opening_coverage=coverage_plan is not None,
            fixed_rows=table32_data.fixed_rows(m) if policy is not None else (),
            coverage_minima=policy["minimum_rows"] if policy is not None else None,
            reserved_keys=snapshot.get("reserved_keys", ()),
            **phase_group_fields(config),
            **scale_extraction_options(folder))
    folder = root / "extracted"
    def extract_rows():
        saved = data_build(folder)
        if scale is not None and "background_training" in scale:
            for name in saved["outputs"]:
                with (folder / name).open("rb") as stream:
                    os.fsync(stream.fileno())
            st.sync_directory(folder)
            st.sync_directory(folder.parent)
        return saved

    def validate_extraction(saved):
        with tempfile.TemporaryDirectory(prefix="table32-replay-") as temporary:
            st.require(data_build(temporary) == saved, "split extraction differs from legal replay")
        for name, sha in saved["outputs"].items():
            st.require(training.sha256_file(folder / name) == sha, f"extracted rows changed: {name}")
    extracted = driver.unit("extraction", "rows", extract_rows, validate_extraction,
                            len(target_phases) * len(table32_data.SPLITS) if scale is not None else 1,
                            len(target_phases) * len(table32_data.SPLITS) if scale is not None else 1)
    if extracted["status"] != "ready":
        return final_report(m, driver, extracted["status"], {"coverage": extracted,
            **({"opening_coverage": coverage_plan["coverage"]} if coverage_plan is not None else {})})
    phase_weights, phase_diagnostics, paused = learn_phases(driver, folder, extracted.get("phase_groups", ()))
    if paused is not None:
        return final_report(m, driver, "export-paused", {"resume_phase": "export", "phase": paused})
    artifact_factory = model.make_partial_artifact if partial else model.make_artifact
    source_kind = table32_data.FIXED_SOURCE if m.get("fixed_openings") else "project-owned"
    artifact = artifact_factory(phase_weights, {"trainer_version":model.TRAINER,"seed":m["seed"],
        "input_manifest_digest": st.digest(m),"producer_commit":m["producer_commit"],
        "source_kind":source_kind,"optimizer":model.OPTIMIZER})
    driver.computed("export", "candidate-artifact", artifact)
    if driver.execute:
        st.atomic(root / "candidate-artifact.json", artifact, once=True)
    else:
        if scale is not None and not (root / "candidate-artifact.json").exists():
            raise MissingUnit("export", "candidate-file")
        st.require(st.read(root / "candidate-artifact.json") == artifact,"candidate artifact changed")
    candidate_pin=st.pin(root/"candidate-artifact.json")
    if config.get("training_only", False):
        st.require(not extend, "training-only run cannot extend matches")
        forbidden = set(snapshot["excluded_keys"])
        with (folder / "exposure-keys.jsonl").open() as stream:
            forbidden.update(json.loads(line) for line in stream)
        forbidden.update(inputs.position_key(r["board"], r["side"]) for r in roots)
        forbidden.update(inputs.position_key(q["query"]["board"], q["query"]["side"]) for q in queries)
        forbidden.update(r["canonical_key"] for r in pool["candidates"])
        if coverage_plan is not None:
            for attempt, opening in zip(coverage_plan["attempts"], sampled):
                forbidden.add(attempt["canonical_key"])
                forbidden.update(inputs.position_key(t["board"], t["side"]) for t in opening["turns"])
        import itertools
        for game in itertools.chain(_events(root, gen_start, gen_end), imported()):
            forbidden.update(inputs.position_key(t["board"], t["side"]) for t in game["opening"]["turns"] + game["decisions"])
            forbidden.update(inputs.position_key(game["terminal_board"], side) for side in ("B", "W"))
        exposure_path = root / "training-exposure-keys.jsonl"
        exposure_bytes = b"".join(st.blob(key) for key in sorted(forbidden))
        if driver.execute:
            st.atomic_bytes(exposure_path, exposure_bytes, once=True)
        else:
            if scale is not None and not exposure_path.exists():
                raise MissingUnit("export", exposure_path.name)
            st.require(exposure_path.read_bytes() == exposure_bytes, "training exposure keys do not reconstruct")
        exposure = {"path": exposure_path.name, "sha256": training.sha256_file(exposure_path), "count": len(forbidden)}
        driver.computed("export", "training-exposure", exposure)
        detail = {}
        if policy is not None:
            detail["test_once_after_candidate_freeze"] = {
                str(phase): phase_metric(extraction.phase_rows(folder, "test", phase), phase_weights[str(phase)])
                for phase in target_phases
            }
        return final_report(m, driver, "training-complete", {"candidate_digest": model.digest(artifact),
            **detail,
            "exposure_keys": exposure, "coverage": extracted, "phases": phase_diagnostics,
            **({"opening_coverage": coverage_plan["coverage"]} if coverage_plan is not None else {})})
    if partial:
        baseline_weights = st.read(m["baseline"]["path"])["weights"]
        def predict(board, side):
            return model.predict_partial(artifact, board, side,
                                         lambda b,s: training.predict(baseline_weights, b, s))
    else:
        def predict(board, side):
            return model.predict(artifact, board, side)
    def metrics(split):
        squared, count = 0, 0
        for phase in range(60):
            for row in extraction.phase_rows(folder,split,phase):
                squared += (predict(row["board"],row["side"])-row["target"])**2
                count += 1
        return {"rows":count,"squared_error":squared,"mse":squared/count if count else None}
    diagnostics = {"phases":phase_diagnostics,"test_once_after_candidate_freeze":metrics("test"),
        "coverage":extracted,"test_limitations":"small sample; phase coverage may be missing"}
    for name in ("validation","held_out"):
        rows = snapshot[name]
        squared = sum((predict(r["board"],r["side"])-r["target"])**2 for r in rows)
        diagnostics["exposed_reference_"+name] = {"rows":len(rows),"squared_error":squared,
                                                "mse":squared/len(rows) if rows else None}
    corpus_regret = {"baseline":0,"candidate":0}
    match_config = {**inputs.TEACHER_SETTINGS,"opening_depth":4 if partial else 12,
                    "midgame_depth":4 if partial else 12,"endgame_depth":4 if partial else 12,
                    "exact_solver_empty_squares":0 if partial else 16}
    st.require(len(snapshot["corpus"])==len(snapshot["golden"]),"corpus/golden size differs")
    for index,(position,golden) in enumerate(zip(snapshot["corpus"],snapshot["golden"])):
        board,side=position["board"],position["side_to_move"]
        for kind in ("baseline","candidate"):
            identifier=f"corpus-{index:03d}-{kind}"
            decision=driver.unit("diagnostics",identifier,
                lambda:choose(kind,identifier,board,side,match_config),
                lambda value:check(identifier,board,side,value,match_config,kind),index+1,len(snapshot["corpus"]))
            analysis=golden["analysis"]
            values={row["move"]:row["value"] for row in analysis["evaluations"]}
            corpus_regret[kind]+=analysis["best_value"]-values[decision["move"]] if position["legal_moves"] else 0
    diagnostics["exposed_reference_corpus"]={kind:{"positions":len(snapshot["corpus"]),
        "sum_regret":value,"mean_regret":value/len(snapshot["corpus"]) if snapshot["corpus"] else None}
        for kind,value in corpus_regret.items()}
    driver.computed("diagnostics","metrics",diagnostics)
    forbidden = set(snapshot["excluded_keys"])
    with (folder / "exposure-keys.jsonl").open() as stream:
        forbidden.update(json.loads(line) for line in stream)
    forbidden.update(inputs.position_key(r["board"],r["side"]) for r in roots)
    forbidden.update(inputs.position_key(q["query"]["board"],q["query"]["side"]) for q in queries)
    forbidden.update(r["canonical_key"] for r in pool["candidates"])
    for index in range(gen_start,gen_end):
        game = st.read(root / "units" / f"{index:07d}.json")["value"]
        forbidden.update(inputs.position_key(t["board"],t["side"]) for t in game["opening"]["turns"]+game["decisions"])
        forbidden.update(inputs.position_key(game["terminal_board"],s) for s in ("B","W"))
    for game in imported_games:
        forbidden.update(inputs.position_key(t["board"],t["side"]) for t in game["opening"]["turns"]+game["decisions"])
        forbidden.update(inputs.position_key(game["terminal_board"],s) for s in ("B","W"))
    profile = None
    if partial:
        prefix_min = max(8, min(target_phases) - 4)
        prefix_max = min(58, max(8, max(target_phases) - 4))
        profile = {"name": "partial-depth4-v1", "opening_depth": 4,
                   "midgame_depth": 4, "endgame_depth": 4,
                   "exact_solver_empty_squares": 0,
                   "opening_prefix_min": prefix_min, "opening_prefix_max": prefix_max,
                   "target_phases": target_phases}
        profile = driver.computed("match20", "profile", profile)
        openings = driver.computed("match20", "opening-plan", opening_plan(
            m["seed"], forbidden, prefix_min=prefix_min, prefix_max=prefix_max))
    else:
        openings = driver.computed("match20","opening-plan",opening_plan(m["seed"],forbidden))
    points, results, overlaps = 0, [], set()
    exposure=set(forbidden)
    exposure.update(o["canonical_key"] for o in openings)
    for index in range(200 if extend else 20):
        if index == 20:
            st.require(points >= 10, "initial20 screen does not permit extension")
            driver.computed("explicit-match200","human-continue",{"stage20_points":points,"extend_to_200":True})
        phase = "match20" if index < 20 else "explicit-match200"
        opening = openings[index//2]
        def create_match():
            return match_game(index,opening,choose,match_config)
        def validate_match(saved):
            rows = iter(saved["decisions"])
            def replay_choose(player,i,b,s,c):
                row = next(rows)
                st.require(row["player"]==player and row["board"]==b and row["side"]==s,"match state differs")
                check(i,b,s,row,c,player)
                return {k:v for k,v in row.items() if k not in ("board","side","player")}
            st.require(match_game(index,opening,replay_choose,match_config)==saved,"match legal replay differs")
            st.require(next(rows,None) is None,"extra match decisions")
        game = driver.unit(phase,f"game-{index:03d}",create_match,validate_match,index+1,20 if index<20 else 200)
        points += game["points"]
        results.append({"index":index,"score":game["score_candidate"],"points":game["points"]})
        overlaps.update(inputs.position_key(r["board"],r["side"]) for r in game["decisions"]
                        if inputs.position_key(r["board"],r["side"]) in forbidden)
        exposure.update(inputs.position_key(r["board"],r["side"]) for r in game["decisions"])
        exposure.update(inputs.position_key(game["terminal_board"],s) for s in ("B","W"))
        if index == 19 and points < 10:
            break
    count = len(results)
    outcome = st.match_outcome(points,count)
    exposure_path=root/f"exposure-keys-{count}.jsonl"
    exposure_bytes=b"".join(st.blob(key) for key in sorted(exposure))
    if driver.execute:
        st.atomic_bytes(exposure_path,exposure_bytes,once=True)
    else:
        st.require(exposure_path.read_bytes()==exposure_bytes,"exposure keys do not reconstruct")
    detail = {"matches":results,"points":points,"games":count,
        "candidate_digest":model.digest(artifact),"diagnostics_digest":st.digest(diagnostics),
        "incidental_overlap_keys":sorted(overlaps),"exposure_keys":{
            "path":exposure_path.name,"sha256":training.sha256_file(exposure_path),"count":len(exposure)}}
    if profile is not None:
        detail["match_profile"] = profile
    return final_report(m,driver,outcome,detail)


def final_report(manifest, driver, outcome, detail):
    return st.seal({"version":st.VERSION,"manifest_digest":st.digest(manifest),
        "status":"awaiting-human" if outcome in ("awaiting-explicit-continue","export-paused") else "complete",
        "outcome":outcome,"input_kind":manifest["input_kind"],"tooling_only":manifest["input_kind"]!="production",
        "cycle成立":outcome in ("awaiting-explicit-continue","promising-at-pilot-scale","not-improved-at-pilot-scale"),
        "adopted_model_replaced":False,"acceptance_0018":False,"oracle_match_games":0,
        "completed_prefix_digest":driver.journal.previous,**detail})


def production_providers(driver):
    # Lazy construction: saved-prefix replay and offline verify spawn nothing.
    import table32_players as players
    instances = {}
    def close():
        for player in instances.values():
            player.close()
        instances.clear()
    def choose(kind, identifier, board, side, config):
        st.require(driver.execute,"offline replay attempted to start a candidate")
        artifact = (driver.root / "candidate-artifact.json" if kind == "candidate"
                    else None if kind == "strategic" else Path(driver.m["baseline"]["path"]))
        key = (kind,st.digest(config))
        if key not in instances:
            effective = {**config,"time_limit_ms":driver.m["settings"]["time_limit_ms"],
                         "node_limit":driver.m["settings"]["node_limit"]}
            partial = kind == "candidate" and "target_phases" in driver.m["settings"]
            pins = {"executable": driver.m["candidate_executable"]}
            if artifact is not None:
                pins["artifact"] = st.pin(artifact)
            if partial:
                pins["fallback"] = driver.m["baseline"]
            instances[key] = players.Player(driver.m["candidate_executable"]["path"],artifact,effective,
                driver.m["settings"]["decision_timeout_seconds"],
                evaluator=("trained-table32-partial" if partial else "trained-table32")
                if kind == "candidate" else "strategic" if kind == "strategic" else "trained",
                log=driver.attempt / "decisions.jsonl",expected_pins=pins,
                fallback_artifact=driver.m["baseline"]["path"] if partial else None)
        return instances[key].decision(identifier,board,side)
    def solve(query):
        st.require(driver.execute,"offline replay attempted to start Oracle")
        close()
        return players.query_oracle(query,driver.m["oracle_runtime"],
                   driver.m["settings"]["decision_timeout_seconds"],driver.attempt)
    driver.close_players = close
    return choose, solve


def execute(root, manifest, snapshot, *, attempt, progress_every, extend=False,
            resume_from=None, progress=None):
    """Execute in the active supervisor and publish the existing verification receipt."""
    driver = Driver(root,manifest,execute=True,every=progress_every, attempt=attempt,
                    resume_from=resume_from, progress=progress)
    try:
        report = cycle(driver,snapshot,extend=extend)
        driver.finish()
        if report["outcome"]!="export-paused":
            target = "screening-report.json" if report["outcome"]=="awaiting-explicit-continue" else "report.json"
            st.atomic(root/target,report,once=True)
            if hasattr(driver,"close_players"):
                driver.close_players()
            driver.journal.progress("offline-verification","report",0,1,"running")
            if progress is None:
                st.atomic(attempt/"progress.json",{"phase":"offline-verification","unit":"report"})
            from table32_verify import verify
            verified=verify(root, progress=(lambda *_: None) if progress else None)
            st.require(verified==report,"execution report differs from independent replay")
            name="screening-verification.receipt.json" if target=="screening-report.json" else "offline-verification.receipt.json"
            st.atomic(root/name,st.seal({"report_digest":st.digest(report),
                "manifest_digest":st.digest(manifest),"prefix_digest":driver.journal.previous}),once=True)
            driver.journal.progress("offline-verification","report",1,1,"verified")
        st.atomic(root/"status.json",report)
        return report
    finally:
        if hasattr(driver,"close_players"):
            driver.close_players()


def run(args):
    import table32_process
    root = args.run_root.resolve()
    manifest,snapshot = load(root,verify_originals=False)
    if "data_0058" not in manifest["settings"]:
        st.require(clean_commit()==manifest["producer_commit"],"execution commit changed; use prepared producer")
    if args.extend_to_200:
        st.require(not manifest["settings"].get("training_only", False), "training-only run cannot extend matches")
        from table32_verify import verify
        st.require((root/"screening-report.json").is_file(),
                   "--extend-to-200 requires an existing completed20-game screen")
        verify(root)
        screening=st.read(root/"screening-report.json")
        st.require(screening.get("outcome")=="awaiting-explicit-continue" and screening.get("points",0)>=10
                   and not (root/"report.json").exists(),
                   "--extend-to-200 requires a completed20-game screen of at least10 points")
    partial = "target_phases" in manifest["settings"]
    config = manifest["settings"]
    groups = configured_phase_groups(config)
    group_count = len(groups)
    if "phase_grouping" in config and "opening_coverage" in config and groups[0] == [0]:
        group_count -= 1
    game_budget_unit = ("planned-opening-attempt-limit" if "opening_coverage" in manifest["settings"]
                        else "planned-games")
    for unit,total in ((game_budget_unit,manifest["limits"]["games"]),
                       ("planned-early-labels",0 if partial else manifest["limits"]["early_labels"]),
                       ("planned-preflight-decisions",0 if partial else 12),("planned-oracle-queries",0 if partial else 24),
                       ("planned-training-steps",group_count*config_value(manifest,"max_steps")),
                       ("planned-export-proposals",group_count*config_value(manifest,"max_proposals")),
                       ("planned-matches",0 if manifest["settings"].get("training_only", False) else 200 if args.extend_to_200 else 20)):
        print(f"table32 phase=input-verification unit={unit} completed=0 total={total} "
              f"elapsed_seconds=0.000 status=planned elapsed={format_elapsed(0.0)}",
              file=sys.stderr, flush=True)
    def worker(attempt):
        import contextlib
        with (attempt/"input-verification.stderr").open("w") as log:
            with contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
                load(root)
        execute(root, manifest, snapshot, attempt=attempt, progress_every=args.progress_every,
                extend=args.extend_to_200, resume_from=args.resume_from)
    table32_process.supervise(root,manifest,worker,progress_every=args.progress_every,
                               resume_from=args.resume_from,extend=args.extend_to_200,
                               attempt_wall_seconds=getattr(args, "attempt_wall_seconds", None))
    return st.read(root/"status.json")


def config_value(manifest,name):
    return manifest["settings"][name]


def main(argv):
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="action",required=True)
    prep=commands.add_parser("prepare")
    for name in ("run-root","source-manifest","source-comparison-root","source-evaluation-root",
                 "candidate-executable","oracle-runtime-receipt"):
        prep.add_argument("--"+name,type=Path,required=name in ("run-root", "candidate-executable"))
    prep.add_argument("--candidate-source-commit", required=True)
    prep.add_argument("--phase-grouping", choices=(model.FIVE_PLY,))
    prep.add_argument("--phase-start", type=int)
    prep.add_argument("--phase-end", type=int)
    prep.add_argument("--generation-prefix", type=int)
    prep.add_argument("--training-only", action="store_true", help="finish after export without evaluation")
    table32_data.add_arguments(prep)
    prep.add_argument("--import-games-from", type=Path)
    prep.add_argument("--opening-coverage", action="store_true")
    prep.add_argument("--duplicate-limit", type=int, default=10)
    prep.add_argument("--coverage-attempt-limit", type=int, default=10000)
    defaults={"seed":inputs.SEED,"train-per-prefix":12,"validation-per-prefix":None,"test-per-prefix":None,
        "early-positions":256,"early-candidates-per-phase":32,"pool-sequences":10000,
        "max-steps":1000,"max-proposals":1000,"decision-timeout-seconds":0,
        "time-limit-ms":0,"node-limit":0,"max-wall-seconds":259200,
        "producer-rss-kib":262144,"child-rss-kib":1572864}
    for name,value in defaults.items(): prep.add_argument("--"+name,type=int,default=value)
    for action in ("run","verify"):
        command=commands.add_parser(action)
        command.add_argument("--run-root",type=Path,required=True)
        command.add_argument("--progress-every",type=inputs.rf.positive_interval,default=1)
        if action=="run":
            command.add_argument("--resume-from",choices=st.PHASES)
            command.add_argument("--extend-to-200",action="store_true")
            command.add_argument("--attempt-wall-seconds", type=int, default=None,
                                 help="elapsed-time limit for this attempt; 0 means unlimited")
    args=parser.parse_args(argv)
    if args.action=="prepare": result=prepare(args)
    elif args.action=="run": result=run(args)
    else:
        from table32_verify import verify
        result=verify(args.run_root)
    print(f"table32 {args.action} root={args.run_root} digest={st.digest(result)} outcome={result.get('outcome','prepared')}")
    if args.action == "run" and result.get("coverage", {}).get("coverage_minima") is not None:
        return 2 if result["outcome"] in ("input-coverage-unavailable", "training-phase-unavailable") else 0
    return 0


if __name__=="__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except (training.TrainingError,ValueError,OSError,KeyError,TypeError) as error:
        print(f"table32 error: {error}",file=sys.stderr)
        raise SystemExit(2)
