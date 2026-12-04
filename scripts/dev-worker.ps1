<#
.SYNOPSIS
    在宿主机启动后台 Worker
.DESCRIPTION
    先启动依赖：docker compose -f docker/docker-compose.test.yml up -d
    Windows 自动使用 solo 进程池；并发数与是否内置巡检取自 .env。
.EXAMPLE
    .\scripts\dev-worker.ps1
    .\scripts\dev-worker.ps1 -Concurrency 4
    .\scripts\dev-worker.ps1 -NoBeat
#>
param(
    [int]$Concurrency = 0,
    [switch]$NoBeat
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

$workerArgs = @("run", "--frozen", "pyknora", "worker")
if ($Concurrency -gt 0) { $workerArgs += @("--concurrency", "$Concurrency") }
if ($NoBeat) { $env:WORKER_BEAT = "false" }

& uv @workerArgs
