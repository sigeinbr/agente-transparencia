@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Primeiro rode o arquivo 1-instalar.bat
  pause
  exit /b 1
)
echo Abrindo o Avaliador de Transparencia no navegador...
echo Deixe esta janela aberta enquanto estiver usando.
".venv\Scripts\python.exe" app\app.py
pause
