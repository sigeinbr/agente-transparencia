@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Primeiro rode o arquivo 1-instalar.bat
  pause
  exit /b 1
)
echo ==========================================================
echo   Rodada de aprendizado do Avaliador
echo ==========================================================
echo.
echo   Recalibra a nota prevista, mede o sistema contra o PNTP,
echo   compara com a rodada anterior e prepara a revisao do Claude.
echo   Leva alguns minutos. Antes, faca o Pull no GitHub Desktop.
echo.
".venv\Scripts\python.exe" ferramentas\aprender.py
echo.
echo Depois faca o commit e o push da pasta aprendizado no GitHub Desktop.
pause
