@echo off
rem Run the WASM (js-lite) consumer sample. No npm install is needed: the
rem binding has no external dependency — it loads the Emscripten glue and the
rem .wasm from --lib-dir. No build output is written to the repo.
setlocal
cd /d "%~dp0"
where node >nul 2>nul
if errorlevel 1 (
  echo sampleWebJsLiteTest: node is not on PATH. Install Node 22 and put it on PATH. 1>&2
  exit /b 2
)
node main.js %*
exit /b %ERRORLEVEL%
