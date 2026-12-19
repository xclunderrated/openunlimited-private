<#
.SYNOPSIS
    Builds the Opencode Unlimited installer from installer\OpencodeUnlimited-Setup.iss.
.DESCRIPTION
    Requires OpencodeUnlimited-Multi.exe (build it first with build_multi_exe.ps1).
    Without -Bundled, produces dist\OpencodeUnlimited-Setup.exe, which downloads
    missing prerequisites from their official sources during setup.
    With -Bundled, downloads the official prerequisite packages (if needed) and
    produces dist\OpencodeUnlimited-Setup-Offline.exe with everything embedded.
    Inno Setup 7 is located automatically; if missing, the script installs it
    per-user from the official installer, with winget as a fallback.
.PARAMETER ISCC
    Path to ISCC.exe (Inno Setup 7). Defaults to ISCC_PATH or auto-detection.
.PARAMETER Bundled
    Build the offline installer with Cloudflare WARP, WebView2, OpenCode Desktop,
    and the OpenCode CLI zip embedded.
.PARAMETER ForcePrereqDownload
    Re-download the bundled prerequisite packages even if valid copies exist.
#>
[CmdletBinding()]
param(
    [string]$ISCC = $env:ISCC_PATH,
    [switch]$Bundled,
    [switch]$ForcePrereqDownload
)

$ErrorActionPreference = "Stop"
$InstallerDir = $PSScriptRoot
if (-not $InstallerDir) {
    $InstallerDir = Split-Path -Parent $MyInvocation.MyCommand.Path
}
$Root = Split-Path -Parent $InstallerDir
$IssPath = Join-Path $InstallerDir "OpencodeUnlimited-Setup.iss"
$RootExe = Join-Path $Root "OpencodeUnlimited-Multi.exe"
$PayloadDir = Join-Path $InstallerDir "payload"
$PayloadExe = Join-Path $PayloadDir "OpencodeUnlimited-Multi.exe"
if ($Bundled) {
    $OutExe = Join-Path $Root "dist\OpencodeUnlimited-Setup-Offline.exe"
} else {
    $OutExe = Join-Path $Root "dist\OpencodeUnlimited-Setup.exe"
}

function Find-ISCC {
    param([string]$Preferred)
    if ($Preferred -and (Test-Path -LiteralPath $Preferred)) {
        return (Resolve-Path -LiteralPath $Preferred).Path
    }
    $bases = @(
        (Join-Path $env:LOCALAPPDATA "Programs"),
        $env:ProgramFiles,
        ${env:ProgramFiles(x86)}
    ) | Where-Object { $_ }
    # This installer script requires Inno Setup 7 (SetupArchitecture, HKEY, ...).
    foreach ($base in $bases) {
        $candidate = Join-Path (Join-Path $base "Inno Setup 7") "ISCC.exe"
        if (Test-Path -LiteralPath $candidate) {
            return $candidate
        }
    }
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd -and $cmd.Source -and (Test-Path -LiteralPath $cmd.Source)) {
        $ver = (Get-Item -LiteralPath $cmd.Source).VersionInfo
        if ($ver.ProductMajorPart -ge 7 -or $ver.FileMajorPart -ge 7) {
            return $cmd.Source
        }
    }
    # Registry fallback: locate an Inno Setup 7 installation by its uninstall entry.
    $regRoots = @(
        "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*"
    )
    foreach ($reg in $regRoots) {
        $entries = Get-ItemProperty -Path $reg -ErrorAction SilentlyContinue |
            Where-Object { $_.DisplayName -match 'Inno Setup.*\b7\.' -and $_.InstallLocation }
        foreach ($entry in $entries) {
            $candidate = Join-Path $entry.InstallLocation "ISCC.exe"
            if (Test-Path -LiteralPath $candidate) {
                return $candidate
            }
        }
    }
    return $null
}

if (-not (Test-Path -LiteralPath $IssPath)) {
    throw "Installer script not found: $IssPath"
}

if (Test-Path -LiteralPath $RootExe) {
    New-Item -ItemType Directory -Force -Path $PayloadDir | Out-Null
    Copy-Item -LiteralPath $RootExe -Destination $PayloadExe -Force
}
if (-not (Test-Path -LiteralPath $PayloadExe)) {
    throw "Missing installer payload. Run .\build_multi_exe.ps1 first (expected $RootExe)."
}

