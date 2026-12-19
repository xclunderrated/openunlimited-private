<#
.SYNOPSIS
    Builds Opencode Unlimited for Windows (portable app and optional installer).
.DESCRIPTION
    By default this builds OpencodeUnlimited-Multi.exe in the repository root and
    updates the installer payload.

    -Installer builds the online installer (dist\OpencodeUnlimited-Setup.exe) after
    building the app. Add -Bundled to download/validate the official prerequisites
    and build the offline installer (dist\OpencodeUnlimited-Setup-Offline.exe).
.PARAMETER Installer
    Also build the Windows installer after building the app.
.PARAMETER InstallerOnly
    Skip building the app and build the installer from the existing installer payload.
    Implies -Installer.
.PARAMETER Bundled
    Build the offline installer with Cloudflare WARP, WebView2, OpenCode Desktop,
    and the OpenCode CLI zip embedded. Implies -Installer.
.PARAMETER ReinstallDeps
    Force reinstall of Python build dependencies in .venv.
.PARAMETER OutputDir
    Build only the portable app into a different folder without touching the root
    exe or installer payload. Cannot be combined with -Installer.
.PARAMETER ISCC
    Path to ISCC.exe (Inno Setup 7). Defaults to ISCC_PATH or auto-detection.
.PARAMETER ForcePrereqDownload
    Re-download bundled prerequisite packages even if valid copies exist.
#>
[CmdletBinding()]
param(
    [switch]$Installer,
    [switch]$InstallerOnly,
    [switch]$Bundled,
    [switch]$ReinstallDeps,
    [string]$OutputDir = "",
    [string]$ISCC = $env:ISCC_PATH,
    [switch]$ForcePrereqDownload,
    # Internal parameters used for parallel prerequisite download workers.
    [switch]$DownloadWorker,
    [string]$DownloadPackage = "",
    [string]$DownloadDest = ""
)

$ErrorActionPreference = "Stop"

# Ignore stale proxy environment variables (for example a local app proxy that is not running).
foreach ($name in @("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")) {
    Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
}

if ($ForcePrereqDownload) { $Bundled = $true }
if ($InstallerOnly) { $Installer = $true }
if ($Bundled) { $Installer = $true }

$Root = $PSScriptRoot
if (-not $Root) {
    if ($MyInvocation.MyCommand.Path) {
        $Root = Split-Path -Parent $MyInvocation.MyCommand.Path
    } else {
        $Root = (Get-Location).Path
    }
}
$SrcDir = Join-Path $Root "src"

# ---------------------------------------------------------------------------
# Offline installer prerequisites
# ---------------------------------------------------------------------------

$PrereqPackages = @(
    @{
        Name     = "Cloudflare_WARP_Release-x64.msi"
        Label    = "Cloudflare WARP (official MSI)"
        Urls     = @(
            "https://downloads.cloudflareclient.com/v1/download/windows/ga"
        )
        Kind     = "msi"
        MinBytes = 20MB
        MaxBytes = 512MB
    },
    @{
        Name     = "MicrosoftEdgeWebview2Setup.exe"
        Label    = "Microsoft Edge WebView2 Runtime (Evergreen Standalone x64)"
        Urls     = @(
            "https://go.microsoft.com/fwlink/?linkid=2124701"
        )
        Kind     = "pe"
        MinBytes = 50MB
        MaxBytes = 1024MB
    },
    @{
        Name     = "OpencodeDesktop-Setup.exe"
        Label    = "OpenCode Desktop (official installer)"
        Urls     = @(
            "https://opencode.ai/update/api/latest/desktop/opencode/opencode-desktop-win-x64.exe",
            "https://github.com/anomalyco/opencode/releases/latest/download/opencode-desktop-win-x64.exe"
        )
        Kind     = "pe"
        MinBytes = 20MB
        MaxBytes = 1024MB
    },
    @{
        Name     = "opencode-windows-x64.zip"
        Label    = "OpenCode CLI (official standalone zip)"
        Urls     = @(
            "https://github.com/anomalyco/opencode/releases/latest/download/opencode-windows-x64.zip",
            "https://opencode.ai/update/api/latest/cli/opencode/opencode-windows-x64.zip"
        )
        Kind     = "zip"
        MinBytes = 10MB
        MaxBytes = 1024MB
    }
)

