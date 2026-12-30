# Table32 phase 10 の採点エンジン調整と全局面採点

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

## 目的と完了条件

標準初期盤から10着手で到達する局面を列挙し、調整した採点エンジンで手番側の推定石差を全件保存する。完了時にコーパス、ラベル、エンジン設定の選定結果、資源実測、全件のオフライン検証記録を復元できる。採点ツールの準備、小規模実測、本番採点、成果物の保存を順に行い、本番は operator が設定を確定して開始する。

phase 0–9 の既存成果物は0058の参照・校正入力として使う。phase 10 のラベルは別の成果物として公開し、辞書生成に渡せる盤面・手番・推定石差・来歴を揃える。実行用辞書への追加は保存容量と用途を確認して判断する。現行の辞書設定で対象 phase の学習済みテーブルがある場合はそのテーブルが優先されるため、採点完了だけで phase 10 の実戦着手が変わるわけではない。

## 現行参照

- `docs/specs/reversi-ai.md:2872–2949` の0058校正、固定コーパス、辞書方式と学習済みテーブル優先規則。PR #392 の保存結果は `docs/references/table32-0058-opening-label-results.md`、辞書組み込みは PR #394。
- `rust/reversi-engine/examples/table32_opening_corpus.rs:214–263` の列挙入口と engine/scalar、`tools/reversi-ai-training/table32_corpus.py:20–34,186–193,252–280` の既知件数、ID、生成・照合。
- `tools/reversi-ai-training/table32_labels.py:56–118,265–332,540–549,658–744` の採点器の同一性、校正、範囲制約、見積もりと完了検証。`TABLE32-LABELS.md` の運用入口と保存手順。
- `tools/reversi-ai-training/table32_opening_dictionary.py:18–32,46–89` の現行入力 pin と1件17バイトの索引。phase 10 の実測件数から増分を見積もる。

## 変更対象

- (MODIFY) `docs/specs/reversi-ai.md` に phase 10 の対象、採点方式の選定、出力と再開・検証契約を先に記述する。
- (MODIFY) `tools/reversi-ai-training/table32_corpus.py`、`table32_labels.py`、`run-table32-labels.sh`、`TABLE32-LABELS.md` に phase 10 専用の入力・範囲指定と実バッチ測定を追加する。既存の列挙器を再利用する。
- (NEW) 列挙・採点の境界と中断 fixture、operating run の検証済み成果物、`docs/references/table32-phase10-scoring-results.md` の設定比較と復元手順。
- (DELETE) 全件保存と検証、結果PR準備後に本計画を削除する。Addresses 対象の外部 issue はなし。

## 作業、仕様と検証

1. phase 9 の検証済み frontier から合法着手を展開し、強制パスを手数に含めず、終局からの展開を止める。D4と手番で正規化し、盤面を独立した座標走査でも列挙して全件照合する。件数、終局数、shard境界と digest を manifest に固定し、IDが6桁を超える場合も順序・一意性・欠落検査を確認する。0058の入力・学習選択と phase 10 採点の検証を独立に実行できるようにする。
2. 参照は book 無効の Egaroucid 7.8.1 level 21。phase 10 から固定 seed で代表局面を選び、phase 9 の保存済み値と、根・全合法候補、接戦、強制パス、早期終局を含む校正用 fixture を凍結する。最初に batch size、jobs、threads、hash を比較し、検索設定に相当する変更では一致率と合法候補の順位も測る。候補レベルや版を変える場合、石差 MAE・分位点、最善手一致、参照値での着手 regret、符号・合法性を同じ局面で比較する。同点は参照最善集合として扱う。参照自体も推定値として記録する。
3. 実バッチの throughput、失敗率、wall time、RSS、disk、全件の所要時間幅を報告する。採点を開始する前に operator が許容誤差・regret、時間、並列度、予算と採用設定を決める。候補が基準を満たさない場合は参照設定で続けられる資源があるか確認し、予算不足なら設定の再比較で止める。採用前の測定結果と本番 root は別に保存する。
4. 本番 manifest に binary/resources/source の identity、探索条件と timeout、コーパス、batch、並列実行設定と計測環境を記録する。完了済み shard を原子的に発行して照合後に再利用し、異なる採点設定は新 root に作る。進捗は既存 `table32 phase=10 unit=UNIT completed=N total=T elapsed_seconds=S status=STATUS elapsed=DURATION` を使用する。単位は公開済み shard 内の局面、total は指定範囲の局面数、`--progress-every` は既定1（運用スクリプトは128）、開始・停止・完了は常時出す。
5. 小規模 fixture で単位・手番反転・winner-empty-v1、バッチ中断・再開・改変拒否、既存0058の読み込みを確認する。本番は `verify --complete` で全 ID が一対一、欠落・重複なし、事前校正と digest が一致することをエンジン起動なしで照合する。圧縮後のサイズを測り、既存の通常Gitサイズ方針に従って shard を保存するか、復元先・取得手順・チェックサムを参照記録に残す。復元先でも全件照合する。

## 依存と並行作業

0079 の手順で実行する phase 10–59 の本番学習は自前教師を使うため、本計画の採点エンジン校正・本番採点と並行できる。0080 の学習候補の比較・取り込みも、phase 10 の採点結果を前提にしない。

## 実行状況

列挙・独立照合、採点と再開の入口、固定100局面の比較は
[phase 10 採点の列挙・測定記録](../../references/table32-phase10-scoring-results.md)
を参照する。operator が本番設定と予算を確定して採点を開始し、
全量保存、復元、`verify --complete` による照合を終えた時点で本計画を削除する。
