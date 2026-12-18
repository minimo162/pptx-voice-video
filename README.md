# パワポ読み上げ動画

Windows x64、デスクトップ版 PowerPoint、Edge が必要です。ZIP を展開し、フォルダ内の「動画をつくる」（`動画をつくる.cmd`）をダブルクリックしてください。画面で .pptx を選び、「MP4動画を書き出す」を押すと、発表者ノートを読み上げる MP4 を原本の隣に保存できます。
起動に必要なファイルと辞書は `app/` にあります。フォルダごと保管してください。
文章や空行は PowerPoint のノート欄で修正し、上書き保存してから「今すぐ再読込」を押してください。
非表示スライドは飛ばし、ノートなしは無音で3秒、段落間の空行は0.7秒の間を入れます。全体よみかえは長い語を優先します。
動画の説明欄などに **VOICEVOX:冥鳴ひまり** と表記してください。

## 開発メモ

- Git から復元するときは、手元の配布 ZIP の `app/runtime/` を開発直下の `runtime/` に戻します。新規に揃える場合は [VOICEVOX CORE](https://github.com/VOICEVOX/voicevox_core/releases/tag/0.17.0) の 0.17.0 Windows x64 CPU 版、VOICEVOX ONNX Runtime、`open_jtalk_dic_utf_8-1.11/`、冥鳴ひまり `1.vvm`（style_id=14）と許諾文書を `dev/package.py` の一覧どおりに配置します。
- Windows PowerShell 5.1、.NET Framework 4.8、Python 3.10 以降で `.\dev\Build-Release.ps1` を実行します。`dist/` に `パワポ読み上げ動画.zip` と検証用の `パワポ読み上げ動画.zip.sha256` ができます。社内配布にはこの日本語名の ZIP を使い、GitHub Release には同じ内容を `PptxVoiceVideo.zip` として登録します。配布用の辞書は常に空です。
- テストには python-pptx と ffprobe が必要です。`.\tests\Test-Fast.ps1` を実行します。成功時にテスト用の展開先は削除されます。画面テストは Python の Playwright と Edge を用意し、`python -X utf8 tests/test_ui.py` で実行します。
