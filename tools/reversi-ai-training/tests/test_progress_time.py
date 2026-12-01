"""Human-readable elapsed time formatting for long-running batches."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import table32
import table32_store as st
from progress_time import format_elapsed


class ProgressTimeTests(unittest.TestCase):
    def test_format_elapsed_boundaries_and_multiple_days(self):
        cases = (
            (0.999, "0s"),
            (59.999, "59s"),
            (60, "1m00s"),
            (3599.999, "59m59s"),
            (3600, "1h00m00s"),
            (86399.999, "23h59m59s"),
            (86400, "1d00h00m00s"),
            (90061.9, "1d01h01m01s"),
            (3 * 86400 + 2, "3d00h00m02s"),
            (962.222, "16m02s"),
        )
        for seconds, expected in cases:
            with self.subTest(seconds=seconds):
                self.assertEqual(format_elapsed(seconds), expected)

    def test_format_elapsed_rejects_invalid_durations(self):
        for seconds in (-0.1, float("nan"), float("inf")):
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                format_elapsed(seconds)

    def test_journal_uses_one_measurement_for_seconds_and_duration(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as temporary, \
                mock.patch.object(st.time, "monotonic", side_effect=[10.0, 972.222]):
            journal = st.Journal(Path(temporary), {}, every=1)
            with contextlib.redirect_stderr(output):
                journal.progress("generation", "game-1", 1, 2, "running")
        self.assertEqual(output.getvalue(),
            "table32 phase=generation unit=game-1 completed=1 total=2 "
            "elapsed_seconds=962.222 status=running elapsed=16m02s\n")

    def test_new_table32_preparations_freeze_formatter_source(self):
        source = "tools/reversi-ai-training/progress_time.py"
        self.assertIn(source, table32.source_hashes())


if __name__ == "__main__":
    unittest.main()
