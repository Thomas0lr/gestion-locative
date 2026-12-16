@echo off
setlocal
cd /d "%~dp0"

REM Mode explicite de demarrage sans moteur ni telechargement IA.
if /I "%~1"=="--hors-ia" set "GESTION_LOCATIVE_HORS_IA=1"

echo ============================================================
echo   GESTION LOCATIVE - Demarrage
echo ============================================================
echo.

REM --- Verification de l'environnement virtuel ---
if not exist ".venv\Scripts\python.exe" (
    echo [ERREUR] L'environnement virtuel n'est pas pret.
    echo Lancez d'abord installer.bat pour creer l'environnement.
    echo.
    pause
    exit /b 1
)

echo Ouverture du navigateur sur http://localhost:5000
echo Appuyez sur Ctrl+C dans cette fenetre pour arreter.
echo.
start "" "http://localhost:5000"
.venv\Scripts\python.exe app.py
echo.
echo Application arretee.
pause
