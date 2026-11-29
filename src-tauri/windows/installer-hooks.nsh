; Hooks of the NSIS installer (.exe), see bundle.windows.nsis.installerHooks in tauri.conf.json.

!macro NSIS_HOOK_POSTINSTALL
  ; Windows keeps the icon of a pinned taskbar shortcut and of the program in its icon cache, so after an
  ; update with a new logo the taskbar could still show the previous one: the pinned shortcut is written
  ; again (same target, icon of the new executable), then the shell is told to reload its icons.
  StrCpy $0 "$APPDATA\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar\${PRODUCTNAME}.lnk"
  ${If} ${FileExists} "$0"
    CreateShortCut "$0" "$INSTDIR\${MAINBINARYNAME}.exe" "" "$INSTDIR\${MAINBINARYNAME}.exe" 0
  ${EndIf}
  ; SHCNE_ASSOCCHANGED (0x08000000), SHCNF_FLUSH (0x1000): the shell drops its cached icons
  System::Call "shell32::SHChangeNotify(i 0x08000000, i 0x1000, p 0, p 0)"
!macroend
