# Local Reversi AI playground

## Purpose and ownership

The playground is the low-cost Web feedback surface for the main game's pure Reversi experience. Its scope includes AI-versus-AI matches and analysis, human play against computer opponents, and local problems such as Reversi puzzles. Reversi interactions and their UX are refined here before being brought into Godot; the playground is not a separate game design or a release target.

Project AI search, analysis, and the meaning of their settings are reusable across the playground and the main game. Both frontends call AI with an explicit position, side to move, and configuration, then consume a validated result under the same contract. A new AI capability must live in the shared Rust AI rather than in playground-only AI behavior. Godot adopts new ways of using that AI when the corresponding main-game experience is developed; its current defaults need not change with a playground iteration.

The Web and Godot frontends each own their Reversi game flow and position controls, including human moves, legal destinations, passes, and results. They must follow the same Reversi rules, but they may implement those controls separately. Confirm each new human-facing Reversi interaction in the Web UI, then carry the validated UX into Godot during main-game development.

This development-only tool is owned by `tools/reversi-ai-playground`; its only committed Node manifest and pnpm lockfile are `tools/reversi-ai-playground/package.json` and `tools/reversi-ai-playground/pnpm-lock.yaml`. From the repository root, `make playground-install` installs package dependencies, prepares the pinned external Oracle, copies and validates the adopted project-owned trained artifact into the external setup cache, and saves verified absolute paths in a configuration file outside the checkout. It fails if Oracle setup or model verification fails. `make start-playground` refreshes the prepared trained entry to the adopted model, preserving Oracle settings, then launches the local server; a missing install is reported. This also migrates previously installed demo configurations without reinstalling or generating training data. `make playground` is a compatible alias. `PLAYGROUND_CONFIG` can supply optional per-item overrides for a trained artifact or Oracle paths, and an invalid parsed override disables only its player. An unreadable or malformed override file is reported and leaves the prepared players available. Explicit demo overrides remain labelled as untrained for strength claims. Both commands run pnpm in the package directory. The package's `node_modules/` and build output are local ignored artifacts. Root-level npm manifests, pnpm lockfiles, and `node_modules/` are not inputs or output contracts for the tool.

The default Trained player and Trained Advisor use the selected candidate from completed run `0019-20261020-02`, shipped as `models/trained/0019-20261020-02.json` with file SHA-256 `13e8bdf59553746ba32ce47b53a09c011eb79223cabf4ddefb224b2640d283de`. Install/start verify the source bytes before publishing their cached copy. A missing or changed source, or a failed artifact validation, fails preparation without replacing the prepared configuration. An existing correct cached copy may be reused; a missing or changed cache is restored from the verified source. No training or Oracle match runs during model preparation. The model's provenance and observed strength are recorded in `models/trained/README.md`; adoption is not 0018 strength acceptance. Runtime configuration and Oracle assets remain outside the checkout, and explicit `PLAYGROUND_CONFIG.trained` overrides still take precedence over this default.

The tool binds HTTP and WebSocket to `127.0.0.1`. Startup builds the project CLI in release mode and fixes its SHA-256 digest for the lifetime of the server. The browser sends only stable player IDs, game settings, moves, and a reconnect token. Local configuration, never a WebSocket request, names the trained artifact and external oracle binary/data.

## Session and rules

