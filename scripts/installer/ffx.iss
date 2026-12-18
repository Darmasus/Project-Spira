; Installer for the recompiled Final Fantasy X (personal use; built from your own disc).
; Build: scripts/build-installer.sh  (runs package-install.py, then ISCC on this file)
; Input:  install\Final Fantasy X   (exe, DLLs, data\ from scripts/install-data.py)
; Output: install\setup\Final Fantasy X Setup.exe + its .bin parts (keep them together)

#define AppName "Final Fantasy X"
#ifndef AppVersion
  #define AppVersion "1.0"
#endif
#define Root "..\.."
#define Src Root + "\install\Final Fantasy X"

[Setup]
AppId={{6C1F5E7A-2B0D-4E52-9F1A-FF10C0DE0001}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName}
AppPublisher=Personal build
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Per-user install (no administrator prompt); "Install for all users" stays available.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#Root}\install\setup
OutputBaseFilename={#AppName} Setup
SetupIconFile={#Root}\tools\PS2Recomp\ps2xRuntime\resources\app.ico
UninstallDisplayIcon={app}\{#AppName}.exe
UninstallDisplayName={#AppName}
WizardStyle=modern
; Game data is mostly compressed already (movies, audio): fast LZMA saves ~10%.
Compression=lzma2/fast
SolidCompression=no
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=4
; ~4 GB of data: split into 2 GB parts next to the setup exe (they fit on FAT32 drives).
DiskSpanning=yes
DiskSliceSize=2000000000
SlicesPerDisk=8

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#Src}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppName}.exe"; WorkingDir: "{app}"
Name: "{autoprograms}\{#AppName} - Read me"; Filename: "{app}\README.txt"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppName}.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppName}.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

; Saves and settings live in Documents\My Games\Final Fantasy X and are kept on uninstall.
