@echo off
setlocal
cd /d "%~dp0"
if not exist ".dart_tool\package_config.json" (
  dart pub get --offline >nul 2>nul
  if errorlevel 1 dart pub get >nul
)
dart run bin/main.dart %*
exit /b %ERRORLEVEL%
