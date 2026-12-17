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

### 0073 Strategic 旧6特徴の区間別アブレーション（2026-12）

0073 では現在の既定プロファイルを相手に、6つの旧特徴を4つの15着手帯ごとに1特徴ずつゼロ化した24カードを測定した。対象区間の3 phase 以外は変更せず、`frontier=+10` の phases 4–7 を含む全係数を保持した。各カードは標準初期盤25先後ペアと XOT 25先後ペア、計100局。24カード共通の tuning opening allocation を使い、得点率・区間は先後ペアを単位とした10,000回の層別 bootstrap（seed 6904）で算出した。

比較 baseline は `models/strategic/default-v2.json`（SHA-256 `d4a93258412385eff8ccff4677281dec7652eef53dd32fdb5da4d3ad690b4055`）。CLI は実装 commit `6e94a2fc504affb096b846c80316f0de7a49b67d` から release build し、SHA-256 は `08ef7785b4d867db241382d26bc535663259573eee4bcf3ef67f2a016e0014e1`。固定検索設定は深さ4、12空きから完全読み、各手1,000,000ノード、watchdog 60秒。24カードすべて100局を完了し、失敗0、offline verify に合格した。標準とXOTの合計得点率はそれぞれ同数50局である。

#### Screen 結果

W–D–L は候補視点。B/W は候補が黒/白を担当した50局ずつの W–D–L と得点率。標準/XOT も各50局の W–D–L と得点率を示す。区間はペア単位95%区間。

| 特徴・着手帯 | 候補 W–D–L | 得点率（95%区間） | 標準 W–D–L / 得点率 | XOT W–D–L / 得点率 | 候補B W–D–L / 得点率 | 候補W W–D–L / 得点率 | 失敗 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `corner_control` 1-15 | 40–2–58 | 41.0% (34.5%–47.0%) | 15–1–34 / 31.0% | 25–1–24 / 51.0% | 27–1–22 / 55.0% | 13–1–36 / 27.0% | 0 |
| `corner_control` 16-30 | 37–1–62 | 37.5% (27.5%–48.0%) | 19–0–31 / 38.0% | 18–1–31 / 37.0% | 21–0–29 / 42.0% | 16–1–33 / 33.0% | 0 |
| `corner_control` 31-45 | 39–4–57 | 41.0% (34.0%–48.5%) | 20–3–27 / 43.0% | 19–1–30 / 39.0% | 24–2–24 / 50.0% | 15–2–33 / 32.0% | 0 |
| `corner_control` 46-60 | 48–0–52 | 48.0% (41.0%–55.0%) | 26–0–24 / 52.0% | 22–0–28 / 44.0% | 29–0–21 / 58.0% | 19–0–31 / 38.0% | 0 |
| `stability` 1-15 | 49–2–49 | 50.0% (50.0%–50.0%) | 25–0–25 / 50.0% | 24–2–24 / 50.0% | 35–1–14 / 71.0% | 14–1–35 / 29.0% | 0 |
| `stability` 16-30 | 49–2–49 | 50.0% (50.0%–50.0%) | 25–0–25 / 50.0% | 24–2–24 / 50.0% | 35–1–14 / 71.0% | 14–1–35 / 29.0% | 0 |
| `stability` 31-45 | 53–3–44 | 54.5% (51.0%–58.5%) | 26–0–24 / 52.0% | 27–3–20 / 57.0% | 36–2–12 / 74.0% | 17–1–32 / 35.0% | 0 |
| `stability` 46-60 | 47–4–49 | 49.0% (45.5%–52.5%) | 25–0–25 / 50.0% | 22–4–24 / 48.0% | 34–1–15 / 69.0% | 13–3–34 / 29.0% | 0 |
| `mobility` 1-15 | 49–0–51 | 49.0% (38.0%–59.0%) | 27–0–23 / 54.0% | 22–0–28 / 44.0% | 21–0–29 / 42.0% | 28–0–22 / 56.0% | 0 |
| `mobility` 16-30 | 40–3–57 | 41.5% (32.5%–51.0%) | 21–2–27 / 44.0% | 19–1–30 / 39.0% | 21–1–28 / 43.0% | 19–2–29 / 40.0% | 0 |
| `mobility` 31-45 | 28–5–67 | 30.5% (23.0%–38.0%) | 13–5–32 / 31.0% | 15–0–35 / 30.0% | 21–4–25 / 46.0% | 7–1–42 / 15.0% | 0 |
| `mobility` 46-60 | 41–4–55 | 43.0% (37.5%–48.5%) | 21–2–27 / 44.0% | 20–2–28 / 42.0% | 28–3–19 / 59.0% | 13–1–36 / 27.0% | 0 |
| `edge_control` 1-15 | 52–2–46 | 53.0% (45.0%–60.0%) | 28–0–22 / 56.0% | 24–2–24 / 50.0% | 30–1–19 / 61.0% | 22–1–27 / 45.0% | 0 |
| `edge_control` 16-30 | 38–3–59 | 39.5% (31.0%–48.0%) | 19–3–28 / 41.0% | 19–0–31 / 38.0% | 26–1–23 / 53.0% | 12–2–36 / 26.0% | 0 |
| `edge_control` 31-45 | 45–2–53 | 46.0% (38.5%–53.5%) | 21–2–27 / 44.0% | 24–0–26 / 48.0% | 28–2–20 / 58.0% | 17–0–33 / 34.0% | 0 |
| `edge_control` 46-60 | 51–0–49 | 51.0% (45.0%–57.0%) | 27–0–23 / 54.0% | 24–0–26 / 48.0% | 36–0–14 / 72.0% | 15–0–35 / 30.0% | 0 |
| `parity` 1-15 | 49–2–49 | 50.0% (50.0%–50.0%) | 25–0–25 / 50.0% | 24–2–24 / 50.0% | 35–1–14 / 71.0% | 14–1–35 / 29.0% | 0 |
| `parity` 16-30 | 42–2–56 | 43.0% (38.0%–47.0%) | 21–0–29 / 42.0% | 21–2–27 / 44.0% | 30–1–19 / 61.0% | 12–1–37 / 25.0% | 0 |
| `parity` 31-45 | 49–3–48 | 50.5% (47.5%–53.5%) | 26–0–24 / 52.0% | 23–3–24 / 49.0% | 35–1–14 / 71.0% | 14–2–34 / 30.0% | 0 |
| `parity` 46-60 | 49–2–49 | 50.0% (50.0%–50.0%) | 25–0–25 / 50.0% | 24–2–24 / 50.0% | 35–1–14 / 71.0% | 14–1–35 / 29.0% | 0 |
| `piece_count` 1-15 | 49–2–49 | 50.0% (50.0%–50.0%) | 25–0–25 / 50.0% | 24–2–24 / 50.0% | 35–1–14 / 71.0% | 14–1–35 / 29.0% | 0 |
| `piece_count` 16-30 | 49–2–49 | 50.0% (50.0%–50.0%) | 25–0–25 / 50.0% | 24–2–24 / 50.0% | 35–1–14 / 71.0% | 14–1–35 / 29.0% | 0 |
| `piece_count` 31-45 | 49–2–49 | 50.0% (50.0%–50.0%) | 25–0–25 / 50.0% | 24–2–24 / 50.0% | 35–1–14 / 71.0% | 14–1–35 / 29.0% | 0 |
| `piece_count` 46-60 | 48–1–51 | 48.5% (46.0%–50.0%) | 25–0–25 / 50.0% | 23–1–26 / 47.0% | 35–1–14 / 71.0% | 13–0–37 / 26.0% | 0 |

#### 特徴露出、検索完了深さ、再現digest

露出欄は `観測 / 非ゼロ特徴値 / 非ゼロ寄与`。`baseline` と `candidate` はプロファイル別の合計で、それぞれ標準・XOTの両方を集計した。対象着手数も同じくプロファイル別。合法手の観測は候補着手ごとの合法手特徴値。深さ欄の数列は `d1,d2,…,d12` の完了回数で、各プロファイルの標準・XOTを合算した。これらはCLIレポートに現れる数であり、exact search の回数を表さない。

| 特徴・帯 | baseline→候補係数 | 対象着手 baseline/candidate | 選択 baseline obs/nz値/nz寄与 | 選択 candidate obs/nz値/nz寄与 | 合法 baseline obs/nz値/nz寄与 | 合法 candidate obs/nz値/nz寄与 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `corner_control` 1-15 | 100→0 | 550/550 | 550/58/58 | 550/53/0 | 550/58/58 | 550/53/0 |
| `corner_control` 16-30 | 100→0 | 750/750 | 750/554/554 | 750/516/0 | 750/554/554 | 750/516/0 |
| `corner_control` 31-45 | 100→0 | 749/751 | 749/688/688 | 751/667/0 | 749/688/688 | 751/667/0 |
| `corner_control` 46-60 | 100→0 | 749/741 | 749/709/709 | 741/697/0 | 749/709/709 | 741/697/0 |
| `stability` 1-15 | 20→0 | 550/550 | 550/0/0 | 550/0/0 | 550/0/0 | 550/0/0 |
| `stability` 16-30 | 20→0 | 750/750 | 750/3/3 | 750/5/0 | 750/3/3 | 750/5/0 |
| `stability` 31-45 | 20→0 | 750/750 | 750/94/94 | 750/95/0 | 750/94/94 | 750/95/0 |
| `stability` 46-60 | 20→0 | 743/748 | 743/559/559 | 748/566/0 | 743/559/559 | 748/566/0 |
| `mobility` 1-15 | 10→0 | 550/550 | 550/420/420 | 550/437/0 | 550/420/420 | 550/437/0 |
| `mobility` 16-30 | 10→0 | 750/750 | 750/699/699 | 750/707/0 | 750/699/699 | 750/707/0 |
| `mobility` 31-45 | 10→0 | 751/749 | 751/710/710 | 749/710/0 | 751/710/710 | 749/710/0 |
| `mobility` 46-60 | 10→0 | 757/729 | 757/667/667 | 729/625/0 | 757/667/667 | 729/625/0 |
| `edge_control` 1-15 | 5→0 | 550/550 | 550/130/130 | 550/146/0 | 550/130/130 | 550/146/0 |
| `edge_control` 16-30 | 5→0 | 750/750 | 750/658/658 | 750/666/0 | 750/658/658 | 750/666/0 |
| `edge_control` 31-45 | 5→0 | 749/751 | 749/682/682 | 751/703/0 | 749/682/682 | 751/703/0 |
| `edge_control` 46-60 | 5→0 | 745/743 | 745/710/710 | 743/716/0 | 745/710/710 | 743/716/0 |
| `parity` 1-15 | 15→0 | 550/550 | 550/550/550 | 550/550/0 | 550/550/550 | 550/550/0 |
| `parity` 16-30 | 15→0 | 750/750 | 750/750/750 | 750/750/0 | 750/750/750 | 750/750/0 |
| `parity` 31-45 | 15→0 | 749/751 | 749/749/749 | 751/751/0 | 749/749/749 | 751/751/0 |
| `parity` 46-60 | 15→0 | 745/744 | 745/745/745 | 744/744/0 | 745/745/745 | 744/744/0 |
| `piece_count` 1-15 | 1→0 | 550/550 | 550/0/0 | 550/0/0 | 550/0/0 | 550/0/0 |
| `piece_count` 16-30 | 1→0 | 750/750 | 750/0/0 | 750/0/0 | 750/0/0 | 750/0/0 |
| `piece_count` 31-45 | 1→0 | 750/750 | 750/0/0 | 750/0/0 | 750/0/0 | 750/0/0 |
| `piece_count` 46-60 | 1→0 | 750/739 | 750/637/637 | 739/626/0 | 750/637/637 | 739/626/0 |

