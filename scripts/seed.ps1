<#
.SYNOPSIS
    双租户种子（内存模式演示）
.DESCRIPTION
    完整的 API 模式种子由 devtools/seeds 提供，见模块 README。
#>

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

uv run python -m pyknora.devtools.seeds.tenants --mode memory