function Test-PrereqFile {
    param(
        [string]$Path,
        [string]$Kind,
        [long]$MinBytes,
        [long]$MaxBytes
    )
    if (-not (Test-Path -LiteralPath $Path)) {
        return "file is missing"
    }
    $item = Get-Item -LiteralPath $Path
    if ($item.Length -lt $MinBytes) {
        return ("file is too small ({0} bytes, expected at least {1})" -f $item.Length, $MinBytes)
    }
    if ($item.Length -gt $MaxBytes) {
        return ("file is unexpectedly large ({0} bytes, expected at most {1})" -f $item.Length, $MaxBytes)
    }

    $buffer = New-Object byte[] 8
    $stream = [System.IO.File]::Open($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
    try {
        $read = $stream.Read($buffer, 0, 8)
    } finally {
        $stream.Dispose()
    }

    switch ($Kind) {
        "msi" {
            $expected = @(0xD0, 0xCF, 0x11, 0xE0, 0xA1, 0xB1, 0x1A, 0xE1)
            if ($read -lt $expected.Length) {
                return "file is not a valid Windows Installer (MSI) package"
            }
            for ($i = 0; $i -lt $expected.Length; $i++) {
                if ($buffer[$i] -ne $expected[$i]) {
                    return "file is not a valid Windows Installer (MSI) package"
                }
            }
        }
        "pe" {
            if (($read -lt 2) -or ($buffer[0] -ne 0x4D) -or ($buffer[1] -ne 0x5A)) {
                return "file is not a valid Windows executable"
            }
        }
        "zip" {
            if (($read -lt 4) -or ($buffer[0] -ne 0x50) -or ($buffer[1] -ne 0x4B) -or ($buffer[2] -ne 0x03) -or ($buffer[3] -ne 0x04)) {
                return "file is not a valid zip archive"
            }
        }
        default {
            return "unknown package kind '$Kind'"
        }
    }
    return $null
}

function Invoke-PrereqWebRequest {
    param([string]$Uri, [string]$OutFile)
    $saved = @{}
    foreach ($name in @("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")) {
        $saved[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
        [Environment]::SetEnvironmentVariable($name, $null, "Process")
    }
    try {
        Invoke-WebRequest -Uri $Uri -OutFile $OutFile -UseBasicParsing
    } finally {
        foreach ($name in $saved.Keys) {
            [Environment]::SetEnvironmentVariable($name, $saved[$name], "Process")
        }
    }
}

function Save-PrereqPackage {
    param(
        [hashtable]$Package,
        [string]$Destination
    )
    $temp = "$Destination.download"
    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    $errors = @()
    $firstUrl = $true

    foreach ($url in $Package.Urls) {
        $resume = $false
        if (Test-Path -LiteralPath $temp) {
            $partialBytes = (Get-Item -LiteralPath $temp).Length
            if ($firstUrl -and $partialBytes -gt 0) {
                $resume = $true
                Write-Host ("  Resuming partial download ({0} MB)..." -f [math]::Round($partialBytes / 1MB, 1)) -ForegroundColor DarkGray
            } else {
                Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue
            }
        }
        Write-Host ("Downloading {0}..." -f $Package.Label) -ForegroundColor Cyan
        $downloaded = $false

        if ($curl) {
            $curlArgs = @(
                "--fail", "--location", "--silent", "--show-error", "--noproxy", "*",
                "--connect-timeout", "30", "--max-time", "3600",
                "--speed-limit", "1024", "--speed-time", "45",
                "--retry", "4", "--retry-delay", "3", "--retry-connrefused"
            )
            if ($resume) {
                $curlArgs += @("--continue-at", "-")
            }
            $curlArgs += @("--output", $temp, $url)
            & $curl.Source @curlArgs
            $downloaded = ($LASTEXITCODE -eq 0) -and (Test-Path -LiteralPath $temp)
            if (-not $downloaded) {
                $errors += ("{0}: curl exit code {1}" -f $url, $LASTEXITCODE)
                Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue
            }
        }
        $firstUrl = $false

        if (-not $downloaded) {
            Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue
            try {
                Invoke-PrereqWebRequest -Uri $url -OutFile $temp
                $downloaded = (Test-Path -LiteralPath $temp) -and ((Get-Item -LiteralPath $temp).Length -gt $Package.MinBytes)
                if (-not $downloaded) {
                    $errors += ("{0}: downloaded file validation failed" -f $url)
                }
            } catch {
                $errors += ("{0}: {1}" -f $url, $_.Exception.Message)
            }
            if (-not $downloaded) {
                Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue
                continue
            }
        }

        $problem = Test-PrereqFile -Path $temp -Kind $Package.Kind -MinBytes $Package.MinBytes -MaxBytes $Package.MaxBytes
        if ($problem) {
            $errors += ("{0}: downloaded file is invalid ({1})" -f $url, $problem)
            Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue
            continue
        }

        Move-Item -LiteralPath $temp -Destination $Destination -Force
        $size = [math]::Round((Get-Item -LiteralPath $Destination).Length / 1MB, 1)
        Write-Host ("  Saved {0} from {1} ({2} MB)" -f $Destination, $url, $size) -ForegroundColor Green
        return
    }

    throw ("Download failed for {0}: {1}" -f $Package.Label, ($errors -join ' | '))
}

if ($DownloadWorker) {
    if (-not $DownloadDest) {
        throw "-DownloadDest is required for -DownloadWorker."
    }
    $chosen = @($PrereqPackages | Where-Object { $_.Name -eq $DownloadPackage })
    if ($chosen.Count -eq 0) {
        throw "Unknown prerequisite package: $DownloadPackage"
    }
    New-Item -ItemType Directory -Force -Path $DownloadDest | Out-Null
    $destination = Join-Path $DownloadDest $chosen[0].Name
    $problem = Test-PrereqFile -Path $destination -Kind $chosen[0].Kind -MinBytes $chosen[0].MinBytes -MaxBytes $chosen[0].MaxBytes
    if ($ForcePrereqDownload -or $problem) {
        Remove-Item -LiteralPath $destination -Force -ErrorAction SilentlyContinue
        Save-PrereqPackage -Package $chosen[0] -Destination $destination
    }
    exit 0
}

function Invoke-PrereqPreparation {
    param(
        [string]$DestDir,
        [switch]$Force
    )
    New-Item -ItemType Directory -Force -Path $DestDir | Out-Null

    $pending = @()
    foreach ($package in $PrereqPackages) {
        $destination = Join-Path $DestDir $package.Name
        $problem = Test-PrereqFile -Path $destination -Kind $package.Kind -MinBytes $package.MinBytes -MaxBytes $package.MaxBytes
        if ($Force -or $problem) {
            if ($problem) {
                Write-Host ("Replacing {0}: {1}" -f $package.Name, $problem) -ForegroundColor Yellow
            } else {
                Write-Host ("Refreshing {0} (-ForcePrereqDownload)" -f $package.Name) -ForegroundColor Yellow
            }
            Remove-Item -LiteralPath $destination -Force -ErrorAction SilentlyContinue
            $pending += [pscustomobject]@{ Package = $package; Destination = $destination }
        } else {
            $size = [math]::Round((Get-Item -LiteralPath $destination).Length / 1MB, 1)
            Write-Host ("Using existing {0} ({1} MB)" -f $package.Name, $size) -ForegroundColor DarkGray
        }
    }

    if ($pending.Count -gt 1) {
        $jobMap = @()
        Write-Host ("Downloading {0} packages in parallel: {1}" -f $pending.Count, (($pending | ForEach-Object { $_.Package.Name }) -join ', ')) -ForegroundColor Cyan
        foreach ($item in $pending) {
            $packageName = $item.Package.Name
            $job = Start-Job -ScriptBlock {
                param($ScriptPath, $Dest, $Name, [bool]$ForceFlag)
                $workerArgs = @(
                    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $ScriptPath,
                    "-DownloadWorker", "-DownloadPackage", $Name, "-DownloadDest", $Dest
                )
                if ($ForceFlag) {
                    $workerArgs += "-ForcePrereqDownload"
                }
                $workerOutput = & powershell.exe @workerArgs 2>&1
                $workerCode = $LASTEXITCODE
                $workerOutput | ForEach-Object { Write-Output $_ }
                if ($workerCode -ne 0) {
                    throw "download worker exited with code $workerCode"
                }
            } -ArgumentList @($PSCommandPath, $DestDir, $packageName, [bool]$Force)
            $jobMap += [pscustomobject]@{ Job = $job; Name = $packageName; Destination = $item.Destination }
        }

        while (@($jobMap | Where-Object { $_.Job.State -eq "Running" -or $_.Job.State -eq "NotStarted" }).Count -gt 0) {
            $runningJobs = @($jobMap | Where-Object { $_.Job.State -eq "Running" -or $_.Job.State -eq "NotStarted" } | ForEach-Object { $_.Job })
            Wait-Job -Job $runningJobs -Any -Timeout 15 | Out-Null
            $progress = @()
            foreach ($entry in $jobMap) {
                if ($entry.Job.State -eq "Running") {
                    $partial = Get-Item -LiteralPath ($entry.Destination + ".download") -ErrorAction SilentlyContinue
                    $mb = if ($partial) { [math]::Round($partial.Length / 1MB, 1) } else { 0 }
                    $progress += ("{0}: {1} MB" -f $entry.Name, $mb)
                }
            }
            if ($progress.Count -gt 0) {
                Write-Host ("  " + ($progress -join " | ")) -ForegroundColor DarkGray
            }
        }

        $failures = @()
        foreach ($entry in $jobMap) {
            if ($entry.Job.State -eq "Completed") {
                Receive-Job -Job $entry.Job -InformationAction Continue | Out-Null
            } else {
                $reason = $entry.Job.ChildJobs[0].JobStateInfo.Reason
                $message = if ($reason) { $reason.Message } else { "worker ended in state $($entry.Job.State)" }
                $failures += ("{0}: {1}" -f $entry.Name, $message)
                try { Receive-Job -Job $entry.Job -InformationAction Continue -ErrorAction Continue | Out-Null } catch { }
            }
            Remove-Job -Job $entry.Job -Force -ErrorAction SilentlyContinue
        }
        if ($failures.Count -gt 0) {
            throw ("One or more prerequisite downloads failed: " + ($failures -join "; "))
        }
    } elseif ($pending.Count -eq 1) {
        Save-PrereqPackage -Package $pending[0].Package -Destination $pending[0].Destination
    }

    $manifest = @()
    foreach ($package in $PrereqPackages) {
        $destination = Join-Path $DestDir $package.Name
        $problem = Test-PrereqFile -Path $destination -Kind $package.Kind -MinBytes $package.MinBytes -MaxBytes $package.MaxBytes
        if ($problem) {
            throw ("Prerequisite package {0} is not ready: {1}" -f $package.Name, $problem)
        }
        $item = Get-Item -LiteralPath $destination
        $manifest += [pscustomobject]@{
            name   = $package.Name
            label  = $package.Label
            urls   = @($package.Urls)
            bytes  = $item.Length
            sha256 = (Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash
        }
    }

    $manifestPath = Join-Path $DestDir "manifest.json"
    $manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $manifestPath -Encoding UTF8
    Write-Host ("Prerequisite packages ready in {0}" -f $DestDir) -ForegroundColor Green
    Write-Host ("Manifest: {0}" -f $manifestPath) -ForegroundColor Green
}

# ---------------------------------------------------------------------------
# Installer build helpers
# ---------------------------------------------------------------------------

function Find-InnoCompiler {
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

function Resolve-InnoCompiler {
    param([string]$Preferred)
    $isccExe = Find-InnoCompiler -Preferred $Preferred
    if (-not $isccExe) {
        Write-Host "Inno Setup not found - downloading the official installer (per-user install)..." -ForegroundColor Cyan
        $setup = Join-Path $env:TEMP "innosetup-7-official.exe"
        $url = "https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe"
        $downloaded = $false
        $curl = Get-Command curl.exe -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($curl) {
            & $curl.Source -fsSL --noproxy "*" --retry 2 --output $setup $url
            if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $setup) -and ((Get-Item -LiteralPath $setup).Length -gt 1MB)) {
                $downloaded = $true
            } else {
                Remove-Item -LiteralPath $setup -Force -ErrorAction SilentlyContinue
            }
        }
        if (-not $downloaded) {
            try {
                Invoke-PrereqWebRequest -Uri $url -OutFile $setup
                $downloaded = (Test-Path -LiteralPath $setup) -and ((Get-Item -LiteralPath $setup).Length -gt 1MB)
            } catch {
                Remove-Item -LiteralPath $setup -Force -ErrorAction SilentlyContinue
            }
        }
        if ($downloaded) {
            $proc = Start-Process -FilePath $setup -ArgumentList "/VERYSILENT", "/CURRENTUSER", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-" -Wait -PassThru
            Remove-Item -LiteralPath $setup -Force -ErrorAction SilentlyContinue
            if ($proc.ExitCode -ne 0) {
                Write-Warning "Per-user Inno Setup installer exited with code $($proc.ExitCode); trying winget..."
            }
            $isccExe = Find-InnoCompiler
        }
    }
    if (-not $isccExe) {
        $winget = Get-Command winget.exe -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($winget) {
            Write-Host "Installing Inno Setup via winget..." -ForegroundColor Cyan
            & $winget.Source install --id JRSoftware.InnoSetup.7 --exact --silent --accept-package-agreements --accept-source-agreements
            $isccExe = Find-InnoCompiler
        }
    }
    if (-not $isccExe) {
        throw "ISCC.exe was not found. Install Inno Setup 7 from https://jrsoftware.org/isdl.php or pass -ISCC 'C:\path\to\ISCC.exe'."
    }
    return $isccExe
}

# ---------------------------------------------------------------------------
# Portable app build
# ---------------------------------------------------------------------------

if ($OutputDir -and ($Installer -or $InstallerOnly)) {
    throw "-OutputDir cannot be combined with -Installer, -InstallerOnly or -Bundled."
}
if ($InstallerOnly) {
    $ExistingPayload = Join-Path $Root "installer\payload\OpencodeUnlimited-Multi.exe"
    if (-not (Test-Path -LiteralPath $ExistingPayload)) {
        throw "Installer payload not found: $ExistingPayload. Run .\build.ps1 first."
    }
    $SizeMB = [math]::Round((Get-Item -LiteralPath $ExistingPayload).Length / 1MB, 2)
    Write-Host "Using existing installer payload: $ExistingPayload ($SizeMB MB)" -ForegroundColor DarkGray
} else {
if (-not (Test-Path (Join-Path $SrcDir "avatar_ui.py"))) {
    throw "Source directory not found: $SrcDir"
}

$SpecWork = Join-Path $Root ".build-tmp"
if ($OutputDir) {
    New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
    $DistDir = (Resolve-Path -LiteralPath $OutputDir).Path
    $UpdatePayload = $false
} else {
    $DistDir = $Root
    $UpdatePayload = $true
}
$VenvDir = Join-Path $Root ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"

function Resolve-BasePython {
    if ($env:OUC_PYTHON -and (Test-Path $env:OUC_PYTHON)) {
        return $env:OUC_PYTHON
    }
    $py = Get-Command py.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($py) {
        foreach ($ver in @("-3.12", "-3.11", "-3.10", "-3")) {
            try {
                $out = & $py.Source $ver -c "import sys; print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $out) {
                    $candidate = ($out | Select-Object -Last 1).Trim()
                    if ($candidate -and (Test-Path $candidate)) {
                        return $candidate
                    }
                }
            } catch { }
        }
    }
    foreach ($name in @("python.exe", "python3.exe", "python")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd -and $cmd.Source) {
            return $cmd.Source
        }
    }
    throw "Python 3.10+ was not found. Install Python 3.12 x64 from https://www.python.org/downloads/ and re-run."
}

if (-not (Test-Path $VenvPython)) {
    $BasePython = Resolve-BasePython
    if ($BasePython -like "*\WindowsApps\*") {
        throw "Only the Windows Store Python alias was found. Install Python 3.12 x64 from https://www.python.org/downloads/ (check 'Add python.exe to PATH') and re-run."
    }
    & $BasePython -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
    if ($LASTEXITCODE -ne 0) {
        throw "Python 3.10 or newer is required (Python 3.12 recommended)."
    }
    Write-Host "Creating local virtual environment at $VenvDir ..." -ForegroundColor Cyan
    & $BasePython -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create virtual environment at $VenvDir"
    }
}

