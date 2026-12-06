@echo off
cd /d "%~dp0"
if not exist ".env" (
  echo Missing .env file. Copy .env.example to .env and add your Supabase and OpenAI keys.
  pause
  exit /b 1
)
py -m pip install -r requirements.txt
if errorlevel 1 goto error
py app.py
pause
exit /b 0
:error
echo Dependency installation failed. Check your Python installation and internet connection.
pause
exit /b 1
