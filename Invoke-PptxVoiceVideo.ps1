#requires -Version 5.1
param(
    [Parameter(Position=0)][string]$InputPptx,
    [string]$OutputMp4,
    [switch]$NoUi,
    [switch]$NoBrowser,
    [switch]$Launch,
    [ValidateSet(0.9,1,1.1,1.2)][double]$SpeedScale=1
)
$AppVersion='0.0.3'
$RuntimeEpoch=1
$ErrorActionPreference = 'Stop'

function Get-WavSeconds([string]$Path) {
    $reader = [IO.BinaryReader]::new([IO.File]::OpenRead($Path))
    try {
        if ($reader.ReadUInt32() -ne 0x46464952) { throw 'RIFF ヘッダーがありません。' }
        $limit = 8L + $reader.ReadUInt32()
        if ($reader.ReadUInt32() -ne 0x45564157 -or $limit -gt $reader.BaseStream.Length) {
            throw 'WAVE ヘッダーまたはサイズが不正です。'
        }
        $rate = $size = 0
        while ($reader.BaseStream.Position + 8 -le $limit) {
            $id = [Text.Encoding]::ASCII.GetString($reader.ReadBytes(4))
            $length = $reader.ReadUInt32()
            $end = $reader.BaseStream.Position + $length
            if ($end -gt $limit) { throw "WAV チャンクが途中で終了しています ($id)" }
            if ($id -ceq 'fmt ') {
                if ($length -lt 16) { throw 'fmt チャンクが短すぎます。' }
                $reader.BaseStream.Position += 8
                $rate = $reader.ReadUInt32()
            } elseif ($id -ceq 'data') {
                $size = $length
            }
            $reader.BaseStream.Position = $end + ($length % 2)
        }
        if (!$rate -or !$size) { throw 'WAV の ByteRate または data がありません。' }
        return $size / [double]$rate
    } finally {
        $reader.Dispose()
    }
}

function Get-SpeakerNotes($Slide) {
    if (!$Slide.HasNotesPage) { return '' }
    foreach ($shape in $Slide.NotesPage.Shapes.Placeholders) {
        if ($shape.HasTextFrame -and $shape.PlaceholderFormat.Type -eq 2) {
            return ($shape.TextFrame.TextRange.Text -replace '\r\n?|\x0b', "`n").Trim()
        }
    }
    return ''
}

function Set-SlideTiming($Slide, $wav, $visibleNumber) {
    $index = $Slide.SlideIndex
    $sequence = $Slide.TimeLine.MainSequence
    $original = @(for ($i = 1; $i -le $sequence.Count; $i++) { $sequence.Item($i) })
    $wavSeconds = 0.0
    if ($wav) {
        $wavSeconds = Get-WavSeconds $wav
        $media = $Slide.Shapes.AddMediaObject2($wav, 0, -1, -20, -20, 10, 10)
        # PlayOnEntry の直接設定は既存のフェードを変更する。再生効果を先頭に置く。
        $media.Left = -100
        $media.Top = 0
        $play = $sequence.AddEffect($media, 83, 0, 2, 1)
        $play.Timing.TriggerType = 2
        # CreateVideo のスライド境界で生じる音声の先行を1フレーム分補正する。
        $play.Timing.TriggerDelayTime = 0
        if($visibleNumber -gt 1){$play.Timing.TriggerDelayTime = [single](1.0/30.0)}
    }

    # 音声の終了を待たず、元のアニメーションだけで終了時刻を求める。
    $animation = $groupStart = 0.0
    for ($i = 0; $i -lt $original.Count; $i++) {
        $timing = $original[$i].Timing
        # AfterPrevious は長い音声の終了も待つため、開始時刻を絶対秒で指定する。
        if ($i -gt 0 -and $timing.TriggerType -in 1,3) { $groupStart = $animation }
        $start = $groupStart + $timing.TriggerDelayTime
        $timing.TriggerType = 2
        $timing.TriggerDelayTime = [single]$start
        $animation = [Math]::Max($animation, ($start + $timing.Duration))
    }
    $advance = if ($wav) { [Math]::Max(($wavSeconds + 0.8), ($animation + 0.5)) } else { 3 }
    $transition = $Slide.SlideShowTransition
    $transition.AdvanceOnClick = 0
    $transition.AdvanceOnTime = -1
    $transition.AdvanceTime = [single]$advance
    Write-Host ('Slide {0} wav={1:F3}s animation={2:F3}s AdvanceTime={3:F3}s' -f $index,$wavSeconds,$animation,$advance)
}


