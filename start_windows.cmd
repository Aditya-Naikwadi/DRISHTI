@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Missing .venv\Scripts\python.exe. Follow README.md to create the Python 3.12 environment.
  exit /b 1
)
".venv\Scripts\python.exe" -c "import rasterio, shapely, geopandas" 2>nul
if errorlevel 1 (
  echo Updating existing .venv with required geospatial packages...
  if exist "%USERPROFILE%\.local\bin\uv.exe" (
    "%USERPROFILE%\.local\bin\uv.exe" pip install --python ".venv\Scripts\python.exe" --extra-index-url https://download.pytorch.org/whl/cpu -r api\requirements.txt
  ) else (
    ".venv\Scripts\python.exe" -m pip install --extra-index-url https://download.pytorch.org/whl/cpu -r api\requirements.txt
  )
  if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" init.py
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m api.migrate
if errorlevel 1 (
  echo Migration failed. Ensure PostgreSQL with PostGIS is running and DATABASE_URL is configured in .env.
  exit /b 1
)
echo Start the background worker in a second terminal: .venv\Scripts\python.exe -m api.worker
echo Starting DRISHTI Pilot API at http://127.0.0.1:8000/citizen
".venv\Scripts\python.exe" -m uvicorn api.main:app --host 127.0.0.1 --port 8000
