@echo off
cd /d "%~dp0"
set PIPARGS=--user -r requirements-local.txt
if exist wheels (
  echo Using local wheels folder - no internet needed.
  set PIPARGS=--no-index --find-links wheels --user -r requirements-local.txt
)
py -3 -m pip install %PIPARGS%
if errorlevel 1 (
  echo Python package installation failed. Check pip and Python (3.12 or newer).
  pause
  exit /b 1
)
if exist frontend\dist\index.html (
  echo frontend\dist is present; Node.js is not needed.
) else (
  where npm >nul 2>nul
  if errorlevel 1 (
    echo frontend\dist is missing and npm was not found. Build it once on a machine with Node.js: cd frontend ^&^& npm install ^&^& npm run build
    pause
    exit /b 1
  )
  pushd frontend
  call npm install
  if errorlevel 1 exit /b 1
  call npm run build
  if errorlevel 1 exit /b 1
  popd
)
echo Installation complete. Run start.bat
pause
