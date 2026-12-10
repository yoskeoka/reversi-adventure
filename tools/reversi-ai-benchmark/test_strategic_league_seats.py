"""League seat settings and external process failure tests."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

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


class StrategicV2SelectionTests(unittest.TestCase):
    context = {"version": seats.V2_SELECTION, "partition": "evolve", "pair_seed": 19}
    legal = ("f1", "a2", "e3")

    def analysis(self, values, *, exact=(), depth=4, selected="e3"):
        return {"outcome": "move", "selected_move": selected, "completed_depth": depth,
                "exact": len(exact) == len(values),
                "scores": [{"move": move, "value": value, "completed_depth": depth, "exact": move in exact}
                           for move, value in zip(self.legal, values)]}

    def select(self, values, **kwargs):
        return seats.select_v2_move(self.analysis(values, **kwargs), self.legal, self.context, "B", 12)

    def test_window_boundaries_and_order_independent_draw_key(self):
        for values in [(10, 9, 8), (-10, -11, -12), (0, -1, -2), (1, 0, -1),
                       (20, 18, 17), (-20, -22, -23), (21, 19, 18)]:
            with self.subTest(values=values):
                move, decision = self.select(values)
                self.assertEqual(decision["candidates"], ["f1", "a2"])
                self.assertEqual(decision["best_value"], values[0])
                self.assertIn(move, decision["candidates"])
                record = self.analysis(values)
                record["scores"].reverse()
                self.assertEqual((move, decision), seats.select_v2_move(
                    record, tuple(reversed(self.legal)), self.context, "B", 12))
        self.assertEqual(seats._draw_v2(self.context, "B", 12, 17), (1, 0))
        self.assertEqual(seats._draw_v2(self.context, "W", 12, 17), (3, 0))

    def test_draw_rejects_the_biased_upper_tail(self):
        rejected = Mock()
        rejected.digest.return_value = b"\xff" * 32
        accepted = Mock()
        accepted.digest.return_value = (5).to_bytes(32, "big")
        with patch.object(seats.hashlib, "sha256", side_effect=[rejected, accepted]) as digest:
            self.assertEqual(seats._draw_v2(self.context, "B", 12, 3), (2, 1))
        self.assertEqual([call.args[0] for call in digest.call_args_list], [
            b"strategic-ga-v2:evolve:19:B:12:0", b"strategic-ga-v2:evolve:19:B:12:1",
        ])

    def test_heuristic_ties_exact_ties_and_mixed_fallback(self):
        partial = ("a2",)
        for values, exact, reason, expected in [
            ((20, 20, 18), (), "heuristic", ["f1", "a2", "e3"]),
            ((20, 20, 19), self.legal, "exact", ["f1", "a2"]),
            ((1000, -64, 0), partial, "mixed", []),
        ]:
            with self.subTest(reason=reason):
                move, decision = self.select(values, exact=exact)
                self.assertEqual(decision["reason"], reason)
                self.assertEqual(decision["candidates"], expected)
                if reason == "mixed":
                    self.assertEqual(move, "e3")
                    self.assertIsNone(decision["selected_gap"])
                    self.assertIsNone(decision["draw_index"])
                else:
                    self.assertEqual(move, expected[decision["draw_index"]])
                    self.assertEqual(decision["selected_gap"], max(values) - values[self.legal.index(move)])

    def test_pass_terminal_single_and_incomplete_comparison(self):
        record = dict(outcome="pass", selected_move=None, completed_depth=0, exact=False, scores=[])
        for outcome in ("pass", "game_over"):
            with self.subTest(outcome=outcome):
                move, decision = seats.select_v2_move(dict(record, outcome=outcome), [], self.context, "B", 12)
                self.assertEqual((move, decision["reason"]), ("pass", outcome))
                self.assertIsNone(decision["draw_index"])
        record = self.analysis((20,), selected="f1")
        move, decision = seats.select_v2_move(record, ("f1",), self.context, "B", 12)
        self.assertEqual((move, decision["reason"]), ("f1", "forced"))
        self.assertIsNone(decision["draw_index"])
        with self.assertRaisesRegex(BenchmarkError, "incomplete or illegal"):
            seats.select_v2_move(record, self.legal, self.context, "B", 12)
        with self.assertRaisesRegex(BenchmarkError, "incomplete v2 root"):
            self.select((1, 0, -1), depth=0)
        record = self.analysis((1, 0, -1))
        record["scores"][0]["completed_depth"] = 3
        with self.assertRaisesRegex(BenchmarkError, "invalid value, depth or exactness"):
            seats.select_v2_move(record, self.legal, self.context, "B", 12)


if __name__ == "__main__":
    unittest.main()