| 特徴・帯 | baseline 完了深さ d1–d12 | candidate 完了深さ d1–d12 | candidate profile SHA-256 | manifest payload digest | verified report payload digest |
| --- | --- | --- | --- | --- | --- |
| `corner_control` 1-15 | `54,47,50,2250,55,51,52,50,49,51,50,51` | `35,53,50,2250,45,49,48,50,51,49,50,49` | `5abd340f3a23dc99ae75e0b52eb1c1603004d68782072a6d8eaca283424de97d` | `f552c9fd46888fa31b2947be890e0f93e6e7364d97fc28a9072afd7f97da121a` | `db16511767119684992694140bc591c1f6a46633b09b9cce633b4a7dd8908405` |
| `corner_control` 16-30 | `57,45,51,2249,51,46,50,50,50,51,49,53` | `38,53,48,2250,48,54,50,50,50,49,51,47` | `567cd73e044f87d92232e9f0f3922242ee88ce47b0020bf67ad34c89e00fb92e` | `4ea4d63b520002ec94abccefd1080fac626bc78c8a0888c70244cc7d5d0a29ec` | `cf1a80ed6fac06dd0a184a4af64a54bfe544d4324cb10fdd32f415f1b1a10f5c` |
| `corner_control` 31-45 | `55,51,53,2249,58,46,52,50,48,51,51,50` | `35,47,47,2251,42,54,48,50,52,49,49,50` | `bae81445e1ed03d20001698a546685a8b13202b61a577a32222ef8a4d0b1b3ee` | `20409aa7a4d3b8794df711332e4ac8fc853734a3b0d03c4ba52d61fc28abc0c8` | `ee70e0fc4875d71c48321af93a088d444c98530da3e13f90950cf1f103f99688` |
| `corner_control` 46-60 | `45,60,42,2247,50,52,50,50,51,52,50,50` | `46,39,58,2253,50,48,50,50,49,48,50,50` | `7217c6c698bff29d194447b1dd6ceaaff125912d1a2041ee79ac4000a5274fbe` | `c3ba991def9305d3d1793853747cca9a1f9d5ad2d00b5e262771c9666dc40076` | `d49d09a85bf480be1a8d08f3d7c8852378bce906061258bfc089c506b6168ffe` |
| `stability` 1-15 | `44,50,50,2250,50,50,50,50,50,50,50,50` | `44,50,50,2250,50,50,50,50,50,50,50,50` | `22ef12c2459ad7f068431557a137908dbaac489d5bb72326af64dfb12e38afc8` | `1fabd0ede213bc2bc8e3b47708d36e5b6f9de51f6e851908c8f6f3f90697e00c` | `457e58500b2c2e8d0f8ed702b02756fedab65290e19889695837b9d46d7426fc` |
| `stability` 16-30 | `43,50,50,2250,50,50,50,50,50,50,50,50` | `46,50,50,2250,50,50,50,50,50,50,50,50` | `96857b3e94ac3e97d0e38573fa9f558081d4619b40c9c1994bf1aecbbe8c1927` | `a33ff12af7e0cd9d892cc51185403608ec0364f9c75fc7aabc0d18670c184aab` | `5ebb624ce011c4f56ff82d0443d6374a4b4c3ab734458d55795d1e5eb2a98d43` |
| `stability` 31-45 | `47,48,49,2248,50,50,49,49,51,50,50,50` | `46,52,51,2252,50,50,51,51,49,50,50,50` | `eb970b7e911c470cd4960aa6ed979c00afcc8609426c85f70746ff6ad649c322` | `d0ff83dc5b9f03486fcc0cbcb4e4676eb41a47de2d78d5a978600a7ded1ed104` | `2d1e7fcc185c1b1cef1a59dd4fa791d8d65756d0084cd7b44668a8721ec2ad96` |
| `stability` 46-60 | `42,54,49,2252,46,54,47,53,46,54,46,52` | `49,46,51,2248,54,46,53,47,54,46,54,48` | `6868d57d5554a7e2c28d46278f63ecb3fc94b0e82c48d49121cc662deed02704` | `5ce6b93c5a83e6b520bd8e58d38b0d854c050c9489d2b62481deb9c12d2a1ad3` | `b5a502b9933c262386005fc7d6092375ab92758ab0517edce8011d0e26503de8` |
| `mobility` 1-15 | `47,50,47,2254,49,51,47,52,51,51,48,52` | `51,50,53,2246,51,49,53,48,49,49,52,48` | `ef2a9a884543ece9c35dab38d9850476b2fb8adfdb43d0e290b15b0f8b52766d` | `2442cc30f6c22d61c45bec2e3e79153e2f66785721bc132b8a48cc2d6a4d24f4` | `f9dfcc46784970e8fa09182ad4a7148d6b69cd5629fe6527c32ca2b6f2e49927` |
| `mobility` 16-30 | `57,51,58,2251,52,55,50,49,52,48,53,49` | `34,47,42,2249,48,45,50,51,48,52,47,51` | `0746d824bcc9b0809d854811bc484c7c635763da788e4539081d234c96fd1adc` | `1dd54c421e37d61e83a475294355e8c61e12875027631e15f1ff0f9a38aa5522` | `d3e6e404f02c6b59171da9fc0d6560a51781c3e1b544a5a73e7e08f0151300ab` |
| `mobility` 31-45 | `53,46,61,2250,61,47,58,46,57,46,54,48` | `42,54,39,2250,39,53,42,54,43,54,46,52` | `d6f777f09b002b8665a12dcb29211e41bfa138c3e697ad5a6f40dd4a7d1595e7` | `ac7a2f795b1667d57d8b49dffd2c68de4e340a11620195e179df5ec9e8fa7bfb` | `9f34267be077872d1060c7f497d89e43e42376055b3cfc4dc271b71a46aedab7` |
| `mobility` 46-60 | `53,49,51,2253,50,54,48,50,48,51,50,50` | `33,51,49,2247,50,46,52,50,52,49,50,50` | `9bbb38bc4b93a5535363e1917fcb6614799be71f63d25f0ce10409e5745482da` | `a6291e099f7afc7c554189e7df9aef3ba2a06be38f4e24e263d3efcd88d33a64` | `77683950d01e74b37b083e3faea1edf3607110e789b4533e40b6792203146e9a` |
| `edge_control` 1-15 | `42,51,52,2256,48,51,49,52,49,52,50,49` | `45,49,48,2244,52,49,51,48,51,48,50,51` | `1a212cf5beb6024b6693e1a79d59003d9686964371807147fc63b756fe9fecea` | `69899d75f7d1455f97268dcfefc7157f4a9eab4d6b1898df505c938b7bb39a4a` | `ec04f15d9a5d493b71d863bc3a513ada9339d260f5bd2804ac476bb2c2e6e734` |
| `edge_control` 16-30 | `43,57,47,2257,52,52,55,49,52,51,51,50` | `46,43,53,2243,48,48,45,51,48,49,49,50` | `08143ab29aae3bf994c164dee7cf330fa9648cc943f92a3956c685b64e5f20ba` | `464a90dcc9e265f80b943001c6085d386bff96fe03376e3ef72ebf6a3d449a20` | `775621c22cab811eac624a339c8fda030bee6771cbc88d8fa4f34586d309a0eb` |
| `edge_control` 31-45 | `43,47,54,2248,52,46,54,45,55,45,56,47` | `53,53,46,2252,48,54,46,55,45,55,44,53` | `8957b221c96121e82b26f9f84e81315343e5ea4a4289c98556296e4b189018ee` | `19e1e56c56a48230c58f5f871ff3e6936b6c42e1f328d7892f18ebc3b40a2517` | `a70675dd8568c82bc15a749c6ed733b06f4abe34b097b902d575739e93ecdc29` |
| `edge_control` 46-60 | `48,45,52,2244,55,49,51,51,49,52,49,51` | `40,55,48,2256,45,51,49,49,51,48,51,49` | `c3d2bbcd9846945ab9997c9bb36f61936a7815816d53f409e4d02ce2121a6cb2` | `eb27e39ab3d80d7cff03f3bf0b9f8bd8f58e0f2809d47403f4e5aff6ad7268f5` | `274262cfbba40e806607b1ab89ffa37fc936d78a18b5ecdae4f0ce9035f58b63` |
| `parity` 1-15 | `43,51,50,2251,49,51,49,51,49,51,50,50` | `44,49,50,2249,51,49,51,49,51,49,50,50` | `4dcdf5ebf84676659ab849a6edfa567b247aaea5c71706c70ccbd3f00000b2d6` | `e2fac04ccfaf1389b0cefa2721a4486769ad05c85925f67a630bc239ab8dca3c` | `dfc4b8ae75ffd080b1b1e1d9d68d9717f40a63b29009468d441fa79c175acef5` |
| `parity` 16-30 | `48,50,52,2252,51,49,53,48,51,49,51,49` | `40,50,48,2248,49,51,47,52,49,51,49,51` | `291aecfa71c1482f68676ac9e7ba17cfc68e10a81f0c54d6ccabd1b6f7d630e3` | `fcec0d8a08957d7a6418fb5f87ad11d20592446638779641b5458d1afa6df4ef` | `8a33096685cab69885568163dc83e640acb0d62e15a866648970e39dd52704ad` |
| `parity` 31-45 | `46,46,51,2248,54,48,51,48,52,49,51,49` | `42,54,49,2252,46,52,49,52,48,51,49,51` | `22dc4bc0e984aae59b67f805fe87c6a5bd4f2a2c406ae214438066bc74819471` | `0767c8fefe95d6ee8e9ac2019556aebb92d4d945563762ae262c401d942feca4` | `2f0f2351781894e416f19529e3d7e832c894a7c5aed566d20eed4107d84bbca9` |
| `parity` 46-60 | `45,51,49,2251,49,51,49,51,49,51,49,50` | `44,49,51,2249,51,49,51,49,51,49,51,50` | `7d8338956d99d11bce2bde168132d54a16ae533d322943978b00dc1f366b1c18` | `5b19b37166409ed3af6c45627f85d333eec148d86ddf788a7375d243990de819` | `2a962e2b01dc65a3b6f9572d1b64f67854d22548742a82e56a6aafb98dd5903c` |
| `piece_count` 1-15 | `44,50,50,2250,50,50,50,50,50,50,50,50` | `44,50,50,2250,50,50,50,50,50,50,50,50` | `08f3cbb10a77b9b9e9f40582a9af60ed544846f8e9757d333fe2ef6be6c33a3c` | `1d2177a5e1f40ece6c71257fc1b91e164d1afb1f22b17cc84d1768d6ba4ad760` | `9d4525658d2ae7b720ea044042f38b5931f6cf1a545dd7d33c64c6ff25121c9f` |
| `piece_count` 16-30 | `44,50,50,2250,50,50,50,50,50,50,50,50` | `44,50,50,2250,50,50,50,50,50,50,50,50` | `5df1250de41530479979b57c3ec051e5aa27aa07c27a7960194abc1b52173395` | `5f4c5925dafc0e3b6221a24bb0cad8fc586d6489f6f3de776191de58f82380a4` | `ae669f4292aadafbf089bac113d1d8b871aa17bf258cc4f5b80716141041150e` |
| `piece_count` 31-45 | `44,50,50,2250,50,50,50,50,50,50,50,50` | `44,50,50,2250,50,50,50,50,50,50,50,50` | `9d639d0ae74a65de74aaf3552ad70e1ce5f049d760a26d26e6c3bc0c6b2bcde6` | `e82f99e484a2ddfdd534c946b88056f601f5246377fc71ee6741826bd2b8a618` | `e8feba143be35471138c13e8950e89af18af605f2c377925f4511cd23633e3b4` |
| `piece_count` 46-60 | `44,53,50,2250,51,49,52,49,52,50,50,50` | `45,47,50,2250,49,51,48,51,48,50,50,50` | `366024b9691b33a14e4c0e22579536e35e5c9a462b1bed9d79851c0d7cb49be4` | `90fe461cc22aa3f13f26f9968e5f9effd476d22bc379121d2ee1ecbfce100d10` | `550380d2c1c150e56d61b59b6be9c07254e8840912c1f0126e836e3eb149c8bd` |

#### 除去結果から置く仮説

24カード中、除去候補の得点率が50%未満だったのは13件、50%ちょうどは7件、50%超は4件だった。50%未満のカードでは「この条件では除去側が弱く、現係数が役立っている可能性があるため、対象帯で現係数の近傍値を試す」という次の仮説を置く。区間上限が50%未満なら次の係数調整候補として優先し、区間が50%を含むなら弱化は未確定として扱う。24件から選んだ結果なので、区間が50%を外れても多重比較による選択を考慮しない探索的結果であり、係数の有用性を確定しない。

