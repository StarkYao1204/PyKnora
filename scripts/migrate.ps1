<#
.SYNOPSIS
    迁移执行与合并检查
.DESCRIPTION
    执行 Alembic 迁移并检查单头。
#>

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
uv run alembic upgrade head
$heads = uv run alembic heads
if (($heads | Measure-Object -Line).Lines -ne 1) {
    throw "Alembic 存在多头，请先执行 alembic merge"
}
