!macro NSIS_HOOK_PREINSTALL
  ; The updater exits the desktop process before NSIS copies the files, but the
  ; PyInstaller Runtime can still be releasing its executable handle. Terminate
  ; any remaining Runtime process tree and allow Windows to finish closing it.
  nsExec::ExecToLog '"$SYSDIR\taskkill.exe" /F /T /IM hyperagent-runtime.exe'
  Sleep 1500
!macroend

!macro NSIS_HOOK_POSTINSTALL
  Delete /REBOOTOK "$INSTDIR\app.exe"
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  Delete /REBOOTOK "$INSTDIR\app.exe"
!macroend