| 特徴・帯 | baseline の選択非ゼロ値 / 750 | screen の解釈と次の仮説 |
| --- | ---: | --- |
| `corner_control` 1-15 | 58/750 | 除去側の区間上限も50%未満。現係数が役立つ可能性を優先仮説とし、現在値付近を調整する候補。 |
| `corner_control` 16-30 | 554/750 | 除去側の区間上限も50%未満。現係数が役立つ可能性を優先仮説とし、現在値付近を調整する候補。 |
| `corner_control` 31-45 | 688/750 | 除去側の区間上限も50%未満。現係数が役立つ可能性を優先仮説とし、現在値付近を調整する候補。 |
| `corner_control` 46-60 | 709/750 | 得点率は50%未満だが区間は50%を含む。現係数が役立つ可能性は方向的な仮説に留め、追加確認後に現在値付近を調整する候補。 |
| `stability` 1-15 | 0/750 | 得点率50%ちょうど。明確な方向は見えず、非ゼロ露出が少ない場合は特に判定保留。 |
| `stability` 16-30 | 3/750 | 得点率50%ちょうど。明確な方向は見えず、非ゼロ露出が少ない場合は特に判定保留。 |
| `stability` 31-45 | 94/750 | screen では除去側が50%超。係数を減らす/ゼロ化する候補だが、多重比較があり独立確認まで採用根拠にしない。 |
| `stability` 46-60 | 559/750 | 得点率は50%未満だが区間は50%を含む。現係数が役立つ可能性は方向的な仮説に留め、追加確認後に現在値付近を調整する候補。 |
| `mobility` 1-15 | 420/750 | 得点率は50%未満だが区間は50%を含む。現係数が役立つ可能性は方向的な仮説に留め、追加確認後に現在値付近を調整する候補。 |
| `mobility` 16-30 | 699/750 | 得点率は50%未満だが区間は50%を含む。現係数が役立つ可能性は方向的な仮説に留め、追加確認後に現在値付近を調整する候補。 |
| `mobility` 31-45 | 710/750 | 除去側の区間上限も50%未満。現係数が役立つ可能性を優先仮説とし、現在値付近を調整する候補。 |
| `mobility` 46-60 | 667/750 | 除去側の区間上限も50%未満。現係数が役立つ可能性を優先仮説とし、現在値付近を調整する候補。 |
| `edge_control` 1-15 | 130/750 | screen では除去側が50%超。係数を減らす/ゼロ化する候補だが、多重比較があり独立確認まで採用根拠にしない。 |
| `edge_control` 16-30 | 658/750 | 除去側の区間上限も50%未満。現係数が役立つ可能性を優先仮説とし、現在値付近を調整する候補。 |
| `edge_control` 31-45 | 682/750 | 得点率は50%未満だが区間は50%を含む。現係数が役立つ可能性は方向的な仮説に留め、追加確認後に現在値付近を調整する候補。 |
| `edge_control` 46-60 | 710/750 | screen では除去側が50%超。係数を減らす/ゼロ化する候補だが、多重比較があり独立確認まで採用根拠にしない。 |
| `parity` 1-15 | 550/750 | 得点率50%ちょうど。明確な方向は見えず、非ゼロ露出が少ない場合は特に判定保留。 |
| `parity` 16-30 | 750/750 | 除去側の区間上限も50%未満。現係数が役立つ可能性を優先仮説とし、現在値付近を調整する候補。 |
| `parity` 31-45 | 749/750 | screen では除去側が50%超。係数を減らす/ゼロ化する候補だが、多重比較があり独立確認まで採用根拠にしない。 |
| `parity` 46-60 | 745/750 | 得点率50%ちょうど。明確な方向は見えず、非ゼロ露出が少ない場合は特に判定保留。 |
| `piece_count` 1-15 | 0/750 | 得点率50%ちょうど。明確な方向は見えず、非ゼロ露出が少ない場合は特に判定保留。 |
| `piece_count` 16-30 | 0/750 | 得点率50%ちょうど。明確な方向は見えず、非ゼロ露出が少ない場合は特に判定保留。 |
| `piece_count` 31-45 | 0/750 | 得点率50%ちょうど。明確な方向は見えず、非ゼロ露出が少ない場合は特に判定保留。 |
| `piece_count` 46-60 | 637/750 | 得点率は50%未満だが区間は50%を含む。現係数が役立つ可能性は方向的な仮説に留め、追加確認後に現在値付近を調整する候補。 |

最上位 eligible card は `stability` 31–45（53勝3分44敗、54.5%、95%区間51.0〜58.5%、baseline selected nonzero 94/750）だった。eligible 条件は得点率50%超かつbaseline selected nonzero > 0。tie-break は固定特徴順（`corner_control`、`stability`、`mobility`、`edge_control`、`parity`、`piece_count`）、次に低い着手帯。eligible card は他に `edge_control` 1–15（53.0%）、`edge_control` 46–60（51.0%）、`parity` 31–45（50.5%）。

#### 独立 confirmation: `stability` 31–45

選定後、別の confirmation opening allocation で100局を追加し、同じ検索設定で照合した。結果は50勝0分50敗、50.0%、ペア単位95%区間47.0%〜53.0%。標準は25勝25敗（50.0%）、XOTは25勝25敗（50.0%）。候補黒は30勝20敗（60.0%）、候補白は20勝30敗（40.0%）。失敗0、50先後ペア、offline verify 合格。区間が50%を含むので結論は不確定。独立した1ブロックの結果であり、本番既定プロファイルは変更しない。

confirmation の baseline/candidate 対象着手数は750/750。baseline selected feature は観測750、非ゼロ値94、非ゼロ寄与94。candidate は750、95、0。baseline legal feature は観測750、非ゼロ値94、非ゼロ寄与94。candidate は750、95、0。これは対象特徴の露出回数であり、exact-search の回数ではない。

confirmation manifest digest は `5b0f8e7d086147533b3c01ca38bd930d93737c02d5f0b2c2ff44cac0e3ca2851`、verified report payload digest は `eb1b0cdb367a8f21b7e0740a4fd2f048589effc9dbb24939bb5859131a484e8f`。`report.json` SHA-256 は `426596244a6595ce35196aba4661809971c5268b16d291f70a8d4fa0fa37bb8e`。

#### 代表的な着手差

レポートが保存した変更例の先頭を各カードについて記録する。これは差が現れた代表局面で、差の総数ではない。空欄相当の「なし」は検証済みレポートの代表例がなかったことを表す。

| 特徴・帯 | 代表局面（着手番号、opening/pair、baseline→candidate） |
| --- | --- |
| `corner_control` 1-15 | 11手目 standard/tuning:standard:0 h3→b1; 11手目 standard/tuning:standard:1 f1→h7; 11手目 standard/tuning:standard:2 f1→h7 |
| `corner_control` 16-30 | 17手目 standard/tuning:standard:0 e1→d7; 17手目 standard/tuning:standard:1 h4→b5; 17手目 standard/tuning:standard:2 h4→b5 |
| `corner_control` 31-45 | 34手目 standard/tuning:standard:3 g3→b6; 31手目 standard/tuning:standard:10 h7→a7; 31手目 standard/tuning:standard:13 b1→b8 |
| `corner_control` 46-60 | 47手目 standard/tuning:standard:7 d1→e1; 46手目 xot/tuning:xot:2 b2→c8 |
| `stability` 1-15 | なし |
| `stability` 16-30 | 26手目 xot/tuning:xot:7 h4→b2; 20手目 xot/tuning:xot:20 f1→c2 |
| `stability` 31-45 | 37手目 standard/tuning:standard:6 c2→h3; 41手目 standard/tuning:standard:7 c2→c1; 31手目 standard/tuning:standard:11 b6→g1 |
| `stability` 46-60 | 48手目 standard/tuning:standard:7 g2→e1; 46手目 standard/tuning:standard:8 b7→a7; 47手目 standard/tuning:standard:9 h8→g1 |
| `mobility` 1-15 | 2手目 standard/tuning:standard:0 c5→e3; 2手目 standard/tuning:standard:1 d6→f4; 3手目 standard/tuning:standard:2 c3→c7 |
| `mobility` 16-30 | 16手目 xot/tuning:xot:0 g5→f2 |
| `mobility` 31-45 | 31手目 standard/tuning:standard:1 c5→c7; 33手目 standard/tuning:standard:21 b6→c1; 40手目 xot/tuning:xot:8 a2→h2 |
| `mobility` 46-60 | 47手目 standard/tuning:standard:23 h8→h4; 47手目 xot/tuning:xot:19 g8→c1; 47手目 xot/tuning:xot:22 h5→f7 |
| `edge_control` 1-15 | 9手目 standard/tuning:standard:0 g3→g5; 9手目 standard/tuning:standard:1 f2→d2; 9手目 standard/tuning:standard:2 f2→d2 |
| `edge_control` 16-30 | 17手目 standard/tuning:standard:0 e1→d1; 20手目 standard/tuning:standard:10 c8→h5; 22手目 standard/tuning:standard:15 h2→h5 |
| `edge_control` 31-45 | 41手目 standard/tuning:standard:1 b3→b4; 31手目 standard/tuning:standard:12 d1→h5; 31手目 standard/tuning:standard:14 d7→b4 |
| `edge_control` 46-60 | 47手目 standard/tuning:standard:23 h8→g1; 46手目 xot/tuning:xot:10 f8→a6; 46手目 xot/tuning:xot:20 d8→c8 |
| `parity` 1-15 | 9手目 xot/tuning:xot:10 c5→g5 |
| `parity` 16-30 | 22手目 standard/tuning:standard:20 a5→g3; 19手目 xot/tuning:xot:0 h4→g3; 17手目 xot/tuning:xot:1 g4→f3 |
| `parity` 31-45 | 31手目 standard/tuning:standard:7 h5→a2; 36手目 standard/tuning:standard:8 h5→e1; 37手目 standard/tuning:standard:15 f7→e8 |
| `parity` 46-60 | 47手目 xot/tuning:xot:7 g8→a8 |
| `piece_count` 1-15 | なし |
| `piece_count` 16-30 | なし |
| `piece_count` 31-45 | なし |
| `piece_count` 46-60 | 47手目 standard/tuning:standard:11 b2→h5; 48手目 xot/tuning:xot:0 a2→h2; 47手目 xot/tuning:xot:2 g8→g2 |

#### 再現成果物

各カードの `candidate-v2.json`、prepared manifest、入力CLI、baseline、棋譜、verified `report.json` と `verified-report.json` は worktree 内の `.local/reversi-ai-runs/0073-strategic-feature-ablation/` に保持し、コミットしない。全ファイルの SHA-256 inventory は同ディレクトリの `SHA256SUMS`、構造化集計は `summary.json`、固定入力は `inputs.json` にある。screen の共通 tuning opening allocation の SHA-256 は `8edb5db856d359185fae0c557730318eccb2ab91965713414b18b34df3abc66d`。confirmation allocation はこれと異なる。

24件の同時screenには多重比較がある。100局/カードの区間が50%を含む場合は差を確定できず、区間が50%を外れていても選択後のscreen結果だけを独立した強さの証拠としない。唯一の独立confirmationも100局で不確定だった。これらの測定から既定プロファイルを変更せず、低得点の除去カードが示す「現係数を調整する」仮説は次の小規模な係数試行で個別に検証する。

### 0074 既存係数の近傍比較

リポジトリのルートから次の1コマンドで、release CLI のビルド、22カード各100局の測定と照合、
条件を満たした全候補の選定と候補ごとの独立100局の確認まで続けて実行する。
測定は2,200〜4,400局となる。

```sh
python3 tools/reversi-ai-benchmark/strategic_parameter_tuning.py
```

中断後は同じコマンドで再開する。ローカルの測定環境と出力を保持し、実装や入力を変更した場合は
記録元のソースと入力を復元する。出力は
`.local/reversi-ai-runs/0074-strategic-parameter-tuning/` に保存される。
`summary.json` で全カードの成績、選定、確認判定を参照できる。カードごとの
`verified-report.json` には特徴の露出と寄与、ノード、完了深さ、代表局面、失敗履歴、棋譜の
digest がある。入力、マニフェスト、棋譜、検証済み報告のファイル SHA-256 は
`SHA256SUMS` にまとめる。

