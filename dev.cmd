@echo off
rem Hondi local dev server (like "npm run dev"). Usage: .\dev   or   .\dev 9000
set PORT=%1
if "%PORT%"=="" set PORT=8080
echo Hondi: http://localhost:%PORT%
uv run uvicorn server:app --port %PORT% --reload
