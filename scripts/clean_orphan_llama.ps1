<#
  고아 llama-server 청소.

  ollama.exe 가 죽어도 자식 llama-server.exe 는 살아남아 메모리를 그대로 쥔다.
  2026-08-28 실측: 고아 넷이 **커밋 84GB + VRAM 30GB** 를 물고 있었고, 시스템이
  스왑으로 넘어가 로더가 멈췄다. 물리 49.2GB(77%) -> 12.1GB(19%).

  이 저장소는 「Ollama 를 죽여도 llama-server 자식은 고아로 남아 VRAM 을 쥔다」를
  이미 기록해 뒀는데, VRAM 문제로만 알고 있었다. 호스트 RAM 도 32GB 씩 문다.
  자비스 재기동·정찰기 재기동·모델 pull 마다 하나씩 쌓인다.

  ## 오탐을 막는 두 가지

  1) 부모 PID 가 살아 있는 ollama.exe 목록에 있으면 건드리지 않는다.
  2) 윈도우는 PID 를 재사용한다. 그래서 부모라고 주장하는 ollama 가 자식보다
     **나중에 생겼으면** 진짜 부모가 아니다 - 그것도 고아로 본다.
  3) 갓 태어난 쌍을 죽이지 않도록 GraceSeconds 보다 어린 프로세스는 건너뛴다.
#>
param(
    [int]$GraceSeconds = 60,
    [switch]$WhatIfOnly,
    [switch]$FunctionsOnly
)

function Get-EngineCardLease {
    $locator = Join-Path $env:LOCALAPPDATA 'Sonjari\engine_card_lease.path'
    if ([IO.File]::Exists($locator)) {
        try { $journal = [IO.File]::ReadAllText($locator) }
        catch { return [pscustomobject]@{ phase = 'unreadable' } }
    } elseif ($env:JARVIS_DATA_DIR) {
        $journal = Join-Path $env:JARVIS_DATA_DIR 'engine_card_lease.json'
    } elseif ($env:JARVIS_RUNTIME_ROOT) {
        $journal = Join-Path $env:JARVIS_RUNTIME_ROOT 'data\engine_card_lease.json'
    } else {
        # config._default_runtime_root also prefers existing older installations.
        $root = Join-Path $env:LOCALAPPDATA 'Sonjari'
        foreach ($name in 'AltureJarvis', 'Ontelic') {
            $legacy = Join-Path $env:LOCALAPPDATA $name
            if ([IO.Directory]::Exists($legacy)) { $root = $legacy; break }
        }
        $journal = Join-Path $root 'data\engine_card_lease.json'
    }
    try {
        $lease = [IO.File]::ReadAllText($journal) | ConvertFrom-Json -ErrorAction Stop
        if (-not $lease) { throw 'empty engine lease' }
        return $lease
    } catch [IO.FileNotFoundException] { return }
      catch [IO.DirectoryNotFoundException] { return }
      catch { return [pscustomobject]@{ phase = 'unreadable' } }
}

function Test-EngineLlamaProcess($process, $lease) {
    if ($lease.phase -eq 'unreadable') { return $true }
    $configured = $env:JARVIS_LLAMA_EXE
    if (-not $configured) { $configured = 'D:\tools\llama.cpp-b12973\llama-server.exe' }
    foreach ($exe in @($configured, $lease.engine_exe)) {
        if ($exe -and $process.ExecutablePath -and
            [IO.Path]::GetFullPath($exe) -eq [IO.Path]::GetFullPath($process.ExecutablePath)) { return $true }
    }
    if ($lease.child -and $process.ProcessId -eq $lease.child.pid) {
        if (-not $process.CreationDate) { return $true }
        $epoch = [datetimeoffset]::FromUnixTimeSeconds(0).UtcDateTime
        $birth = ($process.CreationDate.ToUniversalTime() - $epoch).TotalSeconds
        return [math]::Abs($birth - [double]$lease.child.created) -lt 0.001
    }
    return $false
}

function Get-OrphanLlamaServer {
    param([int]$GraceSeconds = 60)

    $now = Get-Date
    $lease = Get-EngineCardLease
    $ollama = @{}
    foreach ($p in Get-CimInstance Win32_Process -Filter "Name='ollama.exe'" -ErrorAction SilentlyContinue) {
        $ollama[[int]$p.ProcessId] = $p.CreationDate
    }

    $found = @()
    foreach ($child in Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
             Where-Object { $_.Name -like 'llama-server*' }) {
        $born = $child.CreationDate
        if (Test-EngineLlamaProcess $child $lease) { continue }
        if ($born -and ($now - $born).TotalSeconds -lt $GraceSeconds) { continue }

        $ppid = [int]$child.ParentProcessId
        $orphan = $true
        if ($ollama.ContainsKey($ppid)) {
            $parentBorn = $ollama[$ppid]
            # 부모가 자식보다 나중에 생겼다면 PID 재사용이다 - 진짜 부모가 아니다.
            if (-not $parentBorn -or -not $born -or $parentBorn -le $born) { $orphan = $false }
        }
        if ($orphan) { $found += $child }
    }
    return $found
}

if ($FunctionsOnly) { return }
$orphans = Get-OrphanLlamaServer -GraceSeconds $GraceSeconds
if (-not $orphans -or $orphans.Count -eq 0) {
    Write-Output "고아 없음"
    exit 0
}

$freed = 0
foreach ($o in $orphans) {
    $mb = [math]::Round($o.PrivatePageCount / 1MB)
    if (-not $WhatIfOnly) {
        # Pin the process handle and check its birth before acting on a CIM snapshot.
        $live = $null
        try {
            $live = Get-Process -Id $o.ProcessId -ErrorAction Stop
            $null = $live.Handle
            if (-not $o.CreationDate -or
                [math]::Abs(($live.StartTime.ToUniversalTime() - $o.CreationDate.ToUniversalTime()).TotalMilliseconds) -ge 1 -or
                (Test-EngineLlamaProcess $o (Get-EngineCardLease))) { continue }
            $live.Kill()
        } catch { continue }
        finally { if ($live) { $live.Dispose() } }
    }
    $freed += $mb
    Write-Output ("고아 정리: pid {0} · 커밋 {1:N0} MB · 죽은 부모 {2}" -f $o.ProcessId, $mb, $o.ParentProcessId)
}
Write-Output ("합계 {0:N0} MB {1}" -f $freed, $(if ($WhatIfOnly) { "(보기만 함)" } else { "회수" }))
