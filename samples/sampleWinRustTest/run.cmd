@echo off
rem Build and run the Rust consumer sample. Build output goes to the temp tree
rem (never into the repo) unless the caller already points CARGO_TARGET_DIR.
setlocal
cd /d "%~dp0"
if not defined CARGO_TARGET_DIR set "CARGO_TARGET_DIR=%TEMP%\KylinOCR\cargo-target"
cargo build --release --offline
if errorlevel 1 exit /b 2
"%CARGO_TARGET_DIR%\release\sampleWinRustTest.exe" %*
exit /b %ERRORLEVEL%
