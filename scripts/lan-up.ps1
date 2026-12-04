<#
.SYNOPSIS
    局域网一键起 PyKnora（HTTP）
.DESCRIPTION
    1. 首次运行从 .env.lan.example 生成 .env.lan，并自动生成随机主密钥与建管理员验证码（验证码打印在终端）
    2. 检查防火墙规则；没有则提示以管理员身份运行 scripts/lan-firewall.ps1
    3. docker compose 构建镜像并启动全套服务（nginx / api / worker / redis / db）
    4. 轮询健康检查，打印局域网访问地址
.EXAMPLE
    .\scripts\lan-up.ps1
    .\scripts\lan-up.ps1 -Port 8080
    .\scripts\lan-up.ps1 -NoBuild
#>
param(
    [int]$Port = 80,
    [switch]$NoBuild
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

function Get-LanAddresses {
    # 优先列出带默认网卡的网卡（真正连着路由器、其他设备能访问到的网络）；
    # 虚拟网卡（VMware / Hyper-V / WSL 的 192.168.x.1）排后面，免得误导。
    $preferred = @(Get-NetIPConfiguration -ErrorAction SilentlyContinue |
        Where-Object { $_.IPv4DefaultGateway -and $_.IPv4Address } |
        ForEach-Object { $_.IPv4Address.IPAddress })
    $others = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object {
            $_.IPAddress -notlike '127.*' -and
            $_.IPAddress -notlike '169.254.*' -and
            $_.InterfaceAlias -notmatch 'vEthernet|WSL|Loopback|Docker'
        } |
        Select-Object -ExpandProperty IPAddress |
        Where-Object { $preferred -notcontains $_ })
    $result = @($preferred) + @($others)
    if ($result.Count -eq 0) {
        $result = @([System.Net.Dns]::GetHostAddresses($env:COMPUTERNAME) |
            Where-Object { $_.AddressFamily -eq 'InterNetwork' } |
            ForEach-Object { $_.IPAddressToString })
    }
    return $result
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "未找到 docker 命令：请先安装并启动 Docker Desktop。"
}
docker info | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Docker 未运行：请先启动 Docker Desktop。" }

# 1. 配置文件：首次运行生成，带上随机主密钥与建管理员验证码
if (-not (Test-Path .env.lan)) {
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $keyBytes = New-Object byte[] 32
    $rng.GetBytes($keyBytes)
    $key = ($keyBytes | ForEach-Object { $_.ToString('x2') }) -join ''
    $codeBytes = New-Object byte[] 16
    $rng.GetBytes($codeBytes)
    $adminCode = ($codeBytes | ForEach-Object { $_.ToString('x2') }) -join ''
    $content = [System.IO.File]::ReadAllText(
        (Join-Path (Get-Location) ".env.lan.example"), [System.Text.Encoding]::UTF8)
    $content = $content -replace '(?m)^MASTER_KEY=$', "MASTER_KEY=$key"
    $content = $content -replace '(?m)^ADMIN_REGISTER_CODE=$', "ADMIN_REGISTER_CODE=$adminCode"
    # 不带 BOM 的 UTF-8：带 BOM 会让第一行的键名读不出来。
    [System.IO.File]::WriteAllText(
        (Join-Path (Get-Location) ".env.lan"), $content, (New-Object System.Text.UTF8Encoding $false))
    Write-Host "[1/4] 已生成 .env.lan（含随机主密钥）。默认使用离线模型替身；需要真实模型时编辑该文件。"
    Write-Host "      建管理员验证码已生成（凭它可在任意设备新建工作区并直接成为管理员），请妥善保存："
    Write-Host "      ADMIN_REGISTER_CODE = $adminCode" -ForegroundColor Cyan
    Write-Host "      之后可在 .env.lan 里查看或修改；接口为 POST /auth/register-admin。"
} else {
    Write-Host "[1/4] 使用已有的 .env.lan。"
    # 只检测键名是否存在且非空，不读取、不输出任何值。
    $codeLine = Select-String -Path .env.lan -Pattern '^\s*ADMIN_REGISTER_CODE=' | Select-Object -First 1
    if ($null -eq $codeLine -or ($codeLine.Line -replace '^\s*ADMIN_REGISTER_CODE=', '') -notmatch '\S') {
        Write-Host "      注意：.env.lan 未配置 ADMIN_REGISTER_CODE，register-admin（验证码建管理员）接口处于关闭状态（403）。" -ForegroundColor Yellow
        Write-Host "      如需启用，请手动在 .env.lan 里填写 ADMIN_REGISTER_CODE=<随机串>，然后重新运行本脚本。" -ForegroundColor Yellow
    }
}

$addresses = Get-LanAddresses
$ruleName = "PyKnora LAN ($Port)"

# 2. 防火墙：需要管理员权限，本脚本不自行修改，只提示
if (Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue) {
    Write-Host "[2/4] 防火墙规则已存在：$ruleName"
} else {
    Write-Host "[2/4] 尚未放行入站端口 $Port。请以管理员身份运行一次：" -ForegroundColor Yellow
    Write-Host "      powershell -ExecutionPolicy Bypass -File scripts\lan-firewall.ps1 -Port $Port" -ForegroundColor Yellow
    Write-Host "      （放行前本机可访问，局域网其他设备访问不到。）" -ForegroundColor Yellow
}

# 3. 启动
$env:LAN_PORT = "$Port"
$composeArgs = @("compose", "-f", "docker/docker-compose.lan.yml", "up", "-d")
if (-not $NoBuild) { $composeArgs += "--build" }
Write-Host "[3/4] docker compose $($composeArgs -join ' ')（首次构建镜像需要几分钟）..."
& docker @composeArgs
if ($LASTEXITCODE -ne 0) { throw "docker compose 启动失败，请查看上方日志。" }

# 4. 健康检查
Write-Host "[4/4] 等待服务就绪..."
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    try {
        $response = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/v1/health/ready" -UseBasicParsing -TimeoutSec 3
        if ($response.StatusCode -eq 200) { $ready = $true; break }
    } catch { }
    Start-Sleep -Seconds 2
}

if ($ready) {
    Write-Host ""
    Write-Host "服务已就绪。局域网访问地址（第一行是连着路由器的网卡，其他设备优先用它）：" -ForegroundColor Green
    foreach ($ip in $addresses) {
        Write-Host ("  页面 / 接口文档：http://{0}:{1}/docs        健康检查：http://{0}:{1}/api/v1/health/live" -f $ip, $Port) -ForegroundColor Green
    }
    Write-Host ""
    Write-Host "停止：docker compose -f docker/docker-compose.lan.yml down（加 -v 会同时删除数据卷）"
} else {
    Write-Host "服务在两分钟内没有就绪，请查看日志：docker compose -f docker/docker-compose.lan.yml logs api worker" -ForegroundColor Red
    exit 1
}
