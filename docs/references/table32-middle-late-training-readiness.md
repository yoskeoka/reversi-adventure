# Table32 phase 10–59 本番学習の準備記録

0079 の [本番手順](../../tools/reversi-ai-training/README.md#0079-phase-1059-の本番学習) と
[設定雛形](../../tools/reversi-ai-training/fixtures/table32-middle-late-production.json) を用意した。
operator が予算を確定し、初回から本番の phase 10–59 を起動する。
0078 の phase 10 採点は別工程であり、本番学習は自前教師を使う。
最初の20局は0080につながる本番の候補スクリーニングとして扱う。

## 本番設定の準備検証

クリーンな main `ba3954aabc5ca05300a50c14d0dd7246cf8f3765` から
`cargo build --locked --release -p reversi-ai --bin reversi-ai-cli` で CLI を作り、
checkout 外のコピーを固定した。Rust/Cargo 1.98.1、Python 3.10.12 を使用した。

| 項目 | 記録 |
| --- | --- |
| CLI SHA-256 | `e477cd0b7d9dc7e21acda1acc8a327f3640147dcfc5dfd132a907e7ce14aa03d` |
| S0 SHA-256 | `13e8bdf59553746ba32ce47b53a09c011eb79223cabf4ddefb224b2640d283de` |
| 設定ファイル SHA-256 | `824f2ab4f51c96ddadcb089cc128782eecfae098c9889982332d4634cb517004` |
| 設定検証 manifest SHA-256 | `edb9573a58b67963305fad0fe8d7de1065a940586da4037f3c70a5e2380c9659` |
| 既知露出入力 | 0056 combined の `exposure-keys-20.jsonl`、SHA-256 `1343aed3ab1871bcabdb722bc84560e6e346cba399ae239941d34406e49e34c2` |
| 0018 予約入力 | 未選定 |
| `prepare` | 33.58 秒、最大 RSS 74,304 KiB、`prepared` |
| `verify` | 0.73 秒、最大 RSS 41,580 KiB、`saved-prefix-verified` |
| 準備済み run root | 20,480 bytes（ディスク使用量） |

記録は workspace の `.local/reversi-ai-runs/0079-production-prepare-ba3954a/` に保存した。
`saved-prefix-verified` は生成前の準備済み状態の検証結果。operator の本番 run で
生成・教師、抽出、最適化・整数化、対局、完了検証の実測と成果物を記録する。
自動回帰テストでは合成教師で10区間を最適化し、全50枠、パス、満盤・早期終局、
不足時の停止と中断からの再開、外部プロセスなしの検証を確認する。

本番雛形の全 shard は最大10,368生成局分。最終段階は phase 10 だけでも
train/validation/test に合計1,088の異なる採用局を要する。雛形では seed を
prefix 10・24・40 に束ねるため、全splitで最終下限に達するまでの生成局は、除外と
shard の端数を除いても最低3,264局分になる。候補の早期選抜で停止する場合はこの前に終わる。
teacher の完全読み時間、重複と早期終局、S0戦の延長、試行ごとの中間生成物を含めて
予算を管理する。10区間の最適化回数は本番全体の時間短縮率とは別に記録する。

## 0080への引き渡し例

以下は本番初回の `round-001/trial-004` に候補が保存された場合の例。
実際の段階と trial は root の `report.json` にある `rounds[].round` と
`rounds[].trial` から取得する。S0戦の延長有無に応じて露出キーのファイル名も報告から取得する。

| 用途 | run root からの相対パス |
| --- | --- |
| 設定・終了状態 | `manifest.json`、`report.json` または `resource-stop.json`、`attempts/` |
| 候補学習 | `round-001/trial-004/` の `manifest.json`、`candidate-artifact.json`、`report.json`、`prepare.receipt.json`、`offline-verification.receipt.json` |
| 学習露出 | `round-001/trial-004/training-exposure-keys.jsonl` |
| 選抜比較 | `round-001/match/` の `manifest.json`、`candidate-artifact.json`、`report.json`、`offline-verification.receipt.json` |
| 比較露出 | 比較報告の `exposure_keys.path`（累積）と `match_exposure_keys.path`（今回の比較） |

bundle の `settings.json`、`build-identity.txt`、`verify.log` とファイルの SHA-256 一覧を
添える。学習報告から区間・phase・split別の行数、採用局数、D4開始局面数、MAE/MSE を、
比較報告から局数と点数を渡す。中断や不足で候補が未公開の場合は停止理由と検証済み prefix
を渡し、次の本番試行で再利用できる shard を示す。
