@echo off
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py) || (set PY=python)
set /p COMM=Numero commessa (es. 2421/2026): 
set NOMEFILE=%COMM:/=-%
%PY% -m gestionale costo-commessa "%COMM%" --excel "output\costo_commessa_%NOMEFILE%.xlsx"
pause
