@echo off
chcp 65001 >nul
setlocal DisableDelayedExpansion
set "BL4_INSTALL_SCRIPT=%~f0"
set "BL4_INSTALL_ACTION=%~1"
if not "%~2"=="" goto usage
if "%~1"=="" goto menu
if /i "%~1"=="--uninstall" goto run
goto usage
:menu
echo 1. 安装
echo 2. 卸载
choice /c 12 /n /m "请选择 [1/2]: "
if errorlevel 2 set "BL4_INSTALL_ACTION=--uninstall"
:run
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -Command "$text = [IO.File]::ReadAllText($env:BL4_INSTALL_SCRIPT); & ([scriptblock]::Create(($text -split '(?m)^# POWERSHELL_PAYLOAD\r?$', 2)[1]))"
set "BL4_INSTALL_RESULT=%errorlevel%"
pause
exit /b %BL4_INSTALL_RESULT%
:usage
echo Usage: install.bat [--uninstall]
exit /b 1
# POWERSHELL_PAYLOAD
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $env:BL4_INSTALL_SCRIPT
$manifestPath = Join-Path $root 'install_manifest.json'
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Get-GameDirectory {
    $locations = @(
        'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKCU:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'
    )
    $found = @(
        foreach ($location in $locations) {
            Get-ItemProperty -Path ($location + '\*') -ErrorAction SilentlyContinue |
                Where-Object {
                    $_.PSChildName -eq 'Steam App 1285190' -or
                    $_.DisplayName -match '^(Borderlands|\u65e0\u4e3b\u4e4b\u5730)\W*4(?:\D|$)'
                } | ForEach-Object {
                    if ($_.InstallLocation) {
                        $candidate = [Environment]::ExpandEnvironmentVariables($_.InstallLocation.Trim('"'))
                        if (Test-Path -LiteralPath (Join-Path $candidate 'OakGame\Binaries\Win64\Borderlands4.exe') -PathType Leaf) {
                            [IO.Path]::GetFullPath($candidate).TrimEnd('\')
                        }
                    }
                }
        }
    ) | Sort-Object -Unique
    if (@($found).Count -eq 0) { throw 'Borderlands 4 installation was not found in the game registry.' }
    if (@($found).Count -ne 1) { throw ('Multiple registered game installations found: ' + ($found -join '; ')) }
    return @($found)[0]
}

function Get-ContainedPath([string]$base, [string]$relative) {
    if ([string]::IsNullOrWhiteSpace($relative) -or [IO.Path]::IsPathRooted($relative) -or
        $relative.Contains(':') -or ($relative -split '[/\\]') -contains '..') {
        throw ('Invalid install path: ' + $relative)
    }
    $base = [IO.Path]::GetFullPath($base).TrimEnd('\')
    $path = [IO.Path]::GetFullPath((Join-Path $base $relative))
    if (-not $path.StartsWith($base + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw ('Install path outside destination: ' + $relative)
    }
    # Do not follow directory junctions or symbolic links outside the destination.
    $current = $path
    while ($current) {
        if (Test-Path -LiteralPath $current) {
            if ((Get-Item -LiteralPath $current -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw ('Reparse point in install path: ' + $current)
            }
        }
        $current = Split-Path -Parent $current
    }
    return $path
}

function Save-Manifest {
    [IO.File]::WriteAllText($manifestPath, ($script:manifest | ConvertTo-Json -Depth 6), $utf8)
}

function Install-Sdk {
    if (Test-Path -LiteralPath $manifestPath) {
        throw 'An installation manifest already exists. Uninstall first to preserve the installation history.'
    }
    $game = Get-GameDirectory
    Write-Host ('Game directory: ' + $game)
    $sdk = Join-Path $root 'oak2-sdk-v0.3.zip'
    if ((Get-FileHash -LiteralPath $sdk -Algorithm SHA256).Hash -ne
        '602675446abed184169fa158be3c8bc81777a71203581e4a248eca8a3d00b5c7') {
        throw 'SDK archive SHA-256 mismatch.'
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($sdk)
    $stage = Join-Path ([IO.Path]::GetTempPath()) ('bl4-sdk-' + [Guid]::NewGuid().ToString('N'))
    try {
        [IO.Directory]::CreateDirectory($stage) | Out-Null
        $pending = [ordered]@{}
        foreach ($entry in $zip.Entries) {
            $relative = $entry.FullName.Replace('\', '/')
            if (-not $entry.Name) { continue }
            $destination = Get-ContainedPath $game $relative
            $staged = Get-ContainedPath $stage $relative
            [IO.Directory]::CreateDirectory((Split-Path -Parent $staged)) | Out-Null
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $staged, $true)
            $pending[$relative] = $staged
        }
        $plan = @(
            foreach ($relative in $pending.Keys) {
                $destination = Get-ContainedPath $game $relative
                $hash = (Get-FileHash -LiteralPath $pending[$relative] -Algorithm SHA256).Hash.ToLowerInvariant()
                if (Test-Path -LiteralPath $destination -PathType Leaf) {
                    if ((Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash -eq $hash) { continue }
                } elseif (Test-Path -LiteralPath $destination) {
                    throw ('Destination is not a file: ' + $destination)
                }
                $record = [ordered]@{ path = $relative; sha256 = $hash }
                if (Test-Path -LiteralPath $destination) {
                    $backup = Get-ContainedPath $root ('backup/' + $relative)
                    if (Test-Path -LiteralPath $backup) { throw ('Backup already exists: ' + $backup) }
                    $record.backup = 'backup/' + $relative
                }
                [pscustomobject]@{ record = $record; source = $pending[$relative]; destination = $destination }
            }
        )
        $script:manifest = [ordered]@{
            version = 2; sdk = 'oak2-sdk v0.3'; game_root = $game
            installed_at = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'); files = @()
        }
        Save-Manifest
        foreach ($item in $plan) {
            if ($item.record.backup) {
                $backup = Get-ContainedPath $root $item.record.backup
                [IO.Directory]::CreateDirectory((Split-Path -Parent $backup)) | Out-Null
                [IO.File]::Copy($item.destination, $backup, $false)
            }
            $script:manifest.files += $item.record
            Save-Manifest
            [IO.Directory]::CreateDirectory((Split-Path -Parent $item.destination)) | Out-Null
            [IO.File]::Copy($item.source, $item.destination, $true)
        }
        Write-Host ('Installed ' + $plan.Count + ' files. Manifest: ' + $manifestPath)
    } finally {
        $zip.Dispose()
        if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    }
}

function Uninstall-Sdk {
    if (-not (Test-Path -LiteralPath $manifestPath)) {
        Write-Host 'No installation manifest found.'
        return
    }
    $script:manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($script:manifest.version -eq 1) {
        # Legacy install.py deployed relative to its own parent directory.
        $game = Split-Path -Parent $root
    } elseif ($script:manifest.version -eq 2 -and $script:manifest.game_root) {
        $game = $script:manifest.game_root
    } else { throw 'Invalid installation manifest.' }
    Write-Host ('Game directory: ' + $game)
    $remaining = @()
    foreach ($entry in $script:manifest.files) {
        $destination = Get-ContainedPath $game $entry.path
        if (Test-Path -LiteralPath $destination) {
            if ((Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash -ne $entry.sha256) {
                Write-Host ('Preserved modified file: ' + $destination)
                $remaining += $entry
                continue
            }
        }
        if ($entry.backup) {
            if (-not $entry.backup.StartsWith('backup/')) { throw 'Invalid backup path.' }
            $backup = Get-ContainedPath (Join-Path $root 'backup') $entry.backup.Substring(7)
            [IO.Directory]::CreateDirectory((Split-Path -Parent $destination)) | Out-Null
            [IO.File]::Copy($backup, $destination, $true)
            # Release this backup name so a later installation can back up again.
            Remove-Item -LiteralPath $backup -Force
        } elseif (Test-Path -LiteralPath $destination -PathType Leaf) {
            Remove-Item -LiteralPath $destination -Force
        }
    }
    $script:manifest.files = @($remaining)
    Save-Manifest
    if ($remaining.Count -eq 0) {
        Move-Item -LiteralPath $manifestPath -Destination (Join-Path $root 'uninstalled_manifest.json') -Force
    }
    Write-Host 'Uninstall complete; modified files, logs and settings were retained.'
}

try {
    if ($env:BL4_INSTALL_ACTION -eq '--uninstall') { Uninstall-Sdk } else { Install-Sdk }
    exit 0
} catch {
    Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
