# Parent plan: improve and optimize the independent Reversi evaluator

> **Execution**: Do not implement from this parent. Create and approve detailed child plans, then use `/execute-task` for each child and `/review-task` for its PR.

## Objective and completion boundary

Guide the incremental improvement of the project-owned, explainable evaluator.
It will remain distinct from the strongest pattern-learning engine and will be
assessed through the common TT, oracle, time-budget, and endgame foundations.
It remains active until its approved child plans have completed; implementation
detail is intentionally deferred.

## Existing references

- `rust/reversi-ai/src/eval/strategic.rs:8-231` contains current hand-tuned
  corner, stability, mobility, edge, parity, and disc features.
- `rust/reversi-ai/src/eval/mod.rs:1-60` exposes explanation factors.
- `docs/design-decisions/2026-03-02-reversi-ai-design.md:131-158` defines the
  present hand-tuned strategic evaluator.

## Change map

- (MODIFY) future `docs/specs/reversi-ai.md` and design decision record --
  specify each accepted feature and user-visible explanation behavior.
- (NEW) detailed child plans for feature definitions, parameter artifacts, and
  balanced self-play/genetic algorithm optimization.
- (MODIFY) future evaluator, training/tournament tools, and fixtures -- exact
  paths are N/A - detail required before execution.
- (DELETE) this parent only after its approved child plans have completed.

## Intended child work

- Reassess independent features such as corner/X/C exposure, mobility/potential
  mobility, frontier discs, stable discs, edge patterns, disc differential,
  and empty-region parity.
- Specify phase behavior and explanation mapping for every accepted feature.
- Make weights and phase cutoffs reproducible parameter vectors.
- Run balanced, color-swapped, opening-rotated self-play; use the genetic algorithm described below and retain seeds, raw games, and acceptance gates.

## Verification

N/A - detail required before execution. Each child must use common oracle
regret and reproducible self-play reports.

## Addresses

N/A

## 段階と比較案

1. 0062 で候補手の観測と符号診断を Playground に届けた。共有 Rust API は
   本編からも利用できる。[評価値診断](../../references/strategic-advisor-score-diagnostics.md)
   に固定局面と表示の判断材料を記録した。
2. 完了（0064・0065）。開放度、フロンティア石、潜在合法手、辺形
   （ウィング・山・ブロック・爆弾）、X/C 打ちと隅への応手、余裕手、
   終盤の領域偶奇と手止まりを
   [手筋カタログ](../../references/reversi-ai-tactics-catalog.md) に整理した。
   [再生用フィクスチャ](../../references/reversi-ai-tactics-fixtures.json) で
   適用条件・反例・終盤の全候補の完全読み値を照合できる。
   特徴の採用に進む場合は、カタログの試験設計に沿って独立局面・対局で着手の質を検証する。
3. 重みと対局条件を固定できるプロファイルおよび再現可能なリーグを
   [0066](0066-strategic-profile-league.md) で進める。
   現行 Strategic、Novice、採用済み Trained、複数設定の Oracle を固定対戦相手にし、
   同じ開始局面で先後を交換する。標準開始と XOT は成績を個別に報告する。
   探索条件を揃えた評価器比較と、実際の製品設定での強さ測定を両方行う。
   調整用と採用判定用の開始局面を凍結し、対戦相手別成績、引き分け、先後、
   開始局面ペア単位の不確かさ、対局ログを保存する。既存の対局ランナーと
   Oracle アダプターを候補にし、短い試験、再開、入力識別、進捗を仕様化する。
4. 遺伝的アルゴリズム（genetic algorithm、GA）で、評価要素数 × 60 手の
   重みを直接調整する。各個体は着手番号 1〜60 のそれぞれに各評価要素の重みを
   持ち、パスでは着手番号を進めない。対局成績を適応度として選抜・交叉・突然変異を
   繰り返す。現行重みと手調整した少数のプロファイルを基準に置き、特徴の追加効果は
   個別に外した候補で調べる。初期世代を固定相手で絞り、残った候補を総当たり
   させる方式も比較する。
5. ゲーム内の強さをレベル 1〜30 に校正する。レベル 1 はランダム着手または
   対局で同程度と確認できたエンジン、レベル 30 は Oracle の level 21 前後を
   アンカーとする。Oracle の正確な設定は詳細計画で固定する。隣接レベルは
   対戦成績で区別し、上位側の勝率 60% や 70% を優位の目安候補とする。
   1〜2 レベル下でも勝てることを確認し、引き分けを含む勝・分・敗と勝率の
   不確かさを記録する。差が判定できない候補は追加対局または同じ強さ帯で扱う。
   現実の段級位との対応や人間との対局は評価手法の対象外とする。
   X 打ち好き・辺重視は、重みへのバイアスと、同程度の候補から好みで選ぶ方式を
   比較する。同じ強さ帯に収まることと、機会あたりの X 打ち率・辺着手率が増える
   ことを独立対局で確認する。
6. 完了（0063）。Strategic Advisor の盤面・凡例・候補手解説・読み上げ名に
   [評価差と完全読みの石差の表示仕様](../../specs/reversi-ai-local-playground.md#wire-contract)
   を反映した。[0062 の固定入力](../../references/strategic-advisor-score-diagnostics.md)
   を使い、終盤での評価差と石差の切り替え、混在局面での両尺度の表示を確認した。
   手順と結果は 0063 の実装 PR の Verification に記録した。予測石差は
   独立データで校正できる場合の後続候補とする。

採用する特徴・探索予算・勝率帯は後続の詳細計画でレビューする。
講座の起点は [Othello! JAPAN](https://www.othello.org/lesson/lesson/) と
[抜歯ぃの講座](https://bassy84.net/) の初心者・初級・中級・上級編。
