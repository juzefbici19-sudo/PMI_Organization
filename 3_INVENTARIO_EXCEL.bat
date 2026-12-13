@echo off
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py) || (set PY=python)
for /f %%D in ('%PY% -c "import datetime;print(datetime.date.today())"') do set OGGI=%%D
set /p DATA=Data dell'inventario (AAAA-MM-GG, invio = oggi %OGGI%): 
if "%DATA%"=="" set DATA=%OGGI%
%PY% -m gestionale inventario --data %DATA% --excel "output\inventario_%DATA%.xlsx"
pause
