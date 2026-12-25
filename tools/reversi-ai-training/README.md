# Reversi AI pattern training

This tool uses the Python standard library to build repeatable sparse weights
for the pattern evaluator. The tiny fixture uses `CC0-1.0` and supports tests
only. Use labelled final scores for training; the oracle corpus supplies move
sets for checks.

Run the bounded fixture twice and compare its declared output:

```sh
python3 tools/reversi-ai-training/training.py train \
  --manifest tools/reversi-ai-training/fixtures/tiny-winner-empty-manifest.json \
  --artifact /tmp/pattern-artifact.json --report /tmp/pattern-report.json
python3 tools/reversi-ai-training/training.py validate --artifact /tmp/pattern-artifact.json
```

Large datasets and mutable optimizer caches belong outside the checkout. A real
manifest must pin each data file digest and each record's source, license, and
source digest.

The emitted artifact has only sparse integer tables, a fixed
60-phase/64-feature contract, per-feature bounds no greater than one, and
canonical SHA-256 identity fields.

## Project-owned random-game baseline inputs

新規production入力は下記のinput-bundle経路と0051の固定予算を使う。
この節の直接起動例と旧0032の実測だけでは新bundleの生成経路・資源gateを満たさない。

`random_inputs.py` draws complete legal games from the canonical initial board.
Its frozen manifest pins the exact clean producer checkout, merged-main base,
and digests of the generator and imported game/trainer modules, plus seed,
split game ids, random and split rules, `CC0-1.0` provenance, record start and
turn cap.

Defaults are 2,048 train, 256 validation, and 256 held-out games;
every split must cover opening, midgame, and endgame. The validation file is
separate from training and held-out inputs, with all production files stored
outside the checkout.

First run a small pilot with the same generator and use `/usr/bin/time -v` to
record elapsed time and peak memory use.

Set a production wall-clock and peak-memory cap from that measurement before freezing the production
manifest. If the estimated production run exceeds either cap, choose new
counts and freeze a new manifest before generation.

```sh
make pattern-random-prepare RANDOM_INPUT_MANIFEST=/tmp/random-pilot/manifest.json \
  RANDOM_INPUT_TRAIN_GAMES=4 RANDOM_INPUT_VALIDATION_GAMES=2 RANDOM_INPUT_HELD_OUT_GAMES=2
/usr/bin/time -v make pattern-random-generate \
  RANDOM_INPUT_MANIFEST=/tmp/random-pilot/manifest.json RANDOM_INPUT_OUTPUT_DIR=/tmp/random-pilot/output
make pattern-random-verify \
  RANDOM_INPUT_MANIFEST=/tmp/random-pilot/manifest.json RANDOM_INPUT_OUTPUT_DIR=/tmp/random-pilot/output
```

Use fresh paths for production. `prepare` refuses to overwrite a manifest;
`generate` refuses a nonempty output directory and writes `report.json` last.
Only a successful `verify` establishes complete input evidence.

```sh
make pattern-random-prepare RANDOM_INPUT_MANIFEST=/absolute/path/input-manifest.json
make pattern-random-generate RANDOM_INPUT_MANIFEST=/absolute/path/input-manifest.json \
  RANDOM_INPUT_OUTPUT_DIR=/absolute/path/inputs \
  RANDOM_INPUT_PROGRESS_EVERY=1
make pattern-random-verify RANDOM_INPUT_MANIFEST=/absolute/path/input-manifest.json \
  RANDOM_INPUT_OUTPUT_DIR=/absolute/path/inputs
make pattern-random-train RANDOM_INPUT_MANIFEST=/absolute/path/input-manifest.json \
  RANDOM_INPUT_OUTPUT_DIR=/absolute/path/inputs \
  RANDOM_INPUT_ARTIFACT=/absolute/path/baseline.json \
  RANDOM_INPUT_TRAIN_REPORT=/absolute/path/baseline-report.json \
  PATTERN_PROGRESS_EVERY=1
```

Record the SHA-256 of the generator manifest, all output files, trained
artifact and trainer report. The trainer report measures held-out error only;
compare that error against zero-weight predictions on the same held-out rows.
Playing strength needs separate match evidence.

For 0019, record the exact baseline artifact and validation input
(`inputs/validation.jsonl`) paths and digests, while reserving the 0018 openings
for its acceptance run.

The trainer writes flushed stderr progress for validated and prediction-checked
records, with start and done boundaries for loading, aggregation, metrics, and
publication. `PATTERN_PROGRESS_EVERY=N` is a positive interval override;
diagnostics never change the artifact or report bytes.

## Winner-empty input bundle（0050/0051）

`input_bundle.py`は既存random generator/trainerを再利用し、生成経路と原本をoffline再構成する。
署名や承認ファイルは不要。merged-mainのclean producer、全出力SHA、CLIのsource/Cargo.lock/
release build recipe/binary SHAをpinする。縮小入力は常にtoolingである。
[保存方式と信頼範囲](../../docs/references/reversi-ai-training-input-bundle.md)も参照する。

実処理は0051で人間がstageごとに起動する。agent/CIは実2560局・実Oracle・実pilotを
起動・監視しない。生成出力6ファイルは`generated/`だけへ置き、manifest、logs、baseline、
corpus、Oracle原本、probeは兄弟directoryへ保存する。Linuxのprocess groupを1秒ごとに
観測し、wall/RSS超過・metric取得不能で停止する。観測RSSは瞬間最大値ではない。
SIGTERM中断もworker groupの停止・回収と失敗原本保存を行う。
`--heartbeat-seconds`既定5、内部`--progress-every`既定1・正数のみ、最終単位を必ず表示する。

| stage | wall秒 | 観測RSS |
| --- | ---: | ---: |
| calibration-generate / calibration-verify / calibration-train | 120 / 120 / 300 | 256MiB / 512MiB / 1GiB |
| generate / verify / train | 600 / 1200 / 1800 | 1GiB / 2GiB / 3GiB |
| corpus / oracle | 120 / 4200（rootごと300） | 256MiB / 3GiB |
| bundle-verify / cli-probe | 2400 / 10 | 3GiB / 3GiB |

合計10870秒は予算であり予測時間ではない。8局calibrationは4/2/2、productionは
2048/256/256局で固定する。失敗時は原本を残し、新directoryでstageを最初から再実行する。
途中game/trainer/Oracleのresumeと後続stage自動起動はない。

corpusのsplit除外keysはJSONLを1行ずつ読み込み、全recordをメモリへ展開しない。
256MiB上限は維持する。旧producerでRSS超過した失敗原本と成功済み前stageは保存する。
修正producerはマージ後のclean checkoutで新runを準備する必要がある。
全stageとgeneratorは同じsource identityを要求するため、旧manifestに修正コードを
差し込む、原本のSHAを書き換える、corpusだけ別producerで継続することはできない。

以下はmerged clean checkoutで準備するstage入口の例。実path/seedは0051でfreezeする。
CLI buildは準備工程として次の固定recipe入口で原本とreceiptを保存する。

```sh
rtk python3 tools/reversi-ai-training/input_bundle.py build-cli \
  --output-dir /absolute/run/cli-build
rtk python3 tools/reversi-ai-oracle/oracle.py prepare-runtime \
  --output-dir /absolute/run/oracle-runtime
```

stageは構造化requestの入力を自動pinし、producer workerを固定する。
追加の前stage reportを`--input`でpinする。任意argvをstageとして実行しない。
以下のrequestを`/absolute/run/requests/generate.json`に保存する。

```json
{"generator_manifest":"/absolute/run/generator-manifest.json","output_dir":"/absolute/run/generated","progress_every":1}
```

```sh
rtk python3 tools/reversi-ai-training/input_bundle.py prepare-stage \
  --manifest /absolute/run/manifests/generate.json --stage generate \
  --request /absolute/run/requests/generate.json \
  --input /absolute/run/stages/calibration-train/report.json
# 人間が単独で起動する
rtk make pattern-input-bundle-run-stage \
  INPUT_BUNDLE_MANIFEST=/absolute/run/manifests/generate.json \
  INPUT_BUNDLE_STAGE_OUTPUT=/absolute/run/stages/generate
```

generator manifestは実行前にpinする。全量generate→verify→trainは別stageとし、
生成後のrecord数とsplit SHAをtrainer-stage manifestへpinする。calibrationも別seedと出力先で行う。
`--input`には直前の必要stageの`report.json`を渡す（calibration-generateのみ前stage不要）。
cli-probeはtrain、bundle-verifyはoracleとcli-probeの両reportを要求する。
requestのfieldは次のとおり。全pathは絶対path、reservationは下記のJSON object。

| stage（calibration prefixも同じfields） | request fields |
| --- | --- |
| generate | generator_manifest, output_dir, progress_every |
| verify | generator_manifest, generator_dir, progress_every |
| train | generator_manifest, generator_dir, artifact, report, record_total, progress_every |
| corpus | generator_manifest, generator_dir, seed, output_dir, reservation, progress_every |
| oracle | corpus_dir, binary, oracle_cwd, output_dir, progress_every（productionはruntime_receiptも必要） |
| cli-probe | validation, artifact, cli, output_dir, reservation |
| bundle-verify | bundle_manifest, cli, report |

```json
{"state":"not-yet-selected","artifact":null,"keys":[]}
```

独立corpusは三splitと実予約suiteがある場合だけそのkeysを除外してscore観測前に固定する。
Oracleは12 rootを個別解析しraw problem/mapping/argv/cwd/stdout/stderr/exit/runtimeを保存する。
`prepare-runtime`は固定archiveを照合してbuild/version確認し、archive原本とruntime receiptを保存する。
receiptのbinary/cwdをoracle requestへ設定し、`runtime_receipt`にはそのreceiptの絶対pathを指定する。
receiptなしのfake runtimeは件数やprofile名にかかわらずtoolingに限る。
CLIは最初の適格validation openingを事前選択し、固定の小予算でresetと合法手をprobeする。

完了したstage原本を用いて`finalize --help`の全path引数を設定し、completion bundleと
検証reportを最後に保存する。`verify`はCLI/Oracleを起動せず全producer出力を再構成する。