The server owns a standard 8×8 Reversi position, turn, legal moves, pass, stone counts, and result. Each seat independently selects `human`, `strategic`, `novice`, `trained-baseline`, `random`, or `oracle`. `random` samples uniformly from legal moves using an optional fixed unsigned seed. Each searching player configures opening depth for decision moves 1–20, midgame depth for moves 21–60, and exact-solver start empty squares (0–30); the next decision number is the board's occupied count minus three, including after passes. Opening depth accepts integers 1–12 and midgame depth accepts integers 1–16 for both players and Advisors. A legacy single `depth` setting accepts 1–12 and maps to equal opening and midgame depths. Out-of-range settings are rejected without rounding. Catalog limits are `openingDepth: [1,12]`, `midgameDepth: [1,16]`, and `exact: [0,30]`. Defaults and phase boundaries stay unchanged. These limits permit configuration; depth 16 or 30-empty exact search completion, speed, and strength are not guaranteed. Existing search budgets and process timeouts still apply, and interrupted searches are never reported as completed exact solves. This decision-move phase policy is a reusable AI configuration for match play and analysis, including future main-game integration; the Playground UI does not offer endgame depth. Existing main-game defaults remain as specified in the AI contract until that integration is selected. Oracle uses the same move-number phases and begins full depth at move `61-E` for exact threshold `E>0`; `E=0` never switches to exact. Human seats independently select no Advisor or an available Strategic, Novice, Trained, or Oracle Advisor with their own opening depth, midgame depth, and exact threshold. Random has no search controls and cannot advise. All seat and Advisor settings freeze at game creation. The UI calls the exact control “完全読み開始空き数”. Trained and oracle choices are disabled unless their server configuration exists and passes startup verification. The trained artifact and each executable identity are shown in snapshots and session metadata.

`start` replaces any existing session and terminates its children. A successful start returns a token and complete snapshot. A WebSocket reconnect using that token within 30 seconds resumes the same session and receives the current snapshot. Disconnect preserves the session and children for 30 seconds; expiry closes them and invalidates the token. A new connection without a token can start a new session. Only one connected socket controls a session at a time.

