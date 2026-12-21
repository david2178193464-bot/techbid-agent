@echo off
chcp 65001 >nul
setlocal
set "DIR=%~1"
if "%DIR%"=="" set /p DIR=请把图纸文件夹拖进本窗口后按回车：
set "PY=python"
where python >nul 2>nul
if errorlevel 1 set "PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
"%PY%" "%~dp0cad_text_agent.py" "%DIR%"
echo.
pause
