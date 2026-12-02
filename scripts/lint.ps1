<#
.SYNOPSIS
    Ruff + import-linter（与 CI 同一套检查）
#>

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

uv run ruff format --check .
uv run ruff check .
uv run lint-imports
