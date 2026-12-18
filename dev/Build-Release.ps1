#requires -Version 5.1
# Restore runtime/ from a trusted release or official VOICEVOX downloads:
# voicevox_core 0.17.0 Windows x64 CPU, VOICEVOX ONNX Runtime, Open JTalk
# and 冥鳴ひまり 1.vvm (style_id=14). See README.md.
$ErrorActionPreference='Stop'
Push-Location (Split-Path $PSScriptRoot)
try {
    $csc="$env:windir\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
    Copy-Item runtime/voicevox_onnxruntime.dll runtime/onnxruntime.dll -Force
    & $csc /nologo /codepage:65001 /optimize+ /platform:x64 /reference:System.Web.Extensions.dll /out:runtime\vv-tts.exe src\vv-tts.cs
    if ($LASTEXITCODE) {throw 'vv-tts compilation failed'}
    & $csc /nologo /codepage:65001 /optimize+ /target:library /reference:System.IO.Compression.dll /reference:System.IO.Compression.FileSystem.dll /reference:System.Web.Extensions.dll /out:runtime\Local.dll src\Local.cs
    if ($LASTEXITCODE) {throw 'Local compilation failed'}
    python -X utf8 dev/package.py
    if ($LASTEXITCODE) {throw 'Packaging failed'}
} finally {Pop-Location}
