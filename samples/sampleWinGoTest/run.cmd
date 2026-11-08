@echo off
rem Build and run the Go consumer sample. Build output goes to the temp tree
rem (never into the repo).
setlocal
cd /d "%~dp0"
if "%CGO_ENABLED%"=="" set CGO_ENABLED=1
set "SAMPLE_OUT=%TEMP%\KylinOCR\go-sample"
if not exist "%SAMPLE_OUT%" mkdir "%SAMPLE_OUT%"
go build -o "%SAMPLE_OUT%\sampleWinGoTest.exe" . || exit /b 2
"%SAMPLE_OUT%\sampleWinGoTest.exe" %*
exit /b %ERRORLEVEL%
