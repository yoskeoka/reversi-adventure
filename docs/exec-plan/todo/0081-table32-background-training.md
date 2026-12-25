# Table32 の再起動可能なバックグラウンド学習

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

## 目的と完了条件

0079 で用意した phase 10–59 の本番学習を、Python の単一コマンドで初回起動・再開できるようにする。PC の使用中に低い CPU 優先度で走らせ、総実行時間で打ち切らず、同じ保存先を指定してプロセス終了・PC 再起動後も学習を続ける。1回のパラメータ更新を確定するたびに、復元可能な状態を保存し、対象 phase、学習局面数の累積、学習の進み具合を stdout に出す。候補を出力できた時点で直前候補と対局し、強さの変化を対局成績で示す。0080 は実行を監視し、独立確認と人間の採用判断を行う。本計画の検証に本番の長期実行は含めない。

## 現行参照と設計

- 0079 の運用手順は `tools/reversi-ai-training/README.md` の「0079 phase 10–59 の本番学習」、設定は `tools/reversi-ai-training/fixtures/table32-middle-late-production.json`。phase 10–59 の5手区間、S0 教師、初期生成計画、D4 除外と分離規則を再利用する。
- `table32_scale.py` の `configured`、`prepare`、`program`、`run` は有限の壁時計予算と round を要求する。既存の準備・生成・分離・抽出・検証を新しい起動入口から再利用し、常駐運用を明示した root にだけ時間上限なしを適用する。
- `table32.py` の `Driver.unit`、`learning_checkpoint`、`learn_phases` と `table32_store.py` の `atomic_bytes`、`Journal` が各 step を保存する。現行の `table32_optimizer.py` の `initial_state` は新しいデータでゼロから初期化し、`train_step` の報告損失は更新前の重みで計算する。更新後の測定と、追加データへの重みの引き継ぎを追加する。
- `table32_process.py` の `supervise` と `table32_verify.py` の `verify_attempts` に試行の資源記録と異常終了境界がある。壁時計の計測は続け、上限なしの状態と、電源断で作成途中の試行の復旧規則を明示する。
- `table32_combine.py` の `evaluate`、`table32.py` の `opening_plan` と `match_game`、`table32_players.py` の `Player` と `validate_raw_decision` を比較で再利用する。比較の相手として直前候補の artifact と S0 fallback を同時に固定する。既存の S0 比較を拡張する際は旧 root の設定と receipt の意味を保つ。

## 変更対象

- (MODIFY) `docs/specs/reversi-ai.md` に起動、永続化、進捗、直前候補との比較の動作を先に記述する。
- (NEW) `tools/reversi-ai-training/train_table32.py` を単一の運用入口として追加する。
- (MODIFY) `tools/reversi-ai-training/{table32,table32_scale,table32_optimizer,table32_store,table32_process,table32_verify,table32_combine,table32_players}.py` のうち、既存の生成・学習・比較に接続する箇所。通常ルートとの重複実装を避ける。
- (MODIFY) `tools/reversi-ai-training/README.md` と関連するテスト。0080 の引き渡しに本番 root、候補履歴と対局結果を追加する。0080 計画は同時進行の変更と競合させず、旧予算前提のうち時刻上限について本計画の運用規則を参照する。
- (DELETE) 検証と PR 準備後に本計画を削除する。Addresses 対象の外部 issue はなし。

## 作業と仕様

