# 0066 Strategic の重みプロファイルと再現可能な対局リーグ

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

## 目的と完了条件

親計画 0008 の項目 3 を実行する。実験者が Strategic の重み、対戦相手、探索条件、開始局面を指定し、先後を交換した対局を実行・再開できるようにする。対戦相手別の勝・分・敗と不確かさを、保存した棋譜から再集計できるところまでを完了とする。判断材料として、現行 Strategic を表すプロファイルの同等性、固定ノードでの比較、Playground の実際の対局設定を再現した比較を小規模試験で示す。

現行の特徴と評価式を基準にする。0064・0065 の手筋を採用するか、GA でどの重みを選ぶか、レベル 1〜30 をどう割り当てるかは、ここで得る比較手段を使う後続の計画で決める。小規模試験は実行・検証経路の確認に使い、長時間の強さ測定は実験者が開始する。

## 既存の基準

- `rust/reversi-ai/src/eval/strategic.rs:8-33,35-99,165-255` の `StrategicEvaluator::new`、`evaluate`、`context_fingerprint`。6 項の係数、隅・X/C の内部定数と整数除算、50 石超の石差ゲート、現行パリティの符号を記録する。
- `rust/reversi-ai/src/bin/reversi-ai-cli.rs:47-242,268-309,350-433,497-530` の `parse_args_from`、`match_config_for_board`、`search_budget`、`choose_move`、`print_xot_opening`、`main`。`docs/specs/reversi-ai.md:690-714,1224-1242` の着手番号、探索設定、`new_game` の契約を使う。
- `rust/reversi-ai/src/eval/novice.rs:17-34,75-81` の Novice の固定 seed `12345`。Trained は `models/trained/0019-20261020-02.json` と、`docs/references/reversi-ai-0019-adopted-model.md:18-29` の採用 identity を使う。
- `tools/reversi-ai-benchmark/whole_game.py:63-116,148-273,357-466` のランタイム照合、`Seat`、棋譜再生を参照する。既存対局は計測用の固定局面・同種の両席が前提。`tools/reversi-ai-oracle/oracle.py:2190-2257,2276-2325` の GTP 同期と `run_profiled_match` の再開検証を参考にする。後者の Oracle 検索は着手ごとの solve なので、GTP 席には既存の GTP 同期を用いる。
- `rust/reversi-engine/src/xot.rs:20-50,60-87` の `XotList::at` と `XotOpening::replay`、`docs/references/xot.md` と `rust/reversi-engine/data/xot/openingslarge.txt`。`tools/reversi-ai-training/training.py:191-197` の `canonical_position_key` と `reinforcement.py:358-424,517-526` の終局再計算と独立局面選択も参照する。
- `tools/reversi-ai-playground/server/session.mjs:78-105,150-186` の検索設定と席起動。Oracle の固定深さは `docs/specs/reversi-ai.md:2068-2106`、候補手 regret は同 `2041-2052` の契約を使う。

## 仕様変更案

### 重みと探索の識別

- バージョン付き JSON は、`corner_control`、`stability`、`mobility`、`edge_control`、`parity`、`piece_count` の整数係数を着手番号 1〜60 それぞれに持つ。静的評価の対象盤面の占有数 − 3 を 1〜60 に収めて行を選ぶ。パスでは同じ行を使い、探索による終局採点は `winner-empty-v1` を使う。石差の適用は現行どおり 51 石から。係数変更は既存の特徴定義を変更しない。
- 全 60 行が `(100,20,10,5,15,1)` の基準プロファイルを同梱する。Rust の共有評価器と CLI の `--strategic-profile PATH` で明示選択する。指定なしの Strategic、既存 CLI 引数・Advisor 出力と、基準表による因子・評価・探索結果の互換性を確認する。不明な版、欠落・重複行、未知の特徴、非整数、範囲外、他評価器との組み合わせを起動前に拒否する。係数は −10,000〜10,000 とする。項の最大絶対値を用いて、隅項の除算前の積、合計、探索の符号反転と探索窓操作が `i32` の境界内に収まることを仕様に記録する。
- manifest にファイル SHA-256 と版・行順・全係数を含む正規化 identity を保存する。重みが異なるプロファイルのヒューリスティック TT と Advisor の設定 ID を分ける。同じ評価意味を持つ基準表と既定値は既存の fingerprint を共有できる。終局・完全読みには重みを適用しない。

固定ノード比較に使う CLI の `--node-limit-only N` は正整数を受け取り、既存の `SearchBudget::with_node_limit_only` を選ぶ。既定の 30 秒制限を付けず、`--time-limit-ms`、`--node-limit`、`--unbounded-search` との併用をエラーにする。既存の `--node-limit` は時間制限との併用を維持する。各席の manifest に予算方式（`nodes-only`、`wall-clock`、`oracle-profile`）と実効値・外部ウォッチドッグを記録し、起動引数と照合する。

