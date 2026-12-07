# Strategic Advisor の候補手解説と評価値診断

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

## 完了条件

Playground で Strategic Advisor の候補手を調べると、着手直後の相手の
合法手数、隅への応手、返した石の開放度が分かる。観測はゲーム本編からも
呼べる共有 Rust API に置く。全候補が負になる場合を固定局面・探索設定で
調べ、次の表示計画で判断できる診断結果を残す。親計画は
[0008](0008-reversi-ai-independent-evaluator.md)。

## 参照と変更箇所

- (MODIFY) `docs/specs/reversi-ai.md` の StrategicEvaluator と advisor analysis、
  `docs/specs/reversi-ai-local-playground.md` の Advisor 表示・producer 契約。
  実装に先立ち現行 schema 2 と整合させる。
- (MODIFY) `rust/reversi-ai/src/explain.rs:39-128` の解説 API に候補手ごとの
  観測を追加する。既存の `generate_explanation` と橋渡しの呼び出し方は維持する。
- (MODIFY) `rust/reversi-ai/src/bin/reversi-ai-cli.rs:450` の
  `analyze_with_budget` 呼び出し周辺で Strategic の候補手観測を返す。
- (MODIFY) `tools/reversi-ai-playground/server/session.mjs:232-269` の
  `beginAdvisor` と `web/src/main.ts:284-299` の `scoreMap` 周辺で
  解説データを検証・表示する。web のパスは Playground 配下。
- (NEW) `docs/references/strategic-advisor-score-diagnostics.md` に固定入力、
  再現手順、結果と次に直すべき箇所の判断材料を保存する。

## 仕様と作業順

1. 仕様を更新する。候補手の観測は着手者視点・着手直後と明記する。着手後の
   相手合法手数と合法な隅の座標、返した石数、開放度を返す。
   [抜歯ぃの開放度理論](https://bassy84.net/othello-kaihoudo.html) に沿い、
   返した石ごとに着手後の 8 近傍の空きマスを数えて合計する。複数の石に
   接する空きマスは石ごとに数え、集計対象の石は反転石に限る。相手の合法手が 0 なら、着手者に合法手が
   残るときは相手パス、双方が 0 なら終局を示す。隅が直後に取れる場合は
   座標を危険の兆候として示す。開放度は数値で示し、それ単独から手の良否を
   断定しない。比較対象は同じ局面の別候補手とする。
2. 共有 API と CLI を実装する。探索完了後、ルートの合法候補に対して
   1 回ずつ観測し、既存の候補スコアと対応づける。Strategic の project
   Advisor の成功応答に候補単位の観測を追加し、既存の score と exact を
   保持する。パス・終局の空の候補集合を維持する。
3. 仕様確定後、UI と診断は並行可能。サーバーは観測の型・範囲・座標・
   候補対応を検証し、局面の識別条件とキャンセルを引き継ぐ。全候補の
   検証完了後、盤上の候補のフォーカスまたは選択で解説を読めるようにする。
   解説閲覧は着手と別操作にする。盤面は同じ寸法を保ち、着手・パス・
   セッション更新で古い解説をクリアする。Novice、Trained、Oracle の
   応答・表示は従来の契約を使う。
4. 評価値を診断する。固定 XOT または合法棋譜から序盤・中盤・終盤を
   選び、同一局面で深さ 1〜4、黒白を交換した対応局面、パス・終局を
   観測する。全候補が負になる例は局面・設定・CLI 出力と UI 表示を記録する。
   元のユーザー局面が未提供ならその旨と検査対象を明記する。該当例がない
   場合も対象と結果を残す。静的評価の内訳、パリティ項の視点、探索時の
   符号、exact と heuristic の境界、CLI から UI の変換までを検査し、
   どの条件で何を確認できたか記録する。現行の `eval_parity` は
   色を参照せず固定符号を返すため、深さで変わる寄与の検査候補。
   探索重みの変更と予測石差の導入は後続計画で扱う。

## 検証

- Rust fixture で複数石に接する空きマスの加算、辺の折り返し、隅応手あり・なし、
  X/C 打ちの例外、パスと即終局、回転・反転と色交換を確認する。
- CLI とサーバー fixture で合法手集合、黒白視点、誤形式、欠落、
  期限切れ、混在する exact/heuristic 候補、他 Advisor の互換性を確認する。
- Playground でキーボードとポインターから候補を比較し、解説閲覧で
  着手されないこと、盤寸法、着手後の解説消去を確認する。
- `cargo test -p reversi-ai`、
  `make rust-clippy-local CLIPPY_PACKAGES=reversi-ai CLIPPY_ALL_TARGETS=1` と
  Playground のテスト・ビルドを実行する。Oracle の独立 regret 評価と
  対局成績は、重みや着手選択を変更する後続計画の採用判定で実施する。

## Addresses

N/A
