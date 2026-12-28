"""Check phase 10 comparison scores from the root player's perspective."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import table32_phase10_benchmark as benchmark
import table32_store as store


class Phase10ComparisonTests(unittest.TestCase):
    def test_reference_ties_and_regret(self):
        common = {"corpus_digest": "fixture", "sample": ["first", "second"]}
        reference = store.seal({
            **common,
            "manifest": {"source": {"version": "7.8.1"}, "settings": {"level": 21}},
            "roots": [{"rows": [
                {"id": "first", "score": 7, "move": "a1"},
                {"id": "second", "score": -2, "move": "b2"},
            ]}],
            "children": [{"rows": [
                {"id": "first:a1", "score": -7},
                {"id": "first:b2", "score": -7},
                {"id": "second:a1", "score": 5},
                {"id": "second:b2", "score": 2},
            ]}],
        })
        candidate = {
            **common,
            "roots": [{"rows": [
                {"id": "first", "score": 6, "move": "b2"},
                {"id": "second", "score": 1, "move": "a1"},
            ]}],
            "children": [{"rows": [
                {"id": "first:a1", "score": -5},
                {"id": "first:b2", "score": -6},
                {"id": "second:a1", "score": -1},
                {"id": "second:b2", "score": 5},
            ]}],
        }

        result = benchmark.compare(candidate, reference)
        self.assertEqual(result["root_mae"], 2)
        self.assertEqual(result["root_abs_error_p95"], 3)
        self.assertEqual(result["root_sign_matches"], 1)
        self.assertEqual(result["root_move_matches"], 0)
        self.assertEqual(result["reference_best_matches"], 1)
        self.assertEqual(result["mean_regret"], 1.5)
        self.assertEqual(result["max_regret"], 3)
        self.assertEqual(result["order_matches"], 0)
        self.assertEqual(result["candidate_pairs"], 2)
