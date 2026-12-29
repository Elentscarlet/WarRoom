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
$ArchiveName = "warroom-server-v$AppVersion-offline-numpy-docker.tar.gz"
$BundleDir = Join-Path $StageRoot $BundleName
New-Item -ItemType Directory -Force -Path $DistRoot, $BundleDir | Out-Null

try {
    foreach ($rel in @("Dockerfile", ".dockerignore", "docker-compose.yml", "VERSION")) {
        Copy-Item -LiteralPath (Join-Path $Root $rel) -Destination (Join-Path $BundleDir $rel) -Force
    }
    $ExampleIni = Join-Path $Root "server\deepseek.example.ini"
    if (Test-Path -LiteralPath $ExampleIni) {
        New-Item -ItemType Directory -Force -Path (Join-Path $BundleDir "server") | Out-Null
        Copy-Item -LiteralPath $ExampleIni -Destination (Join-Path $BundleDir "server\deepseek.example.ini") -Force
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

    # Ship only the offline model and inference code, without training dependencies.
    $DstRL = Join-Path $BundleDir "rl/east_v3"
    New-Item -ItemType Directory -Force -Path $DstRL | Out-Null
    foreach ($name in @("__init__.py", "combat_solver.py", "env.py", "front.py", "inference.py", "movement_search.py", "search.py", "v31_best.npz", "v32_best.npz")) {
        Copy-Item -LiteralPath (Join-Path $Root "rl/east_v3/$name") -Destination $DstRL -Force
    }
    $DstV33 = Join-Path $BundleDir "rl/east_v33"
    New-Item -ItemType Directory -Force -Path $DstV33 | Out-Null
    foreach ($name in @("__init__.py", "runtime.py", "player.py", "micro.py", "search.py", "v33_best.npz")) {
        Copy-Item -LiteralPath (Join-Path $Root "rl/east_v33/$name") -Destination $DstV33 -Force
    }

    # Resolve both target architectures at packaging time, never on the VPS.
    $WheelDir = Join-Path $BundleDir "docker/numpy"
    $WheelCache = Join-Path $Root "build/numpy-cp312"
    New-Item -ItemType Directory -Force -Path $WheelDir, $WheelCache | Out-Null
    $Requirements = Join-Path $Root "docker/numpy/requirements.txt"
    Copy-Item -LiteralPath $Requirements -Destination $WheelDir
    foreach ($arch in @("x86_64", "aarch64")) {
        $downloadArgs = @("-m", "pip", "download", "--disable-pip-version-check", "--no-deps",
            "--only-binary=:all:", "--require-hashes", "-r", $Requirements,
            "--platform", "manylinux2014_$arch", "--python-version", "312", "--implementation", "cp", "--abi", "cp312")
        $cached = Get-ChildItem -LiteralPath $WheelCache -Filter "numpy-*-cp312-cp312-*manylinux2014_$arch.whl" |
            Where-Object { (Get-Content -LiteralPath $Requirements -Raw).Contains((Get-FileHash -LiteralPath $_.FullName).Hash.ToLowerInvariant()) }
        if (-not $cached) {
            & $PythonExe @downloadArgs --dest $WheelCache
            if ($LASTEXITCODE -ne 0) { throw "Could not download verified NumPy wheel for $arch." }
        }
        & $PythonExe @downloadArgs --no-index --find-links $WheelCache --dest $WheelDir
        if ($LASTEXITCODE -ne 0) { throw "Could not verify NumPy wheel for $arch." }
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

东线真人战胜 AI 后，服务端将回放写入挂载目录的 ``logs/human_wins/``。续局单独写入 ``resumed/``。请保持目录可写，定期备份并检查磁盘空间。可把单局 JSON 复制到本地，用 Windows 包中的 ``human_replay.html`` 查看。

内含 Linux x86-64 和 ARM64 的 NumPy 安装包，构建时从本地校验并安装，无需访问 PyPI。首次拉取 Python 基础镜像或安装可选的 Gemini CLI 仍需联网。东线默认使用 V3.3，保留 V3.2、V3.1 权重以兼容旧存档，CPU 即可运行。默认端口 ``8765``，健康检查 ``GET /health``。

## 1. 上传并解压到云服务器

``````bash
tar -xzf $ArchiveName
cd $BundleName
``````

## 2. 准备 AI 运行目录与配置（启用 DeepSeek AI 必做）

``````bash
mkdir -p runtime/logs/ai
cp server/deepseek.example.ini runtime/deepseek.ini
# 填入 DeepSeek api_key，建议同时取消注释 daily_budget_yuan 和 reasoning_effort = low
nano runtime/deepseek.ini
chmod 600 runtime/deepseek.ini
# 容器内以 uid 10001 运行，确保目录归属一致
sudo chown -R 10001:10001 runtime
``````

## 3. 一键启动（Docker Compose）

``````bash
# 默认包含离线 AI、强化学习模型和可选的 DeepSeek 接口：
docker compose up -d --build

# 如需同时内置 Antigravity CLI（agy，支持 Gemini 4 Neon + Gemini Helium）：
mkdir -p runtime/gemini_home
sudo chown -R 10001:10001 runtime
INSTALL_GEMINI_CLI=true docker compose up -d --build
``````

若启用了 Antigravity CLI (``agy``) / Gemini CLI：
1. 在 ``runtime/deepseek.ini`` 的 ``[gemini_cli]`` 段取消注释并设 ``enabled = true``（默认主力 ``gemini-4-neon`` 负责规划与大会战，轻量 ``gemini-helium`` 负责小遭遇战/生产/复盘），按需填写 ``proxy``（国内服务器访问 Google 必填）与限流参数（``max_concurrent_ai`` / ``max_requests_per_minute`` / ``daily_max_requests`` / ``max_requests_per_match``）。
2. 首次登录 Google 账号（凭据会自动持久化到 ``runtime/gemini_home/antigravity-cli/``）：
   ``````bash
   docker compose exec -it warroom-server agy
   # 可执行 ``docker compose exec warroom-server agy models`` 核对当前账号可用模型 slug
   # 或直接从本机复制已登录好的 ~/.gemini/* 到 runtime/gemini_home/ 并执行 chown -R 10001:10001 runtime/gemini_home
   ``````

如需修改端口（例如改为 9000）或仅绑定本机供 Nginx 反代：

``````bash
WARROOM_PORT=9000 docker compose up -d --build
# 配合 Nginx/Caddy 反代时推荐只监听 127.0.0.1：
WARROOM_BIND_IP=127.0.0.1 docker compose up -d --build
``````

## 4. 生成与管理玩家 AI 访问密钥

``````bash
# 生成 10 个密钥（每个最多开 5 局，0 表示不限）
docker compose exec warroom-server python -m server.warroom_server.ai.access_keys generate -n 10 --max-uses 5 --note "公测第1批"

# 查看密钥使用情况
docker compose exec warroom-server python -m server.warroom_server.ai.access_keys list

# 停用指定密钥（支持完整密钥或前缀 ID 如 WR-AB3D）
docker compose exec warroom-server python -m server.warroom_server.ai.access_keys revoke WR-AB3D
``````

## 5. 验证运行状态

``````bash
docker compose ps
docker compose logs -f
curl http://127.0.0.1:8765/health
# 预期返回: {"status": "ok", "version": "$AppVersion"}
``````

## 6. 防火墙与客户端连接

- 在云服务器安全组 / 防火墙放行 TCP ``8765``（或 Nginx 443 端口）。
- **单人 AI**：在客户端「单人模式」剧本页下方填写 VPS IP（或 ``wss://你的域名``），点击 DeepSeek 模式并输入服务端生成的 ``WR-XXXX-XXXX-XXXX`` 密钥。
- **多人联机**：进入「多人模式」，服务器地址填 VPS IP/域名与端口即可。

## 7. 可选：Nginx 反向代理（WSS/HTTPS）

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
    $ArchivePath = Join-Path $DistRoot $ArchiveName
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
