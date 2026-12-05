<#
.SYNOPSIS
    局域网冒烟：按现行权限口径验证「登录 → 建号 / 注册审核 → 建个人库 → 上传 → 后台入库 → 检索 → 归属隔离」。
.DESCRIPTION
    经 nginx（HTTP）走真实 API 与真实 Celery Worker，逐项打印 PASS / FAIL；任一失败退出码为 1。
    覆盖：管理员登录、建普通用户、访客注册（待审 → 登录被拒 → 审核通过 → 登录成功）、
    管理员替成员建个人知识库（一个成员一个库）、成员在自己库上传与轮询、本人可检索、
    他人库不可见（上传 / 检索一律 404）、
    普通用户建库被拒（仅管理员）、重复上传幂等 200 / SKIPPED。
    注册限流按来源地址生效：同一地址 5 分钟内最多 5 次注册尝试，超限时该段记为跳过。
.EXAMPLE
    .\scripts\lan-smoke.ps1
    .\scripts\lan-smoke.ps1 -Port 8080
    .\scripts\lan-smoke.ps1 -AdminUser lan_admin -AdminPass "LanAdmin-Pass-2026!"
#>
param(
    [int]$Port = 80,
    [string]$HostAddress = "127.0.0.1",
    [string]$AdminUser = "lan_admin",
    [string]$AdminPass = "LanAdmin-Pass-2026!",
    [string]$MemberPass = "MemberPass-2026!"
)

$ErrorActionPreference = "Stop"
$base = "http://${HostAddress}:${Port}/api/v1"
$script:failures = 0
$script:jars = @()
$script:respFile = Join-Path $env:TEMP ("pyknora_lan_smoke_" + [guid]::NewGuid().ToString('N') + ".json")
$script:bodyFile = Join-Path $env:TEMP ("pyknora_lan_smoke_" + [guid]::NewGuid().ToString('N') + ".body")
$script:wsId = $null

function New-Jar {
    $jar = Join-Path $env:TEMP ("pyknora_lan_smoke_" + [guid]::NewGuid().ToString('N') + ".cookies")
    $script:jars += $jar
    return $jar
}

$script:anonJar = New-Jar

function Write-Step([string]$name) { Write-Host "`n== $name" -ForegroundColor Cyan }
function Write-Ok([string]$msg) { Write-Host "   [PASS] $msg" -ForegroundColor Green }
function Write-Bad([string]$msg) {
    Write-Host "   [FAIL] $msg" -ForegroundColor Red
    $script:failures++
}
function Write-Skip([string]$msg) { Write-Host "   [SKIP] $msg" -ForegroundColor Yellow }

function Invoke-Api {
    param(
        [string]$Method = "GET",
        [string]$Path,
        [string]$Body = $null,
        [string]$Csrf = $null,
        [string[]]$Files = @(),
        [string]$Jar = $script:anonJar
    )
    $curlArgs = @(
        "-s", "-o", $script:respFile, "-w", "%{http_code}",
        "-X", $Method, "-c", $Jar, "-b", $Jar,
        "--max-time", "60"
    )
    if ($Csrf) { $curlArgs += @("-H", "X-CSRF-Token: $Csrf") }
    # 注意：param 声明的 [string]$Body 会把 $null 转成空串，这里必须用真值判断。
    # Windows PowerShell 5 把含引号的参数交给 curl.exe 时会破坏 JSON，因此请求体一律
    # 先写 UTF-8 文件，再用 --data-binary "@文件" 发送。
    if ($Body) {
        [System.IO.File]::WriteAllText($script:bodyFile, $Body, (New-Object System.Text.UTF8Encoding $false))
        $curlArgs += @("-H", "Content-Type: application/json", "--data-binary", "@$($script:bodyFile)")
    }
    foreach ($item in $Files) { $curlArgs += @("-F", $item) }
    $curlArgs += "$base$Path"
    $code = & curl.exe @curlArgs
    $text = ""
    if (Test-Path $script:respFile) { $text = [System.IO.File]::ReadAllText($script:respFile) }
    $parsed = $null
    if ($text) { try { $parsed = $text | ConvertFrom-Json } catch { $parsed = $null } }
    return [pscustomobject]@{ code = [int]$code; text = $text; json = $parsed }
}