#### 測定結果

22カードの screen 2,200局と、選定した8候補の独立確認800局を照合した。各カード100局・50先後ペア、失敗履歴は全カードで0件。
`corner_control` の31–45手を100から80に下げた候補が、59.0%（層別ペア95%区間53.0〜65.5%）で採用比較の条件を満たした。
ほかの7候補は判定保留。確認候補は共通の確認用割当を使い、95%区間はカードごとの判定に用いる。
以下の W/D/L は候補の勝/分/敗を示す。
標準は同じ初期盤から新しい25ペアシードを使い、XOT は25件の新規局面を使った。
完了深さの集計は各着手の観測値を示す。後半帯の完全読み回数の推定には使わない。

| 独立確認した候補 | screen | 確認 W/D/L | 確認得点率（95%区間） | 標準 | XOT | 判定 |
| --- | ---: | ---: | --- | ---: | ---: | --- |
| `mobility` 31–45手 10→12 | 52.5% | 48/10/42 | 53.0%（47.0%〜59.5%） | 51.0% | 55.0% | 判定保留 |
| `edge_control` 16–30手 5→6 | 52.0% | 41/11/48 | 46.5%（41.0%〜52.0%） | 44.0% | 49.0% | 判定保留 |
| `corner_control` 31–45手 100→80 | 57.5% | 55/8/37 | 59.0%（53.0%〜65.5%） | 58.0% | 60.0% | 採用比較へ進む |
| `mobility` 46–60手 10→8 | 53.5% | 44/7/49 | 47.5%（43.0%〜51.5%） | 49.0% | 46.0% | 判定保留 |
| `mobility` 46–60手 10→12 | 52.0% | 46/8/46 | 50.0%（48.5%〜51.5%） | 50.0% | 50.0% | 判定保留 |
| `stability` 31–45手 20→16 | 51.5% | 46/8/46 | 50.0%（50.0%〜50.0%） | 50.0% | 50.0% | 判定保留 |
| `edge_control` 46–60手 5→6 | 55.0% | 45/8/47 | 49.0%（47.0%〜50.0%） | 50.0% | 48.0% | 判定保留 |
| `parity` 31–45手 15→18 | 51.0% | 47/8/45 | 51.0%（48.0%〜55.0%） | 50.0% | 52.0% | 判定保留 |

#### 再現情報

- 測定ソース commit `f222417b68a051c9e4d6b7818e27a04d13b72862`。探索は深さ4、完全読み12空き、1手100万ノード、watchdog 60秒。
- `default-v2.json` SHA-256 `d4a93258412385eff8ccff4677281dec7652eef53dd32fdb5da4d3ad690b4055`。
- release CLI SHA-256 `487e15209ddbec5f814ce4826f1d4354874adb9750bd203193fd16cb209a69d3`。
- XOT コーパス SHA-256 `ccbeb0ed7b7ae23de20013a3992b9a6ede77610bbb5cacda82ccbaedaab72530`。
- screen 割当 digest `de4e5a65863494dd9f0ec36355ce65288c1c0fc1ffbbf4adea87414996cfd7ec`。
- 独立確認割当 digest `c395019b885b2e671448719dd66ba0d7b1abbb77ca1e883a9891eae92ea94079`。
- `summary.json` digest `7e834cdd7cd598167f2f322fc8baf6cc5e32d8f4ed1b346c0f280e1ee5761e62`、`selection.json` digest `47525e58fb6fe34c7db53534074b20ab306945ad503cecc163850e71acb7e328`。
- `SHA256SUMS` SHA-256 `1c4961bd45caf24a53fdce41b05ded58f73148202a97995ef12f5eae908aa1e4`。一覧の3,118ファイルの SHA-256 を照合した。

#### 採用した既定値

独立確認を通過した `04-corner_control-31-80` を0076の採用計画（PR #379）に基づいて既定値へ反映する。
新しい `default-0074-v2.json` は旧 `default-v2.json` と比べ、phases 7〜9 の
`corner_control` だけを100から80に変更する。旧既定値は0074の比較入力として保持する。
候補ファイル SHA-256 は `1ddffb7cd60fbc90e42d7c38a9df9bb5cc4523e8ea8bb8131fba3f479806323d`、
係数表の正規化 SHA-256 は `c73ec147606947c215e3dc5ca13cf091b6dc47fc3d0c7e95b96355a37bdd169d`。
独立確認マニフェスト digest は `b6b347379ba80e35a30e9a17b03f8a47c95938eef61bbfa5d66bd5a1f17135ad`、
検証済み報告 digest は `a7bd76f0096bf3a5bafaac156ba34d0e466e952f9cc0b5993bfd4d32c0253b3a`。

#### screen · `mobility` 31–45手 · 10→8

- 全体 51/2/47、52.0%（95%区間 44.0%〜59.0%）。選定条件未達。
- 標準 22/0/28、44.0%（36.0%〜52.0%）、候補黒 19/0/6、76.0%、候補白 3/0/22、12.0%。
- XOT 29/2/19、60.0%（48.0%〜72.0%）、候補黒 15/1/9、62.0%、候補白 14/1/10、58.0%。
- 全方式の候補黒 34/1/15、69.0%、候補白 17/1/32、35.0%。
- 基準の対象着手 749。特徴の観測/非ゼロ値/非ゼロ寄与は選択 749/707/707、全合法候補等 749/707/707。ノード計 6,845,459、1手最大 79,850。完了深さ別の着手数は 1=39、2=50、3=51、4=2252、5=51、6=51、7=49、8=51、9=49、10=51、11=49、12=50。
- 候補の対象着手 751。特徴の観測/非ゼロ値/非ゼロ寄与は選択 751/706/706、全合法候補等 751/706/706。ノード計 7,131,725、1手最大 102,098。完了深さ別の着手数は 1=53、2=50、3=49、4=2248、5=49、6=49、7=51、8=49、9=51、10=49、11=51、12=50。
- 変更例は 33手目、`tuning:standard:0`、b5→a4。同手例は 31手目、`tuning:standard:0`、d6→d6。失敗履歴 0件。
- 候補 SHA-256 `f02320989fe66855defc2f2df3d20d4133499f1fcc0e86a760a9efeefb563267`。
- マニフェスト digest `2a6a5fb58ffd35ebb1249cd8e6ce91fabb81d037711d8707688dda7996edbdc9`、照合済み報告 digest `fa908023cb281c7b5347a50c40b30a23e8c2c194f5b6bb6f54908b77df6aa7e0`。
- `report.json` SHA-256 `0a9c5617ae84fda65982a84c97c400b8a603fde9ed80072c8c6004e240c261c7`。

#### screen · `mobility` 31–45手 · 10→12

- 全体 50/5/45、52.5%（95%区間 45.5%〜59.5%）。独立確認へ進む。
- 標準 25/1/24、51.0%（43.0%〜59.0%）、候補黒 21/0/4、84.0%、候補白 4/1/20、18.0%。
- XOT 25/4/21、54.0%（43.0%〜65.0%）、候補黒 12/2/11、52.0%、候補白 13/2/10、56.0%。
- 全方式の候補黒 33/2/15、68.0%、候補白 17/3/30、37.0%。
- 基準の対象着手 747。特徴の観測/非ゼロ値/非ゼロ寄与は選択 747/707/707、全合法候補等 747/707/707。ノード計 6,634,074、1手最大 92,011。完了深さ別の着手数は 1=47、2=57、3=44、4=2256、5=44、6=53、7=48、8=49、9=51、10=47、11=53、12=47。
- 候補の対象着手 753。特徴の観測/非ゼロ値/非ゼロ寄与は選択 753/709/709、全合法候補等 753/709/709。ノード計 7,223,503、1手最大 86,332。完了深さ別の着手数は 1=45、2=43、3=56、4=2244、5=56、6=47、7=52、8=51、9=49、10=53、11=47、12=53。
- 変更例は 37手目、`tuning:standard:0`、b4→a2。同手例は 31手目、`tuning:standard:0`、d6→d6。失敗履歴 0件。
- 候補 SHA-256 `cf7564e1498e60712be5f301ce6f3419aec670ccde67b402c0a3e26ad38173dd`。
- マニフェスト digest `f0cc55a3ce2b46f263d5857402aa51c23ae4bc101ff4c60147fab486d2e3fd0a`、照合済み報告 digest `0eaebc5ea833afc12b8cc70d2bbd0bb00a3a49d82ec41e20739d8cc47f700b13`。
- `report.json` SHA-256 `27253b6ff89c19eca5ec064d96a8434ce09475edc395a0b2d00c4c158edb3520`。

#### screen · `corner_control` 16–30手 · 100→80

- 全体 50/0/50、50.0%（95%区間 41.0%〜59.0%）。選定条件未達。
- 標準 29/0/21、58.0%（46.0%〜70.0%）、候補黒 21/0/4、84.0%、候補白 8/0/17、32.0%。
- XOT 21/0/29、42.0%（28.0%〜56.0%）、候補黒 12/0/13、48.0%、候補白 9/0/16、36.0%。
- 全方式の候補黒 33/0/17、66.0%、候補白 17/0/33、34.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/249/249、全合法候補等 750/249/249。ノード計 6,978,544、1手最大 84,414。完了深さ別の着手数は 1=48、2=53、3=46、4=2255、5=45、6=52、7=47、8=51、9=48、10=51、11=48、12=51。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/236/236、全合法候補等 750/236/236。ノード計 7,151,233、1手最大 79,850。完了深さ別の着手数は 1=43、2=47、3=54、4=2245、5=55、6=48、7=53、8=49、9=52、10=49、11=52、12=49。
- 変更例は 16手目、`tuning:standard:0`、c3→b5。同手例は 16手目、`tuning:standard:3`、c6→c6。失敗履歴 0件。
- 候補 SHA-256 `e74202a3b9a8e0d3f8777f10917f54cdd98aa4c63f938a28f130cbd620dd408a`。
- マニフェスト digest `f3804fb3a9baa03d25e7b8a63eda131c5a58f0065994c41c059735f898c0b85e`、照合済み報告 digest `6bfe410a9fb3452e8570e4f63928f3978d5ab3f4b378bc590c2e9dc2beb53ada`。
- `report.json` SHA-256 `8732a27ba5e0147e5c447704a8646c8526d8226a842cd7fb63ba7f0ceef58dc3`。

#### screen · `corner_control` 16–30手 · 100→120

- 全体 43/3/54、44.5%（95%区間 39.0%〜50.0%）。選定条件未達。
- 標準 26/0/24、52.0%（46.0%〜60.0%）、候補黒 23/0/2、92.0%、候補白 3/0/22、12.0%。
- XOT 17/3/30、37.0%（28.0%〜45.0%）、候補黒 10/1/14、42.0%、候補白 7/2/16、32.0%。
- 全方式の候補黒 33/1/16、67.0%、候補白 10/2/38、22.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/207/207、全合法候補等 750/207/207。ノード計 6,967,883、1手最大 76,445。完了深さ別の着手数は 1=42、2=50、3=53、4=2252、5=49、6=49、7=51、8=48、9=52、10=48、11=51、12=48。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/207/207、全合法候補等 750/207/207。ノード計 6,965,606、1手最大 84,414。完了深さ別の着手数は 1=46、2=50、3=47、4=2248、5=51、6=51、7=49、8=52、9=48、10=52、11=49、12=52。
- 変更例は 22手目、`tuning:standard:0`、h2→h5。同手例は 16手目、`tuning:standard:0`、c3→c3。失敗履歴 0件。
- 候補 SHA-256 `3d8069676ff81fccf7e01b6c156431f169fef2e37de0607ac71ef2203669ebd4`。
- マニフェスト digest `29ccc210e8ea37c9c133a193959859da8704a28a65b78d2c756461f72d21bade`、照合済み報告 digest `56752c717a60b46dda4ce8aa5b980dccbbbf762c97e048c01da180101a7e7793`。
- `report.json` SHA-256 `8842f4194f2ccda2c4e45b571537a6423b093c539c66d887ef2da1050b1d80f4`。

