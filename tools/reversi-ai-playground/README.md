# Reversi AI playground

Local Web UI for developing the main game's pure Reversi experience. Its intended scope includes AI matches and analysis, human games against computer opponents, and local problems such as Reversi puzzles. Refine the human-facing experience in the browser before bringing it into Godot. Each frontend owns its game flow and position controls; project AI search, analysis, and their call contract are shared. Godot adopts new AI uses during main-game development. The playground is not part of the Godot release build. See [the playground specification](../../docs/specs/reversi-ai-local-playground.md) for the ownership contract.

## Start

On Linux or WSL2, install Node.js 20.19+ or 22.12+, pnpm 10, Python 3, the Rust toolchain, CMake, and a C++ compiler. From the repository root, install dependencies and start the playground with:

```sh
make playground-install
make start-playground
```

`make playground` remains an alias for `make start-playground`. Install resolves pnpm dependencies in this package, downloads/builds and verifies the pinned external Egaroucid Oracle, and copies the [adopted 0019 trained model](../../models/trained/README.md) into the external setup cache after SHA-256 and artifact validation. It saves the verified paths in `~/.cache/reversi-adventure/playground/prepared.json` (or under `XDG_CACHE_HOME`, if set). Oracle setup or model verification failures fail the install. `REVERSI_ADVENTURE_PLAYGROUND_SETUP_DIR` selects a different absolute setup directory outside the checkout for both commands.

Selecting **Trained** as a player or Advisor uses model `0019-20261020-02` by default. Existing installs that used the tiny demo model are updated automatically by `make start-playground`; no reinstall or training run is needed. Oracle settings are preserved, and an explicit `PLAYGROUND_CONFIG.trained` override still takes precedence. The adopted model improves on its old baseline but has not passed the 0018 strength target.

The direct package commands are available after install:

```sh
pnpm --dir tools/reversi-ai-playground test
pnpm --dir tools/reversi-ai-playground lint
pnpm --dir tools/reversi-ai-playground build
```

The manifest and pnpm lockfile belong in `tools/reversi-ai-playground`. Its `node_modules/` and build output are local ignored artifacts. Root-level npm manifests, pnpm lockfiles, and `node_modules/` are not inputs or committed artifacts for this tool.

`make start-playground` requires the install and builds `reversi-ai-cli` in release mode, computes its SHA-256 digest, starts the backend on `127.0.0.1:8787`, and serves the UI at `http://127.0.0.1:5173`. Stop with Ctrl-C.
`PLAYGROUND_PORT` and `PLAYGROUND_WEB_PORT` can select different local backend and UI ports when those defaults are occupied.

## Starting position

Choose **通常**, **XOT（large）**, or **XOT（small）** under **開始局面**. Standard is selected initially. XOT samples an opening from the selected [official list](../../docs/references/xot.md), plays its eight moves, and starts with Black to play move 9. The current game shows the selected list and its eight-move notation. Reconnecting restores that same game and opening. Edits to the setup take effect at the next start. The optional Random seed controls the Random player independently of the XOT opening.

## Optional local players

現在採用するTrainedEvaluatorのartifact pathとdigestは
[0019モデル採用記録](../../docs/references/reversi-ai-0019-adopted-model.md)を参照する。
下記`trained.artifact`へそのpathを指定する。

Put a JSON file outside the checkout, for example `/tmp/reversi-playground.json`:

```json
{
  "trained": { "artifact": "/absolute/path/to/baseline-artifact.json" },
  "oracle": {
    "binary": "/absolute/path/to/egaroucid-console",
    "dataDir": "/absolute/path/to/egaroucid-data"
  }
}
```

Set `PLAYGROUND_CONFIG=/tmp/reversi-playground.json` before `make start-playground` to override either prepared entry. An override for one player leaves the other prepared entry in place. A missing, unreadable, or non-executable player path disables that player. An unreadable or malformed override file is reported and the prepared entries remain available. The oracle must be the external Egaroucid Console build with GTP support; its data and executable stay outside this checkout. The server verifies SHA-256 digests of the CLI, artifact, oracle binary, and oracle data tree at startup and again before each game, then shows the pinned identities under “実行情報”. The browser sends only player IDs and settings, never paths or commands.

Each searching seat sets opening depth for decision moves 1–20, midgame depth for moves 21–60, and exact solving start at 0–16 empty squares. Human seats can select an independent Advisor. Settings change at the next game. Random uses a 32-bit seed shown in the game snapshot; specifying it repeats the game. Reconnect within 30 seconds to resume the same game. After that, start a new game.

### table32

Add the following entry to the local configuration and replace the paths and
digests with those of the model files. Get each digest with `sha256sum PATH`.

```json
{
  "table32": {
    "artifact": "/absolute/path/to/table32-candidate-artifact.json",
    "sha256": "<SHA-256 of the table32 artifact>",
    "fallbackArtifact": "/absolute/path/to/trained-artifact.json",
    "fallbackSha256": "<SHA-256 of the fallback artifact>"
  }
}
```

Specify both fallback fields for a partial table32 model. For a full table32 model,
omit both. The server verifies the specified digests and loads both opening
settings through the CLI at startup. Select **table32** as a player or Advisor
and choose **部分モデルの通常評価** or **辞書** under **未学習の序盤評価**.
The chosen mode applies on the next game with the configured model. The Advisor
shows the evaluation of the current position separately from the disc count
and shows scores with their units on legal destinations.

## Checks

```sh
pnpm --dir tools/reversi-ai-playground test
pnpm --dir tools/reversi-ai-playground lint
pnpm --dir tools/reversi-ai-playground build
```

The server, UI protocol, and tests belong to this package. No code from the external visualizer was copied.
