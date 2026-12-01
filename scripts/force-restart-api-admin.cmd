@echo off
REM Run as Administrator to recycle the locked HCM Airfare API (PID often Access Denied).
cd /d "C:\HCM Airfare"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":3389.*LISTENING"') do (
  echo Killing PID %%a on :3389
  taskkill /F /T /PID %%a
)
timeout /t 3 /nobreak >nul
powershell -ExecutionPolicy Bypass -File ".\restart-service.ps1"
REM Pause only when double-clicked interactively; skip under CI/agent shells
REM (redirected stdin makes `pause` fail with "Input redirection is not supported").
echo %cmdcmdline% | findstr /i /c:"/c" >nul && pause
