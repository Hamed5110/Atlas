@echo off
setlocal EnableExtensions EnableDelayedExpansion
REM ============================================================================
REM  ONE command — run every suite, write ONE summary under tests\reports\
REM  Usage: tests\run_all.bat
REM  Requires: live API on :3389 for api/e2e (PLAYWRIGHT_SKIP_WEBSERVER=1)
REM ============================================================================
cd /d "%~dp0\.."
set "HCM_ROOT=%CD%"
set "PYTHONPATH=%HCM_ROOT%\src;%PYTHONPATH%"
set "REPORTS=%HCM_ROOT%\tests\reports"
set "SUMMARY=%REPORTS%\run_all_summary.md"
if not exist "%REPORTS%" mkdir "%REPORTS%"

set "PLAYWRIGHT_SKIP_WEBSERVER=1"
set "OVERALL=GREEN"
set "TS=%DATE% %TIME%"

echo ============================================================
echo  HCM Airfare — run_all  %TS%
echo  ROOT=%HCM_ROOT%
echo ============================================================

echo.
echo -------- DB mssql integrity --------
python "%HCM_ROOT%\tests\db\mssql_integrity_check.py"
if errorlevel 1 (echo [FAIL] DB integrity & set "OVERALL=RED") else (echo [PASS] DB integrity)

echo.
echo -------- API full-app MSSQL VV --------
python "%HCM_ROOT%\tests\api\full_app_mssql_true_mode_vv.py"
if errorlevel 1 (echo [FAIL] API full-app & set "OVERALL=RED") else (echo [PASS] API full-app)

echo.
echo -------- E2E Playwright ui-alignment --------
python "%HCM_ROOT%\tests\write_e2e_auth_seed.py" "%HCM_ROOT%\tests\e2e\.auth.json"
pushd "%HCM_ROOT%\tests\e2e"
if not exist "node_modules\@playwright\test" (
  echo [INFO] Installing Playwright deps...
  call npm install --silent
  call npx playwright install chromium
)
call npx --yes playwright test ui-alignment.spec.ts --reporter=list
if errorlevel 1 (echo [FAIL] E2E Playwright & set "OVERALL=RED") else (echo [PASS] E2E Playwright)
popd

echo.
echo -------- REDTEAM structure --------
python "%HCM_ROOT%\tests\api\redteam_structure.py"
if errorlevel 1 (echo [FAIL] REDTEAM & set "OVERALL=RED") else (echo [PASS] REDTEAM)

echo.
echo -------- VV systematic red-team --------
python "%HCM_ROOT%\tests\api\vv_redteam_systematic.py"
if errorlevel 1 (echo [FAIL] VV red-team & set "OVERALL=RED") else (echo [PASS] VV red-team)

(
  echo # run_all summary
  echo.
  echo **Timestamp:** %TS%
  echo **Overall:** !OVERALL!
  echo.
  echo Suite reports:
  echo - tests/reports/mssql_integrity.md
  echo - tests/reports/FULL_APP_MSSQL_TRUE_MODE.md
  echo - tests/reports/ui_alignment.md
  echo - tests/reports/redteam_structure.md
  echo - tests/reports/VV_REDTEAM_SYSTEMATIC.md
  echo.
) > "%SUMMARY%"

echo.
echo ============================================================
echo  FINAL VERDICT: !OVERALL!
echo  Summary: %SUMMARY%
echo ============================================================
if /I "!OVERALL!"=="GREEN" (exit /b 0) else (exit /b 1)