### 対戦表と開始局面

| 比較 | 対戦表と条件 |
| --- | --- |
| 固定ノードでの評価器比較 | 指定 Strategic 対 現行 Strategic・Novice・採用済み Trained。探索設定、ノード上限、完全読み閾値、TT 境界を共通にし、達成深さ・ノード・完全読みの完了を記録する。外部ウォッチドッグの期限超過は試験失敗。 |
| 実用設定での対局 | 同じ3相手と、設定を固定した複数の Oracle。プロジェクト側は Playground の着手段階設定と 10 秒の探索時間を使い、席ごとに開始前に値を固定する。比較の資料には各席の深さ、閾値、制限時間の出典を記録する。Oracle は同じ検証済み Egaroucid を使い、既存の固定プロファイルのうち `strong-engine-hcap-v1` の Oracle 側と `oracle-0018-acceptance-v1` を本測定の基準にする。Oracle のタイムアウトは失敗の境界。設定とマシンを明示し、同一ノード比較や 0018 の受け入れとは独立に報告する。 |

- リーグは指定候補と固定相手の対戦表を生成する。各セルの開始局面ごとに、初期盤・手番・棋譜の接頭辞が完全に同じ 2 局を組み、エンジンの黒白だけを交換する。回転・鏡映を追加する場合は変換後の盤面でも 2 局で組み、元の開始局面を共通の集計単位にする。各局で両席を新規起動するか `new_game` / `clear_board` を確認してリセットし、既定の turn exact cache を使う。GTP 席のみに開始棋譜・相手着手・強制パスを同期し、終局で打ち切る。
- 標準初期盤（固定着手なし）は各セルで 1 ペアの参照比較として報告し、調整用・採用判定用の XOT 集計から独立させる。XOT は収録済み large の8着手から、棋譜・list のハッシュ・行 ID・手番・再生結果・正規化局面キーを凍結する。元の開始局面と対称同値局面をまとめ、seed を明示した決定的な選定で調整用と判定用を事前に分ける。判定の対戦表と候補の identity は調整後、判定を始める前に固定する。調整結果から判定局面を選び直さない。完全な対称変換を行った局面も両分割への重複を拒否する。
- `prepare` で対戦表、全ゲーム ID、順序、シード、設定、採点契約、各入力の版・ハッシュを確定する。CLI と Oracle の実行ファイル・リソース、プロファイル、Trained、開始局面、ツールの producer commit と source digest を記録する。`run` は実行前に検証し、対局ごとに原子的に書き出す。予期しない応答、違法手、プロセス失敗、入力不一致で停止し、完了棋譜を残す。同じ run の再開は凍結済み入力および保存局を照合し、未完局から進む。新規 run に過去 run のバイナリハッシュや現在の Git HEAD の一致を要求しない。同じ出力先への同時実行は拒否する。
- `verify` はオフラインで棋譜を合法手・強制パス・終局まで再生し、全ゲーム ID、対戦組、先後、開始局面、結果、ダイジェスト、集計値を再作成・照合する。各局に通常の黒白石数、`winner-empty-v1` の黒視点石差、W/D/L、検索設定と応答で確認できた達成深さ・exact・ノード・時間を付ける。GTP で取得できない項目は欠測として記録し、設定から完了を推定しない。途中出力は進捗に使い、欠けたペアを完了成績に入れない。
- 比較別・相手別・開始種別・分割別に、先後それぞれと全体の勝・分・敗、勝率 `W/N` と得点率 `(W + D/2)/N`、完了局数、独立開始局面数を報告する。95% 区間は独立開始局面を単位とする percentile bootstrap（seed 固定、10,000 回、両色と全変換をまとめて再標本化）で算出する。独立局面が 1 件しかない場合は点集計のみとする。少数の局面から得た狭い区間は採用根拠にせず、本測定の必要標本数と採用閾値を後続計画で先に決める。
- 共通 Oracle の固定候補手値を再利用し、現行 Strategic と基準表の選択手の `best - selected` を同じ独立局面で照合する。Oracle のヒューリスティック値と完全読み石差を別集計し、各参照の profile・score contract・exact と照合数を記録する。この小試験は比較器の検証に使う。

### 進捗の契約

完了単位は検証して保存した 1 局。総数は `prepare` で決まる。`run` は stderr を flush し、次の形式で出す。`done` は再開前の検証済み局を含める。時間は今回の呼び出し開始から測った同一の単調時間を秒整数に切り捨て、`elapsed` に `0s`、`1m00s`、`1h00m00s`、`1d00h00m00s` 形式を用いる。

```text
progress strategic-league stage=<validate|games|report> status=<started|completed|failed> done=<n> total=<n> elapsed_seconds=<n> elapsed=<duration>
progress strategic-league stage=games game=<id> opponent=<id> opening=<standard|xot> done=<n> total=<n> elapsed_seconds=<n> elapsed=<duration>
```