```sh
rtk python3 tools/reversi-ai-training/input_bundle.py finalize \
  --manifest /absolute/run/bundle.json --report /absolute/run/bundle-report.json \
  --generator-manifest /absolute/run/generator-manifest.json \
  --generator-dir /absolute/run/generated \
  --baseline-artifact /absolute/run/baseline/artifact.json \
  --baseline-report /absolute/run/baseline/report.json \
  --corpus-dir /absolute/run/corpus --oracle-dir /absolute/run/oracle \
  --cli /absolute/checkout/target/release/reversi-ai-cli \
  --build-receipt /absolute/run/cli-build/build.json \
  --cli-probe /absolute/run/probe/cli-probe.json --stage-reports /absolute/run/stages
rtk make pattern-input-bundle-verify \
  INPUT_BUNDLE_MANIFEST=/absolute/run/bundle.json \
  INPUT_BUNDLE_CLI=/absolute/path/reversi-ai-cli
# 最終bundle-verify requestをprepareして人間がrun-stageを起動し、
# /absolute/run/stages/bundle-verify/report.jsonの成功を確認してからprepareする
rtk make pattern-pilot-prepare \
  PILOT_INPUT_BUNDLE=/absolute/run/bundle.json \
  PILOT_BUNDLE_VERIFICATION_RECEIPT=/absolute/run/stages/bundle-verify/report.json \
  PILOT_CANDIDATE_EXECUTABLE=/absolute/path/reversi-ai-cli \
  PILOT_MANIFEST=/absolute/pilot/manifest.json
```

0018 suiteは候補選定後に作るため、それまでは`not-yet-selected`と空予約keysを保存する。
実`reserved`状態はversioned artifact/path/digestとnonempty keysが必要。
bundle/pilot/0019の露出keysは後段0018の開局root衝突検査に渡す。
旧pilot schemaは凍結producerでtoolingとして検証し、新schemaのproduction bundleだけが
改善判定の入力gateを通せる。入力完成だけでは0037成功や0019 freezeを認めない。
完成bundleの最終資源gateは`bundle-verify` requestをprepareし、そのstageを人間が起動する。
pilotはこの成功receiptをbundleとは別にpinし、bundle/CLI identityと資源上限を再検査する。
finalizeや直接verifyだけではpilot入力gateへ進めない。欠損・失敗・不一致receiptは拒否する。
上の直接`verify`は既に完成した不変出力を受け取った後のoffline検証にも利用できる。

## One bounded reinforcement cycle

Build a project-owned `reversi-ai-cli` from the accepted, merged source commit.
Keep the baseline artifact, a separate licensed validation JSONL, and all
outputs outside the checkout. Validation rows use the training record schema,
`split: "validation"`, and a `source` distinct from the later 0018 opening
suite.

A versioned tiny validation input and fake CLI under `fixtures/` exercise the
protocol in unit tests. They are too small for strength evidence.

Freeze a manifest. The Make defaults record 64 self-play games in 32
color-swapped D4 pairs and a separately generated 50-game candidate match;
only a result above 25 match points continues to 200 games.

The production seed is newly generated and recorded in the manifest. It also
records six opening plies, the
accepted 12/12/12 match depth and 16-empty exact threshold, disabled book, a
five-minute per-move search limit, ten-million-node cap, 310-second protocol
timeout, and 7,680 total decisions.

Schema 6 gives each search setting its own prepare argument and Make variable.

| Setting | Make variable | Prepare argument | Range | Default |
| --- | --- | --- | --- | --- |
| Opening depth | `REINFORCEMENT_SELF_PLAY_OPENING_DEPTH` | `--self-play-opening-depth` | 1–64 | 12 |
| Midgame depth | `REINFORCEMENT_SELF_PLAY_MIDGAME_DEPTH` | `--self-play-midgame-depth` | 1–64 | 12 |
| Endgame depth | `REINFORCEMENT_SELF_PLAY_ENDGAME_DEPTH` | `--self-play-endgame-depth` | 1–64 | 12 |
| Exact threshold | `REINFORCEMENT_SELF_PLAY_EXACT_EMPTY` | `--self-play-exact-solver-empty-squares` | 0–30 | 16 |

Use midgame depth 8 when needed, or exact threshold 0 to disable solving.
Thresholds such as 18, 20, 22, and 24 set the number of empty squares at which
exact search starts.

The defaults are `12/12/12` with exact16. Before the larger TrainedEvaluator
learning batch, measure search-engine and game-harness throughput with
`StrategicEvaluator`: set all three phase depths to `8`, keep exact16 and cache
scope `turn`. This is a directional heuristic with comparable per-position
evaluation cost. The efficiency sample therefore needs no TrainedEvaluator
artifact and does not claim trained-model strength or evaluator cost.

Run all eight fixed games to completion. Record the mean goal of 180 seconds
and the nearest-rank P95 review point of 300 seconds. These times guide engine
tuning before a large learning batch. They do not stop a game.

The per-decision CLI response timeout is separate. It can detect a search that
stops responding. The 180/300-second whole-game references never stop a game
or limit the full training batch.

The measurement manifest freezes the per-decision search limit, node cap, and
protocol watchdog. A failed or interrupted game is not a completed timing
sample. These settings do not impose a whole-game time cap.

Candidate matches, corpus regret, and later 0018 acceptance retain 12/12/12
and exact threshold 16. The manifest/report freeze all self-play settings, CLI SHA-256,
resource limits, and the turn cache policy. Flexible settings do not clear the
production freeze or its independent correctness gates.

New prepare/run and regret adoption require schema 6. Completed schema 3/4/5 reports require `verify --legacy-offline`; their frozen
producer replays the original raw disc-difference teachers. Schemas 3/4 retain
12/(8|12)/12 and exact 16; schema 5 retains its flexible settings.

Keep failed evidence from an interrupted schema 3/4 run.

Start a new schema 6 run with a separate manifest and output directory. Changing a manifest
after completion fails the report identity checks. Versions 1/2 are unsupported.

All accepted manifests pin `new_game-v1` and the binary digest. Prepare checks
the reset acknowledgement. Each player resets before every game, and the
verifier checks those reset events.

Set time and node caps explicitly if the host needs different limits. The
match profile still requires depths 12/12/12 and the 16-empty threshold. The
protocol timeout must exceed the search time limit, and the resulting manifest
is immutable.

```sh
make pattern-reinforcement-prepare \
  REINFORCEMENT_BASELINE_ARTIFACT=/absolute/path/baseline.json \
  REINFORCEMENT_VALIDATION_INPUT=/absolute/path/validation.jsonl \
  REINFORCEMENT_CANDIDATE_EXECUTABLE=/absolute/path/reversi-ai-cli \
  REINFORCEMENT_VALIDATION_SOURCE=project-owned-validation-v1 \
  REINFORCEMENT_MANIFEST=/absolute/path/cycle-manifest.json
```

A human starts the following long-running command in another terminal and
stops it by terminating that process.

A failed or interrupted cycle has no valid `report.json`; its 50-game checkpoint is diagnostic only, never resume input.
Start over from self-play in a fresh output directory. `run` rejects a
nonempty directory, including one containing a checkpoint.

An agent and the test targets leave this run to the human operator.

```sh
make pattern-reinforcement-run \
  REINFORCEMENT_MANIFEST=/absolute/path/cycle-manifest.json \
  REINFORCEMENT_OUTPUT_DIR=/absolute/path/cycle-output \
  REINFORCEMENT_PROGRESS_EVERY=1
```

The runner writes flushed stderr diagnostics: one completed-game line by
default, plus start and done lines for each later stage. `N/total` counts
individual games.

Use a positive `REINFORCEMENT_PROGRESS_EVERY=N` to log every Nth game and the
final game. Progress stays on stderr, separate from the candidate protocol and
output files; final verification is still required.

After the human run finishes, a later task validates the immutable outputs and
records the SHA-256 of the manifest, five output files, and regret report.

The verifier replays every legal move, recomputes each game digest and the bounded
update, checks validation exclusions, the checkpoint, match points, and selection.
The report includes validation position keys for 0018 to compare with its
acceptance suite and the replayed self-play positions.

Validation MSE is diagnostic only. The candidate is selected only after more
than 25 match points at 50 games and more than 100 at 200 games; otherwise the
baseline wins.

```sh
make pattern-reinforcement-verify \
  REINFORCEMENT_MANIFEST=/absolute/path/cycle-manifest.json \
  REINFORCEMENT_OUTPUT_DIR=/absolute/path/cycle-output
make pattern-reinforcement-regret \
  REINFORCEMENT_MANIFEST=/absolute/path/cycle-manifest.json \
  REINFORCEMENT_OUTPUT_DIR=/absolute/path/cycle-output \
  REINFORCEMENT_REGRET_REPORT=/absolute/path/corpus-regret.jsonl
```

The regret command uses the frozen CLI and selected artifact with the frozen
search controls and protocol timeout under oracle profile
`strong-engine-hcap-v1`. It reads the
existing oracle corpus only; the 0018 held-out openings stay unopened until
their separate acceptance run.

## Training method pilot (0037)

The pilot tool fixes the full-size counts at 64 games, 7,680 teacher rows and
200 match games, then divides by ten and rounds down to caps of 6/768/20.
Only unique rows passed to the one bounded weight update count as teachers.

Six legal Black-start games produce terminal winner-empty teachers.
Ten other legal openings are each played twice, with the players swapping seats.

The frozen search settings are 8/8/8 for self-play and 12/12/12 for match and
corpus choices, all with exact16 and turn cache scope.
The teacher is the completed project-AI game's final value.

Random rollout labels and per-position exact scores are separate label types.
Read the [method review](../../docs/references/reversi-ai-training-method-review.md)
for pinned sources and the reason for this choice.

Prepare needs a format2 baseline and its original trainer manifest, separate
schema2 validation and held-out rows, plus the Oracle corpus and saved golden values.
Pin these inputs and the accepted CLI before running.

Also supply a reserved-opening file with
`{"schema_version":1,"position_keys":["<canonical-board>:B", ...]}`.
The key helper is `training.canonical_position_key`.

Use the reserved 0018 keys without playing its suite.
Keep real inputs outside the checkout and generate new winner-empty data under
a separate plan that a human runs.

Prepare rejects old format1 baselines and raw-disc labels.

For the full pilot, one human-started command can prepare the immutable
manifest, run the six self-play games and one bounded update, play all twenty
comparison games, and independently replay the saved output. It requires the
successful 0051 bundle-verification receipt and the CLI binary pinned by that
bundle. It does not regenerate 0051 inputs. `PILOT_RUN_ROOT` must be a new
absolute path outside this checkout; the command writes `manifest.json` and
the `output/` directory beneath it. Use a new path after a failed run so any
retained manifest and partial output remain available.

This command uses the completed 2026-10-17 0051 run:

```sh
rtk make pattern-pilot-execute \
  PILOT_RUN_ROOT=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0037-20261018-01 \
  PILOT_INPUT_BUNDLE=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0051-20261017-02/completion/bundle.json \
  PILOT_BUNDLE_VERIFICATION_RECEIPT=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0051-20261017-02/stages/bundle-verify/report.json \
  PILOT_CANDIDATE_EXECUTABLE=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.worktrees/reversi-adventure@feat-reversi-ai-winner-empty-input-run-retry/target/release/reversi-ai-cli
```

