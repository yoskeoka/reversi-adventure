"""Frozen league search settings and project CLI/Egaroucid GTP seats."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from whole_game import BenchmarkError, CACHE_POLICY, DIAGNOSTIC, SCORE_CONTRACT, SCORE_IDENTITY, digest, oracle, require

ROOT = Path(__file__).resolve().parents[2]
TRAINED = ROOT / "models/trained/0019-20261020-02.json"
TRAINED_PROVENANCE = "models/trained/README.md"
ADOPTED_TRAINED = {
    "sha256": "13e8bdf59553746ba32ce47b53a09c011eb79223cabf4ddefb224b2640d283de",
    "artifact_digest": "ec45162b1020dac3c709b0469ac5a12d5149cce44c5c537ed837dc7bc0c74fca",
    "weight_digest": "1c8ffd775feabbc663e4e6f9aef7972738bc5719342f834671fdd99e3827d009",
    "format_version": 2,
    "score_contract": "winner-empty-v1",
}
PROJECT_SEATS = ("candidate", "strategic", "novice", "trained")
ORACLE_SEATS = ("strong-engine-hcap-v1", "oracle-0018-acceptance-v1")
SMOKE_ORACLE = {
    name: f"strategic-league-smoke-depth-{index}-exact-4"
    for index, name in enumerate(ORACLE_SEATS, 1)
}
PLAYGROUND_SERVER = "tools/reversi-ai-playground/server/session.mjs"
PLAYGROUND_FORM = "tools/reversi-ai-playground/web/src/main.ts"
NOVICE_SEED = 12345
V2_SELECTION = "strategic-ga-v2"
V2_ANALYSIS = "--strategic-ga-analysis-v2"
FEATURE_TRACE = "--trace-strategic-features"


def trained_identity(path: Path = TRAINED) -> dict:
    path = Path(path).resolve(strict=True)
    require(digest(path) == ADOPTED_TRAINED["sha256"], "Trained artifact differs from adopted 0019 model")
    artifact = json.loads(path.read_bytes())
    require(all(artifact[key] == ADOPTED_TRAINED[key]
                for key in ("artifact_digest", "weight_digest", "format_version"))
            and artifact["feature_contract"]["score_scale"] == "winner_empty_v1",
            "adopted Trained artifact metadata mismatch")
    return {"path": str(path), **ADOPTED_TRAINED, "source": TRAINED_PROVENANCE}


def oracle_identity(receipt_path: Path) -> dict:
    receipt_path = Path(receipt_path).resolve(strict=True)
    # Historical build receipts can come from another checkout. Validate their
    # upstream archive/recipe and compare the installed contents to that receipt.
    receipt = oracle.verify_runtime_receipt(receipt_path, require_current_source=False)
    pinned = receipt["runtime"]
    runtime = oracle.runtime_identity(pinned["binary"]["path"], pinned["working_directory"])
    require(runtime == pinned, "Oracle binary or resources differ from its verified runtime receipt")
    return {**runtime,
            "receipt": {"path": str(receipt_path), "sha256": digest(receipt_path)},
            "version": receipt["oracle_version"],
            "source_archive": receipt["source_archive"],
            "source_tree_sha256": receipt["source_tree_sha256"],
            "build_recipe": receipt["build_recipe"]}


def search_settings(smoke: bool, depth: int | None = None, exact: int | None = None,
                    nodes: int | None = None, watchdog_seconds: int | None = None) -> dict:
    depth = (2 if smoke else 4) if depth is None else depth
    exact = (4 if smoke else 12) if exact is None else exact
    nodes = (10_000 if smoke else 1_000_000) if nodes is None else nodes
    watchdog_seconds = (15 if smoke else 120) if watchdog_seconds is None else watchdog_seconds
    require(type(smoke) is bool, "invalid smoke mode")
    require(type(depth) is int and 1 <= depth <= 64, "fixed depth must be in 1..64")
    require(type(exact) is int and 0 <= exact <= 60, "fixed exact threshold must be in 0..60")
    require(type(nodes) is int and 0 < nodes <= (1 << 64) - 1, "fixed node limit must be a positive u64")
    require(type(watchdog_seconds) is int and watchdog_seconds > 0, "watchdog must be a positive integer")
    if smoke:
        require((depth, exact, nodes, watchdog_seconds) == (2, 4, 10_000, 15),
                "smoke search settings are fixed at depth 2, exact 4, 10000 nodes and 15 seconds")
    return {"smoke": smoke, "depth": depth, "exact": exact, "nodes": nodes,
            "watchdog_seconds": watchdog_seconds}


def seat_oracle_profile(name: str):
    # The project adapter validates named profiles before building the GTP
    # command. Register the two league smoke ranges without editing its existing
    # profiles or their historical producer identity.
    if name in SMOKE_ORACLE.values():
        depth = next(index for index, smoke_name in enumerate(SMOKE_ORACLE.values(), 1)
                     if smoke_name == name)
        profile = oracle.OracleProfile(
            name, 25, (oracle.DepthProbabilityRange(1, 56, depth, "100"),
                       oracle.DepthProbabilityRange(57, 60, 4, "100")), 2, 4,
        )
        require(oracle.PROFILES.setdefault(name, profile) == profile, "Oracle smoke profile mismatch")
    return oracle.profile_from_name(name)


def oracle_seat(input_identity: dict, profile_name: str, watchdog_seconds: int) -> dict:
    require(profile_name in ORACLE_SEATS or profile_name in SMOKE_ORACLE.values(),
            f"unknown league Oracle profile {profile_name!r}")
    profile = seat_oracle_profile(profile_name)
    metadata = oracle.profile_metadata(profile)
    return {
        "id": profile_name, "kind": "oracle",
        "argv": oracle.oracle_argv(Path(input_identity["binary"]["path"]), profile, gtp=True),
        "cwd": input_identity["working_directory"],
        "budget": {"mode": "oracle-profile", "node_limit": None, "time_limit_ms": None},
        "watchdog_seconds": watchdog_seconds, "profile": metadata,
        "search_config": {
            "depth_probability_ranges": metadata["oracle"]["depth_probability_ranges"],
            "exact_solver_empty_squares": oracle.profile_exact_threshold(profile),
            "depth_source": f"tools/reversi-ai-oracle/oracle.py:{profile_name}" if profile_name in ORACLE_SEATS
                            else f"0066 smoke:{profile_name}",
            "exact_source": "tools/reversi-ai-oracle/oracle.py:profile_exact_threshold",
            "time_source": "external watchdog",
        },
    }


def seat_settings(operation: str, seat: str, inputs: dict, search: dict) -> dict:
    require(operation in ("fixed", "practical"), f"unknown league comparison {operation!r}")
    watchdog_seconds = search["watchdog_seconds"]
    if seat in ORACLE_SEATS:
        require(operation == "practical", "Oracle seats require practical comparison")
        name = SMOKE_ORACLE[seat] if search["smoke"] else seat
        return {**oracle_seat(inputs["oracle"], name, watchdog_seconds), "id": seat}

    require(seat in PROJECT_SEATS, f"unknown league seat {seat!r}")
    evaluator = "strategic" if seat == "candidate" else seat
    argv = [inputs["cli"]["path"], "--evaluator", evaluator]
    if seat == "candidate":
        argv.extend(["--strategic-profile", inputs["profile"]["path"]])
    if seat == "trained":
        argv.extend(["--trained-artifact", inputs["trained"]["path"]])
    argv.extend(["--exact-cache-scope", "turn"])
    if operation == "fixed":
        depth, exact, nodes = search["depth"], search["exact"], search["nodes"]
        argv.extend(["--opening-depth", str(depth), "--midgame-depth", str(depth),
                     "--endgame-depth", str(depth), "--exact-solver-empty-squares", str(exact),
                     "--node-limit-only", str(nodes)])
        budget = {"mode": "nodes-only", "node_limit": nodes, "time_limit_ms": None}
        config = {"phase_policy": "occupancy", "opening_depth": depth, "midgame_depth": depth,
                  "endgame_depth": depth, "exact_solver_empty_squares": exact,
                  "depth_source": "fixed league settings", "exact_source": "fixed league settings",
                  "time_source": "external watchdog"}
    else:
        depth, exact = (2, 4) if search["smoke"] else (4, 12)
        argv.extend(["--opening-depth", str(depth), "--midgame-depth", str(depth),
                     "--exact-solver-empty-squares", str(exact), "--decision-move-phases",
                     "--time-limit-ms", "10000"])
        budget = {"mode": "wall-clock", "node_limit": None, "time_limit_ms": 10_000}
        source = "0066 smoke" if search["smoke"] else PLAYGROUND_FORM
        config = {"phase_policy": "decision-move", "opening_depth": depth, "midgame_depth": depth,
                  "endgame_depth": None, "exact_solver_empty_squares": exact,
                  "depth_source": source, "exact_source": source, "time_source": PLAYGROUND_SERVER}
    config["exact_cache_scope"] = "turn"
    return {"id": seat, "kind": "cli", "evaluator": evaluator, "argv": argv,
            "budget": budget, "watchdog_seconds": watchdog_seconds, "search_config": config,
            "seed": NOVICE_SEED if seat == "novice" else None}


def v2_seat_settings(seat: str, inputs: dict, search: dict) -> dict:
    require(seat in ("candidate", "strategic"), f"invalid v2 Strategic seat: {seat!r}")
    settings = seat_settings("fixed", seat, inputs, search)
    argv = settings["argv"]
    endgame = argv.index("--endgame-depth", 2)
    del argv[endgame:endgame + 2]
    argv.extend(["--advisor-analysis", V2_ANALYSIS])
    if seat == "candidate":
        argv.append(FEATURE_TRACE)
    return settings


def _draw_v2(selection: dict, side: str, occupied_moves: int, bound: int) -> tuple[int, int]:
    prefix = f"{V2_SELECTION}:{selection['partition']}:{selection['pair_seed']}:{side}:{occupied_moves}"
    upper = 1 << 256
    limit = upper - upper % bound
    counter = 0
    while True:
        value = int.from_bytes(hashlib.sha256(f"{prefix}:{counter}".encode("ascii")).digest(), "big")
        if value < limit:
            return value % bound, counter
        counter += 1


def select_v2_move(analysis: dict, legal, selection: dict, side: str, occupied_moves: int) -> tuple[str, dict]:
    """Replay the experiment's decision from complete root values."""
    require(selection["version"] == V2_SELECTION and type(selection["pair_seed"]) is int
            and 0 <= selection["pair_seed"] < 1 << 256 and ":" not in selection["partition"],
            "invalid v2 selection identity")
    scores = analysis["scores"]
    depth = analysis["completed_depth"]
    selected = analysis["selected_move"]
    require(type(depth) is int and depth >= 0 and type(analysis["exact"]) is bool,
            "invalid v2 analysis depth or exactness")
    require(isinstance(scores, list) and all(isinstance(row, dict) and isinstance(row.get("move"), str)
                                            for row in scores), "invalid v2 candidate list")
    require(len(scores) == len(legal) and {row["move"] for row in scores} == set(legal),
            "incomplete or illegal v2 candidate list")
    decision = {"candidates": [], "reason": analysis["outcome"], "draw_index": None,
                "draw_counter": None, "best_value": None, "selected_gap": None}
    if not legal:
        require(analysis["outcome"] in ("pass", "game_over") and selected is None
                and depth == 0 and not analysis["exact"], "invalid v2 pass or terminal analysis")
        return "pass", decision
    require(analysis["outcome"] == "move" and selected in legal and depth > 0,
            "incomplete v2 root decision")
    require(all(type(row.get("value")) is int and -(1 << 31) <= row["value"] < 1 << 31
                and type(row.get("completed_depth")) is int and type(row.get("exact")) is bool
                and (row["completed_depth"] == depth or row["exact"] and row["completed_depth"] == 1)
                for row in scores), "v2 candidate has an invalid value, depth or exactness")
    exact_count = sum(row["exact"] for row in scores)
    require(analysis["exact"] == (exact_count == len(scores)), "v2 exact summary does not match candidates")
    if 0 < exact_count < len(scores):
        decision["reason"] = "mixed"
        return selected, decision
    best = max(row["value"] for row in scores)
    decision["best_value"] = best
    if len(legal) == 1:
        decision.update(reason="forced", candidates=[selected], selected_gap=0)
        return selected, decision
    decision["reason"] = "exact" if exact_count else "heuristic"
    ordered = sorted(scores, key=lambda row: (row["move"][1], row["move"][0]))
    window = 0 if exact_count else max(10, abs(best))
    eligible = [row for row in ordered if 10 * (best - row["value"]) <= window]
    index, counter = _draw_v2(selection, side, occupied_moves, len(eligible))
    chosen = eligible[index]
    decision.update(candidates=[row["move"] for row in eligible],
                    draw_index=index, draw_counter=counter, selected_gap=best - chosen["value"])
    return chosen["move"], decision


