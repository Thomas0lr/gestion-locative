@echo off
setlocal
cd /d "%~dp0"

echo ============================================================
echo   INSTALLATION - Gestion Locative
echo ============================================================
echo.

REM --- Verification de uv ---
where uv >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERREUR] uv n'est pas installe ou n'est pas dans le PATH.
    echo.
    echo Pour installer uv, ouvrez PowerShell et executez :
    echo   powershell -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    echo.
    echo Puis relancez ce script.
    echo.
    pause
    exit /b 1
)

echo [OK] uv detecte :
uv --version
echo.

REM --- Creation de l'environnement virtuel et synchronisation ---
echo Synchronisation verrouillee de l'environnement depuis pyproject.toml...
echo.
uv sync --locked
if %errorlevel% neq 0 (
    echo.
    echo [ERREUR] La synchronisation verrouillee a echoue.
    echo Verifiez les messages ci-dessus et corrigez le probleme.
    echo.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo   [OK] Environnement pret !
echo ============================================================
echo.
echo   - Environnement virtuel : .venv\
echo   - Dependances installees depuis pyproject.toml + uv.lock
echo   - Verrouillage impose via uv sync --locked
echo.
echo   Pour lancer l'application : lancer.bat
echo.
pause
