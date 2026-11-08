@echo off
rem Run the Node.js consumer sample. ONE koffi install serves both the wrapper
rem and this sample: Node resolves `require('koffi')` upward from either
rem directory, so install it once at the REPO ROOT (`npm install koffi` there)
rem and both resolve it. An out-of-tree install works too via NODE_PATH.
rem No build output is written to the repo.
setlocal
cd /d "%~dp0"
node -e "require('koffi')" 1>nul 2>nul
if errorlevel 1 (
  echo sampleWinNodeTest: koffi is not installed. Run "npm install" in the REPO ROOT or set NODE_PATH. 1>&2
  exit /b 2
)
node main.js %*
exit /b %ERRORLEVEL%
