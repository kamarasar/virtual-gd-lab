@echo off
setlocal
cd /d "%~dp0"

echo ==========================================
echo   Virtual GD Lab - Startup Script
echo ==========================================
echo.

if not exist ".env" (
    if exist ".env.example" (
        copy ".env.example" ".env" >nul
        echo Created .env from .env.example. Remember to add GEMINI_API_KEY.
    )
)

if exist "bin\livekit-server.exe" (
    echo Starting LiveKit dev server on ws://localhost:7880 ...
    start "LiveKit Dev Server" cmd /k ""%~dp0bin\livekit-server.exe" --dev"
) else (
    echo WARNING: bin\livekit-server.exe not found. Skipping LiveKit startup.
    echo Live audio rooms require livekit-server --dev.
)

timeout /t 2 /nobreak >nul

if exist ".venv\Scripts\python.exe" (
    echo Seeding database if needed...
    ".venv\Scripts\python.exe" seed.py
    echo Starting Virtual GD Lab web app on http://localhost:8000 ...
    start "Virtual GD Lab Server" cmd /k ""%~dp0.venv\Scripts\python.exe" run.py"
) else (
    echo ERROR: Virtual environment .venv not found!
    echo Run: py -3.13 -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

timeout /t 2 /nobreak >nul
start "" "http://localhost:8000"

echo.
echo Done! Close the two opened terminal windows to stop the servers.
endlocal
