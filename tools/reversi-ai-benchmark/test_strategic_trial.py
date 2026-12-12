"""Paired scheduling, checkpoint, and progress contracts for a Strategic trial."""

from argparse import Namespace
from contextlib import ExitStack, redirect_stderr
from copy import deepcopy
from functools import lru_cache
import gzip
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import strategic_trial as trial
from test_strategic_ga import play_v2_fixture


class StrategicTrialTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(TemporaryDirectory()))
        self.cli = root / "cli"
        self.cli.touch(mode=0o755)
        self.baseline = trial.model.BASELINE
        self.candidate = root / "candidate.json"
        profile = json.loads(self.baseline.read_bytes())
        for row in profile["rows"][:3]:
            row["openness"] = 5
        self.candidate.write_text(json.dumps(profile))
        self.output = root / "card"
        self.progress = self.stack.enter_context(redirect_stderr(io.StringIO()))
        oracle = trial.league.oracle
        for name in ("legal_moves", "apply_move"):
            self.stack.enter_context(patch.object(oracle, name, lru_cache(maxsize=8192)(getattr(oracle, name))))

    def prepare(self, block="tuning"):
        return trial.prepare(Namespace(output=self.output, cli=self.cli, cli_source_commit=None,
                                       baseline=self.baseline, candidate=self.candidate,
                                       hypothesis="Opening openness", root_start=1, root_end=15,
                                       block=block, coefficient_evidence=None))

    def run_games(self, limit=None, every=1):
        return trial.run(Namespace(output=self.output, max_games=limit, progress_every=every))

    def test_openings_reserved_and_seeded_colors_share_inputs(self):
        self.assertEqual(self.prepare()["games"], 100)
        manifest, games, records = trial.load_card(self.output)
        self.assertTrue({"tools/reversi-ai-benchmark/strategic_trial_diagnostics.py",
                         "tools/reversi-ai-benchmark/strategic_trial_oracle.py"}
                        .issubset(manifest["producer"]["files"]))
        self.assertFalse(records)
        for black, white in zip(games[::2], games[1::2], strict=True):
            self.assertEqual((black["candidate_side"], white["candidate_side"]), ("B", "W"))
            self.assertEqual(black["selection"], white["selection"])
            self.assertEqual(black["opening"], white["opening"])
            self.assertEqual(black["seats"]["B"], white["seats"]["W"])
        starts = {name: {row["key"] for row in manifest["allocation"][name]} for name in manifest["allocation"]}
        standard = [game for game in games if game["opening"]["kind"] == "standard"]
        xot = [game for game in games if game["opening"]["kind"] == "xot"]
        self.assertEqual(len({game["opening"]["key"] for game in standard}), 1)
        self.assertEqual(len({game["pair_seed"] for game in standard}), 25)
        self.assertEqual(len({game["opening"]["key"] for game in xot}), 25)
        settings = trial.model.preset("measurement-v2")
        reserved = trial.model.select_openings(trial.league.XOT, settings)["judgment"]
        self.assertEqual(manifest["allocation"]["ga_judgment"], reserved[0] + reserved[1])
        self.assertTrue(starts["tuning"].isdisjoint(starts["confirmation"] | starts["ga_judgment"]))
        self.assertTrue(starts["confirmation"].isdisjoint(starts["ga_judgment"]))
        self.assertEqual(manifest["changes"], [
            {"phase": phase, "feature": "openness", "before": 0, "after": 5} for phase in range(1, 4)
        ])

    def test_legacy_manifest_verifies_offline_and_preserves_schedule(self):
        # Prepared and checkpointed at zero games by c4f93b298d1a, before the new block.
        source = Path(__file__).with_name("fixtures") / "strategic-trial-legacy-v1.json.gz"
        with gzip.open(source, "rt", encoding="utf-8") as stream:
            fixture = json.load(stream)
        legacy = fixture["manifest"]
        self.output.mkdir()
        for name, record in fixture.items():
            trial.benchmark.atomic_write(self.output / f"{name}.json", record)
        with patch.object(trial.seats, "play_game", side_effect=AssertionError("offline verification started CLI")):
            self.assertEqual(trial.verify(Namespace(output=self.output)), fixture["report"])

        self.output = self.output.with_name("fresh")
        self.prepare()
        fresh, _, _ = trial.load_card(self.output)
        self.assertEqual(fresh["allocation"], legacy["allocation"])
        schedule_fields = ("id", "opening", "candidate_side", "selection")
        for game, old in zip(fresh["games"], legacy["games"], strict=True):
            self.assertEqual([game[key] for key in schedule_fields], [old[key] for key in schedule_fields])

    def test_coefficient_confirmation_extends_allocation_with_disjoint_openings_and_seeds(self):
        manifests = {}
        for block in (*trial.LEGACY_BLOCKS, trial.COEFFICIENT_CONFIRMATION):
            self.output = self.output.with_name(block)
            self.assertEqual(self.prepare(block)["games"], 100)
            manifest, _, _ = trial.load_card(self.output)
            trial.verify_inputs(self.output, manifest)
            manifests[block] = manifest

        old = manifests["tuning"]["allocation"]
        self.assertEqual(manifests["confirmation"]["allocation"], old)
        new = manifests[trial.COEFFICIENT_CONFIRMATION]["allocation"]
        self.assertEqual(new, trial.select_allocation(trial.league.XOT, trial.COEFFICIENT_CONFIRMATION))
        self.assertEqual({group: new[group] for group in old}, old)
        self.assertEqual(set(new) - set(old), {trial.COEFFICIENT_CONFIRMATION})
        for field in ("line_id", "key"):
            old_keys = {row[field] for rows in old.values() for row in rows}
            new_keys = {row[field] for row in new[trial.COEFFICIENT_CONFIRMATION]}
            self.assertEqual(len(new_keys), 25)
            self.assertTrue(new_keys.isdisjoint(old_keys))
        seeds = [{game["pair_seed"] for game in manifest["games"] if game["opening"]["kind"] == "standard"}
                 for manifest in manifests.values()]
        self.assertEqual([len(group) for group in seeds], [25, 25, 25])
        self.assertEqual(len(set.union(*seeds)), 75)

        confirmation = manifests[trial.COEFFICIENT_CONFIRMATION]
        for tampered in ("missing-block", "overlapping-opening", "game-table"):
            with self.subTest(tampered=tampered):
                changed = deepcopy(trial.v2.unseal(confirmation))
                if tampered == "missing-block":
                    del changed["allocation"]["confirmation"]
                    error = "invalid trial opening allocation"
                elif tampered == "overlapping-opening":
                    changed["allocation"][trial.COEFFICIENT_CONFIRMATION][0] = old["tuning"][0]
                    error = "trial opening overlaps another block"
                else:
                    changed["games"][0]["candidate_side"] = "W"
                    error = "trial game table differs"
                with self.assertRaisesRegex(trial.benchmark.BenchmarkError, error):
                    trial.validate_manifest(trial.v2.sealed(changed))

    def test_pauses_resumes_and_replays_without_engine(self):
        self.stack.enter_context(patch.object(trial, "PAIRS", 2))
        self.prepare()
        play = self.stack.enter_context(patch.object(trial.seats, "play_game", side_effect=play_v2_fixture))
        first = self.run_games(3, every=2)
        self.assertEqual(first["stage"], "partial")
        self.assertEqual(first["statistics"]["saved_games"], 3)
        self.assertEqual(first["statistics"]["pairs"], 1)
        saved = {path: path.read_bytes() for path in (self.output / "games").glob("*.json")}
        self.assertEqual(trial.verify(Namespace(output=self.output)), first)
        self.assertEqual(play.call_count, 3)

        complete = self.run_games(every=2)
        self.assertEqual(complete["stage"], "completed")
        self.assertEqual(complete["statistics"]["saved_games"], 8)
        self.assertEqual(complete["statistics"]["point_rate"], 1.0)
        self.assertEqual(complete["statistics"]["point_interval_95"], [1.0, 1.0])
        self.assertEqual(complete["statistics"]["by_opening"]["standard"]["independent_openings"], 1)
        self.assertEqual(complete["statistics"]["by_opening"]["xot"]["independent_openings"], 2)
        observed = complete["observations"]
        self.assertEqual(observed["standard"]["candidate"]["target_placements"], 30)
        self.assertEqual(observed["xot"]["candidate"]["target_placements"], 14)
        self.assertEqual({path: path.read_bytes() for path in saved}, saved)
        self.assertEqual(play.call_count, 8)
        self.cli.unlink()
        self.assertEqual(trial.verify(Namespace(output=self.output)), complete)
        self.assertEqual(play.call_count, 8)

        lines = self.progress.getvalue().splitlines()
        self.assertEqual([line.split(" elapsed_seconds=")[0].removeprefix("progress strategic-trial stage=games ")
                          for line in lines], [
            "status=started done=0 total=8", "status=progress done=2 total=8", "status=paused done=3 total=8",
            "status=started done=3 total=8", "status=progress done=5 total=8",
            "status=progress done=7 total=8", "status=completed done=8 total=8",
        ])
        for line in lines:
            self.assertRegex(line, r" elapsed_seconds=\d+ elapsed=(?:\d+d\d\dh\d\dm\d\ds|\d+h\d\dm\d\ds|"
                                   r"\d+m\d\ds|\d+s)$")

    def test_changed_input_and_corrupt_board_are_rejected(self):
        self.prepare()
        manifest, _, _ = trial.load_card(self.output)
        with patch.object(trial.league, "source_identity",
                          return_value={"files": manifest["producer"]["files"], "sha256": "f" * 64}):
            with self.assertRaisesRegex(trial.benchmark.BenchmarkError, "implementation source changed"):
                trial.verify_inputs(self.output, manifest)
        with patch.object(trial.seats, "play_game", side_effect=play_v2_fixture):
            self.run_games(1)
        original = self.candidate.read_bytes()
        self.candidate.write_bytes(original + b"\n")
        with self.assertRaisesRegex(trial.benchmark.BenchmarkError, "candidate input changed"):
            self.run_games(1)
        path, = (self.output / "games").glob("*.json")
        record = trial.benchmark.read_canonical(path)
        record["steps"][0]["board"] = "." * 64
        trial.benchmark.atomic_write(path, record)
        with self.assertRaisesRegex(trial.benchmark.BenchmarkError, "decision state mismatch"):
            trial.verify(Namespace(output=self.output))

    def test_failed_attempt_is_recorded_but_does_not_count_as_saved(self):
        self.prepare()
        with patch.object(trial.seats, "play_game", side_effect=RuntimeError("seat could not finish")):
            with self.assertRaisesRegex(RuntimeError, "seat could not finish"):
                self.run_games(1)
        self.assertIn("status=failed done=0 total=100", self.progress.getvalue())
        self.assertFalse(list((self.output / "games").glob("*.json")))
        with patch.object(trial.seats, "play_game", side_effect=play_v2_fixture):
            result = self.run_games(1)
        self.assertEqual(result["statistics"]["saved_games"], 1)
        self.assertEqual(result["failures"], [
            {"game_id": "trial-candidate-baseline-standard-0-b", "error": "seat could not finish"},
        ])
        self.assertEqual(trial.verify(Namespace(output=self.output)), result)


if __name__ == "__main__":
    unittest.main()