$ReqPath = Join-Path $Root "requirements.txt"
$ReqHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $ReqPath).Hash
$StampPath = Join-Path $VenvDir ".requirements.sha256"
$NeedDeps = [bool]$ReinstallDeps
if (-not (Test-Path $StampPath)) {
    $NeedDeps = $true
} elseif (((Get-Content -LiteralPath $StampPath -Raw -ErrorAction SilentlyContinue) + "").Trim() -ne $ReqHash) {
    $NeedDeps = $true
}
if (-not $NeedDeps) {
    & $VenvPython -c "import PyInstaller, webview, pythonnet, clr_loader, psutil" 2>$null
    if ($LASTEXITCODE -ne 0) {
        $NeedDeps = $true
    }
}
if ($NeedDeps) {
    Write-Host "Installing/updating Python build dependencies..." -ForegroundColor Cyan
    & $VenvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed with exit code $LASTEXITCODE" }
    & $VenvPython -m pip install -r $ReqPath
    if ($LASTEXITCODE -ne 0) { throw "pip install -r requirements.txt failed with exit code $LASTEXITCODE" }
    Set-Content -LiteralPath $StampPath -Value $ReqHash -Encoding ascii -NoNewline
}

$PyInstaller = Join-Path $VenvDir "Scripts\pyinstaller.exe"
if (-not (Test-Path $PyInstaller)) {
    throw "pyinstaller.exe not found in venv at $PyInstaller"
}
if (Test-Path $SpecWork) { Remove-Item $SpecWork -Recurse -Force -ErrorAction SilentlyContinue }
New-Item -ItemType Directory -Force -Path $SpecWork | Out-Null

