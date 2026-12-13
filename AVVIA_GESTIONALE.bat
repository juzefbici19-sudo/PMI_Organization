@echo off
cd /d "%~dp0"
title Gestionale PMI
where py >nul 2>nul && (set PY=py) || (set PY=python)
echo Avvio del gestionale... si apre nel browser.
echo Per chiudere il gestionale chiudi questa finestra.
%PY% -m gestionale.web
pause
