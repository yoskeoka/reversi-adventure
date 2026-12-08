"""League seat settings and external process failure tests."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import strategic_league_seats as seats
from whole_game import BenchmarkError, oracle


class LeagueSeatTests(unittest.TestCase):
    def setUp(self):
        self.inputs = {
            "cli": {"path": "/fixture/reversi-ai-cli"},
            "trained": {"path": "/fixture/trained.json"},
            "profile": {"path": "/fixture/candidate.json"},
            "oracle": {"binary": {"path": "/fixture/Egaroucid_for_Console.out"},
                       "working_directory": "/fixture"},
        }

    def test_adopted_model_identity(self):
        actual = seats.trained_identity()
        self.assertEqual(actual["artifact_digest"], seats.ADOPTED_TRAINED["artifact_digest"])
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "replacement.json"
            path.write_text("{}")
            with self.assertRaisesRegex(BenchmarkError, "differs from adopted"):
                seats.trained_identity(path)

    def test_fixed_and_practical_project_argv(self):
        search = seats.search_settings(False, depth=7, exact=10, nodes=2_000, watchdog_seconds=50)
        for seat in seats.PROJECT_SEATS:
            fixed = seats.seat_settings("fixed", seat, self.inputs, search)
            practical = seats.seat_settings("practical", seat, self.inputs, search)
            self.assertIn("--exact-cache-scope", fixed["argv"])
            self.assertIn("--exact-cache-scope", practical["argv"])
            self.assertNotIn("--time-limit-ms", fixed["argv"])
            self.assertNotIn("--endgame-depth", practical["argv"])
            self.assertIn("--decision-move-phases", practical["argv"])
            self.assertEqual(fixed["argv"][-2:], ["--node-limit-only", "2000"])
            self.assertEqual(practical["argv"][-2:], ["--time-limit-ms", "10000"])
            self.assertEqual(fixed["search_config"]["opening_depth"], 7)
            self.assertEqual(practical["search_config"]["opening_depth"], 4)
            self.assertEqual(practical["search_config"]["exact_solver_empty_squares"], 12)
            self.assertEqual(fixed["watchdog_seconds"], 50)
            self.assertEqual("--strategic-profile" in fixed["argv"], seat == "candidate")
            self.assertEqual("--trained-artifact" in practical["argv"], seat == "trained")

    def test_production_oracle_profile_matches_gtp_arguments(self):
        expected_ranges = {
            "strong-engine-hcap-v1": ["1", "41", "8", "100", "42", "60", "12", "100"],
            "oracle-0018-acceptance-v1": ["1", "48", "6", "100", "49", "60", "12", "100"],
        }
        for name, ranges in expected_ranges.items():
            with self.subTest(name=name):
                settings = seats.seat_settings("practical", name, self.inputs, seats.search_settings(False))
                profile = oracle.profile_from_name(name)
                argv = [self.inputs["oracle"]["binary"]["path"], "-nobook", "-thread", "1", "-hash", "25",
                        "-depthprobrange", *ranges[:4], "-depthprobrange", *ranges[4:], "-gtp", "-quiet"]
                self.assertEqual(settings["argv"], argv)
                self.assertEqual(settings["profile"], oracle.profile_metadata(profile))
                self.assertEqual(settings["search_config"]["exact_solver_empty_squares"], 12)
                self.assertEqual(settings["budget"],
                                 {"mode": "oracle-profile", "node_limit": None, "time_limit_ms": None})
                with self.assertRaisesRegex(BenchmarkError, "launch arguments differ"):
                    with seats.gtp_session({**settings, "argv": argv[:-1]}):
                        self.fail("an Oracle with changed arguments launched")

    def test_gtp_command_failure_and_unexpected_acknowledgement(self):
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary) / "fake-oracle"
            binary.write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                "for line in sys.stdin:\n"
                "    if line.strip() == 'clear_board':\n"
                "        print('? failed to clear\\n', flush=True)\n"
                "    else:\n"
                "        print('= unexpected payload\\n', flush=True)\n"
            )
            binary.chmod(0o755)
            identity = {"binary": {"path": str(binary)}, "working_directory": temporary}
            settings = seats.oracle_seat(identity, "strong-engine-hcap-v1", 15)
            with self.assertRaisesRegex(oracle.OracleError, "GTP command failed"):
                with seats.gtp_session(settings) as process:
                    seats.gtp_ack(process, "clear_board")
            self.assertIsNotNone(process.process.returncode)
            with self.assertRaisesRegex(BenchmarkError, "unexpected Oracle GTP acknowledgement"):
                with seats.gtp_session(settings) as process:
                    seats.gtp_ack(process, "play black d3")
            self.assertIsNotNone(process.process.returncode)


if __name__ == "__main__":
    unittest.main()
