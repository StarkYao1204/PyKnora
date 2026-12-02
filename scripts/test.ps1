<#
.SYNOPSIS
    运行测试
.DESCRIPTION
    不带参数跑全部；-Module identity 只跑单个模块。
.EXAMPLE
    .	est.ps1 -Module identity
#>

param([string]$Module = "")

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

if ($Module) {
    uv run pytest "src/pyknora/modules/$Module" -q
} else {
    uv run pytest -q
}
