# table32 の未学習序盤に固定局面スコアを使う

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

Addresses: N/A.

## 目的と完了条件

table32 の評価表示と AI の着手選択で、phase 0–9 の学習済みテーブルを優先する。
対象 phase が未学習の場合は、保存済みの全局面辞書を直接引く方式と、同じ盤面を
部分モデルの通常評価を使う方式を切り替えられるようにする。Reversi AI CLI と
Playground から両方を選び、評価元を確認できれば完了とする。学習、強度判定、0018 の
正式採用は別作業。本編 Godot への接続は既存の Playground 方針に従って後続で扱う。

## 依存と参照

- PR #392 のマージを実装開始条件とする。固定コーパスは `data/table32-opening-corpus/`、
  保存済みスコアは `data/table32-opening-labels/labels-v7.8.1-level21/`。
  `docs/references/table32-0058-opening-label-results.md` に digest と復元手順がある。
- `data/table32-opening-corpus/README.md` の phase・黒白 bitboard・手番・D4 規則と、
  `rust/reversi-engine/examples/table32_opening_corpus.rs` の `min_image`、
  `symmetry_table` を参照する。独立したコーパス検証は維持する。
- `tools/reversi-ai-training/table32_labels.py` の `inventory`、`iter_labeled` と
  `tools/reversi-ai-training/TABLE32-LABELS.md` の「保存と復元」を参照する。
- `docs/specs/reversi-ai.md` の table32 runtime と「固定序盤コーパスとラベル」、
  `rust/reversi-ai/src/eval/table32.rs` の `Table32Evaluator` と
  `PartialTable32Evaluator::selected_phase`。現行の部分モデルは対象 phase 以降で
  最初に存在するテーブルを選び、なければ既存の代替評価器を使う。
  同仕様の「モデル・数値表現・runtime」にこの選択規則を記載する。
- `rust/reversi-ai/src/bin/reversi-ai-cli.rs` の `CliArgs` と table32 評価器／Advisor の設定、
  `rust/reversi-ai/src/player.rs` の `AiPlayer::think` と
  `rust/reversi-ai/src/search/mod.rs` の `search_with_budget`、`analyze_candidates`、
  `docs/specs/reversi-ai-local-playground.md` の設定・Advisor 契約、
  `tools/reversi-ai-playground/server/index.mjs` の起動時設定、
  `server/session.mjs` の `verifyConfig`、`catalog`、セッション固定設定と候補応答検証、
  `tools/reversi-ai-playground/web/src/main.ts` の `scoreMap` を参照する。
- `docs/exec-plan/todo/0017-reversi-ai-opening-book-policy.md` の外部定跡に関する制約を守る。
  今回の入力は自前のコーパスを定跡無効の探索で採点した局面値。導入前に来歴と配布条件を記録する。

## 黒箱仕様

### 序盤の評価方式

| 評価する局面 | 辞書を選択 | 部分モデルの通常評価を選択 |
| --- | --- | --- |
| phase 0–9、その phase が学習済み | その phase の学習済み評価器 | その phase の学習済み評価器 |
| phase 0–9、その phase が未学習、辞書に収録済み | 保存済みの石差をそのまま使用 | 部分モデルの通常評価 |
| phase 0–9、その phase が未学習、辞書の対象外 | 部分モデルの通常評価 | 部分モデルの通常評価 |
| phase 10 以降 | モデルと探索の既存規則 | モデルと探索の既存規則 |

- 占有石数から初期の4石を引いた値を phase とする。部分モデルの通常評価では、
  対象 phase が未学習なら後続のうち最初の学習済みテーブルを元の盤面と視点に適用する。
  後続の学習済みテーブルがなければ、明示指定した既存 trained 評価器を使う。
  たとえば初めに収録される phase が 10 なら序盤は 10 で評価し、10 が欠けていて
  最初の収録 phase が 15 なら 15 で評価する。部分モデルの利用に特定 phase の
  収録は要求しない。指定した辞書の欠損・破損は起動エラーにする。標準初期盤由来の
  収録範囲と、任意セットアップによる個別の辞書不一致を区別する。
- 学習済みかどうかはアーティファクトの phase 収録情報で判定する。未学習 phase は部分モデルで
  欠落として表し、重みの数値から学習済みかを推定しない。
- 既存のモデル、設定を省略した CLI、および現行 Playground の既定プロファイルの
  互換性を保つ。Playground には table32 プロファイルと序盤方式の選択肢を追加し、
  同じアーティファクトのまま両方式を比較できるようにする。
- 現在局面の評価表示はその局面の phase を参照する。候補手は実際の着手後の phase を
  参照する。たとえば phase 8 が学習済みで phase 9 が未学習なら、現在局面は phase 8 の
  テーブルで評価でき、9手目の各候補は辞書を使用できる。phase 9 の現在値は辞書の
  対象になり得るが、10手目の候補は phase 10 なので既存の探索を使う。
- 辞書を使う候補比較では合法手の子局面を列挙し、元の盤面座標のまま返す。
  D4 正規形と黒白・手番を保持して照合し、保存値を着手側の視点に変換する。
  強制パス後に同じ側が着手する場合は、保存された手番に従って符号を決める。
  終局は既存の winner-empty 規約による確定石差を使う。AI は表示と同じ候補値で最大の
  合法手を選び、同点は既存の決定規則に従う。非終局の候補が一つでも辞書で引けない場合、
  そのルートの候補比較は、部分モデルの通常評価を使う既存探索に揃える。
