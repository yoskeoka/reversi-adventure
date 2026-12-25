# Table32 学習監視、成果判定と候補の取り込み

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

## 目的と完了条件

0079の運用環境で実行するphase 10–59の本番学習を監視し、候補ごとに「比較を続ける」「追加学習する」「取り込みへ進む」「予算または入力不足で停止する」を判断できるようにする。判定に十分な独立対局結果を得た候補は、人間の明示承認後に Table32 の選択可能なモデルとして CLI と Playground に接続する。各試行の設定、成果と判断を永続化し、予算内で追加学習と再評価を繰り返す。最終の取り込みPR、または予算上限・不足理由と最後の検証済み結果の記録を完了条件とする。

取り込みの比較対象は0019の採用モデル（S0）。既存の `trained` と区別できる `trained-table32-partial` の明示選択を使う。0018の強さ受け入れは別の判定で、Godotや既定モデルの切り替えはその用途の採否を別途決める。0078の phase 10 採点結果を待たずに10–59の候補を選定できる。

## 現行参照

- `docs/specs/reversi-ai.md:2612–2618,2860–2870,2920–2949,2970–3036` の partial fallback、結合、辞書優先順位、scale gate。`docs/specs/reversi-ai-local-playground.md:128–144` のモデルと辞書設定。`docs/design-decisions/adr.md` の Table32 専用 evaluator。
- `tools/reversi-ai-training/table32_scale.py:323–420,444–502` の停止と検証、`table32_combine.py:36–220,268–432,438–535` の入力・開局・対局・receipt、`table32_players.py:34–112,141–216` の CLI 設定と結果照合。
- `rust/reversi-ai/src/eval/table32.rs` の `PartialTable32Evaluator::selected_phase`、`rust/reversi-ai/src/bin/reversi-ai-cli.rs` の `--table32-opening`、`tools/reversi-ai-playground/server/session.mjs` のモデル検証と catalog（PR #394）。
- `docs/references/reversi-ai-0019-adopted-model.md` の比較モデル、`docs/exec-plan/todo/0018-reversi-ai-strong-engine-acceptance.md` の予約と最終受け入れ。

## 変更対象

- (MODIFY) `docs/specs/reversi-ai.md` と `docs/specs/reversi-ai-local-playground.md` に監視、独立確認、取り込み契約を先に記述する。
- (MODIFY) `tools/reversi-ai-training/README.md` と比較入口 `table32_combine.py`・`table32_players.py`。既存の比較を使い、辞書付き比較に必要な設定、固定済み候補、CLI引数と保存設定の照合を追加する。必要な既存fixtureに比較条件を追加する。
- (NEW) `docs/references/table32-training-adoption-results.md` の試行台帳と結果、承認後の検証済み partial artifact または固定バージョンの配布物と照合手順。
- (MODIFY) 採用時の `tools/reversi-ai-playground/README.md` と必要な catalog/profile 設定。既存CLIとPlaygroundの明示モデル選択を使い、配布設定の追加範囲は実物のロード確認に合わせる。
- (DELETE) 取り込みまたは停止の証跡を残し、結果PR準備後に本計画を削除する。Addresses 対象の外部 issue はなし。

## 作業、仕様と検証

1. 初回実行前に、累積新規生成ゲーム・RSS・保管容量・試行回数、各候補の対局枠、比較profileと続行基準を operator が凍結する。operator が開始した本番の run root、manifest、CLIとS0のdigest、候補履歴と直前候補との対局結果、artifact、検証receipt、露出キーを受け取る。バックグラウンド学習の経過は計測し、壁時計上限は [0081の運用仕様](../../specs/reversi-ai.md#table32-のバックグラウンド学習-0081) に従う。stage・完了数と総数・経過・更新時刻、RSS、残予算、停止理由をログとreceiptから確認する。中断・予算枯渇・入力不足を区別し、比較の進捗は既存の `table32 phase=PHASE unit=UNIT completed=N total=T elapsed_seconds=S status=STATUS elapsed=DURATION` に従う。対局の完了ゲーム数と予定総数を報告し、`--progress-every` は既定1、開始・停止・完了は常時出す。
2. 各段階の学習済みphase、区間/phase/split別の MAE・MSE、局面、採用ゲーム、D4開始局面、重複・予約除外と前回からの純増を報告する。既定の足切りは0060の S0戦20局で10点以上なら同じ候補と保存済み対局を200局まで延長、100点超を有望とする。勝ち1、引き分け0.5。誤差改善は追加学習の診断に使い、採用は独立対局で判断する。
3. 有望候補を固定し、取り込み時と同じ辞書設定で、新しい開局からS0と先後を交換して200局で確認する案を事前固定する（`table32_combine.py prepare --opponent s0 --match-pairs 100`、後続の `run/resume/verify`）。確認rootが候補を再構成する場合は選抜時と全テーブル・weight digestを照合し、その確認rootの artifact digestを取り込み時に使う。判定案は100点超に加え、phase境界・合法手、資源上限、対象UIでの回帰検査を満たすこと。対局結果に先後・開局別内訳、W/D/L、点と石差、ペア単位の不確実性、時間・RSS・失敗を保存する。両者で同じ探索条件を使い、辞書と同じ候補の model モードとの比較は条件を明記した診断にする。比較前に、学習・選定、既知の対局開局と実局面、0018予約、辞書収録位置の正規化キーを除外し、現行0–9辞書なら phase 10 以降の新しい opening を使う。開局不足は理由と件数を保存し、別条件への変更は比較前に凍結する。序盤の辞書利用自体は専用fixtureで確かめる。
4. 成績不十分なら coverage と誤差から次の手を決める。局面・ゲーム不足には到達prefixや独立seedを足し、coverage が十分で学習改善が残るときは step 予算を見直す。設定を変えるときは新規rootで再学習し、0079の再利用契約に従う。互換なshardと今回の対局露出を引き継ぎ、前回の確認対局を次の候補の確認に再利用しない。追加枠がなくなったときは最良観測結果、全試行、停止理由・残課題を保存する。
5. 承認後は exact phase があれば学習済み表、phase 0–9 の辞書方式では収録済みの推定石差、それ以外の未収録phaseでは最初の後続表・指定S0 fallbackという現行契約でロードする。CLIとPlaygroundのAdvisorおよびAI着手で、同一 artifact digest、phase 9→10の辞書候補から通常探索への境界、phase 10–14 の表、パス・終局・辞書切替を実機確認する。配布物のサイズ、ロード・探索時間、復元手順、従来モデルの選択方法を記録する。承認した artifact と記録を同じ取り込みPRで参照できるようにする。
6. 自動回帰テストの fixture で有望、20局足切り、延長しても不足、比較中断、予算終了、露出衝突、誤ったdigestを検査し、完了対局・gate・reportのオフライン再構成を通す。採用の分岐は実候補の保存済み対局とoperator承認を要件にする。

## 依存と並行作業

0079の運用環境と検証済みの本番学習成果を使う。最初の候補スクリーニングも本番の予算に含める。試行台帳、比較設定、回帰検査の準備は環境構築と並行できる。0078の追加ラベルを辞書へ載せる判断は初回取り込みの条件に含めない。
