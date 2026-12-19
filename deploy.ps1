# =============================================================================
# DeepAgent PLC - 离线一键部署脚本 (Windows PowerShell)
#
# 适用环境: Windows Server / Windows 10/11
#           Docker Desktop 或 WSL2 + Docker Engine
#
# 用法:
#   推荐 : 双击同目录 deploy.bat
#   或者 : powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy.ps1
#
# 脚本会自动完成:
#   1. 检测 Docker 环境 (本机 docker 或 wsl docker)
#   2. 生成 .env (若不存在则从 .env.example 复制)
#   3. 加载镜像 (deepagent-plc-all-images.tar)
#   4. 启动全部服务 (docker compose up -d --no-build)
# =============================================================================

$ErrorActionPreference = "Stop"

# 确保中文正常显示 (配合 deploy.bat 中的 chcp 65001)
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch {}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

function Write-Step { param([string]$Msg) Write-Host $Msg -ForegroundColor Yellow }
function Write-Ok   { param([string]$Msg) Write-Host $Msg -ForegroundColor Green  }
function Write-Err  { param([string]$Msg) Write-Host $Msg -ForegroundColor Red    }

Write-Host ""
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "  DeepAgent PLC 离线部署" -ForegroundColor Cyan
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host ""

# ── 检测 docker 调用方式 ──
Write-Step "[1/4] 检测 Docker 环境 ..."
$UseWsl = $false
if (Get-Command docker -ErrorAction SilentlyContinue) {
    $UseWsl = $false
}
elseif (Get-Command wsl -ErrorAction SilentlyContinue) {
    $UseWsl = $true
    Write-Host "      未找到本机 docker，改用 'wsl docker' 调用" -ForegroundColor Yellow
}
else {
    Write-Err "      未找到 docker 或 wsl 命令！"
    Write-Err "      请先安装 Docker Desktop 或 WSL2 + Docker Engine。"
    exit 1
}

function Docker-Exec {
    param([string]$Cmd)
    if ($Script:UseWsl) {
        Invoke-Expression "wsl docker $Cmd"
    } else {
        Invoke-Expression "docker $Cmd"
    }
}

# 检测 daemon 是否运行
Docker-Exec "info" *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Err "      Docker daemon 未运行！"
    if ($UseWsl) {
        Write-Err "      请在 WSL 内执行: sudo service docker start"
    } else {
        Write-Err "      请先启动 Docker Desktop"
    }
    exit 1
}
Write-Ok "      Docker 可用"

# ── 准备 .env ──
Write-Step "[2/4] 准备 .env 环境变量 ..."
if (-not (Test-Path ".env")) {
    if (Test-Path ".env.example") {
        Copy-Item ".env.example" ".env"
        Write-Ok "      已从 .env.example 生成 .env，请按需修改（数据库密码 / D盘路径等）"
    } else {
        Write-Err "      未找到 .env.example，请手动创建 .env"
        exit 1
    }
} else {
    Write-Ok "      .env 已存在，跳过"
}
if ($UseWsl) {
    Write-Host "      提示: 当前为 WSL 环境，若需挂载 D 盘，.env 中请使用 /mnt/d/... 路径" -ForegroundColor Yellow
}

# ── 加载镜像 ──
Write-Step "[3/4] 加载 Docker 镜像 ..."
$ImagesTar = "deepagent-plc-all-images.tar"
if (-not (Test-Path $ImagesTar)) {
    Write-Err "      未找到镜像包: $ImagesTar"
    exit 1
}
$Images = @("deepagent-plc:latest", "deepagent-plc-nginx:latest", "mysql:8.0", "influxdb:2.7", "tdengine/tsdb:latest")
$AllLoaded = $true
foreach ($img in $Images) {
    $found = (Docker-Exec "images -q $img" | Out-String).Trim()
    if (-not $found) {
        Write-Host "      缺少镜像: $img" -ForegroundColor Yellow
        $AllLoaded = $false
    }
}
if ($AllLoaded) {
    Write-Ok "      5 个镜像均已存在，跳过 load"
} else {
    Write-Host "      正在 docker load (约 1.9G，请耐心等待) ..." -ForegroundColor Yellow
    Docker-Exec "load -i $ImagesTar"
    if ($LASTEXITCODE -ne 0) { Write-Err "      镜像加载失败"; exit 1 }
    Write-Ok "      镜像加载完成"
}

# ── 启动服务 ──
Write-Step "[4/4] 启动服务 (--no-build) ..."
Docker-Exec "compose up -d --no-build"
if ($LASTEXITCODE -ne 0) {
    Write-Err "      服务启动失败，请检查上方错误信息"
    exit 1
}

Write-Host ""
Write-Host "==============================================" -ForegroundColor Cyan
Write-Ok "  部署完成！"
Write-Host "----------------------------------------------" -ForegroundColor Cyan
Write-Host "  前端入口 : http://localhost:8001/" -ForegroundColor Cyan
Write-Host "  健康检查 : http://localhost:8000/health" -ForegroundColor Cyan
Write-Host "  API 文档 : http://localhost:8000/docs" -ForegroundColor Cyan
Write-Host "  查看日志 : docker compose logs -f" -ForegroundColor Cyan
Write-Host "==============================================" -ForegroundColor Cyan
