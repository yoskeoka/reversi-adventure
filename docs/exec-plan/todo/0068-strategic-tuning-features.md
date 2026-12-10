# Strategic の重み調整に使う特徴量を実装する

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

## 目的と完了条件

現行 Strategic を対照に、既存6特徴と0064・0065の追加特徴を同じ評価器で利用し、すべての係数を後続計画で調整できるようにする。静的に評価できる特徴は局面評価に、開放度など手順を観測する特徴は候補手評価に使う。各特徴の値、適用条件、寄与を説明でき、1〜5手、6〜10手、以降5手ごとの12区間で係数を指定できれば完了。既定の Strategic と既存の60行プロファイルの再現性を保つ。係数の探索、対局による優劣判定、既定プロファイルの採用は後続計画で扱う。

## 参照

- `rust/reversi-ai/src/eval/strategic.rs:8-256` の `StrategicEvaluator` と `rust/reversi-ai/src/eval/strategic_profile.rs:34-65` の `StrategicWeights::BASELINE`
- `rust/reversi-ai/src/explain.rs:80-117` の候補手観測と開放度
- `rust/reversi-ai/src/search/mod.rs:216-232` の全合法手解析と `rust/reversi-ai/src/bin/reversi-ai-cli.rs:449-465` の出力
- `docs/references/reversi-ai-tactics-catalog.md:38-180` の序中盤特徴と重複、218行以降の終盤特徴
- `docs/references/reversi-ai-tactics-fixtures.json` と `rust/reversi-ai/tests/tactics_fixtures.rs` の正例・反例・完全読み値
- `docs/specs/reversi-ai.md:648-728` のプロファイルと0067のGA契約

## 変更と実装順

1. **(MODIFY) `docs/specs/reversi-ai.md`**。各特徴についてカタログの定義を参照し、単位、符号、適用条件、盤面評価か着手評価か、使用頻度を確認できる出力を定義する。新しいプロファイルの検証、区間選択、強制パス、完全読み、既存形式の読み込み互換性を記述する。
2. **(NEW) `rust/reversi-ai/src/eval/strategic_features.rs`、(MODIFY) `rust/reversi-ai/src/eval/` と `rust/reversi-ai/src/explain.rs`**。既存の隅・確定石・合法手数・辺・偶奇・石差を識別可能なまま維持する。フロンティア石、潜在合法手、隅アクセス、ウィング・山・ブロック・爆弾、領域偶奇と色別アクセスを盤面から数える。潜在合法手は合法手との重複を識別し、辺形は形と合法応手による適用条件を区別する。余裕手の静的項は辺や領域に絞り、全盤の専用手数差と合法手数差の重複を避ける。
3. **(MODIFY) `rust/reversi-ai/src/search/` と `rust/reversi-ai/src/bin/reversi-ai-cli.rs`**。開放度、X/C 着手後に許す隅とカタログの応手条件、余裕手の温存、領域の手止まりは候補手ごとの項として評価する。既存の開放度計算を共有し、着手石と返石を区別する。候補手の項はルートで同じ探索条件の評価値に加え、履歴を葉評価や置換表の値に混ぜない。終局値と完全読みが完了した場合の結果は保存する。比較可能な探索を完了できない場合の挙動も仕様とテストに含める。
4. **(MODIFY) `rust/reversi-ai/src/eval/strategic_profile.rs`**。明示的に選べる拡張プロファイル形式を追加する。占有数から得る既存の着手番号を12区間に割り当てる。調整後の用途に備えて石差も係数として残し、既存の適用条件と終局値を維持する。全追加係数をゼロにし、既存6係数を基準値で全区間に設定すれば現行 Strategic と一致する。候補手の項がすべて無効な場合は既存の探索経路を使う。
5. **(MODIFY) `rust/reversi-ai/tests/tactics_fixtures.rs` と関連する既存テスト**。カタログの正例、反例、盤面対称変換、色交換、初期局面、強制パス、完全読み、区間境界を覆う。各追加特徴を単独でオンにしたときに、適用可能なフィクスチャで期待した評価内訳が変わることを検証する。

