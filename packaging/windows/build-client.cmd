@rem SMCstylus CRD Bridge – build the portable Windows x64 executable.
@rem
@rem @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
@rem @copyright Copyright (c) 2026 Mihai Calin Simion
@rem @license   GPL-3.0-or-later, see the LICENSE file
@rem @link      https://github.com/smcstylus/encrypted-file-bridge
@echo off
setlocal EnableExtensions

for %%I in ("%~dp0..\..") do set "PROJECT=%%~fI"
set "VENV=%PROJECT%\build\windows-venv"
set "DIST=%PROJECT%\dist"
set "WORK=%PROJECT%\build\pyinstaller-windows"

py -3.12 -c "import struct; assert struct.calcsize('P') == 8, 'Install 64-bit Python 3.12 first.'"
if errorlevel 1 exit /b 1

py -3.12 -m venv "%VENV%"
if errorlevel 1 exit /b 1
call "%VENV%\Scripts\activate.bat"
python -m pip install --upgrade pip
python -m pip install "PySide6-Essentials==6.8.3" "websockets==15.0.1" "cryptography==50.0.2" "google-api-python-client>=2,<3" "google-auth-oauthlib>=1.2,<2" "pyinstaller==6.22.3" "pillow>=11,<12"
if errorlevel 1 exit /b 1

for /f "usebackq delims=" %%V in (`python -c "import tomllib; print(tomllib.load(open(r'%PROJECT%\pyproject.toml', 'rb'))['project']['version'])"`) do set "VERSION=%%V"
if not defined VERSION exit /b 1

python -m PyInstaller --noconfirm --clean --distpath "%DIST%" --workpath "%WORK%" "%PROJECT%\packaging\windows\smcstylus-crd-bridge.spec"
if errorlevel 1 exit /b 1

del /q "%DIST%\smcstylus-crd-bridge-%VERSION%-windows-x64.exe" 2>nul
move /y "%DIST%\SMCstylus-CRD-Bridge-Windows-x64.exe" "%DIST%\smcstylus-crd-bridge-%VERSION%-windows-x64.exe" >nul
if errorlevel 1 exit /b 1

echo.
echo Built Windows client:
echo %DIST%\smcstylus-crd-bridge-%VERSION%-windows-x64.exe
