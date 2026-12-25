# ww create が更新前のmainから開始した

2026-10-02、workspace rootから `rtk ww create --repo reversi-adventure feat/reversi-ai-exact-threshold-reuse-assessment` を実行した。
`ww version 0.5.4`。実行pathは `/home/linuxbrew/.linuxbrew/bin/ww`。
`ww cd` は期待するworktree pathを返した。

期待: 最新mainから実行branchを作る。実際: HEADは `8c7b5e1` で、GitHubでは依存0039のPR #248とPR #250が既にmergedだった。
stdoutは通常の `Created worktree at ...` で、古いmainを使った警告はなかった。

実行対象: `yoskeoka/reversi-adventure`。cwd: `/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace`。
変更前に作成worktreeで `rtk git fetch origin`、`rtk git rebase origin/main` を実行して回復した。
worktree/branch作成のraw Git fallbackは使っていない。影響は前提実装が欠けた状態から開始したこと。
0041の実装とは別件であり、wwのbase更新方針と期待するworkspace起動手順を確認する。

2026-10-06にも同じversion/path/cwdで再現した。
`rtk ww create --repo reversi-adventure fix/reversi-ai-exact-cache-correctness`
は通常の作成stdoutを返したが、0043の計画が存在しなかった。
期待はmerged PR #252を含む最新main。`rtk git fetch origin` と作成worktreeでの
`rtk git rebase origin/main` により `2151791` へ更新して回復した。
raw Gitによるbranch/worktree作成は行っていない。影響は計画を読む前の追加同期のみ。

2026-10-08の0047開始でも同じversion/path/cwdで再現した。
`rtk ww create --repo reversi-adventure fix/reversi-ai-winner-empty-score`
は成功したが、ローカルmainが未更新で0047の計画が存在しなかった。
期待は0046実装PR #257と計画PR #258のmerged mainを含む開始点。
`rtk ww cd --repo reversi-adventure fix/reversi-ai-winner-empty-score` は作成pathを返した。
変更前に `rtk git fetch origin` と作成worktreeで `rtk git rebase origin/main`
を行い、`d6a858912078e5802d2f90bd6f3d4e54fcbb2dd6`へ更新して回復した。
作成のraw Git代替は用いていない。影響は実装前の同期と計画再読込のみ。本issueは未解決として残す。

2026-12-09、対象リポジトリ直下
`/home/yoske/src/github.com/yoskeoka/vibe-coding-workspace/reversi-adventure` で
`ww create plan/strategic-genetic-optimization` を実行した。対象は
`yoskeoka/reversi-adventure`。実行ファイルは `/home/linuxbrew/.linuxbrew/bin/ww`、
version 0.5.5。作成成功を示す `Created worktree at ...` が出力された。
期待した基点は 0066 実装 PR #360 を含む `d838a6a`、実際はローカルの
`main` と同じ `3bd13e0` だった。`git fetch origin main` の後、
`ww cd plan/strategic-genetic-optimization` が返した新規 worktree を
`git merge --ff-only origin/main` で `d838a6a` に更新してから計画を編集した。
raw Git による worktree・branch 作成は行わず、作業への影響は基点の再同期のみ。

2026-12-26、workspace root で `ww create --repo reversi-adventure plan/table32-phase10-scoring`
を実行した。実行ファイルは `/home/linuxbrew/.linuxbrew/bin/ww`、version 0.6.3。
通常の成功出力 `Created worktree at ... (branch: plan/table32-phase10-scoring)` を返したが、
期待した PR #394 を含む `c82d2fa` に対し、作成時の基点は更新前の `72ac299` だった。
`ww cd plan/table32-phase10-scoring` で入った先で `git fetch origin main` と
`git merge --ff-only origin/main` を実行し、計画編集前に `c82d2fa` に更新した。
作成の raw Git 代替は用いず、影響は基点の再同期のみ。
