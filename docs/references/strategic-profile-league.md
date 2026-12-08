# Strategic プロファイルリーグの操作手順

リーグは Strategic の候補を現行 Strategic、Novice、採用済み Trained と
同じ条件で比較する。実用設定ではさらに Egaroucid 7.8.1 の
`strong-engine-hcap-v1` と `oracle-0018-acceptance-v1` を使う。
[プロファイルと集計の仕様](../specs/reversi-ai.md#strategic-プロファイルリーグ)を参照。

重みは `models/strategic/baseline-v1.json` を複製し、調べたい行の整数係数を変更する。
既定値を再現するときは同梱ファイルを使う。CLI の `--strategic-profile PATH` は
Strategic の対局と Advisor の両方で使える。Trained の既定入力は
[採用済み 0019 モデル](reversi-ai-0019-adopted-model.md)のリポジトリ内の複製。

## 64 局の固定試験

下記はリポジトリルートから実行する。
`python3 tools/reversi-ai-oracle/oracle.py prepare-runtime --output-dir DIR` で用意した
完成済み `runtime.json` の絶対パスを `oracle_receipt` に設定する。検証時に受領記録、上流ソースアーカイブ、
実行ファイルとリソースを参照する。参加エンジンの実ファイルと出力先は別に置く。

```sh
cargo build --release -p reversi-ai --bin reversi-ai-cli
oracle_receipt=/absolute/path/to/runtime.json
league_out="$(mktemp -d)/0066-smoke"
league=tools/reversi-ai-benchmark/strategic_league.py
python3 "$league" prepare --output "$league_out" \
  --cli target/release/reversi-ai-cli \
  --profile models/strategic/baseline-v1.json \
  --oracle-runtime-receipt "$oracle_receipt" \
  --seed 6600 --tuning-count 1 --decision-count 2 --smoke
python3 "$league" run --output "$league_out" --max-games 1
python3 "$league" run --output "$league_out" --progress-every 4
python3 "$league" verify --output "$league_out"
```

固定ノードは深さ 2、完全読み開始 4 空き、上限 10,000 ノード。実用設定は
序盤・中盤とも深さ 2、完全読み開始 4 空き、探索の上限 10 秒。
Oracle の試験専用深さは 1 と 2、完全読み開始は 4 空き。各プロセス応答に
15 秒のウォッチドッグを適用する。各セルは標準 1、調整用 XOT 1、判定用 XOT 2 の
先後交換ペアを実行する。試験の用途は席・探索条件・棋譜・再開・集計の照合。

## 本測定の入力固定

調整用は `prepare --split tuning` で開始する。両分割の件数・シード・追加変換を
ここで明示し、`manifest.json` を保存する。固定ノードの深さ・完全読み開始・ノード上限は
`--depth`、`--exact`、`--nodes` で指定でき、既定値は 4、12、1,000,000。
`--comparison fixed` はプロジェクト席だけを使う。`--comparison practical` は実用設定だけを
使い、既定の `both` は両方を実行する。プロジェクトの実用設定は Playground の
初期値の深さ 4/4、完全読み開始 12 空きと、1 手 10 秒の予算を使う。
外部ウォッチドッグの既定は 120 秒。必要に応じて `--watchdog-seconds` で上限を選ぶ。

候補の重みと判定条件が決まったら、新しい出力先に
`prepare --split decision --tuning-manifest /path/to/tuning/manifest.json` を実行する。同じ
`--seed`、`--tuning-count`、`--decision-count`、追加変換を指定し、判定用候補の
`--profile` を指定する。両分割で標準初期盤はそれぞれ参照比較として含まれる。
`--transform 2` は 180 度回転、`--transform 6` と `--transform 7` は対角鏡映を追加する。
これらは標準初期盤の色配置を保ち、変換後の各局面で先後を交換する。
区間推定では元局面と変換をまとめて 1 件として扱う。

`--regret` は基準表と組み込み Strategic の着手を、共通の Oracle 候補手値で比較する。
候補手のヒューリスティック値と完全読み値は尺度ごとに集計する。
CLI の producer commit が分かる場合は `--cli-source-commit` に渡す。
実行ファイルの SHA-256 は操作時に計算される。

## 保存結果の読み方

`manifest.json` には入力の同一性、割当、設定の出典、起動引数、ゲーム ID が入る。
`games/` には検証済みの局が順番に保存される。`run` を同じ出力先に再実行すると
保存局を検証して続きから実行する。入力を変更して比較するときは出力先を新しくする。
`run` の進捗は stderr、最終結果は stdout および `report.json` から読める。
`verify` は出力先のロックを取得し、エンジンを起動せず全局の再生結果と集計を照合する。

集計は比較・相手・開始種別・分割ごとに黒、白、全体の勝分敗、勝率、得点率、
完了局数、独立開始局面数を示す。独立開始局面が 2 件以上の場合は 10,000 回の
ペア単位 bootstrap による 95% 区間を付ける。採用閾値と必要標本数は後続の計画で決める。

## 固定試験の結果

リリース CLI、採用済み 0019 Trained、検証済み Egaroucid 7.8.1 で 64 局が完了。
最初の 1 局を保存してから再開し、そのファイルの SHA-256 は再開後も一致した。
`run` と `verify` の最終 JSON はバイト単位で一致した。

| 比較 | 相手 | 標準 勝/分/敗 | 調整 XOT 勝/分/敗 | 判定 XOT 勝/分/敗 |
| --- | --- | ---: | ---: | ---: |
| 固定ノード | Strategic | 1/0/1 | 1/0/1 | 2/0/2 |
| 固定ノード | Novice | 2/0/0 | 2/0/0 | 4/0/0 |
| 固定ノード | Trained | 2/0/0 | 2/0/0 | 4/0/0 |
| 実用設定の試験 | Strategic | 1/0/1 | 1/0/1 | 2/0/2 |
| 実用設定の試験 | Novice | 2/0/0 | 2/0/0 | 4/0/0 |
| 実用設定の試験 | Trained | 2/0/0 | 2/0/0 | 4/0/0 |
| 実用設定の試験 | Oracle 深さ 1 | 2/0/0 | 1/0/1 | 1/0/3 |
| 実用設定の試験 | Oracle 深さ 2 | 0/0/2 | 0/0/2 | 0/0/4 |

各開始局面のペアで候補が黒と白を 1 回ずつ担当する。独立開始局面数は標準 1、調整 1、
判定 2。XOT はゼロ始まり行 ID 10406 が調整用、7615 と 7756 が判定用。
基準表対組み込み Strategic の 8 ペアでは、席交換後の棋譜、達成深さ、
完全読みの完了、ノード数が一致した。共通 Oracle 候補手値による regret は、
ヒューリスティック 4 件で順に 0、8、6、0、完全読み 1 件で 0。
いずれも基準表と組み込み Strategic が同じ手を選んだ。

本測定用 Oracle は、両プロファイルのメタデータと GTP 起動引数を照合した。
上記の試験結果は浅い試験用の設定に対するもの。

試験は実装コミット前の worktree で行った。manifest の producer commit は
基点 `3bd13e0cc54bb751b4a02c43e0e31b4c2b7e7f20` で、実行ソースと
リリース CLI は manifest 内の SHA-256 で識別する。PR レビューで検証時の
出力先ロックを追加し、保存済みの 64 局と集計を再検証した。

- manifest digest `f6e7de213789efb038d3fbfe88c21570f67497028512f95fd6be57adf6c4d35a`
- report digest `e31d8b44f8589088b8c36159cc5f5691df0afc4d375fa5765fc825b12694f83e`
