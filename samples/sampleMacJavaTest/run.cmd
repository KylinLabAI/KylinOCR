@echo off
rem sampleMacJavaTest runner - compiles the wrapper + this sample to a temp
rem directory (nothing is written into the repo tree) and runs it.
setlocal
set "CLASSES=%TEMP%\KylinOCR\p1-java\classes"
if not exist "%CLASSES%" mkdir "%CLASSES%"
javac --release 22 -d "%CLASSES%" "%~dp0..\..\wrappers\java\src\main\java\tech\kylinlab\kylin\ocr\KylinOcr.java" "%~dp0SampleMacJavaTest.java"
if errorlevel 1 exit /b 2
java -cp "%CLASSES%" SampleMacJavaTest %*
exit /b %ERRORLEVEL%
