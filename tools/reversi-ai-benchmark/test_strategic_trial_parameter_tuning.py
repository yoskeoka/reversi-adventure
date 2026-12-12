"""Operator batch scheduling without launching production games."""

from contextlib import redirect_stderr
from functools import lru_cache
import io
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import strategic_parameter_tuning as batch


def result(standard_wins, xot_wins, exposure=1, interval=(0.51, 0.65)):
    return {
        "statistics": {
            "wins": standard_wins + xot_wins,
            "draws": 0,
            "point_interval_95": list(interval),
            "by_opening": {
                "standard": {"all": {"wins": standard_wins, "draws": 0}},
                "xot": {"all": {"wins": xot_wins, "draws": 0}},
            },
        },
        "observations": {
            "standard": {"baseline": {"selected_feature_nonzero_values": exposure}},
            "xot": {"baseline": {"selected_feature_nonzero_values": 0}},
        },
    }


class ParameterTuningTests(unittest.TestCase):
    def test_plan_baseline_digest(self):
        self.assertEqual(batch.benchmark.digest(batch.BASELINE), batch.BASELINE_SHA256)

    def test_selection_keeps_all_eligible_candidates(self):
        first = result(25, 26)
        second = result(26, 25)
        cards = [result(25, 25), first, result(24, 35), result(34, 24), result(31, 29, 0), second]
        self.assertEqual(batch.select_candidates(cards), [first, second])
        self.assertEqual(batch.select_candidates([cards[0]]), [])

    def test_confirmation_thresholds(self):
        for position, expected in [
            (result(25, 31), "advance-to-adoption-comparison"),
            (result(24, 35), "inconclusive"),
            (result(25, 31, interval=(0.5, 0.65)), "inconclusive"),
            (result(18, 19, interval=(0.25, 0.5)), "inconclusive"),
            (result(18, 19, interval=(0.25, 0.49)), "reject"),
        ]:
            self.assertEqual(batch.confirmation_decision(position), expected)

    def test_freezes_full_matrix_then_confirms_every_eligible_card(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "run"
            inputs = output / "inputs"
            inputs.mkdir(parents=True)
            cli = inputs / "cli"
            cli.touch(mode=0o755)
            baseline = Path(shutil.copy2(batch.BASELINE, inputs))
            xot = Path(shutil.copy2(batch.league.XOT, inputs))
            info = batch.trial.v2.sealed({
                "source_commit": batch.league.source_commit(),
                "files": {
                    name: batch.league.file_identity(path)
                    for name, path in (("baseline", baseline), ("xot", xot), ("cli", cli))
                },
            })
            verified = []
            names = [card[0] for card in batch.CARDS]

            def frozen_inputs(output_dir):
                batch.benchmark.atomic_write(output_dir / "inputs.json", info)
                return info

            def simulated_verification(card_dir, every):
                self.assertEqual(every, 16)
                self.assertEqual(len(list((output / "screen").glob("*/manifest.json"))), 22)
                manifest = batch.benchmark.read_canonical(card_dir / "manifest.json")
                if card_dir.parent.name == "confirmation":
                    self.assertEqual(verified[:22], names)
                    selection = batch.benchmark.read_canonical(output / "selection.json")
                    self.assertEqual(set(selection["selected"]), set(names))
                    self.assertEqual(manifest["block"], batch.trial.COEFFICIENT_CONFIRMATION)
                    self.assertEqual(manifest["inputs"]["candidate"]["sha256"], selection["selected"][card_dir.name])
                else:
                    self.assertEqual(manifest["block"], "tuning")
                    self.assertEqual(len(manifest["changes"]), 3)
                    if verified:
                        first = batch.benchmark.read_canonical(output / "screen" / names[0] / "manifest.json")
                        self.assertEqual(manifest["allocation"], first["allocation"])
                        self.assertEqual(manifest["settings"], first["settings"])
                verified.append(card_dir.name)
                summary = dict(result(25, 26), report_digest=manifest["digest"])
                for name in ("report.json", "verified-report.json"):
                    batch.benchmark.atomic_write(card_dir / name, summary)
                return summary

            oracle = batch.league.oracle
            with (
                patch.object(oracle, "legal_moves", lru_cache(maxsize=8192)(oracle.legal_moves)),
                patch.object(oracle, "apply_move", lru_cache(maxsize=8192)(oracle.apply_move)),
                patch.object(batch, "freeze_inputs", side_effect=frozen_inputs),
                patch.object(batch, "verified_card", side_effect=simulated_verification),
                patch.object(batch.trial, "select_allocation", lru_cache()(batch.trial.select_allocation)),
                patch.object(batch.trial.seats, "play_game", side_effect=AssertionError("unexpected game")),
                redirect_stderr(io.StringIO()),
            ):
                receipt = batch.run_batch(output, 16)
            self.assertEqual(verified, names * 2)
            self.assertEqual(receipt["games"], 4400)
            summary = batch.benchmark.read_canonical(Path(receipt["summary"]))
            self.assertEqual([entry["card"] for entry in summary["confirmations"]], names)
            self.assertTrue(all(entry["decision"] == "advance-to-adoption-comparison"
                                for entry in summary["confirmations"]))
            checksums = Path(receipt["sha256sums"]).read_text()
            self.assertIn("  selection.json\n", checksums)
            self.assertIn(f"  confirmation/{names[-1]}/verified-report.json\n", checksums)


if __name__ == "__main__":
    unittest.main()
