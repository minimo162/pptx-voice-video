#requires -Version 5.1
$ErrorActionPreference='Stop'
Set-StrictMode -Version 2
$root=Split-Path $PSScriptRoot
python -X utf8 "$PSScriptRoot\test_package.py"
if($LASTEXITCODE){throw 'Package checks failed'}
function Get-SessionDirectories {
    Get-ChildItem -LiteralPath ([IO.Path]::GetTempPath()) -Directory -Filter 'pptx_vv_*' | ForEach-Object FullName
}
$priorDirs=@(Get-SessionDirectories)
$work=Join-Path $root ('out\'+[guid]::NewGuid())
[void][IO.Directory]::CreateDirectory($work)
$existing=@(Get-Process POWERPNT,vv-tts -ErrorAction SilentlyContinue)
$before=@($existing | ForEach-Object Id)
$powerPoints=@($existing | Where-Object ProcessName -eq 'POWERPNT')
try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory("$root\dist\PptxVoiceVideo.zip",$work)
    $ast=[Management.Automation.Language.Parser]::ParseFile("$work\app\Invoke-PptxVoiceVideo.ps1",[ref]$null,[ref]$null)
    foreach($name in 'Update-Notes','Convert-Yomi','Get-WavSeconds'){
        $fn=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name},$true)
        . ([scriptblock]::Create($fn.Extent.Text))
    }
    $state=@{rules=@(@{word='東京';reading='A'},@{word='東京都';reading='B'});slides=@(@{note='東京都と東京'})}
    Update-Notes
    if($state.slides[0].yomi.text -ne 'BとA' -or ($state.counts -join ',') -ne '1,1'){throw 'Longest match'}
    Write-Output 'PASS longest match'
    # The worker changes the shared console code page. Restore it before launching PowerShell.
    $inputEncoding=[Console]::InputEncoding
    $outputEncoding=[Console]::OutputEncoding
    try {
        python -X utf8 "$PSScriptRoot\check.py" $work
    } finally {
        [Console]::InputEncoding=$inputEncoding
        [Console]::OutputEncoding=$outputEncoding
    }
    if($LASTEXITCODE){throw 'Runtime checks failed'}
    if((Get-WavSeconds "$work\odd.wav") -ne 1){throw 'WAV padding'}
    Write-Output 'PASS WAV odd chunk 1s'
    $deck="$work\demo.pptx"
    $hash=(Get-FileHash $deck).Hash
    & "$work\動画をつくる.cmd" -NoUi -InputPptx $deck -OutputMp4 "$work\demo.mp4" -SpeedScale 1.1
    if($LASTEXITCODE -or (Get-FileHash $deck).Hash -ne $hash){throw 'Conversion or source integrity failed'}
    $media=ffprobe -v error -show_streams -show_format -of json "$work\demo.mp4" | ConvertFrom-Json
    if($LASTEXITCODE -or 'video' -notin $media.streams.codec_type -or 'audio' -notin $media.streams.codec_type -or [double]$media.format.duration -le 0){throw 'Bad MP4'}
    Write-Output "PASS MP4 audio/video $($media.format.duration)s SHA256 unchanged $hash"
} finally {
    for($i=0;$i -lt 30;$i++){
        $extra=@(Get-Process POWERPNT,vv-tts -ErrorAction SilentlyContinue | Where-Object Id -notin $before)
        if(!$extra.Count){break}
        Start-Sleep -Seconds 1
    }
    if($extra.Count){throw "Unexpected processes $($extra.Id)"}
    Write-Output 'PASS new PowerPoint/worker processes 0'
    $left=@(Get-SessionDirectories | Where-Object {$_ -notin $priorDirs})
    if($left.Count){throw "Session directories left: $left"}
    Write-Output 'PASS new pptx_vv_* directories 0'
}
foreach($process in $powerPoints){
    if($process.HasExited){throw "Existing PowerPoint exited: $($process.Id)"}
    Write-Output "PASS existing PowerPoint PID $($process.Id) preserved"
}
if((Resolve-Path -LiteralPath $work).ProviderPath -ne (Join-Path $root "out\$([guid](Split-Path $work -Leaf))")){throw 'Unexpected work path'}
Remove-Item -LiteralPath $work -Recurse -Force