計算カーネルとプロファイル形式は仕様を確定した後に独立して進められる。探索との接続と最終検証は両者に依存する。

## 検証

- 開放度は重複する空きの数え方、潜在合法手は複数石に接する空きの重複排除、辺は想定応手が打てない対照局面を確認する。領域分割、手止まり、余裕手はパス・終局を含めてカタログの枝と照合する。
- 旧形式の読み込み、追加係数ゼロの基準互換性、異なるプロファイル間の探索状態の分離、各5手境界の値、終局と完全読みの石差をそれぞれ比較する。
- `cargo test -p reversi-ai`、`make rust-clippy-local CLIPPY_PACKAGES=reversi-ai CLIPPY_ALL_TARGETS=1`、`cargo fmt --check`、`git diff --check`。
- リリース CLI で標準初期盤とXOT局面から合法手を選び、各特徴の値・寄与を確認する。候補手の項を有効にすると必要な探索予算が変わり得るため、全合法手解析の完了深さとノード数も記録する。

## 後続の重み調整に渡す条件

- 既存・追加の全特徴を対象とし、12区間で候補を作る。XOTと標準初期盤を調整・独立判定の両方に入れる。後続計画で開始方式ごとの先後ペア数、層別得点を統合する重み、採用閾値と不確かさの集計法を先に決め、実装前に `docs/specs/reversi-ai.md` の測定契約を更新する。初案は両開始方式を同数のペアとし、得点率を同じ重みで統合する。方式別の成績と手番帯の特徴使用数も出す。XOTは開始局面単位で調整・判定を分け、標準初期盤は乱数シードを分ける。標準初期盤のシード反復を独立した開始局面とは数えない。
- 両席に同じ近似最善手ルールを適用する。同じ着手側の視点・探索深さで、0と1点の意味を揃えた評価値を比較する。最善値を `b`、候補値を `s` とし、`b - s <= max(1, 0.10 × abs(b))` を候補の条件とする。最善との差が1点以内なら常に候補に含める。最善が +10 のときは +10 と +9、−10 のときは −10 と −11、0 のときは0と−1が候補に入る。+1の手があれば、その手を基準に候補を選び直す。候補列と選択を固定シードで再現可能にする。評価値の正規化方法、選択分布、完全読み時の適用、予算内に候補比較が完了しない場合は後続計画で確定する。
- GAは候補間で順位付けし、現行 Strategic は足切りと独立判定の対照に使う。Novice・Trained はリポジトリ内AIのランキング用途。打ち方の個性を調べる列別除去は別計画。
- GA以外も同じ対局予算・色ペア・開始方式・乱数条件で比較し、調整に使っていない対局で最終候補を現行 Strategic と比べる。手法と具体的な予算は後続計画で決める。
  - 現行近傍のランダム探索は、小さく重みを変えた候補を独立に生成する。GAの世代更新に改善効果があったかを見る対照になる。[Random Search for Hyper-Parameter Optimization](https://jmlr.org/papers/v13/bergstra12a.html)
  - ブロック座標探索は、特徴ごとに隣接手番帯をまとめて重みを上下し、改善した変更を残す。変更の効果を追いやすい一方、複数特徴を同時に動かしたときだけ出る改善は拾いにくい。
  - 同時摂動確率近似（SPSA）は、複数の係数を同時に正負方向へ摂動した2候補を同じ対局条件で比べ、更新方向を推定する。係数数に依存せず1更新あたり2点を評価するが、対局のばらつき、特徴ごとのスケール、整数への丸めを扱う必要がある。[Implementation of the Simultaneous Perturbation Algorithm](https://www.jhuapl.edu/spsa/PDF-SPSA/Spall_Implementation_of_the_Simultaneous.PDF)

## Addresses

N/A