Standard start is the default. XOT start uses the [shared game engine](reversi-engine.md#xot-openings) to sample and replay one opening. After a valid start request, the server prepares the new session before issuing a token, publishing a snapshot, or driving players and Advisors. Each Oracle seat receives all eight `play` commands, with alternating Black and White, and must acknowledge each command in order. This setup contributes zero thinking time. Failure to select or replay an opening or initialize an Oracle reports a start error and closes the new children without publishing a session. Replacement or disconnect cancels pending initialization and discards its delayed results. Reconnect attaches only to a completed session, with the same opening and current board.

## Wire contract

The server sends `catalog` on connection and `snapshot` on start, reconnect, and every state change. A snapshot contains session ID, revision, 64-cell row-major board (`B`, `W`, `.`), turn, legal coordinates (`a1`–`h8`), black/white seats and frozen settings, counts, last move, last pass, thinking flag, result, error, identity metadata, Advisor pending/result/error state, and `thinkingTimeMs: { B: number, W: number }`. Revision increases only on accepted moves and passes. `start` takes the two seat definitions and optional random seed. `move` takes session ID, revision, and coordinate; the server rejects stale, illegal, malformed, or non-human requests without modifying board or revision and sends an error snapshot. AI requests use a unique position ID derived from session/revision; a response can change state only when its ID and position still match. Malformed, late, illegal, or invalid pass responses stop that seat's child and produce an error snapshot without advancing revision.

Thinking times are finite nonnegative milliseconds, initialized to zero per new game. The server uses a monotonic clock immediately before each AI move query until it completes, accumulating once for the requested color, including communication and response waiting and failed or timed-out queries. Random uses the same boundary. Process startup, Oracle synchronization of an opponent move, Human waiting, Advisor analysis, rendering, and forced passes without a query are excluded. The next snapshot publishes completed-query totals; live updates during thinking are optional. Totals survive game over, errors, and reconnect, and reset on a new game. A closed old session cannot change a new session through delayed completion. The UI displays black and white 総思考時間 in seconds with one decimal digit (for example `12.3 秒`), including zero for Human and both totals after game over.

The optional `start.opening` is `{kind:"standard"}` or `{kind:"xot", list?:"large"|"small"}`. Omitting it selects standard. Omitting the XOT list selects large. Unknown kinds and list names, malformed objects, and a list on standard are rejected before replacing the existing session. The random seat seed remains separate from opening selection. Snapshots include the frozen `opening`: `{kind:"standard"}` or `{kind:"xot", list, notation}`. The initial XOT snapshot has revision 8, Black's turn, last move set to the eighth coordinate, and no last pass. Standard starts at revision 0 with no last move. The UI offers standard, XOT large, and XOT small and displays the active opening and its notation independently of settings edited for the next game.

A top-level error for a failed `start` or `resume` identifies the request in `request`. A failed start after session replacement also sends `replaced:true`; a rejected setting keeps the current snapshot and token.

At the start of each Human turn with an Advisor, the server automatically requests all legal-move scores from a separate analysis process; this never plays a move. Each project Advisor owns a dedicated persistent CLI child with frozen configuration. Its configuration identity is obtained without blocking Human moves or other sessions. Oracle analysis uses an external adapter independent of match GTP processes and rechecks the executable digest before adapter launch. A Human can move while analysis runs. A move, pass, replacement, or expiry cancels pending work, including adapter subprocesses, and clears its result; stale completions cannot change the new position. The server accepts a completed result only for the same session, revision, board, side, configuration, and exact legal-move set. A reconnect receives current pending or completed Advisor state. Failure clears pending, reports an Advisor error, and leaves the game playable.

Until all scores arrive, legal destinations remain `●` and “Advisor 思考中…”
appears beside the current Human name. Failed or incomplete candidate sets
leave the legal dots in place, with any reported Advisor error shown in the UI.
For Novice, Trained, and Oracle, a complete result replaces the dots together
with signed scores rounded to the nearest integer, with half values away from
zero. Rounded zero, including negative zero, displays as `+0`.

For Strategic, the board, accessible cell names, and candidate explanations
use the same complete candidate set for the current Human turn. Every score
must carry a Boolean `exact` flag. The display uses two scales from the side
to move's perspective:

- For each `exact=false` candidate, subtract the highest heuristic value in
  that same set of `exact=false` candidates. The scores are integers from
  shared Rust analysis. The difference is measured in evaluation points for
  the same position, side, Advisor settings, and completed search depth. Every
  candidate tied for the highest heuristic value displays `0`.
- For each `exact=true` candidate, show the signed solved disc margin under
  `winner-empty-v1`, which assigns remaining empty squares to the winner.
  A draw displays `0石`. Exactness comes from each candidate's flag.

Board hints include `差` for a heuristic difference or `石` for a solved
margin. The legend, accessible cell names, and the selected candidate's
explanation spell out each scale. The legend identifies `0` as the highest
heuristic evaluation among the heuristic candidates. The display gives no
overall ranking across the two scales. If any Strategic score lacks a Boolean
`exact` flag, all legal destinations remain dots and the legend is hidden.

For a complete Strategic result, an explanation panel beside the board (below
it on narrow screens) shows one legal candidate at a time. Hovering a
candidate or focusing its board cell selects it for inspection. The panel also
offers candidate buttons for touch and keyboard. Activating a board cell plays
the move. For a selected candidate, the panel separates the search result
used for move selection from the observations immediately after playing that
move: opponent legal-move count, immediate corner replies when present,
flipped count, openness, and any opponent pass or game over.

The UI clears prior Advisor hints, scales, and explanations on move
submission, pass, game over, session replacement, and disconnect. After
reconnect it renders Advisor state from the current snapshot.

The 8×8 board keeps a square outline and equal cell dimensions at a given viewport size. Its width and height do not change as turns advance or legal destinations switch between dots, Advisor scores, pieces, and empty cells. The board may resize when the viewport changes.

An opponent move is broadcast immediately. A forced pass is explicit in the last-pass field and advances revision. Terminal snapshots contain the winner or draw. AI thinking is visible while a bounded query runs. Process failure and timeout report their cause; replacing/expiring a session ends its children. Rejected human requests are recoverable; process and AI errors stop automatic play until a new game.

## Process boundary

The server invokes the verified project CLI as `reversi-ai-cli --xot-opening [large|small]`. It returns one JSON object with `notation` (eight lowercase coordinate pairs), `board` (64 row-major cells), and `turn` (`B`). The board and history come from the shared Rust engine. The one-shot request has a deadline and is canceled with its pending session.

### Advisor analysis producers

An explicit project-AI CLI analysis mode and an independent external Oracle
analysis command accept a position ID, the 64-character board and side `B` or
`W`. Each successful request emits exactly one newline-delimited JSON object:
`{schema_version:2, score_contract:"winner-empty-v1", position_id, board, side, config_id, outcome,
completed_depth, exact, scores:[{move, value, completed_depth, exact}]}`.
`outcome` is `move`, `pass`, or `game_over`. Scores cover each legal coordinate
exactly once for `move`, and are empty otherwise. Values are finite and from
the current side's perspective. Nonterminal candidates share the root's
completed depth; immediately terminal candidates may carry their own proven
depth and `exact=true`. Root `exact` is true only when every candidate is exact.
No partial set is a successful response. Consumers validate the schema,
position, board, side, config identity, legal-move set, uniqueness, and depth
consistency before display; a stale response never changes the board.

Each Strategic score also contains
`observation: {opponent_legal_moves, opponent_corners, flipped_discs, openness,
next}`. Counts are nonnegative integers, with at least one flipped disc for a
legal candidate. Openness is at most seven times the flipped count.
`opponent_corners` is an array of unique corner coordinates ordered from
`a1`, `h1`, `a8`, `h8`. The opponent count, corners, and next state agree with
the legal replies on the immediate child board, and the flipped count
matches the discs changed by the move. `next` is `opponent_move`,
`opponent_pass`, or `game_over`. The server rejects a missing or malformed
observation, including counts outside the available disc or move ranges.
Only a fully validated Strategic candidate set is published in the snapshot,
with each score's `exact` flag and `observation`. Novice, Trained, and Oracle
continue to publish their score-only snapshots.

Oracle advisor analysis uses the pinned external `-solve` child-position batch.
Its separately validated configuration specifies opening and midgame depths,
exact threshold, generated depth range, and fingerprint without changing the
named match/corpus profiles. The range uses moves 1–20 and 21–60; at an exact
threshold `E` from 1–30 it searches at least all `61-m` remaining empties from
move `m=61-E`, while `E=0` adds no exact range. The command fails unless every
legal candidate reaches the required depth. Advisor values are local to their
producer and search regime; the UI must not compare different scales.

Each project AI seat owns a persistent `reversi-ai-cli` process with fixed server-generated arguments and a bounded response deadline. The server verifies the CLI digest before games and validates the artifact digest before trained games. It hashes the configured oracle executable and data tree at startup and before games. The external oracle runs only from a server-configured executable and data directory outside the checkout, with GTP `genmove` and `play` synchronization. Oracle is absent from Rust/GDExtension/release dependencies. No browser value is a command, executable path, artifact path, or argument fragment.

The UI shows seat names and settings, legal destinations, last move, turn, score, thinking, pass, result, and errors. One screen supports human vs human, human vs AI, and AI vs AI. The server is authoritative; visualizer board styling may inspire the display, but its replay validation does not determine live game legality.

### table32 プロファイル

ローカル設定で table32 モデルと必要な代替評価器を指定し、起動時検証に
成功した場合に table32 をプレイヤーと Advisor の候補に追加する。
各設定で同じモデルのまま `model` または `dictionary` を選べる。
方式とモデルはセッション開始時に固定する。table32 Advisor は CLI の
現在局面の評価を盤上の実石数とは別に表示し、合法候補の値にも対応する
単位を表示する。辞書の採点元、版、レベル、digest は CLI 応答と
Playground の catalog、snapshot、画面に含めない。

設定の `table32` にはモデルの絶対パス `artifact` と期待するファイル
SHA-256 `sha256` を指定する。部分モデルには代替評価器の
`fallbackArtifact` と `fallbackSha256` も指定する。起動時にモデルを
検証し、CLI の `--table32-opening model|dictionary` へ選択を渡す。
セッションのプレイヤーと Advisor の設定には `table32Opening` を使い、
省略時の方式は `model` とする。