#### screen · `edge_control` 16–30手 · 5→4

- 全体 43/1/56、43.5%（95%区間 37.0%〜50.0%）。選定条件未達。
- 標準 20/0/30、40.0%（32.0%〜48.0%）、候補黒 18/0/7、72.0%、候補白 2/0/23、8.0%。
- XOT 23/1/26、47.0%（37.0%〜58.0%）、候補黒 13/0/12、52.0%、候補白 10/1/14、42.0%。
- 全方式の候補黒 31/0/19、62.0%、候補白 12/1/37、25.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/653/653、全合法候補等 750/653/653。ノード計 6,891,086、1手最大 79,850。完了深さ別の着手数は 1=48、2=49、3=54、4=2253、5=50、6=48、7=56、8=47、9=52、10=49、11=51、12=49。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/655/655、全合法候補等 750/655/655。ノード計 6,886,554、1手最大 79,850。完了深さ別の着手数は 1=40、2=51、3=46、4=2247、5=50、6=52、7=44、8=53、9=48、10=51、11=49、12=51。
- 変更例は 22手目、`tuning:standard:20`、a5→g3。同手例は 16手目、`tuning:standard:0`、c3→c3。失敗履歴 0件。
- 候補 SHA-256 `5489828d2797f03746f6547392346e231d136c7d2f80cfaa544142a10ed153e9`。
- マニフェスト digest `e8712346a786ca582dd1b482f93a846afbd70079b74f843123b30f4984a7de2b`、照合済み報告 digest `43087cbdd364121f248d8c3072a1b3ff6cfb3d5f6458fdcf7ef4ee9a45dd515f`。
- `report.json` SHA-256 `e873cf617e9e10aee274712495cf2e1d9c79bb32cd1c82e7e763eb214851f173`。

#### screen · `edge_control` 16–30手 · 5→6

- 全体 52/0/48、52.0%（95%区間 46.0%〜58.0%）。独立確認へ進む。
- 標準 26/0/24、52.0%（46.0%〜60.0%）、候補黒 22/0/3、88.0%、候補白 4/0/21、16.0%。
- XOT 26/0/24、52.0%（42.0%〜62.0%）、候補黒 15/0/10、60.0%、候補白 11/0/14、44.0%。
- 全方式の候補黒 37/0/13、74.0%、候補白 15/0/35、30.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/651/651、全合法候補等 750/651/651。ノード計 6,917,862、1手最大 84,414。完了深さ別の着手数は 1=43、2=48、3=53、4=2247、5=53、6=50、7=50、8=50、9=50、10=51、11=49、12=51。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/654/654、全合法候補等 750/654/654。ノード計 7,066,640、1手最大 111,135。完了深さ別の着手数は 1=43、2=52、3=47、4=2253、5=47、6=50、7=50、8=50、9=50、10=49、11=51、12=49。
- 変更例は 23手目、`tuning:standard:5`、h4→a4。同手例は 16手目、`tuning:standard:0`、c3→c3。失敗履歴 0件。
- 候補 SHA-256 `26f945b804bbce5bd4490776f6df30c0a43a94dfa966b9b8868df7eeb6dd6a6b`。
- マニフェスト digest `88b26728b0b15ac03beb03040cd0f8b0aca4b57451f8a28c225171e27df6087e`、照合済み報告 digest `b7a6e66f2d05db935f01248b7a85e58ce6a84eb8201c9b3f3bf21b3652d07c32`。
- `report.json` SHA-256 `5294ab40301ff87b95336c55ce1c0e4298e07daa37a76e07ffdeada7bf61eb25`。

#### screen · `corner_control` 31–45手 · 100→80

- 全体 54/7/39、57.5%（95%区間 50.5%〜64.5%）。独立確認へ進む。
- 標準 28/1/21、57.0%（48.0%〜67.0%）、候補黒 22/0/3、88.0%、候補白 6/1/18、26.0%。
- XOT 26/6/18、58.0%（47.0%〜68.0%）、候補黒 14/3/8、62.0%、候補白 12/3/10、54.0%。
- 全方式の候補黒 36/3/11、75.0%、候補白 18/4/28、40.0%。
- 基準の対象着手 749。特徴の観測/非ゼロ値/非ゼロ寄与は選択 749/595/595、全合法候補等 749/595/595。ノード計 6,915,565、1手最大 92,011。完了深さ別の着手数は 1=42、2=53、3=49、4=2253、5=42、6=55、7=44、8=52、9=47、10=49、11=49、12=49。
- 候補の対象着手 751。特徴の観測/非ゼロ値/非ゼロ寄与は選択 751/593/593、全合法候補等 751/593/593。ノード計 7,608,876、1手最大 102,098。完了深さ別の着手数は 1=51、2=47、3=51、4=2247、5=58、6=45、7=56、8=48、9=53、10=51、11=51、12=51。
- 変更例は 33手目、`tuning:standard:0`、b5→a4。同手例は 31手目、`tuning:standard:0`、d6→d6。失敗履歴 0件。
- 候補 SHA-256 `1ddffb7cd60fbc90e42d7c38a9df9bb5cc4523e8ea8bb8131fba3f479806323d`。
- マニフェスト digest `75e2d461343a5c3e4fddbe2b0fc179b169633b9dec3ef7c183cfb9ea39d69036`、照合済み報告 digest `ddcaeedb2c468f0d7f4ffd00fb2047466c8cb9b4eedc5bd5fa480fb4be32bcc3`。
- `report.json` SHA-256 `a8dcef7a121e4fac2854e1fcca93f349bf6dea232c9f55d9e97c1667b2e26833`。

#### screen · `corner_control` 31–45手 · 100→120

- 全体 41/3/56、42.5%（95%区間 36.5%〜48.0%）。選定条件未達。
- 標準 20/0/30、40.0%（32.0%〜48.0%）、候補黒 19/0/6、76.0%、候補白 1/0/24、4.0%。
- XOT 21/3/26、45.0%（36.0%〜54.0%）、候補黒 10/1/14、42.0%、候補白 11/2/12、48.0%。
- 全方式の候補黒 29/1/20、59.0%、候補白 12/2/36、26.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/544/544、全合法候補等 750/544/544。ノード計 7,090,412、1手最大 84,414。完了深さ別の着手数は 1=49、2=43、3=60、4=2250、5=53、6=51、7=50、8=50、9=50、10=51、11=50、12=50。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/547/547、全合法候補等 750/547/547。ノード計 6,865,167、1手最大 84,414。完了深さ別の着手数は 1=41、2=57、3=40、4=2250、5=47、6=49、7=50、8=50、9=50、10=49、11=50、12=50。
- 変更例は 31手目、`tuning:standard:0`、d6→b4。同手例は 31手目、`tuning:standard:2`、c5→c5。失敗履歴 0件。
- 候補 SHA-256 `15c69bfe05dd5ebdec2092212b0490a713d4a5ae5451fcdfb77b8b7fe53a4453`。
- マニフェスト digest `3a9aeff52b60d86c65b026a48d5bb5e90fba2013995338a92f0a25bd63609b68`、照合済み報告 digest `f47749a3b57a00ca655f675b4a92b6f32405570a5757e78ea9e90e59df953323`。
- `report.json` SHA-256 `0a8a49dfd0ff3f78f5b4df2727eca495d8143546a2ccf182b601319463bf1e87`。

#### screen · `parity` 16–30手 · 15→12

- 全体 49/2/49、50.0%（95%区間 50.0%〜50.0%）。選定条件未達。
- 標準 25/0/25、50.0%（50.0%〜50.0%）、候補黒 22/0/3、88.0%、候補白 3/0/22、12.0%。
- XOT 24/2/24、50.0%（50.0%〜50.0%）、候補黒 13/1/11、54.0%、候補白 11/1/13、46.0%。
- 全方式の候補黒 35/1/14、71.0%、候補白 14/1/35、29.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/750/750、全合法候補等 750/750/750。ノード計 6,945,309、1手最大 84,414。完了深さ別の着手数は 1=43、2=51、3=50、4=2250、5=50、6=50、7=50、8=50、9=50、10=50、11=50、12=50。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/750/750、全合法候補等 750/750/750。ノード計 6,971,454、1手最大 84,414。完了深さ別の着手数は 1=45、2=49、3=50、4=2250、5=50、6=50、7=50、8=50、9=50、10=50、11=50、12=50。
- 変更例は 19手目、`tuning:xot:0`、h4→g3。同手例は 16手目、`tuning:standard:0`、c3→c3。失敗履歴 0件。
- 候補 SHA-256 `6b4dbc467083dbc83dd75aefb9488599a25c3daed619d994cc10ec215c26c95f`。
- マニフェスト digest `66fb663910411743c77642921fad1050b29e6471f10651d50689c926a8e5dfcc`、照合済み報告 digest `2e99cd4ecf689c29d21aa82dd4cace3fbd8f93c97b86e3b544f364ae10348fdd`。
- `report.json` SHA-256 `b287a6f3e7538dc09398e1c0e3384e3d818f701cf2ad20536449728b69a8019b`。

#### screen · `parity` 16–30手 · 15→18

- 全体 49/2/49、50.0%（95%区間 50.0%〜50.0%）。選定条件未達。
- 標準 25/0/25、50.0%（50.0%〜50.0%）、候補黒 22/0/3、88.0%、候補白 3/0/22、12.0%。
- XOT 24/2/24、50.0%（50.0%〜50.0%）、候補黒 13/1/11、54.0%、候補白 11/1/13、46.0%。
- 全方式の候補黒 35/1/14、71.0%、候補白 14/1/35、29.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/750/750、全合法候補等 750/750/750。ノード計 6,943,740、1手最大 84,414。完了深さ別の着手数は 1=44、2=50、3=50、4=2250、5=50、6=50、7=50、8=50、9=50、10=50、11=50、12=50。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/750/750、全合法候補等 750/750/750。ノード計 6,943,740、1手最大 84,414。完了深さ別の着手数は 1=44、2=50、3=50、4=2250、5=50、6=50、7=50、8=50、9=50、10=50、11=50、12=50。
- 変更例なし。同手例は 16手目、`tuning:standard:0`、c3→c3。失敗履歴 0件。
- 候補 SHA-256 `593c137ce10ce80d94c976eca41ea762aaf6ef0086d5fef7ef3c627cd4109174`。
- マニフェスト digest `a407de0788aa2e35356157f5460424d1e8d3dfa61b1536de26c5a6f951ed61f1`、照合済み報告 digest `e1196487ac103345a49e138d04a2e68df8ee42736409e0bb5c70288fd791b846`。
- `report.json` SHA-256 `0288035c8c873f281e42943d50422cbabb0390b2c18841a3d2ab0bfa6db085e2`。

#### screen · `mobility` 46–60手 · 10→8

- 全体 53/1/46、53.5%（95%区間 49.5%〜58.0%）。独立確認へ進む。
- 標準 26/0/24、52.0%（50.0%〜56.0%）、候補黒 23/0/2、92.0%、候補白 3/0/22、12.0%。
- XOT 27/1/22、55.0%（48.0%〜63.0%）、候補黒 14/1/10、58.0%、候補白 13/0/12、52.0%。
- 全方式の候補黒 37/1/12、75.0%、候補白 16/0/34、32.0%。
- 基準の対象着手 747。特徴の観測/非ゼロ値/非ゼロ寄与は選択 747/656/656、全合法候補等 747/656/656。ノード計 7,015,870、1手最大 84,414。完了深さ別の着手数は 1=45、2=53、3=49、4=2246、5=53、6=49、7=50、8=50、9=50、10=52、11=49、12=51。
- 候補の対象着手 742。特徴の観測/非ゼロ値/非ゼロ寄与は選択 742/641/641、全合法候補等 742/641/641。ノード計 6,890,211、1手最大 90,578。完了深さ別の着手数は 1=44、2=47、3=51、4=2254、5=47、6=51、7=50、8=50、9=50、10=48、11=51、12=49。
- 変更例は 47手目、`tuning:standard:11`、b2→h5。同手例は 46手目、`tuning:standard:1`、a2→a2。失敗履歴 0件。
- 候補 SHA-256 `83b256e74d4f799d384e8cbe2801a2b7f93cccac6a8d9e26c68fdcedb3ca9b76`。
- マニフェスト digest `0b87842c9e1a755749bbfa25bdbdfecff79efd6f4aea0bd90f3310ec587d181c`、照合済み報告 digest `2b98a65854508a52269970678a1da821c37cbfc4c2f61da64ce00ce81849ff9b`。
- `report.json` SHA-256 `24c721e6b46c3ed9efac26e460fad012c376104b9cfcfd4645a63fa500ec43d7`。