Progress goes to stderr by default after each completed game, with the same
positive `PILOT_PROGRESS_EVERY` rate control as the separate run command. The
command prints the verified report path and digest to stdout after offline
reconstruction succeeds. A nonzero exit stops the pipeline and preserves any
manifest/output already produced.

```sh
make pattern-pilot-prepare \
  PILOT_MANIFEST=/absolute/path/pilot/manifest.json \
  PILOT_BASELINE_ARTIFACT=/absolute/path/baseline.json \
  PILOT_BASELINE_MANIFEST=/absolute/path/inputs/trainer-manifest.json \
  PILOT_CANDIDATE_EXECUTABLE=/absolute/path/reversi-ai-cli \
  PILOT_VALIDATION_INPUT=/absolute/path/inputs/validation.jsonl \
  PILOT_HELD_OUT_INPUT=/absolute/path/inputs/held_out.jsonl \
  PILOT_RESERVED_OPENINGS=/absolute/path/reserved-0018-keys.json \
  PILOT_CORPUS=/absolute/path/winner-empty-corpus.jsonl \
  PILOT_GOLDEN=/absolute/path/strong-profile-golden.jsonl
```

Defaults are seed 20261014, six opening plies, 300000 ms and 10000000 nodes
per decision, with a 310-second reply timeout.
The time and node caps limit each search; they do not bound the whole batch.

To change them, set `PILOT_SEED`, `PILOT_OPENING_PLIES`, `PILOT_TIME_LIMIT_MS`,
`PILOT_NODE_LIMIT` and `PILOT_DECISION_TIMEOUT_SECONDS` before prepare.
Each new setup needs a fresh manifest and output folder.

Prepare checks the reset reply to confirm that the CLI accepts the baseline.

For phase-by-phase operation, a human starts the real run:

```sh
make pattern-pilot-run PILOT_MANIFEST=/absolute/path/pilot/manifest.json \
  PILOT_OUTPUT_DIR=/absolute/path/pilot/output PILOT_PROGRESS_EVERY=1
```

Stop by ending that process and keep failed output for diagnosis.
Restart in a fresh folder, since the tool cannot resume partial runs.

The final report is saved last, after all six self-play and twenty match games
and all metrics finish.
Agents leave startup, waiting and monitoring of the real batch to the human.

After the human supplies completed immutable output:

```sh
make pattern-pilot-verify PILOT_MANIFEST=/absolute/path/pilot/manifest.json \
  PILOT_OUTPUT_DIR=/absolute/path/pilot/output
```

The offline check replays every opening and move, checks all ten seat-swap pairs,
then rebuilds the unique teachers, weights, errors, regret and match points.
It also checks each input and output digest.

Corpus values come from the saved Oracle golden file, while the runner records
project CLI choices without new Oracle solves.
The offline check starts no process.

## 0019 production cycle

The 0019 production path uses one human-operated command. It consumes a
completed 0051 bundle and verification receipt, pins every input and executable,
then runs the eight receipt-backed phases through offline verification. The
default counts are 64 self-play games, 200 baseline-comparison games, and 20
direct Oracle-match games. All counts must be even; the Oracle match must be
positive. The bounded maxima are 64 self-play, 200 comparison, and 200 Oracle
games. `pattern-pilot-execute` remains the six-game, twenty-comparison
bounded pilot with no direct Oracle match.

Use a new absolute run root outside the checkout. The command reports its
pilot-grounded core estimate and representative Oracle/project search timings
before it begins the phases:

```sh
rtk make pattern-reinforcement-execute \
  REINFORCEMENT_RUN_ROOT=/absolute/path/0019-run \
  REINFORCEMENT_INPUT_BUNDLE=/absolute/path/0051/bundle.json \
  REINFORCEMENT_BUNDLE_VERIFICATION_RECEIPT=/absolute/path/0051/bundle-verify/report.json \
  REINFORCEMENT_CANDIDATE_EXECUTABLE=/absolute/path/reversi-ai-cli \
  REINFORCEMENT_ORACLE_BINARY=/absolute/path/Egaroucid_for_Console.out
```

Override counts without editing Python source by setting
`REINFORCEMENT_SELF_PLAY_GAMES`, `REINFORCEMENT_COMPARISON_GAMES`, and
`REINFORCEMENT_ORACLE_GAMES`. Use an even number for every count. The baseline
comparison stops after 50 games when the candidate has 25 or fewer match
points; otherwise it completes the requested count. Selection still requires
strictly more than half the actual match points, so a tie selects the baseline.
The raw updated candidate always plays the diagnostic Oracle match, regardless
of selection.

Every successful phase writes a receipt over its outputs. A failure retains its
partial files and failure record. To retry a phase, keep the same run root and
verified input and executable identities, and set
`REINFORCEMENT_RESUME_FROM` to one of `input-verification`, `self-play`,
`candidate-update`, `baseline-match`, `candidate-selection`, `corpus-regret`,
`oracle-match`, or `offline-verification`. The selected phase gets a new
numbered attempt directory. The runner verifies each predecessor's receipt,
outputs and original settings before reuse. The manifest remains unchanged;
each new attempt records its effective settings, input and predecessor digests,
and the complete 40-character execution commit SHA. Successful receipts and
failure records both bind that provenance. A different clean source commit may
resume the run; a dirty checkout is rejected before searches start.

Choose settings on each invocation. `PILOT_DECISION_TIMEOUT_SECONDS` and
`PILOT_PROGRESS_EVERY` apply from the selected phase onward without rerunning
successful predecessors. Other changes require the following earliest phase:

| Changed setting | Earliest resume phase |
| --- | --- |
| `PILOT_SEED`, `PILOT_OPENING_PLIES`, `REINFORCEMENT_SELF_PLAY_GAMES` | `self-play` |
| `REINFORCEMENT_COMPARISON_GAMES` | `baseline-match` |
| `REINFORCEMENT_ORACLE_GAMES` | `oracle-match` |
| Shared `PILOT_TIME_LIMIT_MS` or `PILOT_NODE_LIMIT` | `self-play` |

When several settings change, select the earliest affected phase. Changing
verified input or executable identities requires a new run root.

For an Oracle timeout, resume at `oracle-match` with the chosen new timeout.
The runner checks the immediately preceding failed attempt's contiguous
completed game prefix against its openings, profiles, input identities and
game digests. It copies verified completed games into the new attempt and
starts the first unfinished game from its opening. Global game, pair and
member numbers stay unchanged. Each game's provenance identifies the attempt,
commit and effective settings that produced it, including carried games;
the new timeout applies to newly played games. The old attempt and its partial
outputs remain unchanged, including after repeated failures.

The preserved schema-2 run `0019-20261020-02` can use this path with its original
successful predecessors and seven completed Oracle games. After setting
`ORACLE_RETRY_TIMEOUT_SECONDS` to the operator's chosen positive timeout
(greater than the candidate search limit), a human can run the following from
a clean checkout containing this implementation:

```sh
rtk make pattern-reinforcement-execute \
  REINFORCEMENT_RUN_ROOT=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0019-20261020-02 \
  REINFORCEMENT_INPUT_BUNDLE=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0051-20261017-02/completion/bundle.json \
  REINFORCEMENT_BUNDLE_VERIFICATION_RECEIPT=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0051-20261017-02/stages/bundle-verify/report.json \
  REINFORCEMENT_CANDIDATE_EXECUTABLE=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.worktrees/reversi-adventure@feat-reversi-ai-winner-empty-input-run-retry/target/release/reversi-ai-cli \
  REINFORCEMENT_ORACLE_BINARY=/home/yoske/.cache/reversi-adventure/egaroucid/7.8.1/bin/Egaroucid_for_Console.out \
  REINFORCEMENT_SELF_PLAY_GAMES=64 REINFORCEMENT_COMPARISON_GAMES=200 REINFORCEMENT_ORACLE_GAMES=20 \
  PILOT_SEED=20261014 PILOT_OPENING_PLIES=6 PILOT_TIME_LIMIT_MS=300000 PILOT_NODE_LIMIT=10000000 \
  PILOT_DECISION_TIMEOUT_SECONDS="${ORACLE_RETRY_TIMEOUT_SECONDS:?Set the retry timeout in seconds}" \
  REINFORCEMENT_RESUME_FROM=oracle-match
```

The manifest preserves the original source commit and frozen input identities;
attempt provenance records the commit actually used for each phase. The final
`report.json` is published only after offline replay succeeds. It contains the
selected artifact digest and relative path, actual game counts,
validation and corpus-regret metrics, the baseline comparison, Oracle match
summary, and exposure keys for later 0018 opening checks. `match.json` retains
every Oracle game and its configured and completed search depth and exactness
for each decision. A human starts the production command and supplies its
completed immutable output before any 0018 freeze decision.

Corpus rows that overlap training, reserved roots or played boards are excluded
with IDs; at least one separate legal root must remain.
Validation and held-out exclusions also cover the random opening moves.

Offline verification reconstructs outputs with each producing attempt's settings
and commit provenance, checks predecessor and game provenance digests, and
rejects mismatches. Legacy schema-2 receipts retain their manifest-derived
settings and commit; their bytes and digests are preserved during resume.

Progress goes to stderr and shows each completed game by default.
Set a positive `PILOT_PROGRESS_EVERY=N` to print less often; the final unit always prints.

The main success rule is lower held-out MSE, with validation MSE and mean regret
no more than 10% worse than baseline and at least 10/20 match points.
A zero baseline must stay zero.

Both success and failure retain the candidate and raw output.
Fixtures use `PILOT_INPUT_KIND=fixture` to mark their results as tool checks.

旧schema1は`PILOT_INPUT_KIND=production`でも`tooling_only=true`、
`strength_inputs=false`、`improvement_observed=false`を維持する。
新schema2は`PILOT_INPUT_BUNDLE`を指定し、merged producerの全対局/学習再現と
Oracle原本再解析・CLI build identityを通したproduction入力だけで入力gateを有効にする。
`PILOT_BUNDLE_VERIFICATION_RECEIPT`も必須で、最終bounded検証の成功原本をpinする。
ハッシュはbytesの照合であり生成者の暗号学的認証ではない。
検証済み入力に加えて実pilotの全対局・独立指標・保存出力再構成が成功したときだけ
次の0019 manifestを準備できる。`production_authorized=false`は維持する。

The [tooling verification record](../../docs/references/reversi-ai-training-pilot-tooling.md)
tracks implementation evidence. The new-contract production bundle and its
verification receipt are recorded in the
[0051 run record](../../docs/references/reversi-ai-winner-empty-input-run.md).
Plan 0037 remains active until the human-operated pilot and independent result
verification are complete.

## Winner-empty migration and preserved evidence