def _validate_v2_analysis(search: dict, settings: dict, identifier: str, board: str, side: str) -> None:
    require(isinstance(search, dict) and search.get("schema_version") == 2
            and search.get("score_contract") == SCORE_CONTRACT
            and (search.get("position_id"), search.get("board"), search.get("side")) == (identifier, board, side)
            and isinstance(search.get("config_id"), str) and search["config_id"].startswith("project-ai-advisor-v2:"),
            f"v2 CLI analysis identity mismatch at {identifier}")
    require(type(search.get("nodes")) is int and 0 <= search["nodes"] <= settings["budget"]["node_limit"]
            and type(search.get("elapsed_us")) is int and search["elapsed_us"] >= 0,
            f"v2 CLI search telemetry mismatch at {identifier}")
    config = settings["search_config"]
    empty = board.count(".")
    if search["outcome"] == "move":
        depth = search["completed_depth"]
        require(type(depth) is int, f"invalid v2 completed depth at {identifier}")
        if empty <= config["exact_solver_empty_squares"]:
            require(search["exact"] and depth == empty, f"v2 exact search did not finish at {identifier}")
        else:
            require(0 < depth <= config["opening_depth"], f"v2 completed depth exceeds limit at {identifier}")
    else:
        outcome = "pass" if oracle.legal_moves(board, oracle.other(side)) else "game_over"
        require(search["outcome"] == outcome and search["nodes"] == 0, f"invalid v2 no-move response at {identifier}")


