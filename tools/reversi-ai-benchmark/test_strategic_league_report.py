from copy import deepcopy
import unittest

import strategic_league_report as report
import strategic_league_seats as seats
from whole_game import BenchmarkError, oracle


def fixture_game(position_id):
    row = next(row for row in oracle.generate_corpus() if row["position_id"] == position_id)
    return {"id": position_id, "candidate_side": "B", "seats": {side: {"kind": "oracle"} for side in "BW"},
            "opening": {"board": row["board"], "side": row["side_to_move"]}}


def finish(game):
    board, side = game["opening"]["board"], game["opening"]["side"]
    steps = []
    while True:
        moves = oracle.legal_moves(board, side)
        if not moves and not oracle.legal_moves(board, oracle.other(side)):
            return steps
        move = moves[0] if moves else "pass"
        steps.append({"id": f"{game['id']}-turn{len(steps)}", "board": board, "side": side, "move": move,
                      "search": seats.empty_search(), "decision_elapsed_ns": 10 if moves else None})
        if moves:
            board = oracle.apply_move(board, side, move)
        side = oracle.other(side)


class ReplayTests(unittest.TestCase):
    def test_forced_pass_and_illegal_pass(self):
        game = fixture_game("forced-pass")
        steps = finish(game)
        self.assertEqual(steps[0]["move"], "pass")
        report.verify_game(game, report.seal_game(game, steps))
        mutated = deepcopy(steps)
        mutated[1]["move"] = "pass"
        with self.assertRaisesRegex(BenchmarkError, "illegal move or pass"):
            report.seal_game(game, mutated)

    def test_draw_and_empty_terminal_score(self):
        for identifier, board, side, score, discs in [
            ("draw", "BBBBWWWWBWWBWWWWBWWBWWWBBWWBWWBBBWBBWBWBBBWWBBWBB.WBBWBBWWWBBBBB",
             "W", 0, (32, 32)),
            ("empty", "." + "B" * 7 + "W" + "B" * 47 + "W" * 6 + "..",
             "B", 52, (56, 6)),
        ]:
            with self.subTest(identifier=identifier):
                game = {"id": identifier, "candidate_side": "B", "seats": {color: {"kind": "oracle"} for color in "BW"},
                        "opening": {"board": board, "side": side}}
                record = report.seal_game(game, finish(game))
                result = record["result"]
                self.assertEqual(result["score_black"], score)
                self.assertEqual((result["black_discs"], result["white_discs"]), discs)
                self.assertEqual(result["candidate_result"], "D" if score == 0 else "W")
                record["result"]["score_black"] += 1
                with self.assertRaisesRegex(BenchmarkError, "record, result or digest"):
                    report.verify_game(game, record)

    def test_missing_terminal_and_gtp_telemetry(self):
        game = fixture_game("stones-60")
        steps = finish(game)
        with self.assertRaisesRegex(BenchmarkError, "before the game is over"):
            report.seal_game(game, steps[:-1])
        steps[0]["search"]["exact"] = False
        with self.assertRaisesRegex(BenchmarkError, "GTP response lacks"):
            report.seal_game(game, steps)


class SummaryTests(unittest.TestCase):
    def test_complete_pairs_and_bootstrap_clusters(self):
        games, records = [], {}
        for independent, transform, result in (("a", 0, "W"), ("a", 2, "W"), ("b", 0, "D")):
            opening = {"key": independent, "transform": transform, "kind": "xot", "split": "decision"}
            for color in "BW":
                identifier = f"{independent}-{transform}-{color}"
                games.append({"id": identifier, "comparison": "fixed", "opponent": "trained",
                              "candidate_side": color, "opening": opening})
                records[identifier] = {"result": {"candidate_result": result}}
        manifest = {"games": games}
        result = report.summarize(manifest, records)["groups"][0]
        self.assertEqual(result["all"]["independent_openings"], 2)
        self.assertAlmostEqual(result["all"]["win_rate"], 4 / 6)
        self.assertAlmostEqual(result["all"]["point_rate"], 5 / 6)
        self.assertEqual(result["all"]["win_interval_95"], [0, 1])
        self.assertEqual(result["all"]["point_interval_95"], [0.5, 1])
        self.assertEqual(result["black"]["completed_games"], 3)
        self.assertEqual(result["white"]["completed_games"], 3)
        del records["b-0-W"]
        result = report.summarize(manifest, records)["groups"][0]["all"]
        self.assertEqual(result["completed_games"], 4)
        self.assertEqual(result["independent_openings"], 1)
        self.assertIsNone(result["win_interval_95"])


class RegretTests(unittest.TestCase):
    def test_initial_positions_and_provenance(self):
        board = oracle.initial_board()
        opening = {"kind": "standard", "split": "reference", "moves": [],
                   "board": board, "side": "B", "key": "standard"}
        positions = report.reference_positions([opening, opening])
        self.assertEqual([row["position_id"] for row in positions], ["start-1", "stones-60"])
        self.assertEqual(positions[1]["board"].count("."), 4)

    def test_common_heuristic_table_and_bogus_exactness(self):
        profile = oracle.profile_metadata(seats.seat_oracle_profile(seats.SMOKE_ORACLE[seats.ORACLE_SEATS[0]]))
        board = oracle.initial_board()
        position = oracle.make_corpus_record("standard", board, "B", [], "unit")
        legal = position["legal_moves"]
        evaluations = [{"move": move, "value": index, "completed_depth": 1,
                        "nodes": 1, "elapsed_ms": 0, "exact": False}
                       for index, move in enumerate(legal)]
        table = {**position, "schema_version": 2, "score_contract": report.SCORE_CONTRACT, "profile": profile,
                 "analysis": {"best_value": 3, "optimal_moves": [legal[-1]], "evaluations": evaluations}}
        settings = seats.seat_settings(
            "fixed", "strategic", {"cli": {"path": "/fixture"}}, seats.search_settings(True))
        references = {"baseline": settings, "strategic": settings, "oracle": {"profile": profile}}
        choices = {}
        for name in ("baseline", "strategic"):
            raw = (f"search_diagnostic_v1\tposition_id=regret-standard-{name}\telapsed_us=0\tnodes=1"
                   "\texact=false\tscore=0\tcompleted_depth=1\toutcome=move"
                   "\tcache_probes=0\tcache_hits=0\tcache_stores=0")
            choices[name] = {"move": legal[0], "search": {"diagnostic": raw, "elapsed_us": 0,
                            "nodes": 1, "exact": False, "completed_depth": 1}}
        manifest = {"reference_seats": references, "reference_positions": [position]}
        rows = [{"oracle": table, "choices": choices}]
        summary = report._regret_result(manifest, rows)
        self.assertEqual(summary["heuristic"]["count"], 1)
        self.assertEqual(summary["exact"]["count"], 0)
        self.assertEqual(summary["heuristic"]["positions"][0]["baseline"]["regret"], 3)
        payload = {"version": 1, "rows": rows, "summary": summary}
        evidence = {**payload, "digest": report.value_digest(payload)}
        self.assertEqual(report.verify_regret(manifest, evidence), summary)
        table["analysis"]["evaluations"][0]["exact"] = True
        with self.assertRaisesRegex(BenchmarkError, "incorrect Oracle exactness"):
            report.verify_regret(manifest, evidence)


if __name__ == "__main__":
    unittest.main()
