#!/usr/bin/env python3
"""Combine completed table32 runs and independently evaluate their candidate.

Production runs are explicitly human-operated. Verification only reads saved
evidence and replays recorded decisions; it never starts a player or trainer.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

from progress_time import format_elapsed

import table32
import table32_data
import table32_inputs as inputs
import table32_model as model
import table32_store as st
import training


VERSION = "table32-combine-v1"
PREVIOUS_CANDIDATE = "previous-candidate"
SEARCH_RESOURCES = ("time_limit_ms", "node_limit", "decision_timeout_seconds")


def opening_diagnostic_phase(records):
    return max((phase for record in records for phase in record.get("fixed_opening_phases", ())
                if 1 <= phase < 10), default=None)


def uses_match_gate(comparison):
    return comparison is None or comparison.get("match_gate", False)


def source(root):
    """Trust a completed offline receipt, checking every file used here.

    This deliberately does not rerun historical searches, training or replay.
    The receipt is the boundary of trust, not an attestation by this producer.
    """
    root = Path(root).resolve(strict=True)
    manifest_path, artifact_path = root / "manifest.json", root / "candidate-artifact.json"
    manifest, artifact = st.read(manifest_path), st.read(artifact_path)
    report_path = root / "report.json"
    receipt_path = root / "offline-verification.receipt.json"
    if not report_path.exists():
        report_path = root / "screening-report.json"
        receipt_path = root / "screening-verification.receipt.json"
    report, receipt = st.read(report_path), st.read(receipt_path)
    st.require(manifest.get("version") == st.VERSION and
               manifest.get("score_contract") == training.SCORE_CONTRACT and
               manifest.get("catalog_digest") == model.CATALOG_DIGEST and
               manifest.get("input_kind") == "production", "unsupported source manifest")
    st.require(report == st.seal(report) and report.get("manifest_digest") == st.digest(manifest)
               and report.get("outcome") in ("training-complete", "not-improved-at-pilot-scale",
                   "awaiting-explicit-continue", "promising-at-pilot-scale")
               and report.get("status") in ("complete", "awaiting-human"), "source is not complete")
    st.require(receipt == st.seal({"report_digest": st.digest(report),
               "manifest_digest": st.digest(manifest),
               "prefix_digest": report["completed_prefix_digest"]}), "source verification receipt differs")
    if artifact.get("identity") == model.PARTIAL_IDENTITY:
        model.validate_partial_artifact(artifact)
    else:
        model.validate_artifact(artifact)
    provenance = artifact["provenance"]
    fixed_openings = manifest.get("fixed_openings")
    source_kind = table32_data.FIXED_SOURCE if fixed_openings else "project-owned"
    st.require(provenance.get("source_kind") == source_kind
               and provenance.get("input_manifest_digest") == st.digest(manifest)
               and provenance.get("seed") == manifest["seed"]
               and provenance.get("producer_commit") == manifest["producer_commit"]
               and report.get("candidate_digest") == model.digest(artifact), "source provenance differs")
    phases = sorted(int(p) for p in artifact["weights"])
    st.require(phases == manifest["settings"].get("target_phases", list(range(60))),
               "source phase selection differs")
    if fixed_openings:
        st.require(fixed_openings["phases"] == [phase for phase in phases if phase < 10],
                   "source opening label phase selection differs")
    if "opening_coverage" in manifest["settings"] and 0 in phases:
        fixed = [phase for phase in report.get("phases", []) if phase.get("phase") == 0]
        st.require(artifact["weights"]["0"] == {} and len(fixed) == 1
                   and fixed[0] == {"phase": 0, "source": "fixed-zero", "trained": False, "weights": {}},
                   "fixed-zero phase provenance differs")
    exposure = report["exposure_keys"]
    name = exposure["path"]
    st.require(isinstance(name, str) and Path(name).name == name, "invalid exposure path")
    exposure_path = root / name
    pin = st.pin(exposure_path)
    st.require(pin["sha256"] == exposure["sha256"], "source exposure digest differs")
    with exposure_path.open() as stream:
        keys = [json.loads(line) for line in stream]
    st.require(all(isinstance(k, str) for k in keys) and len(keys) == exposure["count"]
               and len(set(keys)) == len(keys), "invalid source exposure set")
    prepare = st.read(root / "prepare.receipt.json")
    st.require(prepare == st.seal({"manifest_digest": st.digest(manifest),
               "snapshot_digest": manifest["snapshot_digest"]}), "source prepare receipt differs")
    baseline = manifest["baseline"]
    st.require(baseline["sha256"] == st.BASELINE_SHA, "source baseline differs")
    return {"root": str(root), "files": [st.pin(p) for p in
            (manifest_path, artifact_path, report_path, receipt_path, root / "prepare.receipt.json", exposure_path)],
            "manifest_digest": st.digest(manifest), "artifact_digest": model.digest(artifact),
            "report_digest": st.digest(report), "outcome": report["outcome"],
            "phases": phases, "baseline": baseline, "producer_commit": manifest["producer_commit"],
            "settings": manifest["settings"], "generation_plan_digest": st.digest(manifest["generation_plan"]),
            "historical": manifest["historical"], "seed": manifest["seed"],
            **({"fixed_opening_phases": fixed_openings["phases"]} if fixed_openings else {}),
            **({"fixed_zero_phases": [0]} if "opening_coverage" in manifest["settings"] and 0 in phases else {})}, artifact, set(keys)


def collect(roots):
    records, weights, exposure = [], {}, set()
    st.require(roots, "at least one source is required")
    for root in roots:
        record, artifact, keys = source(root)
        st.require(record["root"] not in [r["root"] for r in records], "duplicate source root")
        for phase, table in artifact["weights"].items():
            st.require(phase not in weights, f"duplicate phase {phase}; select nonoverlapping sources")
            weights[phase] = table
        records.append(record)
        exposure.update(keys)
    return records, weights, exposure


def candidate(manifest, weights):
    fixed = any(min(source["phases"]) < 10 and "data_0058" in source["settings"]
                for source in manifest.get("source_runs", ()))
    source_kind = "0058-combined-opening-labels" if fixed else "combined-project-owned"
    provenance = {"source_kind": source_kind, "combine_version": VERSION,
                  "input_manifest_digest": st.digest(manifest), "producer_commit": manifest["producer_commit"]}
    factory = model.make_artifact if len(weights) == 60 else model.make_partial_artifact
    return factory(weights, provenance)


def prepare(args):
    root = args.run_root.resolve()
    checkout = Path(__file__).resolve().parents[2]
    st.require(args.run_root.is_absolute() and root != checkout and checkout not in root.parents
               and not root.exists(), "choose a new absolute checkout-external run root")
    records, weights, exposure = collect(args.source_root)
    phases = sorted(map(int, weights))
    opponent = getattr(args, "opponent", None)
    gated = getattr(args, "match_gate", False)
    early = getattr(args, "early_opening", False)
    st.require(not (gated and early), "opening diagnostics cannot use the S0 match gate")
    if gated or early:
        opponent = opponent or "s0"
    if gated:
        st.require(opponent == "s0" and args.match_pairs == 10,
                   "the S0 match gate requires exactly 10 screening pairs")
    early_phase = opening_diagnostic_phase(records) if early else None
    if early:
        st.require(early_phase is not None, "opening diagnostics require a trained 0058 phase from 1–9")
        st.require(args.match_depth in (None, 1) and args.match_exact_empty in (None, 0),
                   "opening diagnostics use depth 1 with exact solving disabled")
    if any("data_0058" in record["settings"] for record in records):
        opponent = opponent or "s0"
    if opponent is None:
        st.require(phases[-1] >= 12, "independent depth-4 evaluation requires a trained phase >= 12")
    elif not early:
        st.require(phases[-1] >= 10, "0058 independent matches require a later trained phase")
    st.require(all(root != Path(r["root"]) and Path(r["root"]) not in root.parents
                   and root not in Path(r["root"]).parents for r in records), "source and output roots overlap")
    executable = st.pin(args.candidate_executable)
    st.require(os.access(executable["path"], os.X_OK), "candidate executable is not executable")
    if early:
        help_result = subprocess.run([executable["path"], "--help"], capture_output=True, text=True,
                                     timeout=10, check=False)
        st.require(help_result.returncode == 0 and "--trace-table32-phases" in help_result.stdout,
                   "candidate executable does not support table32 phase tracing")
    scale_producer = getattr(args, "scale_producer", None)
    commit = table32.clean_commit() if scale_producer is None else table32.candidate_source_commit(scale_producer)
    table32.candidate_source_commit(args.candidate_source_commit)
    settings = {"time_limit_ms": args.time_limit_ms or None, "node_limit": args.node_limit or None,
                "decision_timeout_seconds": args.decision_timeout_seconds or None}
    st.require(all(type(v) is int and v >= 0 for v in (args.time_limit_ms, args.node_limit,
               args.decision_timeout_seconds)) and
               (not any(settings.values()) or (all(settings.values()) and
               args.decision_timeout_seconds * 1000 > args.time_limit_ms)), "invalid search resource settings")
    partial = len(phases) != 60
    if partial:
        settings["target_phases"] = phases
    limits = {**st.LIMITS, "wall_seconds": args.max_wall_seconds,
              "producer_rss_kib": args.producer_rss_kib, "child_rss_kib": args.child_rss_kib}
    st.require(all(type(v) is int and v > 0 for v in limits.values()), "invalid resource limits")
    baseline = records[0]["baseline"]
    st.check_pin(baseline)
    st.require(all(r["baseline"]["sha256"] == baseline["sha256"] for r in records), "incompatible baselines")
    manifest = {"version": VERSION, "producer_commit": commit, "sources": table32.source_hashes(),
                "source_runs": records, "seed": training.require_int(args.seed, "seed", 0, 2**64-1),
                "settings": settings, "limits": limits, "baseline": baseline,
                "candidate_executable": executable, "candidate_source_commit": args.candidate_source_commit,
                "input_kind": "production", "phases": phases,
                "coverage": "partial" if partial else "full", "exposure_digest": st.digest(sorted(exposure))}
    if opponent is not None:
        depth = 1 if early else args.match_depth if args.match_depth is not None else (4 if partial else 12)
        exact = 0 if early else args.match_exact_empty if args.match_exact_empty is not None else (0 if partial else 16)
        st.require(1 <= depth <= 60 and 0 <= exact <= 60 and 1 <= args.match_pairs <= 100,
                   "invalid independent match depth, exact threshold or pair count")
        pins, snapshot = table32_data.input_keys(args)
        exposure.update(snapshot["excluded_keys"])
        manifest["exposure_digest"] = st.digest(sorted(exposure))
        manifest["comparison"] = {"opponent": opponent, "pairs": args.match_pairs,
                                  "depth": depth, "exact_empty": exact, "input_pins": pins,
                                  "reserved_keys": snapshot["reserved_keys"],
                                  "excluded_keys": snapshot["excluded_keys"]}
        if gated:
            manifest["comparison"]["match_gate"] = True
        if early:
            manifest["comparison"]["early_phase"] = early_phase
    else:
        st.require(not any(getattr(args, name, None) for name in
            ("match_depth", "match_exact_empty", "exclude_exposure_keys", "reserved_opening_keys"))
            and getattr(args, "match_pairs", 10) == 10, "comparison options require --opponent")
    root.mkdir(parents=True, exist_ok=False)
    st.atomic(root / "manifest.json", manifest, once=True)
    st.atomic(root / "candidate-artifact.json", candidate(manifest, weights), once=True)
    st.atomic(root / "prepare.receipt.json", st.seal({"manifest_digest": st.digest(manifest),
              "candidate_digest": model.digest(st.read(root / "candidate-artifact.json"))}), once=True)
    return manifest


def load(root):
    root = Path(root)
    manifest = st.read(root / "manifest.json")
    st.require(manifest["version"] == VERSION and manifest["sources"] == table32.source_hashes(),
               "producer identity changed; use a new root")
    comparison = manifest.get("comparison")
    if comparison is not None and comparison["opponent"] == PREVIOUS_CANDIDATE:
        runs = manifest["source_runs"]
        st.require(len(runs) in (1, 2), "invalid background comparison source count")
        expected, artifact, exposure = background_inputs(
            runs[0]["root"], runs[1]["root"] if len(runs) == 2 else None,
            seed=manifest["seed"], pairs=comparison["pairs"], depth=comparison["depth"],
            exact_empty=comparison["exact_empty"], forbidden=comparison["excluded_keys"],
            reserved=comparison["reserved_keys"])
        st.require(manifest == expected, "background comparison inputs differ")
        return manifest, artifact, exposure
    st.check_pin(manifest["baseline"])
    st.check_pin(manifest["candidate_executable"])
    records, weights, exposure = collect([r["root"] for r in manifest["source_runs"]])
    if comparison is not None:
        for pin in comparison["input_pins"]:
            st.check_pin(pin)
        exposure.update(comparison["excluded_keys"])
    st.require(records == manifest["source_runs"] and st.digest(sorted(exposure)) == manifest["exposure_digest"],
               "source inputs changed; use a new root")
    phases = sorted(map(int, weights))
    early_phase = comparison.get("early_phase") if comparison is not None else None
    if early_phase is not None:
        st.require(early_phase == opening_diagnostic_phase(records) and
                   comparison["depth"] == 1 and comparison["exact_empty"] == 0,
                   "opening diagnostic phase or search settings differ")
    if comparison is not None and uses_match_gate(comparison):
        st.require(comparison["opponent"] == "s0" and comparison["pairs"] == 10 and early_phase is None,
                   "invalid S0 match gate settings")
    st.require(phases and (early_phase is not None or phases[-1] >= (10 if comparison is not None else 12))
               and manifest["phases"] == phases
               and manifest["coverage"] == ("full" if len(phases) == 60 else "partial"),
               "combined phase coverage differs")
    artifact = candidate(manifest, weights)
    st.require(st.read(root / "candidate-artifact.json") == artifact, "combined candidate differs")
    st.require(st.read(root / "prepare.receipt.json") == st.seal({"manifest_digest": st.digest(manifest),
               "candidate_digest": model.digest(artifact)}), "combine prepare receipt differs")
    return manifest, artifact, exposure


def background_inputs(current_root, previous_root, *, seed, pairs, depth, exact_empty, forbidden, reserved):
    """Pin completed training candidates and the common environment for paired games."""
    training.require_int(seed, "comparison seed", 0, 2**64 - 1)
    training.require_int(pairs, "comparison pairs", 1, 100)
    training.require_int(depth, "comparison depth", 1, 60)
    training.require_int(exact_empty, "comparison exact threshold", 0, 60)
    current, artifact, exposure = source(current_root)
    current_manifest = st.read(Path(current["root"]) / "manifest.json")
    incumbent, records = None, [current]
    if previous_root is not None:
        previous, _, previous_exposure = source(previous_root)
        previous_manifest = st.read(Path(previous["root"]) / "manifest.json")
        st.require(current["root"] != previous["root"] and current["phases"] == previous["phases"],
                   "previous candidate needs distinct training evidence and the same phase coverage")
        st.require(all(current_manifest[key] == previous_manifest[key] for key in
                       ("baseline", "candidate_executable", "candidate_source_commit")),
                   "previous candidate CLI or S0 fallback differs")
        st.require(all(current["settings"][key] == previous["settings"][key] for key in SEARCH_RESOURCES),
                   "previous candidate search limits differ")
        records.append(previous)
        exposure.update(previous_exposure)
        incumbent = {"id": previous["artifact_digest"], "artifact": previous["files"][1]}
    executable = current_manifest["candidate_executable"]
    st.check_pin(executable)
    st.check_pin(current["baseline"])
    excluded, reserved = sorted(set(forbidden)), sorted(set(reserved))
    exposure.update(excluded)
    exposure.update(reserved)
    phases = current["phases"]
    partial = len(phases) != 60
    settings = {key: current["settings"][key] for key in SEARCH_RESOURCES}
    if partial:
        settings["target_phases"] = phases
    manifest = {"version": VERSION, "background_training": True, "producer_commit": current["producer_commit"],
                "sources": table32.source_hashes(), "source_runs": records, "seed": seed,
                "settings": settings, "limits": current_manifest["limits"],
                "baseline": current["baseline"], "candidate_executable": executable,
                "candidate_source_commit": current_manifest["candidate_source_commit"],
                "input_kind": "production", "phases": phases,
                "coverage": "partial" if partial else "full", "exposure_digest": st.digest(sorted(exposure)),
                "comparison": {"opponent": PREVIOUS_CANDIDATE, "pairs": pairs,
                               "depth": depth, "exact_empty": exact_empty,
                               "reserved_keys": reserved, "excluded_keys": excluded,
                               "candidate": {"id": current["artifact_digest"],
                                             "artifact": current["files"][1]},
                               "previous_candidate": incumbent}}
    return manifest, artifact, exposure


def paired_results(results):
    points = [game["points"] for game in results]
    wins, draws, losses = points.count(1), points.count(.5), points.count(0)
    st.require(len(points) == wins + draws + losses and len(points) % 2 == 0,
               "comparison results are not complete seat pairs")
    if not points:
        return None
    paired_scores = [50 * (left + right) for left, right in zip(points[::2], points[1::2])]
    paired_win_gaps = [2 * score - 100 for score in paired_scores]
    pairs = len(paired_scores)
    score_rate = sum(points) / len(points)
    return {"wins": wins, "draws": draws, "losses": losses,
            "candidate_win_rate": wins / len(points), "previous_win_rate": losses / len(points),
            "win_rate_gap_pp": 100 * (wins - losses) / len(points),
            "score_rate": score_rate, "score_rate_gap_pp": 100 * score_rate - 50,
            "paired_uncertainty": {
                "pairs": pairs,
                "score_rate_standard_error_pp": statistics.stdev(paired_scores) / math.sqrt(pairs)
                if pairs > 1 else None,
                "win_rate_gap_standard_error_pp": statistics.stdev(paired_win_gaps) / math.sqrt(pairs)
                if pairs > 1 else None}}


def random_decision(seed, identifier, board, side):
    import random

    moves = sorted(inputs.rf.legal_moves(board, side))
    if not moves:
        st.require(bool(inputs.rf.legal_moves(board, inputs.rf.other(side))), "terminal random decision")
    rng = random.Random(inputs.seed_stream(seed, f"random-opponent:{identifier}"))
    return {"move": rng.choice(moves) if moves else "pass", "policy": "uniform-legal-v1"}


def evaluate(driver, artifact, forbidden, *, extend=False, progress=None):
    import table32_players as players

    m, root = driver.m, driver.root
    partial = m["coverage"] == "partial"
    phases = m["phases"]
    comparison = m.get("comparison")
    opponent = comparison["opponent"] if comparison is not None else "s0"
    background = opponent == PREVIOUS_CANDIDATE
    previous = comparison["previous_candidate"] if background else None
    background_pins = {}
    if background:
        for kind, record in (("candidate", comparison["candidate"]), ("baseline", previous)):
            if record is not None:
                background_pins[kind] = {"executable": m["candidate_executable"], "artifact": record["artifact"]}
                if partial:
                    background_pins[kind]["fallback"] = m["baseline"]
    reserved = set(comparison["reserved_keys"]) if comparison is not None else set()
    gated = uses_match_gate(comparison)
    early_phase = comparison.get("early_phase") if comparison is not None else None
    st.require(gated or not extend, "fixed comparisons cannot extend to 200 games")
    config = {**inputs.TEACHER_SETTINGS, "opening_depth": 4 if partial else 12,
              "midgame_depth": 4 if partial else 12, "endgame_depth": 4 if partial else 12,
              "exact_solver_empty_squares": 0 if partial else 16}
    low = max(8, min(phases) - 4) if partial else 12
    high = min(58, max(8, max(phases) - 4)) if partial else 30
    if comparison is not None:
        config.update({key: comparison["depth"] for key in ("opening_depth", "midgame_depth", "endgame_depth")})
        config["exact_solver_empty_squares"] = comparison["exact_empty"]
        low, high = max(10, low), max(10, high)
    if comparison is not None and gated:
        first_later = min(phase for phase in phases if phase >= 10)
        low = max(4, first_later - comparison["depth"])
        high = min(58, max(low, phases[-1] - comparison["depth"]))
    if early_phase is not None:
        low = high = early_phase - 1
    profile = {"name": "partial-depth4-v1" if partial else "full-depth12-v1",
               **{k: config[k] for k in ("opening_depth", "midgame_depth", "endgame_depth",
                                         "exact_solver_empty_squares")},
               "opening_prefix_min": low, "opening_prefix_max": high, "target_phases": phases,
               "fallback": "next-trained-phase-then-s0" if partial else "none"}
    if comparison is not None:
        profile.update(name="table32-0058-comparison-v1", opponent=opponent,
                       pairs=comparison["pairs"], seed=m["seed"],
                       seats="swap-per-pair", cache_scope="turn", book="off",
                       time_limit_ms=m["settings"]["time_limit_ms"], node_limit=m["settings"]["node_limit"],
                       decision_timeout_seconds=m["settings"]["decision_timeout_seconds"])
        if gated:
            profile.update(name="table32-s0-gate-v1", extension_pairs=100)
        if early_phase is not None:
            profile.update(name="table32-opening-diagnostic-v1", target_opening_phase=early_phase)
        if background:
            profile.update(name="table32-previous-candidate-v1")
    total = (200 if extend else 20) if gated else comparison["pairs"] * 2
    if background and previous is None:
        total = 0
    if progress:
        progress("match", "start", 0, total, "running")
    driver.computed("input-verification", "sources", {"exposure_digest": m["exposure_digest"],
                    "candidate_digest": model.digest(artifact)})
    driver.computed("match20", "profile", profile)
    opening_failure = None
    try:
        plan = table32.opening_plan(m["seed"], forbidden, prefix_min=low, prefix_max=high,
                                  pairs=100 if gated else comparison["pairs"], reserved=reserved) if total else []
    except table32.OpeningPoolExhausted as error:
        if not background:
            raise
        opening_failure = {"stage": "opening-plan", "reason": str(error)}
        plan = []
    openings = driver.computed("match20", "opening-plan", plan)
    if driver.providers is not None:
        choose, _ = driver.providers
    elif background:
        choose = players.paired_candidate_provider(driver, background_pins, partial)
    else:
        choose, _ = table32.production_providers(driver)
    candidate_pin = st.pin(root / "candidate-artifact.json") if not background else None
    def check_reserved(board, side):
        st.require(not reserved or inputs.position_key(board, side) not in reserved,
                   "comparison reached a reserved opening")

    def comparison_decision(player, identifier, board, side, effective):
        check_reserved(board, side)
        if player == "baseline" and opponent == "random":
            return random_decision(m["seed"], identifier, board, side)
        return choose("strategic" if player == "baseline" and opponent == "strategic" else player,
                      identifier, board, side, decision_config(player, effective))

    def decision_config(player, effective):
        return {**effective, "trace_table32_phases": True} if early_phase is not None and player == "candidate" else effective

    def validate_decision(identifier, board, side, value, player):
        check_reserved(board, side)
        if player == "baseline" and opponent == "random":
            actual = {k: v for k, v in value.items() if k not in ("board", "side", "player")}
            st.require(actual == random_decision(m["seed"], identifier, board, side),
                       "random decision differs")
            return
        strategic = player == "baseline" and opponent == "strategic"
        effective = {**config, "time_limit_ms": m["settings"]["time_limit_ms"],
                     "node_limit": m["settings"]["node_limit"]}
        if background:
            players.validate_raw_decision(identifier, board, side, value, effective,
                expected_pins=background_pins[player],
                expected_evaluator="trained-table32-partial" if partial else "trained-table32")
            return
        pins = None
        if m["input_kind"] == "production":
            pins = {"executable": m["candidate_executable"]}
            if not strategic:
                pins["artifact"] = candidate_pin if player == "candidate" else m["baseline"]
            if player == "candidate" and partial:
                pins["fallback"] = m["baseline"]
        players.validate_raw_decision(identifier, board, side, value, decision_config(player, effective), expected_pins=pins,
            expected_evaluator=("trained-table32-partial" if partial else "trained-table32")
            if player == "candidate" else "strategic" if strategic else "trained")
    results, points, overlaps = [], 0, set()
    elapsed_seconds = 0.0
    match_exposure = {opening["canonical_key"] for opening in openings}
    observed_early = set()
    for index in range(total if opening_failure is None else 0):
        if gated and index == 20:
            st.require(points >= 10, "initial 20-game screen does not permit extension")
            gate_unit = "human-continue" if comparison is None else "match-gate-continue"
            driver.computed("explicit-match200", gate_unit, {"stage20_points": points,
                            "extend_to_200": True})
        phase = "explicit-match200" if gated and index >= 20 else "match20"
        opening = openings[index // 2]
        def play_game():
            started = time.monotonic()
            value = table32.match_game(index, opening, comparison_decision, config)
            if background:
                value["elapsed_seconds"] = time.monotonic() - started
            return value

        def validate_game(saved):
            if background:
                elapsed = saved.get("elapsed_seconds")
                st.require(type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed >= 0,
                           "invalid match game elapsed time")
                saved = {key: value for key, value in saved.items() if key != "elapsed_seconds"}
            rows = iter(saved["decisions"])
            def replay(player, identifier, board, side, _config):
                row = next(rows, None)
                st.require(row is not None and row["player"] == player and row["board"] == board and row["side"] == side,
                           "match state differs")
                validate_decision(identifier, board, side, row, player)
                return {k: v for k, v in row.items() if k not in ("board", "side", "player")}
            st.require(table32.match_game(index, opening, replay, config) == saved, "match replay differs")
            st.require(next(rows, None) is None, "extra match decisions")
            for side in ("B", "W"):
                check_reserved(saved["terminal_board"], side)
        game = driver.unit(phase, f"game-{index:03d}", play_game, validate_game,
                           index + 1, total if not gated or index >= 20 else 20)
        if progress:
            progress("match", f"game-{index:03d}", index + 1, total, "saved")
        points += game["points"]
        result = {"index": index, "score": game["score_candidate"], "points": game["points"]}
        if background:
            elapsed_seconds += game["elapsed_seconds"]
            result.update(pair=index // 2, opening_key=opening["canonical_key"],
                          candidate_seat="B" if index % 2 == 0 else "W",
                          elapsed_seconds=game["elapsed_seconds"])
        results.append(result)
        for row in game["decisions"]:
            if early_phase is not None and row["player"] == "candidate" and not row.get("forced_pass"):
                observed = players.traced_table32_phases(row["raw"]["stderr"])
                st.require(observed <= set(phases), "trace refers to a table absent from the candidate")
                observed_early.update(observed.intersection(range(1, 10)))
            key = inputs.position_key(row["board"], row["side"])
            if key in forbidden:
                overlaps.add(key)
            match_exposure.add(key)
        match_exposure.update(inputs.position_key(game["terminal_board"], side) for side in ("B", "W"))
        if gated and index == 19 and points < 10:
            break
    count = len(results)
    if early_phase is not None:
        st.require(early_phase in observed_early, "opening diagnostic did not evaluate its trained early phase")
    outcome = st.match_outcome(points, count) if gated else "comparison-complete"
    if background:
        if opening_failure is not None:
            outcome = "opening-pool-exhausted"
        elif previous is None:
            outcome = "no-previous-candidate"
    if progress:
        progress("match", "finish", count, total, "failed" if opening_failure else "complete")
    publications = [("exposure_keys", "exposure-keys", forbidden | match_exposure)]
    if comparison is not None and (gated or background):
        publications.append(("match_exposure_keys", "match-exposure-keys", match_exposure))
    published = {}
    for field, stem, keys in publications:
        path = root / f"{stem}-{count}.jsonl"
        data = b"".join(st.blob(key) for key in sorted(keys))
        if driver.execute:
            st.atomic_bytes(path, data, once=True)
        else:
            if not path.is_file():
                screening = outcome == "awaiting-explicit-continue"
                report_name = "screening-report.json" if screening else "report.json"
                receipt_name = "screening-verification.receipt.json" if screening else "offline-verification.receipt.json"
                st.require(not (root / report_name).exists() and not (root / receipt_name).exists(),
                           "published comparison exposure is missing")
                driver.finish()
                raise table32.MissingUnit("offline-verification", path.name)
            st.require(path.read_bytes() == data, f"combined exposure differs: {path.name}")
        published[field] = {"path": str(path.resolve()) if background and field == "match_exposure_keys" else path.name,
                            "sha256": training.sha256_file(path), "count": len(keys)}
    return st.seal({"version": VERSION, "manifest_digest": st.digest(m),
        "status": "awaiting-human" if outcome == "awaiting-explicit-continue" else "complete",
        "outcome": outcome, "coverage": m["coverage"], "match_profile": profile,
        "points": points, "games": count, "matches": results, "candidate_digest": model.digest(artifact),
        **({"candidate": comparison["candidate"], "previous_candidate": previous,
            "comparison_result": paired_results(results), "openings": openings,
            "elapsed_seconds": elapsed_seconds, "failure": opening_failure} if background else {}),
        **({"observed_early_table_phases": sorted(observed_early)} if early_phase is not None else {}),
        "incidental_overlap_keys": sorted(overlaps), **published,
        "source_settings": [r["settings"] for r in m["source_runs"]],
        "completed_prefix_digest": driver.journal.previous, "full_pilot_equivalent": False,
        "adopted_model_replaced": False, "acceptance_0018": False})


def discard_progress(*_event):
    pass


def verify(root, *, quiet=False):
    from table32_verify import verify_attempts
    root = Path(root)
    manifest, artifact, exposure = load(root)
    verify_attempts(root, manifest)
    report_progress = discard_progress if quiet else None
    scan = st.Journal(root, manifest)
    extension = any(entry["phase"] == "explicit-match200" for entry in scan.entries())
    if extension:
        screening_driver = table32.Driver(root, manifest, execute=False, progress=report_progress)
        screening = evaluate(screening_driver, artifact, exposure)
        st.require(screening["outcome"] == "awaiting-explicit-continue"
                   and st.read(root / "screening-report.json") == screening,
                   "screening report differs from offline replay")
        st.require(st.read(root / "screening-verification.receipt.json") == st.seal({
            "report_digest": st.digest(screening), "manifest_digest": st.digest(manifest),
            "prefix_digest": screening["completed_prefix_digest"]}),
            "screening verification receipt differs")
    driver = table32.Driver(root, manifest, execute=False, progress=report_progress)
    try:
        report = evaluate(driver, artifact, exposure, extend=extension)
        driver.finish()
        screening = report["outcome"] == "awaiting-explicit-continue"
        target = root / ("screening-report.json" if screening else "report.json")
        receipt = root / ("screening-verification.receipt.json" if screening else "offline-verification.receipt.json")
        if not target.is_file():
            st.require(not receipt.exists(), "published comparison report is missing")
            raise table32.MissingUnit("offline-verification", target.name)
    except table32.MissingUnit as missing:
        st.require(not (root / "report.json").exists(), "incomplete run has final report")
        return {"status": "incomplete", "outcome": "saved-prefix-verified",
                "completed_units": driver.journal.cursor, "prefix_digest": driver.journal.previous,
                "resume_phase": missing.phase, "missing_unit": missing.unit}
    st.require(st.read(target) == report, "combined report differs from offline replay")
    if receipt.exists():
        st.require(st.read(receipt) == st.seal({"report_digest": st.digest(report),
            "manifest_digest": st.digest(manifest), "prefix_digest": report["completed_prefix_digest"]}),
            "verification receipt differs")
    return report


def execute(root, *, attempt, progress_every, extend=False, progress=None, resume_from=None, providers=None):
    root = Path(root)
    manifest, artifact, exposure = load(root)
    report_progress = discard_progress if progress is not None else None
    if extend:
        st.require(uses_match_gate(manifest.get("comparison")), "fixed comparisons cannot extend to 200 games")
        screen_path = root / "screening-report.json"
        receipt_path = root / "screening-verification.receipt.json"
        st.require(screen_path.is_file() and receipt_path.is_file(), "extension requires verified 20-game screen")
        screen, receipt = st.read(screen_path), st.read(receipt_path)
        st.require(screen == st.seal(screen) and screen.get("outcome") == "awaiting-explicit-continue"
                   and screen["points"] >= 10 and receipt == st.seal({"report_digest": st.digest(screen),
                       "manifest_digest": st.digest(manifest), "prefix_digest": screen["completed_prefix_digest"]}),
                   "extension requires verified 20-game screen")
        replay = table32.Driver(root, manifest, execute=False, progress=report_progress)
        st.require(evaluate(replay, artifact, exposure) == screen,
                   "screening report differs from offline replay")
    driver = table32.Driver(root, manifest, execute=True, every=progress_every, attempt=attempt,
                            resume_from=resume_from, progress=report_progress, providers=providers)
    try:
        report = evaluate(driver, artifact, exposure, extend=extend, progress=progress)
        driver.finish()
        screening = report["outcome"] == "awaiting-explicit-continue"
        target = "screening-report.json" if screening else "report.json"
        st.atomic(root / target, report, once=True)
        if hasattr(driver, "close_players"):
            driver.close_players()
        if progress:
            progress("verification", "match-receipt", 0, 1, "running")
        checked = verify(root, quiet=progress is not None)
        st.require(checked == report, "independent verification differs")
        name = "screening-verification.receipt.json" if screening else "offline-verification.receipt.json"
        st.atomic(root / name, st.seal({"report_digest": st.digest(report),
            "manifest_digest": st.digest(manifest), "prefix_digest": report["completed_prefix_digest"]}), once=True)
        st.atomic(root / "status.json", report)
        if progress:
            progress("verification", "match-receipt", 1, 1, "complete")
        return report
    finally:
        if hasattr(driver, "close_players"):
            driver.close_players()


def compare_background(root, current_root, previous_root, *, seed, pairs, depth, exact_empty,
                       forbidden=(), reserved=(), attempt=None, progress=None, providers=None,
                       execute=True):
    """Prepare, resume, or independently replay a background comparison."""
    root = Path(root).resolve()
    expected, _, _ = background_inputs(current_root, previous_root, seed=seed, pairs=pairs,
                                       depth=depth, exact_empty=exact_empty, forbidden=forbidden,
                                       reserved=reserved)
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        st.require(not root.exists() or all(".tmp-" in path.name for path in root.iterdir()),
                   "background comparison manifest is missing")
        if not execute:
            raise table32.MissingUnit("input-verification", "comparison-manifest")
        st.atomic(manifest_path, expected, once=True)
    st.require(st.read(manifest_path) == expected, "saved background comparison inputs differ")
    receipt = root / "offline-verification.receipt.json"
    if not execute or receipt.is_file():
        report = verify(root, quiet=True)
        if report["status"] == "incomplete" or not receipt.is_file():
            raise table32.MissingUnit("match20", report.get("missing_unit", "comparison-receipt"))
        return report
    report = execute_background_comparison(root, attempt, progress, providers)
    result = report["comparison_result"]
    if result is None:
        previous = report["previous_candidate"]
        print(f"table32-comparison candidate={report['candidate']['id']} "
              f"previous={previous['id'] if previous else 'none'} "
              f"outcome={report['outcome']} elapsed={format_elapsed(report['elapsed_seconds'])}", flush=True)
    else:
        print(f"table32-comparison candidate={report['candidate']['id']} "
              f"previous={report['previous_candidate']['id']} "
              f"wins={result['wins']} draws={result['draws']} losses={result['losses']} "
              f"candidate_win_rate={result['candidate_win_rate']:.3%} "
              f"previous_win_rate={result['previous_win_rate']:.3%} "
              f"win_rate_gap_pp={result['win_rate_gap_pp']:.3f} "
              f"score_rate={result['score_rate']:.3%} score_rate_gap_pp={result['score_rate_gap_pp']:.3f} "
              f"elapsed={format_elapsed(report['elapsed_seconds'])}", flush=True)
    return report


def execute_background_comparison(root, attempt, progress, providers):
    return execute(root, attempt=attempt, progress_every=getattr(progress, "every", 1),
                   progress=progress, providers=providers)


def run(args):
    import table32_process
    root = args.run_root.resolve()
    manifest, _, _ = load(root)
    if "comparison" not in manifest:
        st.require(table32.clean_commit() == manifest["producer_commit"], "execution commit changed; use new root")
    def worker(attempt):
        execute(root, attempt=attempt, progress_every=args.progress_every, extend=args.extend_to_200,
                resume_from=args.resume_from)
    table32_process.supervise(root, manifest, worker, progress_every=args.progress_every,
        resume_from=args.resume_from, extend=args.extend_to_200, attempt_wall_seconds=args.attempt_wall_seconds)
    return st.read(root / "status.json")


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prep = commands.add_parser("prepare")
    prep.add_argument("--run-root", type=Path, required=True)
    prep.add_argument("--source-root", type=Path, action="append", required=True)
    prep.add_argument("--candidate-executable", type=Path, required=True)
    prep.add_argument("--candidate-source-commit", required=True)
    prep.add_argument("--opponent", choices=("s0", "strategic", "random"))
    prep.add_argument("--match-gate", action="store_true", help="screen S0 for 20 games and allow a verified extension to 200")
    prep.add_argument("--early-opening", action="store_true", help="diagnose actual use of a trained 0058 opening table")
    prep.add_argument("--match-pairs", type=int, default=10)
    prep.add_argument("--match-depth", type=int)
    prep.add_argument("--match-exact-empty", type=int)
    prep.add_argument("--reserved-opening-keys", type=Path)
    prep.add_argument("--exclude-exposure-keys", type=Path, action="append", default=[])
    for name, value in {"seed": inputs.SEED, "time-limit-ms": 0, "node-limit": 0,
                        "decision-timeout-seconds": 0, "max-wall-seconds": 259200,
                        "producer-rss-kib": 262144, "child-rss-kib": 1572864}.items():
        prep.add_argument("--" + name, type=int, default=value)
    for name in ("run", "resume", "verify"):
        command = commands.add_parser(name)
        command.add_argument("--run-root", type=Path, required=True)
        if name != "verify":
            command.add_argument("--progress-every", type=inputs.rf.positive_interval, default=1)
            command.add_argument("--resume-from", choices=st.PHASES)
            command.add_argument("--extend-to-200", action="store_true")
            command.add_argument("--attempt-wall-seconds", type=int)
    args = parser.parse_args(argv)
    result = prepare(args) if args.action == "prepare" else verify(args.run_root) if args.action == "verify" else run(args)
    print(f"table32-combine {args.action} root={args.run_root} digest={st.digest(result)} "
          f"outcome={result.get('outcome', 'prepared')}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except (training.TrainingError, ValueError, OSError, KeyError, TypeError) as error:
        print(f"table32-combine error: {error}", file=sys.stderr)
        raise SystemExit(2)
