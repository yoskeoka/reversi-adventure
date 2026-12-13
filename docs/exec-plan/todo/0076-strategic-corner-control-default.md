# Strategic 既定プロファイルへの中盤の隅係数の反映

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

## 目的と完了条件

Strategic の既定プロファイルで、`corner_control` の31〜45手（phase 7〜9）の重みを100から80に変更する。
0074で採用比較の条件を満たした唯一の候補を既定値に反映するというユーザーの採用判断に基づく。
同じ候補の再測定や複数係数の組み合わせは今回の範囲に含めない。
新既定値と測定候補の全係数が一致し、旧既定値の比較入力を保全し、利用経路・区間境界・実行時識別の
回帰検証を通した実装PRを作成すれば完了する。Addresses: N/A。

## 根拠と依存

- 0074の計測PRがマージされてから実装する。測定報告と30カードの記録を載せたPRは https://github.com/yoskeoka/reversi-adventure/pull/377
- 候補 `04-corner_control-31-80` はスクリーニングで57.5%（54勝7分39敗）。独立確認では
  55勝8分37敗、59.0%、層別ペア95%区間53.0〜65.5%、標準58.0%、XOT 60.0%。
  ほかの7候補は判定保留。確認100局の推定は試行時の配分と探索設定に対する結果として記録する。
- 旧既定値 `models/strategic/default-v2.json` のファイルSHA-256は
  `d4a93258412385eff8ccff4677281dec7652eef53dd32fdb5da4d3ad690b4055`。
  候補JSONの正規化SHA-256は
  `1ddffb7cd60fbc90e42d7c38a9df9bb5cc4523e8ea8bb8131fba3f479806323d`。
  独立確認のマニフェストdigestは `b6b347379ba80e35a30e9a17b03f8a47c95938eef61bbfa5d66bd5a1f17135ad`、
  報告digestは `a7bd76f0096bf3a5bafaac156ba34d0e466e952f9cc0b5993bfd4d32c0253b3a`。

## 現行仕様と実装の参照先

- `docs/specs/reversi-ai.md` の「StrategicEvaluator」「12 区間の拡張 Strategic プロファイル」
  「既存係数の近傍比較（0074）」が既定値、区間の選び方、履歴測定を定義する。
- `rust/reversi-ai/src/eval/strategic_profile.rs` の `StrategicProfile::default_profile` は同梱JSONを
  `from_json` で読み、全係数から fingerprint を作る。テスト用 `DEFAULT_PHASE_JSON` もここにある。
- `rust/reversi-ai/src/eval/strategic.rs` の `StrategicEvaluator::new` / `Default` が共有の既定値を使う。
  `with_profile` とCLIの `--strategic-profile` は指定されたプロファイルを使う。
- `tools/reversi-ai-benchmark/strategic_parameter_tuning.py` の `BASELINE` / `BASELINE_SHA256`
  と `test_strategic_trial_parameter_tuning.py` が0074の比較入力を固定する。
- `docs/references/strategic-genetic-optimization.md` の0074節が候補条件と対局成績を記録する。

## 変更箇所とブラックボックス仕様

- (MODIFY) `docs/specs/reversi-ai.md` を先に更新する。現行の既定値の係数と歴史的な0074測定入力を明記する。
- (NEW) `models/strategic/default-0074-v2.json`。旧既定値からphase 7〜9の `corner_control`
  のみ100→80。phase 6・10は100。全区間の他係数、特にphase 4〜7の `frontier=10` を維持する。
  読みやすい既存JSONの書式を使い、全係数の正規化結果を測定候補と照合する。
- (MODIFY) `rust/reversi-ai/src/eval/strategic_profile.rs` の既定埋め込み先と同じプロファイルを検証する
  既存テストの参照先を更新する。旧 `default-v2.json` は0074の固定入力として同じパス・バイト列で保持する。
- (MODIFY) `rust/reversi-ai/src/eval/strategic.rs` の既定値回帰テストに、評価対象盤面の占有数
  33/34/48/49で `corner_control` が100/80/80/100となることを加える。既定値のfingerprintは旧既定値と
  異なり、新プロファイルを明示選択した場合とは一致する。CLI、Playground、Godotの既定経路は共有評価器を使う。
  明示プロファイル、終局採点、完全読みの契約は維持する。
- (MODIFY) `docs/references/strategic-genetic-optimization.md` に採用した候補と新既定値の識別を追記する。
- (DELETE) この計画は検証とPR準備の後に削除する。

## 実行と検証

1. 計測PRのマージ後、現行 `origin/main` から新しい実装worktreeを作り、測定根拠と旧既定値のSHA-256を確認する。
2. 仕様、プロファイル、埋め込み先と既存テストを順に更新する。JSONの版・12行・全係数を検証し、
   旧既定値との比較でphase 7〜9の3セルだけが変わったことを確認する。
3. `cargo fmt --check`、`cargo test -p reversi-ai`、
   `make rust-clippy-local CLIPPY_PACKAGES=reversi-ai CLIPPY_ALL_TARGETS=1` を実行する。
   0074の固定入力の回帰も `python3 -m unittest discover -s tools/reversi-ai-benchmark -p 'test_strategic_trial*.py'` で確認する。
4. `git diff --check` と `./tools/workflow-lint.sh --mode=pre-push` を実行し、既定プロファイルの差分と
   再現情報をPRに載せる。実装は仕様更新と計測PRのマージに依存し、係数差分照合と既存の回帰チェックは独立に実行できる。