def _validate_feature_trace(search: dict, traced: bool) -> None:
    trace = search["feature_trace"]
    if not traced:
        require(trace is None, "unexpected v2 feature trace")
        return
    fields = ("position_id", "outcome", "completed_depth", "nodes", "exact")
    require(isinstance(trace, dict) and all(trace.get(key) == search[key] for key in fields)
            and trace.get("selected") == search["selected_move"], "v2 feature trace identity mismatch")
    by_move = {row["move"]: row for row in search["scores"]}
    selected_score = by_move[trace["selected"]]["value"] if trace["selected"] is not None else None
    require(trace["score"] == selected_score, "v2 feature trace selected score mismatch")
    candidates = trace["candidates"]
    require(len(candidates) == len(by_move) and {row["move"] for row in candidates} == set(by_move)
            and trace["comparison_complete"] == bool(by_move), "v2 feature trace candidate mismatch")
    for row in candidates:
        score = by_move[row["move"]]
        require(all(row[name] == score[name] for name in ("value", "completed_depth", "exact"))
                and row["base_value"] + row["adjustment"] == row["value"]
                and row["adjustment"] == (0 if row["exact"] else row["features"]["total"]),
                "v2 feature trace score mismatch")


def verify_v2_step(game: dict, step: dict, board: str, side: str, identifier: str) -> None:
    """Validate frozen settings and replay a saved v2 decision offline."""
    require((step.get("id"), step.get("board"), step.get("side")) == (identifier, board, side),
            f"v2 step identity mismatch at {identifier}")
    settings = game["seats"][side]
    search = step["search"]
    _validate_v2_analysis(search, settings, identifier, board, side)
    legal = oracle.legal_moves(board, side)
    move, selected = select_v2_move(search, legal, game["selection"], side, 60 - board.count("."))
    _validate_feature_trace(search, FEATURE_TRACE in settings["argv"])
    require(step.get("move") == move and step.get("selection") == selected,
            f"saved v2 decision differs from replay at {identifier}")


