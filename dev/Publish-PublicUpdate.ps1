#requires -Version 5.1
[CmdletBinding(SupportsShouldProcess)]
param()
$ErrorActionPreference='Stop'
$repo='minimo162/pptx-voice-video'
$folder=Join-Path (Split-Path $PSScriptRoot) 'dist/public-update'
$asset='PptxVoiceVideo-app.zip'
$paths=@($asset,'manifest.json','SHA256SUMS.txt' | ForEach-Object {Join-Path $folder $_})
$info=Get-Content -LiteralPath $paths[1] -Raw -Encoding UTF8 | ConvertFrom-Json
$sha=[Security.Cryptography.SHA256]::Create()
try {
    $hashes=foreach($path in $paths[0,1]){
        [BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($path))).Replace('-','').ToLowerInvariant()
    }
} finally {$sha.Dispose()}
$expected=0,1 | ForEach-Object {$hashes[$_]+'  '+[IO.Path]::GetFileName($paths[$_])}
if($info.asset -cne $asset -or $info.size -ne (Get-Item -LiteralPath $paths[0]).Length -or
   $info.sha256 -cne $hashes[0] -or (Compare-Object $expected @(Get-Content -LiteralPath $paths[2]) -CaseSensitive)){
    throw 'Invalid public update package'
}
if($info.version -cnotmatch '\A[0-9]+\.[0-9]+\.[0-9]+\z'){throw 'Invalid release version'}
$tag="v$($info.version)"
if($PSCmdlet.ShouldProcess("$repo/$tag",'Publish update assets and mark release latest')){
    gh release view $tag --repo $repo --json tagName | Out-Null
    if($LASTEXITCODE -eq 0){
        gh release upload $tag @paths --repo $repo --clobber
        if($LASTEXITCODE){throw 'Upload failed'}
        gh release edit $tag --repo $repo --draft=false --prerelease=false --latest
    } else {
        gh release create $tag @paths --repo $repo --latest --notes $tag
    }
    if($LASTEXITCODE){throw 'Release operation failed'}
    $latest=gh api "repos/$repo/releases/latest" --jq .tag_name
    if($LASTEXITCODE -or $latest -cne $tag){throw 'Unexpected latest release'}
}
