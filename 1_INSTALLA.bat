@echo off
cd /d "%~dp0"
echo === Installazione del gestionale ===
where py >nul 2>nul && (set PY=py) || (set PY=python)
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo.
  echo Python non e' installato.
  echo Scaricalo da https://www.python.org/downloads/ e durante l'installazione
  echo spunta "Add python.exe to PATH". Poi rilancia questo file.
  pause
  exit /b 1
)
%PY% -m pip install --upgrade pip
%PY% -m pip install -r requirements.txt
if not exist input mkdir input
if not exist output mkdir output
echo.
echo Installazione completata.
pause
