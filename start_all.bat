@echo off
REM Starts bb_load (port 8001), bi_load (port 8002) and the orchestrator (port 8000),
REM then opens the dashboard in the browser.
REM Run from the repository root. Needs .venv and .env.
cd /d "%~dp0"
start "bb_load :8001" cmd /k ".venv\Scripts\python.exe -m uvicorn bb_load.api:app --port 8001 --no-use-colors"
start "bi_load :8002" cmd /k ".venv\Scripts\python.exe -m uvicorn bi_load.api:app --port 8002 --no-use-colors"
start "orchestrator :8000" cmd /k ".venv\Scripts\python.exe -m uvicorn orchestrator.app:app --port 8000 --no-use-colors"
echo Waiting for servers to start...
.venv\Scripts\python.exe tools\wait_for_local_services.py
if errorlevel 1 (
    pause
    exit /b 1
)
start http://localhost:8000
REM start http://localhost:8000/docs
REM start http://localhost:8001/docs
REM start http://localhost:8002/docs
