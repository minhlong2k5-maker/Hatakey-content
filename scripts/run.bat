@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul

echo =====================================================================
echo                DIEN TU HATAKEY - CONTENT AUTOMATION TOOL
echo =====================================================================

set "PROJECT_DIR=%~dp0.."
set "PY_BIN=%PROJECT_DIR%\.venv\Scripts\python.exe"

if not exist "%PY_BIN%" (
    set "PY_BIN=python"
)

if "%~1"=="" (
    echo [HUONG DAN SU DUNG NHANH]
    echo   - Thu thap bai viet moi:
    echo     run.bat fetch --url "<link>" [--slug "<slug>"]
    echo.
    echo   - Xuat file Word tu JSON:
    echo     run.bat build --json "output/<slug>/article_data.json"
    echo.
    set /p "URL=Vui long dan link bai viet: "
    if "!URL!"=="" exit /b 0
    "%PY_BIN%" "%~dp0fetch_article.py" --url "!URL!"
    echo.
    pause
    exit /b 0
)

if /i "%~1"=="fetch" (
    shift
    "%PY_BIN%" "%~dp0fetch_article.py" %*
    exit /b %errorlevel%
)

if /i "%~1"=="build" (
    shift
    "%PY_BIN%" "%~dp0build_docx.py" %*
    exit /b %errorlevel%
)

:: Neu nguoi dung truyen truc tiep cac co nhu --url
"%PY_BIN%" "%~dp0fetch_article.py" %*
echo.
pause
