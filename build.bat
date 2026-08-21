@echo off
chcp 65001 >nul
echo ========================================
echo   HeiPingSheDing (Black Screen Settings) - Build Script
echo ========================================
echo.

REM Check if Python is installed
where python >nul 2>&1
if %errorlevel% neq 0 (
    echo [Error] Python is not installed or not in PATH.
    echo Please install Python 3.8+ from https://www.python.org/downloads/
    pause
    exit /b 1
)

REM Check Python version
for /f "tokens=2 delims= " %%i in ('python --version 2^>^&1') do set PYVER=%%i
echo [Info] Detected Python version: %PYVER%
echo.

REM Upgrade pip
echo [Info] Upgrading pip...
python -m pip install --upgrade pip -q

REM Install requirements
echo [Info] Installing dependencies...
pip install pywin32 pystray Pillow -q
if %errorlevel% neq 0 (
    echo [Error] Failed to install dependencies.
    pause
    exit /b 1
)

REM Install PyInstaller if not present
pip show pyinstaller >nul 2>&1
if %errorlevel% neq 0 (
    echo [Info] Installing PyInstaller...
    pip install pyinstaller -q
)

REM Clean previous build
if exist "build" rmdir /s /q build
if exist "dist" rmdir /s /q dist
if exist "MoniterSwitch.spec" del /q MoniterSwitch.spec

REM Build the executable
echo.
echo [Info] Building executable...
echo.

python -m PyInstaller --noconfirm --onefile --windowed --name "MoniterSwitch" --hidden-import monitor_controller --hidden-import hotkey_manager --hidden-import tray --hidden-import autostart main.py

if %errorlevel% neq 0 (
    echo.
    echo [Error] Build failed!
    pause
    exit /b 1
)

echo.
echo ========================================
echo   Build successful!
echo ========================================
echo.
echo   Output: dist\MoniterSwitch.exe
echo.

REM Open the dist folder
explorer dist

pause
