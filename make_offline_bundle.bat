@echo off
cd /d "%~dp0"
py -3 -m pip download -r requirements-local.txt -d wheels
if errorlevel 1 (
  echo Download failed.
  pause
  exit /b 1
)
echo.
echo Done: the wheels folder holds every Python package.
echo Copy the whole project folder (with wheels and frontend\dist) to the offline machine, then run install.bat
echo Manual equivalent: py -3 -m pip install --no-index --find-links wheels -r requirements-local.txt
pause
