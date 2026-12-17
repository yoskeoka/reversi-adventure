#!/usr/bin/env python3
"""Run Strategic coefficient screens and independently confirm every eligible candidate (0074)."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import strategic_trial as trial

benchmark, model, league = trial.benchmark, trial.model, trial.league
require = trial.require
BASELINE = league.ROOT / "models/strategic/default-v2.json"
BASELINE_SHA256 = "d4a93258412385eff8ccff4677281dec7652eef53dd32fdb5da4d3ad690b4055"
DEFAULT_OUTPUT = league.ROOT / ".local/reversi-ai-runs/0074-strategic-parameter-tuning"
SOURCE_PATH = "tools/reversi-ai-benchmark/strategic_parameter_tuning.py"
# In plan order: feature, first placement, baseline, lower and higher coefficient.
BANDS = (
    ("mobility", 31, 10, 8, 12),
    ("corner_control", 16, 100, 80, 120),
    ("edge_control", 16, 5, 4, 6),
    ("corner_control", 31, 100, 80, 120),
    ("parity", 16, 15, 12, 18),
    ("mobility", 46, 10, 8, 12),
    ("corner_control", 1, 100, 80, 120),
    ("stability", 31, 20, 16, 24),
    ("edge_control", 1, 5, 4, 6),
    ("edge_control", 46, 5, 4, 6),
    ("parity", 31, 15, 12, 18),
)
CARDS = tuple((f"{number:02d}-{feature}-{first}-{value}", feature, first, baseline, value)
              for number, (feature, first, baseline, low, high) in enumerate(BANDS, 1)
              for value in (low, high))


class Progress(trial.Progress):
    def emit(self, status):
        elapsed = int(time.monotonic() - self.started)
        print(f"progress strategic-parameter-tuning stage={self.stage} status={status} "
              f"done={self.done} total={self.total} elapsed_seconds={elapsed} "
              f"elapsed={trial.format_elapsed(elapsed)}", file=sys.stderr, flush=True)


@contextmanager
def stage(name, total):
    progress = Progress(name, 1, 0, total)
    progress.emit("started")
    try:
        yield progress
    except (Exception, KeyboardInterrupt):
        progress.emit("failed")
        raise
    progress.emit("completed" if total else "skipped")


def freeze_json(path, value):
    if path.exists():
        require(benchmark.read_canonical(path) == value, f"frozen data differs: {path}")
    else:
        benchmark.atomic_write(path, value)


def freeze_inputs(output):
    require(benchmark.digest(BASELINE) == BASELINE_SHA256,
            "default Strategic v2 baseline changed; review the comparison baseline before running")
    inputs = output / "inputs"
    receipt = output / "inputs.json"
    paths = {"cli": inputs / "reversi-ai-cli", "baseline": inputs / "default-v2.json",
             "xot": inputs / "openingslarge.txt"}
    producer = league.source_identity((*trial.SOURCES, SOURCE_PATH))
    originals = {"baseline": league.file_identity(BASELINE), "xot": league.file_identity(league.XOT)}
    if receipt.exists():
        info = benchmark.read_canonical(receipt)
        trial.v2.unseal(info)
        require(info["producer"] == producer and info["originals"] == originals,
                "source or project inputs changed; restore the recorded checkout and inputs")
    else:
        require(not (output / "screen").exists() and not (output / "confirmation").exists(),
                "missing frozen input receipt for an existing run")
        status = subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=all", "--",
             "Cargo.toml", "Cargo.lock", ".cargo", "rust", "tools"],
            cwd=league.ROOT, text=True,
        )
        require(not status, "commit source changes before building the release CLI")
        commit = league.source_commit()
        inputs.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=inputs) as directory:
            work = Path(directory)
            subprocess.run(["cargo", "build", "--locked", "--release", "-p", "reversi-ai",
                            "--bin", "reversi-ai-cli", "--target-dir", str(work / "target")],
                           cwd=league.ROOT, check=True, stdout=sys.stderr)
            rust = subprocess.check_output(["rustc", "--version", "--verbose"], cwd=league.ROOT, text=True).strip()
            cargo = subprocess.check_output(["cargo", "--version"], cwd=league.ROOT, text=True).strip()
            shutil.copy2(BASELINE, work / paths["baseline"].name)
            shutil.copy2(league.XOT, work / paths["xot"].name)
            os.replace(work / "target/release/reversi-ai-cli", paths["cli"])
            for name in ("baseline", "xot"):
                os.replace(work / paths[name].name, paths[name])
        info = trial.v2.sealed({
            "source_commit": commit, "producer": producer, "originals": originals,
            "files": {name: league.file_identity(path) for name, path in paths.items()},
            "toolchain": {"rustc": rust, "cargo": cargo},
        })
        benchmark.atomic_write(receipt, info)
    require(info["files"] == {name: league.file_identity(path) for name, path in paths.items()}
            and info["files"]["baseline"]["sha256"] == BASELINE_SHA256
            and info["files"]["xot"]["sha256"] == originals["xot"]["sha256"]
            and os.access(paths["cli"], os.X_OK), "frozen batch inputs changed")
    return info


def candidate_profile(baseline, card):
    name, feature, first, before, after = card
    phases = range((first - 1) // 5 + 1, (first - 1) // 5 + 4)
    candidate = {**baseline, "rows": [
        {**row, feature: after} if row["phase"] in phases else dict(row) for row in baseline["rows"]
    ]}
    expected = [{"phase": phase, "feature": feature, "before": before, "after": after} for phase in phases]
    require(trial.profile_changes(baseline, candidate) == expected, f"{name}: coefficient differences changed")
    return candidate, expected


def prepare_card(output, candidate, baseline, changes, card, block, info, allocation):
    name, feature, first, before, after = card
    files = info["files"]
    hypothesis = f"0074 {feature} placements {first}-{first + 14}: {before} to {after}"
    args = argparse.Namespace(
        output=output, cli=Path(files["cli"]["path"]), cli_source_commit=info["source_commit"],
        baseline=Path(files["baseline"]["path"]), candidate=candidate,
        hypothesis=hypothesis, root_start=first, root_end=first + 14, block=block, coefficient_evidence=None,
    )
    if not (output / "manifest.json").exists():
        trial.prepare(args, xot=Path(files["xot"]["path"]))
    manifest = benchmark.read_canonical(output / "manifest.json")
    trial.validate_manifest(manifest)
    require(manifest["block"] == block and manifest["hypothesis"] == hypothesis
            and manifest["target"] == trial.target(first, first + 14) and manifest["changes"] == changes
            and manifest["allocation"] == allocation and len(manifest["games"]) == 100
            and manifest["inputs"] == {
                "baseline": baseline, "candidate": trial.v2.profile_identity(candidate),
                "xot": files["xot"], "cli": dict(files["cli"], source_commit=info["source_commit"]),
                "coefficient_evidence": None,
            }, f"{name}: manifest differs from the fixed experiment")
    trial.verify_inputs(output, manifest)
    return manifest


def verified_card(output, progress_every):
    args = argparse.Namespace(output=output, max_games=None, progress_every=progress_every)
    report_path = output / "report.json"
    # If interrupted after all games were checkpointed, run repairs the saved partial report.
    if not report_path.exists() or benchmark.read_canonical(report_path)["stage"] != "completed":
        trial.run(args)
    result = trial.verify(args)
    statistics = result["statistics"]
    require(result["stage"] == "completed" and statistics["saved_games"] == 100
            and statistics["pairs"] == 50
            and all(statistics["by_opening"][kind]["pairs"] == 25 for kind in model.KINDS)
            and all(event["game_id"] in result["game_digests"] for event in result["failures"]),
            f"incomplete or unresolved trial: {output}")
    freeze_json(output / "verified-report.json", result)
    return {"statistics": statistics, "observations": result["observations"],
            "report_digest": result["digest"], "manifest_digest": result["manifest_digest"],
            "report_sha256": benchmark.digest(report_path)}


def half_points(summary):
    return 2 * summary["wins"] + summary["draws"]


def both_openings_at_least_half(result):
    return all(half_points(result["statistics"]["by_opening"][kind]["all"]) >= 50 for kind in model.KINDS)


def select_candidates(results):
    return [entry for entry in results
            if half_points(entry["statistics"]) > 100 and both_openings_at_least_half(entry)
            and any(entry["observations"][kind]["baseline"]["selected_feature_nonzero_values"]
                    for kind in model.KINDS)]


def confirmation_decision(result):
    low, high = result["statistics"]["point_interval_95"]
    if low > 0.5 and both_openings_at_least_half(result):
        return "advance-to-adoption-comparison"
    if high < 0.5:
        return "reject"
    return "inconclusive"


def run_batch(output, progress_every):
    with benchmark.exclusive_lock(output):
        with stage("prepare", len(CARDS)) as progress:
            info = freeze_inputs(output)
            baseline = trial.v2.profile_identity(Path(info["files"]["baseline"]["path"]))
            xot = Path(info["files"]["xot"]["path"])
            allocation = trial.select_allocation(xot)
            candidates = {}
            for card in CARDS:
                name = card[0]
                path = output / "candidates" / f"{name}.json"
                profile, changes = candidate_profile(baseline["normalized"], card)
                freeze_json(path, profile)
                manifest = prepare_card(output / "screen" / name, path, baseline, changes,
                                        card, "tuning", info, allocation)
                candidates[name] = (card, path, changes, manifest["inputs"]["candidate"]["sha256"])
                progress.saved()

        results = []
        with stage("screen", len(CARDS)) as progress:
            for name, (_, _, _, digest) in candidates.items():
                print(f"0074 screen {name}", file=sys.stderr, flush=True)
                result = verified_card(output / "screen" / name, progress_every)
                results.append(dict(result, card=name, candidate_sha256=digest))
                progress.saved()

        with stage("selection", 1) as progress:
            selected = select_candidates(results)
            selection = trial.v2.sealed({
                "screen_reports": {entry["card"]: entry["report_digest"] for entry in results},
                "selected": {entry["card"]: entry["candidate_sha256"] for entry in selected},
            })
            freeze_json(output / "selection.json", selection)
            progress.done = 1

        confirmations = []
        with stage("confirmation", len(selected)) as progress:
            if selected:
                block = trial.COEFFICIENT_CONFIRMATION
                confirmation_allocation = trial.select_allocation(xot, block)
                require(all(confirmation_allocation[group] == rows for group, rows in allocation.items()),
                        "confirmation changed the reserved opening allocations")
                for entry in selected:
                    name = entry["card"]
                    card, path, changes, digest = candidates[name]
                    directory = output / "confirmation" / name
                    manifest = prepare_card(directory, path, baseline, changes, card, block, info,
                                            confirmation_allocation)
                    require(manifest["inputs"]["candidate"]["sha256"] == selection["selected"][name] == digest,
                            "confirmation candidate differs from the selected candidate")
                    print(f"0074 confirmation {name}", file=sys.stderr, flush=True)
                    result = verified_card(directory, progress_every)
                    confirmations.append(dict(result, card=name, candidate_sha256=digest,
                                              decision=confirmation_decision(result)))
                    progress.saved()

        games = 100 * (len(results) + len(confirmations))
        decision = "completed" if confirmations else "no-candidate"
        summary = trial.v2.sealed({
            "decision": decision, "games": games, "screen": results, "confirmations": confirmations,
            "selection_digest": selection["digest"], "inputs_digest": info["digest"],
        })
        freeze_json(output / "summary.json", summary)
        files = [output / name for name in ("inputs.json", "selection.json", "summary.json")]
        files.extend(Path(item["path"]) for item in info["files"].values())
        files.extend(path for _, path, _, _ in candidates.values())
        directories = [output / "screen" / name for name in candidates]
        directories.extend(output / "confirmation" / entry["card"] for entry in confirmations)
        for directory in directories:
            files.extend(directory / name for name in ("manifest.json", "report.json", "verified-report.json"))
            failures = directory / "failures.json"
            if failures.exists():
                files.append(failures)
            files.extend((directory / "games").glob("*.json"))
        checksum = output / ".SHA256SUMS.tmp"
        with checksum.open("w", encoding="utf-8") as handle:
            for path in sorted(files):
                handle.write(f"{benchmark.digest(path)}  {path.relative_to(output).as_posix()}\n")
        os.replace(checksum, output / "SHA256SUMS")
    return {"decision": decision, "games": games, "selected": selection["selected"],
            "summary": str(output / "summary.json"), "sha256sums": str(output / "SHA256SUMS")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--progress-every", type=trial.training.positive_interval, default=16)
    args = parser.parse_args()
    try:
        result = run_batch(args.output.resolve(), args.progress_every)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"strategic-parameter-tuning: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("strategic-parameter-tuning: interrupted", file=sys.stderr)
        return 130
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