1. **起動。** 初回は `python3 tools/reversi-ai-training/train_table32.py --run-root PATH --target-mse N` で開始する。起動時に 0079 の入力設定を使い、必要なら CLI をビルドして実行ファイル、S0、seed、教師と比較条件を固定し、設定・証跡を同じ永続 root に保存する。必要な既知露出と予約は設定または既存の検証済み入力で渡せる。再開は同じコマンドから `--target-mse` を省略でき、保存済みの設定を使う。既存 root で設定が食い違うときは停止する。自動起動サービスの登録は行わず、ログイン後に同じコマンドを実行すれば再開できる。
2. **休止・再開。** 学習と子プロセスの CPU 優先度を既定で下げる（Linux では nice +10）。全体の壁時計上限は設けず、経過は記録する。RSS とディスク容量は継続して監視でき、上限を設定したときは保存済み状態から復旧できる形で停止する。0079 の初期 shard 計画を使い切った後も、方針上追加生成できる間は記録済みの次の seed 範囲から shard を作り、学習に取り込む。次の shard の prefix と split は入力不足の区間を優先し、同じ seed 範囲を再割り当てしない。追加生成局数の上限を指定したときはそれを守り、学習可能な入力が尽きたときは理由を表示して停止する。二重起動を防ぎ、同じ検証済み生成 shard と凍結済み入力を使う。
3. **永続化。** 完了単位は重みを変更した Adam の1 step。重み、モーメント、step、学習率、停止判定用状態、学習データと validation の識別情報を同じチェックポイントに含める。更新を一時ファイルに書き、ファイルと改名後のディレクトリを同期し、永続化後に完了を報告する。作成途中の attempt や未確定の一時ファイルから復旧できるようにする。破損・欠落した確定記録を検出した場合は明示し、ゼロから再開しない。同じ入力内では全 optimizer 状態を復元する。新しい検証済み学習データを取り込むときは前の浮動小数点重みを共有 feature アドレスで引き継ぎ、新規アドレスだけをゼロ初期化する。データ変更時は勾配の集計が変わるため、モーメント、学習率の履歴と停止判定のカウンターを新しい区間で初期化し、運用全体の累積 step は引き継ぐ。保存済みの候補 artifact は後続更新で上書きしない。
4. **学習状況。** 絶対目標 `--target-mse` は有限の非負値とし、単位は石差²。学習データと切り離して固定した validation 局面で、更新後の重みの MSE を測る。保存が完了するたびに stdout へ `table32-training phase=10-14 step=37 train_unique=1240 train_rows_seen=45880 validation_rows=128 validation_mse=87.250 target_mse=80.000 mse_gap=7.250 elapsed=...` 形式の1行を即時出力する。`train_unique` はその区間でこれまで学習に使った盤面と手番の D4 正規キーの異なる局面数、`train_rows_seen` はその区間で各 step が処理した train 行数の累積、`mse_gap` は現在値から目標値を引いた値とする。再開でカウンターが巻き戻らない。validation が欠ける区間は指標を捏造せず、入力不足を報告する。MSE と目標差は教師への当てはまりと学習の十分さの診断に使う。MSE を強さ・候補採用の判定に使わない。
5. **対戦成績。** 全50枠を含む整数候補を出力・オフライン検証した時点で、直前に出力した同一 coverage の候補と対戦する。初回は比較対象なしを記録する。2件目以降は双方同じ CLI、探索条件、序盤方式、S0 fallback を使い、新しい開始局面で先後を交換する。既定は10組・20局とし、比較前にペア数を固定できるようにする。学習・既知の対局・予約の D4 正規キーを開始局面から除き、今後の試行に対局露出を渡す。両候補のファイル digest、開局、完了局、勝・分・敗、両候補の勝率とその差（百分率ポイント）、勝1/分0.5の得点率と50%からの差、ペア単位の不確実性、経過と失敗を保存する。候補比較が完了した時点で stdout に両候補の ID と成績を出す。学習進捗から参照する場合は最新の完了比較の候補 ID を併記する。対局結果を強さの変化の指標とし、不確実な差は観測値として扱う。S0 との採用用独立対局と承認は0080で行う。

## 検証

- 小規模入力で最初の起動から候補2件の保存と比較までを実行し、実行コマンド、各 step の stdout、候補比較報告、offline receipt を検査する。
- 強制終了をチェックポイントの確定前・確定後、attempt 準備中、候補比較の途中で発生させる。新規プロセスで再開し、無中断時と重み・モーメント・累積・完了局が一致し、確定済み作業の重複がないことを検査する。壊れた確定ファイル、ロック取得競合と残容量不足も検査する。
- 検証済み shard を加えた際に共有重みが継承され、新規 feature がゼロから始まることを検査する。固定 validation の学習混入防止、保存後の MSE の再計算、絶対目標との差、学習時の MSE と対戦成績を別々に表示することを確認する。
- 壁時計上限なしで作った attempt の計測・再開と、既存の有限上限モードを検査する。先後交換の集計、開局不足、露出衝突、対局中断、digest 不一致、外部プロセスなしの再構成を fixture で確認する。