def empty_search() -> dict:
    return {"completed_depth": None, "exact": None, "nodes": None,
            "elapsed_us": None, "diagnostic": None}


class CliSeat:
    def __init__(self, process, stderr, timeout):
        self.process = process
        self.stderr = stderr
        self.reader = oracle.TimedLineReader(process.stdout)
        self.timeout = timeout
        self.diagnostic_offset = 0

    def request(self, line: str) -> str:
        self.process.stdin.write((line + "\n").encode("ascii"))
        self.process.stdin.flush()
        return self.reader.read_line(self.timeout, f"CLI timed out after {self.timeout:g}s: {line!r}",
                                     f"CLI exited before responding: {line!r}")

    def reset(self, identifier: str) -> None:
        require(self.request(f"new_game\t{identifier}") == f"new_game\t{identifier}\tready",
                f"CLI new_game acknowledgement mismatch at {identifier}")

    def choose(self, identifier: str, board: str, side: str) -> tuple[str, dict]:
        answer = self.request(f"{identifier}\t{board}\t{side}")
        move = oracle.candidate_move_from_line(answer, identifier)
        # The CLI flushes stderr before writing the response. pread avoids
        # changing the file offset shared with the child.
        available = os.fstat(self.stderr.fileno()).st_size - self.diagnostic_offset
        require(0 < available <= 4096, f"CLI diagnostics missing or too long at {identifier}")
        raw = os.pread(self.stderr.fileno(), available, self.diagnostic_offset)
        self.diagnostic_offset += len(raw)
        lines = raw.decode("ascii").splitlines()
        require(len(lines) == 3, f"unexpected CLI diagnostics at {identifier}: {lines!r}")
        diagnostic = DIAGNOSTIC.fullmatch(lines[0])
        score = SCORE_IDENTITY.fullmatch(lines[1])
        policy = CACHE_POLICY.fullmatch(lines[2])
        require(diagnostic is not None and diagnostic[1] == identifier
                and diagnostic[7] == ("pass" if move == "pass" else "move")
                and score is not None and score[1] == identifier
                and policy is not None and policy.groups() ==
                (identifier, "turn", "exact-cache-cross-decision-suspended-v1"),
                f"CLI diagnostic, score contract or cache policy mismatch at {identifier}")
        return move, {"elapsed_us": int(diagnostic[2]), "nodes": int(diagnostic[3]),
                      "exact": diagnostic[4] == "true", "completed_depth": int(diagnostic[6]),
                      "diagnostic": lines[0]}


    def choose_v2(self, identifier: str, board: str, side: str, selection: dict, settings: dict) -> tuple[str, dict, dict]:
        try:
            answer = self.request(f"{identifier}\t{board}\t{side}")
        except (oracle.OracleError, OSError) as error:
            detail = os.pread(self.stderr.fileno(), 4096, self.diagnostic_offset).decode("ascii", errors="replace")
            raise BenchmarkError(f"v2 analysis failed: {error}; {detail.strip()}") from error
        try:
            search = json.loads(answer)
        except json.JSONDecodeError as error:
            raise BenchmarkError(f"invalid v2 CLI JSON at {identifier}") from error
        _validate_v2_analysis(search, settings, identifier, board, side)
        legal = oracle.legal_moves(board, side)
        move, selected = select_v2_move(search, legal, selection, side, 60 - board.count("."))
        available = os.fstat(self.stderr.fileno()).st_size - self.diagnostic_offset
        require(0 <= available <= 256 * 1024, f"v2 CLI diagnostics too long at {identifier}")
        search["feature_trace"] = None
        if available:
            prefix = b"strategic_features_v1\t"
            raw = os.pread(self.stderr.fileno(), available, self.diagnostic_offset)
            self.diagnostic_offset += len(raw)
            require(raw.startswith(prefix) and raw.count(b"\n") == 1,
                    f"unexpected v2 CLI diagnostics at {identifier}")
            try:
                search["feature_trace"] = json.loads(raw[len(prefix):])
            except (json.JSONDecodeError, UnicodeDecodeError) as error:
                raise BenchmarkError(f"invalid v2 feature trace at {identifier}") from error
        _validate_feature_trace(search, FEATURE_TRACE in settings["argv"])
        return move, search, selected


