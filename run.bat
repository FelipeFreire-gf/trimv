@echo off
cd /d "%~dp0"
if not exist .venv (
    echo Criando ambiente virtual...
    python -m venv .venv || goto :erro
    .venv\Scripts\python.exe -m pip install -r requirements.txt || goto :erro
)
if not exist bin\libmpv-2.dll .venv\Scripts\python.exe setup_deps.py || goto :erro
if not exist bin\ffmpeg.exe .venv\Scripts\python.exe setup_deps.py || goto :erro
start "" .venv\Scripts\pythonw.exe main.py %*
exit /b 0
:erro
echo Falha na instalacao.
pause
