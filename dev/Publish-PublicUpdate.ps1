#requires -Version 5.1
[CmdletBinding(SupportsShouldProcess)]
param()
$ErrorActionPreference='Stop'
$repo='minimo162/vpack'
$tag='pptx-voice-video'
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
function Get-LatestTag {
    $latest=gh api "repos/$repo/releases/latest" --jq .tag_name
    if($LASTEXITCODE -or !$latest -or $latest -cnotlike 'allin-*-public'){throw 'Unexpected latest release'}
    return $latest
}
$before=Get-LatestTag
gh release view $tag --repo $repo --json tagName | Out-Null
$exists=$LASTEXITCODE -eq 0
$operation=if($exists){'upload --clobber and edit --latest=false'}else{'create --latest=false --prerelease'}
try {
    if($PSCmdlet.ShouldProcess("$repo/$tag",$operation)){
        if($exists){
            gh release upload $tag @paths --repo $repo --clobber
            if($LASTEXITCODE){throw 'Upload failed'}
            gh release edit $tag --repo $repo --latest=false
        } else {
            gh release create $tag @paths --repo $repo --latest=false --prerelease --notes "v$($info.version)"
        }
        if($LASTEXITCODE){throw 'Release operation failed'}
    }
} finally {
    if((Get-LatestTag) -cne $before){throw 'Latest release changed'}
}
