 @echo off
 cd /d "%~dp0"
 echo ========================================
 echo Starting LocalHostChat Server...
 echo ========================================
 echo.
 ".venv\Scripts\python.exe" "main.py"
 echo.
 echo Server stopped. Press any key to exit...
 pause >nul
