; NSIS hooks for the Windows installer (tauri.windows.conf.json, apps/veyltrace/README.md).
;
; An update installs over the previous version, and NSIS only adds and overwrites files. Left
; alone, py/ would keep every file the old runtime had and the new one dropped: a removed module
; would stay importable, and an upgraded wheel would leave its old dist-info next to the new one,
; so importlib.metadata would see two versions and the engine entry points twice. The console's
; hashed assets would pile up the same way. Both folders are rebuilt by every install, so they are
; removed first. User data never lives here: config, runs, logs and settings are in app data.
;
; Only when py\BUILD.json is there (build_runtime.py writes it into every runtime): then the folder
; holds an earlier Veyltrace install and both folders are ours. A fresh install into a folder the
; user picked never deletes a 'py' or 'console' folder that was already in it.
!macro NSIS_HOOK_PREINSTALL
  IfFileExists "$INSTDIR\py\BUILD.json" 0 +3
    RMDir /r "$INSTDIR\py"
    RMDir /r "$INSTDIR\console"
!macroend
