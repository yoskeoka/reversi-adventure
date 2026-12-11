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
3. 完了（0066）。[プロファイルリーグの操作手順と試験結果](../../references/strategic-profile-league.md)
   に、先後交換、固定ノード・Playground の対局条件、XOT の調整用・判定用の分割、
   再開と棋譜検証、対戦相手別の成績と区間推定を記録した。項目 4・5 では同じ
   リーグを使い、評価器の候補、採用閾値、必要な独立開始局面数を測定前に決める。
4. 0067 で遺伝的アルゴリズム（GA）の操作、再開、オフライン検証を実装した。
   [操作手順と240局の固定試験結果](../../references/strategic-genetic-optimization.md)に、
   評価要素数 × 60手の重み、固定相手と候補同士の総当たり、独立判定・列別除去・Oracle
   診断を記録した。[10,272局の本測定結果](../../references/strategic-genetic-optimization.md#本測定結果)の独立判定は保留だった。
   0068 で既存6項・追加18項を5手ごとの12区間で指定できるようにした。
   [手動調整のコマンド](../../references/strategic-genetic-optimization.md#12-区間プロファイルで手動調整を始める)
   で標準初期盤と XOT の特徴の寄与を確認できる。0069 で全24項×12区間の
   [GA 運用手順](../../references/strategic-genetic-optimization.md#v2-の本測定)を実装した。
   標準初期盤と XOT を候補総当たり・世代比較・独立判定に同数配分し、両席で固定シードの
   近似最善手を選ぶ。5世代目の中間報告、10世代目以降の延長、節目の現行 Strategic 戦、
   2ブロックの独立判定とオフライン検証を用意した。
   全24項を動かした本測定は第10世代まで6,912局を完了し、同世代の足切りを通過した候補はなかった。
   0070 で [段階的な試行と制約付き GA](../../references/strategic-genetic-optimization.md#段階的な試行)
   を実装した。初回100局では序盤の開放度係数 +5 が47勝3分50敗、得点率48.5%で、改善は未確認。
   13空き2局面で完全読み参照と局面診断を照合した。Oracle level 12 の打ち継ぎ20局では、
   通常Strategic継続が12勝1分7敗、Oracle継続が13勝3分4敗で、ペア得点率差はOracle側+10ポイント
   （95%区間 −7.5〜+27.5）。3局で勝敗が逆転したが、小標本の観測であり独立判定ではない。
   開放度3セルに限定した GA は2世代56局を完了し、第2世代の足切りは1勝3敗だった。
   次の試行ではユーザーと仮説・対象区間を決め、選んだセルだけを
   GA で調整する。既定値への採用は独立対局と同一実時間予算での比較を得た後に検討する。
   Novice・Trained の比較と、打ち方の個性に向けた列別除去は項目5で扱う。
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
