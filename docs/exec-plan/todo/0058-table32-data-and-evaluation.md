# table32 序盤スコアの検証と結果保存

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

Addresses: N/A. 0018 の受け入れと候補の採用は別作業。

## 目的と完了条件

0–9 手の固定コーパス 514,097 局面に対して、運用者が進めている Egaroucid のスコア付けが
完了したら、保存済みラベルをオフラインで全件検証し、第三者が復元・照合できる形で結果 PR
を作る。0056 の損失分析、固定コーパス、生成・再開・検証と学習入力の実装は
ツール実装 PR #309 に収録済み。元の計画は PR #308 と Git 履歴から取得できる。

結果 PR は全件の検証結果、版と探索設定、出力の所在と digest を示す。検証前の出力は
途中成果として扱う。スコアは探索による推定値で、終局は既存の winner-empty 規約に従う。
候補の学習、対局、採用は本計画の完了条件に含めない。0060 の実装は #309 のマージ後に
進められる。0060 で固定序盤を使う本番段階には、その段階で選んだ検証済みラベルが必要。

## 入力と仕様

- 運用 root は既存の `.local/reversi-ai-runs/0058/labels-v7.8.1-level21`。設定の出典は
  実行時に固定された `manifest.json`、`calibration.json` と、同 root の `batches/`。
  バッチ生成の来歴には `slices/` の receipts を参照できる。
- `data/table32-opening-corpus/manifest.json` で照合する盤面集合を特定する。
  `tools/reversi-ai-training/table32_labels.py` の `inventory(require_complete=True)` と
  `main` の `verify --complete` が、期待する全バッチと各局面の校正・合法手・スコア・digest
  を照合する。`run-table32-labels.sh` の `verify --complete` から同じ処理を実行できる。
- `docs/specs/reversi-ai.md` の「固定序盤コーパスとラベル」と
  `tools/reversi-ai-training/TABLE32-LABELS.md` の「保存と復元」が既存契約。
  結果の保存だけなら生成・学習コードと黒箱仕様の変更は不要。

## 作業順と変更範囲

1. #309 のマージと運用者からの完了連絡を確認する。既存 root に対し
   `run-table32-labels.sh RUN_DIRECTORY verify --complete` を実行し、phase 0–9 の各
   `completed` と `expected` が一致し、合計が 514,097 件であることを確認する。
   不足や不整合があれば範囲を報告し、運用者が同じ設定で再開した後に再検証する。
2. (NEW) 版・level を含む保存先に、検証済みの manifest、校正、圧縮バッチを保存する。
   原本は読み取り、保存物はコピーとして扱う。通常 Git を優先し、既存仕様の容量制約に
   従う。全量を通常 Git に収められない場合は、保存先と復元方法を記録し、利用可能な保管先に
   全量があることを確認する。各圧縮バッチの相対パス・SHA-256 を保存し、復元可能な一組を
   特定する。
3. (NEW) `docs/references/` に結果を記録する。コーパス・ラベル manifest と校正の digest、
   版・level・探索設定、phase 別件数と合計、保存先、全件検証の出力、実行手順を含める。
   結果の PR には全件検証の証跡と復元元を示す。
4. (DELETE) 保存・復元の検証と結果 PR の準備が終わったら本計画を削除する。

## 検証

- 元 root と保存・復元した root の manifest、校正、バッチの SHA-256 を照合する。
- 復元側で `verify --complete` を実行し、同じ digest と全 phase の件数を再現する。
  検証では Oracle の探索プロセスを起動しない。
- 対象差分の `git diff --check` と workflow lint を実行し、結果 PR の最新コミットで確認する。
