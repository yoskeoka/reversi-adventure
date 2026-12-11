"""Deterministic profile, schedule, and statistical fixtures for Strategic GA v2."""

from copy import deepcopy
import json
import unittest

import strategic_ga_v2_model as model
from strategic_ga_tables import slot_id

league = model.league


def results(frames, choose):
    return {game["id"]: {"result": {"candidate_result": choose(game)}} for game in frames}


class PopulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = model.profile_value(json.loads(model.BASELINE.read_bytes()))
        cls.settings = model.preset("smoke-v2")

    def test_generation_rng_and_consumer_order(self):
        first = model.generation_population(self.baseline, self.settings, 6901, 1)
        first["ranking"] = [row["slot"] for row in first["population"]]
        self.assertEqual(first["population"][0]["normalized_sha256"],
                         "7fe2c0434a569afa5fd25264e8e4c193a8031f3730584d29e23e2473fc82bec0")
        self.assertEqual(first["population"][0]["origin"]["mutations"][0], {
            "phase": 5, "feature": "potential_mobility", "before": 0, "after": -3, "delta": -3,
        })
        second = model.generation_population(self.baseline, self.settings, 6901, 2, first)
        self.assertEqual(second["rng_key"], first["next_rng_key"])
        self.assertEqual(league.training.digest(second["rng_state"]),
                         "a881713372eb252059d242f976ba45faa6deed4b483325aabfd24ce4db0f0768")
        self.assertEqual(second["population"][2]["normalized_sha256"],
                         "eeec7d7683c24e0583d1b592aa85374c26653d24dfd347b80facd1e7881302b1")
        self.assertEqual(second["population"][2]["origin"]["parents"], ["s6901-g1-i2", "s6901-g1-i1"])
        for parent, elite in zip(first["population"][:2], second["population"][:2], strict=True):
            self.assertEqual(parent["normalized_sha256"], elite["normalized_sha256"])

    def test_full_cell_eligibility_uniqueness_and_saturation(self):
        settings = model.preset("measurement-v2")
        baseline = {"version": 2, "rows": [
            {"phase": row["phase"], **{name: -10000 if row["phase"] % 2 else 10000
                                     for name in model.FEATURES}}
            for row in self.baseline["rows"]
        ]}
        mutations = set()
        for seed in range(6901, 6925):
            result = model.generation_population(baseline, settings, seed, 1)
            self.assertEqual(len({row["normalized_sha256"] for row in result["population"]}), 8)
            for individual in result["population"]:
                model.profile_value(individual["profile"])
                changes = individual["origin"]["mutations"]
                self.assertEqual(len({(row["phase"], row["feature"]) for row in changes}), 24)
                for row in changes:
                    mutations.add((row["phase"], row["feature"]))
                    self.assertIn(abs(row["delta"]), range(1, model.MUTATION_WIDTHS[row["feature"]] + 1))
                    self.assertEqual(row["after"], max(-10_000, min(10_000, row["before"] + row["delta"])))
        self.assertEqual(mutations, set(model.CELLS))

    def test_constraint_limits_hold_through_mutation_and_crossover(self):
        start = deepcopy(self.baseline)
        start["rows"][0]["openness"] = 5
        start["rows"][1]["openness"] = 5
        cells = [{"phase": phase, "feature": "openness", "min": 3, "max": 7}
                 for phase in (2, 1)]
        limits = model.constraint_limits(cells, start)
        self.assertEqual(list(limits), [(1, "openness"), (2, "openness")])
        previous = None
        for generation in range(1, 4):
            current = model.generation_population(start, self.settings, 6901, generation,
                                                  previous, limits)
            current["ranking"] = [item["slot"] for item in current["population"]]
            for item in current["population"]:
                for phase, feature in model.CELLS:
                    value = item["profile"]["rows"][phase - 1][feature]
                    if (phase, feature) in limits:
                        self.assertIn(value, range(3, 8))
                    else:
                        self.assertEqual(value, start["rows"][phase - 1][feature])
                if item["origin"]["kind"] != "elite":
                    self.assertEqual(len(item["origin"]["mutations"]), 2)
            previous = current

    def test_invalid_and_exhausted_constraints_are_diagnosed(self):
        cell = {"phase": 1, "feature": "openness", "min": 0, "max": 1}
        for cells, message in (
            ([cell, cell], "duplicate constraint"),
            ([{**cell, "min": 1, "max": 2}], "start value outside"),
            ([{**cell, "feature": "missing"}], "unknown constraint feature"),
            ([{**cell, "phase": 13}], "constraint phase"),
            ([{**cell, "max": 0}], "constraint max"),
        ):
            with self.subTest(cells=cells), self.assertRaisesRegex((RuntimeError, ValueError), message):
                model.constraint_limits(cells, self.baseline)
        limits = model.constraint_limits([cell], self.baseline)
        with self.assertRaisesRegex(RuntimeError, "no unique profile after 100 attempts"):
            model.generation_population(self.baseline, self.settings, 6901, 1, limits=limits)

    def test_explicit_ranking_tie_breaks(self):
        population = [
            {"slot": "s1-g1-i10", "normalized_sha256": "a"},
            {"slot": "s1-g1-i2", "normalized_sha256": "a"},
            {"slot": "s1-g1-i1", "normalized_sha256": "b"},
            {"slot": "s1-g1-i3", "normalized_sha256": "c"},
        ]
        self.assertEqual(model.rank_population(population, {
            "s1-g1-i1": 2, "s1-g1-i2": 2, "s1-g1-i3": 3, "s1-g1-i10": 2,
        }), ["s1-g1-i3", "s1-g1-i2", "s1-g1-i10", "s1-g1-i1"])


class ScheduleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.settings = model.preset("measurement-v2")
        cls.groups = model.select_openings(league.XOT, cls.settings)

    def test_allocation_and_overlap(self):
        model.validate_openings(self.groups, self.settings)
        self.assertEqual([len(block) for block in self.groups["judgment"]], [256, 256])
        starts = [*self.groups["tuning"], *self.groups["comparison"], *sum(self.groups["judgment"], [])]
        self.assertEqual(len(starts), 560)
        self.assertEqual(len({start["line_id"] for start in starts}), 560)
        self.assertEqual(len({start["key"] for start in starts}), 560)
        overlap = deepcopy(self.groups)
        opening = overlap["tuning"][0]
        overlap["comparison"][0] = dict(opening, line_id=999999)
        with self.assertRaisesRegex(league.benchmark.BenchmarkError, "symmetry overlap"):
            model.validate_openings(overlap, self.settings)

    def test_frame_replication_seeds_and_budgets(self):
        seed = 6901
        frames = []
        for generation in range(1, 16):
            frames.extend(model.evolve_frames(self.settings, self.groups, seed, generation))
            frames.extend(model.comparison_frames(
                self.settings, self.groups, seed, generation, slot_id(seed, generation, 1),
                slot_id(seed, generation - 1, 1), slot_id(seed, 1, 1),
            ))
        for target, expected in ((5, 3264), (10, 6912), (15, 10560)):
            self.assertEqual(model.game_budget(self.settings, target)["run"], expected)
            self.assertEqual(len([row for row in frames if row["generation"] <= target]) * 2, expected)
        self.assertEqual(model.game_budget(self.settings, 10)["total"], 7936)
        self.assertEqual(model.game_budget(model.preset("smoke-v2"), 2)["total"], 64)
        self.assertEqual(len(frames), len({row["id"] for row in frames}))
        tuning = frames[:224]
        self.assertEqual(len({row["pair_seed"] for row in tuning}), 4)
        for left, right in zip(tuning[::2], tuning[1::2], strict=True):
            self.assertEqual((left["candidate_side"], right["candidate_side"]), ("B", "W"))
            self.assertEqual(left["selection"], right["selection"])
            self.assertEqual(left["opening"], right["opening"])
        later = model.evolve_frames(self.settings, self.groups, seed, 17)
        self.assertEqual(tuning[2]["opening"], later[2]["opening"])
        self.assertNotEqual(tuning[2]["pair_seed"], later[2]["pair_seed"])
        first = model.judge_frames(self.groups, 0, "candidate", seed, 10)
        second = model.judge_frames(self.groups, 1, "candidate", seed, 15)
        pair_seeds = {row["pair_seed"] for row in frames}
        self.assertTrue(pair_seeds.isdisjoint(row["pair_seed"] for row in first + second))
        self.assertTrue({row["pair_seed"] for row in first}.isdisjoint(row["pair_seed"] for row in second))


class StatisticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.settings = model.preset("smoke-v2")
        cls.groups = model.select_openings(league.XOT, cls.settings)
        cls.frames = model.judge_frames(cls.groups, 0, "candidate", 6901, 2)

    def test_stratified_report_and_adoption_boundaries(self):
        records = results(self.frames, lambda frame: "W" if frame["opening"]["kind"] == "standard" else "D")
        summary = model.performance(self.frames, records, model.JUDGMENT_SEED)
        self.assertEqual(summary["point_rate"], 0.75)
        self.assertEqual(summary["point_interval_95"], [0.75, 0.75])
        self.assertEqual(summary["by_opening"]["standard"]["independent_openings"], 1)
        self.assertEqual(summary["by_opening"]["standard"]["seed_count"], 2)
        self.assertEqual(summary["by_opening"]["xot"]["independent_openings"], 2)
        self.assertEqual(model.decision(summary)["status"], "eligible")
        threshold = deepcopy(summary)
        threshold["point_rate"] = 0.55
        threshold["point_interval_95"] = [0.5, 0.55]
        self.assertEqual(model.decision(threshold)["status"], "inconclusive")
        threshold["point_interval_95"] = [0.5, 0.549]
        self.assertEqual(model.decision(threshold)["status"], "unmet")
        del records[self.frames[0]["id"]]
        partial = model.performance(self.frames, records, model.JUDGMENT_SEED)
        self.assertEqual((partial["saved_games"], partial["completed_games"]), (7, 6))
        self.assertEqual(model.decision(partial)["status"], "incomplete")

    def test_screening_orders_candidates_by_score_digest_and_seed(self):
        def candidate(seed, digest, rate, complete=True):
            return {"seed": seed, "normalized_sha256": digest, "performance": {
                "point_rate": rate, "completed_games": 64 if complete else 62, "expected_games": 64,
            }}

        first = candidate(6901, "a", 0.5)
        later = candidate(6902, "a", 0.5)
        higher = candidate(6902, "b", 0.6)
        inferior_digest = candidate(6901, "b", 0.5)
        below_threshold = candidate(6901, "zero", 0.49)
        missing = candidate(6901, "zero", 0.9, complete=False)
        self.assertEqual(model.select_challenger([later, first, higher, missing]), higher)
        self.assertEqual(model.select_challenger([inferior_digest, later, first]), first)
        self.assertIsNone(model.select_challenger([below_threshold, missing]))

    def test_small_sample_comparison_and_point_differences(self):
        previous, screen = self._smoke_cards()
        records = {**results(previous, lambda _: "L"), **results(screen, lambda _: "W")}
        self.assertIsNone(model.performance(screen, records)["point_interval_95"])
        self.assertEqual(model.paired_difference(screen, previous, records), {
            "point_difference": 1.0, "interval_95": None, "pairs": {"standard": 1, "xot": 1},
        })

    def _smoke_cards(self):
        frames = model.comparison_frames(self.settings, self.groups, 6901, 2, "candidate", "previous")
        return ([frame for frame in frames if frame["stage"] == "previous"],
                [frame for frame in frames if frame["stage"] == "screen"])

    def test_convergence_distinguishes_precision_from_flat_results(self):
        measurement = model.preset("measurement-v2")
        groups = model.select_openings(league.XOT, measurement)
        cards = {seed: {} for seed in measurement["seeds"]}
        records = {}
        for seed, first_cards in cards.items():
            for generation in (3, 4, 5):
                frames = model.comparison_frames(
                    measurement, groups, seed, generation, slot_id(seed, generation, 1),
                    slot_id(seed, generation - 1, 1), slot_id(seed, 1, 1),
                )
                first_cards[generation] = [frame for frame in frames if frame["stage"] == "first"]
                records.update(results(first_cards[generation], lambda _: "D"))

        report = model.convergence(cards, records, 5)
        self.assertEqual(report["status"], "plateau_without_confirmed_improvement")
        match = cards[6901][5]
        wins = {frame["id"] for frame in match if frame["pair_id"].endswith(":0")}
        losses = {frame["id"] for frame in match if frame["pair_id"].endswith(":1")}
        records.update(results(match, lambda frame: "W" if frame["id"] in wins
                               else "L" if frame["id"] in losses else "D"))
        report = model.convergence(cards, records, 5)
        self.assertEqual(report["status"], "insufficient_precision")
        self.assertEqual(report["by_seed"]["6901"]["changes"]["4"]["point_difference"], 0)


if __name__ == "__main__":
    unittest.main()
