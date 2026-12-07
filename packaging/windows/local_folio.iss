; Inno Setup 6 script for Local-Folio Windows x64 Installer
; Built by build_exe.py (--mode installer | all)

#ifndef AppVersion
  #define AppVersion "1.2.0"
#endif

[Setup]
AppId={{8F4F2410-2A1C-4E7A-9B14-6D5342F6F1EA}
AppName=Local-Folio
AppVersion={#AppVersion}
AppVerName=Local-Folio {#AppVersion}
AppPublisher=Dioscuri222
AppPublisherURL=https://github.com/Dioscuri222/Local-Folio
AppSupportURL=https://github.com/Dioscuri222/Local-Folio/issues
DefaultDirName={localappdata}\Programs\Local-Folio
DefaultGroupName=Local-Folio
AllowNoIcons=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
LicenseFile=..\..\dist\Local-Folio\THIRD_PARTY_NOTICES.txt
OutputDir=..\..\dist
OutputBaseFilename=Local-Folio-Windows-x64-Setup
SetupIconFile=..\..\assets\local-folio.ico
UninstallDisplayIcon={app}\Local-Folio.exe
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Exclude portable.txt so installed app stores logs/data in %LOCALAPPDATA%\Local-Folio
Source: "..\..\dist\Local-Folio\*"; DestDir: "{app}"; Excludes: "portable.txt"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Local-Folio"; Filename: "{app}\Local-Folio.exe"
Name: "{group}\Uninstall Local-Folio"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Local-Folio"; Filename: "{app}\Local-Folio.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Local-Folio.exe"; Description: "{cm:LaunchProgram,Local-Folio}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
  RemoveData: Boolean;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\Local-Folio');
    if DirExists(DataDir) then
    begin
      RemoveData := False;
      if ExpandConstant('{param:PURGE|0}') = '1' then
        RemoveData := True
      else if not UninstallSilent then
      begin
        RemoveData := MsgBox(
          'Do you also want to remove Local-Folio logs and app data in:' + #13#10 +
          DataDir + #13#10#13#10 +
          'Click Yes for a full uninstall, or No to keep your data.',
          mbConfirmation, MB_YESNO or MB_DEFBUTTON2
        ) = IDYES;
      end;

      if RemoveData then
        DelTree(DataDir, True, True, True);
    end;
  end;
end;