#### screen · `mobility` 46–60手 · 10→12

- 全体 51/2/47、52.0%（95%区間 48.0%〜56.0%）。独立確認へ進む。
- 標準 26/0/24、52.0%（46.0%〜58.0%）、候補黒 21/0/4、84.0%、候補白 5/0/20、20.0%。
- XOT 25/2/23、52.0%（50.0%〜56.0%）、候補黒 13/1/11、54.0%、候補白 12/1/12、50.0%。
- 全方式の候補黒 34/1/15、69.0%、候補白 17/1/32、35.0%。
- 基準の対象着手 744。特徴の観測/非ゼロ値/非ゼロ寄与は選択 744/647/647、全合法候補等 744/647/647。ノード計 6,907,398、1手最大 84,414。完了深さ別の着手数は 1=43、2=52、3=50、4=2248、5=50、6=51、7=50、8=50、9=50、10=50、11=50、12=50。
- 候補の対象着手 746。特徴の観測/非ゼロ値/非ゼロ寄与は選択 746/646/646、全合法候補等 746/646/646。ノード計 7,036,132、1手最大 126,358。完了深さ別の着手数は 1=47、2=48、3=50、4=2252、5=50、6=49、7=50、8=50、9=50、10=50、11=50、12=50。
- 変更例は 46手目、`tuning:standard:23`、h1→h4。同手例は 46手目、`tuning:standard:0`、g8→g8。失敗履歴 0件。
- 候補 SHA-256 `d570dd58a41551d70f7bcf62387ff844902c494294313e1e774f13fc2d6c0f15`。
- マニフェスト digest `26e5a0008b44dfecc803eccfcc5b7bd25931de7ff351d4a13e685a75dbd74090`、照合済み報告 digest `b3ce9eacf749d2c61d9ca8f395c03d964b5e8a2b358c1ef621dcf725405aab05`。
- `report.json` SHA-256 `83c2f29a27233ffa5cbaf331ac530aacc5e648e14162ef652a5b933c08beb5ae`。

#### screen · `corner_control` 1–15手 · 100→80

- 全体 40/2/58、41.0%（95%区間 36.0%〜46.0%）。選定条件未達。
- 標準 16/0/34、32.0%（22.0%〜42.0%）、候補黒 13/0/12、52.0%、候補白 3/0/22、12.0%。
- XOT 24/2/24、50.0%（50.0%〜50.0%）、候補黒 13/1/11、54.0%、候補白 11/1/13、46.0%。
- 全方式の候補黒 26/1/23、53.0%、候補白 14/1/35、29.0%。
- 基準の対象着手 550。特徴の観測/非ゼロ値/非ゼロ寄与は選択 550/13/13、全合法候補等 550/13/13。ノード計 7,330,524、1手最大 98,994。完了深さ別の着手数は 1=48、2=53、3=53、4=2252、5=53、6=51、7=50、8=52、9=48、10=52、11=49、12=52。
- 候補の対象着手 550。特徴の観測/非ゼロ値/非ゼロ寄与は選択 550/11/11、全合法候補等 550/11/11。ノード計 6,721,443、1手最大 84,414。完了深さ別の着手数は 1=43、2=47、3=47、4=2248、5=47、6=49、7=50、8=48、9=52、10=48、11=51、12=48。
- 変更例は 11手目、`tuning:standard:0`、h3→h4。同手例は 1手目、`tuning:standard:0`、d3→d3。失敗履歴 0件。
- 候補 SHA-256 `c977e829c5b91e02e4b74f460d5b3d7fe0792b8699b35c3eca3177a0e2585d63`。
- マニフェスト digest `eb5a394f5a246bcc3d0d780c34de41d4516d22255ad5fac8aaf1cf551ba20b4d`、照合済み報告 digest `f530c4b2979151dec270057494da52861ceb2c62af2fa15ff173dbd6d00621d6`。
- `report.json` SHA-256 `0af15aaf23708bde4d98a431b68225c45180f24014153513db6a8134f01999b5`。

#### screen · `corner_control` 1–15手 · 100→120

- 全体 49/1/50、49.5%（95%区間 48.5%〜50.0%）。選定条件未達。
- 標準 25/0/25、50.0%（50.0%〜50.0%）、候補黒 22/0/3、88.0%、候補白 3/0/22、12.0%。
- XOT 24/1/25、49.0%（47.0%〜50.0%）、候補黒 13/0/12、52.0%、候補白 11/1/13、46.0%。
- 全方式の候補黒 35/0/15、70.0%、候補白 14/1/35、29.0%。
- 基準の対象着手 550。特徴の観測/非ゼロ値/非ゼロ寄与は選択 550/9/9、全合法候補等 550/9/9。ノード計 6,968,205、1手最大 84,414。完了深さ別の着手数は 1=45、2=49、3=51、4=2250、5=51、6=50、7=50、8=50、9=51、10=50、11=50、12=50。
- 候補の対象着手 550。特徴の観測/非ゼロ値/非ゼロ寄与は選択 550/10/10、全合法候補等 550/10/10。ノード計 6,914,521、1手最大 84,414。完了深さ別の着手数は 1=43、2=51、3=49、4=2250、5=49、6=50、7=50、8=50、9=49、10=50、11=50、12=50。
- 変更例は 9手目、`tuning:xot:14`、h5→e6。同手例は 1手目、`tuning:standard:0`、d3→d3。失敗履歴 0件。
- 候補 SHA-256 `d5cfec37c181791b5d135e1f2bb0f8857550ffcaa47d24d11e39a2a33cf54928`。
- マニフェスト digest `4338c57cd69bf5172c55a1d47ab80dee9a613977f7a67b3c95a042321e87c2a6`、照合済み報告 digest `775d24ae64f7643b3b6f0349dfb0554dc2a9696d47c89c3b04dd0e961f3bb43d`。
- `report.json` SHA-256 `bd1abf0f1d3157261e95c30a3888e9785cf4ced7a09859c3fe55f46a438f9998`。

#### screen · `stability` 31–45手 · 20→16

- 全体 50/3/47、51.5%（95%区間 48.0%〜55.0%）。独立確認へ進む。
- 標準 26/0/24、52.0%（46.0%〜60.0%）、候補黒 21/0/4、84.0%、候補白 5/0/20、20.0%。
- XOT 24/3/23、51.0%（50.0%〜53.0%）、候補黒 12/2/11、52.0%、候補白 12/1/12、50.0%。
- 全方式の候補黒 33/2/15、68.0%、候補白 17/1/32、35.0%。
- 基準の対象着手 749。特徴の観測/非ゼロ値/非ゼロ寄与は選択 749/92/92、全合法候補等 749/92/92。ノード計 6,800,755、1手最大 79,850。完了深さ別の着手数は 1=45、2=50、3=50、4=2250、5=51、6=49、7=50、8=48、9=52、10=49、11=51、12=49。
- 候補の対象着手 751。特徴の観測/非ゼロ値/非ゼロ寄与は選択 751/94/94、全合法候補等 751/94/94。ノード計 6,986,395、1手最大 84,414。完了深さ別の着手数は 1=44、2=50、3=50、4=2250、5=49、6=51、7=50、8=52、9=48、10=51、11=49、12=51。
- 変更例は 38手目、`tuning:standard:6`、b1→g5。同手例は 31手目、`tuning:standard:0`、d6→d6。失敗履歴 0件。
- 候補 SHA-256 `379aaa7b3b45c94f9a00778cb43bf5b8b1c222ccd00cd617c0cd08228dae4a44`。
- マニフェスト digest `322700c954ef844399df4c32f63f970e367bf2504c421b404935ce1edc866703`、照合済み報告 digest `42107f66cb22c5ba2af84ed71468ed1070b5c7ba1e40df8ff4c0d1e09e6093a6`。
- `report.json` SHA-256 `372ca277546b337667ade985d5400efdacd91b316a26a15011f8c4c18bbbf82e`。

#### screen · `stability` 31–45手 · 20→24

- 全体 45/3/52、46.5%（95%区間 43.0%〜49.5%）。選定条件未達。
- 標準 24/0/26、48.0%（44.0%〜50.0%）、候補黒 21/0/4、84.0%、候補白 3/0/22、12.0%。
- XOT 21/3/26、45.0%（39.0%〜50.0%）、候補黒 10/2/13、44.0%、候補白 11/1/13、46.0%。
- 全方式の候補黒 31/2/17、64.0%、候補白 14/1/35、29.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/87/87、全合法候補等 750/87/87。ノード計 6,882,955、1手最大 84,414。完了深さ別の着手数は 1=48、2=49、3=50、4=2251、5=49、6=52、7=49、8=51、9=49、10=50、11=50、12=50。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/87/87、全合法候補等 750/87/87。ノード計 6,937,877、1手最大 84,414。完了深さ別の着手数は 1=43、2=51、3=50、4=2249、5=51、6=48、7=51、8=49、9=51、10=50、11=50、12=50。
- 変更例は 41手目、`tuning:standard:7`、c2→d1。同手例は 31手目、`tuning:standard:0`、d6→d6。失敗履歴 0件。
- 候補 SHA-256 `9e7ef439fdb8a8d8ede1f656380e578f3f20d2bc12d0d5e71498876ccfdcd555`。
- マニフェスト digest `9af884014a94613c49c70f8935d99da7776a0d72992e96801e9137596fa6284b`、照合済み報告 digest `2f2e8e86bd19e6a3fc318d62436c0d2228f7f8d19f4d1718002fa3996651a2b6`。
- `report.json` SHA-256 `785fe1afac11559dd16872a8998dd5ab3705c51bd0305da7141403b06a831f2a`。

#### screen · `edge_control` 1–15手 · 5→4

- 全体 48/2/50、49.0%（95%区間 47.0%〜50.0%）。選定条件未達。
- 標準 25/0/25、50.0%（50.0%〜50.0%）、候補黒 22/0/3、88.0%、候補白 3/0/22、12.0%。
- XOT 23/2/25、48.0%（44.0%〜50.0%）、候補黒 13/1/11、54.0%、候補白 10/1/14、42.0%。
- 全方式の候補黒 35/1/14、71.0%、候補白 13/1/36、27.0%。
- 基準の対象着手 550。特徴の観測/非ゼロ値/非ゼロ寄与は選択 550/156/156、全合法候補等 550/156/156。ノード計 6,938,642、1手最大 84,414。完了深さ別の着手数は 1=42、2=51、3=50、4=2253、5=48、6=52、7=49、8=51、9=50、10=51、11=50、12=50。
- 候補の対象着手 550。特徴の観測/非ゼロ値/非ゼロ寄与は選択 550/157/157、全合法候補等 550/157/157。ノード計 6,907,712、1手最大 84,414。完了深さ別の着手数は 1=44、2=49、3=50、4=2247、5=52、6=48、7=51、8=49、9=50、10=49、11=50、12=50。
- 変更例は 9手目、`tuning:xot:1`、e6→e2。同手例は 1手目、`tuning:standard:0`、d3→d3。失敗履歴 0件。
- 候補 SHA-256 `d40acdef3e9f7286a4d06d39092554591cb2526bfca6ec1aa0d05cd2a2b41744`。
- マニフェスト digest `d44c63c6a100f819030a608c607c772141168f19cf9464bf868c2c7e0b7a86ee`、照合済み報告 digest `cee84290fb83a29b80ec81cf0c1c7b105eaac53a4b739aa2e4088ebeca9f32b0`。
- `report.json` SHA-256 `b054a2a5dbf14dcafcb18b9d509b90760c11452c322b5a02fc2f6b6b403e800f`。

