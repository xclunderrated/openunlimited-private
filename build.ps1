<#
.SYNOPSIS
    Builds Opencode Unlimited for Windows (portable app and online installer).
.DESCRIPTION
    By default this builds OpencodeUnlimited-Multi.exe in the repository root and
    updates the installer payload.

    -Installer also builds the online installer (dist\OpencodeUnlimited-Setup.exe)
    after building the app. The installer downloads missing prerequisites from
    their official sources during setup.
.PARAMETER Installer
    Also build the Windows installer after building the app.
.PARAMETER InstallerOnly
    Skip building the app and build the installer from the existing installer payload.
    Implies -Installer.
.PARAMETER ReinstallDeps
    Force reinstall of Python build dependencies in .venv.
.PARAMETER OutputDir
    Build only the portable app into a different folder without touching the root
    exe or installer payload. Cannot be combined with -Installer.
.PARAMETER ISCC
    Path to ISCC.exe (Inno Setup 7). Defaults to ISCC_PATH or auto-detection.
#>
[CmdletBinding()]
param(
    [switch]$Installer,
    [switch]$InstallerOnly,
    [switch]$ReinstallDeps,
    [string]$OutputDir = "",
    [string]$ISCC = $env:ISCC_PATH
)

$ErrorActionPreference = "Stop"

# Ignore stale proxy environment variables (for example a local app proxy that is not running).
foreach ($name in @("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")) {
    Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
}

if ($InstallerOnly) { $Installer = $true }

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
# Installer build helpers
# ---------------------------------------------------------------------------

function Test-InnoSetup7Compiler {
    param([string]$Path)
    if (-not $Path -or -not (Test-Path -LiteralPath $Path)) {
        return $false
    }
    $oldPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $help = (& $Path /? 2>&1 | Out-String)
    } catch {
        $help = ""
    } finally {
        $ErrorActionPreference = $oldPref
    }
    # Do not rely on the executable's version resource; check the compiler banner.
    return [bool]($help -match 'Inno Setup\s+7(\.|\s|$)')
}

function Find-InnoCompiler {
    param([string]$Preferred)
    if ($Preferred -and (Test-Path -LiteralPath $Preferred)) {
        if (Test-InnoSetup7Compiler $Preferred) {
            return (Resolve-Path -LiteralPath $Preferred).Path
        }
        Write-Host "Ignoring non-Inno-Setup-7 compiler at $Preferred; this installer requires Inno Setup 7." -ForegroundColor Yellow
    }
    $bases = @(
        (Join-Path $env:LOCALAPPDATA "Programs"),
        $env:ProgramFiles,
        ${env:ProgramFiles(x86)}
    ) | Where-Object { $_ }
    # This installer script requires Inno Setup 7 (SetupArchitecture, HKEY, ...).
    foreach ($base in $bases) {
        $candidate = Join-Path (Join-Path $base "Inno Setup 7") "ISCC.exe"
        if ((Test-Path -LiteralPath $candidate) -and (Test-InnoSetup7Compiler $candidate)) {
            return $candidate
        }
        # Non-admin / x64 installer variants may append a suffix such as " (x64)".
        $dirs = Get-ChildItem -LiteralPath $base -Directory -Filter "Inno Setup 7*" -ErrorAction SilentlyContinue
        foreach ($dir in $dirs) {
            $candidate = Join-Path $dir.FullName "ISCC.exe"
            if ((Test-Path -LiteralPath $candidate) -and (Test-InnoSetup7Compiler $candidate)) {
                return $candidate
            }
        }
    }
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd -and $cmd.Source -and (Test-InnoSetup7Compiler $cmd.Source)) {
        return $cmd.Source
    }
    $regRoots = @(
        "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*"
    )
    foreach ($reg in $regRoots) {
        $entries = Get-ItemProperty -Path $reg -ErrorAction SilentlyContinue |
            Where-Object { $_.InstallLocation -and ($_.DisplayName -match '^Inno Setup 7(\b|\.|\s|$)' -or $_.DisplayVersion -match '^7\.') }
        foreach ($entry in $entries) {
            $candidate = Join-Path $entry.InstallLocation "ISCC.exe"
            if ((Test-Path -LiteralPath $candidate) -and (Test-InnoSetup7Compiler $candidate)) {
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
                Invoke-WebRequest -Uri $url -OutFile $setup -UseBasicParsing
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
    throw "-OutputDir cannot be combined with -Installer or -InstallerOnly."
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

$PluginDir = Join-Path $Root "plugin"
if (-not (Test-Path -LiteralPath (Join-Path $PluginDir "package.json"))) {
    throw "Bundled plugin source not found: $PluginDir\package.json"
}
$PluginDepsReady = (Test-Path -LiteralPath (Join-Path $PluginDir "node_modules\@opencode\plugin\package.json")) -and
    (Test-Path -LiteralPath (Join-Path $PluginDir "node_modules\@opentui\solid\package.json")) -and
    (Test-Path -LiteralPath (Join-Path $PluginDir "node_modules\solid-js\package.json"))
if ($ReinstallDeps -or -not $PluginDepsReady) {
    $npmCmd = Get-Command npm.cmd -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $npmCmd) {
        $npmCmd = Get-Command npm -ErrorAction SilentlyContinue | Select-Object -First 1
    }
    if (-not $npmCmd) {
        throw "npm was not found. Install Node.js 20+ (includes npm) and re-run."
    }
    Write-Host "Installing plugin runtime dependencies..." -ForegroundColor Cyan
    Push-Location $PluginDir
    try {
        & $npmCmd.Source ci --omit=dev --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) {
            throw "npm ci --omit=dev failed in plugin/ with exit code $LASTEXITCODE"
        }
    } finally {
        Pop-Location
    }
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
    "--add-data", ($PluginDir + ";plugin"),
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
    "--hidden-import", "auto_resume",
    "--hidden-import", "opencode_db",
    "--hidden-import", "opencode_integration"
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
    $OutSetup = Join-Path $Root "dist\OpencodeUnlimited-Setup.exe"

    $IsccExe = Resolve-InnoCompiler -Preferred $ISCC
    Write-Host "Building installer with $IsccExe ..." -ForegroundColor Cyan
    Push-Location $InstallerDir
    try {
        & $IsccExe $IssPath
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
