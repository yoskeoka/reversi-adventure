import contextlib
import io
import itertools
import multiprocessing
import os
from pathlib import Path
import signal
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import table32
import table32_inputs as inputs
import table32_model as model
import table32_store as st


def fixture_manifest(proposals=2):
    return {"seed": inputs.SEED, "producer_commit": "a" * 40, "input_kind": "fixture",
            "settings": {"max_steps": 2, "max_proposals": proposals}, "limits": {}}


def fixture_rows(folder):
    folder.mkdir()
    # Exercise repeated self-reversing coordinates and count cap in every
    # phase.  These are arithmetic fixtures, never claimed as game teachers.
    for phase in range(60):
        row = {"features": [model.OFFSETS[16] + 2] * 65, "target": 1}
        (folder / f"train-{phase:02}.jsonl").write_bytes(st.blob(row))
        for split in ("validation", "test"):
            (folder / f"{split}-{phase:02}.jsonl").write_bytes(b"")


def complete(driver, folder):
    weights, diagnostics, paused = table32.learn_phases(driver, folder)
    if paused is not None:
        return None, None, paused
    artifact = model.make_artifact(weights, {
        "trainer_version": model.TRAINER, "optimizer": model.OPTIMIZER,
        "seed": driver.m["seed"], "input_manifest_digest": st.digest(driver.m),
        "producer_commit": driver.m["producer_commit"], "source_kind": "project-owned"})
    driver.computed("export", "candidate-artifact", artifact)
    driver.computed("diagnostics", "metrics", diagnostics)
    report = table32.final_report(driver.m, driver, "not-improved-at-pilot-scale", {
        "candidate_digest": model.digest(artifact), "diagnostics_digest": st.digest(diagnostics)})
    driver.finish()
    return artifact, report, diagnostics


class InterruptedFixture(Exception):
    pass


class InterruptingDriver(table32.Driver):
    def computed(self, *args, **kwargs):
        value = super().computed(*args, **kwargs)
        if self.journal.cursor == 73:
            raise InterruptedFixture("bounded fixture interruption")
        return value


