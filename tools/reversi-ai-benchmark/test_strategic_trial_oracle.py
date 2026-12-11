"""Replay the opening switches and Oracle checkpoint lifecycle without engines."""

from contextlib import redirect_stderr
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import strategic_trial_oracle as continuation

oracle, report, seats = continuation.oracle, continuation.report, continuation.seats
benchmark, model, league = continuation.benchmark, continuation.model, continuation.league


def play_fixture(game, last=False, **_kwargs):
    board, side = game["opening"]["board"], game["opening"]["side"]
    steps = []
    while (legal := oracle.legal_moves(board, side)) or oracle.legal_moves(board, oracle.other(side)):
        move = sorted(legal)[-1 if last else 0] if legal else "pass"
        steps.append({"id": f"{game['id']}-turn{len(steps)}", "board": board, "side": side,
                      "move": move, "search": seats.empty_search(),
                      "decision_elapsed_ns": 42 if legal else None})
        if legal:
            board = oracle.apply_move(board, side, move)
        side = oracle.other(side)
    return steps


class OracleContinuationTests(unittest.TestCase):
    identity = {
        "binary": {"path": "/fixture/oracle", "sha256": "b" * 64},
        "receipt": {"path": "/fixture/runtime.json", "sha256": "c" * 64},
        "working_directory": "/fixture",
    }

    def setUp(self):
        self.seat = continuation.seat_settings(self.identity, 120)
        standard = league.opening("standard", "reference", None, "", 0)
        initial = {"id": "initial", "opening": standard}
        prefix = "".join(step["move"] for step in play_fixture(initial)[:8])
        xot = league.opening("xot", "decision", 0, prefix, 0)
        frames = model._card("trial", "fixture", standard, [xot], [0], None, None, "candidate", "baseline")
        self.frames = [dict(game, seats={color: self.seat for color in "BW"}) for game in frames]
        self.records = {game["id"]: report.seal_game(game, play_fixture(game)) for game in self.frames}
        self.card = {"digest": "d" * 64}, self.frames, self.records

    def test_native_level_12(self):
        self.assertEqual(self.seat["argv"], ["/fixture/oracle", "-nobook", "-thread", "1",
                                            "-hash", "25", "-level", "12", "-gtp", "-quiet"])
        self.assertEqual(self.seat["profile"]["oracle"]["legacy_level"], 12)

    def test_xot_prefix_and_forced_pass_count_as_expected(self):
        frame = self.frames[-1]
        record = self.records[frame["id"]]
        switch = continuation.switch_state(frame, record, 15)
        self.assertEqual(switch["position"]["moves"][:8], frame["opening"]["moves"])
        self.assertEqual(switch["position"]["board"].count("."), 45)
        self.assertEqual(len(switch["position"]["moves"]), 15)
        first_pass = next(step for step in record["steps"] if step["move"] == "pass")
        past_pass = continuation.switch_state(frame, record, 61 - first_pass["board"].count("."))
        self.assertIn({"side": first_pass["side"], "move": "pass"}, past_pass["transcript"])
        self.assertEqual(len(past_pass["transcript"]), len(past_pass["position"]["moves"]) + 1)
        self.assertTrue(all(switch["source_game_digest"] == record["digest"] for switch in (switch, past_pass)))

    def test_terminal_at_or_before_switch_is_excluded(self):
        game = self.frames[0]
        record = self.records[game["id"]]
        placements = len([step for step in record["steps"] if step["move"] != "pass"])
        self.assertEqual(continuation.switch_state(game, record, placements)["exclusion"], "ended-at-switch")
        self.assertEqual(continuation.switch_state(game, record, placements + 1)["exclusion"],
                         "ended-before-switch")

    def test_actual_oracle_board_and_turn_must_match_handoff(self):
        opening = self.frames[0]["opening"]
        board = opening["board"].translate(str.maketrans("BW", "XO"))
        shown = ["=  a b c d e f g h"] + [
            f"{row + 1} {' '.join(board[row * 8:row * 8 + 8])}" for row in range(8)
        ]
        seat = Mock()
        seat.command.side_effect = [["="], shown, ["= black"]]
        continuation.initialize_oracle(seat, opening)
        seat.command.side_effect = [["="], shown, ["= white"]]
        with self.assertRaisesRegex(benchmark.BenchmarkError, "board or side differs"):
            continuation.initialize_oracle(seat, opening)

    def test_pause_resume_and_verify_without_oracle(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            options = SimpleNamespace(output=directory / "continuations", trial=directory / "trial",
                                      pairs_per_opening=1, switch_placement=15,
                                      oracle_receipt=directory / "runtime.json",
                                      watchdog_seconds=120, max_games=1, progress_every=1)
            options.trial.mkdir()
            with (patch("strategic_trial.load_card", return_value=self.card),
                  patch.object(seats, "oracle_identity", return_value=self.identity) as identify,
                  patch.object(seats, "play_game", side_effect=lambda game, **kw: play_fixture(game, True, **kw))
                  as play, redirect_stderr(io.StringIO()) as progress):
                prepared = continuation.prepare(options)
                self.assertEqual(prepared["total_games"], 4)
                manifest = benchmark.read_canonical(options.output / "manifest.json")
                self.assertIn("tools/reversi-ai-benchmark/strategic_trial_oracle.py",
                              manifest["producer"]["files"])
                self.assertIn("tools/reversi-ai-benchmark/strategic_trial_diagnostics.py",
                              manifest["producer"]["files"])
                with patch.object(league, "source_identity", return_value={"files": {}, "sha256": "f" * 64}):
                    with self.assertRaisesRegex(benchmark.BenchmarkError, "implementation source changed"):
                        continuation.read_manifest(options.output)
                partial = continuation.run(options)
                self.assertEqual(partial["status"], "paused")
                self.assertEqual(partial["saved_games"], 1)
                self.assertEqual(partial["source_only_pairs"], 2)
                self.assertEqual(partial["oracle_incomplete_color_pairs"], 1)
                self.assertEqual(continuation.verify(options), partial)
                options.max_games = None
                successful_play = play.side_effect
                play.side_effect = oracle.OracleError("fixture GTP interruption")
                with self.assertRaisesRegex(oracle.OracleError, "fixture GTP interruption"):
                    continuation.run(options)
                interrupted = continuation.verify(options)
                self.assertEqual(interrupted["saved_games"], 1)
                self.assertEqual(interrupted["failures"], [
                    {"game": self.frames[1]["id"], "error": "fixture GTP interruption"},
                ])
                play.side_effect = successful_play
                final = continuation.run(options)
                self.assertEqual(final["status"], "completed")
                self.assertEqual(final["saved_games"], 4)
                self.assertEqual(final["source_only_pairs"], 0)
                self.assertEqual(final["paired_differences"]["standard"]["pairs"], 1)
                self.assertEqual(final["paired_differences"]["xot"]["pairs"], 1)
                self.assertEqual(continuation.verify(options), final)
                self.assertEqual(play.call_count, 5)
                self.assertEqual(identify.call_count, 4)
                for event in ("status=started done=0", "status=paused done=1", "status=started done=1",
                              "status=failed done=1", "status=completed done=4"):
                    self.assertIn(f"stage=oracle-continuation {event} total=4", progress.getvalue())

                path = next((options.output / "games").glob("*.json"))
                saved = benchmark.read_canonical(path)
                saved["steps"][0]["move"] = "pass"
                benchmark.atomic_write(path, saved)
                with self.assertRaises(benchmark.BenchmarkError):
                    continuation.verify(options)
                with self.assertRaises(benchmark.BenchmarkError):
                    continuation.run(options)
                self.assertIn("stage=oracle-continuation status=failed done=0 total=4", progress.getvalue())
                self.assertEqual(play.call_count, 5)


if __name__ == "__main__":
    unittest.main()
