@echo off
rem Build the new-UI exe (WebView2 shell).
rem Usage: double-click this file, or run "build.cmd" from a console.
rem If the exe is still running, the build fails with "Permission denied" -
rem exit it from the tray first.
setlocal
cd /d "%~dp0.."
echo [1/2] building exe ...
python -X utf8 -m PyInstaller --noconfirm --clean "构建\鼠标点击计数V3.2.1.spec"
if errorlevel 1 (
  echo BUILD FAILED
  exit /b 1
)
echo [2/2] self test (no window) ...
"dist\鼠标点击计数V3.2.1.exe" --selftest
if exist "dist\selftest_结果.txt" type "dist\selftest_结果.txt"
echo BUILD_DONE
exit /b 0