function Get-Csrf([string]$Jar = $script:anonJar) {
    $r = Invoke-Api -Path "/auth/csrf" -Jar $Jar
    if ($r.code -ne 200 -or $null -eq $r.json) { throw "GET /auth/csrf 失败：HTTP $($r.code)" }
    return [string]$r.json.data.csrf_token
}

# 每个身份用独立 Cookie 罐：CSRF 是 double-submit（Cookie + 请求头成对校验），
# 共用罐会让后登录者的 CSRF 轮换把前一个身份的头令牌顶掉。
function Connect-User([string]$username, [string]$password, [string]$Jar = $null) {
    if (-not $Jar) { $Jar = New-Jar }
    $csrf = Get-Csrf -Jar $Jar
    $body = (@{ username = $username; password = $password } | ConvertTo-Json -Compress)
    $r = Invoke-Api -Method "POST" -Path "/auth/login" -Body $body -Csrf $csrf -Jar $Jar
    $token = $csrf
    if ($r.code -eq 200 -and $null -ne $r.json) { $token = [string]$r.json.data.csrf_token }
    return [pscustomobject]@{ result = $r; csrf = $token; jar = $Jar }
}

function Wait-Ingest([string]$csrf, [string]$jobId, [string]$Jar) {
    for ($i = 0; $i -lt 60; $i++) {
        $r = Invoke-Api -Path "/workspaces/$($script:wsId)/ingestion-jobs/$jobId" -Csrf $csrf -Jar $Jar
        if ($r.code -ne 200 -or $null -eq $r.json) { return $null }
        $status = [string]$r.json.status
        if ($status -eq "SUCCEEDED" -or $status -eq "FAILED") { return $r.json }
        Start-Sleep -Seconds 2
    }
    return $null
}

function New-SampleFile([string]$marker) {
    $path = Join-Path $env:TEMP ("pyknora_lan_smoke_" + $marker + ".txt")
    $text = "局域网冒烟样本。编号 $marker，差旅住宿费上限 600 元。`n"
    [System.IO.File]::WriteAllText($path, $text, (New-Object System.Text.UTF8Encoding $false))
    return $path
}

$tag = [guid]::NewGuid().ToString('N').Substring(0, 8)
$markerA = "LANA$tag"
$markerB = "LANB$tag"
$fileA = New-SampleFile $markerA
$fileB = New-SampleFile $markerB

