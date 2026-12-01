<#
.SYNOPSIS
    安装依赖、生成 .env、初始化库
.DESCRIPTION
    检查 .env、同步依赖、执行空库迁移。
    A-02 起在此追加测试账号与双租户种子命令。
#>
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

if (-not (Test-Path .env)) {
    Copy-Item .env.example .env
    Write-Host "Created .env from .env.example. Review it before continuing."
}

uv sync
uv run alembic upgrade head
uv run alembic current
