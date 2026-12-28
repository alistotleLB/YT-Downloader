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
; Exit codes: 0 installed, 1 cancelled, 2 the app was still open or Windows stopped the unpacking,
;             3 not installed (the old version, if there was one, is back in place).
;
; An install either finishes or leaves the old copy working:
;   1. the new version is unpacked into NEWDIR inside the install folder (same drive) and counted;
;   2. the old files move to OLDDIR and the new ones take their place, by renaming only. The exe leaves first
;      and arrives last, so an exe in its place always has all its own files next to it;
;   3. if a step fails, everything moves back. If the installer is killed in the middle, the next start of any
;      installer finds the exe in OLDDIR but not in its place, and moves everything back first.
;
; Test builds: /DTESTNAME=<name> gives the installer its own name, Installed apps entry, shortcuts and install
; folder, so it can't touch a real copy, plus the switches /PAUSEAT= and /NEEDMB= below. /DSRC=<folder> packs
; another folder than dist\YT Downloader. build_exe.bat passes neither.

Unicode true
ManifestDPIAware true
SetCompressor /SOLID lzma

!include MUI2.nsh
!include FileFunc.nsh
!include LogicLib.nsh

!ifndef VERSION | ROOT | ART | OUT
  !error "build_exe.bat passes /DVERSION, /DROOT, /DART and /DOUT"
!endif
!include "${ART}\payload.nsh"  ; PAYLOAD_FILES and PAYLOAD_BYTES, counted by prepare.py

!ifdef TESTNAME
  !if "${TESTNAME}" == "YT Downloader"
    !error "A test installer needs a name of its own"
  !endif
  !if "${TESTNAME}" == "YTDownloader"
    !error "A test installer needs a name of its own"
  !endif
  !define APP "${TESTNAME}"
  !define REGNAME "${TESTNAME}"
!else
  !define APP "YT Downloader"
  !define REGNAME "YTDownloader"
!endif
!define EXE "YT Downloader.exe"
!define UNINST "Uninstall YT Downloader.exe"
!define REGKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${REGNAME}"
!ifndef SRC
  !define SRC "${ROOT}\dist\YT Downloader"
!endif
; Nothing else may use these two names: the installer deletes them with everything in them.
!define NEWDIR "$INSTDIR\_ytdl_new"
!define OLDDIR "$INSTDIR\_ytdl_old"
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

; ------------------------------------------------------------- variables --- ;
Var UPDATING
Var FAILED      ; 1 = the new version isn't in place
Var OLDWORKS    ; 1 = a version that was there before is there and complete
Var STAGED      ; 1 = the new version is unpacked and the swap may have begun
Var LIB_IN      ; 1 = this part of the new version stands in place now
Var DENO_IN
Var UNINST_IN
Var EXE_IN
Var STUCK       ; the file or folder Windows wouldn't move ("" = none)
Var WHY         ; why it failed, a sentence for the user
Var LastTitle   ; words of the last page
Var LastText
Var StopTitle   ; the page's heading when Windows stops the unpacking
Var StillWorks  ; and what it says about the old version
!ifdef TESTNAME
  Var PAUSEAT
  Var NEEDMB
!endif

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
!define MUI_INSTFILESPAGE_ABORTHEADER_TEXT "$StopTitle"
!define MUI_INSTFILESPAGE_ABORTHEADER_SUBTEXT "$StillWorks"
!insertmacro MUI_PAGE_INSTFILES

