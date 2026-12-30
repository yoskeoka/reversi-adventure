#!/usr/bin/env python3
"""Measure real phase 10 Oracle batches on the same seeded sample."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
from itertools import combinations
import math
import os
from pathlib import Path
import platform
import random
import signal
import statistics
import subprocess
import tempfile
import time

import table32_corpus as corpus
import table32_labels as labels
import table32_store as store
import training


def sample_positions(root, seed, count):
    manifest = corpus.read_manifest(root)
    labels.require([row["phase"] for row in manifest["phases"]] == [10], "requires a phase 10 corpus")
    ranks = set(random.Random(seed).sample(range(manifest["total_count"]), count))
    records = []
    for shard in manifest["shards"]:
        start = int(shard["first_id"].split("-")[1])
        if any(start <= rank < start + shard["count"] for rank in ranks):
            records.extend(row for index, row in enumerate(corpus.iter_shard(root, shard), start)
                           if index in ranks)
    return manifest, records


def measure_batch(queries, manifest):
    problems = [labels.oracle.to_egaroucid_problem(board, effective)
                for _, board, _, effective, _, _ in queries if effective]
    if not problems:
        return "", 0, 0
    with tempfile.TemporaryDirectory(prefix="table32-phase10-") as directory:
        problem = Path(directory) / "positions.txt"
        rss = Path(directory) / "peak-rss.txt"
        problem.write_text("\n".join(problems) + "\n", encoding="ascii")
        command = ["/usr/bin/time", "-f", "%M", "-o", str(rss), *labels._console_args(manifest, problem)]
        started = time.monotonic()
        timeout = manifest["settings"]["timeout_seconds"]
        with subprocess.Popen(command, cwd=manifest["runtime"]["working_directory"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              start_new_session=True) as proc:
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except BaseException as error:
                # GNU time wraps the Console, so stop its entire process group.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.communicate()
                if isinstance(error, subprocess.TimeoutExpired):
                    raise ValueError(f"Oracle batch timed out after {timeout}s") from error
                raise
        elapsed = time.monotonic() - started
        labels.require(proc.returncode == 0, f"Oracle batch failed with exit {proc.returncode}: {stderr.strip()}")
        labels.require("[ERROR]" not in stderr and "[FATAL]" not in stderr, stderr.strip())
        return stdout, elapsed, int(rss.read_text())


def measure(records, manifest, jobs, *, children=0):
    def batch(queries):
        stdout, seconds, peak_rss = measure_batch(queries, manifest)
        rows = labels._labels(queries, stdout, manifest["settings"],
                              minimum_depth=manifest["settings"]["level"])
        return {"rows": rows, "stdout": stdout, "wall_seconds": seconds, "peak_rss_kib": peak_rss}

    root_queries = labels._positions(records)
    size = manifest["settings"]["batch_size"]
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        def batches(queries):
            return list(pool.map(batch, [queries[i:i + size] for i in range(0, len(queries), size)]))

        started = time.monotonic()
        roots = batches(root_queries)
        elapsed = time.monotonic() - started
        root_rows = [row for result in roots for row in result["rows"]]
        labels.require(all(record["terminal"] == (row["kind"] == "terminal")
                           for record, row in zip(records, root_rows, strict=True)),
                       "sample terminal flags differ from solver queries")
        followups = []
        # Use corpus order for this subset so candidate configurations query identical boards.
        for identifier, board, _, effective, _, moves in root_queries[:children]:
            for move in moves:
                child = labels.oracle.apply_move(board, effective, move)
                followups.append((f"{identifier}:{move}", child, labels.oracle.other(effective)))
        candidate_results = batches(labels._queries(followups))
    size_on_disk = sum(len(gzip.compress(store.blob(result), mtime=0)) for result in roots)
    return {
        "wall_seconds": elapsed,
        "positions_per_second": len(records) / elapsed,
        "failed_batches": 0,
        "peak_solver_rss_kib": max(result["peak_rss_kib"] for result in roots),
        "compressed_batch_bytes": size_on_disk,
        "median_search_ms": statistics.median(row["search_ms"] for row in root_rows),
        "total_search_ms": sum(row["search_ms"] for row in root_rows),
        "roots": roots,
        "children": candidate_results,
    }


def compare(candidate, reference):
    """Compare root errors and tie-aware reference move choices."""
    labels.require(reference == store.seal(reference)
                   and candidate["sample"] == reference["sample"]
                   and candidate["corpus_digest"] == reference["corpus_digest"]
                   and reference["manifest"]["source"]["version"] == "7.8.1"
                   and reference["manifest"]["settings"]["level"] == 21,
                   "expected matching phase 10 sample and level 21 reference")
    actual = {row["id"]: row for batch in candidate["roots"] for row in batch["rows"]}
    baseline = {row["id"]: row for batch in reference["roots"] for row in batch["rows"]}
    labels.require(actual.keys() == baseline.keys(), "root IDs differ from reference")
    errors = sorted(abs(row["score"] - baseline[identifier]["score"])
                    for identifier, row in actual.items())

    def sign(value):
        return (value > 0) - (value < 0)

    def candidate_scores(report):
        groups = {}
        for batch in report["children"]:
            for row in batch["rows"]:
                identifier, move = row["id"].split(":")
                groups.setdefault(identifier, {})[move] = -row["score"]
        return groups

    measured_scores = candidate_scores(candidate)
    regret, ordering = [], []
    for identifier, scores in candidate_scores(reference).items():
        choice = actual[identifier]["move"]
        labels.require(choice in scores, "root choice missing from reference candidates")
        regret.append(max(scores.values()) - scores[choice])
        if identifier in measured_scores:
            proposed = measured_scores[identifier]
            labels.require(proposed.keys() == scores.keys(), "legal candidate sets differ")
            ordering.extend(sign(proposed[a] - proposed[b]) == sign(scores[a] - scores[b])
                            for a, b in combinations(scores, 2))
    return {
        "root_mae": statistics.mean(errors),
        "root_abs_error_p50": statistics.median(errors),
        "root_abs_error_p95": errors[math.ceil(len(errors) * 0.95) - 1],
        "root_sign_matches": sum(sign(row["score"]) == sign(baseline[identifier]["score"])
                                 for identifier, row in actual.items()),
        "root_move_matches": sum(row["move"] == baseline[identifier]["move"]
                                 for identifier, row in actual.items()),
        "candidate_positions": len(regret),
        "reference_best_matches": regret.count(0),
        "mean_regret": statistics.mean(regret) if regret else None,
        "max_regret": max(regret) if regret else None,
        "order_matches": sum(ordering),
        "candidate_pairs": len(ordering),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("corpus-root", "runtime-receipt", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name, default in (("seed", 78), ("count", 100), ("batch-size", 100), ("jobs", 1),
                          ("threads", 1), ("hash-level", 25), ("children", 0), ("timeout-seconds", 1800)):
        parser.add_argument("--" + name, type=int, default=default)
    parser.add_argument("--level", type=int, required=True)
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    try:
        labels.require(4 <= args.level <= 21 and 1 <= args.jobs <= 32
                       and 1 <= args.count <= 1024 and 0 <= args.children <= args.count,
                       "invalid benchmark level, jobs or sample size")
        identity, records = sample_positions(args.corpus_root, args.seed, args.count)
        receipt = labels.oracle.verify_runtime_receipt(args.runtime_receipt, require_current_source=False)
        manifest = {
            "runtime": receipt["runtime"],
            "source": labels._source_metadata(receipt["oracle_version"], receipt["source_url"],
                                              receipt["source_archive"], store.pin(args.runtime_receipt)),
            "settings": labels._settings(args.level, args.threads, args.hash_level, args.timeout_seconds,
                                         args.batch_size, 0),
        }
        with tempfile.TemporaryDirectory(prefix="table32-phase10-calibration-") as directory:
            manifest = store.seal(manifest)
            labels._calibrate(Path(directory), manifest, execute=True)
            calibration = store.read(Path(directory) / "calibration.json")
        result = measure(records, manifest, args.jobs, children=args.children)
        report = {
            "corpus_digest": identity["digest"], "seed": args.seed, "jobs": args.jobs,
            "system": platform.platform(),
            "manifest": manifest, "calibration": calibration, "sample": records, **result,
        }
        if args.reference:
            reference = store.read(args.reference)
            result["comparison"] = compare(report, reference)
            report["comparison"] = result["comparison"]
            report["reference_digest"] = reference["digest"]
        store.atomic(args.output, store.seal(report), once=True)
        print(store.blob({key: value for key, value in result.items() if key not in ("roots", "children")})
              .decode("utf-8"), end="")
    except (ValueError, OSError, training.TrainingError, labels.oracle.OracleError) as error:
        parser.exit(2, f"table32 phase 10 benchmark: {error}\n")


if __name__ == "__main__":
    main()
