"""Contract tests for the deterministic Strategic GA and its saved prefix."""

from argparse import Namespace
from contextlib import ExitStack, redirect_stderr
from functools import lru_cache
import io
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import strategic_ga as ga
import strategic_ga_report as statistics
import strategic_ga_tables as tables
import strategic_ga_v2 as v2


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


@lru_cache(maxsize=64)
def fixture_moves(board, side, winner):
    """Choose a reproducible legal transcript with the requested winning color."""
    rng = Random(f"{board}:{side}:{winner}")
    for _ in range(100):
        current, turn = board, side
        transcript = []
        while True:
            legal = sorted(oracle.legal_moves(current, turn))
            other = oracle.other(turn)
            if not legal and not oracle.legal_moves(current, other):
                break
            move = rng.choice(legal) if legal else "pass"
            transcript.append((current, turn, tuple(legal), move))
            if legal:
                current = oracle.apply_move(current, turn, move)
            turn = other
        if oracle.terminal_score(current, winner) > 0:
            return transcript
    raise AssertionError(f"fixture could not produce a win for {winner}")


def fixture_candidate_wins(game, passes_screen):
    if game["stage"] == "evolve":
        return game["candidate"] > game["opponent"]
    if game["stage"] == "screen":
        return passes_screen
    return True


def play_v2_fixture(game, passes_screen=True, max_steps=None):
    opening = game["opening"]
    side = game["candidate_side"]
    winner = side if fixture_candidate_wins(game, passes_screen) else oracle.other(side)
    moves = fixture_moves(opening["board"], opening["side"], winner)
    steps = []
    for index, (board, side, legal, expected) in enumerate(moves[:max_steps]):
        identifier = f"{game['id']}-turn{index}"
        seat = game["seats"][side]
        empty = board.count(".")
        exact = bool(legal) and empty <= seat["search_config"]["exact_solver_empty_squares"]
        depth = empty if exact else int(bool(legal))
        scores = [{"move": move, "value": 0 if move == expected else -2,
                   "completed_depth": depth, "exact": exact} for move in legal]
        search = {
            "schema_version": 2, "score_contract": "winner-empty-v1",
            "position_id": identifier, "board": board, "side": side, "config_id": "project-ai-advisor-v2:fixture",
            "outcome": "move" if legal else "pass",
            "completed_depth": depth, "exact": exact, "nodes": int(bool(legal)), "elapsed_us": 0,
            "scores": scores, "selected_move": expected if legal else None, "feature_trace": None,
        }
        if ga.seats.FEATURE_TRACE in seat["argv"]:
            search["feature_trace"] = {
                **{key: search[key] for key in ("position_id", "outcome", "completed_depth", "nodes", "exact")},
                "selected": search["selected_move"], "score": 0 if legal else None, "board_features": None,
                "comparison_complete": bool(scores),
                "candidates": [{**row, "base_value": row["value"], "adjustment": 0,
                                "features": {"phase": 1, "terms": [], "total": 0}} for row in scores],
            }
        move, selection = ga.seats.select_v2_move(search, legal, game["selection"], side, 60 - empty)
        if move != expected:
            raise AssertionError(f"fixture move {expected} differs from near-best selection {move}")
        steps.append({"id": identifier, "board": board, "side": side, "move": move, "search": search,
                      "selection": selection, "decision_elapsed_ns": 0})
    return steps


