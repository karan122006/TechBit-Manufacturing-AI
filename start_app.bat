@echo off
REM One-click launcher for TechBit Manufacturing AI Finance Operations Platform
REM - Runs safe additive migrations + idempotent seed (never wipes existing techbit.db data)
REM - Generates rich 3-month demo dataset in separate org 'perdana-demo' on first run only
REM - Starts FastAPI on port 8000 and React (Vite) on port 3000

set PROJECT_DIR=%~dp0

echo Starting TechBit Manufacturing AI Finance Operations Platform...
echo Project directory: %PROJECT_DIR%

REM Run migrations + idempotent seeds inside local virtualenv
cd /d "%PROJECT_DIR%src\backend"
if not exist ".venv\Scripts\activate.bat" (
    echo ERROR: Local virtualenv not found at src\backend\.venv
    pause
    exit /b 1
)
call .venv\Scripts\activate.bat
python -m app.seed
if errorlevel 1 (
    echo ERROR: Base seed failed.
    pause
    exit /b 1
)
python -m app.demo_data
if errorlevel 1 (
    echo WARNING: Full demo dataset generation reported an error — continuing with base seed data.
)

REM Start backend in a new window
start "TechBit Backend" cmd /k "cd /d "%PROJECT_DIR%src\backend" && call .venv\Scripts\activate.bat && python -m uvicorn app.main:app --host 127.0.0.1 --port 8000"

REM Start frontend in a new window
start "TechBit Frontend" cmd /k "cd /d "%PROJECT_DIR%src\frontend" && npm run dev"

echo.
echo ================================================================
echo TechBit is starting...
echo Frontend:        http://127.0.0.1:3000
echo Backend API:     http://127.0.0.1:8000/docs
echo.
echo Logins:
echo   Full demo org (20 suppliers, 3 months POs/GRNs/invoices, exceptions, scan):
echo     demo@perdana.com / demo123
echo   Base org (clean slate with 1 supplier):
echo     admin@precisionauto.com / admin123
echo ================================================================

timeout /t 5 /nobreak >nul
start http://127.0.0.1:3000
pause
