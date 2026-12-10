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
