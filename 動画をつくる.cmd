@echo off
setlocal
set "VV=%~dp0app\Invoke-PptxVoiceVideo.ps1"
if not exist "%VV%" set "VV=%~dp0Invoke-PptxVoiceVideo.ps1"
powershell.exe -STA -NoProfile -ExecutionPolicy Bypass -File "%VV%" -Launch %*
exit /b %ERRORLEVEL%
