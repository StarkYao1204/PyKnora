<#
.SYNOPSIS
    启动 API
.DESCRIPTION
    开发模式启动 FastAPI（uvicorn reload）。
#>

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
uv run uvicorn pyknora.app.main:app --host 127.0.0.1 --port 8000 --reload
