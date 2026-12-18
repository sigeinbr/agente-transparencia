@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Primeiro rode o arquivo 1-instalar.bat
  pause
  exit /b 1
)
echo Rodando os testes automaticos (nao abre navegador nem internet)...
echo.
".venv\Scripts\python.exe" -m unittest discover -s testes -v
set RC=%errorlevel%
echo.
if not "%RC%"=="0" (echo ALGUM TESTE FALHOU. Nao envie a mudanca ao Git antes de corrigir.) else (echo Todos os testes passaram.)
pause
