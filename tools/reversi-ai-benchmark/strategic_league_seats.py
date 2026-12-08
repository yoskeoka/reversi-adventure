"""Frozen league search settings and project CLI/Egaroucid GTP seats."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from whole_game import BenchmarkError, CACHE_POLICY, DIAGNOSTIC, SCORE_IDENTITY, digest, oracle, require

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


def play_game(game: dict) -> list[dict]:
    opening = game["opening"]
    board, side = opening["board"], opening["side"]
    steps = []
    with contextlib.ExitStack() as stack:
        cli_seats, gtp_seats = {}, {}
        for color in ("B", "W"):
            settings = game["seats"][color]
            if settings["kind"] == "oracle":
                seat = stack.enter_context(gtp_session(settings))
                initialize_gtp(seat, opening)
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
            if side in cli_seats:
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
            if move != "pass":
                board = oracle.apply_move(board, side, move)
            side = other
