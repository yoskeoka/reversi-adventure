"""Small, process-free tests for combined table32 evidence."""
import contextlib
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import table32
import table32_combine as combine
import table32_inputs as inputs
import table32_model as model
import table32_players as players
import table32_store as st
import training
from test_table32_cycle import Providers


class CombineTests(unittest.TestCase):
    def source(self, root, phases, outcome="training-complete", fixed_zero=False, extra_manifest=None):
        root.mkdir()
        manifest = {"version": st.VERSION, "score_contract": training.SCORE_CONTRACT,
                    "catalog_digest": model.CATALOG_DIGEST, "input_kind": "production",
                    "seed": 4, "producer_commit": "a" * 40, "snapshot_digest": "b" * 64,
                    "baseline": {"path": "/fixture/baseline", "sha256": st.BASELINE_SHA},
                    "settings": {"target_phases": phases}, "generation_plan": [], "historical": {}}
        if extra_manifest is not None:
            manifest.update(extra_manifest)
        if fixed_zero:
            manifest["settings"]["opening_coverage"] = {"version": "opening-coverage-v1"}
        provenance = {"source_kind": "project-owned", "trainer_version": model.TRAINER,
                      "optimizer": model.OPTIMIZER, "seed": manifest["seed"],
                      "producer_commit": "a" * 40, "input_manifest_digest": st.digest(manifest)}
        artifact = model.make_partial_artifact({p: {} for p in phases}, provenance)
        st.atomic(root / "manifest.json", manifest)
        st.atomic(root / "candidate-artifact.json", artifact)
        st.atomic(root / "prepare.receipt.json", st.seal({"manifest_digest": st.digest(manifest),
                  "snapshot_digest": manifest["snapshot_digest"]}))
        st.atomic_bytes(root / "exposure.jsonl", st.blob("known-exposure"))
        report = st.seal({"manifest_digest": st.digest(manifest), "status": "complete", "outcome": outcome,
                          "candidate_digest": model.digest(artifact), "completed_prefix_digest": "c" * 64,
                          **({"phases": [{"phase": 0, "source": "fixed-zero", "trained": False,
                                          "weights": {}}]} if fixed_zero else {}),
                          "exposure_keys": {"path": "exposure.jsonl", "count": 1,
                                            "sha256": training.sha256_file(root / "exposure.jsonl")}})
        st.atomic(root / "report.json", report)
        st.atomic(root / "offline-verification.receipt.json", st.seal({"report_digest": st.digest(report),
                  "manifest_digest": st.digest(manifest), "prefix_digest": report["completed_prefix_digest"]}))
        return manifest, artifact

    def test_background_comparison_resumes_pairs_and_verifies_player_pins(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stderr(io.StringIO()):
            base = Path(temp)
            executable, fallback = base / "cli", base / "s0.json"
            executable.write_text("test executable")
            fallback.write_text("test baseline")
            pins = {"executable": st.pin(executable), "fallback": st.pin(fallback)}
            phases = list(range(10, 60))
            manifests = {"baseline": pins["fallback"], "candidate_executable": pins["executable"],
                         "candidate_source_commit": "e" * 40, "limits": st.LIMITS,
                         "settings": {"target_phases": phases, "time_limit_ms": None,
                                      "node_limit": None, "decision_timeout_seconds": None}}
            candidate_root, previous_root = base / "current", base / "previous"
            self.source(candidate_root, phases, extra_manifest={**manifests, "seed": 5})
            self.source(previous_root, phases, extra_manifest=manifests)
            artifacts = {"candidate": st.pin(candidate_root / "candidate-artifact.json"),
                         "baseline": st.pin(previous_root / "candidate-artifact.json")}
            provider = Providers()
            first_opening = table32.opening_plan(9, set(), prefix_min=10, prefix_max=55, pairs=1)[0]
            kwargs = {"seed": 9, "pairs": 2, "depth": 4, "exact_empty": 0,
                      "forbidden": {first_opening["canonical_key"]}}
            interrupt = True

            def choose(player, identifier, board, side, config):
                nonlocal interrupt
                if interrupt and identifier == "match-001-004":
                    interrupt = False
                    raise KeyboardInterrupt("fixture interruption")
                value = provider.choose(player, identifier, board, side, config)
                expected_pins = {**pins, "artifact": artifacts[player]}
                value["raw"].update(pins_before=expected_pins, pins_after=expected_pins)
                if not value.get("forced_pass"):
                    value["raw"]["argv"] = players.player_argv(
                        str(executable), artifacts[player]["path"],
                        {**config, "time_limit_ms": None, "node_limit": None},
                        "trained-table32-partial", str(fallback))
                return value

            output = io.StringIO()
            with (mock.patch.object(st, "BASELINE_SHA", pins["fallback"]["sha256"]),
                  mock.patch.object(table32, "source_hashes", return_value=table32.source_hashes()),
                  contextlib.redirect_stdout(output)):
                initial = combine.compare_background(base / "initial", previous_root, None, **kwargs)
                self.assertEqual((initial["outcome"], initial["games"]), ("no-previous-candidate", 0))
                root = base / "comparison"
                with self.assertRaises(KeyboardInterrupt):
                    combine.compare_background(root, candidate_root, previous_root, **kwargs,
                        providers=(choose, provider.solve))
                with self.assertRaises(table32.MissingUnit):
                    combine.compare_background(root, candidate_root, previous_root, **kwargs, execute=False)
                self.assertTrue(any(identifier.startswith("match-000-") for _, identifier in provider.calls))
                self.assertIn(("baseline", "match-001-000"), provider.calls)
                provider.calls.clear()
                report = combine.compare_background(root, candidate_root, previous_root, **kwargs,
                    providers=(choose, provider.solve))
                self.assertFalse(any(identifier.startswith("match-000-") for _, identifier in provider.calls))
                self.assertEqual(report["games"], 4)
                self.assertEqual([game["candidate_seat"] for game in report["matches"]], ["B", "W", "B", "W"])
                self.assertEqual(report["matches"][0]["opening_key"], report["matches"][1]["opening_key"])
                self.assertNotIn(first_opening["canonical_key"], {opening["canonical_key"] for opening in report["openings"]})
                stats = report["comparison_result"]
                self.assertEqual(stats["wins"], stats["losses"])
                self.assertEqual((stats["win_rate_gap_pp"], stats["score_rate"]), (0.0, .5))
                self.assertEqual(stats["paired_uncertainty"]["pairs"], 2)
                self.assertGreater(report["match_exposure_keys"]["count"], 4)
                self.assertIn("win_rate_gap_pp=0.000 score_rate=50.000%", output.getvalue())
                with mock.patch("subprocess.Popen", side_effect=AssertionError("offline subprocess")):
                    self.assertEqual(combine.verify(root, quiet=True), report)
                    self.assertEqual(combine.compare_background(root, candidate_root, previous_root,
                                                                **kwargs, execute=False), report)
                    error = table32.OpeningPoolExhausted("independent match opening pool exhausted")
                    with mock.patch.object(table32, "opening_plan", side_effect=error):
                        shortage = combine.compare_background(base / "shortage", candidate_root,
                                                               previous_root, **kwargs)
                        self.assertEqual(shortage["outcome"], "opening-pool-exhausted")
                        self.assertEqual(shortage["failure"]["reason"], str(error))
                        self.assertEqual(combine.verify(base / "shortage", quiet=True), shortage)
                executable.write_text("changed executable")
                with self.assertRaisesRegex(training.TrainingError, "input digest changed"):
                    combine.verify(root, quiet=True)

    def test_paired_results_measure_both_win_rates_and_correlated_scores(self):
        stats = combine.paired_results([{"points": point} for point in (1, 0, 1, .5)])
        self.assertEqual((stats["wins"], stats["draws"], stats["losses"]), (2, 1, 1))
        self.assertEqual((stats["candidate_win_rate"], stats["previous_win_rate"]), (.5, .25))
        self.assertEqual((stats["win_rate_gap_pp"], stats["score_rate_gap_pp"]), (25, 12.5))
        self.assertAlmostEqual(stats["paired_uncertainty"]["score_rate_standard_error_pp"], 12.5)
        self.assertAlmostEqual(stats["paired_uncertainty"]["win_rate_gap_standard_error_pp"], 25)

    def test_fixed_zero_provenance_survives_combination_and_rejects_tampering(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            self.source(base / "early", list(range(10)), fixed_zero=True)
            roots = [base / "early"]
            for start in range(10, 60, 10):
                root = base / f"phase{start}"
                self.source(root, list(range(start, start + 10)))
                roots.append(root)
            records, weights, _ = combine.collect(roots)
            self.assertEqual(records[0]["fixed_zero_phases"], [0])
            self.assertEqual(len(weights), 60)
            self.assertEqual(weights["0"], {})
            artifact = combine.candidate({"producer_commit": "d" * 40, "source_runs": records}, weights)
            self.assertEqual(artifact["identity"], model.IDENTITY)
            self.assertEqual(artifact["weights"]["0"], {})
            report_path = base / "early" / "report.json"
            report = st.read(report_path)
            report["phases"][0]["trained"] = True
            report = st.seal(report)
            st.atomic(report_path, report)
            st.atomic(base / "early" / "offline-verification.receipt.json", st.seal({
                "report_digest": st.digest(report), "manifest_digest": report["manifest_digest"],
                "prefix_digest": report["completed_prefix_digest"]}))
            with self.assertRaisesRegex(training.TrainingError, "fixed-zero phase provenance"):
                combine.collect(roots)
            report["phases"][0]["trained"] = False
            source_artifact = st.read(base / "early" / "candidate-artifact.json")
            altered_weights = {**source_artifact["weights"], "0": {"0": 1}}
            source_artifact = model.make_partial_artifact(altered_weights, source_artifact["provenance"])
            st.atomic(base / "early" / "candidate-artifact.json", source_artifact)
            report["candidate_digest"] = model.digest(source_artifact)
            report = st.seal(report)
            st.atomic(report_path, report)
            st.atomic(base / "early" / "offline-verification.receipt.json", st.seal({
                "report_digest": st.digest(report), "manifest_digest": report["manifest_digest"],
                "prefix_digest": report["completed_prefix_digest"]}))
            with self.assertRaisesRegex(training.TrainingError, "fixed-zero phase provenance"):
                combine.collect(roots)

    def test_saved_sources_overlap_corruption_and_full_coverage(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            self.source(base / "early", list(range(12)))
            self.source(base / "late", list(range(12, 60)), "not-improved-at-pilot-scale")
            with self.assertRaisesRegex(training.TrainingError, "trained phase >= 12"):
                combine.prepare(types.SimpleNamespace(run_root=base / "output", source_root=[base / "early"]))
            records, weights, exposure = combine.collect([base / "early", base / "late"])
            self.assertEqual(len(weights), 60)
            self.assertEqual(exposure, {"known-exposure"})
            self.assertEqual(records[1]["outcome"], "not-improved-at-pilot-scale")
            manifest = {"producer_commit": "d" * 40}
            artifact = combine.candidate(manifest, weights)
            self.assertEqual(artifact["identity"], model.IDENTITY)
            self.assertEqual(artifact["provenance"]["input_manifest_digest"], st.digest(manifest))
            with self.assertRaisesRegex(training.TrainingError, "duplicate source"):
                combine.collect([base / "early", base / "early"])
            self.source(base / "overlap", [11, 12])
            with self.assertRaisesRegex(training.TrainingError, "duplicate phase"):
                combine.collect([base / "early", base / "overlap"])
            st.atomic_bytes(base / "late" / "exposure.jsonl", st.blob("tampered"))
            with self.assertRaisesRegex(training.TrainingError, "exposure digest"):
                combine.collect([base / "late"])

    def test_match_interrupt_resume_and_offline_verification(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stderr(io.StringIO()):
            root = Path(temp)
            manifest = {"version": combine.VERSION, "producer_commit": "a" * 40, "seed": 9,
                        "coverage": "partial", "phases": [40], "input_kind": "fixture",
                        "settings": {"target_phases": [40], "time_limit_ms": None,
                                     "node_limit": None, "decision_timeout_seconds": None},
                        "limits": st.LIMITS, "exposure_digest": st.digest(["old"]), "source_runs": []}
            artifact = combine.candidate(manifest, {40: {}})
            st.atomic(root / "candidate-artifact.json", artifact)
            provider = Providers()
            calls = 0
            def interrupted(kind, identifier, board, side, config):
                nonlocal calls
                calls += 1
                if calls == 70:
                    raise RuntimeError("fixture interruption")
                return provider.choose(kind, identifier, board, side, config)
            with self.assertRaisesRegex(RuntimeError, "fixture interruption"):
                combine.evaluate(table32.Driver(root, manifest, execute=True,
                                 providers=(interrupted, provider.solve)), artifact, {"old"})
            saved = len(list((root / "units").glob("*.json")))
            self.assertGreater(saved, 3)
            driver = table32.Driver(root, manifest, execute=True, providers=(provider.choose, provider.solve))
            report = combine.evaluate(driver, artifact, {"old"})
            driver.finish()
            self.assertEqual(report["games"], 20)
            self.assertEqual(report["match_profile"]["opening_depth"], 4)
            self.assertFalse(report["full_pilot_equivalent"])
            name = "screening-report.json" if report["outcome"] == "awaiting-explicit-continue" else "report.json"
            st.atomic(root / name, report)
            with mock.patch.object(combine, "load", return_value=(manifest, artifact, {"old"})), \
                 mock.patch("subprocess.run", side_effect=AssertionError("offline subprocess")), \
                 mock.patch("subprocess.Popen", side_effect=AssertionError("offline subprocess")):
                self.assertEqual(combine.verify(root), report)

    def test_full_candidate_screen_then_explicit_extension(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stderr(io.StringIO()):
            root = Path(temp)
            manifest = {"version": combine.VERSION, "producer_commit": "a" * 40, "seed": 9,
                        "coverage": "full", "phases": list(range(60)), "input_kind": "fixture",
                        "settings": {"time_limit_ms": None, "node_limit": None,
                                     "decision_timeout_seconds": None}, "limits": st.LIMITS,
                        "exposure_digest": st.digest(["old"]), "source_runs": []}
            artifact = combine.candidate(manifest, {p: {} for p in range(60)})
            st.atomic(root / "candidate-artifact.json", artifact)
            provider = Providers()
            def game(index, opening, choose, config):
                self.assertEqual(config["opening_depth"], 12)
                return {"index": index, "decisions": [], "terminal_board": opening["board"],
                        "score_candidate": 1, "points": 1}
            with mock.patch.object(table32, "match_game", side_effect=game):
                driver = table32.Driver(root, manifest, execute=True, providers=(provider.choose, provider.solve))
                screen = combine.evaluate(driver, artifact, {"old"})
                driver.finish()
                self.assertEqual((screen["games"], screen["outcome"]), (20, "awaiting-explicit-continue"))
                st.atomic(root / "screening-report.json", screen)
                st.atomic(root / "screening-verification.receipt.json", st.seal({
                    "report_digest": st.digest(screen), "manifest_digest": st.digest(manifest),
                    "prefix_digest": screen["completed_prefix_digest"]}))
                driver = table32.Driver(root, manifest, execute=True, providers=(provider.choose, provider.solve))
                report = combine.evaluate(driver, artifact, {"old"}, extend=True)
                driver.finish()
                self.assertEqual((report["games"], report["points"], report["outcome"]),
                                 (200, 200, "promising-at-pilot-scale"))
                self.assertEqual(report["match_profile"]["fallback"], "none")
                st.atomic(root / "report.json", report)
                with mock.patch.object(combine, "load", return_value=(manifest, artifact, {"old"})), \
                     mock.patch("subprocess.Popen", side_effect=AssertionError("offline subprocess")):
                    self.assertEqual(combine.verify(root), report)
                    # A completed unit prefix must recover publication after interruption.
                    (root / "report.json").unlink()
                    (root / "exposure-keys-200.jsonl").unlink()
                    attempt = root / "fixture-attempt"
                    attempt.mkdir()
                    args = types.SimpleNamespace(run_root=root, extend_to_200=True,
                        progress_every=1, resume_from=None, attempt_wall_seconds=None)
                    with mock.patch.object(table32, "clean_commit", return_value="a" * 40), \
                         mock.patch.object(table32, "production_providers", return_value=(provider.choose, provider.solve)), \
                         mock.patch("table32_process.supervise", side_effect=lambda root, manifest, worker, **kw: worker(attempt)):
                        self.assertEqual(combine.run(args), report)
                    # A report already published before its receipt can also be recovered.
                    (root / "offline-verification.receipt.json").unlink()
                    with mock.patch.object(table32, "clean_commit", return_value="a" * 40), \
                         mock.patch.object(table32, "production_providers", return_value=(provider.choose, provider.solve)), \
                         mock.patch("table32_process.supervise", side_effect=lambda root, manifest, worker, **kw: worker(attempt)):
                        self.assertEqual(combine.run(args), report)
                    st.atomic(root / "screening-report.json", {**screen, "points": 0})
                    with self.assertRaisesRegex(training.TrainingError, "screening report differs"):
                        combine.verify(root)

    def test_0058_gate_reuses_the_screen_and_applies_both_thresholds(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stderr(io.StringIO()):
            base = Path(temp)
            provider = Providers()
            first = table32.opening_plan(9, set(), prefix_min=8, prefix_max=8, pairs=1)[0]
            opening = table32.opening_plan(9, {first["canonical_key"]},
                                           prefix_min=8, prefix_max=8, pairs=1)[0]
            self.assertNotEqual(opening["canonical_key"], first["canonical_key"])
            forbidden = {first["canonical_key"]}
            for screen_points in (9, 10):
                with self.subTest(screen_points=screen_points):
                    root = base / str(screen_points)
                    attempt = root / "attempt"
                    attempt.mkdir(parents=True)
                    manifest = {"version": combine.VERSION, "producer_commit": "a" * 40, "seed": 9,
                                "coverage": "partial", "phases": [12], "input_kind": "fixture",
                                "settings": {"target_phases": [12], "time_limit_ms": None,
                                             "node_limit": None, "decision_timeout_seconds": None},
                                "limits": st.LIMITS, "exposure_digest": st.digest(sorted(forbidden)),
                                "source_runs": [], "comparison": {"opponent": "s0", "pairs": 10,
                                    "depth": 4, "exact_empty": 0, "reserved_keys": [], "match_gate": True}}
                    artifact = combine.candidate(manifest, {12: {}})
                    st.atomic(root / "candidate-artifact.json", artifact)
                    executed, progress = [], []
                    interrupt = True

                    def game(index, selected, choose, config):
                        nonlocal interrupt
                        self.assertEqual(selected, opening)
                        self.assertEqual(config["opening_depth"], 4)
                        if choose.__name__ == "comparison_decision":
                            if index == 29 and interrupt:
                                interrupt = False
                                raise RuntimeError("match interruption")
                            executed.append(index)
                        points = int(index < screen_points or 20 <= index < 110)
                        return {"index": index, "decisions": [], "terminal_board": selected["board"],
                                "score_candidate": 1 if points else -1, "points": points}

                    with mock.patch.object(combine, "load", return_value=(manifest, artifact, forbidden)), \
                         mock.patch.object(table32, "match_game", side_effect=game), \
                         mock.patch.object(table32, "opening_plan", return_value=[opening] * 100) as plan, \
                         mock.patch.object(table32, "production_providers", return_value=(provider.choose, provider.solve)), \
                         mock.patch("subprocess.Popen", side_effect=AssertionError("offline subprocess")):
                        screen = combine.execute(root, attempt=attempt, progress_every=10,
                                                 progress=lambda *event: progress.append(event))
                        self.assertEqual((screen["points"], screen["games"]), (screen_points, 20))
                        self.assertIn(("match", "game-019", 20, 20, "saved"), progress)
                        self.assertIn(first["canonical_key"], plan.call_args.args[1])
                        self.assertEqual(plan.call_args.kwargs["pairs"], 100)
                        if screen_points < 10:
                            self.assertEqual(screen["outcome"], "not-improved-at-pilot-scale")
                            with self.assertRaisesRegex(training.TrainingError, "verified 20-game screen"):
                                combine.execute(root, attempt=attempt, progress_every=10, extend=True)
                            continue
                        self.assertEqual(screen["outcome"], "awaiting-explicit-continue")
                        with self.assertRaisesRegex(RuntimeError, "match interruption"):
                            combine.execute(root, attempt=attempt, progress_every=10, extend=True)
                        self.assertEqual(combine.verify(root)["missing_unit"], "game-029")
                        report = combine.execute(root, attempt=attempt, progress_every=10, extend=True)
                        self.assertEqual(executed, list(range(200)))
                        self.assertEqual((report["points"], report["games"]), (100, 200))
                        self.assertEqual(report["outcome"], "not-improved-at-pilot-scale")
                        self.assertEqual(report["candidate_digest"], screen["candidate_digest"])
                        exposed = (root / report["exposure_keys"]["path"]).read_bytes()
                        self.assertIn(st.blob(opening["canonical_key"]), exposed)
                        self.assertIn(st.blob(first["canonical_key"]), exposed)
                        match_exposed = (root / report["match_exposure_keys"]["path"]).read_bytes()
                        self.assertIn(st.blob(opening["canonical_key"]), match_exposed)
                        self.assertNotIn(st.blob(first["canonical_key"]), match_exposed)
                        self.assertEqual(combine.verify(root), report)
                        (root / "report.json").unlink()
                        with self.assertRaisesRegex(training.TrainingError, "published comparison report is missing"):
                            combine.verify(root)
                        (root / "offline-verification.receipt.json").unlink()
                        self.assertEqual(combine.verify(root)["missing_unit"], "report.json")
                        (root / report["exposure_keys"]["path"]).unlink()
                        self.assertEqual(combine.verify(root)["missing_unit"], "exposure-keys-200.jsonl")
                        self.assertEqual(combine.execute(root, attempt=attempt, progress_every=10, extend=True), report)
                        self.assertEqual(executed, list(range(200)))

    def test_opening_diagnostic_requires_runtime_table_phase_evidence(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stderr(io.StringIO()):
            root = Path(temp)
            manifest = {"version": combine.VERSION, "producer_commit": "a" * 40, "seed": 9,
                        "coverage": "partial", "phases": [9], "input_kind": "fixture",
                        "settings": {"target_phases": [9], "time_limit_ms": None,
                                     "node_limit": None, "decision_timeout_seconds": None},
                        "limits": st.LIMITS, "exposure_digest": st.digest([]), "source_runs": [],
                        "comparison": {"opponent": "s0", "pairs": 1, "depth": 1,
                                       "exact_empty": 0, "reserved_keys": [], "early_phase": 9}}
            artifact = combine.candidate(manifest, {9: {}})
            st.atomic(root / "candidate-artifact.json", artifact)
            provider = Providers()

            def choose(kind, identifier, board, side, config):
                result = provider.choose(kind, identifier, board, side, config)
                if kind == "candidate" and not result.get("forced_pass"):
                    self.assertTrue(config["trace_table32_phases"])
                    value = 1 << 9 if inputs.phase(board) == 8 else 0
                    result["raw"]["stderr"] += f"\ttable32_phase_mask={value:015x}"
                return result

            driver = table32.Driver(root, manifest, execute=True, providers=(choose, provider.solve))
            report = combine.evaluate(driver, artifact, set())
            driver.finish()
            self.assertEqual(report["observed_early_table_phases"], [9])
            self.assertEqual(report["match_profile"]["opening_prefix_min"], 8)
            self.assertEqual(report["outcome"], "comparison-complete")
            with mock.patch("table32_players.traced_table32_phases", return_value=set()):
                replay = table32.Driver(root, manifest, execute=False)
                with self.assertRaisesRegex(training.TrainingError, "did not evaluate its trained early phase"):
                    combine.evaluate(replay, artifact, set())


if __name__ == "__main__":
    unittest.main()
