"""Contract tests for the deterministic Strategic GA and its saved prefix."""

from argparse import Namespace
from contextlib import redirect_stderr
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import strategic_ga as ga
import strategic_ga_report as statistics
import strategic_ga_tables as tables


league = ga.league
oracle = league.oracle
BENCHMARK_ERROR = ga.benchmark.BenchmarkError


def play_first_legal(game):
    opening = game["opening"]
    board, side = opening["board"], opening["side"]
    steps = []
    while True:
        legal = oracle.legal_moves(board, side)
        other = oracle.other(side)
        if not legal and not oracle.legal_moves(board, other):
            return steps
        move = min(legal) if legal else "pass"
        identifier = f"{game['id']}-turn{len(steps)}"
        search = ga.seats.empty_search()
        seat = game["seats"][side]
        if seat["kind"] == "cli":
            outcome = "move" if legal else "pass"
            diagnostic = (f"search_diagnostic_v1\tposition_id={identifier}\telapsed_us=0\tnodes=0"
                          f"\texact=false\tscore=none\tcompleted_depth=0\toutcome={outcome}"
                          "\tcache_probes=0\tcache_hits=0\tcache_stores=0")
            search.update(completed_depth=0, exact=False, nodes=0, elapsed_us=0, diagnostic=diagnostic)
        elapsed = None if seat["kind"] == "oracle" and not legal else 0
        steps.append({"id": identifier, "board": board, "side": side, "move": move,
                      "search": search, "decision_elapsed_ns": elapsed})
        if legal:
            board = oracle.apply_move(board, side, move)
        side = other


class StrategicGATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.smoke = tables.preset("smoke")
        cls.openings = tables.select_openings(league.XOT, cls.smoke)
        cls.frames = tables.game_frames(cls.smoke, cls.openings)
        cls.baseline = league.profile_identity(league.BASELINE)["normalized"]

    def test_populations_are_deterministic_and_respect_mutation_windows(self):
        first = tables.initial_population(self.baseline, self.smoke, 6701)
        self.assertEqual(len(first), 6)
        self.assertEqual(first[3]["normalized_sha256"],
                         "dd43fb2d0e309073cb6a47c5f6f4db7d7f6aff67d11d26e7caedcb2198684424")
        self.assertEqual(len(first[1]["origin"]["changes"]), 32)
        self.assertEqual(len(first[2]["origin"]["changes"]), 64)
        slots = [item["slot"] for item in first]
        ranking = tables.rank_population(first, dict.fromkeys(slots, 0))
        second = tables.next_population(first, ranking, self.smoke, 6701, 2)
        self.assertEqual(second, tables.next_population(first, ranking, self.smoke, 6701, 2))
        identities = {item["slot"]: item["normalized_sha256"] for item in first}
        for item, elite in zip(second[:2], ranking[:2]):
            self.assertEqual(item["normalized_sha256"], identities[elite])
        for item in first[3:] + second[2:]:
            self.assertEqual(league.profile_value(item["profile"]), item["profile"])
            mutations = item["origin"]["mutations"]
            cells = {(change["move"], change["feature"]) for change in mutations}
            self.assertEqual(len(cells), 24)
            self.assertLessEqual(cells, set(tables.MUTATION_CELLS))
            self.assertTrue(all(0 < abs(change["delta"]) <= tables.MUTATION_DELTAS[change["feature"]]
                                for change in mutations))
            for row in item["profile"]["rows"]:
                if row["move"] <= 8:
                    self.assertEqual(row, self.baseline["rows"][row["move"] - 1])
                if row["move"] <= 47:
                    self.assertEqual(row["piece_count"], 1)
        for feature in league.FEATURES:
            changes = tables.profile_diff(self.baseline, tables.ablate(self.baseline, feature))
            self.assertEqual(len(changes), 60)
            self.assertTrue(all(item["feature"] == feature and item["after"] == 0 for item in changes))
        tied = [{"slot": slot, "normalized_sha256": "duplicate"} for slot in slots]
        self.assertEqual(tables.rank_population(tied, dict.fromkeys(slots, 0)), slots)

    def test_frozen_measurement_table_and_opening_separation(self):
        settings = tables.preset("measurement")
        openings = tables.select_openings(league.XOT, settings)
        games = tables.game_frames(settings, openings)
        self.assertEqual({stage: sum(game["stage"] == stage for game in games)
                          for stage in ("evolve", "shortlist", "select", "decision", "ablation")},
                         {"evolve": 4608, "shortlist": 768, "select": 384,
                          "decision": 4128, "ablation": 384})
        self.assertEqual(len({game["id"] for game in games}), 10272)
        for a, b in zip(games[::2], games[1::2]):
            self.assertEqual(a["opening"], b["opening"])
            self.assertEqual((a["candidate_side"], b["candidate_side"]), ("B", "W"))
        for seed in settings["seeds"]:
            self.assertEqual(sum(game["seed"] == seed and game["method"] == "a"
                                 and game["stage"] == "shortlist" for game in games), 192)
            self.assertEqual(sum(game["seed"] == seed and game["method"] == "b"
                                 and game["stage"] == "shortlist" for game in games), 192)
        invalid = {**openings, "evolve": [dict(openings["decision"][0], split="tuning"),
                                        *openings["evolve"][1:]]}
        with self.assertRaisesRegex(BENCHMARK_ERROR, "symmetry overlap"):
            tables.validate_openings(invalid, settings)

    def test_paired_decision_and_standard_separation(self):
        games = [game for game in self.frames if game["stage"] == "decision"]
        records = {}
        for game in games:
            if game["candidate"] == "baseline" or game["opening"]["kind"] == "standard":
                result = "L"
            else:
                result = "D" if game["candidate_side"] == "W" else "W"
            records[game["id"]] = {"result": {"candidate_result": result}, "steps": []}
        decision = statistics.decision(games, records, statistics.THRESHOLDS)
        self.assertEqual(decision["status"], "eligible")
        self.assertEqual(decision["point_checks"]["fixed_strategic"]["point_rate"], .75)
        self.assertEqual(decision["practical_paired"]["novice"]["interval_95"], [.75, .75])
        standard = [row for row in decision["statistics"] if row["opening"] == "standard"]
        self.assertTrue(all(row["point_rate"] == 0 for row in standard))
        self.assertTrue(all(row["point_interval_95"] is None for row in standard))
        del records[games[0]["id"]]
        self.assertEqual(statistics.decision(games, records, statistics.THRESHOLDS)["status"], "incomplete")
        self.assertEqual(statistics._lower_check([.5, .6], .5, strict=True)["status"], "inconclusive")
        self.assertEqual(statistics._lower_check([-.2, -.11], -.1)["status"], "unmet")
        self.assertEqual(statistics._lower_check([-.1, .2], -.1)["status"], "met")

    def test_checkpoint_resume_and_tamper_rejection(self):
        with TemporaryDirectory() as temp, redirect_stderr(io.StringIO()):
            root = Path(temp)
            cli = root / "cli"
            cli.touch(mode=0o755)
            output = root / "run"
            receipt = root / "receipt"
            receipt.touch()
            fake_oracle = {"binary": {"path": str(cli)}, "working_directory": str(root),
                           "receipt": {"path": str(receipt)}}
            args = Namespace(output=output, cli=cli, cli_source_commit=None,
                             oracle_runtime_receipt=receipt, preset="smoke")
            with patch.object(ga.seats, "oracle_identity", return_value=fake_oracle), \
                    patch.object(ga.seats, "play_game", side_effect=play_first_legal):
                ga.prepare(args)
                self.assertEqual(ga.process(output, ga.Progress(16), 1)["done"], 1)
                first = next((output / "games").glob("*.json"))
                saved_game = first.read_bytes()
                self.assertEqual(ga.process(output, ga.Progress(16), 35)["done"], 36)
                self.assertEqual(first.read_bytes(), saved_game)
                self.assertFalse((output / "generations/s6701-g1.json").exists())
                self.assertEqual(ga.process(output, ga.Progress(16), 1)["done"], 37)
                self.assertTrue((output / "generations/s6701-g1.json").is_file())

                with self.assertRaisesRegex(BENCHMARK_ERROR, "incomplete"):
                    ga.process(output)
                manifest_path = output / "manifest.json"
                saved_manifest = ga.benchmark.read_canonical(manifest_path)
                body = {key: value for key, value in saved_manifest.items() if key != "digest"}
                body["settings"] = dict(body["settings"], seeds=[6799])
                ga.benchmark.atomic_write(manifest_path, ga.sealed(body))
                with self.assertRaisesRegex(BENCHMARK_ERROR, "settings"):
                    ga.process(output)
                ga.benchmark.atomic_write(manifest_path, saved_manifest)
                profile_path = output / "profiles/s6701-g1-i1.json"
                profile = ga.benchmark.read_canonical(profile_path)
                original = profile_path.read_bytes()
                profile["rows"][0]["mobility"] += 1
                ga.benchmark.atomic_write(profile_path, profile)
                with self.assertRaisesRegex(BENCHMARK_ERROR, "profile"):
                    ga.process(output)
                profile_path.write_bytes(original)
                record = ga.benchmark.read_canonical(first)
                record["game"]["candidate_side"] = oracle.other(record["game"]["candidate_side"])
                ga.benchmark.atomic_write(first, record)
                with self.assertRaisesRegex(BENCHMARK_ERROR, "game identity"):
                    ga.process(output)
                first.unlink()
                with self.assertRaisesRegex(BENCHMARK_ERROR, "missing checkpoint"):
                    ga.process(output)
                with ga.benchmark.exclusive_lock(output):
                    with self.assertRaisesRegex(BENCHMARK_ERROR, "locked"):
                        ga.process(output)
                cli.write_text("input changed")
                with self.assertRaisesRegex(BENCHMARK_ERROR, "cli input changed"):
                    ga.process(output, ga.Progress(16), 1)


if __name__ == "__main__":
    unittest.main()
