param(
    [string]$Set = "",
    [ValidateSet("", "major", "minor", "patch")]
    [string]$Bump = ""
)

$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$VersionFile = Join-Path $Root "VERSION"
$GodotProjectFile = Join-Path $Root "warroom\project.godot"
$ExportPresetsFile = Join-Path $Root "warroom\export_presets.cfg"
$ServerInitFile = Join-Path $Root "server\warroom_server\__init__.py"

function Parse-SemVer([string]$Value) {
    $trimmed = $Value.Trim()
    if ($trimmed -notmatch '^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.]+))?$') {
        throw "Invalid version '$Value'. Expected MAJOR.MINOR.PATCH[-SUFFIX] (e.g. 1.0.4 or 1.0.4-patch1)."
    }
    $suffix = if ($Matches.ContainsKey(4) -and $null -ne $Matches[4]) { [string]$Matches[4] } else { "" }
    return @([int]$Matches[1], [int]$Matches[2], [int]$Matches[3], $suffix)
}

if (-not [string]::IsNullOrWhiteSpace($Set) -and -not [string]::IsNullOrWhiteSpace($Bump)) {
    throw "Use either -Set or -Bump, not both."
}

$current = if (Test-Path -LiteralPath $VersionFile) {
    (Get-Content -LiteralPath $VersionFile -Raw).Trim()
} else {
    "1.0.0"
}
$parts = Parse-SemVer $current

if (-not [string]::IsNullOrWhiteSpace($Set)) {
    $parts = Parse-SemVer $Set
} elseif (-not [string]::IsNullOrWhiteSpace($Bump)) {
    switch ($Bump) {
        "major" { $parts = @($parts[0] + 1, 0, 0, "") }
        "minor" { $parts = @($parts[0], $parts[1] + 1, 0, "") }
        "patch" { $parts = @($parts[0], $parts[1], $parts[2] + 1, "") }
    }
}

$baseVersion = "$($parts[0]).$($parts[1]).$($parts[2])"
$suffix = [string]$parts[3]
$version = if ([string]::IsNullOrWhiteSpace($suffix)) { $baseVersion } else { "$baseVersion-$suffix" }
$winBuild = 0
if ($suffix -match '(\d+)$') {
    $winBuild = [int]$Matches[1]
}
$winVersion = "$baseVersion.$winBuild"

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

# 1. VERSION
[System.IO.File]::WriteAllText($VersionFile, "$version`n", $utf8NoBom)

# 2. warroom/project.godot
if (Test-Path -LiteralPath $GodotProjectFile) {
    $godotText = [System.IO.File]::ReadAllText($GodotProjectFile, $utf8NoBom)
    if ($godotText -match '(?m)^config/version="[^"]*"') {
        $godotText = [regex]::Replace($godotText, '(?m)^config/version="[^"]*"', "config/version=""$version""")
    } elseif ($godotText -match '(?m)^config/name="[^"]*"(\r?\n)') {
        $nl = $Matches[1]
        $godotText = [regex]::Replace(
            $godotText,
            '(?m)^(config/name="[^"]*")(\r?\n)',
            "`$1$nl" + "config/version=""$version""$nl",
            1
        )
    } else {
        throw "Could not find [application] config/name in $GodotProjectFile"
    }
    [System.IO.File]::WriteAllText($GodotProjectFile, $godotText, $utf8NoBom)
}

# 3. warroom/export_presets.cfg
if (Test-Path -LiteralPath $ExportPresetsFile) {
    $exportText = [System.IO.File]::ReadAllText($ExportPresetsFile, $utf8NoBom)
    $exportText = [regex]::Replace($exportText, '(?m)^application/file_version="[^"]*"', "application/file_version=""$winVersion""")
    $exportText = [regex]::Replace($exportText, '(?m)^application/product_version="[^"]*"', "application/product_version=""$winVersion""")
    [System.IO.File]::WriteAllText($ExportPresetsFile, $exportText, $utf8NoBom)
}

# 4. server/warroom_server/__init__.py
if (Test-Path -LiteralPath $ServerInitFile) {
    $initText = [System.IO.File]::ReadAllText($ServerInitFile, $utf8NoBom)
    if ($initText -match '(?m)^__version__\s*=\s*"[^"]*"') {
        $initText = [regex]::Replace($initText, '(?m)^__version__\s*=\s*"[^"]*"', "__version__ = ""$version""")
    } else {
        $initText = "__version__ = ""$version""`n" + $initText
    }
    [System.IO.File]::WriteAllText($ServerInitFile, $initText, $utf8NoBom)
} else {
    [System.IO.File]::WriteAllText($ServerInitFile, "__version__ = ""$version""`n", $utf8NoBom)
}

Write-Host "Version synced to $version (Windows metadata: $winVersion)"
