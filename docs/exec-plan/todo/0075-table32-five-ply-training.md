# Table32 の中終盤を5手ずつまとめて学習する

> **Execution**: Use `/execute-task` to implement this plan. After implementation is complete, use `/review-task` to prepare and create the PR.

Addresses: N/A — 0060 の実装後の学習方針変更。0058 のラベル保存と0018の採用判断は別作業。

## 目的と完了条件

今後の Table32 の規模拡大では、10–59 の独立した最適化を50回から10回に減らす。
1手ごとの学習との比較実験は行わない。既存の教師付き局面を使い、共通の整数重みを
各手の枠に書き出す。評価器は引き続き60枠に別々の値を持てる。
小規模な fixture で学習、出力、再開、オフライン検証、既存評価器での読込を確認し、
運用手順を整えた時点で完了する。本番生成・学習・対局、候補採用は行わない。

50手以降も同じ幅にする。通常は完全読みを想定し、完全読みを残り4マス以下に
制限するゲーム設定では終盤の判断の揺れも許容する。探索設定、教師の完全読み条件、
難易度や着手の乱数は変更しない。全局面を走査するため、実時間の5分の1への短縮や
ピークメモリの減少は前提にしない。

## 仕様と変更範囲

1. (MODIFY) `docs/specs/reversi-ai.md` の0054・0058・0060節（2542–2920行付近）を
   実装より先に更新する。以降のパスの基点は `tools/reversi-ai-training/`。
   新規0060の既定を次の方式に固定し、単体学習でも同方式を明示指定できるようにする。
   既存の単体コマンドの再現用途、旧runと既存成果物の意味を保つ。
   - phase は着手済みの手数。パスで進めない。0058の固定序盤は0060経由でも
     `table32_data.py` の fixed_rows（226行以降）から0–9の検証済みラベルで個別学習する。
     phase 0の固定ゼロは既存の `opening_coverage` 経路だけに限る。
    10–59は先頭を `10 + 5 * ((phase - 10) // 5)`
     とする連続5枠（10–14、15–19、…、50–54、55–59）。60の枠は作らない。
   - 部分学習で指定範囲が境界をまたいで一部だけを含む場合は、固定区間と指定範囲の
     共通部分だけで学習・出力し、実際の対象を明記する。範囲外を学習済みにしない。
     規模拡大の標準手順は10–59全体。指定した手の不足を隣の手で補わない。
2. (MODIFY) `table32_scale.py` の configured・prepare（40–172行）、training_trial・
   program・replay（254–416行）と `table32.py` の settings・prepare・load（123–288行）で
   単体の main（1020行以降）の prepare に `--phase-grouping five-ply-v1` を追加し、
   未指定は単体の従来動作、未知の値はエラーとする。0060は新規作成時に明示して渡す。
   方式の版、所属phase一覧、入力順序とdigestを親子のmanifest・検証に反映する。
   方式未記録の旧runは旧規約で識別し、設定やソースの照合を緩めない。
   `table32_verify.py` の check_shard_compatibility・shard_games（41–62行）を通った
   生成shardを再利用する。旧重みや途中のAdam状態を新方式の初期値には使わない。
3. (MODIFY) `table32.py` の learn_phases（457–544行）で、抽出済みの各splitを
   phase昇順、各phase内は既存順に連結する。局面の特徴量・教師値はそのまま各行1回。
   trainで出現頻度と反転をまとめて計算し、validationも区間単位で停止判定する。
   `table32_optimizer.py` の initial_state（78–114行）以降の計算規約を維持し、
   Adamと整数化を各区間1回ずつ行う。区間ごとに処理し、全区間の浮動小数点状態を
   同時保持しない。出力時に同一の整数表を対象の各phaseキーへ展開する。
   `table32_model.py` の phase・feature_contract（47–93行）と
   `rust/reversi-ai/src/eval/table32.rs`（リポジトリ直下、17–21、202–249、304–316行）の
   60枠、部分モデルの参照規則、評価時のphase、追跡マスクを維持する。
4. (MODIFY) `table32_extract.py` の build・_scale_coverage（15行・221行以降）、
   `table32.py` の cycle・learn_phases、`table32_scale.py` の program、
   `table32_verify.py` の verify（106行以降）で集計・再検証する。
   - 同じ対局の連続局面は相関する。同一ゲームのsplit固定、盤面と手番のD4重複除外、
     予約・露出除外、元phaseごとの局面数・局数下限とprefix別内訳を維持する。
     区間・split別に採用行数、採用元の異なるゲーム数、生成開始時の盤面と手番を
     D4正規化した種類数を記録する。ゲームはshardを含めて識別し、区間内で重複集計
     しない。同じ開始局面の別対局も区別し、行数を独立標本数として扱わない。
   - パラメータ観測頻度は区間単位、MAE/MSEと件数は区間と元phaseの双方で保存する。
     検証行がない場合は欠測とする。0060の独立対局の判定基準は維持する。
   - 学習進捗のphaseには対象の先頭を使い、区間と照合できるcheckpointを残す。
     Adam更新と整数化提案の完了数・設定上限、早期停止、段階の開始・終了・停止、
     経過秒と可読時間、既定間隔（0060は10単位、単体は1単位）と `--progress-every` は既存仕様に従う。
     再開時は完了済み区間を再学習せず、途中の整数化も続行する。オフライン検証で
     所属、入力、集計、各枠の重みを再計算し、改変を拒否する。
5. (MODIFY) `README.md` に10–59と固定序盤を含む0–59の設定例、検証済みshardの再利用、
   新規rootでのprepare/run/resume/verify、偏りと時間・RSSの確認方法を記載する。

仕様確定後に設定・集計の準備とfixture作成を並行できる。設定確定後に学習と出力を
実装し、再開・検証を通してから運用例を確認する。(DELETE) 実装PRの準備後に本計画を削除する。

## 検証

- (MODIFY) `tests/test_table32_cycle_optimizer.py`、`tests/test_table32_scale.py`、
  `tests/test_table32_model.py` で0、9/10、14/15、49/50、54/55、59、部分範囲、
  不足停止、旧形式を検証する。10–59で最適化と整数化は各10回、中終盤は10表を50枠へ展開する。
  10–59だけの部分出力と、0–9を含めた完全版の全60キー（0–59）を区別して検証する。
  区間内の全行が寄与し、隣の区間の行が混ざらず、同一区間の出力が一致することを確認する。
- (MODIFY) `tests/test_table32_cli.py` で単体の明示指定・省略・不正値とmanifestへの保存、
  0058の非ゼロのphase 0教師とopening_coverageの固定ゼロを区別して確認する。
- (MODIFY) `tests/test_table32_data.py` で区間・splitごとにD4同型の開始を1種類と数え、
  validation欠測時は損失がnullとなることを関連の学習テストで確認する。
  同一対局5行なら1局、同じ開始盤面からの別対局なら2局・開始1種類となる例、
  split混入防止、手別損失、再開と連続実行の一致、所属や1枠だけの改変拒否を検証する。
- リポジトリ直下で `python3 -m unittest discover -s tools/reversi-ai-training/tests -p 'test_table32*.py'`
  と `cargo test -p reversi-ai table32` を実行し、既存Rust CLIでもfixture出力を読み込む。
  同じ5手内に異なる値を持つ旧モデルも元の手数で参照できることを確認する。