#### screen · `edge_control` 1–15手 · 5→6

- 全体 47/2/51、48.0%（95%区間 43.0%〜53.0%）。選定条件未達。
- 標準 23/0/27、46.0%（40.0%〜50.0%）、候補黒 20/0/5、80.0%、候補白 3/0/22、12.0%。
- XOT 24/2/24、50.0%（42.0%〜58.0%）、候補黒 12/1/12、50.0%、候補白 12/1/12、50.0%。
- 全方式の候補黒 32/1/17、65.0%、候補白 15/1/34、31.0%。
- 基準の対象着手 550。特徴の観測/非ゼロ値/非ゼロ寄与は選択 550/156/156、全合法候補等 550/156/156。ノード計 7,034,173、1手最大 84,414。完了深さ別の着手数は 1=43、2=54、3=50、4=2251、5=51、6=50、7=51、8=51、9=49、10=51、11=50、12=50。
- 候補の対象着手 550。特徴の観測/非ゼロ値/非ゼロ寄与は選択 550/154/154、全合法候補等 550/154/154。ノード計 6,964,039、1手最大 84,414。完了深さ別の着手数は 1=45、2=46、3=50、4=2249、5=49、6=50、7=49、8=49、9=51、10=49、11=50、12=50。
- 変更例は 11手目、`tuning:standard:0`、h3→h4。同手例は 1手目、`tuning:standard:0`、d3→d3。失敗履歴 0件。
- 候補 SHA-256 `9fb1cdd419799753fd7841e0080efc69541cd2fdb71a23b1664674876ac0d2ef`。
- マニフェスト digest `897965bf3d4a2cd1678e38d8410af527d05d1ff485a9a6627b75ad8b727111b7`、照合済み報告 digest `40a76c5da4dc6d9dce453fadf19d91a033c34adc6be09f0b59442d1c31f39313`。
- `report.json` SHA-256 `478b8f511f140ae2795195a77dc68b1c4b2d02c57c49e6b1dccdd176e48787d1`。

#### screen · `edge_control` 46–60手 · 5→4

- 全体 49/1/50、49.5%（95%区間 46.5%〜52.5%）。選定条件未達。
- 標準 25/0/25、50.0%（44.0%〜56.0%）、候補黒 22/0/3、88.0%、候補白 3/0/22、12.0%。
- XOT 24/1/25、49.0%（47.0%〜50.0%）、候補黒 13/1/11、54.0%、候補白 11/0/14、44.0%。
- 全方式の候補黒 35/1/14、71.0%、候補白 14/0/36、28.0%。
- 基準の対象着手 747。特徴の観測/非ゼロ値/非ゼロ寄与は選択 747/713/713、全合法候補等 747/713/713。ノード計 6,983,653、1手最大 84,414。完了深さ別の着手数は 1=45、2=51、3=51、4=2249、5=50、6=51、7=50、8=51、9=49、10=51、11=49、12=50。
- 候補の対象着手 742。特徴の観測/非ゼロ値/非ゼロ寄与は選択 742/708/708、全合法候補等 742/708/708。ノード計 7,095,260、1手最大 170,062。完了深さ別の着手数は 1=44、2=49、3=49、4=2251、5=50、6=49、7=50、8=49、9=51、10=49、11=51、12=50。
- 変更例は 48手目、`tuning:xot:0`、a2→h2。同手例は 46手目、`tuning:standard:1`、a2→a2。失敗履歴 0件。
- 候補 SHA-256 `55ef26e1bc545789eb9d7fda7d94c6b98c3bd25933143e63c07dc1a48b09ae3f`。
- マニフェスト digest `1c8e9dd5af7bbaa22c0a83d24258263cfff3e9e33ce652a07197107c225533e6`、照合済み報告 digest `9eb5d0894dd5603c8823c5d090d994f6d6f15ffb35a20bca5d3587d31cf0ac85`。
- `report.json` SHA-256 `98dc49a6188c1347800a72e6fde67147a2d52d1b30bfdffab484318f6c506364`。

#### screen · `edge_control` 46–60手 · 5→6

- 全体 54/2/44、55.0%（95%区間 51.0%〜59.0%）。独立確認へ進む。
- 標準 28/0/22、56.0%（50.0%〜64.0%）、候補黒 22/0/3、88.0%、候補白 6/0/19、24.0%。
- XOT 26/2/22、54.0%（50.0%〜60.0%）、候補黒 14/1/10、58.0%、候補白 12/1/12、50.0%。
- 全方式の候補黒 36/1/13、73.0%、候補白 18/1/31、37.0%。
- 基準の対象着手 740。特徴の観測/非ゼロ値/非ゼロ寄与は選択 740/707/707、全合法候補等 740/707/707。ノード計 7,003,967、1手最大 84,414。完了深さ別の着手数は 1=42、2=52、3=48、4=2249、5=48、6=51、7=49、8=51、9=49、10=51、11=49、12=51。
- 候補の対象着手 747。特徴の観測/非ゼロ値/非ゼロ寄与は選択 747/715/715、全合法候補等 747/715/715。ノード計 6,930,358、1手最大 84,414。完了深さ別の着手数は 1=45、2=48、3=52、4=2251、5=52、6=49、7=51、8=49、9=51、10=49、11=51、12=49。
- 変更例は 46手目、`tuning:standard:24`、b2→c1。同手例は 46手目、`tuning:standard:1`、a2→a2。失敗履歴 0件。
- 候補 SHA-256 `deb1740d0a388fe63218ef39c7ae2908ae8fad206a8dc35c7f6ded21b79885cf`。
- マニフェスト digest `89c64cd9a9934ff561da33e44228932059a93da91f72596ef1f47523333c2f3b`、照合済み報告 digest `2fa511e2c69e799fb2749d9489f8300d194b20fb91f7b8cdb8b6e252a2f27a3e`。
- `report.json` SHA-256 `183ba2f8a22a1c55eb2ba245d1a812d1bbec62ca8c2da36373627dc7682efe91`。

#### screen · `parity` 31–45手 · 15→12

- 全体 49/2/49、50.0%（95%区間 50.0%〜50.0%）。選定条件未達。
- 標準 25/0/25、50.0%（50.0%〜50.0%）、候補黒 22/0/3、88.0%、候補白 3/0/22、12.0%。
- XOT 24/2/24、50.0%（50.0%〜50.0%）、候補黒 13/1/11、54.0%、候補白 11/1/13、46.0%。
- 全方式の候補黒 35/1/14、71.0%、候補白 14/1/35、29.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/750/750、全合法候補等 750/750/750。ノード計 6,983,447、1手最大 92,011。完了深さ別の着手数は 1=44、2=50、3=50、4=2250、5=50、6=50、7=50、8=50、9=50、10=50、11=50、12=50。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/750/750、全合法候補等 750/750/750。ノード計 6,963,561、1手最大 84,414。完了深さ別の着手数は 1=44、2=50、3=50、4=2250、5=50、6=50、7=50、8=50、9=50、10=50、11=50、12=50。
- 変更例は 38手目、`tuning:xot:3`、f1→a8。同手例は 31手目、`tuning:standard:0`、d6→d6。失敗履歴 0件。
- 候補 SHA-256 `6e83fd4e19eccbb13aaf76fc75e507f081c6d05a86c99ac3757e983ac7bbb5a2`。
- マニフェスト digest `9bb95ae42877938bd9facba7464b0559f85c5080cc0cdab00178a27076e896ad`、照合済み報告 digest `eb6798dedcdc004ceb80fa37fa205e8af8e9ba100707e4d9418839cee3cac8dd`。
- `report.json` SHA-256 `0b8c479c9567ab57a08b9f9aebcd7f1bd477272deaa0c29e645f3d765578118e`。

#### screen · `parity` 31–45手 · 15→18

- 全体 50/2/48、51.0%（95%区間 50.0%〜53.0%）。独立確認へ進む。
- 標準 26/0/24、52.0%（50.0%〜56.0%）、候補黒 22/0/3、88.0%、候補白 4/0/21、16.0%。
- XOT 24/2/24、50.0%（50.0%〜50.0%）、候補黒 13/1/11、54.0%、候補白 11/1/13、46.0%。
- 全方式の候補黒 35/1/14、71.0%、候補白 15/1/34、31.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/750/750、全合法候補等 750/750/750。ノード計 6,972,774、1手最大 84,414。完了深さ別の着手数は 1=45、2=50、3=50、4=2247、5=53、6=48、7=53、8=49、9=51、10=49、11=50、12=50。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/750/750、全合法候補等 750/750/750。ノード計 7,055,506、1手最大 89,514。完了深さ別の着手数は 1=44、2=50、3=50、4=2253、5=47、6=52、7=47、8=51、9=49、10=51、11=50、12=50。
- 変更例は 31手目、`tuning:standard:14`、d7→b4。同手例は 31手目、`tuning:standard:0`、d6→d6。失敗履歴 0件。
- 候補 SHA-256 `7a52c302f461987b2ef1ad14974ba12a9d59e667187add92fb30e93600de5ab4`。
- マニフェスト digest `9cb3c12d5e5ff091a58ba64f38c12408e5c59fa0028d1142207d18a13933f4ef`、照合済み報告 digest `81f7b8dae005ce22a8c2bd73c8ea9b886daace481f9e743d6292a57753fac18b`。
- `report.json` SHA-256 `4a359225a66566b2cb6246cd82511ffb99a07c8040aca355d14e909b281a075b`。

#### 独立確認 · `mobility` 31–45手 · 10→12

- 全体 48/10/42、53.0%（95%区間 47.0%〜59.5%）。判定保留。
- 標準 23/5/22、51.0%（43.0%〜59.0%）、候補黒 19/2/4、80.0%、候補白 4/3/18、22.0%。
- XOT 25/5/20、55.0%（46.0%〜65.0%）、候補黒 13/2/10、56.0%、候補白 12/3/10、54.0%。
- 全方式の候補黒 32/4/14、68.0%、候補白 16/6/28、38.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/702/702、全合法候補等 750/702/702。ノード計 6,550,645、1手最大 70,002。完了深さ別の着手数は 1=48、2=47、3=50、4=2247、5=51、6=52、7=50、8=52、9=49、10=50、11=50、12=49。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/715/715、全合法候補等 750/715/715。ノード計 6,988,066、1手最大 75,346。完了深さ別の着手数は 1=45、2=52、3=50、4=2253、5=49、6=48、7=50、8=48、9=51、10=50、11=50、12=51。
- 変更例は 31手目、`coefficient-confirmation:standard:2`、a4→b1。同手例は 31手目、`coefficient-confirmation:standard:1`、g5→g5。失敗履歴 0件。
- 候補 SHA-256 `cf7564e1498e60712be5f301ce6f3419aec670ccde67b402c0a3e26ad38173dd`。
- マニフェスト digest `6b77f1ef700c65f38148bd9133d568cf8a692850c56ff4b8ee2fb955e4dc99a0`、照合済み報告 digest `88ef711544b59fb3d9094eb8df4e354186dcbc0f57cf66d75b946579a00fa50a`。
- `report.json` SHA-256 `b0ef79fae51221ccaff9d75d3e3c7c90130139ca15b1bf3880244d8933b30834`。

#### 独立確認 · `edge_control` 16–30手 · 5→6

