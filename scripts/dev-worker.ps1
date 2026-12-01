<#
.SYNOPSIS
    启动 Worker
.DESCRIPTION
    阶段 1 只提供入口与配置校验，业务任务由 B-02 注册到 pyknora.worker.app。
#>
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
uv run procrastinate worker -a pyknora.worker.app:app
