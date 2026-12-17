@echo off
powershell.exe -STA -NoProfile -ExecutionPolicy Bypass -File "%~dp0Invoke-PptxVoiceVideo.ps1" -Launch %*
exit /b %ERRORLEVEL%