class StrategicGAV2LifecycleTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        self.stderr = stack.enter_context(redirect_stderr(io.StringIO()))
        self.cli = self.root / "cli"
        self.cli.touch(mode=0o755)
        self.receipt = self.root / "runtime.json"
        self.receipt.touch()
        fake_oracle = {"binary": league.file_identity(self.cli), "working_directory": str(self.root),
                       "receipt": league.file_identity(self.receipt)}
        stack.enter_context(patch.object(ga.seats, "oracle_identity", return_value=fake_oracle))
        stack.enter_context(patch.object(oracle, "legal_moves", lru_cache(maxsize=8192)(oracle.legal_moves)))
        stack.enter_context(patch.object(oracle, "apply_move", lru_cache(maxsize=8192)(oracle.apply_move)))
        stack.enter_context(patch.object(ga.seats, "play_game", new=play_v2_fixture))

    def short_games(self, passes_screen=True):
        """Use a single real selection and a known result for long schedule fixtures."""
        def play(game):
            return play_v2_fixture(game, passes_screen=passes_screen, max_steps=1)

        def replay(game, steps, *, verify_step=None):
            self.assertEqual(steps, play(game))
            step = steps[0]
            verify_step(game, step, step["board"], step["side"], step["id"])
            return {"candidate_result": "W" if fixture_candidate_wins(game, passes_screen) else "L"}

        stack = ExitStack()
        stack.enter_context(patch.object(ga.seats, "play_game", new=play))
        stack.enter_context(patch.object(v2.report, "replay_game", new=replay))
        return stack

    def prepare(self, name, target_generation=None, **inputs):
        output = self.root / name
        v2.prepare(Namespace(output=output, cli=self.cli, cli_source_commit=None,
                             oracle_runtime_receipt=self.receipt, preset="smoke-v2",
                             target_generation=target_generation, **inputs))
        return output

    @staticmethod
    def read(path):
        return ga.benchmark.read_canonical(path)

    def run_until_target(self, output):
        result = v2.process(output, "run")
        while result["stage"] == "midpoint":
            result = v2.process(output, "run")
        self.assertEqual(result["stage"], "completed")
        return result

    def test_bounded_run_resume_and_offline_validation(self):
        output = self.prepare("smoke")
        self.assertEqual(v2.process(output, "run", max_games=1, progress_every=1)["done"], 1)
        first, = (output / "games").glob("*.json")
        saved = first.read_bytes()
        self.assertIn("done=1 total=56 elapsed_seconds=", self.stderr.getvalue())
        self.assertNotIn("stage=run status=completed", self.stderr.getvalue())
        self.assertEqual(v2.process(output)["run"]["done"], 1)
        self.assertFalse((output / "midpoint.json").exists())
        self.assertEqual(self.run_until_target(output)["done"], 56)
        self.assertEqual(first.read_bytes(), saved)
        self.assertEqual(v2.process(output)["run"]["stage"], "completed")

        tampered = self.read(first)
        tampered["steps"][0]["selection"]["reason"] = "mixed"
        # A new digest alone cannot make an invalid decision replay.
        body = {key: value for key, value in tampered.items() if key not in ("digest", "manifest_digest")}
        tampered["digest"] = v2.report.value_digest(body)
        ga.benchmark.atomic_write(first, tampered)
        with self.assertRaisesRegex(BENCHMARK_ERROR, "decision differs from replay"):
            v2.process(output)
        first.unlink()
        with self.assertRaisesRegex(BENCHMARK_ERROR, "missing predecessor"):
            v2.process(output)
        first.write_bytes(saved)
        self.cli.write_text("changed")
        with self.assertRaisesRegex(BENCHMARK_ERROR, "cli input changed"):
            v2.process(output, "run")

    def test_constrained_run_freezes_start_ranges_and_report_through_extension(self):
        start = self.root / "start.json"
        original = json.loads(v2.model.BASELINE.read_bytes())
        original["rows"][0]["openness"] = 5
        start.write_text(json.dumps(original))
        report_path = self.root / "trial-report.json"
        report_path.write_text("{}")
        constraints = self.root / "constraints.json"
        cells = [{"phase": 1, "feature": "openness", "min": 1, "max": 9}]
        constraints.write_text(json.dumps({"cells": cells, "trial_reports": [report_path.name]}))

        output = self.prepare("constrained", start_profile=start, constraints=constraints)
        manifest = self.read(output / "manifest.json")
        identity = manifest["inputs"]["constraints"]
        self.assertEqual(identity["cells"], cells)
        self.assertEqual(identity["trial_reports"], [league.file_identity(report_path)])
        self.assertEqual(manifest["inputs"]["baseline"]["normalized"], original)
        self.assertEqual(manifest["openings"], v2.model.select_openings(league.XOT, manifest["settings"]))

        with self.short_games():
            self.assertEqual(v2.process(output, "run", max_games=1)["done"], 1)
            self.assertEqual(self.run_until_target(output)["done"], 56)
            v2.process(output, "extend", target_generation=3)
            self.run_until_target(output)
            self.assertEqual(v2.process(output)["targets"], [2, 3])
        for path in (output / "profiles").glob("*.json"):
            profile = self.read(path)
            self.assertIn(profile["rows"][0]["openness"], range(1, 10))
            profile["rows"][0]["openness"] = 5
            self.assertEqual(profile, original)
        report_path.write_text('{"changed":true}')
        with self.assertRaisesRegex(BENCHMARK_ERROR, "referenced trial reports changed"):
            v2.process(output)

    def test_target_five_completes_and_extension_crosses_midpoint_once(self):
        self.addCleanup(self.short_games().close)
        direct = self.prepare("target-five", 5)
        self.assertEqual(v2.process(direct, "run")["stage"], "completed")
        self.assertTrue((direct / "midpoint.json").is_file())
        self.assertFalse((direct / "targets/6.json").exists())

        extended = self.prepare("extended")
        self.run_until_target(extended)
        self.assertFalse((extended / "midpoint.json").exists())
        manifest = (extended / "manifest.json").read_bytes()
        self.assertEqual(v2.process(extended, "extend", target_generation=6)["stage"], "extended")
        result = v2.process(extended, "run")
        self.assertEqual(result["stage"], "midpoint")
        self.assertIn("report=midpoint.json", self.stderr.getvalue())
        self.assertEqual(result["done"], v2.model.game_budget(v2.model.preset("smoke-v2"), 5)["run"])
        checkpoint = extended / "midpoint.json"
        midpoint = checkpoint.read_bytes()
        self.assertEqual(v2.process(extended, "run")["stage"], "completed")
        self.assertEqual(checkpoint.read_bytes(), midpoint)
        self.assertEqual((extended / "manifest.json").read_bytes(), manifest)

    def test_extension_matches_direct_run_and_screen_does_not_drive_evolution(self):
        self.addCleanup(self.short_games().close)
        settings = {**v2.model.preset("smoke-v2"), "population": 3}
        small_population = patch.object(v2.model, "preset", return_value=settings)
        small_population.start()
        self.addCleanup(small_population.stop)
        extended = self.prepare("extended", 10)
        self.assertEqual(v2.process(extended, "run")["stage"], "midpoint")
        self.run_until_target(extended)
        first_games = {path.name: ga.benchmark.digest(path) for path in (extended / "games").glob("*.json")}
        self.assertEqual(v2.process(extended, "extend", target_generation=15)["stage"], "extended")
        self.run_until_target(extended)
        self.assertEqual({name: ga.benchmark.digest(extended / "games" / name) for name in first_games}, first_games)

        direct = self.prepare("direct", 15)
        self.run_until_target(direct)
        self.assertEqual(sorted(path.name for path in (direct / "games").glob("*.json")),
                         sorted(path.name for path in (extended / "games").glob("*.json")))
        for folder in ("profiles", "generations"):
            paths = sorted((direct / folder).glob("*.json"))
            self.assertEqual([path.name for path in paths],
                             sorted(path.name for path in (extended / folder).glob("*.json")))
            for path in paths:
                actual = self.read(extended / folder / path.name)
                expected = self.read(path)
                if folder == "generations":
                    # The remaining play projection covers assignments, values and moves without timing.
                    for record in (actual, expected):
                        record.pop("digest")
                        record.pop("game_digests")
                self.assertEqual(actual, expected)
        self.assertEqual((extended / "targets/15.json").read_bytes(), (direct / "targets/15.json").read_bytes())
        screens = [self.read(path)["game"]["generation"] for path in (direct / "games").glob("screen-*.json")]
        self.assertEqual(sorted(screens), [2] * 4 + [5] * 4 + [10] * 4 + [15] * 4)

        failed_screen = self.prepare("failed-screen")
        with self.short_games(passes_screen=False):
            self.run_until_target(failed_screen)
            self.assertEqual(v2.process(failed_screen, "judge")["stage"], "no-candidate")
            self.assertFalse((failed_screen / "judgments").exists())
            v2.process(failed_screen, "extend", target_generation=3)
            self.run_until_target(failed_screen)
        milestone = self.read(failed_screen / "milestones/2.json")
        self.assertIsNone(milestone["candidate"])
        self.assertEqual(milestone["selection_status"], "no-candidate-passed-screen")
        for path in (failed_screen / "profiles").glob("*.json"):
            self.assertEqual(path.read_bytes(), (direct / "profiles" / path.name).read_bytes())

    def test_judgment_completes_and_reuses_same_candidate_after_extension(self):
        self.addCleanup(self.short_games().close)
        output = self.prepare("judge")
        evidence = {"fixture": "Oracle scoring is covered by the league tests"}

        def reference_diagnostic(manifest, identity, path, files, execute):
            return evidence if files.derived(path, evidence, execute) else None

        def prefer_elites(population, points):
            return [individual["slot"] for individual in population]

        with patch.object(v2.model, "rank_population", new=prefer_elites), \
                patch.object(v2, "reference_diagnostic", new=reference_diagnostic):
            self.run_until_target(output)
            self.assertEqual(v2.process(output, "judge", max_games=1)["done"], 1)
            self.assertEqual(v2.process(output)["judgments"][0]["decision"]["status"], "incomplete")
            judgment = v2.process(output, "judge")
            self.assertEqual((judgment["stage"], judgment["done"]), ("completed", 8))
            self.assertEqual(judgment["decision"]["status"], "eligible")
            self.assertEqual(v2.process(output)["judgments"][0]["decision"], judgment["decision"])

            v2.process(output, "extend", target_generation=5)
            self.run_until_target(output)
            reused = v2.process(output, "judge")
            self.assertEqual(reused["requested_generation"], 5)
            self.assertEqual(reused["target_generation"], 2)
            self.assertEqual(reused["block"], 1)
            self.assertEqual(reused["decision"], judgment["decision"])
            self.assertFalse((output / "judgments/2").exists())

    def test_judgment_reservations_survive_extensions_and_exhaustion(self):
        self.addCleanup(self.short_games().close)
        output = self.prepare("decisions")
        self.run_until_target(output)
        v2.process(output, "judge", max_games=1)
        first = output / "judgments/1/reservation.json"
        first_reservation = first.read_bytes()

        v2.process(output, "extend", target_generation=5)
        self.run_until_target(output)
        v2.process(output, "judge", max_games=1)
        second = output / "judgments/2/reservation.json"
        second_reservation = second.read_bytes()
        self.assertEqual(v2.process(output, "judge", target_generation=2, max_games=1)["done"], 2)

        v2.process(output, "extend", target_generation=10)
        self.run_until_target(output)
        with self.assertRaisesRegex(BENCHMARK_ERROR, "(?i)block"):
            v2.process(output, "judge", max_games=1)
        self.assertEqual(first.read_bytes(), first_reservation)
        self.assertEqual(second.read_bytes(), second_reservation)
        self.assertFalse((output / "judgments/3").exists())
        self.assertEqual(len(v2.process(output)["judgments"]), 2)


if __name__ == "__main__":
    unittest.main()
