@echo off
rem Run the Node.js consumer sample. koffi belongs to wrappers/node and the
rem sample requires that wrapper, so Node resolves it from wrappers/node_modules.
rem No NODE_PATH or other module-location export is needed; no build output is
rem written to the repo.
setlocal
cd /d "%~dp0"
node -e "require.resolve('koffi', { paths: [require('path').resolve('../../wrappers/node')] })" 1>nul 2>nul
if errorlevel 1 (
  echo sampleWinNodeTest: koffi is missing. Run "npm install --prefix wrappers/node koffi" 1>&2
  exit /b 2
)
node main.js %*
exit /b %ERRORLEVEL%
