# Table32 phase 10–59 の5手単位学習環境

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

## 目的と完了条件

operator がクリーンな checkout から学習用 CLI を用意し、永続 run root に保存した設定で phase 10–59 の学習を開始・再開・検証できる。0075 で実装済みの `five-ply-v1` を使い、10–14、15–19、…、55–59 の10区間でそれぞれ1回最適化し、区間内各 phase に同一の整数表を出力する。合計50枠の部分モデルを0080に渡す。phase 60 は着手後の満盤終局であり、パスで phase は進まない。終局には学習枠を設けず、`winner-empty-v1` の整合性を確認する。

完了条件は、設定例と起動・停止・再開・復元手順、時間・RSS・disk の小規模実測、0080向けの引き渡し例が揃うこと。本番の予算と起動は operator が決める。phase 10 の学習には自前教師を使い、0078 の事前採点と並行して進められる。

## 現行参照

- `docs/specs/reversi-ai.md:2970–3036` の0060 scale契約、`tools/reversi-ai-training/README.md:1102–1208` の実行例と再利用手順。5手単位の実装は PR #384。
- `tools/reversi-ai-training/table32_model.py:19–20,48–65` のruntime枠・区間定義、`table32_inputs.py:260–321` の非終局教師行・最終石差照合。自前探索でゲームを進行し、空き20以下では完全読み、教師は各着手時の手番から見た最終石差。
- `tools/reversi-ai-training/table32_scale.py:40–205,208–243,323–420,444–528` のprepare、coverage、progress、段階実行、run/resume/verify。`table32_verify.py:10–81` の再利用shard照合。

## 変更対象

- (MODIFY) `docs/specs/reversi-ai.md` に対象50枠と、ここで使う運用profile・引き渡し条件を実装に先立って記述する。
- (MODIFY) `tools/reversi-ai-training/README.md` に本番設定生成例、各コマンド、停止理由、復元と報告を記載する。既存 `table32_scale.py` を入口とする。
- (NEW) `tools/reversi-ai-training/fixtures/` 配下に10–59運用設定の雛形と縮小 smoke 設定、`docs/references/table32-middle-late-training-readiness.md` に実測と引き渡し記録。
- (DELETE) 環境検証とPR準備後に本計画を削除する。Addresses 対象の外部 issue はなし。

## 作業、仕様と検証

1. `cargo build --locked --release -p reversi-ai --bin reversi-ai-cli` でビルドし、checkout外の絶対パスへ固定した実行ファイルを置く。source commit、build command、binary/教師とbaselineのdigest、version、splitとseed、探索条件、phase範囲を保存する。設定の `phase_start=10`、`phase_end=59` を検証し、固定序盤コーパス・ラベルは指定しない。
2. 各splitに prefix 10 の生成枠を取り、追加prefix（例 24・40）で中終盤の開始局面を増やす。局面・採用ゲームの最小数は各 phase/split で確認し、D4盤面と手番、game ID、seed 範囲で split を分離する。0018予約と既知の対局露出を反映する。開始設定案は現行例の train 下限64→256→1,024、validation/test各32。phaseごとの局面・採用ゲームの両方に適用し、operator が生成局数、壁時計、producer/child RSS、disk の予算と上限を凍結する。
3. `table32_scale.py prepare --run-root ROOT --config FILE`、`run --run-root ROOT`、`resume --run-root ROOT`、`verify --run-root ROOT` を、永続設定・ログと共に実行できるようにする。進捗は既存の `table32-scale round=N stage=STAGE unit=ID completed=N total=N elapsed_seconds=S status=STATUS elapsed=DURATION`、既定10単位、`--progress-every` で調整。単位と既知の総数は教師付きゲーム、抽出対象 phase/split、学習 checkpoint、対局ゲーム、検証 receipt ごとに扱い、開始・終了・停止は常時出す。
4. 中断は同一設定・同一rootで再開し、資源予算の枯渇や設定変更後は新規rootを作る。互換性のある完了済みshardを `reuse_shards` で引き継ぎ、再利用する場合は元の binary、source identity、教師条件、receipt、露出を再検証する。異なるproducerを再利用する場合にのみ `reuse_shard_checkouts` と意味互換性を検証する。生成物、ログ、manifest、receipt、最終状態を永続化し、候補 artifact・学習報告と露出キーを0080へ渡す。
5. `test_table32_scale.py` のfixtureで 10–14 と15–19 の境界、55–59、パス・満盤・早期終局、全50枠のロード、入力不足、中断からの再開と外部プロセスを起動しないオフライン検証を確認する。小規模 release run で生成・教師、抽出、最適化・整数化、対局・検証を別々に計時し、総時間、RSS、disk、区間・split・phase別の行数、ゲーム数、D4開始局面数、MAE/MSEを報告する。最適化回数の50→10と実測時間を区別し、教師生成も含む本番予算を見積もる。

## 依存と並行作業

0078と並行して進める。0080の検証 fixture と比較手順は先行準備できる。0080で実候補を判定する際は本計画の環境と検証可能な学習成果を使う。
