"""Frozen scale/seed controls at the operator entry point; no engine starts."""
import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import table32
import table32_store as st
import table32_players as players
import table32_inputs as inputs
import table32_import
import production_cycle


class Table32CliTests(unittest.TestCase):
    def test_prepare_phase_grouping_is_opt_in_and_frozen(self):
        phases = ["--phase-start", "13", "--phase-end", "16", "--generation-prefix", "13"]
        help_result = mock.Mock(returncode=0, stdout="trained-table32-partial --fallback-artifact")
        with tempfile.TemporaryDirectory() as temporary, \
             mock.patch.object(table32.subprocess, "run", return_value=help_result):
            folder = Path(temporary)
            legacy, _ = self.prepare_fixture(folder, phases)
            self.assertNotIn("phase_grouping", legacy["settings"])
            self.assertNotIn("phase_groups", legacy)
            grouped_folder = folder / "grouped"
            grouped_folder.mkdir()
            grouped, _ = self.prepare_fixture(grouped_folder, phases + ["--phase-grouping", "five-ply-v1"])
            self.assertEqual(grouped["settings"]["phase_grouping"], "five-ply-v1")
            self.assertEqual(grouped["phase_groups"], [[13, 14], [15, 16]])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            table32.main(["prepare", "--phase-grouping", "unknown"])
        self.assertEqual(error.exception.code, 2)

    def test_opening_coverage_prepare_freezes_policy_without_sampling(self):
        help_result = mock.Mock(returncode=0,
                                stdout="trained-table32-partial --fallback-artifact")
        with tempfile.TemporaryDirectory() as temporary, \
             mock.patch.object(table32.subprocess, "run", return_value=help_result), \
             mock.patch.object(inputs, "coverage_plan", side_effect=AssertionError("prepare sampled")):
            folder = Path(temporary)
            manifest, _ = self.prepare_fixture(folder, ["--phase-start", "0", "--phase-end", "9",
                "--generation-prefix", "0", "--training-only", "--opening-coverage",
                "--duplicate-limit", "7", "--coverage-attempt-limit", "200"])
            self.assertEqual(manifest["generation_plan"], [])
            self.assertEqual(manifest["settings"]["target_phases"], list(range(10)))
            self.assertEqual(manifest["settings"]["opening_coverage"],
                {"version": "opening-coverage-v1", "duplicate_limit": 7, "attempt_limit": 200})
            self.assertEqual(manifest["limits"]["games"], 200)
            self.assertEqual(st.read(folder / "run/prepare.receipt.json"), st.seal({
                "manifest_digest": st.digest(manifest), "snapshot_digest": manifest["snapshot_digest"]}))

    def test_opening_coverage_run_reports_attempt_limit_as_a_limit(self):
        import table32_process
        manifest = {"producer_commit": "a" * 40,
                    "limits": {"games": 200, "early_labels": 12},
                    "settings": {"target_phases": [0, 1], "training_only": True,
                        "opening_coverage": {"attempt_limit": 200},
                        "max_steps": 1, "max_proposals": 1}}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            st.atomic(root / "status.json", {"outcome": "fixture"})
            args = types.SimpleNamespace(run_root=root, extend_to_200=False,
                progress_every=1, resume_from=None, attempt_wall_seconds=None)
            output = io.StringIO()
            with mock.patch.object(table32, "load", return_value=(manifest, {})), \
                 mock.patch.object(table32, "clean_commit", return_value="a" * 40), \
                 mock.patch.object(table32_process, "supervise"), contextlib.redirect_stderr(output):
                table32.run(args)
            self.assertIn("table32 phase=input-verification unit=planned-opening-attempt-limit "
                          "completed=0 total=200 elapsed_seconds=0.000 status=planned elapsed=0s",
                          output.getvalue())
            self.assertNotIn("unit=planned-games ", output.getvalue())

    def test_historical_match_exposure_includes_decisions_and_terminal_both_sides(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            self.assertEqual(table32.verified_match_exposure_keys(root),set())
            (root/"matches").mkdir()
            board,side=inputs.advance(inputs.rf.INITIAL,"B","d3")
            game={"start_board":inputs.rf.INITIAL,"start_side":"B",
                  "decisions":[{"board":board,"side":side}],"terminal_board":"B"*64}
            for name in ("games.jsonl","oracle-games.jsonl"):
                (root/"matches"/name).write_bytes(st.blob(game))
            self.assertEqual(table32.verified_match_exposure_keys(root),{
                inputs.position_key(inputs.rf.INITIAL,"B"),inputs.position_key(board,side),
                inputs.position_key("B"*64,"B"),inputs.position_key("B"*64,"W")})

    def test_interrupted_archive_publication_keeps_completed_output_and_can_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/"exposure-keys-20.jsonl"
            data=b'"completed-key"\n'
            with mock.patch.object(st.os,"replace",side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    st.atomic_bytes(path,data,once=True)
            self.assertFalse(path.exists())
            st.atomic_bytes(path,data,once=True)
            self.assertEqual(path.read_bytes(),data)
            with self.assertRaisesRegex(Exception,"immutable output differs"):
                st.atomic_bytes(path,b'"changed"\n',once=True)
            self.assertEqual(path.read_bytes(),data)

    def prepare_fixture(self,folder,extra):
        executable=folder/"fixture-cli"
        oracle_binary=folder/"fixture-oracle"
        receipt=folder/"fixture-runtime.json"
        executable.write_text("never executed")
        executable.chmod(0o755)
        oracle_binary.write_text("fixture Oracle")
        runtime={"binary":{"path":str(oracle_binary.resolve()),
                            "sha256":table32.training.sha256_file(oracle_binary)},
                 "working_directory":str(folder.resolve()),"resources":[]}
        source_manifest=folder/"source.json"
        source_value={"oracle_version":players.oracle.ORACLE_VERSION,
                      "oracle_source_sha256":players.oracle.SOURCE_SHA256,
                      "oracle_profile_id":production_cycle.ORACLE_PROFILE.name,
                      "oracle_profile":players.oracle.profile_metadata(production_cycle.ORACLE_PROFILE),
                      "oracle_exact_solver_empty_squares":players.oracle.profile_exact_threshold(
                          production_cycle.ORACLE_PROFILE),
                      "oracle_binary":{"path":str(oracle_binary.resolve()),
                                       "sha256":table32.training.sha256_file(oracle_binary)}}
        source_manifest.write_text(json.dumps(source_value,sort_keys=True)+"\n")
        receipt_value={"version":players.oracle.RUNTIME_RECEIPT_VERSION,"status":"complete",
                       "oracle_version":players.oracle.ORACLE_VERSION,
                       "source_archive":{"path":str(folder/"source.tar.gz"),
                                          "sha256":players.oracle.SOURCE_SHA256},
                       "runtime":runtime}
        receipt.write_text(json.dumps(receipt_value,sort_keys=True)+"\n")
        argv=["prepare","--run-root",str(folder/"run"),"--source-manifest",str(folder/"source.json"),
              "--source-comparison-root",str(folder/"source52"),"--source-evaluation-root",str(folder/"source53"),
              "--candidate-executable",str(executable),"--candidate-source-commit","b"*40,
              "--oracle-runtime-receipt",str(receipt),*extra]
        identity={"policy":"source-archive-verified-v1",
                  "historical_binary":source_value["oracle_binary"],
                  "oracle_version":players.oracle.ORACLE_VERSION,
                  "source_archive_sha256":players.oracle.SOURCE_SHA256,
                  "historical_profile_id":production_cycle.ORACLE_PROFILE.name,
                  "runtime":runtime}
        originals={"fixture":True,"oracle_source_identity":identity,
                   "source_manifest":st.pin(source_manifest)}
        with mock.patch.object(table32,"clean_commit",return_value="a"*40), \
             mock.patch.object(table32,"historical",return_value=(originals,{"fixture":True})) as history, \
             mock.patch.object(players.oracle,"runtime_identity",return_value=runtime), \
             mock.patch.object(players.oracle,"verify_runtime_receipt",return_value=receipt_value), \
             mock.patch.object(table32.subprocess,"Popen",side_effect=AssertionError("unexpected engine")), \
             contextlib.redirect_stdout(io.StringIO()):
            table32.main(argv)
        return st.read(folder/"run/manifest.json"),history

    def test_scaled_prepare_freezes_independent_seed_and_every_budget(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            manifest,history=self.prepare_fixture(folder,["--seed","2026110202",
                "--train-per-prefix","24","--validation-per-prefix","4","--test-per-prefix","4",
                "--early-positions","512","--early-candidates-per-phase","64",
                "--max-steps","2000","--max-proposals","3000","--max-wall-seconds","400000"])
            self.assertEqual(manifest["seed"],2026110202)
            self.assertEqual(manifest["candidate_source_commit"],"b"*40)
            self.assertEqual(manifest["candidate_executable"],st.pin(folder/"fixture-cli"))
            self.assertNotEqual(manifest["candidate_source_commit"],manifest["producer_commit"])
            self.assertEqual(history.call_args.kwargs["seed"],2026110202)
            self.assertEqual(manifest["limits"]["games"],256)
            self.assertEqual(manifest["limits"]["early_labels"],512)
            self.assertEqual(manifest["limits"]["training_steps_per_phase"],2000)
            self.assertEqual(manifest["limits"]["export_proposals_per_phase"],3000)
            self.assertEqual(manifest["limits"]["wall_seconds"],400000)
            self.assertEqual({spec["seed"] for spec in manifest["generation_plan"]},{2026110202})
            with mock.patch.object(players.oracle,"verify_runtime_receipt",
                                   return_value=json.loads((folder/"fixture-runtime.json").read_text())), \
                 mock.patch.object(players.oracle,"runtime_identity",return_value=manifest["oracle_runtime"]):
                self.assertEqual(table32.load(folder/"run",verify_originals=False)[0],manifest)
            with self.assertRaisesRegex(Exception,"run root exists"):
                self.prepare_fixture(folder,["--seed","2026110203"])
            self.assertEqual(st.read(folder/"run/manifest.json"),manifest)

    def test_invalid_limits_and_seed_fail_before_historical_verification(self):
        for extra in (["--seed","-1"],["--train-per-prefix","0"],
                      ["--decision-timeout-seconds","311"]):
            with self.subTest(extra=extra),tempfile.TemporaryDirectory() as temporary:
                folder=Path(temporary)
                with mock.patch.object(table32,"historical",side_effect=AssertionError("must not verify")):
                    with self.assertRaises(Exception) as failure:
                        self.prepare_fixture(folder,extra)
                    self.assertNotIsInstance(failure.exception,AssertionError)
                self.assertFalse((folder/"run").exists())

    def test_candidate_source_commit_is_required_and_must_be_a_full_commit_id(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            table32.main(["prepare", "--run-root", "/tmp/run", "--source-manifest", "/tmp/source",
                          "--source-comparison-root", "/tmp/comparison", "--source-evaluation-root", "/tmp/evaluation",
                          "--candidate-executable", "/tmp/cli", "--oracle-runtime-receipt", "/tmp/receipt"])
        for commit in ("", "a"*39, "g"*40, "A"*40):
            with self.subTest(commit=commit), tempfile.TemporaryDirectory() as temporary:
                folder=Path(temporary)
                with self.assertRaisesRegex(Exception,"candidate source commit"):
                    self.prepare_fixture(folder,["--candidate-source-commit",commit])
                self.assertFalse((folder/"run").exists())

    def test_partial_import_rejects_planned_game_id_collisions_before_creating_root(self):
        extra = ["--phase-start", "40", "--phase-end", "49",
                 "--generation-prefix", "40", "--import-games-from", "/saved",
                 "--train-per-prefix", "1", "--validation-per-prefix", "1",
                 "--test-per-prefix", "1"]
        help_result = mock.Mock(returncode=0,
                                stdout="trained-table32-partial --fallback-artifact")
        for imported_id, collides in (("p40-train-00", True), ("p12-train-00", False)):
            with self.subTest(imported_id=imported_id), tempfile.TemporaryDirectory() as temporary:
                folder = Path(temporary)
                imported = {"games": [{"spec": {"game_id": imported_id}}]}
                with mock.patch.object(table32_import, "completed_games", return_value=imported), \
                     mock.patch.object(table32.subprocess, "run", return_value=help_result):
                    if collides:
                        with self.assertRaisesRegex(Exception, "imported game IDs collide.*p40-train-00"):
                            self.prepare_fixture(folder, extra)
                        self.assertFalse((folder / "run").exists())
                    else:
                        manifest, _ = self.prepare_fixture(folder, extra)
                        self.assertEqual(manifest["imported_games"], imported)

    def test_changed_candidate_is_rejected_by_load_run_resume_and_verify(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            manifest,_=self.prepare_fixture(folder,[])
            executable=folder/"fixture-cli"
            executable.write_text("a different binary")
            self.assertNotEqual(table32.training.sha256_file(executable),
                                manifest["candidate_executable"]["sha256"])
            for argv in (["run","--run-root",str(folder/"run")],
                         ["run","--run-root",str(folder/"run"),"--resume-from","generation"],
                         ["verify","--run-root",str(folder/"run")]):
                with self.subTest(argv=argv), self.assertRaisesRegex(Exception,"input digest changed"):
                    table32.main(argv)
            with self.assertRaisesRegex(Exception,"input digest changed"):
                table32.load(folder/"run",verify_originals=False)
