@echo off
rem sampleMacJavaTest runner - compiles the wrapper + this sample to a temp
rem directory (nothing is written into the repo tree) and runs it.
rem
rem KYLIN_ORT_LIBDIR (set by `build.py test`) names the ONNX Runtime directory the
rem sample is meant to bind. It is passed as an absolute-path preload because the
rem process loader otherwise picks a same-named DLL ahead of PATH on Windows
rem (System32 ships one for Windows ML), and an API-version mismatch kills the JVM
rem inside native code before any case can run.
rem
rem The flag is resolved BEFORE branching, then dispatched with goto: a nested
rem "if defined A if exist B (x) else (y)" would bind the else to the INNER if,
rem so an unset A would skip the whole statement and the sample would exit 0
rem without running a single case.
setlocal
set "CLASSES=%TEMP%\KylinOCR\p1-java\classes"
if not exist "%CLASSES%" mkdir "%CLASSES%"
javac --release 22 -d "%CLASSES%" "%~dp0..\..\wrappers\java\src\main\java\tech\kylinlab\kylin\ocr\KylinOcr.java" "%~dp0SampleMacJavaTest.java"
if errorlevel 1 exit /b 2
set "PRELOAD="
if defined KYLIN_ORT_LIBDIR if exist "%KYLIN_ORT_LIBDIR%\onnxruntime.dll" set "PRELOAD=-Dkylin.ocr.runtime.lib=%KYLIN_ORT_LIBDIR%\onnxruntime.dll"
set "ERRFILE=%TEMP%\KylinOCR\p1-java\hs_err_pid%%p.log"
if defined PRELOAD goto with_preload
java "-XX:ErrorFile=%ERRFILE%" -cp "%CLASSES%" SampleMacJavaTest %*
goto done
:with_preload
java "-XX:ErrorFile=%ERRFILE%" -cp "%CLASSES%" "%PRELOAD%" SampleMacJavaTest %*
:done
exit /b %ERRORLEVEL%