# Dynamically locate webview, pythonnet, and clr_loader packages from the venv.
$WebviewDir = ((& $VenvPython -c "import webview, os; print(os.path.dirname(webview.__file__))") | Select-Object -Last 1).Trim()
$PythonnetDir = ((& $VenvPython -c "import pythonnet, os; print(os.path.dirname(pythonnet.__file__))") | Select-Object -Last 1).Trim()
$ClrLoaderDir = ((& $VenvPython -c "import clr_loader, os; print(os.path.dirname(clr_loader.__file__))") | Select-Object -Last 1).Trim()

$WvHooks = Join-Path $WebviewDir "__pyinstaller"
$PnHooks = Join-Path $PythonnetDir "_pyinstaller"

$Excludes = @(
    "torch", "torchvision", "ultralytics", "cv2", "numpy", "pandas", "scipy",
    "matplotlib", "scikit-learn", "sklearn", "sympy", "pyarrow", "polars",
    "streamlit", "selenium", "frida", "PIL", "yfinance", "sqlalchemy",
    "uvicorn", "starlette", "Flask", "altair", "plotly", "networkx",
    "webview.platforms.android", "webview.platforms.gtk", "webview.platforms.qt", "webview.platforms.cocoa"
)

$IconPath = Join-Path $SrcDir "assets\avatar.ico"
if (-not (Test-Path $IconPath)) {
    throw "Application icon not found: $IconPath"
}

