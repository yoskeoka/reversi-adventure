import fcntl
from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import table32_process as process
import table32_store as st
from table32_verify import verify_attempts


def manifest(wall=10, rss=262144):
    return {"producer_commit": "a" * 40, "settings": {"fixture": True},
            "limits": {"wall_seconds": wall, "producer_rss_kib": rss,
                       "child_rss_kib": 1572864}}


def _alive(pid):
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
        return raw[raw.rfind(")") + 2:].split()[0] not in ("Z", "X")
    except FileNotFoundError:
        return False


@unittest.skipUnless(sys.platform == "linux", "Linux resource supervision contract")
class Table32ProcessTests(unittest.TestCase):
    def test_progress_line_keeps_machine_fields_and_appends_duration(self):
        for status in ("running", "complete", "failed"):
            with self.subTest(status=status):
                self.assertEqual(process.progress_line("generation", "game-1", 1, 2, 962.222, status),
                    f"table32 phase=generation unit=game-1 completed=1 total=2 "
                    f"elapsed_seconds=962.222 status={status} elapsed=16m02s")

    def test_live_worker_metrics_available(self):
        metrics = process.process_resources(os.getpgrp(), os.getpid())
        self.assertGreater(metrics["producer_rss_kib"], 0)
        self.assertGreaterEqual(metrics["user_seconds"], 0)

    def test_missing_rss_is_reported_as_unknown_except_zombie(self):
        def reader(path, *args, **kwargs):
            if path.name == "stat":
                return "123 (fixture) S 1 123 " + "0 " * 20
            return "Name: fixture\n"
        with patch.object(process.os, "listdir", return_value=[]), patch.object(Path, "read_text", reader):
            metrics = process.process_resources(123, 123)
            self.assertIsNone(metrics["producer_rss_kib"])
            self.assertIn({"pid": 123, "field": "rss"}, metrics["unavailable"])
        def zombie(path, *args, **kwargs):
            return reader(path).replace(") S ", ") Z ")
        with patch.object(process.os, "listdir", return_value=[]), patch.object(Path, "read_text", zombie):
            metrics = process.process_resources(123, 123)
            self.assertEqual(metrics["producer_rss_kib"], 0)
            self.assertEqual(metrics["unavailable"], [])

    def test_missing_child_rss_preserves_known_children_as_lower_bound(self):
        def reader(path, *args, **kwargs):
            pid = int(path.parent.name)
            if path.name == "stat":
                return f"{pid} (fixture) S 1 123 " + "0 " * 20
            if pid == 124:
                return "Name: fixture\nState:\tS (sleeping)\n"
            return f"Name: fixture\nVmRSS:\t{100 if pid == 123 else 200} kB\n"
        with patch.object(process.os, "listdir", return_value=["124", "125"]), patch.object(Path, "read_text", reader):
            metrics = process.process_resources(123, 123)
        self.assertEqual(metrics["producer_rss_kib"], 100)
        self.assertEqual(metrics["children_rss_kib"], 200)
        self.assertIn({"pid": 124, "field": "rss"}, metrics["unavailable"])

    def test_unreadable_worker_stat_marks_rss_unknown(self):
        with patch.object(process.os, "listdir", return_value=[]), \
                patch.object(Path, "read_text", side_effect=PermissionError("fixture")):
            metrics = process.process_resources(123, 123)
        self.assertIsNone(metrics["producer_rss_kib"])
        self.assertIn({"pid": 123, "field": "stat"}, metrics["unavailable"])

    def test_denied_process_enumeration_is_recorded_and_does_not_stop_worker(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(process.os, "listdir", side_effect=PermissionError("fixture")):
                process.supervise(root, manifest(), lambda attempt: time.sleep(.3))
            attempt = root / "attempts/0000"
            completion = st.read(attempt / "completion.json")
            self.assertEqual(completion["status"], "complete")
            self.assertGreater(completion["rss_incomplete_samples"], 0)
            self.assertIn({"pid": None, "field": "scan"}, st.read(attempt / "resources.json")["unavailable"])

    def test_unavailable_rss_does_not_stop_worker_and_is_recorded(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            missing = {"producer_rss_kib": None, "children_rss_kib": 0,
                       "user_seconds": 0, "system_seconds": 0,
                       "unavailable": [{"pid": 123, "field": "rss"}]}
            with patch.object(process, "process_resources", return_value=missing):
                process.supervise(root, manifest(), lambda attempt: time.sleep(.3))
            attempt = root / "attempts/0000"
            completion = st.read(attempt / "completion.json")
            self.assertEqual(completion["status"], "complete")
            self.assertGreater(completion["rss_incomplete_samples"], 0)
            self.assertTrue(st.read(attempt / "resources.json")["unavailable"])

    def test_known_child_rss_over_limit_still_stops_when_sample_incomplete(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            partial = {"producer_rss_kib": None, "children_rss_kib": 1572865,
                       "user_seconds": 0, "system_seconds": 0,
                       "unavailable": [{"pid": 123, "field": "rss"}]}
            with patch.object(process, "process_resources", return_value=partial):
                with self.assertRaisesRegex(Exception, "child process group RSS budget exceeded"):
                    process.supervise(root, manifest(), lambda attempt: time.sleep(2))
            self.assertIn("RSS budget exceeded", st.read(root / "attempts/0000/failure.json")["reason"])

    def test_wall_limit_still_stops_during_unavailable_rss(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            missing = {"producer_rss_kib": None, "children_rss_kib": 0,
                       "user_seconds": 0, "system_seconds": 0,
                       "unavailable": [{"pid": 123, "field": "rss"}]}
            with patch.object(process, "process_resources", return_value=missing):
                with self.assertRaisesRegex(Exception, "cumulative wall budget exceeded"):
                    process.supervise(root, manifest(wall=1), lambda attempt: time.sleep(2))

    def test_normal_attempts_charge_cumulatively_and_never_reset(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = manifest(wall=2)
            def worker(attempt):
                (attempt / "fixture.done").write_text("complete")
            process.supervise(root, settings, worker)
            process.supervise(root, settings, worker)
            self.assertEqual(sum(st.read(path / "budget.json")["charged_seconds"]
                                 for path in (root / "attempts").iterdir()), 2)
            with self.assertRaisesRegex(Exception, "cumulative execution budget exhausted"):
                process.supervise(root, settings, worker)

    def test_legacy_attempt_receipts_still_charge_a_finite_resume(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = manifest(wall=5)
            attempt = root / "attempts/0000"
            provenance = {"manifest_digest": st.digest(settings),
                          "execution_commit": settings["producer_commit"],
                          "effective_settings": settings["settings"],
                          "resource_limits": settings["limits"], "resume_from": None,
                          "extend_to_200": False, "progress_every": 1, "prior_charged_seconds": 0}
            budget = {"charged_seconds": 2, "elapsed_seconds": 1.2}
            st.atomic(attempt / "provenance.json", provenance)
            st.atomic(attempt / "budget.json", budget)
            st.atomic(attempt / "completion.json", st.seal({**provenance, **budget,
                "status": "complete", "exit_status": 0, "reason": None,
                "peak_resources": {}, "rss_incomplete_samples": 0}))
            self.assertEqual(verify_attempts(root, settings), 2)
            process.supervise(root, settings, lambda _: None)
            resumed = st.read(root / "attempts/0001/completion.json")
            self.assertEqual(resumed["prior_charged_seconds"], 2)
            self.assertEqual(verify_attempts(root, settings), 2 + resumed["charged_seconds"])

    def test_attempt_budget_can_resume_after_prior_slice_is_exhausted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = manifest(wall=1)
            with self.assertRaisesRegex(Exception, "attempt wall budget exceeded"):
                process.supervise(root, settings, lambda attempt: time.sleep(2),
                                  attempt_wall_seconds=1)
            first = st.read(root / "attempts/0000/completion.json")
            self.assertEqual(first["attempt_wall_seconds"], 1)
            self.assertEqual(first["charged_seconds"], 1)
            process.supervise(root, settings, lambda attempt: None, attempt_wall_seconds=2)
            second = st.read(root / "attempts/0001/completion.json")
            self.assertEqual(second["prior_charged_seconds"], 1)
            self.assertEqual(second["attempt_wall_seconds"], 2)
            self.assertEqual(second["status"], "complete")
            self.assertEqual(verify_attempts(root, settings), 2)
            with self.assertRaisesRegex(Exception, "cumulative execution budget exhausted"):
                process.supervise(root, settings, lambda attempt: None)

    def test_attempt_rss_override_preserves_frozen_limits_and_progress_counts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = manifest()
            metrics = {"producer_rss_kib": 5, "children_rss_kib": 0,
                       "user_seconds": 0, "system_seconds": 0, "unavailable": []}

            def worker(attempt):
                st.atomic(attempt / "progress.json", {"phase": 7, "unit": "shard",
                                                     "completed": 8, "total": 8})

            stderr = io.StringIO()
            with patch.object(process, "process_resources", return_value=metrics), redirect_stderr(stderr):
                with self.assertRaisesRegex(Exception, "producer RSS budget exceeded"):
                    process.supervise(root, settings, lambda attempt: time.sleep(1),
                                      attempt_rss_limits={"producer_rss_kib": 4})
                process.supervise(root, settings, worker, attempt_rss_limits={"producer_rss_kib": 6})
            self.assertIn("phase=7 unit=shard completed=8 total=8", stderr.getvalue())
            first = st.read(root / "attempts/0000/completion.json")
            second = st.read(root / "attempts/0001/completion.json")
            self.assertEqual(first["resource_limits"], settings["limits"])
            self.assertEqual(first["attempt_rss_limits"], {"producer_rss_kib": 4})
            self.assertEqual(second["attempt_rss_limits"], {"producer_rss_kib": 6})
            self.assertGreater(verify_attempts(root, settings), 0)

    def test_unlimited_attempt_bypasses_exhausted_old_budget_without_resetting_record(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = manifest(wall=1)
            process.supervise(root, settings, lambda attempt: None)
            process.supervise(root, settings, lambda attempt: time.sleep(.3),
                              attempt_wall_seconds=0)
            completion = st.read(root / "attempts/0001/completion.json")
            self.assertEqual(completion["attempt_wall_seconds"], 0)
            self.assertEqual(completion["prior_charged_seconds"], 1)
            self.assertGreaterEqual(completion["charged_seconds"], 1)
            self.assertEqual(completion["status"], "complete")
            self.assertEqual(verify_attempts(root, settings), 2)

    def test_hard_kill_during_preparation_leaves_no_numbered_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = manifest(wall=None)
            with self.assertRaisesRegex(Exception, "requires an explicit unbounded attempt"):
                process.supervise(root, settings, lambda _: None)
            write = st.atomic

            def stop_before_initial_progress(path, value, **kwargs):
                if Path(path).name == "progress.json":
                    os.kill(os.getpid(), signal.SIGKILL)
                write(path, value, **kwargs)

            supervisor = os.fork()
            if supervisor == 0:
                try:
                    with patch.object(st, "atomic", side_effect=stop_before_initial_progress):
                        process.supervise(root, settings, lambda _: None, attempt_wall_seconds=0)
                finally:
                    os._exit(1)
            self.assertEqual(os.waitpid(supervisor, 0)[1], signal.SIGKILL)
            self.assertTrue((root / "attempts/.preparing-attempt/provenance.json").is_file())
            self.assertEqual(verify_attempts(root, settings), 0)

            process.supervise(root, settings, lambda _: None, attempt_wall_seconds=0)
            self.assertEqual([path.name for path in (root / "attempts").iterdir()], ["0000"])
            self.assertGreater(verify_attempts(root, settings), 0)

    def test_hard_kill_after_completion_before_final_budget_mirror(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = manifest(wall=None)
            write = st.atomic

            def stop_before_budget_mirror(path, value, **kwargs):
                if Path(path).name == "budget.json" and "elapsed_seconds" in value:
                    os.kill(os.getpid(), signal.SIGKILL)
                write(path, value, **kwargs)

            supervisor = os.fork()
            if supervisor == 0:
                try:
                    with patch.object(st, "atomic", side_effect=stop_before_budget_mirror):
                        process.supervise(root, settings, lambda _: None, attempt_wall_seconds=0)
                finally:
                    os._exit(1)
            self.assertEqual(os.waitpid(supervisor, 0)[1], signal.SIGKILL)
            attempt = root / "attempts/0000"
            self.assertNotIn("elapsed_seconds", st.read(attempt / "budget.json"))
            charge = st.read(attempt / "completion.json")["charged_seconds"]
            self.assertEqual(verify_attempts(root, settings), charge)

            process.supervise(root, settings, lambda _: None, attempt_wall_seconds=0)
            resumed = root / "attempts/0001"
            self.assertEqual(st.read(resumed / "provenance.json")["prior_charged_seconds"], charge)
            self.assertGreater(verify_attempts(root, settings), charge)
            (resumed / "completion.json").unlink()
            with self.assertRaisesRegex(Exception, "missing attempt completion record"):
                verify_attempts(root, settings)

    def test_low_disk_capacity_stops_and_records_the_observed_free_space(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = manifest(wall=None)
            samples = [SimpleNamespace(free=20), SimpleNamespace(free=9)]
            with patch.object(process.shutil, "disk_usage", side_effect=samples):
                with self.assertRaisesRegex(Exception, "insufficient free disk capacity"):
                    process.supervise(root, settings, lambda _: time.sleep(2),
                                      attempt_wall_seconds=0, min_free_bytes=10)
            attempt = root / "attempts/0000"
            self.assertEqual(st.read(attempt / "resources.json")["disk_free_bytes"], 9)
            self.assertEqual(st.read(attempt / "completion.json")["lowest_disk_free_bytes"], 9)
            self.assertGreater(verify_attempts(root, settings), 0)
            process.supervise(root, settings, lambda _: None, attempt_wall_seconds=0, min_free_bytes=10)

    def test_worker_spawn_failure_is_recorded_and_can_resume(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = manifest(wall=None)
            with patch.object(process.os, "fork", side_effect=OSError("fixture fork failed")):
                with self.assertRaisesRegex(OSError, "fixture fork failed"):
                    process.supervise(root, settings, lambda _: None, attempt_wall_seconds=0)
            attempt = root / "attempts/0000"
            self.assertEqual(st.read(attempt / "failure.json")["reason"], "fixture fork failed")
            self.assertEqual(st.read(attempt / "completion.json")["status"], "failed")
            self.assertGreater(verify_attempts(root, settings), 0)
            process.supervise(root, settings, lambda _: None, attempt_wall_seconds=0)

    def test_invalid_attempt_budget_rejected_without_creating_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for invalid in (-1, True, 1.5):
                with self.assertRaisesRegex(Exception, "attempt-wall-seconds"):
                    process.supervise(root, manifest(), lambda attempt: None,
                                      attempt_wall_seconds=invalid)
            self.assertFalse((root / "attempts").exists())

    def test_worker_exiting_between_stat_and_status_has_no_live_rss(self):
        def reader(path, *args, **kwargs):
            if path.name == "stat":
                return "123 (fixture) R 1 123 " + "0 " * 20
            return "Name: fixture\nState:\tZ (zombie)\n"
        with patch.object(process.os,"listdir",return_value=[]),patch.object(Path,"read_text",reader):
            self.assertEqual(process.process_resources(123,123)["producer_rss_kib"],0)

    def test_worker_failure_preserves_stage_settings_and_raw_log_digest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def worker(attempt):
                st.atomic(attempt / "progress.json", {"phase": "generation", "unit": "game-004"})
                (attempt / "raw.stdout").write_text("fixture diagnostic")
                raise ValueError("fixture interrupted search")
            with self.assertRaisesRegex(Exception, "attempt failed"):
                process.supervise(root, manifest(), worker)
            attempt = root / "attempts/0000"
            failure = st.read(attempt / "failure.json")
            self.assertEqual((failure["phase"], failure["unit"]), ("generation", "game-004"))
            self.assertEqual(failure["effective_settings"], {"fixture": True})
            self.assertEqual(failure["resource_limits"], manifest()["limits"])
            self.assertEqual(failure["raw_log_digests"]["raw.stdout"], st.pin(attempt / "raw.stdout")["sha256"])
            self.assertEqual(st.read(attempt / "completion.json")["status"], "failed")

    def test_rss_violation_has_failure_receipt_and_reaps_worker(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def worker(attempt):
                (attempt / "worker.pid").write_text(str(os.getpid()))
                time.sleep(2)
            with self.assertRaisesRegex(Exception, "producer RSS budget exceeded"):
                process.supervise(root, manifest(rss=1), worker)
            attempt = root / "attempts/0000"
            failure = st.read(attempt / "failure.json")
            self.assertIn("producer RSS budget exceeded", failure["reason"])
            self.assertEqual(failure["phase"], "input-verification")
            self.assertLessEqual(st.read(attempt / "budget.json")["charged_seconds"], 1)
            pid_path = attempt / "worker.pid"
            if pid_path.exists():
                self.assertFalse(_alive(int(pid_path.read_text())))

    def test_lock_and_invalid_persisted_budget_fail_before_new_worker(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def worker(attempt):
                raise AssertionError("must not launch")
            with (root / "run.lock").open("w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(ValueError, "another table32 invocation"):
                    process.supervise(root, manifest(), worker)
            st.atomic(root / "attempts/0000/budget.json", {"charged_seconds": -1})
            with self.assertRaisesRegex(Exception, "invalid persisted attempt budget"):
                process.supervise(root, manifest(), worker)
            self.assertFalse((root / "attempts/0001").exists())

    def test_supervisor_failure_hashes_logs_after_group_termination(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original_terminate = process._terminate_group
            def terminate(pid):
                # Model the last child log write between detection and reap.
                (root / "attempts/0000/raw.stdout").write_text("final child log tail")
                original_terminate(pid)
            with patch.object(process, "process_resources", side_effect=RuntimeError("fixture metrics lost")), \
                    patch.object(process, "_terminate_group", side_effect=terminate):
                with self.assertRaisesRegex(Exception, "fixture metrics lost"):
                    process.supervise(root, manifest(), lambda attempt: time.sleep(2))
            attempt = root / "attempts/0000"
            failure = st.read(attempt / "failure.json")
            self.assertEqual(failure["type"], "RuntimeError")
            self.assertEqual(failure["reason"], "fixture metrics lost")
            self.assertEqual(failure["raw_log_digests"]["raw.stdout"], st.pin(attempt / "raw.stdout")["sha256"])

    def test_changed_manifest_cannot_reuse_attempt_budget(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            process.supervise(root, manifest(), lambda attempt: None)
            changed = manifest()
            changed["settings"] = {"fixture": "changed"}
            with self.assertRaisesRegex(Exception, "identity mismatch"):
                process.supervise(root, changed, lambda attempt: None)

    def test_hard_killed_supervisor_stops_group_and_leaves_reserved_budget(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            supervisor = os.fork()
            if supervisor == 0:
                def worker(attempt):
                    child = os.fork()
                    if child == 0:
                        while True:
                            time.sleep(.02)
                    st.atomic(attempt / "fixture-pids.json", {"worker": os.getpid(), "child": child})
                    while True:
                        time.sleep(.02)
                try:
                    process.supervise(root, manifest(), worker)
                finally:
                    os._exit(0)
            try:
                path = root / "attempts/0000/fixture-pids.json"
                deadline = time.monotonic() + 3
                while not path.is_file() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue(path.is_file(), "fixture worker failed to start")
                pids = st.read(path)
                os.kill(supervisor, signal.SIGKILL)
                os.waitpid(supervisor, 0)
                supervisor = None
                deadline = time.monotonic() + 3
                while any(_alive(pid) for pid in pids.values()) and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertFalse(any(_alive(pid) for pid in pids.values()))
                budget = st.read(root / "attempts/0000/budget.json")["charged_seconds"]
                self.assertGreaterEqual(budget, 1)
                self.assertLess(budget, 10)
                # A new invocation retains the old charge and can continue
                # completed units within the same unchanged remaining budget.
                process.supervise(root, manifest(), lambda attempt: None)
                self.assertEqual(st.read(root / "attempts/0001/provenance.json")["prior_charged_seconds"], budget)
            finally:
                if supervisor is not None:
                    os.kill(supervisor, signal.SIGKILL)
                    os.waitpid(supervisor, 0)


if __name__ == "__main__":
    unittest.main()
