# Strategic 評価器の遺伝的アルゴリズムによる重み調整

[Strategic プロファイルリーグ](strategic-profile-league.md)の対局と棋譜検証を使って整数係数を
調整する。v2（0069）は24特徴 × 12区間を候補総当たりで調整し、標準初期盤と XOT を同数の
先後ペアで使う。v1（0067）は6特徴 × 着手1〜60を対象に、固定相手方式 A と候補総当たり方式 B を
比較した。係数・対局・判定の契約はそれぞれの仕様を参照。
[v2 の仕様](../specs/reversi-ai.md#strategic-v2-プロファイルの遺伝的アルゴリズム)
[v1 の仕様](../specs/reversi-ai.md#strategic-プロファイルの遺伝的アルゴリズム)

## 12 区間プロファイルで手動調整を始める

0068 で既存6項と追加18項を、5手ごとの12区間で指定できるようにした。
[拡張形式と採点仕様](../specs/reversi-ai.md#12-区間の拡張-strategic-プロファイル)を参照。
`models/strategic/baseline-v2.json` の全追加係数は0。基準表をコピーし、試したい列と区間を変える。

リポジトリルートで実行する。下の例では第1・第2区間の `frontier` と `openness` を
10にする。これは特徴の動作確認用の値。結果のディレクトリを保持すれば、同じ XOT 局面と
プロファイルで比較を再実行できる。

```bash
cargo build --release -p reversi-ai --bin reversi-ai-cli
tuning_dir=$(mktemp -d)
cli=target/release/reversi-ai-cli
"$cli" --xot-opening large > "$tuning_dir/xot.json"
python3 - "$tuning_dir" <<'PY'
import json
from pathlib import Path
import sys

out = Path(sys.argv[1])
profile = json.loads(Path("models/strategic/baseline-v2.json").read_text())
for row in profile["rows"]:
    if row["phase"] in (1, 2):
        row.update(frontier=10, openness=10)
(out / "trial.json").write_text(json.dumps(profile, indent=2) + "\n")

standard = "." * 27 + "WB......BW" + "." * 27
xot = json.loads((out / "xot.json").read_text())
(out / "positions.tsv").write_text(
    f"standard\t{standard}\tB\nxot\t{xot['board']}\t{xot['turn']}\n"
)
PY
for profile in models/strategic/baseline-v2.json "$tuning_dir/trial.json"; do
  name=$(basename "$profile" .json)
  "$cli" --evaluator strategic --strategic-profile "$profile" \
    --opening-depth 3 --midgame-depth 3 --endgame-depth 3 \
    --node-limit-only 100000 --trace-strategic-features \
    < "$tuning_dir/positions.tsv" > "$tuning_dir/$name.moves.tsv" \
    2> "$tuning_dir/$name.features.tsv"
done
printf '%s\n' "$tuning_dir"
cat "$tuning_dir/trial.moves.tsv"
```

`*.moves.tsv` に選択手、`*.features.tsv` に特徴の値・係数・寄与と探索深さ・ノード数を保存する。
試行の結果は固定局面での診断に使う。対局による自動調整には v2 の操作を使う。

## 段階的な試行

仮説と対象着手を決め、同じ基準に対して1特徴ずつ比較する。まず調整用の棋譜で特徴の値と
探索スコアを観測する。開放度の初回試行では、標準初期盤と GA 調整用 XOT 先頭8件から
基準の最善手を15着手目までたどった71局面を使った。最善手と、開放度の値が異なる手のうち
探索値が最大の手との差が得られた70局面で、開放度の差の絶対値の中央値は2だった。
中央値の候補手寄与差を基準の合法手数1手分の10点に合わせて、係数を `+5` とした。
既存の `openness` は負の値を返すため、正の係数は返石がより多くの空きに接する着手を減点する。
変更は区間1〜3（着手1〜15）の開放度だけ。標準と XOT の両方に深さ4、完全読み12空き、
各手100万ノード、同じ抽選方式を使う。

リポジトリルートから実行し、実行結果と設定を保持する。ここでは初回の係数で候補を作る。

```bash
export trial_dir="$(mktemp -d)"
trial_tool=tools/reversi-ai-benchmark/strategic_trial.py
ga_tool=tools/reversi-ai-benchmark/strategic_ga.py
cargo build --release -p reversi-ai --bin reversi-ai-cli
python3 - "$trial_dir" <<'PYTHON'
import json
from pathlib import Path
import sys

out = Path(sys.argv[1])
profile = json.loads(Path("models/strategic/baseline-v2.json").read_bytes())
for row in profile["rows"][:3]:
    row["openness"] = 5
(out / "opening-openness.json").write_text(json.dumps(profile, indent=2) + "\n")
PYTHON
python3 "$trial_tool" prepare --output "$trial_dir/card" \
  --cli target/release/reversi-ai-cli --cli-source-commit "$(git rev-parse HEAD)" \
  --candidate "$trial_dir/opening-openness.json" --root-start 1 --root-end 15 \
  --hypothesis '序盤の返石の開放度を抑えると成績が上がる'
python3 "$trial_tool" run --output "$trial_dir/card" --max-games 60
python3 "$trial_tool" run --output "$trial_dir/card"
python3 "$trial_tool" verify --output "$trial_dir/card" > "$trial_dir/card-verified.json"
jq '{stage, statistics, representative_roots, failures}' "$trial_dir/card-verified.json"
```

調整用の局面で比較を重ねる場合は同じ開始ブロックを使い、別の局面で確認するときは
`prepare --block confirmation` を指定する。どちらも選定シード6900の既存 GA 独立判定
512局面を予約した後の続きから25局面ずつ取る。実測した係数の決定根拠がある場合は
`--coefficient-evidence PATH` でファイルの SHA-256 も凍結する。報告では方式ごとの対象着手数、
勝分敗、ペア単位の区間、着手が変わった局面と反例を確認する。標準は同じ初期盤への依存を考慮する。

### 初回100局の結果

60局で停止し、保存済み棋譜を書き換えずに残り40局を再開した。100局のオフライン照合に
合格し、対局失敗は0件だった。得点は勝1・分0.5・敗0。区間は先後を組にした再標本化。

| 条件 | 勝・分・敗 | 得点率 | 95%区間 |
| --- | ---: | ---: | ---: |
| 合計 | 47・3・50 | 48.5% | 40.0〜57.5% |
| 標準初期盤 | 22・1・27 | 45.0% | 34.0〜55.0% |
| XOT | 25・2・23 | 52.0% | 38.0〜66.0% |
| 候補が黒 | 26・2・22 | 54.0% | 41.0〜67.0% |
| 候補が白 | 21・1・28 | 43.0% | 30.0〜56.0% |

候補の対象着手は標準375手、XOT 175手。開放度が非ゼロだった選択手はそれぞれ363手と150手。
標準の最初のペアでは5手目の同一局面で、基準の `f3`（開放度の値 −4）から候補の
`c3`（−1、寄与 −5）に変わった。初期盤の全4手は開放度が同じ −4 で、同じシードの
着手 `d3` が維持された。5手目を単独解析しても `f3` → `c3` の変化が再現され、
深さ4、両者1,045ノードだった。根は区間1で、葉の評価は区間2に入る。探索ノードは候補6,987,553、基準6,962,152、1手の最大は135,854。
深さ4の局面に加え、12空き以下を完全読みした。

マニフェストのダイジェストは
`e11795b3cf039de6dfd8a0b64ae303f1bb9fdd825095a92343cb661a2f3b5ced`、
報告は `d2021d98abe899e409d4f68efc4e96611f1a67aeabaa939e181940c38f5459c3`。
マニフェストで凍結した実装ソースのコピーも実行成果物と一緒に保存した。

改善は確認できなかった。次に開放度を調べるなら、差が出た局面が属する区間だけを動かして
確認用ブロックで比較する案がある。別の特徴へ進むなら `frontier` を単独で試し、開放度と
フロンティアの評価順が割れる局面を対照にする。次の仮説と適用区間は結果を見て決める。

### 特徴係数の強度スイープ（0071）

0071 の評価カードでは、すべて100局を完了してから比較する。20局時点の
継続・打ち切り基準は適用しない。各カードは標準初期盤50局と XOT 50局を
使い、それぞれの開始局面で候補の黒白を入れ替えたペアを保つ。勝・分・敗、
勝1・分0.5・敗0の得点率、ペア単位の95%区間、標準/XOT別、候補の先後別、
失敗数、特徴値が実際に非ゼロだった局数を記録する。勝率は探索的な観測であり、
複数カードの中から選んだ結果を独立した改善証明や自動採用とは扱わない。

次の51カードを比較する。既存カードは、実行環境に保存済みの実行root・CLI・マニフェスト・
棋譜があり検証できた場合だけ再利用する。20局で止まったカードも、同一の実装・バイナリ・
設定の場合だけ残りを再開する。現在の拡張プロファイルは5着手単位の12行なので、対象範囲は
プロファイル行に対応する1–15、16–35、16–50、1–30、41–50とする。過去の `41–48` という
ラベルだけでは変更したプロファイル行を確定できない。候補の差分と入力一式がない場合、
過去の結果は歴史的記録として残し、この表の対象範囲で新しい100局カードを実行する。
係数または対象区間が違うカードには別の出力先を使う。

| 特徴 | 着手範囲 | 係数 |
| --- | ---: | ---: |
| `frontier` | 1–15 | +1, +5, +10 |
| `potential_mobility` | 16–35 | +1, +5, +10 |
| `corner_access` | 1–25 | +1, +5, +10 |
| `frontier` | 16–35 | +1, +5, +10 |
| `odd_region_access` | 41–50 | +1, +5, +10 |
| `even_region_access` | 41–50 | +1, +5, +10 |
| `potential_mobility` | 1–15 | +1, +5, +10 |
| `reserve_preserved` | 41–50 | +1, +5, +10 |
| `xc_delayed_corner` | 1–30 | +1, +5, +10 |
| `wing` | 16–50 | -1, -5, -10, +1, +5, +10 |
| `mountain` | 16–50 | -1, -5, -10, +1, +5, +10 |
| `block` | 16–50 | -1, -5, -10, +1, +5, +10 |
| `bomb` | 16–50 | -1, -5, -10, +1, +5, +10 |

`reserve_preserved` は候補手の後も相手の全合法応手を通じて保持される排他的な
合法手を評価する。`xc_delayed_corner` の素の特徴値は遅れて隅を取られる危険を
負値で表すため、正の係数がその候補を減点する。辺形状4特徴は自分側を正、相手側を
負として数えるため、正の係数は自分の形を加点し、負の係数は減点すると同時に相手の
形を加点する。mountainが一般に好形とされる知見も、採用の前提ではなく他の辺形状と
同じ対局条件で比較する。結果の解釈では符号の両面と、各形が実際に出た局面を確認する。

全カードで実行バイナリ、基準プロファイル、候補プロファイル、マニフェスト、
固定検索設定、開始局面、先後ペア、各棋譜、レポートのダイジェストを保持する。
カード完了ごとにオフライン検証し、短い結果要約と検証済み出力のダイジェストを
本文に追記して個別コミットする。100局そろわないカード、失敗局、欠落ペア、
不一致のある出力は評価結果として集計しない。


### 0071 特徴係数スイープ結果

51カードすべてが100局（標準50局、XOT 50局、50先後ペア）を完了し、保存棋譜と入力digestのオフライン検証に合格した。失敗局は0。全5,100局を通じたカード別得点率の単純平均は50.19%。ペア単位95%区間が50%を上回ったカードは2件、50%を下回ったカードは1件、50%を含むカードは48件だった。探索的な51比較に伴う多重比較があるため、区間が50%を上回った2カードも強さの確認や係数採用の根拠にはしない。

この結果から、`frontier` を着手16〜35（phases 4〜7）で `+10` とするカードを
`models/strategic/default-v2.json` の暫定既定値に選んだ。結果は64勝5分31敗、得点率
66.5%、ペア単位95%区間58.0〜75.0%（標準初期盤65.0%、XOT 68.0%）。選択局面で特徴値が
非ゼロだったのは1,000手中962手。このカードは51枚の同一スイープから選ばれているため、
この区間は選択による多重比較を補正せず、独立した強さの確認を示さない。

対象特徴の値が候補側の選択着手で1%未満しか非ゼロにならなかったカードは9件（5件は0回）だった。低露出のカードは係数の効果を判定しにくく、特に対象特徴が現れなかったカードの得点率を特徴の有効性として解釈しない。

0070で記録した+1の先行試行は、元の棋譜・バイナリ・マニフェストが実行環境になく検証できなかった。そのため、下記の+1カードは先行カードの継続ではなく、新しい凍結済み入力による独立した100局試行として記録する。先行試行の履歴と結果は変更しない。以下のmanifest digestはpayload digest、report digestは検証済みreportのpayload digestで、併記したreport.json SHA-256は保存ファイル自体のdigestである。各カードを個別に記録し、カードごとにコミットした。

### 序盤の打ち継ぎと局面の参照

打ち継ぎでは、通常カードと同じ序盤を15着手目まで使い、両席を同じ Egaroucid level 12 に替える。
`ga_receipt` に検証済みの Egaroucid 7.8.1 の `runtime.json` の絶対パスを設定する。
初回は標準・XOT の各5ペアを使い、ペアを増やす場合は別の出力先で `--pairs-per-opening` に
最大25を指定する。打ち継ぎによる得点率・石差の変化には、継続エンジンと盤面の相性も含まれる。

```bash
python3 "$trial_tool" oracle-prepare --trial "$trial_dir/card" --output "$trial_dir/oracle" \
  --oracle-receipt "$ga_receipt" --switch-placement 15 --pairs-per-opening 5
python3 "$trial_tool" oracle-run --output "$trial_dir/oracle" --max-games 2
python3 "$trial_tool" oracle-run --output "$trial_dir/oracle"
python3 "$trial_tool" oracle-verify --output "$trial_dir/oracle" | \
  jq '{saved_games, paired_differences, representative_reversals}'
```

完全読みの参照は、まず13空きで全合法手を解けるノード数を確認する。
`--max-empty` は21まで広げられる。打ち切りは空き数別に保存し、全合法手を読めた盤面だけ
診断で採点する。開放度の成立例と反例は手筋フィクスチャでも比較できる。

```bash
python3 "$trial_tool" prepare-reference --card "$trial_dir/card" --output "$trial_dir/exact" \
  --kind exact --nodes 1000000 --watchdog-seconds 30 --max-empty 13 --positions-per-empty 2
python3 "$trial_tool" run-reference --output "$trial_dir/exact" --max-positions 1
python3 "$trial_tool" run-reference --output "$trial_dir/exact"
python3 "$trial_tool" verify-reference --output "$trial_dir/exact"
python3 "$trial_tool" diagnose --card "$trial_dir/card" --reference "$trial_dir/exact" \
  --output "$trial_dir/exact-diagnosis"
python3 "$trial_tool" diagnose --card "$trial_dir/card" --fixture example m \
  --fixture control initial-potential --output "$trial_dir/opening-diagnosis"
python3 "$trial_tool" verify-diagnosis --output "$trial_dir/exact-diagnosis"
python3 "$trial_tool" verify-diagnosis --output "$trial_dir/opening-diagnosis"
```

初回のOracle打ち継ぎは標準・XOT各5ペア、計20局で完了した。15着手後に同じ棋譜から
Egaroucid level 12へ切り替え、完了した全棋譜をオフライン検証した。通常Strategic継続は
12勝1分7敗（62.5%）、Oracle継続は13勝3分4敗（72.5%）。同一ペアの得点率差はOracle側
+10ポイント（95%区間 −7.5〜+27.5ポイント）、平均石差はStrategic +4.3、Oracle +3.1で、
差 −1.2石（95%区間 −8.2〜+7.7）。標準5ペアの差はOracle側+10ポイント
（0〜+30）、XOT 5ペアは+10ポイント（−20〜+35）。いずれも小標本の観測で、序盤候補の
強さを示す独立判定ではない。両方式の棋譜で3局の勝敗が逆転した。代表例のXOT局では
45空きの最初の分岐で白のStrategicがb4、Oracleがd3を選び、最終石差はそれぞれ−26、+4。
全20局が完了し、対象外・失敗・片側のみのペアは0件、13回の強制パスを含む。Oracleの
応答時間合計は340.506秒（実行呼び出し間の経過時間は913秒）。

Oracle打ち継ぎのマニフェストpayload digestは
`63cdd441a99bb2a8f051f242cefe030086f195c7ccb8eba84cbead6a62308a4e`、レポートdigestは
`57b91dc3e560e3c53af441c27cc96da8e82792726ad2e959e18ca9ccd8da1897`。代表反転棋譜では
15着手後45空きの局面から分岐し、後半の最大共通着手位置での石差差分は36石だった。

初回試行の棋譜から13空きの2局面を選び、1局面で停止してから再開し、100万ノード以内に
双方の全合法手を完全読みした。基準と候補は両局面で同点最善に一致し、最善との差と
勝ち手の見落としはいずれも0。標準ペア0の黒を候補にした元棋譜では白番で、`b2`・`b7`・
`g8` が −50 で並び、両プロファイルは `b7` を選んだ。`b2` 着手後の12空きを独立の
Python 探索でも照合した。終局の55黒・7白・2空きを `winner-empty-v1` で採点し、
白視点 −50 と一致した。参照報告は
`d29fc71fdb5ac8a9c9f8a3502011d944d4fc3e125604b4db427b2e1a30f8a33b`、
局面診断は `1aaea25b96817e98cee3310c1cc9a12d728e2c4628d1f97c3e8431d8966dfddb`。

### 後続仮説の試行

0070の継続条件に従い、各仮説を別カード・別候補として評価する。20局の先行判定が
10/20点未満ならそこで停止し、10/20点以上の場合だけ残り80局を明示的に続行する。
特徴係数と適用区間は候補プロファイルに固定し、結果を見て同じカードの設定を変更しない。

最初の後続候補は `frontier` 単独、係数 `+1`、着手1〜15。カードは100局分を凍結し、
10標準初期盤ペアの20局で停止した。候補は9勝0分11敗、得点9/20（45%）で、継続条件に
届かなかった。これは標準初期盤だけの早期フィルターであり、XOTを含む100局評価でも
特徴全体の否定でもない。対象区間で特徴寄与が非ゼロだった観測は150件中109件で、
代表局面では10〜11手目の着手が変わった。失敗局は0件。
オフライン再生検証: 合格。

- 保存先: `.local/reversi-ai-runs/0071-frontier/pilot/card`
- manifest digest: `7103ce30ee776e3433171aeae3f4092c7f03894d1779b05369ad95dc797d033d`
- `report.json` SHA-256: `10403604e9521c5162f384cccf925e4075f93f05e126da60f19c3e8c023bb7eb`
- CLI source commit: `e7d6ca6084c8b88a1c30f48b4e5d086fdf83c1af`

次に `potential_mobility` 単独を係数 `+1`、着手16〜35で評価した。20局は9勝0分11敗、
得点9/20（45%）で継続条件に届かず、規定どおり停止した。標準初期盤の先行10ペアのみで、
XOTを含む100局判定ではない。特徴寄与は200観測中183件で非ゼロ、20〜24手目に
着手変化の例があった。失敗局は0件。係数+1のこの設定は中盤の改善を示さなかった。
オフライン再生検証: 合格。

- 保存先: `.local/reversi-ai-runs/0072-potential-mobility-mid/card`
- manifest digest: `56c429a91ebe5dd9f7f765093776ec2b9f6be0309a214d6e33cbfae1f9926235`
- `report.json` SHA-256: `1457bac85e9edb3e150c25a7e676e97bb10d89af76bd763963bf00be3795c71e`
- CLI source commit: `e7d6ca6084c8b88a1c30f48b4e5d086fdf83c1af`

`corner_access` は係数 `+1`、着手1〜25で評価した。先行20局は10/20点で継続条件を
満たしたため、100局まで完了した。結果は49勝2分49敗、得点率50.0%で、改善は確認できない。
標準は25勝0分25敗、XOTは24勝2分24敗。標準の625観測では特徴値・寄与とも非ゼロが0件、
XOTでは425観測中7件だけが非ゼロで、代表ルートの着手変化はなかった。早い着手範囲では
係数+1のcorner accessはほぼ働かなかった。失敗局は0件。
オフライン再生検証: 合格。

- 保存先: `.local/reversi-ai-runs/0073-corner-access-early/card`
- manifest digest: `0e3b8cdcadfd84042a2251f0be41f8399511d8cd76f84e1b3b69e28071cce605`
- `report.json` SHA-256: `7a53acab20b0fcc3000663cfa46cf696359a1f3c87381419d0fbe88f746b7e54`
- CLI source commit: `e7d6ca6084c8b88a1c30f48b4e5d086fdf83c1af`

中盤の `frontier` は係数 `+1`、着手16〜35で評価した。先行20局が10/20点だったため
100局まで続行した。結果は54勝3分43敗、得点率55.5%（95%区間48.5〜62.5%）。標準は
28勝0分22敗（56%）、XOTは26勝3分21敗（55%）。500観測中448件で寄与が非ゼロとなり、
17〜24手目の着手変化を確認した。失敗局は0件。区間は50%を含むため改善確定ではないが、
独立した確認試験に進める候補として残す。
オフライン再生検証: 合格。

- 保存先: `.local/reversi-ai-runs/0074-frontier-mid/card`
- manifest digest: `e6a23e1ffac6eae6768dfefc33fa9f9b85cc6b83dd634bb4b28bce973cfdc70a`
- `report.json` SHA-256: `3b70864671cd7012b1a79e782cc28b70459df2feb97ce2868be9c46dc38a4cda`
- CLI source commit: `e7d6ca6084c8b88a1c30f48b4e5d086fdf83c1af`

終盤の `odd_region_access` は係数 `+1`、着手41〜48で単独評価した。先行20局が10/20点
だったため100局まで続行。結果は48勝2分50敗、得点率49.0%（95%区間47〜50%）。標準は
25勝0分25敗、XOTは23勝2分25敗。200観測中111件で寄与が非ゼロだったが、代表ルートの
着手変化はなく、改善は確認できない。`even_region_access` は別特徴のため、この結果には
含めていない。失敗局は0件。
オフライン再生検証: 合格。

- 保存先: `.local/reversi-ai-runs/0075-odd-region-access-corrected/card`
- manifest digest: `cfdb77a55f430eeb593701437b999bf69cf9a564f3dcb9b2fca4caa7e0bcca6e`
- `report.json` SHA-256: `350883c81c04e78c55c66ea777d91a8284cd64b59a6535eb45bbe82a8791c81e`
- CLI source commit: `e7d6ca6084c8b88a1c30f48b4e5d086fdf83c1af`

対照として `even_region_access` も係数 `+1`、着手41〜48で単独評価した。先行20局は
11/20点で継続条件を満たし、100局を完了。結果は50勝2分48敗、得点率51.0%
（95%区間50〜53%）。標準は26勝0分24敗（52%）、XOTは24勝2分24敗（50%）。200観測中
80件で寄与が非ゼロだったが、代表ルートの着手変化はなかった。区間は50%を含み、改善は
確認できない。odd/evenのどちらも単独係数+1では強さの根拠にならなかった。失敗局は0件。
オフライン再生検証: 合格。

- 保存先: `.local/reversi-ai-runs/0076-even-region-access/card`
- manifest digest: `dea79b7190d6a8486ed52ee2b6cd5e6e87c81ec9dc310af3c5e7b21ad21a8866`
- `report.json` SHA-256: `3d780500061703abe56a0cad80307bc318d8c04a0761cb12b59750c7eaecfcad`
- CLI source commit: `e7d6ca6084c8b88a1c30f48b4e5d086fdf83c1af`

序盤の `potential_mobility` は係数 `+1`、着手1〜15で評価した。先行20局は6勝1分13敗、
得点6.5/20（32.5%）で継続条件に届かず、標準初期盤のみで停止した。特徴寄与は150観測中
125件で非ゼロ、5手目に複数の着手変化があったが、結果は候補に不利だった。XOTを含む
100局判定ではない。失敗局は0件。
オフライン再生検証: 合格。

- 保存先: `.local/reversi-ai-runs/0077-potential-mobility-early/card`
- manifest digest: `7e5de797717416155c462d51dc9829cdf3df3c61f336cf0e916e906c65915acc`
- `report.json` SHA-256: `e46870510cbf658f126fae4341acff43fb7e25b4bdb19e5d7a82363bedd1b649`
- CLI source commit: `e7d6ca6084c8b88a1c30f48b4e5d086fdf83c1af`

序中盤の Oracle 推定が必要なら、通常棋譜から異なる盤面を12〜24件選ぶ。
選定ファイルは `game`（カード上の対局 ID）、`empties`（着手直前の空き数）、
`case`（`example`、`counterexample` または `control`）、`reason` のオブジェクト配列。
`prepare-reference --kind oracle --positions PATH --oracle-runtime-receipt "$ga_receipt"`
に `--oracle-depth` と `--watchdog-seconds` を指定する。別の深さで順位の安定性も見るなら
`--oracle-check-depth` を追加する。参照を解いた後は、完全読みと同じ `diagnose` の
入口で、各手の推定順位、最善に近い手、欠測を確認する。

### 制約付き v2 GA の小規模試験

結果から動かすセルを決める。次の制約は、開放度だけを `+5` の近くで動かす経路の試験用。
報告のパスは制約ファイル基準の相対パスまたは絶対パスを使う。その他のセルは開始プロファイルの
値を維持する。無効化したいセルは、開始プロファイルで0にして制約のセル一覧から外す。

```bash
cat > "$trial_dir/constraints.json" <<'JSON'
{
  "cells": [
    {"feature": "openness", "phase": 1, "min": 2, "max": 8},
    {"feature": "openness", "phase": 2, "min": 2, "max": 8},
    {"feature": "openness", "phase": 3, "min": 2, "max": 8}
  ],
  "trial_reports": ["card/report.json"]
}
JSON
python3 "$ga_tool" prepare --preset smoke-v2 --output "$trial_dir/constrained-ga" \
  --cli target/release/reversi-ai-cli --cli-source-commit "$(git rev-parse HEAD)" \
  --oracle-runtime-receipt "$ga_receipt" --start-profile "$trial_dir/opening-openness.json" \
  --constraints "$trial_dir/constraints.json"
python3 "$ga_tool" run --output "$trial_dir/constrained-ga" --max-games 1
python3 "$ga_tool" run --output "$trial_dir/constrained-ga"
python3 "$ga_tool" verify --output "$trial_dir/constrained-ga"
```

実機試験では1局で停止して再開し、候補総当たり48局、世代比較4局、足切り4局を
オフラインで照合した。8個体分の保存プロファイルはすべて範囲内で、他のセルは開始値と一致。
第2世代の首位は第1世代首位に0勝1分3敗、現行 Strategic に1勝0分3敗で独立判定の候補なし。
マニフェストは `18c1175b4ec01da6017c5e57e5aa9d8701dfac783776e6935ea167f97b324f10`、
第2世代の節目の報告は `f080e15291043bd5c7f12df4229dec672083e69767bf84c4338cdaa227d58af7`。

### 既存 v2 成果物の照合

凍結済みランの `manifest.json` にある `producer.commit` を既存ランとは別の
チェックアウトに復元する。記録した入力パスと SHA-256 を維持し、作成時の CLI を使う。
CLI の再ビルドで元のバイナリとダイジェストが変わった場合は、記録した実行ファイルを復元する。

```bash
commit=$(jq -er '.producer.commit' "$ga_out/manifest.json")
checkout=$(mktemp -d)
git worktree add --detach "$checkout" "$commit"
python3 "$checkout/tools/reversi-ai-benchmark/strategic_ga.py" verify --output "$ga_out"
```

再開などが必要な場合も同じチェックアウトから `run`、`extend`、`judge` を呼ぶ。
実行ソースのファイル SHA-256 も固定する。作成時に未コミットのソースを使ったランでは、
コミットに加えて一致するソースの保存コピーが必要になる。

旧本測定の固定フィクスチャでは、`d7349442a689707fb7206ead178cb36f0a65ef12` の
チェックアウトに復元し、元のマニフェスト、初代のプロファイルと保存済み先頭1局を照合した。
完了1局、目標10世代、予定6,912局の途中状態として検証に合格した。

## v2 の本測定

リポジトリルートで実行する。Egaroucid 7.8.1 の検証済み receipt の絶対パスを
`ga_receipt` に設定する。新たに用意する場合は
`python3 tools/reversi-ai-oracle/oracle.py prepare-runtime --output-dir DIR`
で生成した `runtime.json` を使う。ランごとに新しい出力先を選ぶ。再開・延長・判定・検証の
ために準備時のリリース CLI、モデル、局面データ、Oracle リソース、実行ソースを保持する。

```bash
export ga_receipt=/absolute/path/to/runtime.json
export ga_out=/absolute/path/to/0069-measurement-v2
ga_tool=tools/reversi-ai-benchmark/strategic_ga.py
cargo build --release -p reversi-ai --bin reversi-ai-cli
python3 "$ga_tool" prepare --preset measurement-v2 --output "$ga_out" \
  --cli target/release/reversi-ai-cli --cli-source-commit "$(git rev-parse HEAD)" \
  --oracle-runtime-receipt "$ga_receipt"
```

次のコマンドを1区切りずつ実行する。1回で最大512局を保存する。第5世代の全シードが
完了すると一時停止するので、`midpoint.json` の対第1世代・対前世代の伸び、収束診断、
対現行 Strategic の成績を確認してから、同じコマンドで第6世代に進む。既定の目標は第10世代。
初回の目標を変える場合は準備時に `--target-generation N` を指定する。
中断後も同じ出力先で続けられる。stderr の `done` は保存済み局数、`total` は目標世代までの
予定局数。独立判定の進捗は割り当てたブロックの局数を表示する。

```bash
python3 "$ga_tool" run --output "$ga_out" --max-games 512
```

| 節目 | 調整・世代比較・足切りの累計 | 独立判定の1候補あたり |
| --- | ---: | ---: |
| 第5世代 | 3,264 | 1,024 |
| 第10世代 | 6,912 | 1,024 |
| 第15世代 | 10,560 | 1,024 |

第10世代までの調整と独立判定1回で計7,936局。第5世代を中間停止として迎えた場合は
中間報告と足切りまで行う。第10世代が完了し候補が足切りを通過したら、独立判定を明示的に
開始する。1区切りずつ同じコマンドで完了まで進める。標準と XOT を各256ペア使い、Oracle の
固定局面解析は局数に含めない。

```bash
python3 "$ga_tool" judge --output "$ga_out" --target-generation 10 --max-games 512
```

さらに調整すると決めた場合は、第10世代の目標完了後に第15世代まで延長できる。
`extend` は次の目標を記録する。続く `run` を区切りごとに実行すると、第11〜15世代に
3,648局を追加する。第15世代の目標完了後は、第15世代を指定して判定できる。

```bash
python3 "$ga_tool" extend --output "$ga_out" --target-generation 15
python3 "$ga_tool" run --output "$ga_out" --max-games 512
# 第15世代完了後
python3 "$ga_tool" judge --output "$ga_out" --target-generation 15 --max-games 512
```

延長後も、元の目標世代を指定して中断した判定を再開できる。候補が同じなら既存の判定を
参照し、別の候補なら次の未使用ブロックを使う。判定の区間と採用条件を確認した後、CLI の
既定値に反映するかは別途判断する。

```bash
python3 "$ga_tool" verify --output "$ga_out"
(
  set -euo pipefail
  cd "$ga_out"
  find . -type f -name '*.json' -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS
  sha256sum --quiet -c SHA256SUMS
)
```

`verify` はエンジンを起動せず、保存済み局と成果物を凍結条件から再計算する。
`manifest.json` に入力と初回目標、`extensions/` に延長履歴、`profiles/` に係数、
`generations/` に世代結果、`milestones/` に足切りと収束の診断、`targets/` に目標の
完了結果を保存する。`games/` の棋譜には全合法手の解析と着手抽選の根拠が入る。
判定ブロックの予約、採用条件の結果、Oracle 診断は `judgments/` で確認できる。
測定終了時に作った `SHA256SUMS` とともに、出力先全体を保存する。後日照合する場合は
出力先で `sha256sum --quiet -c SHA256SUMS` を実行する。

### v2 の小規模試験

別の出力先で準備時に `--preset smoke-v2` を指定する。探索条件は本測定と共通。
`run --max-games 1` で1局を保存してから `run` で再開すると、第2世代までに56局を保存する。
足切り通過時は `judge --max-games 1`、次いで `judge` で判定の8局を完了できる。
最後に `verify` を実行する。小規模試験の判定は動作確認に使う。

0069 の実装検証では、リリース CLI と Egaroucid 7.8.1 の検証済み receipt を使った。
1局で停止して再開し、第2世代までの候補総当たり48局、世代比較4局、足切り4局を完了した。
`verify` と69件の JSON 成果物の SHA-256 照合に合格した。足切りは0勝0分4敗で判定対象なし。
判定の8局、途中再開、同一候補での判定の再利用、
別候補での第2ブロック確保、ブロック枯渇は決定的なフィクスチャで検証した。
Oracle の診断経路は別途、標準・小規模試験の世代比較 XOT・終盤の固定参照局面で実行し、
ヒューリスティック2件と完全読み1件をオフラインで照合した。

## 本測定の操作

以下は v1（0067）の測定を再現する操作。

リポジトリルートで実行する。検証済み Egaroucid 7.8.1 の receipt が必要。
既存の receipt を使うか、`python3 tools/reversi-ai-oracle/oracle.py prepare-runtime --output-dir DIR`
で用意し、完成した `runtime.json` の絶対パスを `ga_receipt` に設定する。再開には同じ出力先、
実行ファイル、モデル、Oracle リソースと実行ソースを使う。最初の実行後は `ga_out` を保存し、
同じコマンドで再開できる。別の条件で測定するときは新しい出力先を指定する。

```sh
export ga_receipt=/absolute/path/to/runtime.json
export ga_out=/absolute/path/to/0067-measurement
bash <<'GA'
set -euo pipefail
ga_tool=tools/reversi-ai-benchmark/strategic_ga.py
if [ ! -f "$ga_out/manifest.json" ]; then
  cargo build --release -p reversi-ai --bin reversi-ai-cli
  python3 "$ga_tool" prepare --output "$ga_out" --preset measurement \
    --cli target/release/reversi-ai-cli --cli-source-commit "$(git rev-parse HEAD)" \
    --oracle-runtime-receipt "$ga_receipt"
fi
while :; do
  ga_result=$(python3 "$ga_tool" run --output "$ga_out" --max-games 512)
  ga_stage=$(python3 -c 'import json, sys; print(json.load(sys.stdin).get("stage", "complete"))' <<<"$ga_result")
  if [ "$ga_stage" = complete ]; then
    break
  fi
  printf '%s\n' "$ga_result"
done
ga_verified=$(python3 "$ga_tool" verify --output "$ga_out")
test "$ga_result" = "$ga_verified"
(
  cd "$ga_out"
  find . -type f -name '*.json' -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS
  sha256sum --quiet -c SHA256SUMS
)
GA
```

各 `run` 呼び出しは512局以下を保存する。1区切りだけ実行するときは
`python3 tools/reversi-ai-benchmark/strategic_ga.py run --output "$ga_out" --max-games 512`
を使う。中断後は同じディレクトリで再開する。stderr の `done` と `total` は実験全体の局数で、
Oracle 参照値の照合は別の境界行で表示される。

| 段階 | 本測定 | 小規模試験 |
| --- | ---: | ---: |
| 固定相手で世代更新 | 4,608 | 72 |
| A 固定相手で最終選抜 | 384 | 24 |
| B 総当たりで最終選抜 | 384 | 24 |
| 共通比較 | 384 | 12 |
| 独立判定 | 4,128 | 96 |
| 列別除去 | 384 | 12 |
| 合計 | 10,272 | 240 |

出力先全体を保存する。主なファイルは `manifest.json`、`profiles/`、`generations/`、
`shortlist/`、`games/`、`common-comparison.json`、`selection.json`、`decision.json`、
`ablation.json`、`oracle-regret.json`、`report.json` と `SHA256SUMS`。
`report.json` には各 JSON の SHA-256 と、実測時間を除いた固定ノード棋譜の投影が入る。
`profiles/candidate.json` は `--evaluator strategic --strategic-profile PATH` で読める。
独立判定の標準初期盤は XOT と別掲する。列別除去と Oracle の着手診断は寄与の確認に使う。
候補の既定値への採用は独立判定と採用審査を経て判断する。

XOT は12石の盤面から始まるため、行1〜8の係数を固定する。石差項は51石から有効で、
行1〜47を固定する。本測定の固定設定では残り12空きから完全読みを試み、完全読みが
完了した値には重みが入らない。着手履歴から静的評価が参照した行や回数は推定できない。
標準初期盤の対局は序盤を含む参考値として使う。

## 小規模試験の再現

本測定の `prepare` を `--preset smoke` に替え、新しい出力先で実行する。固定ノードは
深さ2・完全読み4空き・10,000ノードで、試験用 Oracle は深さ1と2。再開を検証する場合は
`run --max-games 1`、`run --max-games 35`、局数上限なしの `run`、`verify` の順に実行する。
36局目は第1世代の最後の局であり、次回呼び出しで世代記録と次世代の係数を確定する。

## 固定試験結果

リリース CLI と Egaroucid 7.8.1 で240局を完了した。1局と36局で停止して再開し、最初の
棋譜の SHA-256 を維持した。オフラインの `verify` は `run` の最終 JSON とバイト単位で一致した。
別の出力先で同じ seed から実行した固定ノード180局を現行の検証コードで再生し、実測時間を
除いた投影が一致した。全プロファイル、世代記録、最終選抜と共通比較も一致した。比較側の
棋譜は、再開開始時の進捗と独立判定の時間集計を追加する前に開始した実行から取得した。

再開後の最後の呼び出しは実時間259.4秒。XOT のゼロ始まり行 ID は世代更新3561、
最終選抜1662・880、共通比較1620、独立判定7071・8360。
共通比較は A が 5/0/1、B が 5/0/1（勝/分/敗）。選んだ枠は
`s6701-a` で、基準表から 46 セルが変わった。
候補ファイルを CLI に明示して標準初期盤の合法手を受け取った。

| 探索 | 相手 | 候補 勝/分/敗 | 候補得点率の95%区間 | 基準表 勝/分/敗 | 対応付き得点率差の95%区間 |
| --- | --- | ---: | ---: | ---: | ---: |
| 固定ノード | `strategic` | 2/0/2 | 50%〜50% | 2/0/2 | — |
| 固定ノード | `novice` | 4/0/0 | 100%〜100% | 4/0/0 | — |
| 固定ノード | `trained` | 4/0/0 | 100%〜100% | 4/0/0 | — |
| 実用設定の試験 | `strategic` | 2/0/2 | 50%〜50% | 2/0/2 | 0%〜0% |
| 実用設定の試験 | `novice` | 4/0/0 | 100%〜100% | 4/0/0 | 0%〜0% |
| 実用設定の試験 | `trained` | 4/0/0 | 100%〜100% | 4/0/0 | 0%〜0% |
| 実用設定の試験 | `strong-engine-hcap-v1` | 1/0/3 | 0%〜50% | 2/0/2 | -50%〜0% |
| 実用設定の試験 | `oracle-0018-acceptance-v1` | 1/0/3 | 0%〜50% | 1/0/3 | 0%〜0% |

上表は独立判定の XOT 2件。標準初期盤は各条件1ペアで、得点を `decision.json` に別掲した。
棋譜は `games/` に保存した。
固定ノードの対現行 Strategic の得点率は 50%。
試験判定は `inconclusive`。区間と得点率は小規模試験の動作確認に使う。

除去側の勝/分/敗は `corner_control`・`edge_control`・`mobility` が各0/0/2、
`parity`・`piece_count`・`stability` が各1/0/1。
各列の独立 XOT は1件で、区間は算出しなかった。Oracle の固定診断では
ヒューリスティック 3 局面、完全読み 1 局面、混在 0 局面で比較した。
全局面で同じ着手を選び、両者の平均 regret はヒューリスティックと完全読みでともに0だった。

生出力はワークスペースの `.local/reversi-ai-runs/0067-smoke-QCEUKB/resumed` に保存した。
実行時の producer commit は `39a49c724dfb53b8d4848339004abda6583f734a`。
試験は実装コミット前の worktree で行った。実行したソースは manifest のハッシュで識別できる。

- manifest digest `8192a4a36518eb9e0ea64cc844ade9e354bb3fe95b995ce029d35b89f58feb03`
- report digest `d78af1a3e2adb25e958484b42d7a6c71ec4ff89cf3bb09614a3c1c16650c1980`
- 固定ノード棋譜の投影 `737fb5d9500e7253457c6a8ad211162dc84e248ab6f50025c85594bf50f54fab`
- 候補の正規化 SHA-256 `26e5ff6b1b8eaba1cff54c8d45d0d52b10f368557a09ad9c795da574f2c06aae`


## 本測定結果

実行者が producer commit `c552d9fe3036e4e31a78e810497adb44b1e5bd20` で
本測定10,272局を完了した。実行時のオフライン検証と、保存された `SHA256SUMS` の
再照合が通過した。保存先はワークスペースの
`.local/reversi-ai-runs/0067-measurement-c552d9f`。

- manifest digest `f430ffec2f881b0d55d950674b5ffec387d1f7d454b973a462c41091a181b9e8`
- report digest `3570a5555d7fd9f6b568a9620fd347dda0a725f3a3a10e219d89d5ebf54bdc57`

共通比較で選んだ枠は `s6702-a`。独立判定の固定ノード・対現行 Strategic は
得点率50.39%、95%区間45.12〜55.47%、基準55%。判定は `inconclusive`。

#### 01. `frontier` 1–15、係数 +1

- 結果: 50勝2分48敗、得点率 51.0%、ペア単位95%区間 45.0%〜58.0%、失敗 0局。
- 標準/XOT: 52.0% / 50.0%。候補黒/白: 57.0% / 45.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 427/550、合法手で非ゼロ 427/550。
- manifest payload digest: `08ca9629e0befb03fe411e1fe1ace79f26c7d19e1653680538e1e73b095b9dab`
- verified report payload digest: `59c751372d6c4657e3121105322606ae6bbdcb710419cfe677af348c546fbf04`
- report.json SHA-256: `a7d1c0197ef94b5cdd9bf1e5b9dcc413913b32f2ceb08e404c7a72e7caaa40c2`

#### 02. `frontier` 1–15、係数 +5

- 結果: 50勝4分46敗、得点率 52.0%、ペア単位95%区間 44.0%〜60.0%、失敗 0局。
- 標準/XOT: 45.0% / 59.0%。候補黒/白: 50.0% / 54.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 451/550、合法手で非ゼロ 451/550。
- manifest payload digest: `69739d4b3c6da3c796b2b27c6311d9842d90568e38b56a3227d7d15a15d3da74`
- verified report payload digest: `524fce5361f075eca0bdd44f2a9b1ee571fe5d34bc1a1e2c78c47dd926e065f8`
- report.json SHA-256: `eb512ed6ac59e2dcd93e43d2a8684e017f641f727d1e73357f430b569b788695`

#### 03. `frontier` 1–15、係数 +10

- 結果: 47勝6分47敗、得点率 50.0%、ペア単位95%区間 42.0%〜58.0%、失敗 0局。
- 標準/XOT: 46.0% / 54.0%。候補黒/白: 48.0% / 52.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 447/550、合法手で非ゼロ 447/550。
- manifest payload digest: `a20c2059074eb0f984437e261d6d488bca9401354a6f685dd0ffc2b0862bb256`
- verified report payload digest: `6902112bbfb8ec181ead50aa760eb81f3f1ab2ef4b754cc907efb15a706b8cd9`
- report.json SHA-256: `ca367adc46d8bf5080207262c53faab61d9facf56f126a45451c888347a34c7c`

#### 04. `potential_mobility` 16–35、係数 +1

- 結果: 53勝2分45敗、得点率 54.0%、ペア単位95%区間 46.5%〜61.5%、失敗 0局。
- 標準/XOT: 54.0% / 54.0%。候補黒/白: 56.0% / 52.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 936/1000、合法手で非ゼロ 936/1000。
- manifest payload digest: `6342196426450099f7b494845cbb0ea7e0f280757544486b83eea82c13edfa9a`
- verified report payload digest: `a7b895a1bf9a8fece3cd7779bb3e1c406f764f265cdfca6944e40d0d15a01226`
- report.json SHA-256: `4b43625bd8c63aa0c3a157f00b5805e40fd57ade9ae37c0d341eec44dc9167ba`

#### 05. `potential_mobility` 16–35、係数 +5

- 結果: 39勝0分61敗、得点率 39.0%、ペア単位95%区間 29.0%〜50.0%、失敗 0局。
- 標準/XOT: 42.0% / 36.0%。候補黒/白: 46.0% / 32.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 949/1000、合法手で非ゼロ 949/1000。
- manifest payload digest: `8b613d579e7567fb1b91f40036345ea0376784abc547a2aff44c2d806622ee8a`
- verified report payload digest: `c4b24f4c5a056a4f6bd9bece280441b75c026ac76bdc1fe95625a621bcdf4d39`
- report.json SHA-256: `eccdc8761f094e6d2c2cbf949c1904a25e7a85a47cd3a46d05ca255ec13d8852`

#### 06. `potential_mobility` 16–35、係数 +10

- 結果: 45勝1分54敗、得点率 45.5%、ペア単位95%区間 36.0%〜55.0%、失敗 0局。
- 標準/XOT: 46.0% / 45.0%。候補黒/白: 45.0% / 46.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 976/1000、合法手で非ゼロ 976/1000。
- manifest payload digest: `63b07c2bbb66d1f1f5d99fe9a9866f13a6e3e00b37a28b38c190072fc9764685`
- verified report payload digest: `81a732e4abe9cb29990a1d453d3283b5673ee9d86fb0cd10dea6cba79edee143`
- report.json SHA-256: `9db5b5bb166c677e5af1bb81e14af39a7fb3fe342249defb050636417274f8c1`

#### 07. `corner_access` 1–25、係数 +1

- 結果: 49勝2分49敗、得点率 50.0%、ペア単位95%区間 50.0%〜50.0%、失敗 0局。
- 標準/XOT: 50.0% / 50.0%。候補黒/白: 53.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 7/1050、合法手で非ゼロ 7/1050。
- manifest payload digest: `3522a8082d8deb2f1c15315472034240e22f97ca7cf3beac61a8e064bb8d0034`
- verified report payload digest: `8d802e4ced083a431d6619c53cfcfe52f9d586616659ee45e6a7476c2a5a20ef`
- report.json SHA-256: `8529844466f77b4096406c6f5ab9e86497d8ad484eafb1af92d72dda06c81025`

#### 08. `corner_access` 1–25、係数 +5

- 結果: 49勝2分49敗、得点率 50.0%、ペア単位95%区間 50.0%〜50.0%、失敗 0局。
- 標準/XOT: 50.0% / 50.0%。候補黒/白: 53.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 7/1050、合法手で非ゼロ 7/1050。
- manifest payload digest: `1f609d8ee2b1017c1fa739543bd13a52ba6386fd93003b7eeaca04e850f5c7df`
- verified report payload digest: `3a3f252b0c223333c2acabfb93b7932059ad612f0edf293d33b66fc45b1aca6f`
- report.json SHA-256: `5a5f5f7e40fde99a9eeb3b9ccfaaeba1c9c1d33a40a0099ec3cc785f72d28860`

#### 09. `corner_access` 1–25、係数 +10

- 結果: 50勝2分48敗、得点率 51.0%、ペア単位95%区間 50.0%〜53.0%、失敗 0局。
- 標準/XOT: 50.0% / 52.0%。候補黒/白: 53.0% / 49.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 6/1050、合法手で非ゼロ 6/1050。
- manifest payload digest: `93603f35bcdab2a288f773f7bc9226afadf8d1785c7e089f421c3de777c6e105`
- verified report payload digest: `986cf60d7fa9874c738ce0bccca26d8ceac5efbf62493d1655fef284420c0be5`
- report.json SHA-256: `70f7346d1e87d50ab577c9e5e994f334a8306e8a1b347b84f945abd987751450`

#### 10. `frontier` 16–35、係数 +1

- 結果: 53勝3分44敗、得点率 54.5%、ペア単位95%区間 48.5%〜61.0%、失敗 0局。
- 標準/XOT: 54.0% / 55.0%。候補黒/白: 65.0% / 44.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 898/1000、合法手で非ゼロ 898/1000。
- manifest payload digest: `d135e24b9aeef93fc17e2632e180eddbd8dd36a1a97a1b93eb13bcfe48cd1d58`
- verified report payload digest: `c371b23c414b706303faa071b08603ada86f68b934134f6b3a0d15a6132884ec`
- report.json SHA-256: `f7444991b6a8d27c613cc0e38f00cd22631b5c9dc3085bc17020ac8fc40238d5`

#### 11. `frontier` 16–35、係数 +5

- 結果: 57勝4分39敗、得点率 59.0%、ペア単位95%区間 52.5%〜65.5%、失敗 0局。
- 標準/XOT: 53.0% / 65.0%。候補黒/白: 47.0% / 71.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 917/1000、合法手で非ゼロ 917/1000。
- manifest payload digest: `14b156d1cac75775366c6ee9078d3aa05f17d076ae9981cab20f6fafc03fe25c`
- verified report payload digest: `3f0c05dea54a47e6255b41742e646a33e383d149ea9527cb03660663c01893ec`
- report.json SHA-256: `86a1b3c76317904ff457521d585d6cefb7465100558e12f0ab4556866beedda8`

#### 12. `frontier` 16–35、係数 +10

- 結果: 64勝5分31敗、得点率 66.5%、ペア単位95%区間 58.0%〜75.0%、失敗 0局。
- 標準/XOT: 65.0% / 68.0%。候補黒/白: 67.0% / 66.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 962/1000、合法手で非ゼロ 962/1000。
- manifest payload digest: `f313d5a93de0705f6a13005e1fd0171b7e2272db29c1198792bdcf6ea7915e29`
- verified report payload digest: `7c05f91f15a43247ec8a41241940a4544a724d063e42b5a21fd8cecbda0dc80e`
- report.json SHA-256: `bb818c01a2e1d76e0f92931dbfa8a75cc014170a68ae7dc33ca4b7b78c412a31`

#### 13. `odd_region_access` 41–50、係数 +1

- 結果: 48勝2分50敗、得点率 49.0%、ペア単位95%区間 47.0%〜50.0%、失敗 0局。
- 標準/XOT: 50.0% / 48.0%。候補黒/白: 51.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 294/500、合法手で非ゼロ 294/500。
- manifest payload digest: `28ab0a470ede9dfcf0c37f2c3de17cb5b4f6a18857ea1b8a5c4bc5688f62c6d0`
- verified report payload digest: `8ebed10f5f715077acfde633d76279b114a3e1904715f555920fff1c49067051`
- report.json SHA-256: `3a970a21ef867299d5348bc4f9e5bf811709b0bb41560f32b084eee75fae8a91`

#### 14. `odd_region_access` 41–50、係数 +5

- 結果: 47勝4分49敗、得点率 49.0%、ペア単位95%区間 43.5%〜54.5%、失敗 0局。
- 標準/XOT: 50.0% / 48.0%。候補黒/白: 44.0% / 54.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 308/501、合法手で非ゼロ 308/501。
- manifest payload digest: `79e1e8f69f46283417758bb1a330f4b6acfd98545f814daacca15db334300e68`
- verified report payload digest: `e0b2dcf13d67d07bc7711a438966457b85bd0ee85f49346f37c2e4d4a3141b4e`
- report.json SHA-256: `f37d6ec661dc7abb101828e810b962dedabac1a3ae06a59c8d87bad9c74f1483`

#### 15. `odd_region_access` 41–50、係数 +10

- 結果: 48勝4分48敗、得点率 50.0%、ペア単位95%区間 43.5%〜56.5%、失敗 0局。
- 標準/XOT: 48.0% / 52.0%。候補黒/白: 42.0% / 58.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 310/502、合法手で非ゼロ 310/502。
- manifest payload digest: `a824036bc10e238e279c180cd052ffcb5974bfe741046b65f94df243c359a021`
- verified report payload digest: `26abba8840fde5a6a55d7272e9aec84105440bb2193b97d906d2fe6c90669343`
- report.json SHA-256: `479e4a6167f0918b3c4d5e6b99939ca1c53e0d2f49676bc0b3edb900004b2f8b`

#### 16. `even_region_access` 41–50、係数 +1

- 結果: 50勝2分48敗、得点率 51.0%、ペア単位95%区間 50.0%〜53.0%、失敗 0局。
- 標準/XOT: 52.0% / 50.0%。候補黒/白: 53.0% / 49.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 198/500、合法手で非ゼロ 198/500。
- manifest payload digest: `2d911464b936a6483a953c4f29f9f2967d141795b778a1c091611057e28d2c2a`
- verified report payload digest: `076566a4be277654b180a3885a9bc31022766d841535e668fcafa928bb6df02c`
- report.json SHA-256: `5b8066b500aa07204e46fb5568d1818ceefd77f48257266f30a47844f342f9b0`

#### 17. `even_region_access` 41–50、係数 +5

- 結果: 53勝0分47敗、得点率 53.0%、ペア単位95%区間 50.0%〜57.0%、失敗 0局。
- 標準/XOT: 54.0% / 52.0%。候補黒/白: 58.0% / 48.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 199/500、合法手で非ゼロ 199/500。
- manifest payload digest: `b46ff9e8c1003d1383ea0c52e24eb67579886dcb1afcf626028d95a3ecad00d8`
- verified report payload digest: `8bc0e84557ce42906a889b59091d8a35bee4d56c3b25e0bc4549f4413cb28d15`
- report.json SHA-256: `ddf45a7ff2848e64b6daf3fcca01128515503633fcf9a326c1e97969ca0306da`

#### 18. `even_region_access` 41–50、係数 +10

- 結果: 53勝1分46敗、得点率 53.5%、ペア単位95%区間 48.0%〜59.0%、失敗 0局。
- 標準/XOT: 56.0% / 51.0%。候補黒/白: 58.0% / 49.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 197/501、合法手で非ゼロ 197/501。
- manifest payload digest: `6d3a3642f8a5fb17c21420ff69c01f6544b531d521421000ec2e1f5953b0d9c9`
- verified report payload digest: `c4faf6f4e1c151e0bac15601d8fb715dfc0a0a309d951f3820fe8f40c7973164`
- report.json SHA-256: `b4fd29b4b9830b49bceabce5d8b0995113b4aef6940c1c3aa817a990bc8576d0`

#### 19. `potential_mobility` 1–15、係数 +1

- 結果: 49勝4分47敗、得点率 51.0%、ペア単位95%区間 42.5%〜60.0%、失敗 0局。
- 標準/XOT: 47.0% / 55.0%。候補黒/白: 55.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 470/550、合法手で非ゼロ 470/550。
- manifest payload digest: `24f29ee45ec2baf96f933760441b3e7f8d10efb264db07faf4099e47d3042677`
- verified report payload digest: `f509244657c12e330c8b44732eb3de097fcb8c66472e04c42ef3d35d41edc67a`
- report.json SHA-256: `f99e18a523488ac8a8611204752292d37bec306b8009f59d63199401a095939d`

#### 20. `potential_mobility` 1–15、係数 +5

- 結果: 43勝4分53敗、得点率 45.0%、ペア単位95%区間 36.5%〜53.5%、失敗 0局。
- 標準/XOT: 43.0% / 47.0%。候補黒/白: 53.0% / 37.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 470/550、合法手で非ゼロ 470/550。
- manifest payload digest: `f701b9328671a8b47dba709e656a89191f3949cedf2f5abafdec053f6dfe18f7`
- verified report payload digest: `1173f6c73d94cbf6842252a68e975e12c201fdb57a856b831458910d4159b26b`
- report.json SHA-256: `2503eccb81e2affe44956f3b5568267a474115398200a6e68b769fc3011913a2`

#### 21. `potential_mobility` 1–15、係数 +10

- 結果: 38勝3分59敗、得点率 39.5%、ペア単位95%区間 31.5%〜47.5%、失敗 0局。
- 標準/XOT: 26.0% / 53.0%。候補黒/白: 29.0% / 50.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 483/550、合法手で非ゼロ 483/550。
- manifest payload digest: `0521b4ec374cff46eb439c3a4ec824c6e1f31ec4fec979ba05bc3e7904519273`
- verified report payload digest: `91fc8158853036a6deb899478313d55f94ccf8083d3f654ff38fb503b3a1d880`
- report.json SHA-256: `4e91d63b6ba709722504b6a6130500172baa6d585cc2965a63820ccc0d11ca7a`

#### 22. `reserve_preserved` 41–50、係数 +1

- 結果: 52勝2分46敗、得点率 53.0%、ペア単位95%区間 50.0%〜57.0%、失敗 0局。
- 標準/XOT: 54.0% / 52.0%。候補黒/白: 59.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 406/500、合法手で非ゼロ 2990/3441。
- manifest payload digest: `ca5ba7b38675864d3c2c6391225eac7b9892acff02854421f74a595f34e72a20`
- verified report payload digest: `ae00327f776b1dabbfc1fd962bdd1be61b1d9b1363af2d37c065131413de6de2`
- report.json SHA-256: `bef02e9929beb24c1f960f4102d9dea90778648118b66e0248fe8b4b083b572d`

#### 23. `reserve_preserved` 41–50、係数 +5

- 結果: 51勝2分47敗、得点率 52.0%、ペア単位95%区間 46.5%〜57.5%、失敗 0局。
- 標準/XOT: 53.0% / 51.0%。候補黒/白: 57.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 417/500、合法手で非ゼロ 3028/3464。
- manifest payload digest: `28e2dd4989a04432703936a9fd799d832b5c9750166408f501c89ba77a276c9c`
- verified report payload digest: `fa77b905d541839f5220104b5b9f770016703ca1273310221423161de2568137`
- report.json SHA-256: `3f01c8e58dfa5b007f8a4b348b94894231519e14a220d013e865afa0db520616`

#### 24. `reserve_preserved` 41–50、係数 +10

- 結果: 50勝4分46敗、得点率 52.0%、ペア単位95%区間 45.5%〜58.0%、失敗 0局。
- 標準/XOT: 51.0% / 53.0%。候補黒/白: 58.0% / 46.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 424/500、合法手で非ゼロ 3074/3493。
- manifest payload digest: `780a1a677aa54b5bd435080509cb855fb7bf2fb3da74ca2e91093bf10b643b31`
- verified report payload digest: `17405d528bf9e062a105225daea49347e3031464a228b6873f279e32bf445a09`
- report.json SHA-256: `44487bdafb787364231ee5ad49fa677b2f273d397d25c7a50a525c93304e93d5`

#### 25. `xc_delayed_corner` 1–30、係数 +1

- 結果: 49勝2分49敗、得点率 50.0%、ペア単位95%区間 50.0%〜50.0%、失敗 0局。
- 標準/XOT: 50.0% / 50.0%。候補黒/白: 53.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 65/1300、合法手で非ゼロ 1654/11779。
- manifest payload digest: `80289cf3c800c46c6417c8184f6d7235b6158e68a5cb9751d4a7534a0fbefa22`
- verified report payload digest: `ff974d4772ce9fca9ebff6fd1ee7ecbd6f4559925843762401786849062644f8`
- report.json SHA-256: `c1e69eafec80bd566f31df1cee5d5c2d2b67873a569306dbdd93bf5603f1a5f0`

#### 26. `xc_delayed_corner` 1–30、係数 +5

- 結果: 49勝2分49敗、得点率 50.0%、ペア単位95%区間 46.0%〜54.0%、失敗 0局。
- 標準/XOT: 48.0% / 52.0%。候補黒/白: 55.0% / 45.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 59/1300、合法手で非ゼロ 1658/11754。
- manifest payload digest: `b0dfb1f0211bfe0e983157336b1842cbc61aeb1eb56ea36617953440ac91025b`
- verified report payload digest: `52095dba78a69ae4c79dd5a07166415174689965ea432671d3f8cde1be6be58e`
- report.json SHA-256: `5d8ff5fb37164a148600565f3bc4ff5b75ee637a43bf49a30b7798aff2986812`

#### 27. `xc_delayed_corner` 1–30、係数 +10

- 結果: 50勝2分48敗、得点率 51.0%、ペア単位95%区間 47.0%〜55.0%、失敗 0局。
- 標準/XOT: 52.0% / 50.0%。候補黒/白: 57.0% / 45.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 54/1300、合法手で非ゼロ 1660/11755。
- manifest payload digest: `ddee4b009edacd65a074ac982c70722e1fb9f482e2135d3002bb27910226252e`
- verified report payload digest: `a8bd9737e9adb753294d9df1ef1b9a2b8f6d5b9c4861f5018923794815510f4b`
- report.json SHA-256: `c4bfe83e5ca87f1f3b51ff2b16101452ca78f4d8f8882b2a2c5b08ca4f29ac9c`

#### 28. `wing` 16–50、係数 -10

- 結果: 46勝2分52敗、得点率 47.0%、ペア単位95%区間 39.0%〜55.0%、失敗 0局。
- 標準/XOT: 47.0% / 47.0%。候補黒/白: 55.0% / 39.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 705/1751、合法手で非ゼロ 705/1751。
- manifest payload digest: `04ee02b101b7a97da9e01e616162efd14be3a84357a980fb08a1b75eb2c2fe12`
- verified report payload digest: `23acc38a319482740811f452234d67905b773f9a688d1bf3190c7e1a6069b056`
- report.json SHA-256: `1c3c9037a5131f76453e8c03e7a4f719d309d3b91b3b2366c2e69fc01c0aebaa`

#### 29. `wing` 16–50、係数 -5

- 結果: 49勝2分49敗、得点率 50.0%、ペア単位95%区間 42.5%〜57.0%、失敗 0局。
- 標準/XOT: 59.0% / 41.0%。候補黒/白: 51.0% / 49.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 744/1753、合法手で非ゼロ 744/1753。
- manifest payload digest: `1488a5e3ddfeae763d0ba3515e68c6798656addf3a0830aaf4d8962f1f5ffa8d`
- verified report payload digest: `554ddc80e6aa20042d861ea90d940b8cf6dd5c0e840a7c7d5da91365a5a4fee5`
- report.json SHA-256: `2660ae729538b87cda0471014f673db30c9b535c8332fc1df9ddf93732fb8246`

#### 30. `wing` 16–50、係数 -1

- 結果: 48勝2分50敗、得点率 49.0%、ペア単位95%区間 45.0%〜53.0%、失敗 0局。
- 標準/XOT: 48.0% / 50.0%。候補黒/白: 51.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 710/1750、合法手で非ゼロ 710/1750。
- manifest payload digest: `33cbb98b586a0fd17a22b092f3496b61af44db4569a1c1647b1a71f748823d7a`
- verified report payload digest: `7d7ff32ee0eb8a649d5dbac93eeec73d45ca099e6656719dfe53d715a62d922a`
- report.json SHA-256: `354c5773ff4b00e364ed35c816894141300671fe9bdb95ff5497af1544bc9862`

#### 31. `wing` 16–50、係数 +1

- 結果: 47勝2分51敗、得点率 48.0%、ペア単位95%区間 45.0%〜50.0%、失敗 0局。
- 標準/XOT: 50.0% / 46.0%。候補黒/白: 49.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 696/1748、合法手で非ゼロ 696/1748。
- manifest payload digest: `4dbb410cd2a157dd5d33448ceffd8974176024822f26e5581453eda8fea45e84`
- verified report payload digest: `1192e874b99df8e1b308b782e46518ad8223f895c6ed39f53da15ae970205603`
- report.json SHA-256: `2948f33dd9d8ce1f5e807baf362e96ec706f1882c3a07aa12017df188e8c3c09`

#### 32. `wing` 16–50、係数 +5

- 結果: 51勝0分49敗、得点率 51.0%、ペア単位95%区間 44.0%〜58.0%、失敗 0局。
- 標準/XOT: 54.0% / 48.0%。候補黒/白: 56.0% / 46.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 694/1747、合法手で非ゼロ 694/1747。
- manifest payload digest: `de5ced91b1c1e95e0a98d1a4df6a9924971f3a489377e8de9388d6778a8d32a5`
- verified report payload digest: `5dd88ae19f31349589e32aa8e29e78564db6239757ad5d5513465b60a29ba70d`
- report.json SHA-256: `85a9be2aaec77c948d8e3295f2e5ae23acd51ab5e2260a289787ff4dc71c5820`

#### 33. `wing` 16–50、係数 +10

- 結果: 49勝1分50敗、得点率 49.5%、ペア単位95%区間 42.5%〜56.5%、失敗 0局。
- 標準/XOT: 53.0% / 46.0%。候補黒/白: 55.0% / 44.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 704/1747、合法手で非ゼロ 704/1747。
- manifest payload digest: `89ead27796c9514520de839b400892feb697846753562a84cf1802c48826b646`
- verified report payload digest: `4a7b817bd485fbc4ac06f3d77e063d70a9c9f551aa0768c432ca7b5835bda6ba`
- report.json SHA-256: `4189b7d6acfac57d31268a9d04a5c21ebe75c0ba35fa6cbd94224b014c7d3fec`

#### 34. `mountain` 16–50、係数 -10

- 結果: 46勝1分53敗、得点率 46.5%、ペア単位95%区間 41.0%〜51.5%、失敗 0局。
- 標準/XOT: 45.0% / 48.0%。候補黒/白: 54.0% / 39.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 388/1748、合法手で非ゼロ 388/1748。
- manifest payload digest: `85bf45544546fbe3ce381e7b50d43289d51f5b1e91d58f2d3faaef254d0360ec`
- verified report payload digest: `d689ac76a924b14c0a52bff7a7115beb2be6430066a9860ef676ad151f7eebfe`
- report.json SHA-256: `f1b2a93bb2c0586e7e299d79b216a9ec476110ee4e69e2a67d8516bdc7d1e863`

#### 35. `mountain` 16–50、係数 -5

- 結果: 49勝0分51敗、得点率 49.0%、ペア単位95%区間 45.0%〜53.0%、失敗 0局。
- 標準/XOT: 48.0% / 50.0%。候補黒/白: 56.0% / 42.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 387/1749、合法手で非ゼロ 387/1749。
- manifest payload digest: `f04e6d6bd0f76f195871c2481394ef3d1364663f54d698d3f2aefb0274658d1d`
- verified report payload digest: `cb7c72e7e1970afa48c843e2c9c517fde96059416c2ab48aa83120cf9a09f0ae`
- report.json SHA-256: `6bab8475ee151eb072ee4838191f5212a0c9da04695afcdb4a188b9293b41c3e`

#### 36. `mountain` 16–50、係数 -1

- 結果: 49勝2分49敗、得点率 50.0%、ペア単位95%区間 50.0%〜50.0%、失敗 0局。
- 標準/XOT: 50.0% / 50.0%。候補黒/白: 53.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 396/1750、合法手で非ゼロ 396/1750。
- manifest payload digest: `d7053283d83c0c968e65bcaf159fc1f3785af2d84deef578779aaaa4a0ed53a0`
- verified report payload digest: `cc86872fdbde249cda999490939f1b293e4055f4cf748d15ca16e6dd53fec8ea`
- report.json SHA-256: `fb638be5ba582f969cb3dd1ae037faecc6f7f46ea2d20b8c54b4f2d91d6fc11b`

#### 37. `mountain` 16–50、係数 +1

- 結果: 50勝2分48敗、得点率 51.0%、ペア単位95%区間 50.0%〜53.0%、失敗 0局。
- 標準/XOT: 50.0% / 52.0%。候補黒/白: 55.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 390/1750、合法手で非ゼロ 390/1750。
- manifest payload digest: `7d2801716f60cf808905552387f90b7bb0d10b77621dfe20f27d54fbe3701eed`
- verified report payload digest: `91df822bf59804d6fd705bef8834ebc7cd979e60ce24afe961dff2f93f66be51`
- report.json SHA-256: `2ac059b193a29435053eed1d9efb483034adef311ccc3ca97785aef4a9f3e5ca`

#### 38. `mountain` 16–50、係数 +5

- 結果: 51勝2分47敗、得点率 52.0%、ペア単位95%区間 47.0%〜57.0%、失敗 0局。
- 標準/XOT: 50.0% / 54.0%。候補黒/白: 63.0% / 41.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 400/1750、合法手で非ゼロ 400/1750。
- manifest payload digest: `8af3cdd47e75b6312fc94ad3539c5f10e86296facd9adfea31d3f0474cd6b323`
- verified report payload digest: `af80a2e8ac7649548142899a29de1398f9d62410ac02630287362fbf95a04e45`
- report.json SHA-256: `86ab1c5ed7b4ac63d51fe2bddcb386e5aa7640212713d9bf86e7c4cfb54b0196`

#### 39. `mountain` 16–50、係数 +10

- 結果: 51勝2分47敗、得点率 52.0%、ペア単位95%区間 45.0%〜59.0%、失敗 0局。
- 標準/XOT: 56.0% / 48.0%。候補黒/白: 61.0% / 43.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 431/1750、合法手で非ゼロ 431/1750。
- manifest payload digest: `44159694a073520aaef0b87f6c896c89c3050bdcf9d77c1c39dc2f5ae7a41389`
- verified report payload digest: `d30679d1a115a2f21a4b20eca3f80c72de642018e60d7d25a214df8aad396e6d`
- report.json SHA-256: `f8f8e0d55b0c305b545f07be229db394d2837790f6db308125d3e833acc09acc`

#### 40. `block` 16–50、係数 -10

- 結果: 51勝3分46敗、得点率 52.5%、ペア単位95%区間 46.0%〜59.5%、失敗 0局。
- 標準/XOT: 61.0% / 44.0%。候補黒/白: 59.0% / 46.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 298/1751、合法手で非ゼロ 298/1751。
- manifest payload digest: `b6cd7eb60a7c644e09ba767278b45d5037d7cd0c602da3ec6c75270be44895ee`
- verified report payload digest: `4b43e80ce7f44b76539996fab68eb19de25bb8fbfb04bb01c8db407311ce35f4`
- report.json SHA-256: `daaaf1a52a122f09208c01cb2ed1fe17a2018460bd029848183db105232d1380`

#### 41. `block` 16–50、係数 -5

- 結果: 50勝1分49敗、得点率 50.5%、ペア単位95%区間 43.5%〜57.5%、失敗 0局。
- 標準/XOT: 54.0% / 47.0%。候補黒/白: 59.0% / 42.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 304/1749、合法手で非ゼロ 304/1749。
- manifest payload digest: `2e54fbcda88da337391eabd5621587033e4fa87a68357c217e9a83581ffb55ff`
- verified report payload digest: `a24ac8fda967829850b53086b52e72c282839e5c1a63a08fa271cf7244816310`
- report.json SHA-256: `3f649955f19d8836ff1ffda1f66a84e1891c4115ff2d8daf8a8afce746bf2bdb`

#### 42. `block` 16–50、係数 -1

- 結果: 51勝2分47敗、得点率 52.0%、ペア単位95%区間 50.0%〜55.0%、失敗 0局。
- 標準/XOT: 54.0% / 50.0%。候補黒/白: 53.0% / 51.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 278/1750、合法手で非ゼロ 278/1750。
- manifest payload digest: `e75a892a9ed0220f615916071794b06441dcbb061ed9427aa3409f4496e8aae8`
- verified report payload digest: `040799c1ab5b8ef5705466c0cb39ab5bf7779f12e961001cb4a5d66ce536b9b7`
- report.json SHA-256: `7da3561300177fe9040d0ff0ca61a93f198b8e707383c11757e21a5007ffcf27`

#### 43. `block` 16–50、係数 +1

- 結果: 47勝2分51敗、得点率 48.0%、ペア単位95%区間 45.0%〜50.0%、失敗 0局。
- 標準/XOT: 50.0% / 46.0%。候補黒/白: 51.0% / 45.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 286/1749、合法手で非ゼロ 286/1749。
- manifest payload digest: `0679a109798cc9c7a2aa597dcfa28338c69a56755b0a6146ba1524cb099b2392`
- verified report payload digest: `89ba3e188297739df5b66f85e88a8b687c66e27a8a73916000faed1733b50250`
- report.json SHA-256: `a302750d3f831d2927b6df8bda0611e22185c485bc4834341b533c37787daee6`

#### 44. `block` 16–50、係数 +5

- 結果: 43勝2分55敗、得点率 44.0%、ペア単位95%区間 38.0%〜50.0%、失敗 0局。
- 標準/XOT: 48.0% / 40.0%。候補黒/白: 47.0% / 41.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 282/1749、合法手で非ゼロ 282/1749。
- manifest payload digest: `0c6c9d3c13b98606b8949da4c9a6405cb28a3a2bd214d16cd64f608bf46903eb`
- verified report payload digest: `e92c93911bb974b7612add83b5ab04d9360aa5e309b8782825578f7336eb0e42`
- report.json SHA-256: `1c4465169fc0c1e2a615e21c0dc8791d0020aa9cfc0bdd1cf311b9cef5b1d11f`

#### 45. `block` 16–50、係数 +10

- 結果: 45勝4分51敗、得点率 47.0%、ペア単位95%区間 41.0%〜53.5%、失敗 0局。
- 標準/XOT: 46.0% / 48.0%。候補黒/白: 46.0% / 48.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 266/1751、合法手で非ゼロ 266/1751。
- manifest payload digest: `0e68a43834d6ae85d61abd824a7b1296cc31578ae53e6a135d53835a7df28654`
- verified report payload digest: `2f513ead75d7f937bff78527c308bcf587d3b13d2a63b4e83d1948855c53b194`
- report.json SHA-256: `70f065b9835c364c7586448d9d711b16412ba4325912b27a7869d15fa7a7e652`

#### 46. `bomb` 16–50、係数 -10

- 結果: 50勝2分48敗、得点率 51.0%、ペア単位95%区間 50.0%〜53.0%、失敗 0局。
- 標準/XOT: 50.0% / 52.0%。候補黒/白: 55.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 3/1750、合法手で非ゼロ 3/1750。
- manifest payload digest: `8091c1cd91bb5089af849d07646d5c59680ba23a69211e3fb98edab6acae9ef9`
- verified report payload digest: `46d62f4507ae30624ae49fff6d2182c2d0451d4e9b420755b542d7c913d6abbe`
- report.json SHA-256: `e17b851536af8dae0ae11ab98db8471feca0b9f067c77d5a5e11d87af82143f2`

#### 47. `bomb` 16–50、係数 -5

- 結果: 49勝2分49敗、得点率 50.0%、ペア単位95%区間 50.0%〜50.0%、失敗 0局。
- 標準/XOT: 50.0% / 50.0%。候補黒/白: 53.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 0/1750、合法手で非ゼロ 0/1750。
- manifest payload digest: `72ce2edac562fb8623bb370de735efdcfa9017147ec22de466c6176fcf96da80`
- verified report payload digest: `a184304fda5045d5fa254cbc03343d3e541471219924c996efc11ce39bda86ad`
- report.json SHA-256: `1406632c15b7572465d04a3fabca113e3adb89f02cc52f7844d85b6744d405e0`

#### 48. `bomb` 16–50、係数 -1

- 結果: 49勝2分49敗、得点率 50.0%、ペア単位95%区間 50.0%〜50.0%、失敗 0局。
- 標準/XOT: 50.0% / 50.0%。候補黒/白: 53.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 0/1750、合法手で非ゼロ 0/1750。
- manifest payload digest: `07c03e3c5dac7114671b93b2855d700e5b280649ea729e71850b08bd2604c524`
- verified report payload digest: `43091bd021ba34403deb039a0bf390283cfa42fa82a7d078f0aa1f064e321649`
- report.json SHA-256: `ae7f89a8155349b8be05b69ead0eaca538ed7cf1395e4a7e923881f0a1ed3460`

#### 49. `bomb` 16–50、係数 +1

- 結果: 49勝2分49敗、得点率 50.0%、ペア単位95%区間 50.0%〜50.0%、失敗 0局。
- 標準/XOT: 50.0% / 50.0%。候補黒/白: 53.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 0/1750、合法手で非ゼロ 0/1750。
- manifest payload digest: `f5e15fca951f66f28b6e7179c2ef5d60c663107253a662c3c3e084685554a617`
- verified report payload digest: `30e3dd309f12615719618120e567134dd4aa6021cc6038a3490407441007565d`
- report.json SHA-256: `ff072583dcfd0b74a2d2d4ddb385e74ccdd2b11eaa7db5aba4c32ebacf2c8f58`

#### 50. `bomb` 16–50、係数 +5

- 結果: 48勝2分50敗、得点率 49.0%、ペア単位95%区間 47.0%〜50.0%、失敗 0局。
- 標準/XOT: 50.0% / 48.0%。候補黒/白: 51.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 0/1750、合法手で非ゼロ 0/1750。
- manifest payload digest: `ecff0ca49e3ed3b71b4850d63f7c90b1badc33d1b1077dab96971411f19fbeb0`
- verified report payload digest: `2332705b6628fe16202534bae3d07b9a44066944c0f258565b30ed18a084871e`
- report.json SHA-256: `b7df914931ca97677b59ac4a641835af0915a31415d0a4f66e9d78012678f9c4`

#### 51. `bomb` 16–50、係数 +10

- 結果: 48勝2分50敗、得点率 49.0%、ペア単位95%区間 47.0%〜50.0%、失敗 0局。
- 標準/XOT: 50.0% / 48.0%。候補黒/白: 51.0% / 47.0%。
- 候補側の対象特徴: 選択着手で非ゼロ 0/1750、合法手で非ゼロ 0/1750。
- manifest payload digest: `c017909c1545fa82b519db4efa6e4c2e504f8f05cfed86227a320f331ed4cdbc`
- verified report payload digest: `98ee2a384bb9d145c369b77ac5be352cf0aac36c32c94a29866b0408c9da20ae`
- report.json SHA-256: `49a5bb11b41839e69fc53311c921aa3a278b858eaf7a9d01655d26d5e6333ea2`