function Publish-State([string]$message) {
    $state.message=$message
    $session.Publish((ConvertTo-Json -InputObject $state -Depth 10 -Compress))
}

function Read-Rules($items) {
    $seen=[Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    foreach($item in $items) {
        if ($item.word -isnot [string] -or $item.reading -isnot [string] -or
            !$item.word.Trim() -or !$item.reading.Trim() -or $item.word -match '[\r\n]' -or
            $item.reading -match '[\r\n]' -or !$seen.Add($item.word.Trim())) {
            throw '辞書の空欄・改行・重複を直してください。'
        }
        [pscustomobject]@{word=$item.word.Trim();reading=$item.reading.Trim()}
    }
}

function Convert-Yomi([string]$note,$rules,$counts) {
    $pieces=[Collections.Generic.List[object]]::new()
    $spoken=[Text.StringBuilder]::new()
    $offset=0
    $matched=0
    while($offset -lt $note.Length) {
        $next=$note.Length
        $hit=$null
        foreach($rule in $rules) {
            $pos=$note.IndexOf($rule.word,$offset,[StringComparison]::Ordinal)
            if($pos -ge 0 -and $pos -lt $next) {
                $hit=$rule
                $next=$pos
            }
        }
        if($next -gt $offset) {
            $plain=$note.Substring($offset,$next-$offset)
            $pieces.Add(@{text=$plain})
            [void]$spoken.Append($plain)
        }
        if(!$hit){break}
        $pieces.Add(@{text=$hit.word;reading=$hit.reading})
        [void]$spoken.Append($hit.reading)
        $counts[$hit.word]++
        $matched++
        $offset=$next+$hit.word.Length
    }
    return @{text=$spoken.ToString();pieces=$pieces.ToArray();hits=$matched}
}

function Update-Notes {
    $counts=[Collections.Generic.Dictionary[string,int]]::new([StringComparer]::Ordinal)
    foreach($item in $state.rules){$counts[$item.word]=0}
    $sorted=@($state.rules | Sort-Object {$_.word.Length} -Descending)
    foreach($row in $state.slides){$row.yomi=Convert-Yomi $row.note $sorted $counts}
    $state.counts=@(foreach($item in $state.rules){$counts[$item.word]})
    $state.audio=''
}

function Get-Speech($row) {
    $text=$row.yomi.text
    if(!$text){return}
    $key=ConvertTo-Json -Compress -InputObject @($text,$state.speed,$pause,$speaker)
    $sha=[Security.Cryptography.SHA256]::Create()
    try {$hash=[BitConverter]::ToString($sha.ComputeHash($utf.GetBytes($key))).Replace('-','').ToLowerInvariant()}
    finally {$sha.Dispose()}
    $wav=Join-Path $directory "$hash.wav"
    if($cache.ContainsKey($hash)){return $wav}
    $timer=[Diagnostics.Stopwatch]::StartNew()
    if(!$script:voice -or $script:voice.HasExited) {
        $info=[Diagnostics.ProcessStartInfo]::new((Join-Path $PSScriptRoot 'runtime\vv-tts.exe'),'--worker')
        $info.UseShellExecute=$false
        $info.CreateNoWindow=$true
        $info.RedirectStandardInput=$info.RedirectStandardOutput=$true
        $info.StandardOutputEncoding=$utf
        $info.RedirectStandardError=$true
        $info.StandardErrorEncoding=$utf
        $script:voice=$session.Start($info)
        $script:voiceError=$script:voice.StandardError.ReadToEndAsync()
    }
    $state.syntheses++
    $request=@{id=$hash;text=$text;speed=$state.speed;pause=$pause;out=$wav}
    $data=$utf.GetBytes((ConvertTo-Json $request -Compress)+[char]10)
    $pipe=$script:voice.StandardInput.BaseStream
    try {
        $pipe.Write($data,0,$data.Length)
        $pipe.Flush()
        while($true) {
            $task=$script:voice.StandardOutput.ReadLineAsync()
            while(!$task.Wait(250)) {
                if($script:voice.HasExited){throw '音声エンジンが終了しました。'}
                if(!$NoUi -and $session.Expired){throw '画面との接続が切れました。'}
            }
            $line=$task.Result
            if($null -eq $line){throw '音声エンジンの出力が途切れました。'}
            if(!$line.StartsWith('VVJSON:',[StringComparison]::Ordinal)){continue}
            $reply=ConvertFrom-Json -InputObject $line.Substring(7)
            if($reply.id -cne $hash){throw '音声の応答 ID が一致しません。起動し直してください。'}
            break
        }
    } catch {
        if(!$script:voice.HasExited -and !$script:voice.WaitForExit(250)){$script:voice.Kill()}
        if($script:voice.WaitForExit(1500)){
            $detail=if($script:voiceError.Wait(500)){$script:voiceError.Result}
            throw "$($_.Exception.Message) 音声エンジン終了コード $($script:voice.ExitCode) $detail"
        }
        throw
    }
    if(!$reply.ok){throw "音声合成に失敗しました。$($reply.error) ノートを確認してください。"}
    $duration=Get-WavSeconds $wav
    $cache[$hash]=$duration
    $state.lastSpeech=@{seconds=$duration;elapsed=$timer.Elapsed.TotalSeconds;pid=$script:voice.Id;id=$row.id}
    Write-Host "Slide $($row.id) speed=$($state.speed) wav=$duration syntheses=$($state.syntheses)"
    return $wav
}

function Get-Stamp($path) {
    $file=[IO.FileInfo]::new($path)
    if(!$file.Exists){return 'missing'}
    return "$($file.LastWriteTimeUtc.Ticks)-$($file.Length)"
}

function Select-Deck {
    [void][Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms')
    $owner=if($browser){[PickerOwner]::new($browser)}else{[Windows.Forms.Form]::new()}
    $picker=[Windows.Forms.OpenFileDialog]::new()
    try {
        if(!$browser){
            $owner.TopMost=$true
            $owner.ShowInTaskbar=$false
            $owner.Opacity=0
            $owner.Show()
            $owner.Activate()
        }
        $timer=[Windows.Forms.Timer]::new()
        $timer.Interval=1000
        $timer.Add_Tick({if($session.Expired){[Windows.Forms.Application]::ExitThread()}})
        $timer.Start()
        $picker.Filter='PowerPoint (*.pptx)|*.pptx'
        if($picker.ShowDialog($owner) -eq 'OK'){return $picker.FileName}
    } finally {if($timer){$timer.Dispose()};$picker.Dispose();if(!$browser){$owner.Dispose()}}
}

function Invoke-Deck([string]$path,[bool]$export) {
    if([IO.Path]::GetExtension($path) -ine '.pptx'){throw 'PowerPoint ファイル（.pptx）を選択してください。'}
    $stamp=Get-Stamp $path
    if($stamp -eq 'missing'){throw 'ファイルが見つかりません。選び直してください。'}
    if($export -and $stamp -ne $script:loadedStamp){throw '資料が更新されました。再読込してください。'}
    $version=[guid]::NewGuid().ToString('N')
    $work=Join-Path $directory "$version.pptx"
    $powerPoint=$presentation=$null
    $rows=[Collections.Generic.List[object]]::new()
    $number=0
    $output=[IO.Path]::ChangeExtension($path,'.mp4')
    if($OutputMp4){$output=$OutputMp4}
    if(!$NoUi -and !$OutputMp4){
        $suffix=1
        while([IO.File]::Exists($output)){
            $output=[IO.Path]::ChangeExtension($path,[NullString]::Value)+" ($suffix).mp4"
            $suffix++
        }
    }
    if($export -and [IO.Path]::GetExtension($output) -ine '.mp4'){throw '出力先には .mp4 を指定してください。'}
    Publish-State $(if($export){'音声準備中…'}else{'読み込んでいます…'})
try {
    $stream = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite')
    try {
        $copy = [IO.File]::Create($work)
        try { $stream.CopyTo($copy) } finally { $copy.Dispose() }
    } finally {
        $stream.Dispose()
    }
    if($stamp -ne (Get-Stamp $path)){throw '保存中です。もう一度読み込んでください。'}
    Unblock-File -LiteralPath $work

    $wasRunning = [bool](Get-Process -Name POWERPNT -ErrorAction SilentlyContinue)
    $powerPoint = New-Object -ComObject PowerPoint.Application
    if (!$powerPoint.Visible) { $powerPoint.Visible = -1 }
    $presentation = $powerPoint.Presentations.Open($work, 0, 0, -1)
    if ($presentation.Windows.Count -ge 1) { $presentation.Windows.Item(1).WindowState = 2 }
    $firstVisible = $true
    foreach ($slide in $presentation.Slides) {
        if ($slide.SlideShowTransition.Hidden) { continue }
        $number++
        $slideId=[int]$slide.SlideID
        if(!$export) {
            $png="$version-$slideId.png"
            $slide.Export((Join-Path $directory $png),'PNG',640)
            $rows.Add(@{id=$slideId;note=(Get-SpeakerNotes $slide);png=$png})
            Publish-State "読み込んでいます… ($number 枚)"
            continue
        }
        $row=$state.slides[$number-1]
        if($row.id -ne $slideId -or $row.note -cne (Get-SpeakerNotes $slide)){throw '資料が変わりました。再読込してください。'}
        Publish-State "音声準備中 ($number/$($state.slides.Count))…"
        if ($firstVisible) {
            $page = $presentation.PageSetup
            $box = $slide.Shapes.AddTextbox(1, ($page.SlideWidth - 200), ($page.SlideHeight - 26), 194, 22)
            $range = $box.TextFrame.TextRange
            $range.Text = 'VOICEVOX:冥鳴ひまり'
            $range.Font.Size = 11
            $range.Font.Color.RGB = 0x493624
            $box.Fill.Solid()
            $box.Fill.ForeColor.RGB = 0xFFFFFF
            $box.Fill.Transparency = 0.12
            $box.Line.Visible = 0
            $box.Width = 138
            $box.Left = $page.SlideWidth - 146
            $range.ParagraphFormat.Alignment = 3
            $firstVisible = $false
        }
        $wav=Get-Speech $row
        Set-SlideTiming $slide $wav $number
    }
    if(!$number){throw '表示スライドがありません。パワポで非表示を解除してください。'}
    if(!$export) {
        $script:source=$path
        $script:loadedStamp=$stamp
        $state.changed=$false
        $state.output=$output
        $state.name=[IO.Path]::GetFileName($path)
        $state.slides=$rows.ToArray()
        $state.version=$version
        Update-Notes
        return
    }
    if($number -ne $state.slides.Count){throw '枚数が変わりました。再読込してください。'}
    $video=Join-Path $directory "$version.mp4"
    Publish-State '動画書き出し中 (0秒)…'
    $presentation.CreateVideo($video, $true, 3, 1080, 30, 90)
    do {
        Start-Sleep -Seconds 1
        $status = [int]$presentation.CreateVideoStatus
        Publish-State ("動画書き出し中 ({0:F0}秒)…" -f $watch.Elapsed.TotalSeconds)
    } while ($status -in 1,2)
    if ($status -eq 4) { throw 'PowerPoint の動画書き出しに失敗しました。' }
    if ($status -ne 3) { throw "CreateVideoStatus=$status" }
    Move-Item -LiteralPath $video -Destination $output -Force:$NoUi
    $state.output=$output
    $script:exported=$output
    Write-Host "MP4: $output"
} finally {
    try {
        if ($null -ne $presentation) {
            try {
                $presentation.Saved = -1
                $presentation.Close()
            } finally {
                [void][Runtime.InteropServices.Marshal]::ReleaseComObject($presentation)
            }
        }
    } finally {
        if ($null -ne $powerPoint) {
                try {
                    if (!$wasRunning -and $powerPoint.Presentations.Count -eq 0) {
                        $powerPoint.Quit()
                    }
                } finally {
                    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($powerPoint)
                }
            }

        if([IO.File]::Exists($work)){[IO.File]::Delete($work)}
    }
}
}

function New-AppStartInfo($arguments) {
    $start=[Diagnostics.ProcessStartInfo]::new((Join-Path $PSHOME 'powershell.exe'))
    $start.UseShellExecute=$false
    $start.CreateNoWindow=$true
    $start.Arguments='-STA -NoProfile -ExecutionPolicy Bypass -File "'+$PSCommandPath+'" '+$arguments
    return $start
}

function Install-Update {
    if(!$update -or !$update.Compatible){throw '更新できません。配布元の ZIP を確認してください。'}
    Publish-State '更新しています…'
    $stage=Join-Path $PSScriptRoot ('_update_'+[guid]::NewGuid())
    try {
        $update.Download($stage)
        Get-ChildItem -LiteralPath $stage -Recurse -File | Unblock-File
        if($script:voice){
            if(!$script:voice.HasExited){
                $script:voice.StandardInput.Close()
                if(!$script:voice.WaitForExit(3000)){
                    $script:voice.Kill()
                    if(!$script:voice.WaitForExit(3000)){throw '音声エンジンを終了できませんでした。'}
                }
            }
            $script:voice.Dispose()
            $script:voice=$null
        }
        $restart=$null
        if(!$NoBrowser){
            $arguments=if($script:source){'-InputPptx "'+$script:source+'"'}else{''}
            $restart=New-AppStartInfo $arguments
        }
        [AppUpdate]::Apply($PSScriptRoot,$stage,$restart)
        $command.CloseAfterReply=$true
        if($NoBrowser){Write-Output "UPDATED $($update.Release)"}
    } catch {
        $cause=$_.Exception
        while($cause -is [Management.Automation.MethodInvocationException]){$cause=$cause.InnerException}
        if($cause -is [AppUpdate+RollbackException]){throw $cause.Message}
        if($cause -is [AggregateException]){throw '復元できませんでした。_backup を確認してください。'}
        throw '更新できませんでした。もう一度お試しください。'
    } finally {
        [AppUpdate]::Clean($stage)
    }
}

function Invoke-Action($route,$body) {
    $state.busy=$true
    $state.error=''
    $watch=[Diagnostics.Stopwatch]::StartNew()
    $message=''
    try {
        switch($route) {
            update {Install-Update}
            open {
                $file=Select-Deck
                if($file){Invoke-Deck $file $false}
            }
            load {Invoke-Deck $script:source $false}
            reveal {
                if(!$script:exported -or ![IO.File]::Exists($script:exported)){throw '動画が見つかりません。もう一度書き出してください。'}
                if(![ShellReveal]::Select($script:exported)){
                    Write-Host 'Shell selection failed, using explorer /select'
                    Start-Process -FilePath explorer.exe -ArgumentList ('/select,"'+$script:exported+'"')
                }
                if(![ShellReveal]::ActivateSelection($script:exported)){
                    throw '動画を選択したフォルダを前面に表示できませんでした。'
                }
            }
            dict {
                if($body.rules -isnot [array]){throw '辞書の形式を確認してください。'}
                $rules=@(Read-Rules $body.rules)
                $tmp="$dictionary.$([guid]::NewGuid()).tmp"
                try {
                    [IO.File]::WriteAllText($tmp,(ConvertTo-Json -InputObject $rules -Compress),$utf)
                    [IO.File]::Replace($tmp,$dictionary,[NullString]::Value)
                } finally {if([IO.File]::Exists($tmp)){[IO.File]::Delete($tmp)}}
                $state.rules=$rules
                Update-Notes
                $message='辞書を保存しました'
            }
            {$_ -in 'audio','export'} {
                if(!$state.slides.Count){throw 'パワポを選択してください。'}
                if($body.speed -notin @(0.9,1,1.1,1.2)){throw '話速を選び直してください。'}
                $state.speed=[double]$body.speed
                $state.audio=''
                if($route -eq 'audio') {
                    $row=$state.slides | Where-Object {$_.id -eq $body.id}
                    if(!$row.yomi.text){throw 'ノートが空です。パワポに入力して再読込してください。'}
                    Publish-State '音声を作成中…'
                    $state.audio=[IO.Path]::GetFileName((Get-Speech $row))
                    $message='試聴できます'
                } else {
                    Invoke-Deck $script:source $true
                    $message=('書き出しました（{0:F1} 秒） ' -f $watch.Elapsed.TotalSeconds)+$state.output
                }
            }
        }
    } catch {
        if($NoUi){throw}
        $state.error=$_.Exception.Message
        if($route -ne 'update' -and $state.error -notmatch 'ください'){
            $state.error+=if($route -eq 'audio'){'　ノートを確認して再試行してください。'}else{'　入力と保存先を確認して再試行してください。'}
        }
    } finally {
        $state.busy=$false
        Publish-State $message
    }
}

try {
if($Launch -and !$NoUi -and !$NoBrowser){
    # Windows Terminal may ignore WindowStyle Hidden on a newly created console.
    $argv=[Environment]::GetCommandLineArgs()
    $offset=[Array]::IndexOf($argv,'-Launch')
    $extra=foreach($arg in ($argv | Select-Object -Skip ($offset+1))){
        '"' + ($arg -replace '(\\+)$','$1$1') + '"'
    }
    $start=New-AppStartInfo ($extra -join ' ')
    [Diagnostics.Process]::Start($start).Dispose()
    return
}
$browser=$null
$browserReady=$false
$session=$null
Get-ChildItem -LiteralPath $PSScriptRoot -File | Where-Object Name -in 'Invoke-PptxVoiceVideo.ps1','動画をつくる.cmd','dictionary.json','index.html' | Unblock-File -ErrorAction SilentlyContinue
Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'runtime') -Recurse -File | Unblock-File -ErrorAction SilentlyContinue
[void][Reflection.Assembly]::Load([IO.File]::ReadAllBytes((Join-Path $PSScriptRoot 'runtime\Local.dll')))
$utf=[Text.UTF8Encoding]::new($false)
$dictionary=Join-Path $PSScriptRoot 'dictionary.json'
if(![IO.File]::Exists($dictionary)){[IO.File]::WriteAllText($dictionary,'[]',$utf)}
$rulesJson=[IO.File]::ReadAllText($dictionary,$utf)
if(!$rulesJson.TrimStart().StartsWith('[')){throw 'dictionary.json の配列を確認してください。'}
$rules=@(Read-Rules (ConvertFrom-Json -InputObject $rulesJson))
$script:source=$null
if($InputPptx){$script:source=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($InputPptx)}
if($OutputMp4){$OutputMp4=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputMp4)}
if($NoUi -and !$script:source){throw '-InputPptx が必要です。'}
$state=@{name='';slides=@();rules=$rules;counts=@();speed=$SpeedScale;syntheses=0;busy=$false;changed=$false;error='';version='';output=''}
$pause=0.7
$speaker=14
$cache=@{}
$script:voice=$null
$script:exported=$null
$cutoff=[DateTime]::UtcNow.AddMinutes(-10)
Get-ChildItem -LiteralPath ([IO.Path]::GetTempPath()) -Directory -Filter 'pptx_vv_*' -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match '^pptx_vv_[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' -and $_.LastWriteTimeUtc -lt $cutoff -and !($_.Attributes -band [IO.FileAttributes]::ReparsePoint) } |
    ForEach-Object {
        try {
            $lease=[IO.File]::Open((Join-Path $_.FullName '.active'),'OpenOrCreate','Write','None')
            $lease.Dispose()
            Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue
        } catch {}
    }