`--progress-every N` は正整数で既定 1。新たに完了した N 局ごとと最終局で局行を出す。ステージ境界は設定値に関係なく出す。失敗時は最後に保存した件数と診断を残す。stdout の機械可読な最終結果と混ぜない。

## レビュー時の比較案

- **重みの表現**。上記の直接 60 行は項目 4 の GA にそのまま渡せ、行ごとの差を確認できる。定数と範囲別上書きを許す方式なら手調整は短く書ける一方、優先順位と展開規則が必要になる。範囲指定が必要になった時点で生成側に追加し、評価器の入力は展開済みの表に揃える案を推す。
- **標準ルールのサンプル**。上記案は製品の標準初期盤をそのまま測る。標準ルールの母集団にも区間が必要なら、合法な固定序盤から始める追加セットを事前に分割する案がある。その場合は製品の標準初期盤結果とは別名で扱い、局面の生成規則と標本数を決める。
- **ランナー**。計測用 `whole_game.py` にリーグを追加する案は既存のリプレイを利用できる一方、固定8局の検証契約への波及が大きい。新しいリーグの入口から既存の席・ルール・GTP・identity 検証を呼ぶ案を推す。共通化が必要な箇所だけを切り出し、既存の呼び出し方とレポートを回帰試験で照合する。

## 変更マップと実施順

1. **仕様を先に確定**。(MODIFY) `docs/specs/reversi-ai.md` にプロファイル、対戦表・再開・集計・進捗の観測可能な契約を追加。(MODIFY) `docs/design-decisions/2026-03-02-reversi-ai-design.md` の Strategic 記述を現行の特徴と採択したプロファイル表現に合わせる。
2. **評価器と CLI**。(NEW) `rust/reversi-ai/src/eval/strategic_profile.rs` と `models/strategic/baseline-v1.json`。(MODIFY) `rust/reversi-ai/src/eval/{mod,strategic}.rs` と `rust/reversi-ai/src/bin/reversi-ai-cli.rs` の読み込み・ノード専用の探索予算・テスト。組み込み既定と JSON の一致を照合する。
3. **対局と検証**。(NEW) `tools/reversi-ai-benchmark/strategic_league.py`、`test_strategic_league.py`、短い固定入力と操作手順の `docs/references/strategic-profile-league.md`。席・局面の再利用と集計・再開の実装は仕様確定後に並行できる。実 CLI と結ぶ通し試験は 2 と 3 の両方に依存する。外部 Oracle は既存の Python アダプター経由で使う。
4. **検証と引き継ぎ**。(MODIFY) 親 0008 の項目 3 に操作手順と試験結果をリンクし、項目 4・5 の検討に渡す。(DELETE) 検証済みの本計画を実装 PR から履歴で取得できるようにする。

## 検証

- `cargo test -p reversi-ai`、`cargo fmt --all --check`、`make rust-clippy-local CLIPPY_PACKAGES=reversi-ai CLIPPY_ALL_TARGETS=1`。初期局面、20/21 手目、50/51 石、60 手目、パス、両色と exact の固定局面で基準表と既定の因子・スコア・候補手を比較する。CLI のノード専用予算に時間制限が付かず、競合する引数と 0 を拒否すること、既存の時間併用予算が維持されることを確認する。指定行を一つ変えたときの局所性、整数境界、破損入力、別プロファイルで TT が混入しないことを確認する。
- `python3 -m unittest discover -s tools/reversi-ai-benchmark -p 'test_*.py'`。同じ対戦表の再生成、黒白交換、対称重複、採用済みモデルの検証、引き分け、パス、空きあり終局、集計と区間、既存計測の回帰を確認する。1 局保存後に中断して再開し、完了局のバイト列と集計を連続実行と照合する。実測時間は決定的な比較から除く。破損棋譜・設定変更・片側欠落・違法手・GTP 失敗の拒否と、別プロセスから同時再開できないことを確認する。
- リリース CLI と採用済み Trained、検証済み Oracle で短い通し試験を実施する。標準 1 ペア、調整用 XOT 1 ペア、判定用 XOT 2 ペアを各対象セルで再生する。浅い固定探索（プロジェクト共通 depth 2、exact 4、1手 10,000 ノード上限。Oracle は smoke 専用の depth 1 と 2、exact 4）で席の違いと 2 種の比較経路を検証する。実用設定のプロジェクト席は Playground の 10 秒を上限として用い、浅い設定で実行する。この対戦表は比較対象 3 × 4 ペアと 5 × 4 ペアの計 64 局。CLI と Oracle のプロセス応答は各手 15 秒で打ち切る。各ペアの席割当・完了局数・独立局面数・regret 照合結果・再現コマンドを実装 PR に記録する。既存 Oracle の本測定プロファイルは manifest と実引数を照合する。長時間の強さ測定はこの試験の完了条件に含めない。

## Addresses

N/A
