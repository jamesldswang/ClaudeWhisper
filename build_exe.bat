@echo off
chcp 65001 >nul
cd /d "%~dp0"
call :say m01
taskkill /f /im VoiceWhisper.exe >nul 2>nul
timeout /t 2 /nobreak >nul
set "PY="
for %%V in (3.12 3.11 3.13 3.14) do if not defined PY (py -%%V -c "import sys" >nul 2>nul && set "PY=py -%%V")
for %%P in (3.12 3.11 3.13 3.14) do if not defined PY for /d %%D in ("%USERPROFILE%\.pyenv\pyenv-win\versions\%%P*") do if exist "%%D\python.exe" if not defined PY set PY="%%D\python.exe"
for %%V in (312 311 313 314) do if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
for %%V in (312 311 313 314) do if not defined PY if exist "%ProgramFiles%\Python%%V\python.exe" set PY="%ProgramFiles%\Python%%V\python.exe"
if not defined PY python -c "import sys;sys.exit(0 if (3,11)<=sys.version_info[:2]<=(3,14) else 1)" >nul 2>nul && set "PY=python"
if not defined PY (
  call :say m02
  call :say m03
  py -0p
  call :say m04
  where python
  python --version
  call :say m05
  dir /b "%USERPROFILE%\.pyenv\pyenv-win\versions"
  pause
  exit /b
)
call :say m06 & echo %PY%
if not exist ".venv\Scripts\python.exe" (
  %PY% -m venv .venv || (call :say m07 & rmdir /s /q .venv & pause & exit /b)
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements_whisper.txt pyinstaller || (call :say m08 & pause & exit /b)
rem PyInstaller wipes dist\VoiceWhisper, so park user data in build_keep first
rem Keep this file ASCII: cmd under chcp 65001 misreads long Chinese lines.
rem Chinese messages live in build_messages.txt, printed by :say
set "KEEP=%~dp0build_keep"
if exist "%KEEP%" (
  call :say m09
  call :say m10
  pause
  exit /b
)
if exist "dist\VoiceWhisper" (
  mkdir "%KEEP%"
  for %%F in (settings.json glossary.txt voice_debug.log) do if exist "dist\VoiceWhisper\%%F" move /y "dist\VoiceWhisper\%%F" "%KEEP%\" >nul
  for %%D in (recordings models) do if exist "dist\VoiceWhisper\%%D" move /y "dist\VoiceWhisper\%%D" "%KEEP%\" >nul
)
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onedir --noconsole --name VoiceWhisper ^
  --hidden-import pystray._win32 ^
  --collect-all faster_whisper --collect-all ctranslate2 --collect-all onnxruntime ^
  --collect-all tokenizers --collect-all av --collect-all _sounddevice_data ^
  --collect-all huggingface_hub --collect-all soundcard ^
  --collect-all sherpa_onnx --collect-all anthropic --collect-all opencc ^
  voice_whisper.pyw || (call :say m11 & call :restore & pause & exit /b)
call :restore
echo.
call :say m12
pause
exit /b

:restore
if not exist "%KEEP%" exit /b
if not exist "dist\VoiceWhisper" mkdir "dist\VoiceWhisper"
for %%F in (settings.json glossary.txt voice_debug.log) do if exist "%KEEP%\%%F" move /y "%KEEP%\%%F" "dist\VoiceWhisper\" >nul
for %%D in (recordings models) do if exist "%KEEP%\%%D" move /y "%KEEP%\%%D" "dist\VoiceWhisper\" >nul
rmdir "%KEEP%" 2>nul && call :say m13
if exist "%KEEP%" call :say m14
exit /b

:say
for /f "usebackq tokens=1,* delims==" %%A in ("%~dp0build_messages.txt") do if "%%A"=="%~1" echo %%B
exit /b
