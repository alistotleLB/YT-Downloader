; The YT Downloader installer (NSIS 3, built by build_exe.bat).
;   makensis /DVERSION=x.y.z /DROOT=<project> /DART=<folder with welcome.bmp, header.bmp> /DOUT=<setup.exe> ...
;
; Installs for the current user only (no administrator password, no "for me / all users" question) into
; %LOCALAPPDATA%\Programs\YT Downloader, with Start menu and desktop shortcuts and an entry in Installed apps.
; The app keeps its settings in %APPDATA%\YT Downloader once installed; uninstalling leaves them.
;
; Switches:
;   /UPDATE   used by the app's "Restart to update": skips the welcome and finish pages, waits for the
;             app to close, installs, then opens the new version. The progress page still shows.
;   /S        silent (tests). /D=<folder> must come last.

Unicode true
ManifestDPIAware true
SetCompressor /SOLID lzma

!include MUI2.nsh
!include FileFunc.nsh
!include LogicLib.nsh

!ifndef VERSION | ROOT | ART | OUT
  !error "build_exe.bat passes /DVERSION, /DROOT, /DART and /DOUT"
!endif

!define APP "YT Downloader"
!define EXE "YT Downloader.exe"
!define UNINST "Uninstall YT Downloader.exe"
!define REGKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\YTDownloader"
!define SRC "${ROOT}\dist\YT Downloader"
!define AUTHOR "Ali Chehade Farhat"
!define URL "https://github.com/alistotleLB/YT-Downloader"

Name "${APP}"
Caption "Install ${APP} ${VERSION}"
UninstallCaption "Remove ${APP}"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\${APP}"
InstallDirRegKey HKCU "${REGKEY}" "InstallLocation"
RequestExecutionLevel user
BrandingText "${APP} ${VERSION}"
ShowInstDetails nevershow
ShowUninstDetails nevershow

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "${APP} installer"
VIAddVersionKey "CompanyName" "${AUTHOR}"
VIAddVersionKey "LegalCopyright" "${AUTHOR}"

; ------------------------------------------------------------------ look --- ;
!define MUI_ICON "${ROOT}\assets\icon.ico"
!define MUI_UNICON "${ROOT}\assets\icon.ico"
!define MUI_BGCOLOR 0E1016
!define MUI_TEXTCOLOR E8EBF4
!define MUI_HEADERIMAGE
!define MUI_HEADERIMAGE_RIGHT
!define MUI_HEADERIMAGE_BITMAP "${ART}\header.bmp"
!define MUI_HEADERIMAGE_UNBITMAP "${ART}\header.bmp"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${ART}\welcome.bmp"
!define MUI_UNWELCOMEFINISHPAGE_BITMAP "${ART}\welcome.bmp"
!define MUI_ABORTWARNING
!define MUI_ABORTWARNING_TEXT "Stop installing ${APP}?"
!define MUI_UNABORTWARNING

; ----------------------------------------------------------------- pages --- ;
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipWhenUpdating
!define MUI_PAGE_CUSTOMFUNCTION_SHOW WelcomeShow
!define MUI_WELCOMEPAGE_TITLE "Install ${APP}"
!define MUI_WELCOMEPAGE_TEXT "Save YouTube and TikTok videos, or just their sound, to your PC in the quality you choose.$\r$\n$\r$\nIt installs for you only, so no administrator password is needed, and takes about a minute.$\r$\n$\r$\nClick Install to start."
!insertmacro MUI_PAGE_WELCOME

!define MUI_PAGE_HEADER_TEXT "Installing ${APP}"
!define MUI_PAGE_HEADER_SUBTEXT "This takes about a minute."
!define MUI_INSTFILESPAGE_FINISHHEADER_TEXT "${APP} is installed"
!define MUI_INSTFILESPAGE_FINISHHEADER_SUBTEXT " "
!insertmacro MUI_PAGE_INSTFILES

!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipWhenUpdating
!define MUI_PAGE_CUSTOMFUNCTION_SHOW FinishShow
!define MUI_FINISHPAGE_TITLE "${APP} is ready"
!define MUI_FINISHPAGE_TEXT "You'll find it in the Start menu and on your desktop.$\r$\n$\r$\nIt tells you when a new version is out and installs it for you.$\r$\n$\r$\nTo remove it, open Settings, then Apps, then Installed apps."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Open ${APP}"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenApp
!insertmacro MUI_PAGE_FINISH

!define MUI_PAGE_HEADER_TEXT "Remove ${APP}"
!define MUI_PAGE_HEADER_SUBTEXT "Your downloaded videos and your settings stay where they are."
!define MUI_PAGE_CUSTOMFUNCTION_SHOW un.ConfirmShow
!define MUI_UNCONFIRMPAGE_TEXT_TOP "${APP} will be removed from this PC. Click Remove to continue."
!insertmacro MUI_UNPAGE_CONFIRM
!define MUI_PAGE_HEADER_TEXT "Removing ${APP}"
!define MUI_PAGE_HEADER_SUBTEXT " "
!define MUI_UNINSTFILESPAGE_FINISHHEADER_TEXT "${APP} is removed"
!define MUI_UNINSTFILESPAGE_FINISHHEADER_SUBTEXT "Thanks for using it."
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"

