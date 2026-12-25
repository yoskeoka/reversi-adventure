#!/usr/bin/env python3
"""Start or resume phase 10–59 Table32 training at low CPU priority."""
from __future__ import annotations

import argparse
import fcntl
import os
import shutil
import subprocess
import sys
from pathlib import Path

import table32
import table32_scale as scale
import table32_store as st
import training

DEFAULT_CONFIG = Path(__file__).with_name("fixtures") / "table32-middle-late-production.json"
BUILD = ["cargo", "build", "--locked", "--release", "-p", "reversi-ai", "--bin", "reversi-ai-cli"]


def check_disk(root, minimum):
    st.require(minimum is None or shutil.disk_usage(root).free >= minimum,
               "insufficient free disk capacity")


def installed_cli(root, config):
    producer = table32.clean_commit()
    receipt = root / "build-identity.json"
    if receipt.exists():
        record = st.read(receipt)
        st.require(record == st.seal(record) and record["producer_commit"] == producer,
                   "CLI build identity differs")
        st.check_pin(record["executable"])
        return record

    baseline = st.pin(scale.CHECKOUT / "models/trained/0019-20261020-02.json")
    record = {"producer_commit": producer, "baseline": baseline, "python": sys.version}
    if config["candidate_executable"] == "/absolute/path/to/frozen/reversi-ai-cli":
        def toolchain(*args):
            return subprocess.check_output(args, cwd=scale.CHECKOUT, text=True).strip()

        target = root / "cargo-target"
        executable = target / "release/reversi-ai-cli"
        with (root / "build.log").open("wb") as log:
            subprocess.run([*BUILD, "--target-dir", str(target)], cwd=scale.CHECKOUT,
                           stdout=log, stderr=subprocess.STDOUT, check=True)
            log.flush()
            os.fsync(log.fileno())
        frozen = root / "reversi-ai-cli"
        st.atomic_bytes(frozen, executable.read_bytes(), once=True)
        frozen.chmod(0o555)
        with frozen.open("rb") as stream:
            os.fsync(stream.fileno())
        record.update(build_command=[*BUILD, "--target-dir", str(target)],
                      build_log=st.pin(root / "build.log"), rustc=toolchain("rustc", "-Vv"),
                      cargo=toolchain("cargo", "-V"), source_commit=producer,
                      executable=st.pin(frozen))
    else:
        executable = scale.absolute(config["candidate_executable"])
        record.update(source_commit=table32.candidate_source_commit(config["candidate_source_commit"]),
                      executable=st.pin(executable))
    record = st.seal(record)
    st.atomic(receipt, record, once=True)
    return record


def settings_for_launch(args, saved):
    settings = st.read(args.config) if args.config is not None else (
        saved["config_template"] if saved is not None else st.read(DEFAULT_CONFIG))
    requested = {"config_template": settings}
    provided = {"target_mse": args.target_mse, "match_pairs": args.match_pairs,
                "additional_games": args.additional_games, "min_free_bytes": args.min_free_bytes,
                "reservations": args.reserved_opening_keys, "exposures": args.exclude_exposure_keys}
    defaults = {"target_mse": None, "match_pairs": 10, "additional_games": None,
                "min_free_bytes": None, "reservations": settings.get("reserved_opening_keys"),
                "exposures": settings.get("exclude_exposure_keys", [])}
    for key, value in provided.items():
        requested[key] = value if value is not None else (saved[key] if saved is not None else defaults[key])
    st.require(saved is None or saved == requested, "launch settings differ from the saved settings")
    st.require(requested["target_mse"] is not None, "--target-mse is required for a new run")
    return requested


def train(args):
    root = args.run_root.resolve()
    st.require(root != scale.CHECKOUT and scale.CHECKOUT not in root.parents,
               "choose a checkout-external run root")
    root.mkdir(parents=True, exist_ok=True)
    st.sync_directory(root.parent)
    with (root / "launch.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise training.TrainingError("another table32 invocation owns this run root") from None
        launch_path = root / "launch.json"
        if launch_path.is_file():
            saved = st.read(launch_path)
            st.require(saved == st.seal(saved), "saved launch settings are corrupt")
            saved = {key: value for key, value in saved.items() if key != "digest"}
        else:
            st.require(all(path.name == "launch.lock" or path.name.startswith("launch.json.tmp-")
                           for path in root.iterdir()), "run root is missing its saved launch settings")
            saved = None
        launch = settings_for_launch(args, saved)
        template = launch["config_template"]
        config = {**template, "budgets": {**template["budgets"], "wall_seconds": None, "games": None},
                  "reserved_opening_keys": launch["reservations"], "exclude_exposure_keys": launch["exposures"],
                  "background_training": {key: launch[key] for key in
                                          ("target_mse", "match_pairs", "additional_games", "min_free_bytes")}}
        st.require((config["phase_start"], config["phase_end"]) == (10, 59),
                   "background training requires phase 10–59")
        # Validate settings before recording a launch or starting a build.
        automatic = config["candidate_executable"] == "/absolute/path/to/frozen/reversi-ai-cli"
        if automatic:
            config["candidate_executable"], config["candidate_source_commit"] = str(root / "reversi-ai-cli"), "0" * 40
        scale.configured(config)
        if args.verify:
            st.require(saved is not None and (root / "manifest.json").is_file(), "run has not been prepared")
            return scale.verify(root)

        check_disk(root, launch["min_free_bytes"])
        current = os.getpriority(os.PRIO_PROCESS, 0)
        if current < 10:
            os.setpriority(os.PRIO_PROCESS, 0, 10)
        if saved is None:
            st.atomic(launch_path, st.seal(launch), once=True)

        manifest_path = root / "manifest.json"
        if not manifest_path.exists():
            st.require(not any((root / name).exists() for name in ("attempts", "unit-head.json", "report.json")),
                       "prepared run is missing its manifest")
            record = installed_cli(root, template)
            config["candidate_executable"] = record["executable"]["path"]
            config["candidate_source_commit"] = record["source_commit"]
            scale.prepare(root, config, build_record=root / "build-identity.json", launch_record=launch_path)
        else:
            manifest = scale.load(root)
            st.require(manifest.get("launch_record") == st.pin(launch_path)
                       and "background_training" in manifest["settings"],
                       "run manifest does not match saved launch settings")
        return scale.run(root, every=args.progress_every)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-root", required=True, type=Path)
    parser.add_argument("--target-mse", type=float)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--reserved-opening-keys")
    parser.add_argument("--exclude-exposure-keys", action="append")
    parser.add_argument("--match-pairs", type=int)
    parser.add_argument("--additional-games", type=int)
    parser.add_argument("--min-free-bytes", type=int)
    parser.add_argument("--progress-every", type=scale.inputs.rf.positive_interval, default=10)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = train(args)
    except (training.TrainingError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"table32-training error: {error}", file=sys.stderr, flush=True)
        return 2
    except KeyboardInterrupt:
        print("table32-training interrupted", file=sys.stderr, flush=True)
        return 130
    print(f"table32-training root={args.run_root.resolve()} outcome={report['outcome']} "
          f"digest={st.digest(report)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
