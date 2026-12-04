<#
.SYNOPSIS
    放行 PyKnora 局域网入站端口（需要管理员权限）
.DESCRIPTION
    添加一条入站放行规则，允许局域网设备访问本机的 PyKnora 端口。只需运行一次。
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\lan-firewall.ps1 -Port 80
    powershell -ExecutionPolicy Bypass -File scripts\lan-firewall.ps1 -Port 80 -Profile Any
#>
param(
    [int]$Port = 80,
    [ValidateSet("Private", "Any")]
    [string]$Profile = "Private"
)

$ErrorActionPreference = "Stop"

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "需要管理员权限：请在「以管理员身份运行」的 PowerShell 中执行本脚本。"
}

$ruleName = "PyKnora LAN ($Port)"
if (Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue) {
    Write-Host "规则已存在：$ruleName"
    exit 0
}

New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Protocol TCP -LocalPort $Port -Action Allow -Profile $Profile | Out-Null
Write-Host "已添加入站放行规则：$ruleName（配置文件：$Profile）"

if ($Profile -eq "Private") {
    $public = @(Get-NetConnectionProfile -ErrorAction SilentlyContinue |
        Where-Object { $_.NetworkCategory -eq 'Public' -and $_.IPv4Connectivity -ne 'NoTraffic' })
    if ($public.Count -gt 0) {
        Write-Host "注意：有活动网络的配置文件是「公用」，Private 规则对它不生效。" -ForegroundColor Yellow
        Write-Host "      把该网络改为「专用」（设置 → 网络和 Internet → 属性），或加 -Profile Any 重新运行。" -ForegroundColor Yellow
    }
}