- table32 の現在値と候補値には、辞書・学習済みテーブル・後続テーブルによる代替・既存 trained 評価器による代替・終局または完全読み
  を区別する評価元、石差の単位、確定性、値に対応するモデルまたは辞書の digest を持たせる。
  テーブルを使用した現在値は実際に参照した phase も伝える。終局・完全読みの値は winner-empty-v1 とし、
  実際の探索に由来する値には既存の探索深さを使う。辞書で直接引いた推定石差には探索深さを
  付けず、Egaroucid 7.8.1 level 21 の推定値と表示する。辞書の読み筋や評価要因は表示しない。
- CLI 応答と Playground snapshot は table32 の評価元と単位を保持する。サーバーは既存の局面・
  合法手・設定の検証に加え、評価元と確定性の組み合わせ、探索深さの有無、セッションに
  固定した digest を照合する。候補群で辞書値と通常探索値が混ざる応答は拒否し、実際に
  終局した候補の確定石差は受理する。既存プロファイルの応答契約は維持する。
- 実効評価方式・モデル・辞書の同一性を固定し、設定変更時に古い候補応答や評価に依存する
  TT エントリを流用しない。着手選択と Advisor は同じ設定と評価経路を使う。

### 辞書の配布とロード

PR #392 の圧縮バッチを出典とし、検証済みの局面 ID と正規盤面から、版・件数・元データの
digest を持つ決定的な実行用索引を生成する案を採る。原本の圧縮バッチをランタイムで直接
読む案は変換工程を省けるが、起動時に多数のバッチを読み、監査用の生出力まで展開する。
索引は生成・照合を追加する代わりに、起動時に照合に必要なデータだけを読める。
実装 PR で生成サイズ・起動時間・RSS・検索時間を記録する。辞書を使わない構成は索引を
ロードしない。実行環境に Egaroucid 本体、重み、定跡ファイルは要求しない。

## 変更範囲と順序

1. (MODIFY) `docs/specs/reversi-ai.md` と `docs/specs/reversi-ai-local-playground.md`。
   評価優先順位、両方式の指定、対応範囲、失敗時の扱い、表示の出所を先に仕様化する。
2. (NEW) `tools/reversi-ai-training/` の実行用索引生成・照合と `rust/reversi-ai/src/` の
   索引ローダー。生成と合流用の Rust テストを並行可能とし、版とキーを先に揃える。
3. (MODIFY) table32 評価器と共有 Rust の着手選択・候補解析、CLI。学習済み phase の判定と
   既存の後続テーブル選択を再利用し、辞書の直接参照はルートの候補選択に接続する。
   探索の葉評価だけに差し込む方式では、探索が辞書の範囲を越えて保存値と異なるため、
   直接参照の経路としては採用しない。
4. (MODIFY) Playground の起動設定、セッション設定、CLI への受け渡し、評価表示と操作
   ドキュメント。ローカル設定に table32 モデル・辞書索引のパスと検証用 digest を追加し、
   `server/index.mjs` から `verifyConfig` に接続する。起動時に設定された成果物を検証し、
   検証済みプロファイルを `catalog` に公開する。セッションでは選んだ方式と digest を固定する。
   現在局面の評価を実石数とは別に表示し、候補値とともに評価元が分かるようにする。
5. (DELETE) 検証と結果 PR の準備後に、この計画を todo から削除する。

## 検証

- 索引を二度生成して同じバイト列になることを確認し、0–9 の全 514,097 局面で
  正規盤面・手番・石差が保存元と一致すること、重複や欠損がないことを検証する。
- 完全モデルと、学習済み phase が疎な部分モデルをテストする。学習済み枠は自身の
  テーブルを使用する。欠落枠では最初の後続枠、phase 10 がない場合は 15 など実際の
  次の学習済み枠、後続がない場合は明示した既存 trained 評価器を使うことを確かめる。
  5 手区間で同じ学習済みテーブルを展開したモデルと、区間内に欠落枠があるモデルを
  区別し、元の盤面・視点を選択先のテーブルにそのまま適用した基準値と照合する。
- 破損索引、辞書対象外、全 D4 変換、黒白視点、強制パス、9手目終局、phase 9→10 の
  境界をテストする。Playground の起動・catalog テストで未設定、正常な登録、
  digest 不一致、phase 10 が未収録の有効な部分モデルを確認する。Advisor 応答では
  想定外の評価元、単位、digest、候補群の混在を拒否する。
- 実経路の比較には `models/candidates/0055-20261117-combined-10-59/candidate-artifact.json`
  を明示指定できる。CLI と Playground で同じモデルのまま両方式を切り替え、現在値の出所、
  全合法候補の表示、AI の着手、同点時、設定切り替え直後の整合を確認する。
  学習済み phase では方式によらず既存値を返すことを確かめる。
- `cargo test -p reversi-ai` と対象 crate の Clippy、Playground の対象テスト・型検査・
  ビルドを実行する。共有盤面コードを変更した場合は `reversi-engine` も対象にする。
  修正した計画と実装の差分で workflow lint を実行する。