def finish_process(process, timeout: int, label: str) -> None:
    if process.stdin is not None:
        process.stdin.close()
    try:
        status = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise BenchmarkError(f"{label} did not exit after {timeout}s") from error
    require(status == 0, f"{label} exited with status {status}")


@contextlib.contextmanager
def cli_session(settings: dict):
    timeout = settings["watchdog_seconds"]
    with tempfile.TemporaryFile() as stderr:
        with subprocess.Popen(settings["argv"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=stderr, bufsize=0) as process:
            try:
                seat = CliSeat(process, stderr, timeout)
                yield seat
                finish_process(process, timeout, "CLI")
                require(not seat.reader.buffer and not process.stdout.read(1),
                        "unexpected CLI output after final response")
                require(os.fstat(stderr.fileno()).st_size == seat.diagnostic_offset,
                        "unexpected CLI diagnostics after final response")
            finally:
                if process.poll() is None:
                    process.kill()


@contextlib.contextmanager
def gtp_session(settings: dict):
    profile = seat_oracle_profile(settings["profile"]["name"])
    binary = Path(settings["argv"][0])
    require(settings["argv"] == oracle.oracle_argv(binary, profile, gtp=True),
            "Oracle profile and launch arguments differ")
    timeout = settings["watchdog_seconds"]
    seat = oracle.GtpSession(binary, Path(settings["cwd"]), profile, timeout)
    try:
        yield seat
        gtp_ack(seat, "quit")
        finish_process(seat.process, timeout, "Oracle")
    finally:
        process = seat.process
        if process.poll() is None:
            process.kill()
        process.wait()
        for stream in (process.stdin, process.stdout):
            if stream:
                stream.close()


def gtp_ack(seat, command: str) -> None:
    response = seat.command(command)
    require(response == ["="], f"unexpected Oracle GTP acknowledgement for {command!r}: {response!r}")


def gtp_color(side: str) -> str:
    return "black" if side == "B" else "white"


def gtp_play(seat, side: str, move: str) -> None:
    gtp_ack(seat, f"play {gtp_color(side)} {'PASS' if move == 'pass' else move}")


def initialize_gtp(seat, opening: dict) -> None:
    gtp_ack(seat, "clear_board")
    board, side = oracle.initial_board(), "B"
    for move in opening["moves"]:
        if not oracle.legal_moves(board, side):
            gtp_play(seat, side, "pass")
            side = oracle.other(side)
        require(move in oracle.legal_moves(board, side), "invalid opening transcript")
        gtp_play(seat, side, move)
        board, side = oracle.apply_move(board, side, move), oracle.other(side)
    require((board, side) == (opening["board"], opening["side"]),
            "Oracle opening replay differs from frozen board")


def query_cli(settings: dict, identifier: str, board: str, side: str) -> tuple[str, dict]:
    with cli_session(settings) as seat:
        seat.reset(identifier)
        move, telemetry = seat.choose(identifier, board, side)
        require(move in oracle.legal_moves(board, side), f"illegal CLI reference move at {identifier}: {move!r}")
        return move, telemetry


def query_cli_v2(settings: dict, identifier: str, board: str, side: str,
                 selection: dict) -> tuple[str, dict, dict]:
    with cli_session(settings) as seat:
        seat.reset(identifier)
        return seat.choose_v2(identifier, board, side, selection, settings)


def play_game(game: dict, *, initialize_oracle=initialize_gtp) -> list[dict]:
    opening = game["opening"]
    board, side = opening["board"], opening["side"]
    steps = []
    selection = game.get("selection")
    with contextlib.ExitStack() as stack:
        cli_seats, gtp_seats = {}, {}
        for color in ("B", "W"):
            settings = game["seats"][color]
            if settings["kind"] == "oracle":
                require(selection is None, "version 2 selection requires project CLI seats")
                seat = stack.enter_context(gtp_session(settings))
                initialize_oracle(seat, opening)
                gtp_seats[color] = seat
            else:
                seat = stack.enter_context(cli_session(settings))
                seat.reset(game["id"])
                cli_seats[color] = seat
        while True:
            legal = oracle.legal_moves(board, side)
            other = oracle.other(side)
            if not legal and not oracle.legal_moves(board, other):
                return steps
            require(len(steps) < 120, f"game exceeded 120 decisions: {game['id']}")
            identifier = f"{game['id']}-turn{len(steps)}"
            started = time.monotonic_ns()
            if selection is not None:
                move, search, selected = cli_seats[side].choose_v2(
                    identifier, board, side, selection, game["seats"][side])
            elif side in cli_seats:
                move, search = cli_seats[side].choose(identifier, board, side)
            else:
                search = empty_search()
                move = "pass"
                if legal:
                    command = f"genmove {gtp_color(side)}"
                    response = gtp_seats[side].command(command)
                    require(len(response) == 1 and response[0].split()[0] == "=",
                            f"unexpected Oracle genmove response at {identifier}")
                    move = oracle.gtp_move_from_response(response, command)
            elapsed = time.monotonic_ns() - started if legal or side in cli_seats else None
            require(move in legal if legal else move == "pass", f"illegal move at {identifier}: {move!r}")
            for color, seat in gtp_seats.items():
                # genmove applied a legal own move already. Explicitly apply
                # opponent moves and every forced pass to GTP seats only.
                if color != side or move == "pass":
                    gtp_play(seat, side, move)
            steps.append({"id": identifier, "board": board, "side": side, "move": move,
                          "search": search, "decision_elapsed_ns": elapsed})
            if selection is not None:
                steps[-1]["selection"] = selected
            if move != "pass":
                board = oracle.apply_move(board, side, move)
            side = other