$ArgsList = @(
    "--noconfirm",
    "--clean",
    "--onefile",
    "--windowed",
    "--name", "OpencodeUnlimited-Multi",
    "--icon", $IconPath,
    "--distpath", $DistDir,
    "--workpath", (Join-Path $SpecWork "work"),
    "--specpath", $SpecWork,
    "--paths", $SrcDir,
    "--collect-all", "webview",
    "--collect-all", "pythonnet",
    "--collect-all", "clr_loader",
    "--add-data", ((Join-Path $SrcDir "ui\index.html") + ";src\ui"),
    "--add-data", ((Join-Path $SrcDir "ui\index.html") + ";windows\ui"),
    "--add-data", ((Join-Path $SrcDir "ui\index.html") + ";ui"),
    "--add-data", ((Join-Path $SrcDir "assets\avatar.ico") + ";src\assets"),
    "--add-data", ((Join-Path $SrcDir "assets\avatar.ico") + ";windows\assets"),
    "--add-data", ((Join-Path $SrcDir "assets\avatar.ico") + ";assets"),
    "--add-data", ((Join-Path $SrcDir "*.py") + ";src"),
    "--add-data", ((Join-Path $SrcDir "*.py") + ";windows"),
    "--add-data", ((Join-Path $WebviewDir "lib") + ";webview\lib"),
    "--add-data", ((Join-Path $WebviewDir "js") + ";webview\js"),
    "--add-data", ((Join-Path $WebviewDir "lib\runtimes") + ";runtimes"),
    "--add-data", ((Join-Path $WebviewDir "lib\Microsoft.Web.WebView2.Core.dll") + ";."),
    "--add-data", ((Join-Path $WebviewDir "lib\Microsoft.Web.WebView2.WinForms.dll") + ";."),
    "--add-data", ((Join-Path $WebviewDir "lib\WebBrowserInterop.x64.dll") + ";."),
    "--add-data", ((Join-Path $WebviewDir "lib\runtimes\win-x64\native\WebView2Loader.dll") + ";."),
    "--hidden-import", "webview",
    "--hidden-import", "webview.platforms.winforms",
    "--hidden-import", "webview.platforms.edgechromium",
    "--hidden-import", "clr",
    "--hidden-import", "pythonnet",
    "--hidden-import", "clr_loader",
    "--hidden-import", "bottle",
    "--hidden-import", "psutil",
    "--hidden-import", "ouc_common",
    "--hidden-import", "warp_installer",
    "--hidden-import", "ouc_firewall",
    "--hidden-import", "zen_proxy",
    "--hidden-import", "zen_lane",
    "--hidden-import", "warp_keeper",
    "--hidden-import", "zen_guard",
    "--hidden-import", "zen_hop",
    "--hidden-import", "doctor",
    "--hidden-import", "tor_manager",
    "--hidden-import", "proxy_chain",
    "--hidden-import", "clean_endpoint",
    "--hidden-import", "auto_resume"
)