; The last page also says it when the install didn't work (GiveUp sets the words), also while updating.
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipWhenUpdated
!define MUI_PAGE_CUSTOMFUNCTION_SHOW FinishShow
!define MUI_FINISHPAGE_TITLE "$LastTitle"
!define MUI_FINISHPAGE_TEXT "$LastText"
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
; Shown (with the file's name) when a file can't be written while unpacking.
LangString ^ErrorWriting ${LANG_ENGLISH} "A file couldn't be written. Is the disk full?$\r$\n$\r$\n"
LangString ^ErrorDecompressing ${LANG_ENGLISH} "The new version couldn't be unpacked. The disk may be full, or the installer didn't download completely."

; ------------------------------------------------------------- functions --- ;
; Test builds only: /PAUSEAT=<n> stops at that point, so the test can kill the installer right there.
!macro PAUSEPOINT N
  !ifdef TESTNAME
    ${If} $PAUSEAT == "${N}"
      FileOpen $R9 "$EXEPATH.paused" w
      FileClose $R9
      Sleep 120000
    ${EndIf}
  !endif
!macroend

; Two installers at once would move each other's files. "UN" is "un." for the uninstaller.
!macro ONE_AT_A_TIME UN
Function ${UN}OneAtATime
  System::Call 'kernel32::CreateMutex(p 0, i 0, t "${REGNAME} setup") p .r1 ?e'
  Pop $0
  ${If} $0 <> 183  ; ERROR_ALREADY_EXISTS
    Return
  ${EndIf}
  ${IfNot} ${Silent}  ; show the one that is already open
    FindWindow $0 "#32770" "Install ${APP} ${VERSION}"
    ${If} $0 <> 0
      System::Call 'user32::SetForegroundWindow(p r0)'
    ${EndIf}
  ${EndIf}
  SetErrorLevel 2
  Quit
FunctionEnd
!macroend
!insertmacro ONE_AT_A_TIME ""
!insertmacro ONE_AT_A_TIME "un."

Function un.onInit
  Call un.OneAtATime
FunctionEnd

Function .onInit
  Call OneAtATime
  StrCpy $LastTitle "${APP} is ready"
  StrCpy $LastText "You'll find it in the Start menu and on your desktop.$\r$\n$\r$\nIt tells you when a new version is out and installs it for you.$\r$\n$\r$\nTo remove it, open Settings, then Apps, then Installed apps."
  ${GetParameters} $0
  !ifdef TESTNAME
    ${GetOptions} $0 "/PAUSEAT=" $PAUSEAT
    ${GetOptions} $0 "/NEEDMB=" $NEEDMB
  !endif
  ClearErrors
  ${GetOptions} $0 "/UPDATE" $1
  ${IfNot} ${Errors}
    StrCpy $UPDATING 1
    SetAutoClose true
  ${EndIf}
  StrCpy $R8 5
  Call PutBackInterrupted  ; here already, so that the old version is back even if the user now cancels
FunctionEnd

Function SkipWhenUpdating
  ${If} $UPDATING == 1
    Abort
  ${EndIf}
FunctionEnd

Function SkipWhenUpdated
  ${If} $UPDATING == 1
  ${AndIf} $FAILED != 1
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
  ${If} $FAILED == 1  ; nothing new to open; .onInstSuccess opens the old version after an update
    SendMessage $mui.FinishPage.Run ${BM_SETCHECK} ${BST_UNCHECKED} 0
    ShowWindow $mui.FinishPage.Run ${SW_HIDE}
    ; The words get the checkbox's room too: twice the height.
    System::Call '*(i, i, i, i) p .r1'
    System::Call 'user32::GetClientRect(p $mui.FinishPage.Text, p r1)'
    System::Call '*$1(i, i, i .r2, i .r3)'
    System::Free $1
    IntOp $3 $3 * 2
    System::Call 'user32::SetWindowPos(p $mui.FinishPage.Text, p 0, i 0, i 0, i r2, i r3, i 0x16)'  ; size only
  ${EndIf}
FunctionEnd

Function un.ConfirmShow
  GetDlgItem $0 $HWNDPARENT 1
  SendMessage $0 ${WM_SETTEXT} 0 "STR:Remove"
FunctionEnd

Function OpenApp
  SetOutPath "$INSTDIR"
  Exec '"$INSTDIR\${EXE}"'
FunctionEnd

; Also comes here after GiveUp: for Windows' own part of the installer that is a normal end.
Function .onInstSuccess
  ${If} $UPDATING == 1
    ${If} $FAILED != 1
    ${OrIf} $OLDWORKS == 1
      Call OpenApp
    ${EndIf}
  ${EndIf}
FunctionEnd

; Windows couldn't write a file while unpacking (the disk filled up just then). The old version wasn't touched.
Function .onInstFailed
  Call RemoveLeftovers
  ${If} $UPDATING == 1
  ${AndIf} $OLDWORKS == 1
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
  SetOutPath "$TEMP"
  RMDir /r "${NEWDIR}"
  SetErrorLevel 2
  Quit
  again:
  StrCpy $R0 0
  Goto retry
FunctionEnd
!macroend
!insertmacro WAIT_FOR_APP ""
!insertmacro WAIT_FOR_APP "un."

; ---------------------------------------------------------------- swap --- ;
; Renames one file or folder; after a failure the rest of the row is skipped ($STUCK).
!macro MOVE FROM TO
  ${If} $STUCK == ""
    ClearErrors
    Rename "${FROM}" "${TO}"
    ${If} ${Errors}
      StrCpy $STUCK "${FROM}"
    ${EndIf}
  ${EndIf}
!macroend

!macro TAKE_OUT NAME
  ${If} ${FileExists} "$INSTDIR\${NAME}"
    !insertmacro MOVE "$INSTDIR\${NAME}" "${OLDDIR}\${NAME}"
  ${EndIf}
!macroend

!macro BRING_IN NAME IN
  !insertmacro MOVE "${NEWDIR}\${NAME}" "$INSTDIR\${NAME}"
  ${If} $STUCK == ""
    StrCpy ${IN} 1
  ${EndIf}
!macroend

; Puts the new version in the old one's place. $STUCK is "" when it worked. PutBack undoes a half one.
Function SwapIn
  ${IfNot} ${FileExists} "${NEWDIR}\${EXE}"
  ${OrIfNot} ${FileExists} "${NEWDIR}\_internal\*.*"
  ${OrIfNot} ${FileExists} "${NEWDIR}\deno.exe"
  ${OrIfNot} ${FileExists} "${NEWDIR}\${UNINST}"
    StrCpy $STUCK "gone"  ; a virus scanner took something away again: the old version stays
    Return
  ${EndIf}
  StrCpy $STUCK ""
  CreateDirectory "${OLDDIR}"
  !insertmacro PAUSEPOINT 1
  !insertmacro TAKE_OUT "${EXE}"
  !insertmacro PAUSEPOINT 2
  !insertmacro TAKE_OUT "_internal"
  !insertmacro PAUSEPOINT 3
  !insertmacro TAKE_OUT "deno.exe"
  !insertmacro TAKE_OUT "${UNINST}"
  !insertmacro PAUSEPOINT 4
  !insertmacro BRING_IN "_internal" $LIB_IN
  !insertmacro PAUSEPOINT 5
  !insertmacro BRING_IN "deno.exe" $DENO_IN
  !insertmacro BRING_IN "${UNINST}" $UNINST_IN
  !insertmacro PAUSEPOINT 6
  !insertmacro BRING_IN "${EXE}" $EXE_IN
  !insertmacro PAUSEPOINT 7
FunctionEnd

; What stands in the place of an old file came from NEWDIR and goes back there first, and so does what this run
; brought in where the old version had no such file.
!macro RETURN_ONE NAME IN
  ${If} ${IN} == 1
  ${OrIf} ${FileExists} "${OLDDIR}\${NAME}"
    ${If} ${FileExists} "$INSTDIR\${NAME}"
      !insertmacro MOVE "$INSTDIR\${NAME}" "${NEWDIR}\${NAME}"
    ${EndIf}
    ${If} $STUCK == ""
      StrCpy ${IN} 0
    ${EndIf}
  ${EndIf}
  !insertmacro PAUSEPOINT 11
  ${If} ${FileExists} "${OLDDIR}\${NAME}"
    !insertmacro MOVE "${OLDDIR}\${NAME}" "$INSTDIR\${NAME}"
  ${EndIf}
!macroend

; Undoes a half swap, as often as needed: the exe comes back last, so until then it counts as unfinished.
; $R8 = how often to try, half a second apart. $STUCK is "" when it worked.
Function PutBack
  ${Do}
    StrCpy $STUCK ""
    CreateDirectory "${NEWDIR}"
    !insertmacro RETURN_ONE "${UNINST}" $UNINST_IN
    !insertmacro RETURN_ONE "deno.exe" $DENO_IN
    !insertmacro RETURN_ONE "_internal" $LIB_IN
    !insertmacro PAUSEPOINT 12
    !insertmacro RETURN_ONE "${EXE}" $EXE_IN
    ${If} $STUCK == ""
      ${ExitDo}
    ${EndIf}
    IntOp $R8 $R8 - 1
    ${If} $R8 < 1
      ${ExitDo}
    ${EndIf}
    Sleep 500
  ${Loop}
FunctionEnd

; An earlier run was killed in the middle of the swap: the old exe is set aside and nothing stands in its place.
Function PutBackInterrupted
  StrCpy $STUCK ""
  ${If} ${FileExists} "${OLDDIR}\${EXE}"
  ${AndIfNot} ${FileExists} "$INSTDIR\${EXE}"
    Call PutBack
  ${EndIf}
FunctionEnd

; The two folders of the swap. Waits a little for a virus scanner that still looks at them; what can't be
; deleted now goes next time. The old exe goes first: without it the rest never counts as a half swap.
Function RemoveLeftovers
  ${If} ${FileExists} "${OLDDIR}\${EXE}"
  ${AndIfNot} ${FileExists} "$INSTDIR\${EXE}"
    Return  ; never: that is the user's only copy
  ${EndIf}
  SetOutPath "$TEMP"  ; a folder that is the current one can't be deleted
  StrCpy $R8 10
  ${Do}
    ${IfNot} ${FileExists} "${NEWDIR}\*.*"
    ${AndIfNot} ${FileExists} "${OLDDIR}\*.*"
      ${ExitDo}
    ${EndIf}
    Delete "${OLDDIR}\${EXE}"
    RMDir /r "${OLDDIR}"
    RMDir /r "${NEWDIR}"
    IntOp $R8 $R8 - 1
    ${If} $R8 < 1
      ${ExitDo}
    ${EndIf}
    ${If} ${FileExists} "${NEWDIR}\*.*"
    ${OrIf} ${FileExists} "${OLDDIR}\*.*"
      Sleep 500
    ${EndIf}
  ${Loop}
  RMDir "$INSTDIR"  ; only if it is empty: a first install that didn't work
FunctionEnd

Function LookAtOld
  StrCpy $OLDWORKS 0
  StrCpy $StopTitle "${APP} wasn't installed"
  StrCpy $StillWorks "Nothing was changed on this PC."
  ${If} ${FileExists} "$INSTDIR\${EXE}"
  ${AndIf} ${FileExists} "$INSTDIR\_internal\*.*"
    StrCpy $OLDWORKS 1
    StrCpy $StopTitle "The new version wasn't installed"
    StrCpy $StillWorks "The version you had is still there and works as before."
  ${EndIf}
FunctionEnd

; The new version can't go in ($WHY): the old one back in its place, and the last page says so.
Function GiveUp
  StrCpy $FAILED 1
  SetErrorLevel 3
  StrCpy $STUCK ""
  ${If} $STAGED == 1
    StrCpy $R8 60
    Call PutBack
  ${EndIf}
  ${If} $STUCK != ""  ; keep both folders: the next start puts them right
    StrCpy $OLDWORKS 0
    StrCpy $LastTitle "The update isn't finished"
    StrCpy $LastText "$WHY$\r$\n$\r$\n${APP} can't open until this is put right. Restart the PC, then start this installer again: it repairs ${APP}.$\r$\n$\r$\nYour downloads, list and settings are safe."
    Return
  ${EndIf}
  Call RemoveLeftovers
  Call LookAtOld
  ${If} $OLDWORKS == 1
    StrCpy $LastTitle "The new version wasn't installed"
    StrCpy $LastText "The version you had is back and works as before, with your list and settings.$\r$\n$\r$\n$WHY"
    ${If} $UPDATING == 1
      StrCpy $LastText "$LastText$\r$\n$\r$\nClick Finish to open ${APP} again."
    ${Else}
      StrCpy $LastText "$LastText Then start this installer again."
    ${EndIf}
  ${Else}
    StrCpy $LastTitle "${APP} wasn't installed"
    StrCpy $LastText "$WHY$\r$\n$\r$\nThen start this installer again."
  ${EndIf}
FunctionEnd

; Room for the new version next to the old one, and for the installer's own copy in the temporary folder.
; $WHY is "" when there is enough, or when Windows doesn't say.
!define /math PAYLOAD_MB ${PAYLOAD_BYTES} / 1048576
Function CheckRoom
  StrCpy $WHY ""
  IntOp $1 ${PAYLOAD_MB} + 30
  !ifdef TESTNAME
    ${If} $NEEDMB != ""
      StrCpy $1 $NEEDMB
    ${EndIf}
  !endif
  ${GetRoot} "$TEMP" $2
  ${GetRoot} "$INSTDIR" $3
  StrCpy $4 $1
  ${If} $2 == $3
    IntOp $4 $4 * 2
  ${EndIf}
  ClearErrors
  ${DriveSpace} "$3\" "/D=F /S=M" $5
  ${IfNot} ${Errors}
  ${AndIf} $5 < $4
    StrCpy $WHY "Drive $3 is too full: the new version needs $4 MB of free space, and there are $5 MB. Make some room first."
    Return
  ${EndIf}
  ClearErrors
  ${DriveSpace} "$2\" "/D=F /S=M" $5
  ${IfNot} ${Errors}
  ${AndIf} $5 < $1
    StrCpy $WHY "Drive $2 is too full: the new version needs $1 MB of free space, and there are $5 MB. Make some room first."
  ${EndIf}
FunctionEnd

; -------------------------------------------------------------- install --- ;
AllowSkipFiles off
Section "Install"
  Call WaitForApp
  StrCpy $R8 40
  Call PutBackInterrupted
  ${If} $STUCK != ""
    StrCpy $WHY "An earlier update was stopped halfway, and another program is holding on to its files."
    StrCpy $STAGED 0
    StrCpy $FAILED 1
    StrCpy $LastTitle "The update isn't finished"
    StrCpy $LastText "$WHY$\r$\n$\r$\nRestart the PC, then start this installer again: it repairs ${APP}.$\r$\n$\r$\nYour downloads, list and settings are safe."
    SetErrorLevel 3
    Return
  ${EndIf}
  Call RemoveLeftovers
  Call LookAtOld

  Call CheckRoom
  ${If} $WHY != ""
    Call GiveUp
    Return
  ${EndIf}

  ; "try": a file that can't be made is counted as an error instead of asking the user about it.
  SetOverwrite try
  ClearErrors
  SetOutPath "${NEWDIR}"
  File "${SRC}\${EXE}"
  File "${SRC}\deno.exe"
  File /r "${SRC}\_internal"
  StrCpy $R6 0
  ${If} ${Errors}
    StrCpy $R6 1
  ${EndIf}
  SetOverwrite on
  SetOutPath "$INSTDIR"
  ${GetSize} "${NEWDIR}" "/S=0B" $0 $1 $2
  ClearErrors
  WriteUninstaller "${NEWDIR}\${UNINST}"
  ${If} ${Errors}
  ${OrIf} $R6 == 1
  ${OrIf} $0 != ${PAYLOAD_BYTES}
  ${OrIf} $1 != ${PAYLOAD_FILES}
  ${OrIfNot} ${FileExists} "${NEWDIR}\${EXE}"
  ${OrIfNot} ${FileExists} "${NEWDIR}\deno.exe"
  ${OrIfNot} ${FileExists} "${NEWDIR}\_internal\*.*"
  ${OrIfNot} ${FileExists} "${NEWDIR}\${UNINST}"
    StrCpy $WHY "Not all of the new files could be written. The disk may be full, or a virus scanner may have stopped one. Check both."
    Call GiveUp
    Return
  ${EndIf}
  !insertmacro PAUSEPOINT 0

  Call WaitForApp  ; it may have been opened again meanwhile
  ; Whatever holds a file (a virus scanner, a program that is just closing) usually lets go within seconds.
  ; After each try that doesn't work the old version goes straight back, so it is never away for long.
  StrCpy $STAGED 1
  StrCpy $R5 40
  ${Do}
    Call SwapIn
    ${If} $STUCK == ""
      ${ExitDo}
    ${EndIf}
    ${If} $STUCK == "gone"
      StrCpy $WHY "Some of the new files disappeared again. A virus scanner may have removed them. Check it."
      Call GiveUp
      Return
    ${EndIf}
    IntOp $R5 $R5 - 1
    ${If} $R5 < 1
      StrCpy $WHY "Another program is holding on to ${APP}'s files. Close open folders and other programs, or restart the PC."
      Call GiveUp
      Return
    ${EndIf}
    StrCpy $R8 60
    Call PutBack
    ${If} $STUCK != ""
      StrCpy $WHY "Another program is holding on to ${APP}'s files."
      Call GiveUp
      Return
    ${EndIf}
    Sleep 500
  ${Loop}
  StrCpy $STAGED 0
  Call RemoveLeftovers
  SetOutPath "$INSTDIR"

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
  RMDir /r "${NEWDIR}"
  RMDir /r "${OLDDIR}"
  Delete "$INSTDIR\${UNINST}"
  RMDir "$INSTDIR"  ; only if nothing else is left in it
  Delete "$SMPROGRAMS\${APP}.lnk"
  Delete "$DESKTOP\${APP}.lnk"
  DeleteRegKey HKCU "${REGKEY}"
SectionEnd
