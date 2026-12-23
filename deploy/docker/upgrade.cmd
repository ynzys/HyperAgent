@echo off
setlocal EnableExtensions
cd /d "%~dp0" || exit /b 1

set "PREVIOUS="
set "DROP_PREVIOUS_OVERRIDES=0"

:parse
if "%~1"=="" goto parsed
if /I "%~1"=="--from" (
  if "%~2"=="" goto usage
  if not exist "%~2\" goto usage
  set "PREVIOUS=%~2"
  shift
  shift
  goto parse
)
if /I "%~1"=="--drop-previous-overrides" (
  set "DROP_PREVIOUS_OVERRIDES=1"
  shift
  goto parse
)
goto usage

:parsed

if defined PREVIOUS (
  if exist "%PREVIOUS%\.env" if not exist ".env" (
    copy /y "%PREVIOUS%\.env" ".env" >nul || exit /b 1
    echo Copied .env from "%PREVIOUS%"
  )
  if exist "%PREVIOUS%\compose.override.yml" if not exist "compose.override.yml" (
    if "%DROP_PREVIOUS_OVERRIDES%"=="1" (
      echo Ignoring reviewed previous override: "%PREVIOUS%\compose.override.yml"
    ) else (
      echo ERROR: "%PREVIOUS%\compose.override.yml" is active in the previous installation. 1>&2
      echo Review it and copy it to "%CD%\compose.override.yml" explicitly before upgrading. 1>&2
      echo If it is obsolete, rerun with --drop-previous-overrides. 1>&2
      exit /b 1
    )
  )
  if exist "%PREVIOUS%\compose.override.yaml" if not exist "compose.override.yaml" (
    if "%DROP_PREVIOUS_OVERRIDES%"=="1" (
      echo Ignoring reviewed previous override: "%PREVIOUS%\compose.override.yaml"
    ) else (
      echo ERROR: "%PREVIOUS%\compose.override.yaml" is active in the previous installation. 1>&2
      echo Review it and copy it to "%CD%\compose.override.yaml" explicitly before upgrading. 1>&2
      echo If it is obsolete, rerun with --drop-previous-overrides. 1>&2
      exit /b 1
    )
  )
)

if not exist ".env" (
  echo ERROR: .env is missing; refusing to start a different or empty deployment. 1>&2
  echo Copy the previous .env or use --from PREVIOUS_KIT_DIRECTORY. Fresh installs must use start.cmd. 1>&2
  exit /b 1
)

for %%F in (compose.override.yml compose.override.yaml) do (
  if exist "%%F" (
    echo Local Compose override active: %%F
    findstr /R /C:"^[ ]*command:" /C:"^[ ]*entrypoint:" "%%F" >nul
    if not errorlevel 1 (
      if not "%HYPERAGENT_UPGRADE_ALLOW_COMMAND_OVERRIDE%"=="1" (
        echo ERROR: %%F overrides the image command or entrypoint. 1>&2
        echo Review it against the new image, or explicitly set HYPERAGENT_UPGRADE_ALLOW_COMMAND_OVERRIDE=1. 1>&2
        exit /b 1
      )
    )
  )
)

docker load -i image.tar || exit /b 1
call start.cmd
exit /b %errorlevel%

:usage
echo Usage: upgrade.cmd [--from PREVIOUS_KIT_DIRECTORY] [--drop-previous-overrides] 1>&2
exit /b 2
