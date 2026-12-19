<#
.SYNOPSIS
    Builds OpencodeUnlimited-Multi.exe v2.4.0 (standalone multi-egress Windows GUI executable).
    Fork maintained by cluWu; based on the original Opencode Unlimited by Avatar (ShadowySphinX).
    Supports Cloudflare WARP /64 (auto-installs WARP), Tor Network (SOCKS5), Custom Proxies,
    and Clean Endpoints.
#>
[CmdletBinding()]
param(
    [switch]$ReinstallDeps,
    [string]$OutputDir = ""
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
if (-not $Root) {
    if ($MyInvocation.MyCommand.Path) {
        $Root = Split-Path -Parent $MyInvocation.MyCommand.Path
    } else {
        $Root = (Get-Location).Path
    }
}
$SrcDir = Join-Path $Root "src"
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

# Dynamically locate webview, pythonnet, and clr_loader packages from the venv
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
