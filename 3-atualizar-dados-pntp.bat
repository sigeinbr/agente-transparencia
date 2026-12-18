@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ==========================================================
echo   Atualizar a base oficial do PNTP (dados abertos ATRICON)
echo ==========================================================
echo.
echo 1. Baixe o ZIP do ciclo em https://pntp.atricon.org.br/dados-abertos/
echo    (ex.: dados_pntp_2026.zip; para o historico, tambem 2025, 2024 e 2023)
echo 2. Arraste o arquivo ZIP para esta janela e aperte Enter.
echo.
if not exist ".venv\Scripts\python.exe" (
  echo Primeiro rode o arquivo 1-instalar.bat
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt >nul 2>nul
set /p ZIP="Arquivo ZIP: "
set ZIP=%ZIP:"=%
".venv\Scripts\python.exe" ferramentas\atualizar_dados_pntp.py "%ZIP%"
echo.
echo Pronto. Reinicie o programa (feche a janela preta e abra o 2-iniciar.bat).
pause