try {
    Write-Step "1. 健康检查"
    $r = Invoke-Api -Path "/health/live"
    if ($r.code -eq 200) { Write-Ok "GET /health/live → 200" } else { Write-Bad "GET /health/live → $($r.code)" }

    Write-Step "2. 管理员登录"
    $admin = Connect-User $AdminUser $AdminPass
    if ($admin.result.code -ne 200) {
        Write-Bad "管理员登录失败：HTTP $($admin.result.code) $($admin.result.text)"
        throw "管理员登录失败，后续步骤无法继续。"
    }
    $adminCsrf = $admin.csrf
    $adminJar = $admin.jar
    Write-Ok "管理员 $AdminUser 登录成功"

    $r = Invoke-Api -Path "/workspaces" -Csrf $adminCsrf -Jar $adminJar
    if ($r.code -ne 200) { throw "GET /workspaces 失败：HTTP $($r.code)" }
    $script:wsId = [string]$r.json.data.items[0].workspace_id
    Write-Ok "工作区 $($script:wsId)"


    Write-Step "4. 管理员建普通用户 A"
    $userA = "smoke.a.$tag"
    $createBody = (@{
            username = $userA; display_name = "Smoke A"; password = $MemberPass; role = "USER"
        } | ConvertTo-Json -Compress)
    $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/members/create-user" `
        -Body $createBody -Csrf $adminCsrf -Jar $adminJar
    if ($r.code -eq 201) { Write-Ok "建号 $userA → 201" } else { Write-Bad "建号 → $($r.code) $($r.text)" }
    $userAId = [string]$r.json.data.user.user_id

    # 一个成员只能有一个个人知识库：管理员替 A 建库并指定归属，A 只能往自己的库里上传。
    $kbBody = (@{
            name = "LAN-Smoke-$tag"; description = "局域网冒烟"; owner_user_id = $userAId
        } | ConvertTo-Json -Compress)
    $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/knowledge-bases" `
        -Body $kbBody -Csrf $adminCsrf -Jar $adminJar
    if ($r.code -eq 201) { Write-Ok "替 A 建个人库 201" } else { Write-Bad "建库 → $($r.code) $($r.text)" }
    $kbId = [string]$r.json.kb_id

    Write-Step "5. 访客自助注册 B → 待审 → 审核通过"
    $userB = "smoke.b.$tag"
    $anonCsrf = Get-Csrf
    $regBody = (@{ username = $userB; password = $MemberPass } | ConvertTo-Json -Compress)
    $r = Invoke-Api -Method "POST" -Path "/auth/register" -Body $regBody -Csrf $anonCsrf
    if ($r.code -eq 429) {
        Write-Skip "注册被来源地址限流（429），跳过 B 的注册审核段"
        $userB = $null
    } elseif ($r.code -eq 201 -and [string]$r.json.data.status -eq "PENDING") {
        Write-Ok "注册受理 201，状态 PENDING"
        $pendingLogin = Connect-User $userB $MemberPass $script:anonJar
        if ($pendingLogin.result.code -eq 403) { Write-Ok "未审核登录被拒 403 ACCOUNT_PENDING" }
        else { Write-Bad "未审核登录应为 403，实际 $($pendingLogin.result.code)" }
        # 用管理员自己的罐查待审并审核，避免影响匿名罐的 CSRF 对。
        $r = Invoke-Api -Path "/workspaces/$($script:wsId)/registrations" -Csrf $adminCsrf -Jar $adminJar
        $pending = @($r.json.data | Where-Object { $_.username -eq $userB })
        if ($pending.Count -ge 1) {
            $uid = [string]$pending[0].user_id
            $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/registrations/$uid/approve" `
                -Csrf $adminCsrf -Jar $adminJar
            if ($r.code -eq 200) { Write-Ok "审核通过 → ACTIVE" } else { Write-Bad "审核 → $($r.code) $($r.text)" }
            $approvedLogin = Connect-User $userB $MemberPass
            if ($approvedLogin.result.code -eq 200) { Write-Ok "审核后登录成功" }
            else { Write-Bad "审核后登录 → $($approvedLogin.result.code)" }
        } else {
            Write-Bad "待审列表里找不到 $userB"
        }
    } else {
        Write-Bad "注册 → $($r.code) $($r.text)"
    }

    Write-Step "6. 用户 A 上传 → 轮询任务"
    $a = Connect-User $userA $MemberPass
    if ($a.result.code -ne 200) { throw "用户 A 登录失败：HTTP $($a.result.code)" }
    $aCsrf = $a.csrf
    $aJar = $a.jar
    $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/knowledge-bases/$kbId/documents/upload" `
        -Csrf $aCsrf -Jar $aJar -Files @("file=@$fileA;type=text/plain")
    if ($r.code -eq 201 -and [string]$r.json.job_status -eq "QUEUED") { Write-Ok "上传 201 + QUEUED" }
    else { Write-Bad "上传 → $($r.code) $($r.text)" }
    $docA = [string]$r.json.document_id
    $jobA = [string]$r.json.job_id
    $done = Wait-Ingest $aCsrf $jobA $aJar
    if ($null -ne $done -and [string]$done.status -eq "SUCCEEDED") { Write-Ok "Worker 处理完成 SUCCEEDED" }
    elseif ($null -eq $done) { Write-Bad "任务轮询超时（120 秒）" }
    else { Write-Bad "任务终态 $($done.status)：$($done.failure_reason)" }

    Write-Step "7. 用户 B 上传 → 轮询任务"
    $docB = $null
    $kbB = $null
    if ($userB) {
        $b = Connect-User $userB $MemberPass
        if ($b.result.code -eq 200) {
            $bCsrf = $b.csrf
            $bJar = $b.jar
            # B 只能往自己的个人库上传：管理员替 B 建库并指定归属。
            $userBId = [string]$approvedLogin.result.json.data.user.user_id
            $kbBBody = (@{
                    name = "LAN-Smoke-B-$tag"; description = "局域网冒烟"; owner_user_id = $userBId
                } | ConvertTo-Json -Compress)
            $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/knowledge-bases" `
                -Body $kbBBody -Csrf $adminCsrf -Jar $adminJar
            if ($r.code -eq 201) { Write-Ok "替 B 建个人库 201" } else { Write-Bad "替 B 建库 → $($r.code) $($r.text)" }
            $kbB = [string]$r.json.kb_id
            if ($kbB) {
                $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/knowledge-bases/$kbB/documents/upload" `
                    -Csrf $b.csrf -Jar $b.jar -Files @("file=@$fileB;type=text/plain")
                if ($r.code -eq 201) { Write-Ok "B 上传 201（自己的库）" } else { Write-Bad "B 上传 → $($r.code) $($r.text)" }
                $docB = [string]$r.json.document_id
                $doneB = Wait-Ingest $b.csrf ([string]$r.json.job_id) $b.jar
                if ($null -ne $doneB -and [string]$doneB.status -eq "SUCCEEDED") { Write-Ok "B 的任务 SUCCEEDED" }
                else { Write-Bad "B 的任务未成功" }
            } else {
                Write-Bad "B 没有个人库，跳过上传"
            }
        } else {
            Write-Bad "B 登录 → $($b.result.code)"
        }
    } else {
        Write-Skip "B 未创建，跳过"
    }

    Write-Step "8. 归属隔离：A 检索"
    $qA = (@{ query = $markerA; kb_ids = @($kbId); top_k = 5 } | ConvertTo-Json -Compress)
    $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/retrieval/search" `
        -Body $qA -Csrf $aCsrf -Jar $aJar
    $idsA = @()
    if ($r.code -eq 200) { $idsA = @($r.json.items | ForEach-Object { [string]$_.ref.document_id }) }
    if ($idsA -contains $docA) { Write-Ok "A 检索命中自己的文档" } else { Write-Bad "A 未检索到自己的文档（$($r.text)）" }
    if ($docB -and $kbB) {
        # 他人的个人库按不存在处理：检索与上传都是 404，文档本身也不会出现在结果里。
        $qB = (@{ query = $markerB; kb_ids = @($kbB); top_k = 5 } | ConvertTo-Json -Compress)
        $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/retrieval/search" `
            -Body $qB -Csrf $aCsrf -Jar $aJar
        if ($r.code -eq 404) { Write-Ok "A 检索 B 的库 → 404（归属隔离生效）" }
        else { Write-Bad "A 检索 B 的库应为 404，实际 $($r.code)" }
        $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/knowledge-bases/$kbB/documents/upload" `
            -Csrf $aCsrf -Jar $aJar -Files @("file=@$fileB;type=text/plain")
        if ($r.code -eq 404) { Write-Ok "A 往 B 的库上传 → 404" }
        else { Write-Bad "A 往 B 的库上传应为 404，实际 $($r.code)" }
    }

    Write-Step "9. 管理员检索全部"
    $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/retrieval/search" `
        -Body $qA -Csrf $adminCsrf -Jar $adminJar
    $idsAdmin = @()
    if ($r.code -eq 200) { $idsAdmin = @($r.json.items | ForEach-Object { [string]$_.ref.document_id }) }
    if ($idsAdmin -contains $docA) { Write-Ok "管理员检索到 A 的文档" } else { Write-Bad "管理员未检索到 A 的文档" }
    if ($docB -and $kbB) {
        $qAdminB = (@{ query = $markerB; kb_ids = @($kbB); top_k = 5 } | ConvertTo-Json -Compress)
        $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/retrieval/search" `
            -Body $qAdminB -Csrf $adminCsrf -Jar $adminJar
        $idsAdminB = @()
        if ($r.code -eq 200) { $idsAdminB = @($r.json.items | ForEach-Object { [string]$_.ref.document_id }) }
        if ($idsAdminB -contains $docB) { Write-Ok "管理员检索到 B 的文档" } else { Write-Bad "管理员未检索到 B 的文档" }
    }

    Write-Step "10. 普通用户建库被拒（仅管理员）"
    $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/knowledge-bases" `
        -Body (@{ name = "LAN-Should-Fail-$tag"; description = "" } | ConvertTo-Json -Compress) `
        -Csrf $aCsrf -Jar $aJar
    if ($r.code -eq 403) { Write-Ok "A 建库 → 403" } else { Write-Bad "A 建库应为 403，实际 $($r.code)" }

    Write-Step "11. 重复上传幂等"
    $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/knowledge-bases/$kbId/documents/upload" `
        -Csrf $aCsrf -Jar $aJar -Files @("file=@$fileA;type=text/plain")
    if ($r.code -eq 200 -and [string]$r.json.job_status -eq "SKIPPED") { Write-Ok "重复上传 → 200 SKIPPED" }
    else { Write-Bad "重复上传 → $($r.code) $($r.text)" }

    Write-Step "12. 流式问答（SSE 事件顺序与引用脱敏）"
    $askBody = (@{ query = $markerA; kb_ids = @($kbId); stream = $true } | ConvertTo-Json -Compress)
    $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/qa/ask" `
        -Body $askBody -Csrf $aCsrf -Jar $aJar
    if ($r.code -eq 200) {
        $t = $r.text
        $pMeta = $t.IndexOf("event: meta")
        $pDelta = $t.IndexOf("event: delta")
        $pCite = $t.IndexOf("event: citations")
        $pDone = $t.IndexOf("event: done")
        if ($pMeta -ge 0 -and $pDelta -ge 0 -and $pCite -ge 0 -and $pDone -ge 0 `
            -and $pMeta -lt $pDelta -and $pDelta -lt $pCite -and $pCite -lt $pDone) {
            Write-Ok "事件顺序 meta → delta → citations → done"
        } else { Write-Bad "SSE 事件顺序不符合预期：$t" }
        $citeLine = @($t -split "`n" | Where-Object { $_ -like "data: *" -and $_ -match '"items"' })[0]
        if ($citeLine -and $citeLine -match '"quote_hash"' -and $citeLine -notmatch '"text"') {
            Write-Ok "引用只含定位与 quote_hash，不含正文"
        } else { Write-Bad "citations 可能包含正文：$citeLine" }
    } else {
        Write-Bad "流式问答 → $($r.code) $($r.text)"
    }

    Write-Step "13. 双客户端同时上传 → 轮询 → 检索"
    $markerC = "LAN-CONCURRENT-A-$tag"
    $markerD = "LAN-CONCURRENT-B-$tag"
    $fileC = Join-Path $env:TEMP ("pyknora_lan_c_" + $tag + ".txt")
    $fileD = Join-Path $env:TEMP ("pyknora_lan_d_" + $tag + ".txt")
    $respC = Join-Path $env:TEMP ("pyknora_lan_c_" + $tag + ".json")
    $respD = Join-Path $env:TEMP ("pyknora_lan_d_" + $tag + ".json")
    [System.IO.File]::WriteAllText($fileC, "# 并发设备一`n$markerC", (New-Object System.Text.UTF8Encoding $false))
    [System.IO.File]::WriteAllText($fileD, "# 并发设备二`n$markerD", (New-Object System.Text.UTF8Encoding $false))
    $secondCsrf = $adminCsrf
    $secondJar = $adminJar
    $secondKb = $kbId
    if ($userB -and $kbB) { $secondCsrf = $bCsrf; $secondJar = $bJar; $secondKb = $kbB }
    $uploadPath = "$base/workspaces/$($script:wsId)/knowledge-bases/$kbId/documents/upload"
    # 第二个客户端上传到自己的库（管理员时就是同一个库）。
    $uploadPathSecond = "$base/workspaces/$($script:wsId)/knowledge-bases/$secondKb/documents/upload"
    $argsC = @("-s", "-o", $respC, "-w", "%{http_code}", "-X", "POST", "-c", $aJar, "-b", $aJar,
        "-H", ('"X-CSRF-Token: ' + $aCsrf + '"'),
        "-F", ('"file=@' + $fileC + ';type=text/plain"'), $uploadPath)
    $argsD = @("-s", "-o", $respD, "-w", "%{http_code}", "-X", "POST", "-c", $secondJar, "-b", $secondJar,
        "-H", ('"X-CSRF-Token: ' + $secondCsrf + '"'),
        "-F", ('"file=@' + $fileD + ';type=text/plain"'), $uploadPathSecond)
    $started = Get-Date
    $pC = Start-Process -FilePath "curl.exe" -ArgumentList $argsC -NoNewWindow -PassThru
    $pD = Start-Process -FilePath "curl.exe" -ArgumentList $argsD -NoNewWindow -PassThru
    $null = $pC.WaitForExit(60000)
    $null = $pD.WaitForExit(60000)
    $elapsed = ((Get-Date) - $started).TotalSeconds
    $jsonC = $null; $jsonD = $null
    if (Test-Path $respC) { try { $jsonC = (Get-Content $respC -Raw) | ConvertFrom-Json } catch { } }
    if (Test-Path $respD) { try { $jsonD = (Get-Content $respD -Raw) | ConvertFrom-Json } catch { } }
    if ($null -ne $jsonC -and $null -ne $jsonD -and $elapsed -lt 10) {
        Write-Ok "两个客户端并发上传均被受理（$([math]::Round($elapsed,1)) 秒）"
        $doneC = Wait-Ingest $aCsrf ([string]$jsonC.job_id) $aJar
        $doneD = Wait-Ingest $secondCsrf ([string]$jsonD.job_id) $secondJar
        if ($null -ne $doneC -and [string]$doneC.status -eq "SUCCEEDED") { Write-Ok "客户端一入库 SUCCEEDED" }
        else { Write-Bad "客户端一入库未成功" }
        if ($null -ne $doneD -and [string]$doneD.status -eq "SUCCEEDED") { Write-Ok "客户端二入库 SUCCEEDED" }
        else { Write-Bad "客户端二入库未成功" }
        $qC = (@{ query = $markerC; kb_ids = @($kbId); top_k = 5 } | ConvertTo-Json -Compress)
        $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/retrieval/search" `
            -Body $qC -Csrf $aCsrf -Jar $aJar
        $docC = [string]$jsonC.document_id
        $idsC = @($r.json.items | ForEach-Object { [string]$_.ref.document_id })
        if ($idsC -contains $docC) { Write-Ok "客户端一检索到自己的并发文档" }
        else { Write-Bad "客户端一未检索到并发文档（$($r.text)）" }
            $qD = (@{ query = $markerD; kb_ids = @($secondKb); top_k = 5 } | ConvertTo-Json -Compress)
        $r = Invoke-Api -Method "POST" -Path "/workspaces/$($script:wsId)/retrieval/search" `
            -Body $qD -Csrf $secondCsrf -Jar $secondJar
        $docD = [string]$jsonD.document_id
        $idsD = @($r.json.items | ForEach-Object { [string]$_.ref.document_id })
        if ($idsD -contains $docD) { Write-Ok "客户端二检索到自己的并发文档" }
        else { Write-Bad "客户端二未检索到并发文档（$($r.text)）" }
    } else {
        Write-Bad "并发上传失败或耗时过长（$([math]::Round($elapsed,1)) 秒）"
    }

    Write-Host ""
    if ($script:failures -eq 0) {
        Write-Host "冒烟全部通过（13 段）。" -ForegroundColor Green
    } else {
        Write-Host "冒烟存在 $($script:failures) 项失败，请查看上方 [FAIL] 行。" -ForegroundColor Red
        exit 1
    }
} finally {
    Remove-Item $script:respFile, $script:bodyFile, $fileA, $fileB -ErrorAction SilentlyContinue
    Remove-Item $fileC, $fileD, $respC, $respD -ErrorAction SilentlyContinue
    foreach ($jar in $script:jars) { Remove-Item $jar -ErrorAction SilentlyContinue }
}
