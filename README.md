# PptxVoiceVideo

Windows x64、デスクトップ版 PowerPoint、Edge が必要です。ZIP を展開し、`動画をつくる.cmd` から .pptx を選ぶと、発表者ノートを読み上げる MP4 を原本の隣に保存できます。
非表示スライドは飛ばし、ノートなしは無音で3秒、段落間の空行は0.7秒の間を入れます。全体よみかえは長い語を優先します。
動画の説明欄などに **VOICEVOX:冥鳴ひまり** と表記してください。

## 開発メモ

- Git から復元するときは、手元の配布 ZIP から `runtime/` を戻します。新規に揃える場合は [VOICEVOX CORE](https://github.com/VOICEVOX/voicevox_core/releases/tag/0.17.0) の 0.17.0 Windows x64 CPU 版、VOICEVOX ONNX Runtime、`open_jtalk_dic_utf_8-1.11/`、冥鳴ひまり `1.vvm`（style_id=14）と許諾文書を `dev/package.py` の一覧どおりに配置します。
- Windows PowerShell 5.1、.NET Framework 4.8、Python 3.10 以降で `.\dev\Build-Release.ps1` を実行します。`dist/` に通常版と版番号付きの ZIP、通常版の SHA-256 ができます。配布用の辞書は常に空です。
- テストには python-pptx と ffprobe が必要です。PowerPoint を閉じて `.\tests\Test-Fast.ps1` を実行します。展開先の `out/` に合成した原本と動画が残ります。
