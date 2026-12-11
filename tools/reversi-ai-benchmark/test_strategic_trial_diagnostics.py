import contextlib
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import strategic_trial_diagnostics as diagnostics


class TrialDiagnosticsTests(unittest.TestCase):
    @staticmethod
    def source(identifier, choose_index=0):
        oracle = diagnostics.oracle
        board, side = oracle.initial_board(), "B"
        moves = []
        while True:
            legal = oracle.legal_moves(board, side)
            if legal:
                move = legal[choose_index % len(legal)]
                board = oracle.apply_move(board, side, move)
            elif oracle.legal_moves(board, oracle.other(side)):
                move = "pass"
            else:
                break
            moves.append(move)
            side = oracle.other(side)
        return {"game": identifier, "digest": identifier, "moves": moves}

    def test_selection_replays_pre_placement_roots_and_rejects_duplicate_sources(self):
        source = self.source("first")
        roots = diagnostics.select_exact({"first": source}, 13, 15, 1)
        self.assertEqual([root["empties"] for root in roots], [13, 14, 15])
        for root in roots:
            self.assertEqual(root["board"].count("."), root["empties"])
            self.assertTrue(diagnostics.oracle.legal_moves(root["board"], root["side"]))
        with self.assertRaisesRegex(diagnostics.benchmark.BenchmarkError, "unique source transcripts"):
            diagnostics.check_positions(roots, "oracle")
        with self.assertRaisesRegex(diagnostics.benchmark.BenchmarkError, "duplicate position"):
            diagnostics.check_positions([roots[0], roots[0]], "exact")

    def test_exact_comparison_keeps_tied_best_and_missed_win_distinct(self):
        scores = [{"move": "b2", "value": 4}, {"move": "c2", "value": 4}, {"move": "d2", "value": 0}]
        tied = diagnostics.compare_exact({"baseline": "b2", "candidate": "c2"}, scores)
        self.assertTrue(tied["candidate"]["optimal"])
        self.assertEqual(tied["value_change"], 0)
        worse = diagnostics.compare_exact({"baseline": "c2", "candidate": "d2"}, scores)
        self.assertTrue(worse["candidate"]["missed_win"])
        self.assertTrue(worse["worsened"])

    def test_oracle_keeps_missing_budget_and_ranking_instability(self):
        root = diagnostics.root_position(self.source("first"), 40, "example", "opening shape")
        record = diagnostics.corpus_record(root)
        identity = {"binary": {"path": "/oracle"}, "working_directory": "/oracle-runtime"}
        configured = [diagnostics.oracle_settings(identity, depth) for depth in (4, 5)]
        manifest = {"kind": "oracle", "settings": {"oracle": configured, "near_best_gap": 2}}

        def estimate(depth, flip):
            def fake_solve(queries, *args, **kwargs):
                return [{"value": index * flip, "completed_depth": depth, "nodes": 5,
                         "elapsed_ms": 0, "exact": False} for index, _ in enumerate(queries)]

            result, = diagnostics.oracle.analyze_records([record], Path("/oracle"), Path("/runtime"),
                diagnostics.oracle_profile(depth), 10, None, solve=fake_solve)
            return {"status": "complete", "table": result}

        first = estimate(4, 1)
        missing = {"status": "missing", "reason": "watchdog"}
        summary = diagnostics.validate_reference_row(root, {"estimates": [first, missing]}, manifest)
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(summary["estimates"][0]["value_kind"], "heuristic")
        self.assertEqual(summary["estimates"][1]["status"], "missing")
        self.assertIsNone(summary["unstable_ranking"])
        summary = diagnostics.validate_reference_row(root, {"estimates": [first, estimate(5, -1)]}, manifest)
        self.assertTrue(summary["unstable_ranking"])

    def test_reference_resumes_verified_prefix_and_reports_missing_reasons(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            games = {"first": self.source("first")}
            manifest = {"version": diagnostics.VERSION, "kind": "exact", "card_digest": "trial",
                        "positions": diagnostics.select_exact(games, 13, 14, 1),
                        "score_contract": diagnostics.benchmark.SCORE_CONTRACT,
                        "cli": diagnostics.league.file_identity(Path(sys.executable)),
                        "settings": {"nodes": 1, "watchdog_seconds": 10},
                        "producer": diagnostics.league.source_identity(diagnostics.SOURCES)}
            manifest["settings"]["seat"] = diagnostics.exact_seat(manifest)
            diagnostics.benchmark.atomic_write(output / "manifest.json", diagnostics.v2.sealed(manifest))
            args = SimpleNamespace(output=output, max_positions=1, progress_every=1)
            result = {"status": "missing", "reason": "node-limit"}
            with patch.object(diagnostics, "reference_row", return_value=result) as solve:
                log = io.StringIO()
                with contextlib.redirect_stderr(log):
                    paused = diagnostics.run_reference(args)
                    completed = diagnostics.run_reference(args)
                self.assertEqual(paused["status"], "paused")
                self.assertEqual(completed["status"], "completed")
                self.assertEqual(solve.call_count, 2)
                self.assertIn("status=paused done=1 total=2", log.getvalue())
                self.assertIn("status=started done=1 total=2", log.getvalue())
                self.assertIn("status=completed done=2 total=2", log.getvalue())
                self.assertEqual(completed["by_empty"]["13"]["node-limit"], 1)
                self.assertEqual(diagnostics.verify_reference(args), completed)
                with diagnostics.benchmark.exclusive_lock(output):
                    with self.assertRaisesRegex(diagnostics.benchmark.BenchmarkError, "already locked"):
                        diagnostics.verify_reference(args)
                path = diagnostics.checkpoint_path(output, 0)
                value = diagnostics.benchmark.read_canonical(path)
                value["result"]["reason"] = "watchdog"
                diagnostics.benchmark.atomic_write(path, value)
                with self.assertRaisesRegex(diagnostics.benchmark.BenchmarkError, "checkpoint digest mismatch"):
                    diagnostics.verify_reference(args)
                log = io.StringIO()
                with contextlib.redirect_stderr(log):
                    with self.assertRaisesRegex(diagnostics.benchmark.BenchmarkError, "checkpoint digest mismatch"):
                        diagnostics.run_reference(args)
                self.assertIn("stage=exact-reference status=failed done=0 total=2", log.getvalue())
                self.assertNotIn("status=started", log.getvalue())