if (Test-Path $WvHooks) {
    $ArgsList += @("--additional-hooks-dir", $WvHooks)
}
if (Test-Path $PnHooks) {
    $ArgsList += @("--additional-hooks-dir", $PnHooks)
}
foreach ($ex in $Excludes) {
    $ArgsList += @("--exclude-module", $ex)
}
$ArgsList += (Join-Path $SrcDir "avatar_ui.py")

Write-Host "Building OpencodeUnlimited-Multi.exe..." -ForegroundColor Cyan
& $PyInstaller @ArgsList
$BuildRc = $LASTEXITCODE
if ($BuildRc -ne 0) {
    throw "PyInstaller exited with code $BuildRc"
}

$OutExe = Join-Path $DistDir "OpencodeUnlimited-Multi.exe"
if (-not (Test-Path $OutExe)) {
    throw "Expected output executable missing: $OutExe"
}

# Keep the installer payload in sync with the freshly built app.
if ($UpdatePayload) {
    $PayloadDir = Join-Path $Root "installer\payload"
    New-Item -ItemType Directory -Force -Path $PayloadDir | Out-Null
    $PayloadExe = Join-Path $PayloadDir "OpencodeUnlimited-Multi.exe"
    Copy-Item -LiteralPath $OutExe -Destination $PayloadExe -Force
}