New trainer manifests and records use schema 2, training-v2, explicit
`score_contract="winner-empty-v1"`, and `target.semantics="winner_empty_v1_for_side"`.

Artifact/feature format 2 uses `score_scale="winner_empty_v1"`; only training-v2
(sparse_mean_v1) or reinforcement-v4 (bounded_td_v1) may produce it.

Random-inputs-v2 emits schema 2 manifests, records, games and reports under
project-owned-random-games-v2. Reinforcement-v4 uses manifest 6 and game/report/
checkpoint 4.

Teachers use the legally replayed terminal board:
`own - opponent + sign(own - opponent) * empty`. Random `black`/`white` and
reinforcement `disc_counts` still count physical discs, with draws scoring zero.

Old source bytes are preserved in `legacy_offline/`, with pinned source digests.
The explicit offline adapter loads these isolated producers for verification:

```sh
python3 tools/reversi-ai-training/training.py validate --legacy-offline --artifact OLD_ARTIFACT
python3 tools/reversi-ai-training/training.py validate --legacy-offline --manifest OLD_TRAINER_MANIFEST
python3 tools/reversi-ai-training/random_inputs.py verify --legacy-offline --manifest OLD_MANIFEST --output-dir OLD_OUTPUT
python3 tools/reversi-ai-training/reinforcement.py verify --legacy-offline --manifest OLD_MANIFEST --output-dir OLD_OUTPUT
```

These entry points verify saved data offline, without CLI calls or data
conversion. Runtime, prepare, train, generate, run, regret-command and
regret-timeout reject old inputs.

Keep old digests and root/minimax scores intact. The source snapshot preserves
the producer bytes, random seeds, source digest, raw labels, policy presence
and report shapes.

Original fixtures stay unchanged. A separate tiny winner-empty fixture stores
four legal random-game replays and their labels for regression checks.
Production data generation, training and 0037/0019/0018 human gates remain frozen.

The bundled random snapshot reproduces the pre-0047 producer. Older production
manifests (including 0032) may pin an earlier producer commit. Check out the
manifest's exact `source_commit` in a separate checkout and point the adapter
to that checkout's original source directory:

```sh
python3 tools/reversi-ai-training/random_inputs.py verify --legacy-offline \
  --legacy-source-dir /original-checkout/tools/reversi-ai-training \
  --manifest OLD_MANIFEST --output-dir OLD_OUTPUT
```

Before import, all three original producer files must match the manifest's
`generator_sha256` and `producer_sources`, after which the original verifier
checks its checkout ancestry and complete output bytes.

Keep the original manifest and digests intact. A source directory with different
producer bytes is rejected; `--legacy-source-dir` requires `--legacy-offline`.

## 0052 optimizer comparison

This command block documents the original completed 0052 training comparison
and its historical `not-run` match result. Keep that source root unchanged; use
the 0053 section below to evaluate its saved Adam candidate.

採用済み0019を再開せず、完了した原本から自前教師3,364行を再構成し、同じ初期baselineで
一回整数更新Aとprojected Adam Bを比較する。人間が長時間runを開始する。
agentは起動・監視せず、完成後にoffline検証する。
[実行記録](../../docs/references/reversi-ai-optimizer-comparison.md)にはtoolingと実比較を分けて残す。

以下はtoolingがマージされたclean checkoutで行う。新CLIは新optimizer provenanceを読み込むため、
比較用にbuildして原本0019のCLIを上書きしない。Oracleは0019 manifestの`oracle_binary.path`と
同じbinaryを使う。新run-rootには既存の0019/0051 rootを指定しない。

```sh
rtk git pull --ff-only
rtk git status --short
rtk cargo build --release -p reversi-ai --bin reversi-ai-cli

# オペレーターが新しいroot・Oracle path・timeoutを選択する。
# timeoutは301..3600秒（candidateの300秒より大きい値）。
export COMPARISON_ROOT=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0052-20261025-01
export COMPARISON_ORACLE=/home/yoske/.cache/reversi-adventure/egaroucid/7.8.1/bin/Egaroucid_for_Console.out
export COMPARISON_TIMEOUT=1800

rtk make pattern-optimizer-prepare \
  OPTIMIZER_RUN_ROOT="$COMPARISON_ROOT" \
  OPTIMIZER_SOURCE_MANIFEST=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0019-20261020-02/manifest.json \
  OPTIMIZER_CANDIDATE_EXECUTABLE="$PWD/target/release/reversi-ai-cli" \
  OPTIMIZER_ORACLE_BINARY="$COMPARISON_ORACLE" \
  OPTIMIZER_TIMEOUT_SECONDS="$COMPARISON_TIMEOUT" \
  OPTIMIZER_LEARNING_RATE=0.01 OPTIMIZER_BATCH=256 OPTIMIZER_EPOCHS=20 \
  OPTIMIZER_SEED=20261025 OPTIMIZER_PATIENCE=5

# 人間が開始する。prepare時と同じclean commitから実行する。
rtk make pattern-optimizer-run OPTIMIZER_RUN_ROOT="$COMPARISON_ROOT" \
  OPTIMIZER_PROGRESS_EVERY=10

# 完成出力だけを独立検証する。CLI/Oracle/学習コマンドを起動しない。
rtk make pattern-optimizer-verify OPTIMIZER_RUN_ROOT="$COMPARISON_ROOT"
```

同じ操作は`rtk python3 tools/reversi-ai-training/pilot.py optimizer-compare prepare|run|verify`
から利用できる。各operationの`--help`で引数を確認できる。
prepareは0051と0019の保存証跡を再構成するため、対戦を起動しなくても時間がかかる。
run開始前にrequested epochs・既知最大batch数・比較/Oracle予定局数を表示する。
進捗形式は`optimizer-compare phase=... epoch=E/Emax batch=B/Btotal games=G/Gtotal elapsed_seconds=S elapsed=DURATION`。
batch出力の既定間隔は10で、phase境界・epoch境界・完成局は必ず出力する。
`elapsed_seconds`と`elapsed`は同じmonotonic測定値を使う。`elapsed`は秒未満を切り捨て、
`0s`、`59s`、`1m00s`、`1h00m00s`、`1d00h00m00s`のように最大単位から表示する。
先頭単位はゼロ埋めせず、途中の単位と秒は二桁にする。

上限は20epochs・教師3,364行・B vs A20局・B vs Oracle最大20局。patience既定5で
整数validation MSEの改善なしなら停止する。整数exportがAのvalidationを厳密に改善しなければ
両対戦を`not-run`とし、B vs Aのmatch pointsが10を超えなければOracleを`not-run`とする。
対戦設定は両project AIとも12/12/12・exact16・turn・bookなし・300000ms/10000000 nodesで固定する。
Oracleも0019と同じbinary/source/profileへ固定する。
held-outとcorpusの悪化10%以内（基準0は0を維持）を含む全gateを満たしたときだけ`improved`になる。
`not-improved`も有効な比較結果で、現行モデルは自動置換しない。

失敗したら同じroot・commit・設定のまま、最後の完成batch/局から再開する。
`OPTIMIZER_RESUME_FROM`には`input-verification`、`control-reproduction`、`optimization`、
`integer-selection`、`matches`、`offline-verification`を指定できる。
指定phase以前の完成receiptが必要で、保存済みphase/checkpoint/完成局は毎回検証する。
不完全batch/局だけをやり直し、完成出力・失敗証跡は削除しない。

```sh
rtk make pattern-optimizer-run OPTIMIZER_RUN_ROOT="$COMPARISON_ROOT" \
  OPTIMIZER_RESUME_FROM=optimization OPTIMIZER_PROGRESS_EVERY=10
```

学習設定・timeout・binary・source commitを変更した実験は別rootでprepareする。
完成rootはrunで再開せずverifyする。`manifest.json`、`prepare.receipt.json`、split snapshots/
audit、phase receipts、`checkpoints/`、`epochs/`、`control.json`、`selection.json`、
`candidate-artifact.json`、`matches/`、`report.json`、`failure-*.json`を保管する。
全完成batchのweights/m/vを保存するため、checkpoint用のディスク領域も確保する。
完成後のreport identity・実指標と判断を記録するまで0052計画を残す。

### 0053: 再学習なしのAdam候補評価

完了済み0052 runのreportとartifactは歴史的証跡として保持する。評価は必ず別の新規rootへ保存し、Adam、teacher生成、epoch選択は再実行しない。candidate CLIとOracle binaryは0052 manifestに記録された絶対pathとSHA-256に一致させる。timeoutはこの評価attempt用に選び、prepareで固定する。timeoutや他の設定を変える場合は新しいevaluation rootを使う。

```sh
export OPTIMIZER_SOURCE_RUN_ROOT=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0052-20261026-01
export OPTIMIZER_EVALUATION_ROOT=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0053-20261026-01

# 0052 manifestのmatches.candidate_executable.pathとmatches.oracle_binary.pathを使う。
export OPTIMIZER_CANDIDATE_EXECUTABLE=/path/from/0052/manifest/reversi-ai-cli
export OPTIMIZER_ORACLE_BINARY=/path/from/0052/manifest/Egaroucid_for_Console.out
export OPTIMIZER_TIMEOUT_SECONDS=1800

rtk make pattern-optimizer-evaluate-prepare

# 人間が開始する。最初の20局は10 opening pairsの座席交換。
rtk make pattern-optimizer-evaluate-run

# 20局のcandidate pointsが10以上の場合だけ、結果を確認して明示的に続行する。
rtk make pattern-optimizer-evaluate-run OPTIMIZER_EVALUATION_EXTEND_TO_200=1

# 200局でcandidate pointsが100を超えた場合だけ、Oracle診断を開始する。
rtk make pattern-optimizer-evaluate-run OPTIMIZER_EVALUATION_RUN_ORACLE=1

# timeout後は同じroot・設定でrunを再実行する。完成済み局を保ち、prefixの続きから進む。
rtk make pattern-optimizer-evaluate-verify
```

20局で9.5 points以下ならそこで完了する。10 pointsなら同じevaluation attemptで180局を追加し、200局で100 pointsは同等、100超だけをbaselineより強い結果とする。Oracle診断は別の人間操作で、0018受け入れ判定には使わない。`verify`はmanifest、source run、candidate artifact、opening、receipt、完成局をオフラインで再構成し、trainer・candidate CLI・Oracleを起動しない。元0052 rootの全ファイルをprepare前後に照合する。

## 0054: 自前データによるtable32学習サイクル

