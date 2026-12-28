# 安装 WB-CF-Tunnel：开机自启的 cloudflared（token 方式，SYSTEM 运行）。
#
# 背景：2026-12-28 实际上线的 wb-pc tunnel 是用 --token 跑的受管 tunnel，
#       本机没有 ~/.cloudflared/config.yml，也没有 credentials 文件。
#       所以任务里不带 config，而是 --token-file 指向 ProgramData 下的受限副本。
#
# 用法（必须是管理员 PowerShell）：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install_cf_tunnel_task.ps1
#
# 行为：
#   1. 把 ~/.secrets/cf_tunnel_token.txt 复制到 C:\ProgramData\wb-cf-tunnel\tunnel_token.txt，
#      ACL 只留 SYSTEM + Administrators
#   2. 写 wrapper run-cf-tunnel.cmd（日志落 cloudflared.log）
#   3. 注册 WB-CF-Tunnel：AtStartup / SYSTEM / 无超时 / 失败重启
#   4. 启动任务；确认新进程 owner=SYSTEM 且日志出现 Registered tunnel connection 后，
#      才杀旧临时进程（默认 PID 5888，会先核对进程名与命令行）
#   5. 公网 /api/health 连续探测 3 次
#
# 不打印 token；结果写 C:\ProgramData\wb-cf-tunnel\setup-result.txt
param(
    [int]$OldPid = 5888
)
$ErrorActionPreference = 'Stop'

$base = 'C:\ProgramData\wb-cf-tunnel'
$result = Join-Path $base 'setup-result.txt'
$log = Join-Path $base 'cloudflared.log'
$tokenDst = Join-Path $base 'tunnel_token.txt'
$wrapper = Join-Path $base 'run-cf-tunnel.cmd'
$tokenSrc = Join-Path $env:USERPROFILE '.secrets\cf_tunnel_token.txt'
$cf = '<WB_ROOT>\cloudflared.exe'
$taskName = 'WB-CF-Tunnel'

New-Item -ItemType Directory -Force -Path $base | Out-Null
if (Test-Path $result) { Remove-Item $result -Force }

function Log([string]$m) {
    $line = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m
    Add-Content -Path $result -Value $line -Encoding UTF8
    Write-Host $line
}

try {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
    Log "elevated=$isAdmin"
    if (-not $isAdmin) { throw 'not elevated' }

    # --- 1. token 副本 + 收紧 ACL ---
    if (-not (Test-Path $tokenSrc)) { throw "token source missing: $tokenSrc" }
    if (Test-Path $tokenDst) { Remove-Item $tokenDst -Force }
    Copy-Item $tokenSrc $tokenDst -Force
    $acl = Get-Acl $tokenDst
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($r in @($acl.Access)) { $acl.RemoveAccessRule($r) | Out-Null }
    $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
        'NT AUTHORITY\SYSTEM', 'FullControl', 'Allow')))
    $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
        'BUILTIN\Administrators', 'FullControl', 'Allow')))
    Set-Acl -Path $tokenDst -AclObject $acl
    $srcLen = (Get-Item $tokenSrc).Length
    $dstLen = (Get-Item $tokenDst).Length
    Log "token copied len=$dstLen (src=$srcLen) acl=$(($acl.Access | ForEach-Object { $_.IdentityReference }) -join ',')"

    # --- 2. wrapper ---
    if (Test-Path $log) { Move-Item $log ($log + '.old') -Force }
    $lines = @(
        '@echo off',
        'setlocal',
        "`"$cf`" tunnel --no-autoupdate run --token-file `"$tokenDst`" >>`"$log`" 2>&1"
    )
    Set-Content -Path $wrapper -Value ($lines -join "`r`n") -Encoding ASCII
    Log "wrapper written: $wrapper"

    # --- 3. 注册任务 ---
    $action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument ('/c "' + $wrapper + '"')
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew -StartWhenAvailable
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
        -Principal $principal -Settings $settings -Force | Out-Null
    $task = Get-ScheduledTask -TaskName $taskName
    Log ("task registered: state={0} triggers={1} runAs={2} limit={3} restart={4}" -f `
        $task.State, (($task.Triggers | ForEach-Object { $_.CimClass.CimClassName }) -join ','), `
        $task.Principal.UserId, $task.Settings.ExecutionTimeLimit, $task.Settings.RestartCount)

    # --- 4. 启动并等待新连接 ---
    Start-ScheduledTask -TaskName $taskName
    $newProc = $null
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Seconds 1
        $newProc = Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" |
            Where-Object { $_.ProcessId -ne $OldPid } | Select-Object -First 1
        if ($newProc) { break }
    }
    if (-not $newProc) { throw 'new cloudflared process did not appear within 40s' }
    $newPid = $newProc.ProcessId
    $owner = Invoke-CimMethod -InputObject $newProc -MethodName GetOwner
    $ownerStr = "$($owner.Domain)\$($owner.User)"
    Log "new cloudflared pid=$newPid owner=$ownerStr"

    $registered = $false
    for ($i = 0; $i -lt 45; $i++) {
        Start-Sleep -Seconds 1
        if (Test-Path $log) {
            $txt = Get-Content $log -Raw -ErrorAction SilentlyContinue
            if ($txt -match 'Registered tunnel connection') { $registered = $true; break }
        }
        if (-not (Get-Process -Id $newPid -ErrorAction SilentlyContinue)) { break }
    }
    Log "registered=$registered alive=$([bool](Get-Process -Id $newPid -ErrorAction SilentlyContinue))"

    if (-not $registered) {
        Log 'FAIL: new connector not registered; old process left untouched'
        Log 'SETUP_DONE'
        exit 2
    }

    # --- 5. 杀旧临时进程（核对 PID/进程名/命令行） ---
    $old = Get-CimInstance Win32_Process -Filter "ProcessId=$OldPid"
    if ($old -and $old.Name -eq 'cloudflared.exe' -and $old.CommandLine -match 'tunnel .*--token') {
        Stop-Process -Id $OldPid -Force
        Log "killed old temporary pid=$OldPid"
    } else {
        Log "old pid=$OldPid not matching cloudflared token run; not killed"
    }

    Start-Sleep -Seconds 6
    for ($i = 1; $i -le 3; $i++) {
        try {
            $r = Invoke-WebRequest -Uri 'https://example.com/api/health' -UseBasicParsing -TimeoutSec 15 `
                -Headers @{ 'User-Agent' = 'wb-api-selfcheck/1.1' }
            Log "health#$i status=$($r.StatusCode)"
        } catch {
            Log "health#$i ERR $($_.Exception.Message)"
        }
        Start-Sleep -Seconds 2
    }

    foreach ($p in (Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'")) {
        $o = Invoke-CimMethod -InputObject $p -MethodName GetOwner
        Log "cloudflared pid=$($p.ProcessId) owner=$($o.Domain)\$($o.User)"
    }
    Log 'SETUP_DONE'
} catch {
    Log "ERROR: $($_.Exception.Message)"
    Log 'SETUP_DONE'
    exit 1
}
