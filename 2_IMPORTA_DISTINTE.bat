@echo off
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py) || (set PY=python)
echo === Importo tutte le distinte (input\Distinta*.pdf) ===
for %%F in ("input\Distinta*.pdf") do %PY% -m gestionale importa-distinta "%%F"
echo.
echo Articoli nel database:
%PY% -m gestionale articoli
pause