if ($Bundled) {
    $FetchScript = Join-Path $InstallerDir "fetch_prereqs.ps1"
    if (-not (Test-Path -LiteralPath $FetchScript)) {
        throw "Bundled prerequisite downloader not found: $FetchScript"
    }
    $PrereqDir = Join-Path $InstallerDir "prereqs"
    Write-Host "Preparing bundled prerequisite packages in $PrereqDir ..." -ForegroundColor Cyan
    & $FetchScript -DestDir $PrereqDir -Force:$ForcePrereqDownload
}

$IsccExe = Find-ISCC -Preferred $ISCC
if (-not $IsccExe) {
    Write-Host "Inno Setup not found - downloading the official installer (per-user install)..." -ForegroundColor Cyan
    $setup = Join-Path $env:TEMP "innosetup-7-official.exe"
    $url = "https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe"
    $downloaded = $false
    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($curl) {
        & $curl.Source -fsSL --retry 2 --output $setup $url
        if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $setup) -and ((Get-Item -LiteralPath $setup).Length -gt 1MB)) {
            $downloaded = $true
        } else {
            Remove-Item -LiteralPath $setup -Force -ErrorAction SilentlyContinue
        }
        if (-not $downloaded) {
            # Retry directly if a local proxy environment variable is stale/broken.
            & $curl.Source -fsSL --noproxy "*" --retry 2 --output $setup $url
            if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $setup) -and ((Get-Item -LiteralPath $setup).Length -gt 1MB)) {
                $downloaded = $true
            } else {
                Remove-Item -LiteralPath $setup -Force -ErrorAction SilentlyContinue
            }
        }
    }
    if (-not $downloaded) {
        $oldProxy = $env:HTTP_PROXY; $oldHttpsProxy = $env:HTTPS_PROXY
        $env:HTTP_PROXY = $null; $env:HTTPS_PROXY = $null
        try {
            Invoke-WebRequest -Uri $url -OutFile $setup -UseBasicParsing
        } catch {
            Remove-Item -LiteralPath $setup -Force -ErrorAction SilentlyContinue
        } finally {
            if ($oldProxy) { $env:HTTP_PROXY = $oldProxy }
            if ($oldHttpsProxy) { $env:HTTPS_PROXY = $oldHttpsProxy }
        }
        $downloaded = (Test-Path -LiteralPath $setup) -and ((Get-Item -LiteralPath $setup).Length -gt 1MB)
    }
    if ($downloaded) {
        $proc = Start-Process -FilePath $setup -ArgumentList "/VERYSILENT", "/CURRENTUSER", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-" -Wait -PassThru
        Remove-Item -LiteralPath $setup -Force -ErrorAction SilentlyContinue
        if ($proc.ExitCode -ne 0) {
            Write-Warning "Per-user Inno Setup installer exited with code $($proc.ExitCode); trying winget..."
        }
        $IsccExe = Find-ISCC
    }
}
if (-not $IsccExe) {
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($winget) {
        Write-Host "Installing Inno Setup via winget..." -ForegroundColor Cyan
        & $winget.Source install --id JRSoftware.InnoSetup.7 --exact --silent --accept-package-agreements --accept-source-agreements
        $IsccExe = Find-ISCC
    }
}
if (-not $IsccExe) {
    throw "ISCC.exe was not found. Install Inno Setup 7 from https://jrsoftware.org/isdl.php or pass -ISCC 'C:\path\to\ISCC.exe'."
}

Write-Host "Building installer with $IsccExe ..." -ForegroundColor Cyan
Push-Location $InstallerDir
try {
    $IsccArgs = @()
    if ($Bundled) {
        $IsccArgs += "/DBundledPrereqs=1"
    }
    $IsccArgs += $IssPath
    & $IsccExe @IsccArgs
    $Rc = $LASTEXITCODE
    if ($Rc -ne 0) {
        throw "ISCC.exe exited with code $Rc"
    }
} finally {
    Pop-Location
}
if (-not (Test-Path -LiteralPath $OutExe)) {
    throw "Expected installer output missing: $OutExe"
}
$SizeMB = [math]::Round((Get-Item -LiteralPath $OutExe).Length / 1MB, 2)
Write-Host "Successfully built installer: $OutExe ($SizeMB MB)" -ForegroundColor Green
