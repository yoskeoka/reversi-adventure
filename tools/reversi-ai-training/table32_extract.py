"""Disk-backed split exclusion and ordered training rows."""
from __future__ import annotations

import collections
import json
import sqlite3
import tempfile
from pathlib import Path

import table32_inputs as inputs
import table32_model as model
import table32_store as st


def build(games, labels, specs, folder, *, early_limit, limits=None, target_phases=None,
          expected_prefixes=None, trusted_import_count=0, train_collision_priority=False,
          opening_coverage=False, fixed_rows=(), coverage_minima=None, reserved_keys=(),
          scale_minima=None, prior_coverage=None, excluded_keys=(), on_phase=None,
          phase_groups=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    selected = tuple(range(60)) if target_phases is None else tuple(target_phases)
    st.require(bool(selected) and all(type(p) is int and 0 <= p < 60 for p in selected),
               "invalid target phases")
    selected_set = set(selected)
    st.require(len(selected_set) == len(selected),
               "invalid target phases")
    if phase_groups is not None:
        st.require(all(group for group in phase_groups)
                   and [p for group in phase_groups for p in group] == sorted(selected),
                   "phase groups differ from extraction targets")
    if expected_prefixes is None:
        expected_prefixes = sorted({spec["prefix_length"] for spec in specs})
    # Preserve legacy keys while reporting operator-selected and imported
    # prefixes, including those whose rows were all excluded.
    reported_prefixes = sorted(set(inputs.PREFIX_LENGTHS) | set(expected_prefixes)
                               | {spec["prefix_length"] for spec in specs})
    counts, prefix, raw_counts = collections.Counter(), collections.Counter(), collections.Counter()
    raw_prefix, side_counts = collections.Counter(), collections.Counter()
    run_games = collections.Counter()
    rejected_reserved, reached = collections.Counter(), collections.Counter()
    adopted_games = collections.defaultdict(set)
    reserved = set(reserved_keys)
    excluded = set(excluded_keys)
    scaling = scale_minima is not None
    breakdown = collections.defaultdict(collections.Counter)
    prefix_games = collections.defaultdict(set)
    pattern_coverage = {}
    with tempfile.TemporaryDirectory(prefix="table32-split-") as temporary:
        db = sqlite3.connect(str(Path(temporary) / "rows.sqlite"))
        db.execute("PRAGMA cache_size=-8192")
        db.execute("CREATE TABLE rows (ordinal INTEGER PRIMARY KEY, id TEXT UNIQUE, key TEXT, "
                   "split TEXT, phase INTEGER, prefix INTEGER, value TEXT, origin INTEGER)")
        if phase_groups is not None:
            db.execute("CREATE TABLE origins (ordinal INTEGER PRIMARY KEY, shard TEXT, "
                       "game_id TEXT, start_key TEXT, UNIQUE(shard, game_id))")

        def add(row, origin=None):
            if row["phase"] not in selected_set:
                return
            split, phase, length = row["split"], row["phase"], row["prefix_length"]
            raw_counts[(split, phase)] += 1
            if length is not None:
                raw_prefix[(split,length)]+=1
            if scaling:
                breakdown[(split, phase, length)]["raw_rows"] += 1
            if row["canonical_key"] in reserved:
                rejected_reserved[(split, phase)] += 1
                if scaling:
                    breakdown[(split, phase, length)]["reserved_rows"] += 1
                return
            if scaling and row["canonical_key"] in excluded:
                breakdown[(split, phase, length)]["exposure_rows"] += 1
                return
            db.execute("INSERT INTO rows(id,key,split,phase,prefix,value,origin) VALUES (?,?,?,?,?,?,?)",
                       (row["id"], row["canonical_key"], split, phase, length, st.blob(row).decode(), origin))
        game_count = 0
        for game_count, game in enumerate(games, 1):
            st.require(game_count <= len(specs) and game["spec"] == specs[game_count-1],
                       "generation differs from frozen plan")
            spec = game["spec"]
            if game_count <= trusted_import_count:
                rows = [{"id": f"{spec['game_id']}-{cursor:03}", "game_id": spec["game_id"],
                         "split": spec["split"], "prefix_length": spec["prefix_length"],
                         "board": turn["board"], "side": turn["side"],
                         "phase": inputs.phase(turn["board"]),
                         "target": game["final_score_black"] * (1 if turn["side"] == "B" else -1),
                         "source_kind": "project-owned-s0-terminal", "score_contract": inputs.training.SCORE_CONTRACT,
                         "canonical_key": inputs.position_key(turn["board"], turn["side"])}
                        for cursor, turn in enumerate(game["decisions"])]
            else:
                rows = inputs.replay_game(game, limits=limits)
            if opening_coverage:
                # Only the selected opening belongs to this phase/split. Later
                # decisions remain exposures but cannot leak into another split.
                rows = rows[:1]
            if coverage_minima is not None or scaling:
                run_games[(spec["split"], spec["prefix_length"])] += 1
                for phase in {row["phase"] for row in rows if row["phase"] in selected_set}:
                    reached[(spec["split"], phase)] += 1
                    if scaling:
                        breakdown[(spec["split"], phase, spec["prefix_length"])]["reached_games"] += 1
            origin = None
            if phase_groups is not None and any(row["phase"] in selected_set for row in rows):
                opening = game["opening"]
                start_key = inputs.position_key(opening["board"], opening["side"])
                origin = game_count
                db.execute("INSERT INTO origins VALUES (?,?,?,?)",
                           (origin, spec.get("shard_id", ""), spec["game_id"], start_key))
            for row in rows:
                add(row, origin)
        st.require(game_count == len(specs), "generation incomplete")
        label_count = 0
        for label_count, label in enumerate(labels, 1):
            st.require(label_count <= early_limit, "early label budget exceeded")
            add(inputs.early_row(label, limits=limits))
        fixed_count = 0
        for row in fixed_rows:
            fixed_count += 1
            add(row)
        db.execute("CREATE INDEX key_split ON rows(key,split)")
        db.execute("CREATE INDEX split_phase ON rows(split,phase)")
        db.execute("CREATE TABLE collisions AS SELECT key FROM rows GROUP BY key HAVING COUNT(DISTINCT split)>1")
        db.execute("CREATE TABLE train_priority (key TEXT PRIMARY KEY)")
        if train_collision_priority:
            # An initial position is necessarily shared by all games. Assign
            # shared positions to training only; never expose them to validation.
            db.execute("INSERT INTO train_priority SELECT DISTINCT rows.key FROM rows JOIN collisions c ON rows.key=c.key WHERE rows.split='train'")
        db.execute("CREATE INDEX collisions_key ON collisions(key)")
        db.execute("CREATE TABLE first_row(ordinal INTEGER PRIMARY KEY, key TEXT, split TEXT)")
        db.execute("INSERT INTO first_row SELECT MIN(ordinal),key,split FROM rows GROUP BY key,split")
        db.execute("CREATE INDEX first_key_split ON first_row(key,split)")
        unique = {(split, phase): count for split, phase, count in db.execute(
            "SELECT rows.split,rows.phase,COUNT(*) FROM rows JOIN first_row f USING (ordinal) "
            "GROUP BY rows.split,rows.phase")} if coverage_minima is not None else {}
        db.commit()
        paths = {}
        completed = 0
        retained = ("FROM rows JOIN first_row f ON rows.ordinal=f.ordinal "
                    "LEFT JOIN collisions c ON rows.key=c.key LEFT JOIN train_priority t ON rows.key=t.key "
                    "WHERE (c.key IS NULL OR (t.key IS NOT NULL AND rows.split='train')) ")
        for split in ("train", "validation", "test"):
            for phase in range(60):
                address_counts = (collections.Counter() if scaling and phase_groups is None
                                  and split == "train" and phase in selected_set else None)
                path = folder / f"{split}-{phase:02d}.jsonl"
                with path.open("wb") as stream:
                    query = ("SELECT rows.value " + retained
                             + "AND rows.split=? AND rows.phase=? ORDER BY rows.ordinal")
                    for (encoded,) in db.execute(query, (split, phase)):
                        row = json.loads(encoded)
                        row["features"] = model.features(row["board"], row["side"])
                        stream.write(st.blob(row))
                        counts[(split, phase)] += 1
                        if (coverage_minima is not None or scaling) and row["game_id"] is not None:
                            adopted_games[(split, phase)].add(row["game_id"])
                        if scaling:
                            key = (split, phase, row["prefix_length"])
                            breakdown[key]["unique_rows"] += 1
                            if row["game_id"] is not None:
                                prefix_games[key].add(row["game_id"])
                        if address_counts is not None:
                            address_counts.update(row["features"])
                        side_counts[(split,row["side"])]+=1
                        if row["prefix_length"] is not None:
                            prefix[(split, row["prefix_length"])] += 1
                paths[path.name] = st.pin(path)["sha256"]
                if address_counts is not None:
                    pattern_coverage[phase] = {"observed_addresses": len(address_counts),
                        "address_occurrence_histogram": {str(k): v for k, v in
                            sorted(collections.Counter(address_counts.values()).items())}}
                if on_phase is not None and phase in selected_set:
                    completed += 1
                    on_phase(f"{phase:02}-{split}", completed, len(selected) * len(inputs.SPLIT_COUNTS))
        with (folder / "excluded.jsonl").open("wb") as stream:
            query = ("SELECT rows.id,rows.key,rows.split,c.key IS NOT NULL,rows.phase,rows.prefix FROM rows "
                     "JOIN first_row f ON rows.key=f.key AND rows.split=f.split "
                     "LEFT JOIN collisions c ON rows.key=c.key "
                     "LEFT JOIN train_priority t ON rows.key=t.key "
                     "WHERE (c.key IS NOT NULL AND NOT (t.key IS NOT NULL AND rows.split='train')) "
                     "OR rows.ordinal<>f.ordinal ORDER BY rows.ordinal")
            for identifier, key, split, collision, phase, length in db.execute(query):
                if scaling:
                    breakdown[(split, phase, length)]["duplicate_rows"] += 1
                stream.write(st.blob({"id": identifier, "key": key, "split": split,
                    "reason": "cross-split-canonical-collision" if collision else "within-split-canonical-duplicate"}))
        with (folder / "exposure-keys.jsonl").open("wb") as stream:
            for (key,) in db.execute("SELECT DISTINCT key FROM rows ORDER BY key"):
                stream.write(st.blob(key))
        grouped = ({} if phase_groups is None else
                   {"phase_groups": _group_coverage(db, retained, phase_groups, paths, counts)})
        db.close()
    for name in ("excluded.jsonl", "exposure-keys.jsonl"):
        paths[name] = st.pin(folder / name)["sha256"]
    missing = [p for p in selected if not counts[("train", p)] and not (opening_coverage and p == 0)]
    missing_validation = [p for p in selected if not counts[("validation", p)]]
    split_missing = [s for s in ("train", "validation", "test") if not any(counts[(s,p)] for p in range(60))]
    prefix_missing = [[s, length] for s in ("train", "validation", "test")
                      for length in expected_prefixes if not prefix[(s,length)]]
    status = ("training-phase-unavailable" if missing else
              "input-coverage-unavailable" if not opening_coverage and (split_missing or prefix_missing) else "ready")
    coverage = {}
    if coverage_minima is not None:
        shortages = [{"phase": p, "split": s, "minimum": coverage_minima[s],
                      "adopted": counts[(s, p)], "adopted_games": len(adopted_games[(s, p)])}
                     for p in selected if p >= 10 for s in coverage_minima
                     if len(adopted_games[(s, p)]) < coverage_minima[s]]
        status = ("training-phase-unavailable" if missing else
                  "input-coverage-unavailable" if shortages or prefix_missing else "ready")
        coverage = {"fixed_opening_labels": fixed_count,
                    "coverage_minima": coverage_minima, "coverage_shortages": shortages,
                    "games_per_prefix": {s: {str(p): run_games[(s, p)] for p in expected_prefixes}
                                         for s in coverage_minima},
                    "reached_games": {s: {str(p): reached[(s, p)] for p in selected} for s in coverage_minima},
                    "adopted_phase_games": {s: {str(p): len(adopted_games[(s, p)]) for p in selected}
                                            for s in coverage_minima},
                    "unique_phase_rows": {s: {str(p): unique.get((s, p), 0) for p in selected} for s in coverage_minima},
                    "reserved_phase_rows": {s: {str(p): rejected_reserved[(s, p)] for p in selected}
                                            for s in coverage_minima},
                    "test_unavailable": [p for p in selected if not counts[("test", p)]]}
    if scaling:
        shortages, scale_coverage = _scale_coverage(
            selected, scale_minima, prior_coverage or {}, breakdown, prefix_games,
            adopted_games, pattern_coverage)
        status = ("training-phase-unavailable" if missing else
                  "input-coverage-unavailable" if shortages else "ready")
        coverage.update(coverage_shortages=shortages, scale_coverage=scale_coverage,
                        fixed_opening_labels=fixed_count,
                        test_unavailable=[p for p in selected if not counts[("test", p)]])
    return {"outputs": paths, "games": game_count, "early_labels": label_count,
            "raw_phase_rows": {s: {str(p): raw_counts[(s,p)] for p in range(60)} for s in ("train", "validation", "test")},
            "phase_rows": {s: {str(p): counts[(s,p)] for p in range(60)} for s in ("train", "validation", "test")},
            "prefix_rows": {s: {str(p): prefix[(s,p)] for p in reported_prefixes} for s in ("train", "validation", "test")},
            "raw_prefix_rows": {s: {str(p):raw_prefix[(s,p)] for p in reported_prefixes} for s in ("train","validation","test")},
            "side_rows":{s:{side:side_counts[(s,side)] for side in ("B","W")} for s in ("train","validation","test")},
            "training_unavailable": missing, "validation_unavailable": missing_validation,
            **({"test_unavailable": [p for p in selected if not counts[("test", p)]],
                "fixed_zero_phases": [0] if 0 in selected else []} if opening_coverage else {}),
            "split_missing": split_missing, "prefix_missing": prefix_missing,
            **coverage, **grouped, "status": status}


def _group_coverage(db, retained, phase_groups, paths, counts):
    report = []
    for phases in phase_groups:
        by_split = {}
        report.append({"phases": list(phases), "splits": by_split})
        phase_params = ",".join("?" for _ in phases)
        query = ("SELECT COUNT(*), COUNT(DISTINCT start_key) FROM origins WHERE ordinal IN "
                 "(SELECT rows.origin " + retained
                 + f"AND rows.split=? AND rows.phase IN ({phase_params}))")
        for split in inputs.SPLIT_COUNTS:
            games, starts = db.execute(query, (split, *phases)).fetchone()
            ordered = []
            for phase in phases:
                path = f"{split}-{phase:02d}.jsonl"
                ordered.append({"phase": phase, "path": path, "sha256": paths[path]})
            by_split[split] = {"rows": sum(counts[(split, phase)] for phase in phases),
                               "games": games, "starts": starts,
                               "inputs": ordered, "input_digest": st.digest(ordered)}
    return report


def _scale_coverage(phases, minima, prior, breakdown, prefix_games, adopted_games,
                    pattern_coverage):
    fields = ("raw_rows", "unique_rows", "reached_games", "adopted_games",
              "duplicate_rows", "reserved_rows", "exposure_rows")
    prefixes = collections.defaultdict(list)
    for (split, phase, length), counts in breakdown.items():
        key = (split, phase, length)
        prefixes[(split, phase)].append(("fixed" if length is None else str(length), {
            **{name: counts[name] for name in fields},
            "adopted_games": len(prefix_games[key]),
        }))
    report, shortages = {}, []
    for phase in phases:
        by_split = report[str(phase)] = {}
        for split in inputs.SPLIT_COUNTS:
            by_prefix = dict(prefixes[(split, phase)])
            summary = {name: sum(entry[name] for entry in by_prefix.values()) for name in fields}
            summary["adopted_games"] = len(adopted_games[(split, phase)])
            previous = prior.get(str(phase), {}).get(split, {})
            previous_prefixes = previous.get("prefixes", {})
            for length in sorted(by_prefix.keys() | previous_prefixes.keys()):
                entry = by_prefix.setdefault(length, dict.fromkeys(fields, 0))
                prior_entry = previous_prefixes.get(length, {})
                entry.update({f"net_{name}": entry[name] - prior_entry.get(name, 0)
                              for name in fields})
            summary.update({f"net_{name}": value - previous.get(name, 0)
                            for name, value in summary.items()})
            summary["prefixes"] = by_prefix
            if split == "train" and phase in pattern_coverage:
                summary.update(pattern_coverage[phase])
                summary["net_observed_addresses"] = (
                    summary["observed_addresses"] - previous.get("observed_addresses", 0))
            by_split[split] = summary
            floor = minima.get(str(phase), {}).get(split, {"rows": 0, "games": 0})
            if summary["unique_rows"] < floor["rows"] or summary["adopted_games"] < floor["games"]:
                shortages.append({"phase": phase, "split": split,
                                  "minimum_rows": floor["rows"], "minimum_games": floor["games"],
                                  "adopted": summary["unique_rows"], "adopted_games": summary["adopted_games"]})
    return shortages, report


def phase_rows(folder, split, phase):
    # Deliberately load only one occupied-disc phase, never the full corpus.
    path = Path(folder) / f"{split}-{phase:02d}.jsonl"
    with path.open() as stream:
        return [json.loads(line) for line in stream]
