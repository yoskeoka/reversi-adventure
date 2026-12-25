"""Exercise the staged CLI with legal fixtures and no real searches."""
import contextlib
import io
import shutil
import sys
import tempfile
import time
import unittest
from functools import lru_cache
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import table32
import table32_inputs as inputs
import table32_players as players
import table32_scale as scale
import table32_store as st
import table32_verify as verifier
import training
import train_table32 as background
from test_table32_cycle import Providers


SPLITS = tuple(inputs.SPLIT_COUNTS)


class FixtureSearch(Providers):
    """Add production-shaped pins and argv to the synthetic legal decisions."""

    def __init__(self):
        super().__init__()
        self.interrupt_on_call = None

    def providers(self, driver):
        driver.close_players = lambda: None

        def choose(kind, identifier, board, side, config):
            if self.interrupt_on_call == len(self.calls):
                self.interrupt_on_call = None
                raise RuntimeError("fixture interruption")
            config = {**config, **{key: driver.m["settings"][key] for key in ("time_limit_ms", "node_limit")}}
            row = self.choose(kind, identifier, board, side, config)
            partial = kind == "candidate" and driver.m.get("coverage") == "partial"
            artifact = (st.pin(driver.root / "candidate-artifact.json")
                        if kind == "candidate" else driver.m["baseline"])
            pins = {"executable": driver.m["candidate_executable"], "artifact": artifact}
            if partial:
                pins["fallback"] = driver.m["baseline"]
            row["raw"].update(pins_before=pins, pins_after=pins)
            if not row.get("forced_pass"):
                row["raw"]["argv"] = players.player_argv(
                    pins["executable"]["path"], artifact["path"], config,
                    "trained-table32-partial" if partial else "trained",
                    pins["fallback"]["path"] if partial else None)
            return row

        return choose, self.solve


def shard(split, seed, prefix=58):
    return {"prefix_lengths": [prefix], "split": split, "seed_start": seed, "seed_end": seed + 1}


def round_settings(minimum, shards):
    return {"minimum_rows": dict.fromkeys(SPLITS, minimum),
            "minimum_games": dict.fromkeys(SPLITS, minimum), "shards": shards}


class ScaleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "scale"
        self.candidate = self.base / "candidate"
        self.candidate.write_text("#!/bin/sh\n"
                                  "test \"$1\" = --help || exit 2\n"
                                  "echo 'trained-table32-partial --fallback-artifact'\n")
        self.candidate.chmod(0o755)
        self.config = {
            "candidate_executable": str(self.candidate), "candidate_source_commit": "e" * 40,
            "phase_start": 58, "phase_end": 58, "seed": 18, "max_steps": 1, "max_proposals": 1,
            "budgets": {"games": 20, "wall_seconds": 60, "producer_rss_kib": 262144,
                        "child_rss_kib": 1572864},
            "no_growth_shards": 2,
            "rounds": [round_settings(1, [shard(split, i) for i, split in enumerate(SPLITS, 100)])],
        }

    def prepare(self):
        with mock.patch.object(table32, "clean_commit", return_value="a" * 40):
            return scale.prepare(self.root, self.config)

    def verify(self):
        with mock.patch("subprocess.run", side_effect=AssertionError("offline subprocess.run")), \
             mock.patch("subprocess.Popen", side_effect=AssertionError("offline subprocess.Popen")), \
             contextlib.redirect_stderr(io.StringIO()):
            return scale.verify(self.root)

    def run_scale(self, provider):
        def supervise(root, manifest, worker, **kwargs):
            attempt = root / "fixture-attempt"
            attempt.mkdir(exist_ok=True)
            worker(attempt)

        with mock.patch("table32_process.supervise", side_effect=supervise), \
             mock.patch.object(table32, "production_providers", side_effect=provider.providers), \
             mock.patch.object(table32, "clean_commit", return_value="a" * 40), \
             contextlib.redirect_stderr(io.StringIO()):
            return scale.run(self.root)

    def match_results(self, root):
        matches = []
        for path in sorted(root.rglob("screening-report.json")):
            if "comparison" not in st.read(path.with_name("manifest.json")):
                continue
            screen = st.read(path)
            report = st.read(path.with_name("report.json"))
            self.assertEqual((screen["games"], screen["points"]), (20, 10))
            self.assertEqual((report["games"], report["points"]), (200, 100))
            self.assertEqual(report["candidate_digest"], screen["candidate_digest"])
            self.assertEqual(report["matches"][:20], screen["matches"])
            units = path.parent / "units"
            opening_plan, = [st.read(entry)["value"] for entry in sorted(units.glob("*.json"))
                             if st.read(entry)["unit"] == "opening-plan"]
            matches.append((set(opening["canonical_key"] for opening in opening_plan),
                            st.read(path.with_name("candidate-artifact.json"))["weights"], report["matches"]))
        return matches

    def test_background_cli_grows_beyond_initial_plan_and_verifies_two_candidates(self):
        self.config.update(phase_start=10, phase_end=59)
        self.config["rounds"] = [round_settings(1, [
            shard(split, seed, 10) for split, seed in zip(SPLITS, (100, 104, 108))
        ])]
        config = self.base / "background.json"
        st.atomic(config, self.config)
        provider = FixtureSearch()

        def supervise(root, manifest, worker, **kwargs):
            self.assertEqual(kwargs["attempt_wall_seconds"], 0)
            attempt = root / "fixture-attempt"
            attempt.mkdir(exist_ok=True)
            worker(attempt)

        played = []

        def paired(driver, pins, partial):
            self.assertTrue(partial)
            def choose(kind, identifier, board, side, settings):
                played.append(identifier)
                settings = {**settings, "time_limit_ms": None, "node_limit": None}
                row = provider.choose(kind, identifier, board, side, settings)
                pin = pins[kind]
                row["raw"].update(pins_before=pin, pins_after=pin)
                if not row.get("forced_pass"):
                    row["raw"]["argv"] = players.player_argv(
                        pin["executable"]["path"], pin["artifact"]["path"], settings,
                        "trained-table32-partial", pin["fallback"]["path"])
                return row
            return choose

        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch("table32_process.supervise", side_effect=supervise), \
             mock.patch.object(table32, "production_providers", side_effect=provider.providers), \
             mock.patch.object(players, "paired_candidate_provider", side_effect=paired), \
             mock.patch.object(table32, "clean_commit", return_value="a" * 40), \
             mock.patch.object(background.os, "getpriority", return_value=10), \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            base_argv = ["--run-root", str(self.root)]
            self.assertEqual(background.main([*base_argv, "--config", str(config), "--target-mse", "0",
                                              "--additional-games", "1", "--match-pairs", "1"]), 0, stderr.getvalue()[-2500:])
            self.assertEqual(background.main(base_argv), 0)
            self.assertEqual(background.main([*base_argv, "--target-mse", "1"]), 2)

        manifest = scale.load(self.root)
        self.assertIsNone(manifest["limits"]["wall_seconds"])
        result = self.verify()
        self.assertEqual(result["outcome"], "game-budget")
        self.assertEqual(len(result["rounds"]), 2)
        first, second = result["rounds"]
        self.assertEqual(first["match"]["outcome"], "no-previous-candidate")
        self.assertEqual(second["match"]["games"], 2)
        self.assertTrue(first["offline_receipt"]["path"].endswith("offline-verification.receipt.json"))
        self.assertTrue(played)
        self.assertIn("train_rows_seen=", stdout.getvalue())
        self.assertIn("win_rate_gap_pp=", stdout.getvalue())
        allocations = [st.read(path)["value"] for path in sorted((self.root / "units").glob("*.json"))
                       if "-allocation" in st.read(path)["unit"]]
        self.assertEqual([(entry["seed_start"], entry["seed_end"]) for entry in allocations], [(109, 110)])

    def test_resume_reuses_shards_and_replays_same_matches(self):
        self.config["phase_end"] = 59
        opening_plan = table32.opening_plan

        @lru_cache(maxsize=4)
        def openings(seed, forbidden, reserved, **options):
            return opening_plan(seed, forbidden, reserved=reserved, **options)

        def cached_openings(seed, forbidden, *, reserved=(), **options):
            return openings(seed, frozenset(forbidden), frozenset(reserved), **options)

        patch = mock.patch.object(table32, "opening_plan", side_effect=cached_openings)
        patch.start()
        self.addCleanup(patch.stop)
        self.config["rounds"].append(round_settings(2, [
            shard("train", 103, 57), shard("train", 103), shard("validation", 104), shard("test", 105)]))
        self.prepare()
        provider = FixtureSearch()
        provider.interrupt_on_call = 4
        with self.assertRaisesRegex(RuntimeError, "fixture interruption"):
            self.run_scale(provider)
        completed_teacher_calls = list(provider.calls)
        self.assertTrue(completed_teacher_calls)
        self.assertEqual(self.verify()["outcome"], "saved-prefix-verified")
        result = self.run_scale(provider)
        self.assertEqual(self.verify(), result)
        teacher_calls = [identifier for kind, identifier in provider.calls if kind == "teacher"]
        self.assertEqual(len(teacher_calls), len(set(teacher_calls)))
        self.assertEqual(provider.calls[:len(completed_teacher_calls)], completed_teacher_calls)
        resumed = self.match_results(self.root)
        self.assertEqual(len(resumed), 2)
        self.assertEqual(result["outcome"], "rounds-exhausted")
        self.assertEqual(result["best_round"], 1)
        self.assertGreater(result["rounds"][1]["coverage"]["scale_coverage"]["58"]["train"]["net_unique_rows"], 0)
        first_round = result["rounds"][0]
        group, = first_round["coverage"]["phase_groups"]
        self.assertEqual(group["phases"], [58, 59])
        for split in SPLITS:
            members = group["splits"][split]
            self.assertGreaterEqual(members["rows"], 2)
            self.assertEqual((members["games"], members["starts"]), (1, 1))
            self.assertEqual([row["phase"] for row in members["inputs"]], [58, 59])
            self.assertEqual(members["input_digest"], st.digest(members["inputs"]))
        training_report = first_round["training_report"]
        child_report = st.read(Path(training_report["path"]))
        self.assertEqual(training_report["digest"], st.digest(child_report))
        self.assertEqual(child_report["phases"][0]["phases"], [58, 59])
        self.assertEqual(resumed[0][1]["58"], resumed[0][1]["59"])
        self.assertEqual(set(resumed[0][1]), {"58", "59"})
        self.assertFalse(resumed[0][0] & resumed[1][0])
        self.assertNotEqual(resumed[0][1], resumed[1][1])

        self.root = self.base / "uninterrupted"
        self.prepare()
        self.run_scale(FixtureSearch())
        self.assertEqual(self.match_results(self.root), resumed)

        trial = Path(training_report["path"]).parent
        candidate_path = trial / "candidate-artifact.json"
        candidate = st.read(candidate_path)
        weights = candidate["weights"]
        weights["59"]["0"] = 2 if weights["59"].get("0") == 1 else 1
        st.atomic(candidate_path, table32.model.make_partial_artifact(weights, candidate["provenance"]))
        with self.assertRaisesRegex(training.TrainingError, "candidate artifact changed"):
            verifier.verify(trial, progress=lambda *_: None)

    def test_game_budget_stops_before_training_and_verify_rejects_drift(self):
        self.config["budgets"]["games"] = 1
        self.prepare()
        provider = FixtureSearch()
        result = self.run_scale(provider)
        self.assertEqual(self.verify(), result)
        self.assertEqual((result["outcome"], result["games_generated"]), ("game-budget", 1))
        self.assertEqual({kind for kind, _ in provider.calls}, {"teacher"})
        self.assertFalse(list(self.root.rglob("candidate-artifact.json")))

        manifest_path = self.root / "manifest.json"
        manifest = st.read(manifest_path)
        edited = {**manifest, "settings": {**manifest["settings"], "no_growth_shards": 3}}
        st.atomic(manifest_path, edited)
        with self.assertRaisesRegex(training.TrainingError, "scale manifest"):
            self.verify()
        st.atomic(manifest_path, manifest)

        original = self.candidate.read_bytes()
        self.candidate.write_bytes(original + b"# changed\n")
        with self.assertRaisesRegex(training.TrainingError, "digest changed"):
            self.verify()
        self.candidate.write_bytes(original)

        saved_games = [path for path in self.root.rglob("units/*.json")
                       if st.read(path)["phase"] == "generation" and "decisions" in st.read(path)["value"]]
        self.assertTrue(saved_games)
        saved = st.read(saved_games[0])
        saved["value"]["final_score_black"] += 2
        st.atomic(saved_games[0], saved)
        with self.assertRaisesRegex(training.TrainingError, "receipt chain differs"):
            self.verify()

    def test_prepare_pins_fixed_groups_and_rejects_resealed_membership(self):
        self.config.update(phase_start=10, phase_end=59)
        manifest = self.prepare()
        groups = [list(range(start, start + 5)) for start in range(10, 60, 5)]
        self.assertEqual(manifest["phase_grouping"], "five-ply-v1")
        self.assertEqual(manifest["phase_groups"], groups)
        manifest_path = self.root / "manifest.json"
        st.atomic(manifest_path, st.seal({**manifest, "phase_groups": groups[:-1] + [[55, 56, 57, 58]]}))
        with self.assertRaisesRegex(training.TrainingError, "scale phase grouping differs"):
            self.verify()

    def test_middle_late_run_exports_all_fifty_phases_and_excludes_terminals(self):
        self.config.update(phase_start=10, phase_end=59)
        self.config["rounds"] = [round_settings(1, [
            {**shard("train", 100, 10), "seed_end": 102},
            shard("validation", 102, 10),
            shard("test", 103, 10),
        ])]
        manifest = self.prepare()
        self.assertEqual(manifest["fixed"], [None])
        with mock.patch.object(scale, "match_round", side_effect=RuntimeError("fixture pause before matches")):
            with self.assertRaisesRegex(RuntimeError, "fixture pause before matches"):
                self.run_scale(FixtureSearch())
        verified = self.verify()
        self.assertEqual(verified["outcome"], "saved-prefix-verified")
        self.assertEqual(verified["games_generated"], 4)

        candidate_path, = self.root.glob("round-*/trial-*/candidate-artifact.json")
        report = st.read(candidate_path.with_name("report.json"))
        groups = [list(range(start, start + 5)) for start in range(10, 60, 5)]
        self.assertEqual([group["phases"] for group in report["phases"]], groups)
        artifact = st.read(candidate_path)
        table32.model.validate_partial_artifact(artifact)
        weights = artifact["weights"]
        self.assertEqual(set(weights), {str(phase) for phase in range(10, 60)})
        for group in groups:
            for phase in group[1:]:
                self.assertEqual(weights[str(phase)], weights[str(group[0])])

        games = {}
        for path in self.root.glob("round-*/shard-*/units/*.json"):
            saved = st.read(path)
            if saved["phase"] == "generation" and "decisions" in saved["value"]:
                game = saved["value"]
                games[game["spec"]["seed"]] = (game, st.read(path.parents[1] / "manifest.json")["settings"])
        full, full_settings = games[100]
        early, early_settings = games[101]
        self.assertEqual(full["terminal_board"].count("."), 0)
        self.assertGreater(early["terminal_board"].count("."), 0)
        for game, settings in ((full, full_settings), (early, early_settings)):
            self.assertEqual(game["score_contract"], "winner-empty-v1")
            rows = inputs.replay_game(game, limits=settings)
            self.assertEqual(rows[0]["phase"], 10)
            self.assertEqual(rows[-1]["phase"], 59 - game["terminal_board"].count("."))
            for row in rows:
                self.assertNotEqual(row["board"], game["terminal_board"])
                self.assertEqual(row["target"], training.terminal_score(game["terminal_board"], row["side"]))
            passes = [index for index, decision in enumerate(game["decisions"]) if decision["move"] == "pass"]
            if game is early:
                self.assertTrue(passes)
            for index in passes:
                self.assertEqual(rows[index]["phase"], rows[index + 1]["phase"])

    def test_legacy_manifest_prepares_a_legacy_trial(self):
        self.config["rounds"][0]["shards"] = []
        manifest = self.prepare()
        manifest.pop("phase_grouping")
        manifest.pop("phase_groups")
        st.atomic(self.root / "manifest.json", st.seal(manifest))
        result = self.run_scale(FixtureSearch())
        self.assertEqual(self.verify(), result)
        self.assertEqual(result["outcome"], "shards-exhausted")
        trial_path, = self.root.glob("round-*/trial-*/manifest.json")
        trial = st.read(trial_path)
        self.assertNotIn("phase_grouping", trial["settings"])
        self.assertNotIn("phase_groups", trial)

    def test_shard_checkout_requires_a_listed_shard(self):
        saved_shard = str(self.base / "saved-shard")
        self.config["reuse_shard_checkouts"] = {saved_shard: str(scale.CHECKOUT)}
        with self.assertRaisesRegex(training.TrainingError, "roots listed in reuse_shards"):
            scale.configured(self.config)
        self.config["reuse_shards"] = [saved_shard]
        self.assertEqual(scale.configured(self.config)["reuse_shard_checkouts"], self.config["reuse_shard_checkouts"])

    def test_early_label_shortage_stays_frozen_while_scoring_continues(self):
        from test_table32_labels import LabelTests

        labels = LabelTests()
        labels.setUp()
        self.addCleanup(labels.doCleanups)
        labels.prepare()
        labels.cli("run", "--phase-end", "0")
        self.config.update(phase_start=0, phase_end=10,
                           fixed_opening_corpus=str(labels.corpus_root),
                           fixed_opening_labels=str(labels.label_root))
        self.config["rounds"][0]["shards"] = [shard("train", 100, 10)]
        self.prepare()
        provider = FixtureSearch()
        result = self.run_scale(provider)
        self.assertEqual(result["outcome"], "fixed-labels-unavailable")
        self.assertEqual(result["detail"]["0"]["status"], "ready")
        self.assertEqual(result["detail"]["1"]["status"], "missing-verified-labels")
        self.assertEqual(result["games_generated"], 0)
        self.assertEqual(provider.calls, [])

        labels.cli("run", "--resume", "--phase-start", "1", "--phase-end", "1")
        self.assertEqual(self.verify(), result)

    def test_new_configuration_can_reuse_a_verified_shard(self):
        self.config["budgets"]["games"] = 1
        manifest = self.prepare()
        self.assertEqual(manifest["phase_groups"], [[58]])
        old_result = self.run_scale(FixtureSearch())
        old_root = self.root
        saved_shard, = old_root.glob("round-*/shard-*")
        self.root = self.base / "another-scale"
        self.config["reuse_shards"] = [str(saved_shard)]
        self.config["rounds"][0]["shards"] = []
        self.prepare()
        provider = FixtureSearch()
        result = self.run_scale(provider)
        self.assertEqual(self.verify(), result)
        self.assertEqual((result["outcome"], result["games_generated"]), ("shards-exhausted", 0))
        self.assertEqual(provider.calls, [])
        self.assertEqual(result["detail"]["coverage"]["scale_coverage"]["58"]["train"]["unique_rows"], 1)
        self.assertEqual(st.read(old_root / "report.json"), old_result)

    def test_reuse_verifies_all_pinned_historical_source_files(self):
        archived = self.base / "old-checkout"
        for relative in table32.source_hashes():
            dest = archived / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(scale.CHECKOUT / relative, dest)
        archived_scale = archived / "tools/reversi-ai-training/table32_scale.py"
        with archived_scale.open("a") as file:
            file.write("\n# Historical source fixture\n")

        self.config["budgets"]["games"] = 1
        source_hashes = table32.source_hashes
        with mock.patch.object(table32, "source_hashes", side_effect=lambda root=None: source_hashes(root or archived)):
            self.prepare()
            self.run_scale(FixtureSearch())
        saved_shard, = self.root.glob("round-*/shard-*")
        self.root = self.base / "historical-reuse"
        self.config["reuse_shards"] = [str(saved_shard)]
        self.config["rounds"][0]["shards"] = []
        with self.assertRaisesRegex(training.TrainingError, "producer/feature/seed identity changed"):
            self.prepare()
        self.config["reuse_shard_checkouts"] = {str(saved_shard): str(archived)}
        manifest = self.prepare()
        self.assertEqual(manifest["reused"][0]["source_checkout"], str(archived))
        result = self.run_scale(FixtureSearch())
        self.assertEqual(self.verify(), result)
        self.assertEqual(result["detail"]["coverage"]["scale_coverage"]["58"]["train"]["unique_rows"], 1)
        with archived_scale.open("a") as file:
            file.write("# Source drift\n")
        with self.assertRaisesRegex(training.TrainingError, "producer/feature/seed identity changed"):
            self.verify()

    def test_no_growth_stops_before_unneeded_shards(self):
        train_shards = [shard("train", seed) for seed in range(104, 107)]
        provider = Providers()
        limits = {"time_limit_ms": None, "node_limit": None, "teacher_exact_solver_empty_squares": 20}
        exposure = set()
        for entry in train_shards[:2]:
            spec, = inputs.shard_plan(entry)
            game = inputs.generate_game(
                spec, lambda *args: provider.choose("teacher", *args), limits=limits)
            exposure.update(row["canonical_key"] for row in inputs.replay_game(game, limits=limits))
        path = self.base / "exposure-keys.jsonl"
        st.atomic_bytes(path, b"".join(st.blob(key) for key in sorted(exposure)))
        self.config["exclude_exposure_keys"] = [str(path)]
        self.config["rounds"][0]["shards"] = train_shards
        self.prepare()
        result = self.run_scale(FixtureSearch())
        self.assertEqual(self.verify(), result)
        self.assertEqual((result["outcome"], result["games_generated"]), ("no-unique-growth", 2))
        coverage = result["detail"]["coverage"]["scale_coverage"]["58"]["train"]
        self.assertEqual(coverage["unique_rows"], 0)
        self.assertGreaterEqual(coverage["exposure_rows"], 2)

    def test_cli_time_budget_records_an_offline_verifiable_stop(self):
        self.config["budgets"]["wall_seconds"] = 1
        config_path = self.base / "config.json"
        st.atomic(config_path, self.config)
        arguments = ["--run-root", str(self.root)]
        with mock.patch.object(table32, "clean_commit", return_value="a" * 40), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(scale.main(["prepare", *arguments, "--config", str(config_path)]), 0)

        def delayed_providers(_driver):
            def choose(*_args):
                time.sleep(3)
                self.fail("supervisor did not stop the worker before timeout")
            return choose, self.fail

        with mock.patch.object(table32, "production_providers", side_effect=delayed_providers), \
             contextlib.redirect_stdout(io.StringIO()) as output, \
             contextlib.redirect_stderr(io.StringIO()) as progress:
            self.assertEqual(scale.main(["run", *arguments, "--progress-every", "3"]), 0)
            self.assertIn("outcome=resource-budget", output.getvalue())
            self.assertIn("status=stopped", progress.getvalue())

        result = self.verify()
        self.assertEqual((result["outcome"], result["reason"]),
                         ("resource-budget", "cumulative wall budget exceeded"))
        self.assertEqual(result["verified_prefix"]["outcome"], "saved-prefix-verified")
        self.assertFalse(list(self.root.rglob("candidate-artifact.json")))
