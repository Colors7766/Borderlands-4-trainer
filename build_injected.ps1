$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'MSVC x64 tools not found.' }
$vcvars = Join-Path $vs 'VC\Auxiliary\Build\vcvars64.bat'
$build = Join-Path $root 'build_injected'
$imgui = Join-Path $root 'vendor\imgui'
$backends = Join-Path $imgui 'backends'
$injector = Join-Path $root 'BorderlandsESP_Injector.exe'
$dll = Join-Path $root 'BorderlandsESP_D3D11.dll'

New-Item -ItemType Directory -Path $build -Force | Out-Null

# Import the Visual Studio environment without serializing project paths through a batch file.
$environment = & $env:ComSpec /d /c ('call "' + $vcvars + '" >nul && set')
if ($LASTEXITCODE -ne 0) { throw 'Failed to initialize the MSVC x64 environment.' }
foreach ($line in $environment) {
    $separator = $line.IndexOf('=')
    if ($separator -le 0) { continue }
    $name = $line.Substring(0, $separator)
    if ($name.StartsWith('=')) { continue }
    [Environment]::SetEnvironmentVariable($name, $line.Substring($separator + 1), 'Process')
}

$reloadSource = [IO.File]::ReadAllText((Join-Path $root 'bridge\reload.py'), [Text.Encoding]::UTF8)
$bridgeSources = @{}
Get-ChildItem -LiteralPath (Join-Path $root 'bridge') -File -Filter '*.py' | ForEach-Object {
    $bridgeSources[$_.Name] = [IO.File]::ReadAllText($_.FullName, [Text.Encoding]::UTF8)
}
$bridgeSourcesJson = ConvertTo-Json -InputObject $bridgeSources -Compress -Depth 4
$reloadDelimiter = 'BL4RELOAD'
$sourcesDelimiter = 'BL4SOURCES'
if ($reloadSource.Contains(')' + $reloadDelimiter + '"')) { throw 'Embedded reload source contains the C++ raw-string delimiter.' }
$sourceChunks = [System.Collections.Generic.List[string]]::new()
for ($offset = 0; $offset -lt $bridgeSourcesJson.Length;) {
    $length = [Math]::Min(12000, $bridgeSourcesJson.Length - $offset)
    if (($offset + $length) -lt $bridgeSourcesJson.Length -and [char]::IsHighSurrogate($bridgeSourcesJson[$offset + $length - 1])) { $length-- }
    $chunk = $bridgeSourcesJson.Substring($offset, $length)
    if ($chunk.Contains(')' + $sourcesDelimiter + '"')) { throw 'Embedded bridge source contains the C++ raw-string delimiter.' }
    $sourceChunks.Add($chunk)
    $offset += $length
}
$reloadHeader = Join-Path $build 'bridge_reload_embedded.h'
$parts = ($sourceChunks | ForEach-Object { '    R"' + $sourcesDelimiter + '(' + $_ + ')' + $sourcesDelimiter + '"' }) -join ",`r`n"
$embedded = "#pragma once`r`nstatic constexpr char BridgeReloadSource[] = R`"$reloadDelimiter($reloadSource)$reloadDelimiter`";`r`nstatic constexpr const char* BridgeSourcesJsonParts[] = {`r`n$parts`r`n};`r`n"
[IO.File]::WriteAllText($reloadHeader, $embedded, [Text.UTF8Encoding]::new($false))

$dllSources = @(
    'src\d3d11_injected.cpp',
    'vendor\imgui\imgui.cpp',
    'vendor\imgui\imgui_draw.cpp',
    'vendor\imgui\imgui_tables.cpp',
    'vendor\imgui\imgui_widgets.cpp',
    'vendor\imgui\backends\imgui_impl_win32.cpp',
    'vendor\imgui\backends\imgui_impl_dx11.cpp'
) | ForEach-Object { Join-Path $root $_ }
$injectorSource = Join-Path $root 'src\injector.cpp'

Push-Location $build
try {
    $injectorArgs = @(
        '/nologo', '/std:c++17', '/EHsc', '/O2', '/W4', '/utf-8', '/MT', '/DUNICODE', '/D_UNICODE',
        $injectorSource, "/Fe:$injector", '/link',
        '/SUBSYSTEM:WINDOWS', '/ENTRY:wmainCRTStartup', 'user32.lib'
    )
    & cl.exe @injectorArgs
    if ($LASTEXITCODE -ne 0) { throw "Injector compilation failed: $LASTEXITCODE" }

    $dllArgs = @(
        '/nologo', '/std:c++17', '/EHsc', '/O2', '/W4', '/utf-8', '/MT', '/LD', '/DUNICODE', '/D_UNICODE',
        "/I$build", "/I$imgui", "/I$backends", $dllSources,
        "/Fe:$dll", '/link', 'user32.lib', 'gdi32.lib', 'd3d11.lib', 'dxgi.lib', 'dcomp.lib', 'dwmapi.lib', 'imm32.lib'
    )
    & cl.exe @dllArgs
    if ($LASTEXITCODE -ne 0) { throw "D3D11 DLL compilation failed: $LASTEXITCODE" }
} finally {
    Pop-Location
}

Get-Item -LiteralPath $injector, $dll | Select-Object FullName, Length
