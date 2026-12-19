<#
.SYNOPSIS
    Downloads the official prerequisite packages used by the offline installer.
.DESCRIPTION
    Fetches Cloudflare WARP, Microsoft Edge WebView2 Runtime (Evergreen Standalone
    x64), OpenCode Desktop, and the standalone OpenCode CLI zip into installer\prereqs.
    Existing files that pass validation are reused unless -Force is specified.
    Missing packages are downloaded in parallel from their official sources.
.PARAMETER DestDir
    Destination folder. Defaults to installer\prereqs next to this script.
.PARAMETER Force
    Re-download every package even if a valid copy already exists.
.PARAMETER OnlyPackage
    Internal: download only the named package (used for parallel worker jobs).
.PARAMETER NoManifest
    Internal: skip rewriting manifest.json (used for parallel worker jobs).
#>
[CmdletBinding()]
param(
    [string]$DestDir,
    [switch]$Force,
    [string]$OnlyPackage,
    [switch]$NoManifest
)

$ErrorActionPreference = "Stop"

if (-not $DestDir) {
    $DestDir = Join-Path $PSScriptRoot "prereqs"
}
New-Item -ItemType Directory -Force -Path $DestDir | Out-Null

$Packages = @(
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

if ($OnlyPackage) {
    $Packages = @($Packages | Where-Object { $_.Name -eq $OnlyPackage })
    if ($Packages.Count -eq 0) {
        throw "Unknown prerequisite package: $OnlyPackage"
    }
}

function Test-PackageFile {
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

    $count = 8
    $buffer = New-Object byte[] $count
    $stream = [System.IO.File]::Open($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
    try {
        $read = $stream.Read($buffer, 0, $count)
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

function Invoke-WebRequestNoProxy {
    param([string]$Uri, [string]$OutFile)
    $oldHttp = $env:HTTP_PROXY
    $oldHttps = $env:HTTPS_PROXY
    $oldAll = $env:ALL_PROXY
    $oldNo = $env:NO_PROXY
    $oldHttpLower = $env:http_proxy
    $oldHttpsLower = $env:https_proxy
    $oldAllLower = $env:all_proxy
    $oldNoLower = $env:no_proxy
    $env:HTTP_PROXY = $null
    $env:HTTPS_PROXY = $null
    $env:ALL_PROXY = $null
    $env:NO_PROXY = $null
    $env:http_proxy = $null
    $env:https_proxy = $null
    $env:all_proxy = $null
    $env:no_proxy = $null
    try {
        Invoke-WebRequest -Uri $Uri -OutFile $OutFile -UseBasicParsing
    } finally {
        $env:HTTP_PROXY = $oldHttp
        $env:HTTPS_PROXY = $oldHttps
        $env:ALL_PROXY = $oldAll
        $env:NO_PROXY = $oldNo
        $env:http_proxy = $oldHttpLower
        $env:https_proxy = $oldHttpsLower
        $env:all_proxy = $oldAllLower
        $env:no_proxy = $oldNoLower
    }
}

function Save-Package {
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
                Invoke-WebRequestNoProxy -Uri $url -OutFile $temp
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

        $problem = Test-PackageFile -Path $temp -Kind $Package.Kind -MinBytes $Package.MinBytes -MaxBytes $Package.MaxBytes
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

$pending = @()
foreach ($package in $Packages) {
    $destination = Join-Path $DestDir $package.Name
    $problem = Test-PackageFile -Path $destination -Kind $package.Kind -MinBytes $package.MinBytes -MaxBytes $package.MaxBytes
    if ($Force -or $problem) {
        if ($problem) {
            Write-Host ("Replacing {0}: {1}" -f $package.Name, $problem) -ForegroundColor Yellow
        } else {
            Write-Host ("Refreshing {0} (-Force)" -f $package.Name) -ForegroundColor Yellow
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
            $workerArgs = @{ DestDir = $Dest; OnlyPackage = $Name; NoManifest = $true }
            if ($ForceFlag) {
                $workerArgs.Force = $true
            }
            & $ScriptPath @workerArgs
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
    Save-Package -Package $pending[0].Package -Destination $pending[0].Destination
}

if (-not $NoManifest) {
    $manifest = @()
    foreach ($package in $Packages) {
        $destination = Join-Path $DestDir $package.Name
        $problem = Test-PackageFile -Path $destination -Kind $package.Kind -MinBytes $package.MinBytes -MaxBytes $package.MaxBytes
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
