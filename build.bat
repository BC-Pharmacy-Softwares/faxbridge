@echo off
REM FaxBridge build script — run on Windows with Python 3.11+ installed
REM Usage: double-click build.bat  OR  run from the faxbridge\ directory

echo ============================================================
echo  FaxBridge Build
echo ============================================================

REM Install / upgrade dependencies
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

REM Run PyInstaller
pyinstaller FaxBridge.spec --noconfirm

echo.
echo Build complete.
echo Installer folder: dist\FaxBridge\
echo Executable:       dist\FaxBridge\FaxBridge.exe
pause