Remove-Item $SpecWork -Recurse -Force -ErrorAction SilentlyContinue
$SizeMB = [math]::Round((Get-Item -LiteralPath $OutExe).Length / 1MB, 2)
Write-Host "Successfully built: $OutExe ($SizeMB MB)" -ForegroundColor Green
if ($UpdatePayload) {
    Write-Host "Installer payload updated: $PayloadExe" -ForegroundColor Green
}
}

# ---------------------------------------------------------------------------
# Installer build
# ---------------------------------------------------------------------------

if ($Installer) {
    $InstallerDir = Join-Path $Root "installer"
    $IssPath = Join-Path $InstallerDir "OpencodeUnlimited-Setup.iss"
    if (-not (Test-Path -LiteralPath $IssPath)) {
        throw "Installer script not found: $IssPath"
    }
    if ($Bundled) {
        $PrereqDir = Join-Path $InstallerDir "prereqs"
        Write-Host "Preparing bundled prerequisite packages in $PrereqDir ..." -ForegroundColor Cyan
        Invoke-PrereqPreparation -DestDir $PrereqDir -Force:$ForcePrereqDownload
        $OutSetup = Join-Path $Root "dist\OpencodeUnlimited-Setup-Offline.exe"
    } else {
        $OutSetup = Join-Path $Root "dist\OpencodeUnlimited-Setup.exe"
    }

    $IsccExe = Resolve-InnoCompiler -Preferred $ISCC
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
    if (-not (Test-Path -LiteralPath $OutSetup)) {
        throw "Expected installer output missing: $OutSetup"
    }
    $SetupMB = [math]::Round((Get-Item -LiteralPath $OutSetup).Length / 1MB, 2)
    Write-Host "Successfully built installer: $OutSetup ($SetupMB MB)" -ForegroundColor Green
}
