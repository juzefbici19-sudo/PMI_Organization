@echo off
cd /d "%~dp0"
title Gestionale PMI
where py >nul 2>nul && (set PY=py) || (set PY=python)
rem Chiude un gestionale rimasto aperto, cosi' parte sempre la versione aggiornata
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":8765 :8766" ^| findstr LISTENING') do taskkill /PID %%P /F >nul 2>nul
echo Avvio del gestionale... si apre nel browser (http://127.0.0.1:8765).
echo Per chiudere il gestionale chiudi questa finestra.
rem QR code per l'accesso dal telefono (si installa da solo la prima volta)
%PY% -c "import segno" >nul 2>nul || %PY% -m pip install -q segno >nul 2>nul
rem Server di produzione (se manca o non si installa, parte il server di prima)
%PY% -c "import waitress" >nul 2>nul || %PY% -m pip install -q waitress >nul 2>nul
rem Per tornare al server di prima togli "rem" dalla riga sotto
rem set GESTIONALE_SERVER=flask
%PY% -m gestionale.web
pause
