@echo off
cd /d "%~dp0"
title Gestionale PMI
where py >nul 2>nul && (set PY=py) || (set PY=python)
rem Chiude un gestionale rimasto aperto, cosi' parte sempre la versione aggiornata
for /f "tokens=5" %%P in ('netstat -ano ^| findstr "127.0.0.1:8765" ^| findstr LISTENING') do taskkill /PID %%P /F >nul 2>nul
echo Avvio del gestionale... si apre nel browser (http://127.0.0.1:8765).
echo Per chiudere il gestionale chiudi questa finestra.
%PY% -m gestionale.web
pause
