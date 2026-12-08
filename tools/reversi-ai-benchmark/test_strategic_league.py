import argparse
import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import strategic_league as league


def simulated_game(game):
    board, side = game["opening"]["board"], game["opening"]["side"]
    steps = []
    while True:
        legal = league.oracle.legal_moves(board, side)
        other = league.oracle.other(side)
        if not legal and not league.oracle.legal_moves(board, other):
            return steps
        identifier = f"{game['id']}-turn{len(steps)}"
        move = legal[0] if legal else "pass"
        outcome = "move" if legal else "pass"
        diagnostic = (f"search_diagnostic_v1\tposition_id={identifier}\telapsed_us=0\tnodes=0"
                      f"\texact=false\tscore=none\tcompleted_depth=0\toutcome={outcome}"
                      "\tcache_probes=0\tcache_hits=0\tcache_stores=0")
        steps.append({"id": identifier, "board": board, "side": side, "move": move,
                      "search": {"completed_depth": 0, "exact": False, "nodes": 0, "elapsed_us": 0,
                                 "diagnostic": diagnostic}, "decision_elapsed_ns": 0})
        if legal:
            board = league.oracle.apply_move(board, side, move)
        side = other


class LeagueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.args = league.parser().parse_args([
            "prepare", "--output", str(self.root / "run"), "--cli", sys.executable,
            "--profile", str(league.BASELINE), "--seed", "6600", "--tuning-count", "1", "--decision-count", "2",
            "--split", "tuning", "--comparison", "fixed",
        ])

    def prepare(self, output=None):
        if output is not None:
            self.args.output = output
        league.prepare(self.args)
        return league.benchmark.read_canonical(self.args.output / "manifest.json")

    def run_batch(self, output, limit=None):
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            result = league.run(argparse.Namespace(output=output, progress_every=3, max_games=limit))
        return result, stderr.getvalue()

    def test_profile_normalization_and_rejection(self):
        baseline = league.profile_identity(league.BASELINE)
        profile = copy.deepcopy(baseline["normalized"])
        profile["rows"].reverse()
        path = self.root / "weights.json"
        path.write_text(json.dumps(profile))
        reordered = league.profile_identity(path)
        self.assertNotEqual(baseline["sha256"], reordered["sha256"])
        self.assertEqual(baseline["normalized_sha256"], reordered["normalized_sha256"])
        profile["rows"][0]["parity"] = True
        with self.assertRaises(ValueError):
            league.profile_value(profile)
        path.write_text('{"version":1,"version":1,"rows":[]}')
        with self.assertRaisesRegex(RuntimeError, "duplicate JSON field"):
            league.profile_identity(path)

    def test_deterministic_selection_and_swapped_seats(self):
        self.args.transform = [2, 6, 7]
        manifest = self.prepare()
        again = self.prepare(self.root / "second")
        self.assertEqual(manifest, again)
        keys = {row["key"] for row in manifest["allocation"]}
        self.assertEqual(len(keys), 3)
        for black, white in zip(manifest["games"][::2], manifest["games"][1::2]):
            self.assertEqual(black["opening"], white["opening"])
            self.assertEqual(black["candidate_side"] + white["candidate_side"], "BW")
            self.assertEqual(black["seats"]["B"], white["seats"]["W"])
            self.assertEqual(black["seats"]["W"], white["seats"]["B"])
            if black["opening"]["kind"] == "xot":
                self.assertEqual(black["opening"]["key"], manifest["allocation"][0]["key"])
        duplicate = copy.deepcopy(manifest)
        duplicate["allocation"][1] = dict(duplicate["allocation"][0], split="decision")
        duplicate["digest"] = league.training.digest({k: v for k, v in duplicate.items() if k != "digest"})
        with self.assertRaisesRegex(RuntimeError, "symmetry overlap"):
            league.validate_manifest(duplicate)

    def test_decision_uses_the_predeclared_tuning_allocation(self):
        tuning = self.prepare()
        self.args.tuning_manifest = self.args.output / "manifest.json"
        self.args.split = "decision"
        decision = self.prepare(self.root / "decision")
        self.assertEqual(decision["tuning_manifest_digest"], tuning["digest"])
        self.assertEqual(decision["allocation"], tuning["allocation"])
        self.assertTrue(all(game["opening"]["split"] in ("reference", "decision") for game in decision["games"]))
        self.args.seed += 1
        with self.assertRaisesRegex(RuntimeError, "allocation differs"):
            self.prepare(self.root / "changed")

    def test_checkpoint_resume_verifies_previous_results_and_matches_continuous_run(self):
        first = self.args.output
        manifest = self.prepare()
        second = self.root / "continuous"
        self.prepare(second)
        with patch.object(league.seats, "play_game", side_effect=[simulated_game(manifest["games"][0]), RuntimeError("test interruption")]):
            with contextlib.redirect_stderr(io.StringIO()) as error:
                with self.assertRaisesRegex(RuntimeError, "interruption"):
                    self.run_batch_with_error(first)
            self.assertIn("stage=games status=failed done=1 total=12", error.getvalue())
        checkpoint = league.game_path(first, manifest["games"][0])
        original = checkpoint.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "incomplete league"):
            league.verify_output(first)
        with patch.object(league.seats, "play_game", side_effect=simulated_game) as play:
            resumed, progress = self.run_batch(first)
            self.assertEqual(play.call_count, len(manifest["games"]) - 1)
            uninterrupted, _ = self.run_batch(second)
        self.assertIn("stage=validate status=completed done=1 total=12", progress)
        self.assertIn("stage=report status=completed done=12 total=12", progress)
        self.assertEqual(checkpoint.read_bytes(), original)
        self.assertEqual(resumed, uninterrupted)
        self.assertEqual(league.verify_output(first), resumed)

        record = league.benchmark.read_canonical(checkpoint)
        record["steps"][0]["move"] = "a1"
        league.benchmark.atomic_write(checkpoint, record)
        with self.assertRaisesRegex(RuntimeError, "illegal move"):
            league.verify_output(first)

    def run_batch_with_error(self, output):
        league.run(argparse.Namespace(output=output, progress_every=1, max_games=None))

    def test_changed_input_and_missing_partner_are_rejected(self):
        profile = self.root / "profile.json"
        profile.write_bytes(league.BASELINE.read_bytes())
        self.args.profile = profile
        manifest = self.prepare()
        with patch.object(league.seats, "play_game", side_effect=simulated_game):
            self.run_batch(self.args.output, 3)
        league.game_path(self.args.output, manifest["games"][1]).unlink()
        with self.assertRaisesRegex(RuntimeError, "missing game in saved prefix"):
            league.read_games(self.args.output, manifest)
        profile.write_bytes(profile.read_bytes() + b"\n")
        with self.assertRaisesRegex(RuntimeError, "profile input changed"):
            league.verify_runtime(manifest)

    def test_other_process_cannot_run_or_verify_while_locked(self):
        self.prepare()
        with league.benchmark.exclusive_lock(self.args.output):
            for action in ("run", "verify"):
                with self.subTest(action=action):
                    child = subprocess.run([sys.executable, league.__file__, action, "--output", str(self.args.output)],
                                           capture_output=True, text=True, timeout=5)
                    self.assertEqual(child.returncode, 1)
                    self.assertIn("already locked", child.stderr)

    def test_elapsed_format(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), patch.object(league.time, "monotonic", side_effect=[0, 0.9, 60, 3600, 86400]):
            progress = league.Progress(1)
            for _ in range(4):
                progress.stage("games", "completed")
        self.assertEqual([line.rsplit("=", 1)[1] for line in stderr.getvalue().splitlines()],
                         ["0s", "1m00s", "1h00m00s", "1d00h00m00s"])


if __name__ == "__main__":
    unittest.main()