$directory=Join-Path ([IO.Path]::GetTempPath()) ('pptx_vv_'+[guid]::NewGuid())
[void][IO.Directory]::CreateDirectory($directory)
try {
    $active=[IO.File]::Open((Join-Path $directory '.active'),'CreateNew','Write','None')
    $session=[VideoSession]::new($directory)
    Update-Notes
    if($NoUi) {
        Invoke-Action load $null
        Invoke-Action export @{speed=$SpeedScale}
        return
    }
    $state.busy=[bool]$script:source
    Publish-State ''
    $session.Loading=$state.busy
    $url=$session.Listen([IO.File]::ReadAllText((Join-Path $PSScriptRoot 'index.html')),[bool]$NoBrowser)
    $update=$null
    $check=[AppUpdate]::StartCheck($AppVersion,$RuntimeEpoch)
    if($NoBrowser){Write-Output $url}
    else {
        $edge=Resolve-Path -LiteralPath (Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe')
        $argsEdge='--no-first-run --no-default-browser-check --disable-sync --disable-background-networking --user-data-dir="'+$directory+'\browser" --app="'+$url+'"'
        $info=[Diagnostics.ProcessStartInfo]::new($edge.Path,$argsEdge)
        $info.UseShellExecute=$false
        $browser=$session.Start($info)
    }
    if($script:source){Invoke-Action load $null}
    $session.Loading=$false
    while(!$session.Expired) {
        if($check -and $check.IsCompleted){
            $update=$check.Result
            $check=$null
            if($update){
                $state.update=@{available=$true;version=$update.Release;compatible=$update.Compatible}
                Publish-State $state.message
            }
        }
        if($browser){
            $browser.Refresh()
            if($browser.HasExited){
                if($browserReady){break}
            } elseif($browser.MainWindowHandle -ne [IntPtr]::Zero){$browserReady=$true}
        }
        $command=$session.Next()
        if($command) {
            try {
                Invoke-Action $command.Route (ConvertFrom-Json -InputObject $command.Body)
            } catch {
                $state.error='リクエストを確認してください。'
                Publish-State ''
            } finally {$command.Done.Set()}
        }
        if($state.slides.Count -and !$state.changed -and (Get-Stamp $script:source) -ne $script:loadedStamp) {
            $state.changed=$true
            Publish-State '資料が更新されました。'
        }
    }
} finally {
    try {
    if($script:voice -and !$script:voice.HasExited) {
        $script:voice.StandardInput.Close()
        [void]$script:voice.WaitForExit(350)
    }
    # Let Edge release profile databases before the job closes its remaining children.
    if($browser -and !$browser.HasExited){[void]$browser.WaitForExit(650)}
    } finally {if($session){$session.Dispose()}}
    if($browser){[void]$browser.WaitForExit(500);$browser.Dispose()}
    if($script:voice){$script:voice.Dispose()}
    if($active){$active.Dispose()}
    for($i=0;$i -lt 30;$i++) {
        if(![IO.Directory]::Exists($directory)){break}
        try {[IO.Directory]::Delete($directory,$true);break}
        catch [IO.IOException], [UnauthorizedAccessException] {
            if(![IO.Directory]::Exists($directory)){break}
            Start-Sleep -Milliseconds 150
        }
    }
    if([IO.Directory]::Exists($directory)){
        try {Remove-Item -LiteralPath $directory -Recurse -Force -ErrorAction SilentlyContinue} catch {}
    }
}
} catch {
    if(!$NoUi){
        [void][Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms')
        [void][Windows.Forms.MessageBox]::Show($_.Exception.Message,'パワポから動画をつくる')
    }
    throw
}
