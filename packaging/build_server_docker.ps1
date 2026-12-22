param(
    [string]$PythonExe = "python",
    [string]$Version = "",
    [switch]$SkipTests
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
Write-Host "==> Packaging Warroom Server v$AppVersion for Docker cloud deployment"

if (-not $SkipTests) {
    Write-Host "==> [1/3] Running Python server unit tests..."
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
    Write-Host "==> [1/3] Skipped tests (-SkipTests)."
}

Write-Host "==> [2/3] Staging minimal Docker build context..."
$DistRoot = Join-Path $Root "dist"
$StageRoot = Join-Path $Root ("build\docker-stage-" + [guid]::NewGuid().ToString("N"))
$BundleName = "warroom-server-v$AppVersion-docker"
$BundleDir = Join-Path $StageRoot $BundleName
New-Item -ItemType Directory -Force -Path $DistRoot, $BundleDir | Out-Null

try {
    foreach ($rel in @("Dockerfile", ".dockerignore", "docker-compose.yml", "VERSION")) {
        Copy-Item -LiteralPath (Join-Path $Root $rel) -Destination (Join-Path $BundleDir $rel) -Force
    }

    # Include phase-specific AI rules alongside the Python package.
    $SrcServer = Join-Path $Root "server\warroom_server"
    $DstServer = Join-Path $BundleDir "server\warroom_server"
    Get-ChildItem -LiteralPath $SrcServer -Recurse -File -Include "*.py", "*.md" | ForEach-Object {
        $relPath = $_.FullName.Substring($SrcServer.Length).TrimStart('\', '/')
        $target = Join-Path $DstServer $relPath
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
        Copy-Item -LiteralPath $_.FullName -Destination $target -Force
    }

    # Copy warroom/data/*.json
    $SrcData = Join-Path $Root "warroom\data"
    $DstData = Join-Path $BundleDir "warroom\data"
    New-Item -ItemType Directory -Force -Path $DstData | Out-Null
    Get-ChildItem -LiteralPath $SrcData -File -Filter "*.json" | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $DstData $_.Name) -Force
    }

    # Write concise cloud deployment guide
    $DeployDoc = @"
# Warroom Server v$AppVersion Docker 部署说明

纯 Python 标准库实现，无第三方 pip 依赖，默认监听 WebSocket 端口 ``8765``，提供 HTTP 健康检查 ``GET /health``。

## 1. 上传并解压到云服务器

``````bash
tar -xzf $BundleName.tar.gz
cd $BundleName
``````

## 2. 一键启动（Docker Compose）

``````bash
docker compose up -d --build
``````

如需修改端口（例如改为 9000）：

``````bash
WARROOM_PORT=9000 docker compose up -d --build
``````

## 3. 验证运行状态

``````bash
docker compose ps
docker compose logs -f
curl http://127.0.0.1:8765/health
# 预期返回: {"status": "ok", "version": "$AppVersion"}
``````

## 4. 防火墙与客户端连接

- 在云服务器安全组 / 防火墙放行 TCP ``8765``（或自定义端口）。
- Warroom 客户端进入「多人联机」，服务器地址填 ``<云服务器公网IP>``，端口填 ``8765`` 即可连接。

## 5. 可选：Nginx 反向代理（WSS/HTTPS）

``````nginx
location / {
    proxy_pass http://127.0.0.1:8765;
    proxy_http_version 1.1;
    proxy_set_header Upgrade `$http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host `$host;
    proxy_read_timeout 3600s;
}
``````
"@
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText((Join-Path $BundleDir "DEPLOY.md"), $DeployDoc, $utf8NoBom)

    Write-Host "==> [3/3] Creating tar.gz archive..."
    $ArchivePath = Join-Path $DistRoot "$BundleName.tar.gz"
    if (Test-Path -LiteralPath $ArchivePath) {
        Remove-Item -LiteralPath $ArchivePath -Force
    }

    # Use Python tarfile for consistent POSIX paths across Windows/Linux
    $pyTar = "import sys, tarfile, pathlib; s, n, a = sys.argv[1:4]; tf = tarfile.open(a, 'w:gz'); tf.add(pathlib.Path(s) / n, arcname=n); tf.close()"
    & $PythonExe -c $pyTar $StageRoot $BundleName $ArchivePath
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $ArchivePath)) {
        throw "Failed to create $ArchivePath"
    }

    $sizeKB = [math]::Round((Get-Item -LiteralPath $ArchivePath).Length / 1024.0, 1)
    Write-Host "==> Done! Cloud Docker bundle: $ArchivePath ($sizeKB KB)"
} finally {
    if (Test-Path -LiteralPath $StageRoot) {
        Remove-Item -LiteralPath $StageRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
