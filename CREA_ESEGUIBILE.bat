@echo off
cd /d "%~dp0"
title Creazione di GestionalePMI.exe
where py >nul 2>nul && (set PY=py) || (set PY=python)
echo === Creo GestionalePMI.exe (serve Python solo per questo passaggio) ===
%PY% -m pip install --upgrade pyinstaller -r requirements.txt
if errorlevel 1 goto errore
%PY% -m PyInstaller --noconfirm --clean GestionalePMI.spec
if errorlevel 1 goto errore
copy /y dist\GestionalePMI.exe GestionalePMI.exe >nul
rmdir /s /q build >nul 2>nul
rmdir /s /q dist >nul 2>nul
echo.
echo Fatto: GestionalePMI.exe e' in questa cartella, accanto a "dati".
echo Da ora basta un doppio clic su GestionalePMI.exe.
echo Per portarlo su un altro PC copia l'exe insieme alla cartella "dati" (e ditta.json).
pause
exit /b 0
:errore
echo.
echo Qualcosa non e' andato: manda uno screenshot di questa finestra.
pause
exit /b 1