; ------------------------------------------------------------- functions --- ;
Var UPDATING

Function .onInit
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/UPDATE" $1
  ${IfNot} ${Errors}
    StrCpy $UPDATING 1
    SetAutoClose true
  ${EndIf}
FunctionEnd

Function SkipWhenUpdating
  ${If} $UPDATING == 1
    Abort
  ${EndIf}
FunctionEnd

Function WelcomeShow
  GetDlgItem $0 $HWNDPARENT 1
  SendMessage $0 ${WM_SETTEXT} 0 "STR:Install"
FunctionEnd

; Windows draws a themed checkbox's words in black, which vanish on the dark page: drop the theme
; from that one control so it takes the page's colours.
Function FinishShow
  System::Call 'uxtheme::SetWindowTheme(p $mui.FinishPage.Run, w " ", w " ")'
  SetCtlColors $mui.FinishPage.Run E8EBF4 0E1016
FunctionEnd

Function un.ConfirmShow
  GetDlgItem $0 $HWNDPARENT 1
  SendMessage $0 ${WM_SETTEXT} 0 "STR:Remove"
FunctionEnd

Function OpenApp
  SetOutPath "$INSTDIR"
  Exec '"$INSTDIR\${EXE}"'
FunctionEnd

Function .onInstSuccess
  ${If} $UPDATING == 1
    Call OpenApp
  ${EndIf}
FunctionEnd

; Wait (up to 30 s) until the app has closed: a running exe can't be replaced. The app's "Restart to
; update" starts the installer and then quits, so the wait is normally a second or two.
!macro WAIT_FOR_APP UN
Function ${UN}WaitForApp
  StrCpy $R0 0
  retry:
  ${IfNot} ${FileExists} "$INSTDIR\${EXE}"
    Return
  ${EndIf}
  ClearErrors
  FileOpen $R1 "$INSTDIR\${EXE}" a
  ${IfNot} ${Errors}
    FileClose $R1
    Return
  ${EndIf}
  IntOp $R0 $R0 + 1
  ${If} $R0 < 60
    Sleep 500
    Goto retry
  ${EndIf}
  MessageBox MB_RETRYCANCEL|MB_ICONINFORMATION "${APP} is still open.$\r$\n$\r$\nClose it, then click Retry." /SD IDCANCEL IDRETRY again
  SetErrorLevel 2
  Quit
  again:
  StrCpy $R0 0
  Goto retry
FunctionEnd
!macroend
!insertmacro WAIT_FOR_APP ""
!insertmacro WAIT_FOR_APP "un."

; -------------------------------------------------------------- install --- ;
Section "Install"
  Call WaitForApp
  SetOutPath "$INSTDIR"
  RMDir /r "$INSTDIR\_internal"  ; no leftovers from the previous version's libraries
  File "${SRC}\${EXE}"
  File "${SRC}\deno.exe"
  File /r "${SRC}\_internal"
  WriteUninstaller "$INSTDIR\${UNINST}"

  CreateShortcut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\${EXE}" 0
  ${If} $UPDATING != 1  ; an update keeps the desktop as the user left it
    CreateShortcut "$DESKTOP\${APP}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\${EXE}" 0
  ${EndIf}

  WriteRegStr HKCU "${REGKEY}" "DisplayName" "${APP}"
  WriteRegStr HKCU "${REGKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${REGKEY}" "Publisher" "${AUTHOR}"
  WriteRegStr HKCU "${REGKEY}" "DisplayIcon" "$INSTDIR\${EXE}"
  WriteRegStr HKCU "${REGKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${REGKEY}" "UninstallString" '"$INSTDIR\${UNINST}"'
  WriteRegStr HKCU "${REGKEY}" "QuietUninstallString" '"$INSTDIR\${UNINST}" /S'
  WriteRegStr HKCU "${REGKEY}" "URLInfoAbout" "${URL}"
  WriteRegDWORD HKCU "${REGKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${REGKEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  WriteRegDWORD HKCU "${REGKEY}" "EstimatedSize" $0
SectionEnd

; ------------------------------------------------------------ uninstall --- ;
; Removes only what the installer put there; settings in %APPDATA%\YT Downloader and downloads stay.
Section "Uninstall"
  Call un.WaitForApp
  Delete "$INSTDIR\${EXE}"
  Delete "$INSTDIR\deno.exe"
  RMDir /r "$INSTDIR\_internal"
  Delete "$INSTDIR\${UNINST}"
  RMDir "$INSTDIR"  ; only if nothing else is left in it
  Delete "$SMPROGRAMS\${APP}.lnk"
  Delete "$DESKTOP\${APP}.lnk"
  DeleteRegKey HKCU "${REGKEY}"
SectionEnd
