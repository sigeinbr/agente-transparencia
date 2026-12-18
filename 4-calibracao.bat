@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Primeiro rode o arquivo 1-instalar.bat
  pause
  exit /b 1
)
echo ==========================================================
echo   Calibracao com as notas oficiais do PNTP
echo ==========================================================
echo.
echo   1 - Verificacao rapida (90 orgaos, 2 a 3 min cada: cerca de 4 horas)
echo   2 - Avaliacoes completas (60 orgaos, 15 a 25 min cada: rodar em 2 ou 3 noites)
echo   3 - As duas (rapidas primeiro)
echo   4 - So gerar o relatorio da calibracao
echo.
echo   Pode fechar a janela a qualquer momento: na proxima vez ele continua de onde parou.
echo   Deixe o computador ligado e sem hibernar.
echo.
set /p OP="Opcao: "
if "%OP%"=="1" ".venv\Scripts\python.exe" ferramentas\calibracao.py rodar rapidas
if "%OP%"=="2" ".venv\Scripts\python.exe" ferramentas\calibracao.py rodar completas
if "%OP%"=="3" ".venv\Scripts\python.exe" ferramentas\calibracao.py rodar todas
".venv\Scripts\python.exe" ferramentas\calibracao.py analisar
echo.
echo O resultado fica em relatorios\calibracao\resultado_(data).html
pause
