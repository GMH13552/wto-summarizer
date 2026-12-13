@echo off
setlocal
REM ============================================================
REM  WTO Dispute Report Summarizer - Windows launcher
REM  Keep this file ASCII-only with CRLF line endings: cmd.exe
REM  mis-parses batch files that are UTF-8 or LF-only.
REM ============================================================
cd /d "%~dp0"

REM --- pick the project venv if present, otherwise fall back to python ---
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

REM --- HuggingFace settings: China mirror + project-local cache ---
if not defined HF_ENDPOINT set "HF_ENDPOINT=https://hf-mirror.com"
if not defined HF_HOME set "HF_HOME=%~dp0.hf"
if not defined PORT set "PORT=8000"

REM --- go offline only when the base model is already cached ---
if not defined HF_HUB_OFFLINE (
    if exist "%HF_HOME%\hub\models--facebook--bart-large-cnn\snapshots" (
        set "HF_HUB_OFFLINE=1"
    ) else (
        echo [INFO] Base model is not cached; it will be downloaded on first start
        echo        about 3.1 GB from %HF_ENDPOINT%
        set "HF_HUB_OFFLINE=0"
    )
)

echo ==========================================
echo  WTO Dispute Report Summarizer
echo  Port        : %PORT%
echo  Model cache : %HF_HOME%
echo  Python      : %PY%
echo ==========================================

"%PY%" -c "import torch, transformers, peft, fastapi, uvicorn" >nul 2>nul
if errorlevel 1 (
    echo.
    echo [ERROR] Python or dependencies are missing.
    echo.
    echo   Expected Python: %PY%
    echo   Fix:
    echo       python -m venv .venv --system-site-packages
    echo       .venv\Scripts\python.exe -m pip install -r requirements.txt fastapi uvicorn python-multipart
    echo.
    pause
    exit /b 1
)

echo Starting server. Open http://localhost:%PORT% in your browser.
echo Press Ctrl+C to stop.
echo.
"%PY%" -m uvicorn app.server:app --host 0.0.0.0 --port %PORT%
if errorlevel 1 (
    echo.
    echo [ERROR] The server stopped with an error. See the message above.
    pause
)
endlocal
