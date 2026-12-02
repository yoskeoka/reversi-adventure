# cost-diagnostics feature でハッシュの出力がコンパイルできない

main の `4670a66` で `rtk cargo check -p reversi-ai --features cost-diagnostics` を実行すると、
`rust/reversi-ai/src/cost_diagnostics.rs:65` で E0277 が発生する。
`sha2` 0.11 の `finalize()` が返す配列には `LowerHex` がなく、`trace_sha256` の出力に
使う `format!("{:x}", ...)` をコンパイルできない。

0058 の PR #309 の Copilot レビューで検出され、同 PR と main で同じ失敗を確認した。
既定 feature の workspace Clippy、エンジンと AI のテスト、GDExtension ビルドは通過する。
修正時は digest の各バイトを小文字16進数に変換し、既存の64文字の `trace_sha256` と
同一入力に対する値を維持する。feature を有効にした検査で確認する。