- 全体 41/11/48、46.5%（95%区間 41.0%〜52.0%）。判定保留。
- 標準 19/6/25、44.0%（36.0%〜52.0%）、候補黒 16/4/5、72.0%、候補白 3/2/20、16.0%。
- XOT 22/5/23、49.0%（41.0%〜56.0%）、候補黒 12/3/10、54.0%、候補白 10/2/13、44.0%。
- 全方式の候補黒 28/7/15、63.0%、候補白 13/4/33、30.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/669/669、全合法候補等 750/669/669。ノード計 6,842,380、1手最大 75,346。完了深さ別の着手数は 1=50、2=49、3=53、4=2249、5=52、6=48、7=50、8=50、9=50、10=50、11=50、12=50。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/667/667、全合法候補等 750/667/667。ノード計 6,901,078、1手最大 75,346。完了深さ別の着手数は 1=45、2=51、3=47、4=2251、5=48、6=52、7=50、8=50、9=50、10=50、11=50、12=50。
- 変更例は 23手目、`coefficient-confirmation:standard:1`、d1→f8。同手例は 16手目、`coefficient-confirmation:standard:0`、f6→f6。失敗履歴 0件。
- 候補 SHA-256 `26f945b804bbce5bd4490776f6df30c0a43a94dfa966b9b8868df7eeb6dd6a6b`。
- マニフェスト digest `82e063068da6d8ab9e49fb15de8d3152b0d59a65d57378713fb48263240c7139`、照合済み報告 digest `4b0e7f24338b3a0e29f0c47e2f0acde64c31af27342459cc0d0742cbc0499024`。
- `report.json` SHA-256 `a78411f37c0cf7187fe7f35126eeb85a17c7573e36e90d8b6a202c8cc86910da`。

#### 独立確認 · `corner_control` 31–45手 · 100→80

- 全体 55/8/37、59.0%（95%区間 53.0%〜65.5%）。採用比較へ進む。
- 標準 27/4/19、58.0%（49.0%〜68.0%）、候補黒 21/1/3、86.0%、候補白 6/3/16、30.0%。
- XOT 28/4/18、60.0%（53.0%〜68.0%）、候補黒 15/2/8、64.0%、候補白 13/2/10、56.0%。
- 全方式の候補黒 36/3/11、75.0%、候補白 19/5/26、43.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/549/549、全合法候補等 750/549/549。ノード計 6,493,436、1手最大 66,251。完了深さ別の着手数は 1=47、2=50、3=54、4=2249、5=52、6=53、7=48、8=53、9=44、10=54、11=48、12=51。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/541/541、全合法候補等 750/541/541。ノード計 7,089,672、1手最大 90,120。完了深さ別の着手数は 1=45、2=48、3=46、4=2251、5=48、6=47、7=52、8=47、9=56、10=46、11=52、12=49。
- 変更例は 33手目、`coefficient-confirmation:standard:1`、h5→g6。同手例は 31手目、`coefficient-confirmation:standard:1`、g5→g5。失敗履歴 0件。
- 候補 SHA-256 `1ddffb7cd60fbc90e42d7c38a9df9bb5cc4523e8ea8bb8131fba3f479806323d`。
- マニフェスト digest `b6b347379ba80e35a30e9a17b03f8a47c95938eef61bbfa5d66bd5a1f17135ad`、照合済み報告 digest `a7bd76f0096bf3a5bafaac156ba34d0e466e952f9cc0b5993bfd4d32c0253b3a`。
- `report.json` SHA-256 `07adec3064a1e7f4f3f7f86f9883c5a08e227bc865a6ed4c902f422e12ebd26b`。

#### 独立確認 · `mobility` 46–60手 · 10→8

- 全体 44/7/49、47.5%（95%区間 43.0%〜51.5%）。判定保留。
- 標準 23/3/24、49.0%（42.0%〜56.0%）、候補黒 18/1/6、74.0%、候補白 5/2/18、24.0%。
- XOT 21/4/25、46.0%（40.0%〜50.0%）、候補黒 13/2/10、56.0%、候補白 8/2/15、36.0%。
- 全方式の候補黒 31/3/16、65.0%、候補白 13/4/33、30.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/649/649、全合法候補等 750/649/649。ノード計 6,797,081、1手最大 75,346。完了深さ別の着手数は 1=46、2=48、3=52、4=2250、5=52、6=50、7=50、8=51、9=50、10=50、11=51、12=50。
- 候補の対象着手 742。特徴の観測/非ゼロ値/非ゼロ寄与は選択 742/636/636、全合法候補等 742/636/636。ノード計 6,677,270、1手最大 75,346。完了深さ別の着手数は 1=46、2=52、3=48、4=2250、5=48、6=50、7=50、8=49、9=50、10=50、11=49、12=50。
- 変更例は 47手目、`coefficient-confirmation:standard:11`、b8→g7。同手例は 46手目、`coefficient-confirmation:standard:0`、h4→h4。失敗履歴 0件。
- 候補 SHA-256 `83b256e74d4f799d384e8cbe2801a2b7f93cccac6a8d9e26c68fdcedb3ca9b76`。
- マニフェスト digest `374bec250329994795ea09f0bde526ec9f99e7d6f8188633454cfdf51aea6a36`、照合済み報告 digest `74e12f824890e85ee84a5abf94f6d2046247090e3636c90851d1882a3ba7ee06`。
- `report.json` SHA-256 `48bdb85b4fad21bf8e90843c09b37786e45214f67573f0d498d741e04ea10f5d`。

#### 独立確認 · `mobility` 46–60手 · 10→12

- 全体 46/8/46、50.0%（95%区間 48.5%〜51.5%）。判定保留。
- 標準 23/4/23、50.0%（50.0%〜50.0%）、候補黒 19/2/4、80.0%、候補白 4/2/19、20.0%。
- XOT 23/4/23、50.0%（47.0%〜53.0%）、候補黒 15/3/7、66.0%、候補白 8/1/16、34.0%。
- 全方式の候補黒 34/5/11、73.0%、候補白 12/3/35、27.0%。
- 基準の対象着手 744。特徴の観測/非ゼロ値/非ゼロ寄与は選択 744/635/635、全合法候補等 744/635/635。ノード計 6,746,390、1手最大 75,346。完了深さ別の着手数は 1=46、2=48、3=50、4=2250、5=52、6=50、7=49、8=49、9=50、10=50、11=50、12=50。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/644/644、全合法候補等 750/644/644。ノード計 6,753,221、1手最大 75,346。完了深さ別の着手数は 1=48、2=52、3=50、4=2250、5=48、6=50、7=51、8=51、9=50、10=50、11=50、12=50。
- 変更例は 47手目、`coefficient-confirmation:standard:6`、f6→e7。同手例は 46手目、`coefficient-confirmation:standard:2`、h6→h6。失敗履歴 0件。
- 候補 SHA-256 `d570dd58a41551d70f7bcf62387ff844902c494294313e1e774f13fc2d6c0f15`。
- マニフェスト digest `c34564db425b8efd9cee6b93faaa6486b1122ffd8023bd05d9f41f8900109bdf`、照合済み報告 digest `1fc8fc86038799a79446dda7a5c477f1938dc9838a0a25a4aaf5e5560e88927b`。
- `report.json` SHA-256 `70a4ee7382ee1b34bc522b4d5b1d32210828d7e6dd2636865ecbb5d23180e691`。

#### 独立確認 · `stability` 31–45手 · 20→16

- 全体 46/8/46、50.0%（95%区間 50.0%〜50.0%）。判定保留。
- 標準 23/4/23、50.0%（50.0%〜50.0%）、候補黒 19/2/4、80.0%、候補白 4/2/19、20.0%。
- XOT 23/4/23、50.0%（50.0%〜50.0%）、候補黒 15/2/8、64.0%、候補白 8/2/15、36.0%。
- 全方式の候補黒 34/4/12、72.0%、候補白 12/4/34、28.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/68/68、全合法候補等 750/68/68。ノード計 6,729,843、1手最大 75,346。完了深さ別の着手数は 1=47、2=49、3=50、4=2251、5=50、6=51、7=49、8=51、9=50、10=50、11=50、12=50。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/68/68、全合法候補等 750/68/68。ノード計 6,777,899、1手最大 75,346。完了深さ別の着手数は 1=44、2=51、3=50、4=2249、5=50、6=49、7=51、8=49、9=50、10=50、11=50、12=50。
- 変更例は 40手目、`coefficient-confirmation:standard:7`、g8→b8。同手例は 31手目、`coefficient-confirmation:standard:0`、g4→g4。失敗履歴 0件。
- 候補 SHA-256 `379aaa7b3b45c94f9a00778cb43bf5b8b1c222ccd00cd617c0cd08228dae4a44`。
- マニフェスト digest `564d86090d3bfc90b90980c5e8c3351bfb1f06a6bb93952f1e8acebee9ccacac`、照合済み報告 digest `f25cc36eac23b69c3bed21f50dff36e8a022e10004884f2cff949c11f0ee46f7`。
- `report.json` SHA-256 `b1211f32cfa1cca817e3bbf4686cb00664a9cab3565a871cff8f98e6ed079730`。

#### 独立確認 · `edge_control` 46–60手 · 5→6

- 全体 45/8/47、49.0%（95%区間 47.0%〜50.0%）。判定保留。
- 標準 23/4/23、50.0%（50.0%〜50.0%）、候補黒 19/2/4、80.0%、候補白 4/2/19、20.0%。
- XOT 22/4/24、48.0%（44.0%〜50.0%）、候補黒 14/2/9、60.0%、候補白 8/2/15、36.0%。
- 全方式の候補黒 33/4/13、70.0%、候補白 12/4/34、28.0%。
- 基準の対象着手 752。特徴の観測/非ゼロ値/非ゼロ寄与は選択 752/706/706、全合法候補等 752/706/706。ノード計 6,710,491、1手最大 75,346。完了深さ別の着手数は 1=47、2=48、3=54、4=2250、5=52、6=50、7=50、8=50、9=51、10=50、11=51、12=49。
- 候補の対象着手 740。特徴の観測/非ゼロ値/非ゼロ寄与は選択 740/700/700、全合法候補等 740/700/700。ノード計 6,692,988、1手最大 75,346。完了深さ別の着手数は 1=45、2=52、3=46、4=2250、5=48、6=50、7=50、8=50、9=49、10=50、11=49、12=51。
- 変更例は 47手目、`coefficient-confirmation:standard:16`、g3→h3。同手例は 46手目、`coefficient-confirmation:standard:0`、h4→h4。失敗履歴 0件。
- 候補 SHA-256 `deb1740d0a388fe63218ef39c7ae2908ae8fad206a8dc35c7f6ded21b79885cf`。
- マニフェスト digest `64a44222c0763d422bd5c6d2101b70f5c6640c8f06fef5aff0a8b72c1abded02`、照合済み報告 digest `0e0f6bf65909a250f0d0a2212933229fdb565863ec8d6e130faca371a6c9f565`。
- `report.json` SHA-256 `952c957873e038c55886a949820bdb289cfce823198e072c08fb6e89a7011128`。

#### 独立確認 · `parity` 31–45手 · 15→18

- 全体 47/8/45、51.0%（95%区間 48.0%〜55.0%）。判定保留。
- 標準 23/4/23、50.0%（44.0%〜56.0%）、候補黒 18/2/5、76.0%、候補白 5/2/18、24.0%。
- XOT 24/4/22、52.0%（50.0%〜56.0%）、候補黒 15/2/8、64.0%、候補白 9/2/14、40.0%。
- 全方式の候補黒 33/4/13、70.0%、候補白 14/4/32、32.0%。
- 基準の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/750/750、全合法候補等 750/750/750。ノード計 6,720,264、1手最大 104,756。完了深さ別の着手数は 1=47、2=49、3=50、4=2249、5=50、6=50、7=51、8=50、9=50、10=50、11=51、12=50。
- 候補の対象着手 750。特徴の観測/非ゼロ値/非ゼロ寄与は選択 750/750/750、全合法候補等 750/750/750。ノード計 6,706,396、1手最大 75,346。完了深さ別の着手数は 1=46、2=51、3=50、4=2251、5=50、6=50、7=49、8=50、9=50、10=50、11=49、12=50。
- 変更例は 31手目、`coefficient-confirmation:standard:0`、g4→d2。同手例は 31手目、`coefficient-confirmation:standard:1`、g5→g5。失敗履歴 0件。
- 候補 SHA-256 `7a52c302f461987b2ef1ad14974ba12a9d59e667187add92fb30e93600de5ab4`。
- マニフェスト digest `d0a6695dab8043d4a2690c6cc50e3a767494ba010ec3f87e95535b45efadc841`、照合済み報告 digest `7084ca5e5a79e2c7ce7673359dc022085305edd1e2f4fa635991f76d26b75fbe`。
- `report.json` SHA-256 `5e09edd979218f62f67d46bcf0270b945a46fee41c570e4f108538c55de73aca`。
