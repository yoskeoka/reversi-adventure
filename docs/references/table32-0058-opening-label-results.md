# table32 固定序盤ラベルの全件検証（0058）

固定序盤コーパスの phase 0–9 に含まれる D4 正規化済みの 514,097 局面を
Egaroucid for Console 7.8.1 の level 21 で採点した。結果は各局面の手番側から
見た石差の探索推定値で、終局の石差は winner-empty-v1 規約に従う。

## 探索設定と来歴

| 項目 | 設定 |
| --- | --- |
| 探索 | Console solve、level 21 |
| 定跡と評価ファイル | 定跡不使用、評価ファイルの上書きなし |
| スレッド数とハッシュレベル | 1、25 |
| バッチ設定 | 最大 64 局面、タイムアウト 1,800 秒 |
| 視点と単位 | 手番側、石差 |
| スコア規約 | winner-empty-v1 |

実行バイナリ、ソースアーカイブ、リソースと実行時レシートの識別情報は
保存先の `manifest.json` に記録してある。

| 成果物 | ファイルの SHA-256 |
| --- | --- |
| コーパス manifest | `37230249461972b00db141cd43315141d0248bc32ab08185b0d2ec27c3abb652` |
| ラベル manifest | `4a5c85581b88ace7ca42a8cc30006ae20d613e3a9c538a99da60769870e31e0d` |
| 校正 | `8016cf1c1a9df85d6c8bb80ed576525f836b85deaa29bae417a67454c9340b8a` |

## 保存と再検証

`data/table32-opening-labels/labels-v7.8.1-level21/` に、manifest、校正、
8,039 件の gzip 圧縮バッチと `SHA256SUMS` を保存した。既存のバッチには
スコアと再検証に使う Console 生出力が含まれる。SHA-256 一覧を含む保存物は
18,580,748 バイト。原本と保存先の各ファイルの SHA-256 を照合した。

チェックアウトしたリポジトリのルートから次のコマンドで保存内容を検証できる。
manifest 内の絶対パスは実行時の来歴であり、オフライン検証には取得元の環境や
Egaroucid のインストールは不要。

```bash
(
    cd data/table32-opening-labels/labels-v7.8.1-level21 &&
    sha256sum --check --quiet SHA256SUMS
)
bash tools/reversi-ai-training/run-table32-labels.sh \
    "$PWD/data/table32-opening-labels" verify --complete
```

## 全件検証の結果

元の運用ディレクトリと保存先で `verify --complete` が成功した。
両方の出力は全 phase の件数と digest を含めて一致した。

| Phase | 期待件数 | 検証済み件数 |
| ---: | ---: | ---: |
| 0 | 1 | 1 |
| 1 | 1 | 1 |
| 2 | 3 | 3 |
| 3 | 14 | 14 |
| 4 | 60 | 60 |
| 5 | 322 | 322 |
| 6 | 1,773 | 1,773 |
| 7 | 10,649 | 10,649 |
| 8 | 67,245 | 67,245 |
| 9 | 434,029 | 434,029 |
| 合計 | 514,097 | 514,097 |

検証出力の `manifest_digest` は
`b61973726928dfae3aa210c114e25ae768f2bc9bcf1ff36d001503e0e466900a`、
`calibration_digest` は
`b98b418417454aba5036f558662297e282773ff9f898edd84f80e71c7ad4e999`。
