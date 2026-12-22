@echo off
rem Start ShelfMark from this drive: double-click this file.
rem
rem The catalogue stays on the drive (ShelfMark-data). Python and ShelfMark's packages
rem are kept on this computer, in %LOCALAPPDATA%\ShelfMark, because a USB drive would
rem be slow. That folder can be deleted at any time; it is made again on the next start
rem (which then needs internet).

setlocal
title ShelfMark - keep this window open
cd /d "%~dp0"
set "DRIVE=%~dp0"
set "DRIVE=%DRIVE:~0,-1%"
set "APP=%DRIVE%\ShelfMark-program\app"
set "HERE=%LOCALAPPDATA%\ShelfMark"
set "ARCH=windows-x64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "ARCH=windows-arm64"

if not exist "%HERE%" mkdir "%HERE%"
copy /y "%DRIVE%\ShelfMark-program\uv\%ARCH%\uv.exe" "%HERE%\uv.exe" >nul

set "UV_CACHE_DIR=%HERE%\cache"
set "UV_PYTHON_INSTALL_DIR=%HERE%\python"
set "UV_PROJECT_ENVIRONMENT=%HERE%\env"
set "UV_PYTHON_PREFERENCE=only-managed"
set "UV_LINK_MODE=copy"

cls
echo ShelfMark is starting...
set "NEW="
set "OLD="
set /p NEW=<"%APP%\BUILD"
if exist "%HERE%\build" set /p OLD=<"%HERE%\build"
if not "%NEW%"=="%OLD%" (
    echo Getting ShelfMark ready on this computer. The first time this needs internet and takes a minute or two.
    if exist "%HERE%\env" rmdir /s /q "%HERE%\env"
)
rem The exact Python version (see make-drive.sh): with just "3.12", Windows Firewall's
rem "Allow" would not match the program that listens, and phones could not connect.
set "PYVER=3.12"
if exist "%APP%\PYTHON" set /p PYVER=<"%APP%\PYTHON"
"%HERE%\uv.exe" sync --quiet --frozen --no-dev --no-editable --project "%APP%" --python %PYVER%
if errorlevel 1 (
    echo.
    echo ShelfMark could not get ready. Check this computer is connected to the internet, then try again.
    pause
    exit /b 1
)
copy /y "%APP%\BUILD" "%HERE%\build" >nul

"%HERE%\uv.exe" run --quiet --frozen --no-sync --project "%APP%" shelfmark portable --data-dir "%DRIVE%\ShelfMark-data"
echo.
echo ShelfMark has stopped. You can close this window.
pause
