@rem SMCstylus CRD Bridge – optional per-user copy and Start-menu shortcut on Windows.
@rem
@rem @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
@rem @copyright Copyright (c) 2026 Mihai Calin Simion
@rem @license   GPL-3.0-or-later, see the LICENSE file
@rem @link      https://github.com/smcstylus/encrypted-file-bridge
@echo off
setlocal EnableExtensions

for %%I in ("%~dp0..\..") do set "PROJECT=%%~fI"
for /f "usebackq delims=" %%V in (`py -3.12 -c "import tomllib; print(tomllib.load(open(r'%PROJECT%\pyproject.toml', 'rb'))['project']['version'])"`) do set "VERSION=%%V"
if not defined VERSION exit /b 1

set "ARTIFACT=%PROJECT%\dist\smcstylus-crd-bridge-%VERSION%-windows-x64.exe"
if not exist "%ARTIFACT%" (
  echo Build the Windows client first: packaging\windows\build-client.cmd
  exit /b 1
)

set "TARGET=%LOCALAPPDATA%\SMCstylus CRD Bridge"
set "EXE=%TARGET%\SMCstylus CRD Bridge.exe"
set "START_MENU=%APPDATA%\Microsoft\Windows\Start Menu\Programs\SMCstylus CRD Bridge.lnk"
if not exist "%TARGET%" mkdir "%TARGET%"
copy /y "%ARTIFACT%" "%EXE%" >nul
if errorlevel 1 exit /b 1

powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:START_MENU); $s.TargetPath=$env:EXE; $s.WorkingDirectory=$env:TARGET; $s.IconLocation=$env:EXE; $s.Save()"
if errorlevel 1 exit /b 1

echo Installed for the current user:
echo %EXE%
