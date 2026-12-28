param(
    [string]$GodotExe = $env:GODOT_EXE,
    [string]$PythonExe = "python",
    [string]$PresetName = "Windows Desktop",
    [string]$OutputDir = "",
    [string]$Version = "",
    [switch]$SkipTests,
    [switch]$SkipZip
)

$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BumpScript = Join-Path $PSScriptRoot "bump_version.ps1"
if (-not [string]::IsNullOrWhiteSpace($Version)) {
    & $BumpScript -Set $Version
} else {
    & $BumpScript
}
$AppVersion = (Get-Content -LiteralPath (Join-Path $Root "VERSION") -Raw).Trim()
Write-Host "==> Building Warroom v$AppVersion"
if ([string]::IsNullOrWhiteSpace($OutputDir)) {
    $OutputDir = Join-Path $Root "dist\Warroom"
}
$DistRoot = Split-Path -Parent $OutputDir
$ServerOutDir = Join-Path $OutputDir "server"
$ConfigPath = Join-Path $ServerOutDir "deepseek.ini"
$BlankConfig = [IO.File]::ReadAllText((Join-Path $Root "server\deepseek.example.ini")).Trim()
$BlankConfigLf = $BlankConfig -replace "`r`n", "`n"
if ($BlankConfig -notmatch '(?m)^api_key[ \t]*=[ \t]*\r?$' -or
    $BlankConfig -match '(?m)^[ \t]*api_key[ \t]*=[ \t]*\S') {
    throw "The release template must have a blank api_key."
}
if ((Test-Path -LiteralPath $ConfigPath) -and
    (([IO.File]::ReadAllText($ConfigPath).Trim() -replace "`r`n", "`n") -notin @($BlankConfigLf, "[deepseek]`napi_key ="))) {
    throw "Existing server/deepseek.ini is not the blank template. Use a fresh -OutputDir to preserve it."
}
$PyWorkDir = Join-Path $Root "build\pyinstaller-work"
$PyDistDir = Join-Path $Root "build\pyinstaller-dist"
$SpecFile = Join-Path $Root "packaging\warroom-server.spec"

if ([string]::IsNullOrWhiteSpace($GodotExe)) {
    $cmd = Get-Command godot4, godot -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -ne $cmd) {
        $GodotExe = $cmd.Source
    }
}

if ([string]::IsNullOrWhiteSpace($GodotExe) -or -not (Test-Path -LiteralPath $GodotExe -PathType Leaf)) {
    throw "Godot executable not found. Pass -GodotExe or set GODOT_EXE before building a release."
}

Write-Host "==> [1/4] Checking Python server tests..."
if (-not $SkipTests) {
    Push-Location $Root
    try {
        & $PythonExe -m unittest discover -s server/tests
        if ($LASTEXITCODE -ne 0) {
            throw "Server unit tests failed."
        }
    } finally {
        Pop-Location
    }
} else {
    Write-Host "    Skipped tests (-SkipTests)."
}

Write-Host "==> [2/4] Building standalone warroom-server.exe via PyInstaller..."
Push-Location $Root
try {
    & $PythonExe -m PyInstaller --noconfirm --clean --workpath $PyWorkDir --distpath $PyDistDir $SpecFile
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed."
    }
} finally {
    Pop-Location
}

Write-Host "==> [3/4] Exporting Godot Windows client..."
$GodotProject = Join-Path $Root "warroom"
$ExportDir = Join-Path $Root ("build\client-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $ExportDir | Out-Null
$ClientExe = Join-Path $ExportDir "Warroom.exe"
$ExportLog = Join-Path $Root "build\godot-export.log"
& $GodotExe --headless --log-file $ExportLog --path $GodotProject --export-release $PresetName $ClientExe | Out-Host
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $ClientExe -PathType Leaf)) {
    throw "Godot export failed to produce a new Warroom.exe."
}
if ($PresetName -eq "Windows Desktop" -and -not (Test-Path -LiteralPath (Join-Path $ExportDir "Warroom.pck") -PathType Leaf)) {
    throw "Godot export did not create Warroom.pck for the Windows Desktop preset."
}

New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
if (Test-Path $ServerOutDir) {
    Remove-Item -Recurse -Force $ServerOutDir
}
Copy-Item -Recurse -Force (Join-Path $PyDistDir "warroom-server") $ServerOutDir
[IO.File]::WriteAllText($ConfigPath, $BlankConfig)
Copy-Item -Force (Join-Path $Root "packaging\README_RELEASE.txt") (Join-Path $OutputDir "README.txt")
Copy-Item -LiteralPath (Join-Path $Root "rl\human_replay.html") -Destination $OutputDir -Force
Copy-Item -Force (Join-Path $Root "VERSION") (Join-Path $OutputDir "VERSION.txt")
Write-Host "    Bundled server copied to: $ServerOutDir"

Get-ChildItem -LiteralPath $ExportDir | Move-Item -Destination $OutputDir -Force
Remove-Item -LiteralPath $ExportDir
Write-Host "==> [4/4] Packaging release archive..."
if (-not $SkipZip) {
    $ZipPath = Join-Path $DistRoot ("Warroom-v{0}-Windows-x64.zip" -f $AppVersion)
    if (Test-Path $ZipPath) {
        Remove-Item -Force $ZipPath
    }
    Compress-Archive -Path $OutputDir -DestinationPath $ZipPath -CompressionLevel Optimal
    Write-Host "    Release archive created: $ZipPath"
}

Write-Host "==> Done! Output folder: $OutputDir"