class Table32CycleOptimizerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.folder = self.base / "rows"
        fixture_rows(self.folder)
        self.stderr = contextlib.redirect_stderr(io.StringIO())
        self.stderr.__enter__()
        self.addCleanup(self.stderr.__exit__, None, None, None)

    def driver(self, name, *, execute=True, manifest=None, cls=table32.Driver):
        root = self.base / name
        root.mkdir(exist_ok=True)
        return cls(root, manifest or fixture_manifest(), execute=execute)

    def test_all_phase_training_precedes_export_and_count_diagnostics(self):
        driver = self.driver("continuous")
        artifact, report, diagnostics = complete(driver, self.folder)
        phases = [st.read(path)["phase"] for path in sorted((driver.root / "units").glob("*.json"))]
        first_export = phases.index("export")
        self.assertEqual(set(phases[:first_export]), {"phase-training"})
        self.assertEqual(set(phases[first_export:]), {"export", "diagnostics"})
        self.assertEqual(len(list((driver.root / "trained-phases").glob("p*.json"))), 60)
        self.assertEqual(set(artifact["weights"]), {str(p) for p in range(60)})
        for diagnostic in diagnostics:
            self.assertEqual(list(diagnostic["counts"].values()), [130])
            self.assertEqual(list(diagnostic["capped_counts"].values()), [50])
            self.assertEqual(diagnostic["unobserved_parameters"], model.PARAMETER_COUNT - 1)
            self.assertEqual(diagnostic["observed_parameters"], 1)
            self.assertEqual(diagnostic["occurrence_histogram"]["130"], 1)
            self.assertEqual(diagnostic["occurrence_histogram"]["0"], model.PARAMETER_COUNT - 1)
            self.assertEqual(diagnostic["capped_occurrence_histogram"]["50"], 1)
            self.assertEqual(diagnostic["table_coverage"][16]["observed"], 1)
            self.assertEqual(diagnostic["validation_precision"]["prediction_clipping"]["float_rate"], None)
            self.assertEqual(diagnostic["validation_status"], "validation-unavailable")
        self.assertTrue(report["tooling_only"])

    def test_multi_digit_parameter_diagnostics_replay_after_json_storage(self):
        (self.folder/"train-00.jsonl").write_bytes(st.blob({
            "features":[6560,20000,612366],"target":1}))
        continuous=complete(self.driver("diagnostics"),self.folder)
        self.assertTrue(all(type(k) is str for k in continuous[2][0]["counts"]))
        with patch("subprocess.Popen",side_effect=AssertionError("offline process")):
            replay=complete(self.driver("diagnostics",execute=False),self.folder)
        self.assertEqual(st.digest(continuous[1]),st.digest(replay[1]))

    def test_precision_metrics_distinguish_clip_quantization_and_runtime_rounding(self):
        rows = [{"features": [0, 0], "target": 1}]
        measured = table32.phase_precision_metrics(rows, {0: 1100.25}, {0: 1100})
        self.assertEqual(measured["prediction_clipping"], {
            "rows": 1, "float_count": 1, "export_count": 1, "float_rate": 1, "export_rate": 1})
        self.assertEqual(measured["errors"]["float_to_export_raw32"]["squared_error"], .25)
        self.assertEqual(measured["errors"]["runtime_disc"]["squared_error"], 63 ** 2)
        self.assertEqual(measured["errors"]["export_to_runtime_disc"]["squared_error"], 0)
        self.assertEqual(measured["errors"]["export_raw32"]["units"], "raw32")
        rounding = table32.phase_precision_metrics(rows, {0: 7.5}, {0: 8})
        self.assertEqual(rounding["errors"]["export_clipped_disc"]["mse"], .25)
        self.assertEqual(rounding["errors"]["runtime_disc"]["mse"], 0)
        self.assertEqual(rounding["errors"]["export_to_runtime_disc"]["mse"], .25)

    def test_interrupted_phase_training_matches_continuous_artifact_and_report(self):
        continuous = complete(self.driver("continuous"), self.folder)
        with self.assertRaises(InterruptedFixture):
            complete(self.driver("resumed", cls=InterruptingDriver), self.folder)
        resumed = complete(self.driver("resumed"), self.folder)
        self.assertEqual(model.digest(continuous[0]), model.digest(resumed[0]))
        self.assertEqual(st.digest(continuous[1]), st.digest(resumed[1]))
        self.assertEqual(continuous[2], resumed[2])
        with patch("subprocess.Popen", side_effect=AssertionError("no subprocess in offline replay")):
            offline = complete(self.driver("resumed", execute=False), self.folder)
        self.assertEqual(st.digest(offline[1]), st.digest(resumed[1]))

    def test_export_slice_excludes_old_prefix_revalidation_time(self):
        manifest = fixture_manifest(proposals=3)
        continuous = complete(self.driver("continuous", manifest=manifest), self.folder)
        # Pause after the first newly completed export proposal.
        with patch.object(table32, "time", SimpleNamespace(monotonic=iter((0, 61)).__next__)):
            paused = complete(self.driver("resumed", manifest=manifest), self.folder)
        self.assertEqual(paused, (None, None, 0))
        # Old-prefix replay takes 10,000 artificial seconds.  New proposals
        # take one second each and must continue rather than repeatedly pause.
        ticks = itertools.chain((0, 10000, 10001, 10002, 10003), itertools.count(10004))
        with patch.object(table32, "time", SimpleNamespace(monotonic=ticks.__next__)):
            resumed = complete(self.driver("resumed", manifest=manifest), self.folder)
        self.assertIsNotNone(resumed[0])
        self.assertEqual(model.digest(continuous[0]), model.digest(resumed[0]))
        self.assertEqual(st.digest(continuous[1]), st.digest(resumed[1]))

    def grouped_manifest(self, start, end):
        manifest = fixture_manifest()
        manifest["settings"].update(target_phases=list(range(start, end + 1)),
                                    phase_grouping=model.FIVE_PLY)
        return manifest

    def grouped_learn(self, driver):
        groups = table32.configured_phase_groups(driver.m["settings"])
        result = table32.learn_phases(driver, self.folder, [{"phases": group} for group in groups])
        if result[2] is None:
            driver.finish()
        return result

    def test_ten_shared_tables_cover_fifty_slots(self):
        manifest = self.grouped_manifest(10, 59)
        for phase in range(10, 60):
            row = {"features": [model.OFFSETS[16] + phase], "target": phase}
            (self.folder / f"train-{phase:02}.jsonl").write_bytes(st.blob(row))
        driver = self.driver("grouped", manifest=manifest)
        with patch.object(table32.optimizer, "initial_state", wraps=table32.optimizer.initial_state) as initial, \
             patch.object(table32.optimizer, "initial_export", wraps=table32.optimizer.initial_export) as export:
            weights, diagnostics, _ = self.grouped_learn(driver)
        self.assertEqual(initial.call_count, 10)
        self.assertEqual(export.call_count, 10)
        self.assertEqual(set(weights), {str(phase) for phase in range(10, 60)})
        for group in diagnostics:
            phases = group["phases"]
            self.assertEqual(group["integer_train"]["count"], 5)
            self.assertEqual(group["integer_validation"]["mse"], None)
            self.assertEqual(set(group["counts"]), {str(model.OFFSETS[16] + p) for p in phases})
            for phase in phases:
                self.assertEqual(weights[str(phase)], weights[str(phases[0])])
                self.assertEqual(group["phase_metrics"][str(phase)]["train"]["count"], 1)
        replay = self.grouped_learn(self.driver("grouped", manifest=manifest, execute=False))
        self.assertEqual(replay[:2], (weights, diagnostics))
        full, report, _ = self.grouped_learn(self.driver("full", manifest=self.grouped_manifest(0, 59)))
        self.assertEqual(set(full), {str(phase) for phase in range(60)})
        self.assertEqual(len(report), 20)
        self.assertTrue(full["0"])

    def test_resume_shared_group_during_integer_export(self):
        manifest = self.grouped_manifest(13, 16)
        continuous = self.grouped_learn(self.driver("continuous-group", manifest=manifest))

        class InterruptExport(table32.Driver):
            def unit(self, stage, name, *args, **kwargs):
                value = super().unit(stage, name, *args, **kwargs)
                if name == "p13-t0001":
                    raise InterruptedFixture()
                return value

        with self.assertRaises(InterruptedFixture):
            self.grouped_learn(self.driver("resume-group", manifest=manifest, cls=InterruptExport))
        with patch.object(table32.optimizer, "train_step", side_effect=AssertionError("retrained")):
            resumed = self.grouped_learn(self.driver("resume-group", manifest=manifest))
        self.assertEqual(resumed, continuous)
        self.assertEqual([group["phases"] for group in resumed[1]], [[13, 14], [15, 16]])

    def test_materialized_state_is_checked_against_reconstructed_arithmetic(self):
        driver = self.driver("tampered")
        complete(driver, self.folder)
        path = driver.root / "trained-phases/p23.json"
        state = st.read(path)
        state["weights"][0] += .25
        st.atomic(path, state)
        with self.assertRaisesRegex(Exception, "materialization differs"):
            complete(self.driver("tampered", execute=False), self.folder)

    def background_manifest(self, *, target=0.0, prior=None, validation=None):
        manifest = self.grouped_manifest(10, 14)
        manifest["scale"] = {"background_training": {"target_mse": target,
            "prior_states": prior or {}, "validation": validation or {}}}
        return manifest

    def background_rows(self):
        for phase in range(10, 15):
            for split in ("train", "validation"):
                row = {"features": [model.OFFSETS[16] + 2], "target": 4,
                       "phase": phase, "canonical_key": f"{split}-{phase}"}
                (self.folder / f"{split}-{phase}.jsonl").write_bytes(st.blob(row))

    def test_background_progress_and_warm_start_against_frozen_validation(self):
        self.background_rows()
        first = self.driver("first", manifest=self.background_manifest())
        with contextlib.redirect_stdout(io.StringIO()) as progress:
            self.grouped_learn(first)
        state_path = first.root / "trained-phases/p10.json"
        old_state = st.read(state_path)
        self.assertEqual(old_state["background"]["steps"], 2)
        self.assertEqual(old_state["background"]["train_rows_seen"], 10)
        self.assertIn(f"train_rows_seen=10 validation_rows=5 validation_mse={old_state['validation_loss']['mse']:.3f}",
                      progress.getvalue())

        # The real cycle writes the extracted files inside each immutable trial.
        (first.root / "extracted").mkdir()
        for phase in range(10, 15):
            name = f"validation-{phase}.jsonl"
            (first.root / "extracted" / name).write_bytes((self.folder / name).read_bytes())
        prior, validation = table32.training_inputs(first.root, [[10, 11, 12, 13, 14]])
        next_manifest = self.background_manifest(prior=prior, validation=validation)
        with contextlib.redirect_stdout(io.StringIO()) as progress:
            unchanged = self.driver("unchanged", manifest=next_manifest)
            self.grouped_learn(unchanged)
        self.assertEqual(progress.getvalue(), "")
        self.assertEqual(st.read(unchanged.root / "trained-phases/p10.json"), old_state)

        train_path = self.folder / "train-10.jsonl"
        new_index = model.OFFSETS[16] + 3
        new_row = {"features": [new_index], "target": 9, "phase": 10, "canonical_key": "new-position"}
        train_path.write_bytes(train_path.read_bytes() + st.blob(new_row))
        (self.folder / "validation-10.jsonl").write_bytes(b"")
        following = self.driver("following", manifest=next_manifest)
        with contextlib.redirect_stdout(io.StringIO()) as progress:
            result = self.grouped_learn(following)
        initialized = st.read(following.root / "units/0000000.json")["value"]
        self.assertEqual(initialized["weights"], [old_state["weights"][0], 0.0])
        self.assertEqual(initialized["m"], [0.0, 0.0])
        self.assertEqual(initialized["v"], [0.0, 0.0])
        self.assertEqual(initialized["alpha"], 300.0)
        self.assertIsNone(initialized["best_validation_mse"])
        self.assertEqual(initialized["step"], 0)
        self.assertEqual(initialized["validation_sha256"], old_state["validation_sha256"])
        self.assertIn("step=3 train_unique=6 train_rows_seen=16 validation_rows=5", progress.getvalue())
        self.assertIn("step=4 train_unique=6 train_rows_seen=22 validation_rows=5", progress.getvalue())
        self.assertEqual(self.grouped_learn(self.driver("following", manifest=next_manifest, execute=False)), result)

        new_row["canonical_key"] = "validation-10"
        train_path.write_bytes(st.blob(new_row))
        with self.assertRaisesRegex(Exception, "frozen validation overlaps training"):
            self.grouped_learn(self.driver("overlap", manifest=next_manifest))

    def test_background_killed_before_and_after_commit(self):
        self.background_rows()
        manifest = self.background_manifest()
        with contextlib.redirect_stdout(io.StringIO()):
            uninterrupted = self.grouped_learn(self.driver("uninterrupted", manifest=manifest))
        for committed in (False, True):
            name = f"killed-{committed}"

            def worker():
                atomic = st.atomic

                def interrupt(path, value, **kwargs):
                    atomic(path, value, **kwargs)
                    if ((not committed and path.name == "0000001.json")
                            or (committed and path.name == "unit-head.json" and value["count"] == 2)):
                        os.kill(os.getpid(), signal.SIGKILL)

                with patch.object(st, "atomic", interrupt):
                    self.grouped_learn(self.driver(name, manifest=manifest))

            process = multiprocessing.get_context("fork").Process(target=worker)
            process.start()
            process.join(10)
            if process.is_alive():
                process.kill()
                process.join()
            self.assertEqual(process.exitcode, -signal.SIGKILL)
            resumed = self.driver(name, manifest=manifest)
            with contextlib.redirect_stdout(io.StringIO()) as progress:
                self.assertEqual(self.grouped_learn(resumed), uninterrupted)
            self.assertEqual("step=1 " in progress.getvalue(), not committed)
            self.assertIn("step=2 ", progress.getvalue())
            state = resumed.root / "trained-phases/p10.json"
            self.assertEqual(state.read_bytes(), (self.base / "uninterrupted/trained-phases/p10.json").read_bytes())

        head = st.read(resumed.root / "unit-head.json")
        (resumed.root / "units" / f"{head['count'] - 1:07d}.json").unlink()
        with self.assertRaisesRegex(Exception, "missing or invalid committed unit prefix"):
            self.grouped_learn(self.driver(name, manifest=manifest))

    def test_background_absolute_target_uses_post_update_validation(self):
        self.background_rows()
        driver = self.driver("target", manifest=self.background_manifest(target=12.0))
        with contextlib.redirect_stdout(io.StringIO()) as progress:
            _, diagnostics, _ = self.grouped_learn(driver)
        result = diagnostics[0]
        self.assertEqual(result["optimizer_steps"], 1)
        self.assertEqual(result["optimizer_stop_reason"], "target-mse")
        mse = result["float_validation"]["mse"]
        self.assertIn(f"validation_mse={mse:.3f} target_mse=12.000 mse_gap={mse - 12.0:.3f}", progress.getvalue())

    def test_background_steps_are_cumulative_across_phase_groups(self):
        self.background_rows()
        manifest = self.background_manifest()
        manifest["settings"]["target_phases"].append(15)
        row = {"features": [model.OFFSETS[16] + 2], "target": 4,
               "phase": 15, "canonical_key": "validation-15"}
        (self.folder / "validation-15.jsonl").write_bytes(st.blob(row))
        (self.folder / "train-15.jsonl").write_bytes(st.blob({**row, "canonical_key": "train-15"}))
        with contextlib.redirect_stdout(io.StringIO()) as progress:
            self.grouped_learn(self.driver("multiple", manifest=manifest))
        self.assertEqual([line.split()[1:3] for line in progress.getvalue().splitlines()], [
            ["phase=10-14", "step=1"], ["phase=10-14", "step=2"],
            ["phase=15-15", "step=3"], ["phase=15-15", "step=4"],
        ])


if __name__ == "__main__":
    unittest.main()
