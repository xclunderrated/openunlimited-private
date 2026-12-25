; =====================================================================
; Opencode Unlimited v2.5.0 - Inno Setup 7 installer script
; Fork maintained, crafted & built by cluWu.
; Upstream Opencode Unlimited by Avatar (ShadowySphinX) - MIT License.
; =====================================================================

[Setup]
AppId={{2E9B2CB5-B106-4C41-8436-7F0D65E45260}
AppName=Opencode Unlimited
AppVersion=2.5.0
AppVerName=Opencode Unlimited 2.5.0
AppPublisher=cluWu
AppPublisherURL=https://github.com/xclunderrated/openunlimited-private
AppSupportURL=https://github.com/xclunderrated/openunlimited-private/issues
AppUpdatesURL=https://github.com/xclunderrated/openunlimited-private/releases
DefaultDirName={localappdata}\Programs\OpencodeUnlimited
UsePreviousAppDir=yes
DisableDirPage=auto
DefaultGroupName=Opencode Unlimited
DisableProgramGroupPage=yes
DisableWelcomePage=no
AllowNoIcons=yes
PrivilegesRequired=lowest
SetupArchitecture=x64
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=OpencodeUnlimited-Setup
SetupIconFile=assets\avatar.ico
UninstallDisplayIcon={app}\OpencodeUnlimited-Multi.exe
UninstallDisplayName=Opencode Unlimited
VersionInfoCompany=cluWu
VersionInfoDescription=Opencode Unlimited Setup - crafted & built by cluWu
VersionInfoProductName=Opencode Unlimited
VersionInfoTextVersion=2.5.0
VersionInfoProductTextVersion=2.5.0
VersionInfoVersion=2.5.0.0
VersionInfoCopyright=Copyright (c) 2026 cluWu (fork modifications) and Avatar / ShadowySphinX (upstream). MIT License.
Compression=lzma2/max
SolidCompression=yes
ArchiveExtraction=full
WizardStyle=modern dynamic
WizardImageFile=assets\wizard-large.png
WizardImageFileDynamicDark=assets\wizard-large-dark.png
WizardSmallImageFile=assets\wizard-small.png
WizardSmallImageFileDynamicDark=assets\wizard-small-dark.png
LicenseFile=..\LICENSE
CloseApplications=force
RestartApplications=no
SetupLogging=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "payload\OpencodeUnlimited-Multi.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "assets\avatar.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Opencode Unlimited"; Filename: "{app}\OpencodeUnlimited-Multi.exe"; Comment: "Open the Opencode Unlimited Control Center - crafted & built by cluWu"
Name: "{group}\Uninstall Opencode Unlimited"; Filename: "{uninstallexe}"
Name: "{userdesktop}\Opencode Unlimited"; Filename: "{app}\OpencodeUnlimited-Multi.exe"; Comment: "Open the Opencode Unlimited Control Center - crafted & built by cluWu"; Tasks: desktopicon

[Run]
Filename: "{app}\OpencodeUnlimited-Multi.exe"; Description: "Launch Opencode Unlimited Control Center"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\OpencodeUnlimited-Multi.exe"; Parameters: "--uninstall"; WorkingDir: "{app}"; Flags: runhidden waituntilterminated skipifdoesntexist; RunOnceId: "OpencodeUnlimitedUninstallIntegration"

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\opencode-unlimited"

[Code]
const
  URL_WARP = 'https://downloads.cloudflareclient.com/v1/download/windows/ga';
  URL_WEBVIEW2 = 'https://go.microsoft.com/fwlink/p/?LinkId=2124703';
  URL_DESKTOP = 'https://opencode.ai/update/api/latest/desktop/opencode/opencode-desktop-win-x64.exe';
  URL_CLI = 'https://opencode.ai/update/api/latest/cli/opencode/opencode-windows-x64.zip';
  FILE_WARP = 'Cloudflare_WARP_Release-x64.msi';
  FILE_WEBVIEW2 = 'MicrosoftEdgeWebview2Setup.exe';
  FILE_DESKTOP = 'OpencodeDesktop-Setup.exe';
  FILE_CLI = 'opencode-windows-x64.zip';
  WEBVIEW2_CLIENT = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

var
  PrereqPage: TWizardPage;
  PrereqIntro: TNewStaticText;
  PrereqFooter: TNewStaticText;
  WarpCheck: TNewCheckBox;
  WebViewCheck: TNewCheckBox;
  DesktopCheck: TNewCheckBox;
  CliCheck: TNewCheckBox;
  DownloadPage: TDownloadWizardPage;
  HasWarp, HasWebView2, HasDesktop, HasCli: Boolean;
  WarpPath, DesktopPath, CliPath, WebViewVer: String;
  WantWarp, WantWebView2, WantDesktop, WantCli: Boolean;
  PostInstallFailures: String;
  ExistingInstallDir, ExistingInstallVersion: String;
  SkipPrereqs: Boolean;

// ---------------------------------------------------------------------
// Existing installation detection (updates custom install locations)
// ---------------------------------------------------------------------

function DetectExistingInstall(var FoundDir, FoundVersion: String): Boolean;
var
  P, V: String;
  Key: String;
begin
  Result := False;
  FoundDir := '';
  FoundVersion := '';
  Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{2E9B2CB5-B106-4C41-8436-7F0D65E45260}_is1';

  if RegQueryStringValue(HKCU, Key, 'Inno Setup: App Path', P)
     or RegQueryStringValue(HKCU64, Key, 'Inno Setup: App Path', P)
     or RegQueryStringValue(HKLM64, Key, 'Inno Setup: App Path', P)
     or RegQueryStringValue(HKLM32, Key, 'Inno Setup: App Path', P)
     or RegQueryStringValue(HKCU, Key, 'InstallLocation', P)
     or RegQueryStringValue(HKCU64, Key, 'InstallLocation', P)
     or RegQueryStringValue(HKLM64, Key, 'InstallLocation', P)
     or RegQueryStringValue(HKLM32, Key, 'InstallLocation', P) then
  begin
    P := RemoveQuotes(Trim(P));
    if (Length(P) > 1) and (Copy(P, Length(P), 1) = '\') then
      P := Copy(P, 1, Length(P) - 1);
    if P <> '' then
    begin
      FoundDir := P;
      Result := True;
      if RegQueryStringValue(HKCU, Key, 'DisplayVersion', V)
         or RegQueryStringValue(HKCU64, Key, 'DisplayVersion', V)
         or RegQueryStringValue(HKLM64, Key, 'DisplayVersion', V)
         or RegQueryStringValue(HKLM32, Key, 'DisplayVersion', V) then
        FoundVersion := V;
    end;
  end;
end;

// ---------------------------------------------------------------------
// Optional prerequisite skip (used by CI and offline/silent installs)
// ---------------------------------------------------------------------

function IsSkipPrereqs(): Boolean;
var
  Value: String;
begin
  Value := LowerCase(Trim(ExpandConstant('{param:SKIPPREREQS|0}')));
  Result := (Value = '1') or (Value = 'true') or (Value = 'yes');
end;

// ---------------------------------------------------------------------
// Prerequisite detection (registry / files only, no system changes)
// ---------------------------------------------------------------------

function UserProfileDir(): String;
begin
  Result := GetEnv('USERPROFILE');
  if Result = '' then
    Result := ExpandConstant('{localappdata}\..\..');
end;

function DetectWarp(var FoundPath: String): Boolean;
var
  P: String;
begin
  Result := False;
  FoundPath := '';
  P := ExpandConstant('{pf64}\Cloudflare\Cloudflare WARP\warp-cli.exe');
  if not FileExists(P) then
    P := ExpandConstant('{pf32}\Cloudflare\Cloudflare WARP\warp-cli.exe');
  if not FileExists(P) then
    P := ExpandConstant('{localappdata}\Cloudflare\Cloudflare WARP\warp-cli.exe');
  if not FileExists(P) then
    P := FileSearch('warp-cli.exe', GetEnv('PATH'));
  if (P <> '') and FileExists(P) then
  begin
    FoundPath := P;
    Result := True;
  end;
end;

function WebView2VersionFromRoot(const Root: HKEY; var Ver: String): Boolean;
var
  S: String;
begin
  Result := False;
  if RegQueryStringValue(Root, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + WEBVIEW2_CLIENT, 'pv', S) then
  begin
    if (S <> '') and (S <> '0.0.0.0') then
    begin
      Ver := S;
      Result := True;
    end;
  end;
end;

function WebView2FilesIn(const AppDir: String): Boolean;
var
  FindRec: TFindRec;
begin
  Result := False;
  if not DirExists(AppDir) then
    Exit;
  if FindFirst(AppDir + '\*', FindRec) then
  try
    repeat
      if ((FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0)
         and (FindRec.Name <> '.') and (FindRec.Name <> '..') then
      begin
        if FileExists(AppDir + '\' + FindRec.Name + '\msedgewebview2.exe') then
          Result := True;
      end;
    until Result or (not FindNext(FindRec));
  finally
    FindClose(FindRec);
  end;
end;

function DetectWebView2(var Ver: String): Boolean;
var
  S: String;
begin
  Result := False;
  Ver := '';
  if WebView2VersionFromRoot(HKLM32, S) then
  begin
    Ver := S;
    Result := True;
    Exit;
  end;
  if WebView2VersionFromRoot(HKLM64, S) then
  begin
    Ver := S;
    Result := True;
    Exit;
  end;
  if WebView2VersionFromRoot(HKCU32, S) then
  begin
    Ver := S;
    Result := True;
    Exit;
  end;
  if WebView2VersionFromRoot(HKCU64, S) then
  begin
    Ver := S;
    Result := True;
    Exit;
  end;
  if WebView2FilesIn(ExpandConstant('{pf32}\Microsoft\EdgeWebView\Application'))
     or WebView2FilesIn(ExpandConstant('{pf64}\Microsoft\EdgeWebView\Application'))
     or WebView2FilesIn(ExpandConstant('{localappdata}\Microsoft\EdgeWebView\Application')) then
  begin
    Ver := 'runtime files detected';
    Result := True;
  end;
end;

function CheckDesktopDir(const Dir: String): String;
begin
  Result := '';
  if Dir = '' then
    Exit;
  if FileExists(Dir + '\opencode-desktop.exe') then
    Result := Dir + '\opencode-desktop.exe'
  else if FileExists(Dir + '\opencode-cli.exe') then
    Result := Dir + '\opencode-cli.exe';
end;

function DetectDesktop(var FoundPath: String): Boolean;
var
  P, Dir: String;
begin
  Result := False;
  FoundPath := '';

  P := CheckDesktopDir(ExpandConstant('{localappdata}\Programs\ai.opencode.desktop'));
  if P <> '' then
  begin
    FoundPath := P;
    Result := True;
    Exit;
  end;

  if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\ai.opencode.desktop', 'InstallLocation', Dir) then
  begin
    P := CheckDesktopDir(Dir);
    if P <> '' then
    begin
      FoundPath := P;
      Result := True;
      Exit;
    end;
  end;
  if RegQueryStringValue(HKLM64, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\ai.opencode.desktop', 'InstallLocation', Dir) then
  begin
    P := CheckDesktopDir(Dir);
    if P <> '' then
    begin
      FoundPath := P;
      Result := True;
      Exit;
    end;
  end;
  if RegQueryStringValue(HKLM32, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\ai.opencode.desktop', 'InstallLocation', Dir) then
  begin
    P := CheckDesktopDir(Dir);
    if P <> '' then
    begin
      FoundPath := P;
      Result := True;
      Exit;
    end;
  end;
end;

function DetectCli(var FoundPath: String): Boolean;
var
  P, Low: String;
begin
  Result := False;
  FoundPath := '';

  P := UserProfileDir() + '\.opencode\bin\opencode.exe';
  if FileExists(P) then
  begin
    FoundPath := P;
    Result := True;
    Exit;
  end;
  P := ExpandConstant('{localappdata}\Programs\ai.opencode.desktop\opencode-cli.exe');
  if FileExists(P) then
  begin
    FoundPath := P;
    Result := True;
    Exit;
  end;
  P := ExpandConstant('{localappdata}\opencode\opencode.exe');
  if FileExists(P) then
  begin
    FoundPath := P;
    Result := True;
    Exit;
  end;
  P := UserProfileDir() + '\.bun\bin\opencode.exe';
  if FileExists(P) then
  begin
    FoundPath := P;
    Result := True;
    Exit;
  end;
  P := ExpandConstant('{userappdata}\npm\opencode.cmd');
  if FileExists(P) then
  begin
    FoundPath := P;
    Result := True;
    Exit;
  end;
  P := ExpandConstant('{userappdata}\npm\node_modules\@opencode\cli\bin\opencode.exe');
  if FileExists(P) then
  begin
    FoundPath := P;
    Result := True;
    Exit;
  end;
  P := FileSearch('opencode.exe', GetEnv('PATH'));
  if (P <> '') and FileExists(P) then
  begin
    Low := LowerCase(P);
    if Pos('opencode-unlimited', Low) = 0 then
    begin
      FoundPath := P;
      Result := True;
      Exit;
    end;
  end;
end;

// ---------------------------------------------------------------------
// Prerequisites page
// ---------------------------------------------------------------------

procedure DesktopCheckClick(Sender: TObject);
begin
  if DesktopCheck.Checked and CliCheck.Enabled then
    CliCheck.Checked := False;
end;

procedure CliCheckClick(Sender: TObject);
begin
  if CliCheck.Checked and DesktopCheck.Enabled then
    DesktopCheck.Checked := False;
end;

procedure CreatePrereqPage();
var
  Y: Integer;
begin
  PrereqPage := CreateCustomPage(wpSelectTasks, 'Prerequisites',
    'Setup can download and install missing requirements from their official sources.');

  PrereqIntro := TNewStaticText.Create(PrereqPage);
  PrereqIntro.AutoSize := False;
  PrereqIntro.WordWrap := True;
  PrereqIntro.Left := 0;
  PrereqIntro.Top := 0;
  PrereqIntro.Width := PrereqPage.SurfaceWidth - ScaleX(8);
  PrereqIntro.Caption := 'Select the missing items to download and install now. Items already on this PC are checked and grayed out.';
  PrereqIntro.Parent := PrereqPage.Surface;
  PrereqIntro.AdjustHeight;
  Y := PrereqIntro.Top + PrereqIntro.Height + ScaleY(10);

  WarpCheck := TNewCheckBox.Create(PrereqPage);
  WarpCheck.Parent := PrereqPage.Surface;
  WarpCheck.Left := 0;
  WarpCheck.Top := Y;
  WarpCheck.Width := PrereqPage.SurfaceWidth - ScaleX(8);
  WarpCheck.Height := ScaleY(17);
  if HasWarp then
  begin
    WarpCheck.Caption := 'Cloudflare WARP - already installed';
    WarpCheck.Checked := True;
    WarpCheck.Enabled := False;
  end
  else
  begin
    WarpCheck.Caption := 'Cloudflare WARP - download and install (official MSI)';
    WarpCheck.Checked := True;
    WarpCheck.Enabled := True;
  end;
  Y := WarpCheck.Top + WarpCheck.Height + ScaleY(7);

  WebViewCheck := TNewCheckBox.Create(PrereqPage);
  WebViewCheck.Parent := PrereqPage.Surface;
  WebViewCheck.Left := 0;
  WebViewCheck.Top := Y;
  WebViewCheck.Width := PrereqPage.SurfaceWidth - ScaleX(8);
  WebViewCheck.Height := ScaleY(17);
  if HasWebView2 then
  begin
    WebViewCheck.Caption := 'Microsoft Edge WebView2 Runtime - already installed';
    WebViewCheck.Checked := True;
    WebViewCheck.Enabled := False;
  end
  else
  begin
    WebViewCheck.Caption := 'Microsoft Edge WebView2 Runtime - download and install (required)';
    WebViewCheck.Checked := True;
    WebViewCheck.Enabled := True;
  end;
  Y := WebViewCheck.Top + WebViewCheck.Height + ScaleY(7);

  DesktopCheck := TNewCheckBox.Create(PrereqPage);
  DesktopCheck.Parent := PrereqPage.Surface;
  DesktopCheck.Left := 0;
  DesktopCheck.Top := Y;
  DesktopCheck.Width := PrereqPage.SurfaceWidth - ScaleX(8);
  DesktopCheck.Height := ScaleY(17);
  if HasDesktop then
  begin
    DesktopCheck.Caption := 'OpenCode Desktop - already installed';
    DesktopCheck.Checked := True;
    DesktopCheck.Enabled := False;
  end
  else
  begin
    DesktopCheck.Caption := 'OpenCode Desktop - download and install (recommended; includes CLI)';
    DesktopCheck.Checked := True;
    DesktopCheck.Enabled := True;
    DesktopCheck.OnClick := @DesktopCheckClick;
  end;
  Y := DesktopCheck.Top + DesktopCheck.Height + ScaleY(7);

  CliCheck := TNewCheckBox.Create(PrereqPage);
  CliCheck.Parent := PrereqPage.Surface;
  CliCheck.Left := 0;
  CliCheck.Top := Y;
  CliCheck.Width := PrereqPage.SurfaceWidth - ScaleX(8);
  CliCheck.Height := ScaleY(17);
  if HasCli then
  begin
    CliCheck.Caption := 'OpenCode CLI standalone - already available';
    CliCheck.Checked := True;
    CliCheck.Enabled := False;
  end
  else
  begin
    CliCheck.Caption := 'OpenCode CLI standalone - download and install (optional)';
    CliCheck.Checked := False;
    CliCheck.Enabled := True;
    CliCheck.OnClick := @CliCheckClick;
  end;
  Y := CliCheck.Top + CliCheck.Height + ScaleY(12);

  PrereqFooter := TNewStaticText.Create(PrereqPage);
  PrereqFooter.AutoSize := False;
  PrereqFooter.WordWrap := True;
  PrereqFooter.Left := 0;
  PrereqFooter.Top := Y;
  PrereqFooter.Width := PrereqPage.SurfaceWidth - ScaleX(8);
  PrereqFooter.Caption :=
    'Downloads come from official sources: Cloudflare (WARP MSI), Microsoft (WebView2 bootstrapper) and opencode.ai (OpenCode Desktop installer and CLI zip). Installing WARP or WebView2 asks for Windows administrator approval. OpenCode Desktop includes its CLI; the standalone CLI zip extracts opencode.exe to %USERPROFILE%\.opencode\bin. Internet connection required.';
  PrereqFooter.Parent := PrereqPage.Surface;
  PrereqFooter.AdjustHeight;
end;

procedure InitializeWizard;
begin
  if DetectExistingInstall(ExistingInstallDir, ExistingInstallVersion) then
  begin
    Log('Existing installation detected at: ' + ExistingInstallDir +
        ' (version ' + ExistingInstallVersion + ')');
    Log('This setup will update the existing installation in place.');
    WizardForm.DirEdit.Text := ExistingInstallDir;
  end
  else
    Log('No existing Opencode Unlimited installation detected; using default directory.');

  PostInstallFailures := '';
  SkipPrereqs := IsSkipPrereqs();

  if SkipPrereqs then
  begin
    HasWarp := False;
    HasWebView2 := False;
    HasDesktop := False;
    HasCli := False;
    WantWarp := False;
    WantWebView2 := False;
    WantDesktop := False;
    WantCli := False;
    Log('Prerequisite detection, downloads, and installs skipped (/SKIPPREREQS=1).');
  end
  else
  begin
    HasWarp := DetectWarp(WarpPath);
    HasWebView2 := DetectWebView2(WebViewVer);
    HasDesktop := DetectDesktop(DesktopPath);
    HasCli := DetectCli(CliPath);

    // Silent installs use the same defaults as the prerequisite page.
    WantWarp := not HasWarp;
    WantWebView2 := not HasWebView2;
    WantDesktop := not HasDesktop;
    WantCli := False;

    Log('Prerequisite mode: online download');
    Log('Prerequisite detection:');
    if HasWarp then Log('  WARP: ' + WarpPath) else Log('  WARP: missing');
    if HasWebView2 then Log('  WebView2: ' + WebViewVer) else Log('  WebView2: missing');
    if HasDesktop then Log('  OpenCode Desktop: ' + DesktopPath) else Log('  OpenCode Desktop: missing');
    if HasCli then Log('  OpenCode CLI: ' + CliPath) else Log('  OpenCode CLI: missing');
  end;

  DownloadPage := CreateDownloadPage('Downloading prerequisites',
    'Setup is downloading the selected components from their official sources. This may take several minutes.', nil);
  DownloadPage.ShowBaseNameInsteadOfUrl := True;

  if not SkipPrereqs then
    CreatePrereqPage();
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  if (PrereqPage <> nil) and (PageID = PrereqPage.ID) then
    Result := SkipPrereqs or (HasWarp and HasWebView2 and HasDesktop)
  else
    Result := False;
end;

function UpdateReadyMemo(const Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  S: String;
begin
  S := '';
  if MemoUserInfoInfo <> '' then
    S := S + MemoUserInfoInfo + NewLine;
  if MemoDirInfo <> '' then
    S := S + MemoDirInfo + NewLine;
  if MemoGroupInfo <> '' then
    S := S + MemoGroupInfo + NewLine;
  if MemoTasksInfo <> '' then
    S := S + MemoTasksInfo + NewLine;
  S := S + NewLine + 'Prerequisites:' + NewLine;

  if SkipPrereqs then
  begin
    S := S + Space + 'Skipped (/SKIPPREREQS=1).' + NewLine;
    Result := S;
    Exit;
  end;

  S := S + Space + 'Cloudflare WARP: ';
  if HasWarp then S := S + 'already installed'
  else if WantWarp then S := S + 'download and install on completion'
  else S := S + 'not selected';
  S := S + NewLine;

  S := S + Space + 'Microsoft Edge WebView2 Runtime: ';
  if HasWebView2 then S := S + 'already installed'
  else if WantWebView2 then S := S + 'download and install on completion'
  else S := S + 'not selected';
  S := S + NewLine;

  S := S + Space + 'OpenCode Desktop: ';
  if HasDesktop then S := S + 'already installed'
  else if WantDesktop then S := S + 'download and install on completion'
  else S := S + 'not selected';
  S := S + NewLine;

  S := S + Space + 'OpenCode CLI standalone: ';
  if HasCli then S := S + 'already available'
  else if WantCli then S := S + 'download and extract on completion'
  else S := S + 'not selected';
  S := S + NewLine;

  Result := S;
end;

procedure StopRunningOpencodeUnlimited();
var
  Code, Attempt: Integer;
begin
  Log('Stopping any running Opencode Unlimited processes...');
  for Attempt := 1 to 8 do
  begin
    Exec(ExpandConstant('{sys}\taskkill.exe'),
      '/F /T /IM OpencodeUnlimited-Multi.exe', '',
      SW_HIDE, ewWaitUntilTerminated, Code);
    if Code = 128 then
      Break;
    Sleep(300);
  end;
  Log('Stop running app finished (last exit code ' + IntToStr(Code) + ').');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Ok: Boolean;
  Err: String;
begin
  Result := True;

  if (PrereqPage <> nil) and (CurPageID = PrereqPage.ID) then
  begin
    WantWarp := WarpCheck.Enabled and WarpCheck.Checked;
    WantWebView2 := WebViewCheck.Enabled and WebViewCheck.Checked;
    WantDesktop := DesktopCheck.Enabled and DesktopCheck.Checked;
    WantCli := CliCheck.Enabled and CliCheck.Checked;

    if WizardSilent then
      Exit;

    if (not HasDesktop) and (not HasCli) and (not WantDesktop) and (not WantCli) then
    begin
      if MsgBox('No OpenCode Desktop or CLI was detected and neither is selected.' + #13#10#13#10 +
                'Opencode Unlimited needs OpenCode for post-install integration. You can continue, install OpenCode later, and click "Install / Repair System" in the Control Center.' + #13#10#13#10 +
                'Continue without OpenCode?',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDNO then
      begin
        Result := False;
        Exit;
      end;
    end;

    if (not HasWarp) and (not WantWarp) then
    begin
      if MsgBox('Cloudflare WARP was not detected and is not selected for download.' + #13#10#13#10 +
                'WARP modes and the default first-run integration need Cloudflare WARP. If you continue, Opencode Unlimited will download and install WARP automatically on first launch or when "Install / Repair System" runs (Windows will ask for administrator approval once), unless you switch to Tor / Custom Proxy mode in the Control Center.' + #13#10#13#10 +
                'Continue without installing WARP during setup?',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDNO then
      begin
        Result := False;
        Exit;
      end;
    end;

    if (not HasWebView2) and (not WantWebView2) then
    begin
      if MsgBox('Microsoft Edge WebView2 Runtime was not detected and is not selected for download.' + #13#10#13#10 +
                'The Opencode Unlimited Control Center interface requires WebView2 Runtime to display.' + #13#10#13#10 +
                'Continue without installing WebView2 Runtime?',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDNO then
      begin
        Result := False;
        Exit;
      end;
    end;
    Exit;
  end;

  if CurPageID = wpReady then
  begin
    if SkipPrereqs then
    begin
      Log('Prerequisites: skipped (/SKIPPREREQS=1).');
      Exit;
    end;

    if not (WantWarp or WantWebView2 or WantDesktop or WantCli) then
    begin
      Log('Prerequisites: nothing selected for download.');
      Exit;
    end;

    DownloadPage.Clear;
    if WantWarp then
      DownloadPage.Add(URL_WARP, FILE_WARP, '');
    if WantWebView2 then
      DownloadPage.Add(URL_WEBVIEW2, FILE_WEBVIEW2, '');
    if WantDesktop then
      DownloadPage.Add(URL_DESKTOP, FILE_DESKTOP, '');
    if WantCli then
      DownloadPage.Add(URL_CLI, FILE_CLI, '');

    Log('Downloading selected prerequisites...');
    Ok := False;
    Err := '';
    if not WizardSilent then
      DownloadPage.Show;
    try
      try
        DownloadPage.Download;
        Ok := True;
        Log('Prerequisite downloads completed.');
      except
        Ok := False;
        if DownloadPage.AbortedByUser then
        begin
          Err := 'The prerequisite download was canceled.';
          Log('Prerequisite download aborted by user.');
        end
        else
        begin
          Err := 'Prerequisite download failed: ' + GetExceptionMessage + #13#10 +
                 'Last item: ' + DownloadPage.LastBaseNameOrUrl;
          Log(Err);
        end;
      end;
    finally
      if not WizardSilent then
        DownloadPage.Hide;
    end;

    if Ok then
    begin
      Result := True;
    end
    else if WizardSilent then
    begin
      Log('Silent setup: continuing; missing prerequisite installers will be reported during post-install.');
      Result := True;
    end
    else
    begin
      MsgBox(Err + #13#10#13#10 +
             'Check your internet connection and try again. Click Install to retry the download, or go Back to change your selections.',
             mbError, MB_OK);
      Result := False;
      Exit;
    end;

    if Result then
      StopRunningOpencodeUnlimited();
  end;
end;

// ---------------------------------------------------------------------
// Post-install: install selected prerequisites, then run --install
// ---------------------------------------------------------------------

procedure AddFailure(const Msg: String);
begin
  Log('WARNING: ' + Msg);
  if PostInstallFailures <> '' then
    PostInstallFailures := PostInstallFailures + #13#10 + '- ' + Msg
  else
    PostInstallFailures := '- ' + Msg;
end;

procedure InstallWarpFromTemp();
var
  Msi, Params: String;
  Code: Integer;
  Launched: Boolean;
begin
  if not WantWarp then
    Exit;
  Msi := ExpandConstant('{tmp}\') + FILE_WARP;
  if not FileExists(Msi) then
  begin
    AddFailure('Cloudflare WARP was selected but its MSI is not available in the setup temp folder.');
    Exit;
  end;
  Log('Installing Cloudflare WARP from the official MSI (Windows may ask for administrator approval)...');
  Params := '/i "' + Msi + '" /qn /norestart';
  Launched := ShellExec('runas', ExpandConstant('{sys}\msiexec.exe'), Params,
    ExpandConstant('{tmp}'), SW_HIDE, ewWaitUntilTerminated, Code);
  if not Launched then
  begin
    AddFailure('Cloudflare WARP installer could not start: ' + SysErrorMessage(Code) + ' (code ' + IntToStr(Code) + ').');
    Exit;
  end;
  if (Code = 0) or (Code = 3010) or (Code = 1641) then
    Log('Cloudflare WARP installed (MSI exit code ' + IntToStr(Code) + ').')
  else
    AddFailure('Cloudflare WARP MSI failed with exit code ' + IntToStr(Code) + '.');
end;

procedure InstallWebView2FromTemp();
var
  ExeFile: String;
  Code: Integer;
  Launched: Boolean;
begin
  if not WantWebView2 then
    Exit;
  ExeFile := ExpandConstant('{tmp}\') + FILE_WEBVIEW2;
  if not FileExists(ExeFile) then
  begin
    AddFailure('Microsoft Edge WebView2 Runtime was selected but its installer is not available in the setup temp folder.');
    Exit;
  end;
  Log('Installing Microsoft Edge WebView2 Runtime (Windows may ask for administrator approval)...');
  Launched := ShellExec('runas', ExeFile, '/silent /install',
    ExpandConstant('{tmp}'), SW_HIDE, ewWaitUntilTerminated, Code);
  if not Launched then
  begin
    AddFailure('WebView2 Runtime bootstrapper could not start: ' + SysErrorMessage(Code) + ' (code ' + IntToStr(Code) + ').');
    Exit;
  end;
  if (Code = 0) or (Code = 3010) or (Code = 1641) then
    Log('Microsoft Edge WebView2 Runtime installed (exit code ' + IntToStr(Code) + ').')
  else
    AddFailure('Microsoft Edge WebView2 Runtime bootstrapper failed with exit code ' + IntToStr(Code) + '.');
end;

procedure InstallDesktopFromTemp();
var
  ExeFile: String;
  Code: Integer;
  Launched: Boolean;
begin
  if not WantDesktop then
    Exit;
  ExeFile := ExpandConstant('{tmp}\') + FILE_DESKTOP;
  if not FileExists(ExeFile) then
  begin
    AddFailure('OpenCode Desktop was selected but its installer is not available in the setup temp folder.');
    Exit;
  end;
  Log('Installing OpenCode Desktop silently (official NSIS installer, per-user)...');
  Launched := Exec(ExeFile, '/S', ExpandConstant('{tmp}'),
    SW_HIDE, ewWaitUntilTerminated, Code);
  if not Launched then
  begin
    AddFailure('OpenCode Desktop installer could not start: ' + SysErrorMessage(Code) + ' (code ' + IntToStr(Code) + ').');
    Exit;
  end;
  if Code = 0 then
    Log('OpenCode Desktop installed (exit code 0).')
  else
    AddFailure('OpenCode Desktop installer failed with exit code ' + IntToStr(Code) + '.');
end;

procedure InstallCliFromTemp();
var
  ZipFile, DestDir, Target: String;
begin
  if not WantCli then
    Exit;
  ZipFile := ExpandConstant('{tmp}\') + FILE_CLI;
  if not FileExists(ZipFile) then
  begin
    AddFailure('OpenCode CLI was selected but its zip archive is not available in the setup temp folder.');
    Exit;
  end;
  DestDir := UserProfileDir() + '\.opencode\bin';
  Log('Extracting the standalone OpenCode CLI to ' + DestDir + '...');
  try
    ForceDirectories(DestDir);
    ExtractArchive(ZipFile, DestDir, '', False, nil);
    Target := AddBackslash(DestDir) + 'opencode.exe';
    if FileExists(Target) then
      Log('OpenCode CLI installed: ' + Target)
    else
      AddFailure('OpenCode CLI archive was extracted, but opencode.exe was not found in ' + DestDir + '.');
  except
    AddFailure('OpenCode CLI extraction failed: ' + GetExceptionMessage);
  end;
end;

procedure RunSystemIntegration();
var
  ExePath, CmdPath: String;
  Code: Integer;
  Launched: Boolean;
begin
  ExePath := ExpandConstant('{app}\OpencodeUnlimited-Multi.exe');
  if not FileExists(ExePath) then
  begin
    AddFailure('Installed executable not found: ' + ExePath);
    Exit;
  end;
  CmdPath := ExpandConstant('{tmp}\run-post-install.cmd');
  SaveStringToFile(CmdPath,
    '@echo off' + #13#10 +
    'set "PYINSTALLER_RESET_ENVIRONMENT=1"' + #13#10 +
    'set "_PYI_ARCHIVE_FILE="' + #13#10 +
    'set "_PYI_APPLICATION_HOME_DIR="' + #13#10 +
    'set "_PYI_PARENT_PROCESS_LEVEL="' + #13#10 +
    'set "_PYI_SPLASH_IPC="' + #13#10 +
    'set "_MEIPASS2="' + #13#10 +
    '"' + ExePath + '" --install' + #13#10 +
    'exit /b %ERRORLEVEL%' + #13#10, False);
  Log('Running post-install integration: "' + ExePath + '" --install');
  Launched := Exec(ExpandConstant('{sys}\cmd.exe'),
    '/D /S /C "' + CmdPath + '"', ExpandConstant('{app}'),
    SW_HIDE, ewWaitUntilTerminated, Code);
  if not Launched then
  begin
    AddFailure('Post-install integration could not start: ' + SysErrorMessage(Code) + ' (code ' + IntToStr(Code) + ').');
    Exit;
  end;
  if Code = 0 then
    Log('Post-install integration completed successfully.')
  else
  begin
    Log('Post-install integration returned exit code ' + IntToStr(Code) + '.');
    AddFailure('Post-install integration (--install) exited with code ' + IntToStr(Code) +
      '. Open the Control Center and click "Install / Repair System" to retry. Details: ' +
      ExpandConstant('{localappdata}\opencode-unlimited\logs\install.log'));
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    StopRunningOpencodeUnlimited();

  if CurStep = ssPostInstall then
  begin
    PostInstallFailures := '';
    Log('Post-install: installing selected prerequisites and running system integration.');
    if SkipPrereqs then
    begin
      Log('Prerequisites: skipping installs (/SKIPPREREQS=1).');
    end
    else
    begin
      InstallWarpFromTemp();
      InstallWebView2FromTemp();
      InstallDesktopFromTemp();
      InstallCliFromTemp();
    end;
    RunSystemIntegration();

    if PostInstallFailures <> '' then
    begin
      Log('Post-install warnings:' + #13#10 + PostInstallFailures);
      if not WizardSilent then
        SuppressibleMsgBox('Opencode Unlimited was installed, but some post-install steps need attention:' + #13#10#13#10 +
          PostInstallFailures + #13#10#13#10 +
          'You can retry those steps any time from the Control Center using "Install / Repair System".',
          mbError, MB_OK, IDOK);
    end
    else
      Log('Post-install finished without warnings.');
  end;
end;