人間向け入口は `start_table32.py prepare|run|resume|verify`。`resume` は同じmanifestを
使う `run` の別名で、引数のhelpには `run` と表示される。tooling実装ではhelpとfixtureのみを
確認し、本番の学習・生成対局・Oracle診断は開始していない。
[方式と未実行境界](../../docs/references/reversi-ai-learning-method-reproduction.md)、
[契約](../../docs/specs/reversi-ai.md#project-owned-table32-pilot-0054)、
[feature catalog](../../docs/specs/reversi-ai-table32-catalog.md)を参照する。

以下は実装PRのマージ後、人間がclean checkoutで実行する手順である。原本0019/0052/0053と
採用モデルはread-onlyで使い、新しいcheckout外rootへ保存する。保存済みの完了証跡と
snapshotを信頼し、過去の対局・学習・reportの完全再生はprepareや再開時に行わない。
これは過去結果を今回再検証したことを意味しない。Oracle runtime receiptは
固定Egaroucid 7.8.1 source archive SHA-256
`173af642276216a284498f8d7e32de23dbb9dc6611686c370b0de3eddbc1238b` を取得・照合し、fresh buildと
runtime identityを記録する `prepare-runtime` のreceiptを使う。既存のreceiptを再利用する場合も
そのruntime binary/resourcesがreceiptと一致していることを確認する。0054は0019 manifestに残る
historical `oracle_binary.sha256` を原本記録として保持するが、実行binaryのdigest一致は要求しない。
receiptが検証するversion/source archive/build recipeと、実際のruntime binary/resourcesのidentityを
0054 manifestに記録する。historical binaryのpathとの一致は要求しない。
candidateも過去の比較で使ったbinaryとの一致を要求せず、今回buildしたsource commitと実binaryの
SHA-256をmanifestに記録する。commitには実際にbinaryをbuildしたclean checkoutのcommitを指定する。
0018対戦profileではなく専用full-solve
profileで最大24 queryのteacher診断を行い、その値を教師へ取り込まない。

```sh
rtk git pull --ff-only
rtk git status --short

# root名、checkout外のbuild directory、検証済みOracle setup receiptを人間が選ぶ。
TABLE32_RUN_ROOT=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0054-20261101-01
TABLE32_BUILD_DIR=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-builds/0054-20261101-01
TABLE32_ORACLE_RUNTIME_DIR=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-oracle-runtime/0054-20261103-02
TABLE32_ORACLE_RECEIPT="$TABLE32_ORACLE_RUNTIME_DIR/runtime.json"

# clean checkoutから専用directoryにbuildし、そのsource commitを記録する。
TABLE32_CANDIDATE_SOURCE_COMMIT="$(rtk git rev-parse HEAD)"
rtk cargo build --release -p reversi-ai --bin reversi-ai-cli --target-dir "$TABLE32_BUILD_DIR"
TABLE32_CANDIDATE_EXECUTABLE="$TABLE32_BUILD_DIR/release/reversi-ai-cli"

# receiptがまだない場合のみ、新しい空directoryへ固定版を取得・検証してbuildする。
rtk python3 tools/reversi-ai-oracle/oracle.py prepare-runtime \
  --output-dir "$TABLE32_ORACLE_RUNTIME_DIR" --timeout 300

rtk python3 tools/reversi-ai-training/start_table32.py prepare \
  --run-root "$TABLE32_RUN_ROOT" \
  --source-manifest /home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0019-20261020-02/manifest.json \
  --source-comparison-root /home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0052-20261026-01 \
  --source-evaluation-root /home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0053-20261026-01 \
  --candidate-executable "$TABLE32_CANDIDATE_EXECUTABLE" \
  --candidate-source-commit "$TABLE32_CANDIDATE_SOURCE_COMMIT" \
  --oracle-runtime-receipt "$TABLE32_ORACLE_RECEIPT" \
  --seed 2026110102 --train-per-prefix 12 --validation-per-prefix 2 --test-per-prefix 2 \
  --early-positions 256 --max-steps 1000 --max-proposals 1000 \
  --decision-timeout-seconds 0 --time-limit-ms 0 --node-limit 0 \
  --max-wall-seconds 259200 --producer-rss-kib 262144 --child-rss-kib 1572864

# 人間が開始する。最初の20局までで一旦停止する。
rtk python3 tools/reversi-ai-training/start_table32.py run \
  --run-root "$TABLE32_RUN_ROOT" --progress-every 10

# 保存原本をoffline再構成する。trainer・candidate CLI・Oracleをspawnしない。
rtk python3 tools/reversi-ai-training/start_table32.py verify \
  --run-root "$TABLE32_RUN_ROOT"
```

規模はprepare引数で固定する。8種類のprefix長それぞれにtrain12/validation2/test2局を
割り当てる既定値で計128局（96/16/16）、序盤は最大256root（preflightの2rootを含む）。
`--early-candidates-per-phase` 既定32、`--pool-sequences` 既定10000、
60phaseそれぞれの `--max-steps` / `--max-proposals` は既定1000である。
探索のtime/node/timeoutは3つとも0で各局面を無制限に待つ。制限する場合は3つとも正数とし、
timeoutは探索時間を超える値とする。run全体のwall/RSS予算は無制限設定でも有効。
これらは実行回数の操作項目であり、未学習phaseや不足データを成功扱いする切替ではない。
candidate binary、Oracle runtime、入力、seed、学習・探索設定、timeout、規模または資源予算を変更する場合は
新rootでprepareする。採用モデル・Godot・Playgroundの既定は自動で変わらない。
[追加の人間指示](../../docs/specs/reversi-ai.md#2026-11-01-追加の人間指示-開始scriptとパラメータによる拡大)は、
toolingが初回規模を超える設定を拒否する旧記述より優先する。大規模化も同じscriptの
seed（既定2026110102）・局数・序盤pool/label数・step/提案数・wall/RSS引数を変更して新rootへ凍結できる。
探索時間・node数・protocol timeoutの既定上限はなく、同一rootの設定は固定する。
拡大runも人間が別途開始し、この実装では実行しない。

RSSは物理メモリに常駐する量で、swapは含まない。取得できないsampleは `resources.json` と
attemptの `completion.json` に欠測として記録し、取得失敗だけでは停止しない。観測できた
値が上限を超えればprocess groupを停止し、未完成単位は再開時にやり直す。

Ctrl-C（SIGINT）/SIGTERMや資源停止ではprocess groupを終了し、完成済みのgame、label、query、
Adam step、export提案のatomic receipt/stateと過去attemptを保持する。同じroot・clean commit・
設定で `resume` するとprepare時に記録したcandidate binaryとOracle runtimeのidentityおよび連続完成prefixを
照合し、未完gameは最後の完成着手から、
未完step/提案は直前の完成stateから再実行する。exportの60秒sliceによる `export-paused` も
同じ再開経路を使う。失敗記録やcheckpointを消して再開しない。

```sh
# 例: generation以前が完成済みの停止runを再開する。
rtk python3 tools/reversi-ai-training/start_table32.py resume \
  --run-root "$TABLE32_RUN_ROOT" --resume-from generation --progress-every 10

# 最初の20局が10/20点以上とverifyで確認された場合だけ、人間が残り180局を許可する。
rtk python3 tools/reversi-ai-training/start_table32.py resume \
  --run-root "$TABLE32_RUN_ROOT" --extend-to-200 --progress-every 10
```

`--resume-from` は `input-verification`、`teacher-preflight`、`generation`、`early-labels`、
`extraction`、`phase-training`、`export`、`diagnostics`、`match20`、`explicit-match200`、
`offline-verification`。指定点より前の不足unitを飛ばせず、verifierが示す再開点を使う。
20局で10点未満なら有効な負の結果として停止し、200局への延長を拒否する。
10点以上でも自動延長せず、200局で100点超だけを `promising-at-pilot-scale` とする。
本計画のOracle対戦は0局で、0018受け入れと候補採用は別判断である。

run実行wallは全attempt累積で既定72時間まで、人間待ちを除く。resumeで予算をリセットしない。
必要なら `run` / `resume` の `--attempt-wall-seconds N` で、その試行だけの経過時間上限を
秒単位で指定できる。0はその試行の時間上限なしを意味する。指定時は過去の試行の累積時間を
その上限から差し引かないため、以前の累積上限に達したrootも、producerと入力が
変更されていなければ再開できる。
省略時は従来の累積上限を使う。選択した値と過去の時間はattemptに記録される。
ここでの経過時間はCPU時間ではなく、Linuxの通常のスリープ中は進まないmonotonic clockで測る。
producer RSSは既定262144KiB、子process群は1572864KiBの観測上限で停止する。
`attempts/` に設定・資源・累積課金・失敗とログdigest、`units/` に連鎖receipt/state、
rootにmanifest/snapshot、candidate artifact、screening/reportとexposure keysを保管する。
通常進捗の `--progress-every` は正整数で既定1。stderr形式は
`table32 phase=PHASE unit=UNIT completed=N total=T elapsed_seconds=S status=STATUS elapsed=DURATION`。
`elapsed_seconds`と`elapsed`は同じmonotonic測定値を使う。`elapsed`は秒未満を切り捨て、
`0s`、`59s`、`1m00s`、`1h00m00s`、`1d00h00m00s`のように最大単位から表示する。
先頭単位はゼロ埋めせず、途中の単位と秒は二桁にする。
phase境界・停止・完了は間隔によらず表示する。

リソースの限られた環境では、prepareに `--phase-start 40 --phase-end 49
--generation-prefix 40` を追加して部分学習できる。split別局数は既存の
`--train-per-prefix`、`--validation-per-prefix`、`--test-per-prefix` で指定する。
`--import-games-from OLD_ROOT` を指定すると、保存済み完成局を学習入力として利用する。
入力元は変更せず、教師設定とsplitの互換性を確認する。検証用とテスト用の局は別に必要。
部分候補は指定区間の後方最近傍の学習済み表を使い、後方に表がない場合は旧評価器へ切り替える。
対象外の序盤labelと完全読みpreflightは省略するが、対局は終局まで続ける。
教師は空き20マス以下を完全読みする。部分候補の対局は深さ4・完全読み閾値0で評価し、
従来の深さ12・閾値16の結果とは区別する。部分評価器対応の新しいcandidate CLIのビルドが必要。
比較用の独立した開始点は8着手以降を使うため、対象区間の `--phase-end` は12以上にする。
対局を後回しにする場合は prepare に `--training-only` を加える。例えば
`--phase-start 0 --phase-end 11 --generation-prefix 0 --training-only` で序盤を
指定できるが、同一開始局面から生成する従来方式ではsplitが不足し得る。下記の0056方式を使う。
生成局数と `--max-steps`、`--max-proposals`、資源上限は従来どおり指定する。
`training-complete` は export と offline verify の完了を表し、対局結果ではない。

### 0056: 序盤のcoverageを限定した部分学習

以下は実装のマージ後に人間が行う例。上記と同様にclean checkoutからCLIをbuildし、
`TABLE32_CANDIDATE_EXECUTABLE`、`TABLE32_CANDIDATE_SOURCE_COMMIT`、検証済み
`TABLE32_ORACLE_RECEIPT` を設定する。rootは未作成の新しいcheckout外パスを選ぶ。
旧0–9 rootの保存局はsplit間で重複するため、この方式の入力には使わない。旧rootや
採用済みモデルは変更しない。prepareとrunは同一のclean producer commitで行う。

```sh
TABLE32_EARLY_ROOT=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0056-early-01
rtk python3 tools/reversi-ai-training/start_table32.py prepare \
  --run-root "$TABLE32_EARLY_ROOT" \
  --source-manifest /home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0019-20261020-02/manifest.json \
  --source-comparison-root /home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0052-20261026-01 \
  --source-evaluation-root /home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs/0053-20261026-01 \
  --candidate-executable "$TABLE32_CANDIDATE_EXECUTABLE" \
  --candidate-source-commit "$TABLE32_CANDIDATE_SOURCE_COMMIT" \
  --oracle-runtime-receipt "$TABLE32_ORACLE_RECEIPT" \
  --phase-start 0 --phase-end 9 --generation-prefix 0 --training-only \
  --opening-coverage --duplicate-limit 10 --coverage-attempt-limit 10000 \
  --seed 2026111701 --train-per-prefix 12 --validation-per-prefix 2 --test-per-prefix 2 \
  --max-steps 1000 --max-proposals 1000 \
  --decision-timeout-seconds 0 --time-limit-ms 0 --node-limit 0 \
  --max-wall-seconds 259200 --producer-rss-kib 262144 --child-rss-kib 1572864

# 人間が開始し、必要なら同じrootで再開する。
rtk python3 tools/reversi-ai-training/start_table32.py run --run-root "$TABLE32_EARLY_ROOT" --progress-every 10
rtk python3 tools/reversi-ai-training/start_table32.py resume --run-root "$TABLE32_EARLY_ROOT" --attempt-wall-seconds 3600 --progress-every 10
rtk python3 tools/reversi-ai-training/start_table32.py verify --run-root "$TABLE32_EARLY_ROOT"
```

3種類の `--*-per-prefix` は各phase・splitで要求する局面数。`--duplicate-limit` は
同じphase・splitで新局面を得ない連続重複の上限で、新局面を採用すると0に戻る。
`--coverage-attempt-limit` は全体の有限試行上限。seedとこれらの値はmanifestに固定される。
上限に達しても合法局面を列挙し尽くした証明にはならない。phase 0は学習値ではなく
全重み0の暫定固定値。その他のphaseはtrainが0なら停止し、要求数未満でもtrainがあれば
続ける。`report.json` の `opening_coverage` で要求数・獲得数・試行・重複・停止理由を、
`coverage.validation_unavailable`、`coverage.test_unavailable`、`coverage.fixed_zero_phases`
で欠測と固定値を確認する。欠測は成功や誤差0ではない。入力・seed・上限を変更する場合は
新rootでprepareし、保存済みunitを削除して同じrootをやり直さない。
`--import-games-from` はこの方式と併用できない。実学習、対局、Oracle診断は人間が別途実行する。

### 部分候補の結合と独立評価

以下は人間が実行する例。`SOURCE_A`、`SOURCE_B` は検証 receipt のある完了 root、
`COMBINED_ROOT` は未作成の checkout 外の絶対パス、`CANDIDATE_CLI` は結合 provenance と
partial evaluator に対応する CLI、`CANDIDATE_COMMIT` はそのソース commit とする。
入力 root は繰り返し指定し、phase の重複は拒否される。過去の not-improved 結果も入力に
選択できる。元 root は変更せず、結合 root の manifest と receipt に来歴を固定する。
phase 0–11 のみの候補は現行の深さ4評価では評価できないため、phase 12 以降を含む
別の完了 root と結合してから prepare する。
prepare と run は同じ clean producer commit で行い、再開時もその commit と入力を保持する。

```sh
python3 tools/reversi-ai-training/table32_combine.py prepare \
  --run-root "$COMBINED_ROOT" --source-root "$SOURCE_A" --source-root "$SOURCE_B" \
  --candidate-executable "$CANDIDATE_CLI" --candidate-source-commit "$CANDIDATE_COMMIT"
python3 tools/reversi-ai-training/table32_combine.py run --run-root "$COMBINED_ROOT" \
  --attempt-wall-seconds 3600 --progress-every 10
python3 tools/reversi-ai-training/table32_combine.py verify --run-root "$COMBINED_ROOT"
```

0056の0–9が完成・検証された後、既存10–59と結合する場合は各原本を指定する。以下の
`COMBINED_ROOT` は新しい未作成rootで、0055の結合済みrootを入力として指定しない。
入力rootのreceipt、identityと互換性はprepare時に再検証される。これは人間が行う独立評価である。

```sh
TABLE32_RUNS=/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/.local/reversi-ai-runs
rtk python3 tools/reversi-ai-training/table32_combine.py prepare \
  --run-root "$COMBINED_ROOT" --source-root "$TABLE32_EARLY_ROOT" \
  --source-root "$TABLE32_RUNS/0054-20261114-phase10-19" \
  --source-root "$TABLE32_RUNS/0054-20261114-phase20-29" \
  --source-root "$TABLE32_RUNS/0054-20261114-phase30-39" \
  --source-root "$TABLE32_RUNS/0054-20261111-partial-01" \
  --source-root "$TABLE32_RUNS/0054-20261114-phase50-59" \
  --candidate-executable "$TABLE32_CANDIDATE_EXECUTABLE" --candidate-source-commit "$TABLE32_CANDIDATE_SOURCE_COMMIT"
rtk python3 tools/reversi-ai-training/table32_combine.py run --run-root "$COMBINED_ROOT" --attempt-wall-seconds 3600 --progress-every 10
rtk python3 tools/reversi-ai-training/table32_combine.py verify --run-root "$COMBINED_ROOT"
```

停止後は同じ設定と入力のまま `resume --run-root "$COMBINED_ROOT"
--attempt-wall-seconds 3600 --progress-every 10` で続ける。入力や固定設定を変更する場合は
新しい root を使う。prepare の `--time-limit-ms`、`--node-limit`、
`--decision-timeout-seconds` と wall/RSS 上限を選択でき、attempt の時間上限は run ごとに選べる。
20局で10点以上なら人間が `resume --run-root "$COMBINED_ROOT" --extend-to-200` を
明示して200局へ延長できる。100点超のみ promising とする。既存の対局点は流用しない。
全60 phase 以外は後方最近傍と S0 fallback を使う partial で深さ4、全60 phase は深さ12。
report に条件と入力ごとの学習設定を残す。全被覆でも従来の full pilot と同一条件や
強度を意味せず、自動採用も0018合格もしない。verify は保存証拠を再構成し外部プロセスを起動しない。

完成出力または有効な停止結果の独立検証と結論記録が残るため、0054計画は保持する。
fixture成功やtoolingのマージを、実学習の完了・強度改善・0018合格とは扱わない。


## 0058 診断・固定序盤教師と後続phaseの被覆

[0056の診断結果](../../docs/references/table32-0056-analysis/README.md)に整数MSE・MAEの図、
機械可読表、6つの元rootと再生成コマンドがある。空splitはnull、phase 0の旧表は固定ゼロ。
診断で参照したtestは後続の最終holdoutに使わない。

[固定コーパス](../../data/table32-opening-corpus/README.md)には0–9の全514,097局面が入る。
盤面shardと教師shardは別に保持する。教師のversion/levelごとに新しいrootを作り、
少数のレベル21測定を先に実施する。教師の設定・時間・RSS・再開については
[ラベルの操作手順](TABLE32-LABELS.md)を参照する。教師・対局の実行は人間が開始する。

### 0–9 固定ラベルで学習

以下はphase 0から始める例。 `runs` はcheckout外の既存保存先、
`labels` は対応するラベルrootの絶対パスとする。複数phaseを指定する場合は、
選択範囲の各phaseに必要なラベルを先に揃える。

```bash
rtk cargo build --release -p reversi-ai --bin reversi-ai-cli
trainer=tools/reversi-ai-training/start_table32.py
cli="$(rtk proxy realpath target/release/reversi-ai-cli)"
build_commit="$(rtk git rev-parse HEAD)"

rtk python3 "$trainer" prepare --data-0058 --run-root "$runs/0058-phase00" \
  --candidate-executable "$cli" --candidate-source-commit "$build_commit" \
  --phase-start 0 --phase-end 0 \
  --fixed-opening-corpus data/table32-opening-corpus --fixed-opening-labels "$labels"
rtk python3 "$trainer" run --run-root "$runs/0058-phase00" --attempt-wall-seconds 43200
rtk python3 "$trainer" verify --run-root "$runs/0058-phase00"
```

`--fixed-opening-limit-per-phase N` はphaseごとに予約を除いた先頭N個のIDを採る。
未指定なら予約を除いた全件を要求する。ラベル未生成、欠落、または選択した成果物の変更で
入力準備を停止する。0018予約済みなら `--reserved-opening-keys` にcanonicalな
`"64文字の盤面:手番"` のJSONLを渡す。phase 0もlabelを学習する。
固定序盤はtrain専用でvalidation/testは欠測とし、件数は `coverage` を読む。
検証は保存済みラベル・行・step・整数exportを照合する。phase 9を全件選ぶと1 phaseに最大434,029行
を読み込むため、少数件の試行から `--producer-rss-kib` とstep上限を見積もる。

### 10–59 自前教師とsplit別の被覆

1 runに1つのgeneration prefixを固定し、対象phaseを分けて準備する。
既定のtrain/validation/testはprefix当たり12/32/32局。以下は後半の短局や重複除外に備え、
64局から最低32 unique行を求める例。最低数は各対象phase・splitで教師行を採用できた異なる局数に適用する。

```bash
rtk python3 "$trainer" prepare --data-0058 --run-root "$runs/0058-phase10-19" \
  --candidate-executable "$cli" --candidate-source-commit "$build_commit" \
  --phase-start 10 --phase-end 19 --generation-prefix 10 \
  --train-per-prefix 24 --validation-per-prefix 64 --test-per-prefix 64 \
  --minimum-train-rows 12 --minimum-validation-rows 32 --minimum-test-rows 32
rtk python3 "$trainer" run --run-root "$runs/0058-phase10-19" \
  --attempt-wall-seconds 43200 --progress-every 10
rtk python3 "$trainer" verify --run-root "$runs/0058-phase10-19"
```

本番規模の前に、別rootで同じprefix・教師設定を使い、各split 1局、最低行1、`--max-steps 1` と `--max-proposals 1` の準備を行い、人間が短いattemptで測る。
`attempts/*/unit-resources.jsonl` の `phase=generation` の完了局ごとの `wall_seconds` と
`attempts/*/completion.json` の `peak_resources` および `rss_incomplete_samples` を確認する。
1局の観測範囲を予定局数に掛けて生成時間幅を見積もり、学習とoffline検証の時間を別に積む。
prefixや残り空き数で費用は変わるため均一な時間は仮定しない。stop後のcheckpointsと
完成済み局を使う場合は同じrootで `resume --attempt-wall-seconds 43200` を使う。
`verify` が不足箇所を示した場合は、必要に応じて `--resume-from PHASE` を渡す。
入力や上限を凍結するprepare設定を変える場合は新規rootを作る。

`report.json` は生成局数、phase到達局数、重複除外前後の行数、手番別、prefix別の偏りと
不足を保存する。prefix開始後の教師判断から学習行を得る。ゲームごとにsplitを固定し、
D4同値でsplitをまたぐ行を除く。最低数不足は成功扱いせず、同じrootで設定を変更できない。
validationは学習制御、testは候補を固定した後の診断。独立対局には過去の診断で露出した
canonical keysを `--exclude-exposure-keys` で追加する。

### 候補の結合と独立対局

学習終了時の `candidate-artifact.json` とoffline receiptを保存する。全60 phaseへの結合には
重複のない元rootを全て指定する。下記の `sources` は2つの部分候補を結合する例で、全60 phaseの候補には残りの元rootを追加する。
明示的に相手を選ぶ0058対局は、それぞれ新しいrootへ保存する。

```bash
compare=tools/reversi-ai-training/table32_combine.py
sources=(--source-root "$runs/0058-phase00" --source-root "$runs/0058-phase10-19")
for opponent in s0 strategic random; do
  rtk python3 "$compare" prepare --run-root "$runs/0058-vs-$opponent" \
    --candidate-executable "$cli" --candidate-source-commit "$build_commit" \
    --opponent "$opponent" --match-pairs 10 --match-depth 12 --match-exact-empty 16 "${sources[@]}"
done
rtk python3 "$compare" run --run-root "$runs/0058-vs-s0" --attempt-wall-seconds 43200
rtk python3 "$compare" verify --run-root "$runs/0058-vs-s0"
```

各条件ですべてのペアを先後交換する。開始局面は10手以降で、固定序盤、指定済みの予約および
学習元rootが記録した露出を外す。過去の結果を除くには `--exclude-exposure-keys` を繰り返し
指定し、0018予約には `--reserved-opening-keys` を使う。ランダムは合法手一様選択でseedを固定する。
各条件の結果を個別に保存する。開局の制約があるため、序盤固定集合の当てはまりや
Playgroundの印象と同一の測定にはならない。

### 保存と復元

固定コーパスと完成したモデルは通常Gitで保持する。候補を保存する場合は新規ファイルとし、
実行manifest、offline receiptと組み合わせて来歴を残す。0019の採用は別の決定とする。
labelはversion/level別の不変rootで圧縮shard、manifest、進捗、失敗記録を保存する。
中間データを共有するときはphase/batch単位で圧縮し、各shardのファイル名、SHA-256と
復元先を保存する。1ファイル50 MiB未満を目標にし、100 MiB超は分割する。通常Gitの総量が
実用的でない場合は保存先と保存していない範囲を記録する。

復元時は元のディレクトリ構造を戻し、SHA-256、labelの `verify`、学習の `verify` の順に
照合する。学習rootのmanifestが絶対パスで固定する入力はその場所に復元する。
一部を再生成する場合は旧shardを上書きせず、新規rootに生成する。
`--data-0058` の実行は、凍結してあるファイルdigestが一致すれば現在のHEADと記録時の
producer/build commitの一致を要求しない。保存済み0054/0056は元runの契約を使う。

## 0060 段階的な局面拡張

新しい scale run は10–59を10–14、15–19、…、55–59の10区間で学習する。
同一区間の整数表を各phaseへ書き出す。0–9は検証済みの0058ラベルから手ごとに学習する。
範囲の指定が14–16なら、14と15–16を別々に学習する。
各phaseの局面・局数下限はそのまま適用する。

以下は10–59の設定例。trainの累積下限はphaseごとに64 → 256 → 1,024、
validationとtestは各32とする。全60枠を学習するには、設定生成前に
`TABLE32_PHASE_START=0` と、検証済みの固定コーパス・ラベルrootの絶対パスを
`TABLE32_FIXED_CORPUS`、`TABLE32_FIXED_LABELS` に設定する。
資源予算は例示値。phase 10–59 の本番手順は後述の0079を参照する。

```bash
# PR が main に入った後、最新 main のクリーンな checkout で実行する。
cargo build --release -p reversi-ai --bin reversi-ai-cli
scale_root="$(mktemp -d /tmp/table32-scale.XXXXXXXX)/run"
scale_config="${scale_root%/run}/settings.json"
python3 - "$scale_config" "$(realpath target/release/reversi-ai-cli)" "$(git rev-parse HEAD)" <<'PY'
import json
import os
import sys
from pathlib import Path

path, executable, commit = sys.argv[1:]
start = int(os.environ.get("TABLE32_PHASE_START", "10"))
end = int(os.environ.get("TABLE32_PHASE_END", "59"))
prefixes = [prefix for prefix in (10, 24, 40) if prefix <= end]
rounds = []
seed = 600000
for train_rows in (64, 256, 1024):
    minimum = {"train": train_rows, "validation": 32, "test": 32}
    shards = []
    for split, batches in (("train", 2 * train_rows // 32), ("validation", 4), ("test", 4)):
        for _ in range(batches):
            shards.append({"split": split, "prefix_lengths": prefixes,
                           "seed_start": seed, "seed_end": seed + 32})
            seed += 32
    rounds.append({"minimum_rows": minimum, "minimum_games": minimum, "shards": shards})
planned_games = sum(len(shard["prefix_lengths"]) * (shard["seed_end"] - shard["seed_start"])
                    for round_config in rounds for shard in round_config["shards"])
config = {
    "candidate_executable": executable, "candidate_source_commit": commit,
    "phase_start": start, "phase_end": end, "rounds": rounds, "no_growth_shards": 3,
    "budgets": {"games": planned_games, "wall_seconds": 3600,
                "producer_rss_kib": 262144, "child_rss_kib": 1572864},
}
if start < 10:
    config["fixed_opening_corpus"] = os.environ["TABLE32_FIXED_CORPUS"]
    config["fixed_opening_labels"] = os.environ["TABLE32_FIXED_LABELS"]
Path(path).write_text(json.dumps(config, indent=2) + "\n")
PY
python3 tools/reversi-ai-training/table32_scale.py prepare --run-root "$scale_root" --config "$scale_config"
python3 tools/reversi-ai-training/table32_scale.py run --run-root "$scale_root"
# 中断から続ける場合に実行する。
# python3 tools/reversi-ai-training/table32_scale.py resume --run-root "$scale_root"
python3 tools/reversi-ai-training/table32_scale.py verify --run-root "$scale_root"
```

ゲーム・時間・メモリ予算で停止した場合は、検証済みの prefix と停止理由を確認する。
同じ予算で中断から再開するには同じ root で `resume --run-root "$scale_root"` を使う。
追加予算、phase 範囲、split 下限を変更する場合は新しい設定と root を作る。
`reuse_shards` に、再利用する完了済み `round-NNN/shard-NNN` の絶対パスを指定する。
記録時とソースが異なる場合は、記録の `producer_commit` のcheckoutを別に用意し、
`reuse_shard_checkouts` にshardの絶対パスからそのcheckoutの絶対パスへの対応を追加する。
例として `"reuse_shard_checkouts": {"/runs/old/round-001/shard-001": "/src/old-producer"}`
を設定する。再利用時は `candidate_executable` に元の教師バイナリとSHA-256が同じ
ファイル、`candidate_source_commit` に元の記録のコミットを指定する。
prepareとoffline verifyは元のソースdigest、教師のバイナリ・モデル・設定、
完了済みの生成履歴を照合するため、再開と検証に必要な元のファイルを保持する。
その時点までに公開した比較の `match-exposure-keys-20.jsonl` または
`match-exposure-keys-200.jsonl` を `exclude_exposure_keys` に入れる。
0018 の予約がある場合は `reserved_opening_keys` に予約 JSONL の絶対パスを指定する。
同じ実験 root の各段階では、これらの引き継ぎは自動で行われる。

教師は prefix 以後の局面から抽出する。phase 10 の不足には prefix 10 の shard が必要。
範囲を広げる場合は例えば prefix 10、24、40 と独立 seed 範囲を指定し、各 phase へ
到達するようにする。shard 内のゲーム数は prefix 数 × 半開 seed 範囲幅。
各 split に到達する独立した生成枠を用意する。

序盤も学習するときは `phase_start` を 0–9 に設定し、`fixed_opening_corpus` と
`fixed_opening_labels` に絶対パスを指定する。各 round の `fixed_limit_per_phase` は
累積の件数上限。準備済み root は追加採点済みバッチを取り込まないため、追加分を
使うときは新しい root を用意する。選択済みのラベルだけが学習に入る。全件を train に
使う phase では独立 validation/test を欠測とする。0058 の採点を続けながら
10–59 の段階を進める場合は、上記の例のように固定ラベル入力を省略する。

単体の学習でも `start_table32.py prepare --phase-grouping five-ply-v1` を既存の
prepare引数に追加して同じ方式を選べる。方式を省略した単体コマンドは手ごとに学習する。

区間ごとの採用行数、異なる生成ゲーム数、D4で正規化した異なる開始局面数をsplitごとに
確認する。行数だけ多い区間では、同じゲームの連続局面や似た開始局面の比重を
phase・prefix別の内訳と一緒に確認する。validationの欠測はnullとして読む。
例えば公開済みの scale 報告と各段階の学習報告を次のように確認する。

```bash
jq '.rounds[] | {round, groups: [.coverage.phase_groups[] |
    {phases, splits: (.splits | map_values({rows, games, starts}))}]}' "$scale_root/report.json"
jq -r '.rounds[].training_report.path' "$scale_root/report.json" |
while IFS= read -r child_report; do
    jq '.phases[] | {phases, integer_train, integer_validation, integer_test, phase_metrics}' "$child_report"
done
```

進捗の学習と整数化の区間先頭、更新・提案の完了数、`elapsed` で時間を確認する。
試行ごとの `attempts/*/resources.json` の `peaks` でproducerと子プロセスの
ピークRSSを確認する。全教師行の抽出と走査にかかる時間とRSSも含めて測る。

### 0079 phase 10–59 の本番学習

本番は [設定雛形](fixtures/table32-middle-late-production.json) から始める。
phase 10–59 を10区間で学習し、各区間の同じ整数表を全50枠へ出力する。
各splitの prefix 10 で phase 10 に到達し、prefix 24・40 で中終盤の開始局面を増やす。
train の累積下限は64→256→1,024、validation/test は各32で、各phaseの局面数と
採用局数の両方に適用する。教師は S0 で深さ11、空き20以下は完全読み。
候補の S0 戦は深さ4・完全読みなしで20局行い、10点以上なら同一候補で200局まで延長する。
最初の段階から本番予算と比較判定に含める。

#### 入力と予算を固定する

以下は Bash で実行する。最新 main のクリーンな Adventure checkout に入り、
`TABLE32_BUNDLE` に checkout 外の新規絶対パスを指定する。
`TABLE32_WALL_SECONDS`、`TABLE32_PRODUCER_RSS_KIB`、`TABLE32_CHILD_RSS_KIB`、
`TABLE32_DISK_BYTES` には operator が決めた正の上限を指定する。
`TABLE32_EXPOSURE_FILES` は既知の対局露出 JSONL の絶対パスを並べた JSON 配列。
実在する0018予約キーがあれば `TABLE32_RESERVATION_FILE` に絶対パスを指定する。
局数の上限と各 round の生成枠は `prepare` の前に `settings.json` で確認・調整する。
半開 seed 範囲を split 間で重ねず、各 split の prefix 10 を確保する。

```bash
set -euo pipefail
bundle="${TABLE32_BUNDLE:?}"
: "${TABLE32_DISK_BYTES:?}"
root="$bundle/run"
script=tools/reversi-ai-training/table32_scale.py
baseline=models/trained/0019-20261020-02.json
test -z "$(git status --porcelain)"
mkdir "$bundle"

cargo build --locked --release -p reversi-ai --bin reversi-ai-cli 2>&1 | tee "$bundle/build.log"
install -m 0555 target/release/reversi-ai-cli "$bundle/reversi-ai-cli"
commit="$(git rev-parse HEAD)"
{
  printf 'source_commit=%s\nbuild=%s\n' "$commit" 'cargo build --locked --release -p reversi-ai --bin reversi-ai-cli'
  rustc -Vv
  cargo -V
  python3 -V
  cargo metadata --locked --no-deps --format-version 1 \
    | jq -r '.packages[] | select(.name == "reversi-ai") | .name + " " + .version'
  sha256sum "$bundle/reversi-ai-cli" "$baseline"
} > "$bundle/build-identity.txt"
printf '%s\n' "$TABLE32_DISK_BYTES" > "$bundle/disk-limit-bytes"

jq --arg cli "$bundle/reversi-ai-cli" --arg commit "$commit" \
  --arg reserved "${TABLE32_RESERVATION_FILE:-}" --argjson exposure "${TABLE32_EXPOSURE_FILES:?}" \
  --argjson wall "${TABLE32_WALL_SECONDS:?}" --argjson producer "${TABLE32_PRODUCER_RSS_KIB:?}" \
  --argjson child "${TABLE32_CHILD_RSS_KIB:?}" '
    .candidate_executable = $cli | .candidate_source_commit = $commit
    | .reserved_opening_keys = (if $reserved == "" then null else $reserved end)
    | .exclude_exposure_keys = $exposure | .budgets.wall_seconds = $wall
    | .budgets.producer_rss_kib = $producer | .budgets.child_rss_kib = $child
  ' tools/reversi-ai-training/fixtures/table32-middle-late-production.json > "$bundle/settings.json"

jq -e '.phase_start == 10 and .phase_end == 59
    and .fixed_opening_corpus == null and .fixed_opening_labels == null' "$bundle/settings.json"
sha256sum "$bundle/settings.json" >> "$bundle/build-identity.txt"
python3 "$script" prepare --run-root "$root" --config "$bundle/settings.json" 2>&1 | tee "$bundle/prepare.log"
```

#### 起動・中断・復元

```bash
python3 "$script" run --run-root "$root" 2>&1 | tee -a "$bundle/run.log"
# Ctrl+C で中断した場合、budget と入力が同じなら残りを再開する。
# python3 "$script" resume --run-root "$root" 2>&1 | tee -a "$bundle/run.log"
python3 "$script" verify --run-root "$root" 2>&1 | tee "$bundle/verify.log"
```

進捗の既定は10単位ごと。各単位を記録する場合は `--progress-every 1` を追加する。
`du -s -B1 "$bundle"` で保管容量を監視し、確保した quota または上限に達する前に中断する。
中断時の `saved-prefix-verified` は検証済みの再開位置を返す。`resource-budget` は
壁時計/RSS、`game-budget` は局数の枯渇を示す。`shards-exhausted` は不足 phase/split を満たす
追加枠の枯渇、`no-unique-growth` は局面の純増停止を示す。
予算や設定を変更する場合は新規 root を使い、互換な完了 shard を上記の再利用手順で引き継ぐ。

バックアップには bundle 全体と、manifest が参照する checkout、予約・露出 JSONL、
再利用 shard と照合用 checkout を含める。停止後にファイルの SHA-256 一覧を作成する。
復元先で manifest に記録された絶対パスを戻し、SHA-256 を照合してから `verify` する。
producer の異なる shard を引き継ぐ場合は元の checkout の source digest に加え、同じ
教師バイナリと設定、score契約、予約、receipt を照合する。

#### 実績と0080への引き渡し

`run.log` の stage と `elapsed_seconds` から教師生成、抽出、学習、整数化、
対局、検証の時間を測る。復元後の `verify` は別に計時する。
`attempts/*/completion.json` から累積の実行時間とピークRSSを、bundle の
`du -s -B1` から保管容量を記録する。比較前に停止した試行も停止理由と使用量を残す。
区間・phase・split 別の件数と MAE/MSE は上記の報告抽出例で確認する。
50手分を10区間で最適化する回数の差と、教師生成を含む総時間を別々に報告する。

0080には root の manifest・最終報告・verify ログに加え、採用判定対象の
`round-NNN/trial-NNN` の manifest・候補・学習報告・オフライン receipt・学習露出、
同じ round の `match` の比較候補・報告・オフライン receipt・累積と対局由来の露出キーを、
CLI/S0 の digest と各ファイルの SHA-256 とともに渡す。
例と準備検証の記録は [0079 運用準備記録](../../docs/references/table32-middle-late-training-readiness.md) を参照する。

### 0081 バックグラウンド学習

Linux のクリーンな Adventure checkout で実行する。初回は 0079 の設定を使い、
CLI をビルドして実行ファイル、ビルド記録、S0 の digest、設定を checkout 外の run root に固定する。
`--target-mse` は石差²の絶対目標。以下の `80` は指定例。

```bash
root=/absolute/path/to/table32-run
script=tools/reversi-ai-training/train_table32.py
python3 "$script" --run-root "$root" --target-mse 80
# 中断や再起動後は同じ root を指定する。
python3 "$script" --run-root "$root"
python3 "$script" --run-root "$root" --verify
```

初回に `--reserved-opening-keys PATH` と、必要に応じて複数の
`--exclude-exposure-keys PATH` を指定する。検証済み shard を再利用する場合や
既存の CLI を使う場合は、0079 の設定雛形をもとに `--config PATH` を指定する。
既存 CLI の source commit は operator の申告として記録する。
標準設定では 0079 と同じ producer・child RSS 上限を使う。初回に
`--min-free-bytes N` で空き容量の下限、`--additional-games N` で初期計画を超える
追加生成の上限、`--match-pairs N` で比較の組数（既定10）を固定できる。
容量不足で停止した場合は空き容量を戻し、同じコマンドで再開する。
CPU 優先度は nice 値10以上で、学習と子プロセスに適用する。運用全体の壁時計上限はなく、
経過と資源使用量は `attempts/` に記録する。

各 Adam 更新を確定すると `table32-training phase=...` が標準出力に出る。
`step` は確定済み更新数、`train_unique` と `train_rows_seen` は区間内の累積、
`validation_mse` と `mse_gap` は凍結した validation の測定値と目標との差を示す。
全区間で目標に達した場合は `target-mse-reached`、新規入力を確保できない場合は
局数上限、shard 枯渇、純増停止の理由を結果に残す。
候補を保存するたびに `table32-comparison` 行を出し、2件目以降は同じ条件で
直前候補と先後を交換する。採用判断は0080の独立対局で行う。

0080には root、`round-*/trial-*/candidate-artifact.json` の候補履歴と学習報告・
offline receipt、`round-*/match/report.json` の対局結果と露出、CLI と S0 の digest、
停止または最新の進捗を渡す。復元では run root に加え、manifest が参照する外部入力と
同じ producer を保存する。

### 0060 の候補を個別に診断する

学習を完了した段階の `trial-NNN` を `--source-root` に指定する。StrategicEvaluator と
一様ランダムの結果は各条件の新しい root に保存する。独立開局の選定には、その候補の
学習露出に加え、以前の比較の `report.json` にある `exposure_keys.path` を
`--exclude-exposure-keys` で渡す。予約済みの 0018 開局は `--reserved-opening-keys` で指定する。

```bash
compare=tools/reversi-ai-training/table32_combine.py
trial=/absolute/path/to/verified/trial-NNN
prior_exposure=/absolute/path/to/previous/exposure-keys-200.jsonl

for opponent in strategic random; do
  output="$runs/0060-diagnostic-$opponent"
  rtk python3 "$compare" prepare --run-root "$output" --source-root "$trial" \
    --candidate-executable "$cli" --candidate-source-commit "$build_commit" \
    --opponent "$opponent" --exclude-exposure-keys "$prior_exposure"
  rtk python3 "$compare" run --run-root "$output" --attempt-wall-seconds 43200 --progress-every 10
  rtk python3 "$compare" verify --run-root "$output"
done
```

序盤の学習表を調べるには、0058 ラベルで学習した phase 1–9 を含む `trial-NNN` と
`--early-opening --opponent s0` を使う。候補 CLI は `--trace-table32-phases` 対応版を用意する。
比較は対象 phase の1手前の新しい開局から、深さ1で先後を交換する。
`observed_early_table_phases` に、探索中に実際に参照した序盤の学習表を記録する。
学習に使った局面や予約が多くて独立開局を必要数選べない場合は開局不足で停止する。

```bash
early_trial=/absolute/path/to/verified/early/trial-NNN
output="$runs/0060-diagnostic-opening"
rtk python3 "$compare" prepare --run-root "$output" --source-root "$early_trial" \
  --candidate-executable "$cli" --candidate-source-commit "$build_commit" \
  --early-opening --opponent s0 --match-pairs 10 --exclude-exposure-keys "$prior_exposure"
rtk python3 "$compare" run --run-root "$output" --attempt-wall-seconds 43200 --progress-every 10
rtk python3 "$compare" verify --run-root "$output"
```
