@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ==========================================
echo   Instalando o Avaliador de Transparencia
echo ==========================================
echo.

call :achar_python
if defined PY goto tem_python

echo Python nao encontrado. Instalando o Python 3.12 automaticamente...
echo (se aparecer uma janela pedindo permissao, clique em Sim)
echo.
where winget >nul 2>nul || goto sem_winget
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
call :achar_python
if defined PY goto tem_python

:sem_winget
echo.
echo Nao consegui instalar o Python sozinho.
echo Vou abrir a pagina de download: baixe, abra o instalador e
echo MARQUE a caixinha "Add python.exe to PATH" antes de clicar em Install Now.
echo Depois rode este arquivo de novo.
start https://www.python.org/downloads/windows/
pause
exit /b 1

:tem_python
echo Python encontrado: %PY%
echo.
echo [1/3] Criando o ambiente do programa...
if exist ".venv" rmdir /s /q ".venv"
"%PY%" -m venv .venv || goto erro

echo [2/3] Instalando o Playwright (navegador do robo)...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install playwright pypdf openpyxl || goto erro

echo [3/3] Baixando o navegador Chromium (pode levar alguns minutos)...
".venv\Scripts\python.exe" -m playwright install chromium || goto erro

echo.
echo Instalacao concluida! Agora de dois cliques em 2-iniciar.bat
pause
exit /b 0

:erro
echo.
echo Algo deu errado na instalacao. Tire um print desta janela e me mande.
pause
exit /b 1

rem ---- procura um Python de verdade (ignora o atalho falso da Microsoft Store)
:achar_python
set "PY="
for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%i"
if defined PY exit /b 0
for /f "delims=" %%i in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%i"
if defined PY exit /b 0
for %%v in (313 312 311 310) do (
  if exist "%LOCALAPPDATA%\Programs\Python\Python%%v\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python%%v\python.exe"
)
if defined PY exit /b 0
for %%v in (313 312 311 310) do (
  if exist "%ProgramFiles%\Python%%v\python.exe" set "PY=%ProgramFiles%\Python%%v\python.exe"
)
exit /b 0
