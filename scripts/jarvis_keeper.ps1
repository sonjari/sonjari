[CmdletBinding()]
param([string]$LogDir = 'C:\RoboMetaFit\logs', [switch]$FunctionsOnly)

function New-KeeperState {
    return [pscustomobject]@{ FirstDown = 0L; LastWorking = 0L; Attempts = @() }
}

function Get-KeeperDecision {
    param($State, [long]$Now, [string]$Health, [bool]$Heavy)
    if ($Health -eq 'working') { $State.LastWorking = $Now }
    if ($Health -ne 'down' -or $Heavy) {
        $State.FirstDown = 0
        if ($Health -eq 'working') { return 'working' }
        if ($Heavy) { return 'heavy' }
        return 'alive'
    }
    if ($State.LastWorking -and ($Now - $State.LastWorking) -lt 600) {
        $State.FirstDown = 0
        return 'recent_work'
    }
    $State.Attempts = @($State.Attempts | Where-Object { $_ -and ($Now - $_) -lt 3600 })
    if ($State.Attempts.Count -ge 3) { return 'limit' }
    if ($State.Attempts.Count -and ($Now - $State.Attempts[-1]) -lt 600) { return 'cooldown' }
    $age = $Now - $State.FirstDown
    if (!$State.FirstDown -or $age -gt 150 -or $age -lt 0) {
        $State.FirstDown = $Now
        return 'observe'
    }
    if ($age -lt 60) { return 'observe' }
    return 'restart'
}

function Test-KeeperBackend {
    param($Process, [string]$Entry)
    if ($Process.Name -notmatch '^pythonw?\.exe$' -or !$Process.CommandLine -or
        $Process.CommandLine -match 'supertonic') { return $false }
    $escaped = [regex]::Escape($Entry)
    # 가상환경 리디렉터 때문에 실행 파일은 달라질 수 있다. 기동 파일은 첫 인수여야 한다.
    return $Process.CommandLine -match ('^\s*(?:"[^"]+"|\S+)\s+(?:"' + $escaped + '"|' + $escaped + ')\s*$')
}

function Test-KeeperHeavy {
    $folder = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.sonjari\heavy'
    if (!(Test-Path -LiteralPath $folder)) { return $false }
    $cutoff = [DateTime]::UtcNow.AddSeconds(-120)
    return [bool](Get-ChildItem -LiteralPath $folder -File -ErrorAction Stop |
        Where-Object { $_.LastWriteTimeUtc -ge $cutoff } | Select-Object -First 1)
}

function Get-KeeperHealth {
    try {
        $reply = Invoke-WebRequest -Uri 'http://127.0.0.1:8091/health' -UseBasicParsing -TimeoutSec 8 -MaximumRedirection 0
    } catch {
        # HTTP 오류도 8091의 응답이다. 연결 실패와 구분한다.
        if ($_.Exception.Response) { return 'alive' }
        return 'down'
    }
    try {
        if (($reply.Content | ConvertFrom-Json).state -eq 'working') { return 'working' }
    } catch { }
    return 'alive'
}

function Get-KeeperListeners {
    Get-NetTCPConnection -State Listen -ErrorAction Stop |
        Where-Object { $_.LocalPort -eq 8091 } | Select-Object -ExpandProperty OwningProcess -Unique
}

function Save-KeeperState {
    param($State, [string]$Path)
    $tmp = "$Path.tmp"
    [IO.File]::WriteAllText($tmp, ($State | ConvertTo-Json -Compress))
    if ([IO.File]::Exists($Path)) { [IO.File]::Replace($tmp, $Path, [NullString]::Value) }
    else { [IO.File]::Move($tmp, $Path) }
}

function Write-KeeperLog {
    param([string]$Message)
    $log = Join-Path $LogDir 'jarvis_keeper.log'
    if ((Test-Path -LiteralPath $log) -and (Get-Item -LiteralPath $log).Length -ge 1MB) {
        Move-Item -LiteralPath $log -Destination "$log.1" -Force
    }
    Add-Content -LiteralPath $log -Encoding UTF8 -Value ("{0:o} {1}" -f [DateTime]::UtcNow, $Message)
}

function Invoke-KeeperCycle {
    $statePath = Join-Path $LogDir 'jarvis_keeper_state.json'
    $state = New-KeeperState
    if (Test-Path -LiteralPath $statePath) {
        $state = Get-Content -Raw -LiteralPath $statePath | ConvertFrom-Json
        if (!$state -or !($state.PSObject.Properties['Attempts']) -or
            !($state.PSObject.Properties['FirstDown']) -or !($state.PSObject.Properties['LastWorking'])) {
            throw '재기동 상한 기록을 읽을 수 없습니다'
        }
    }

    $now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
    $decision = Get-KeeperDecision $state $now (Get-KeeperHealth) (Test-KeeperHeavy)
    Save-KeeperState $state $statePath
    if ($decision -ne 'restart') {
        if ($decision -ne 'alive') { Write-KeeperLog "건너뜀 $decision" }
        return
    }

    $task = 'RoboMetaFit-Alture-Jarvis'
    $entry = Join-Path (Split-Path -Parent $PSScriptRoot) 'scripts\task_entry.py'
    if ((Get-ScheduledTask -TaskName $task -TaskPath '\' -ErrorAction Stop).State -eq 'Disabled') {
        Write-KeeperLog '건너뜀 본체 예약 작업이 꺼짐'
        return
    }
    $targets = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
        Where-Object { Test-KeeperBackend $_ $entry })
    $targetIds = @($targets | Select-Object -ExpandProperty ProcessId)
    $foreign = @(Get-KeeperListeners | Where-Object { $_ -notin $targetIds })
    if ($foreign.Count) { Write-KeeperLog '건너뜀 8091을 다른 프로세스가 사용 중'; return }
    if (@($targets | Where-Object {
        !$_.CreationDate -or ([DateTime]::UtcNow - $_.CreationDate.ToUniversalTime()).TotalSeconds -lt 120
    }).Count) { Write-KeeperLog '건너뜀 본체가 막 시작됨'; return }

    # 종료 직전에 한 번 더 확인한다. 이 관측은 연속 실패 횟수에 넣지 않는다.
    $health = Get-KeeperHealth
    $heavy = Test-KeeperHeavy
    if ($health -ne 'down' -or $heavy) {
        $decision = Get-KeeperDecision $state ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) $health $heavy
        Save-KeeperState $state $statePath
        Write-KeeperLog "종료 직전 건너뜀 $decision"
        return
    }

    $state.Attempts = @($state.Attempts) + @([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
    $state.FirstDown = 0
    Save-KeeperState $state $statePath
    Write-KeeperLog "본체에 재기동 시도. 종료 후보 PID $($targetIds -join ',')"
    foreach ($target in $targets) {
        if (Test-KeeperHeavy) { Write-KeeperLog '종료 직전 굽기 시작'; return }
        $current = Get-CimInstance Win32_Process -Filter "ProcessId=$($target.ProcessId)"
        if ($current -and $current.CreationDate -eq $target.CreationDate -and (Test-KeeperBackend $current $entry)) {
            # 프로세스 핸들을 확보하고 생성 시각을 확인한 뒤 그 핸들로 종료한다.
            $process = Get-Process -Id $target.ProcessId -ErrorAction SilentlyContinue
            if ($process) {
                $null = $process.Handle
                if ([math]::Abs(($process.StartTime.ToUniversalTime() -
                      $target.CreationDate.ToUniversalTime()).TotalSeconds) -lt 1) { $process.Kill() }
            }
        }
    }

    $deadline = (Get-Date).AddSeconds(15)
    do {
        if (Test-KeeperHeavy) { Write-KeeperLog '기동 직전 굽기 시작'; return }
        $listening = @(Get-KeeperListeners)
        $taskState = (Get-ScheduledTask -TaskName $task -TaskPath '\' -ErrorAction Stop).State
        if (!$listening.Count -and $taskState -eq 'Ready') {
            & schtasks.exe /Run /TN $task | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "본체 작업 실행 실패 ($LASTEXITCODE)" }
            Write-KeeperLog '본체 예약 작업에 기동 요청을 보냄'
            return
        }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    Write-KeeperLog '건너뜀 8091 또는 본체 예약 작업이 비워지지 않음'
}

if ($FunctionsOnly) { return }
$ErrorActionPreference = 'Stop'
[IO.Directory]::CreateDirectory($LogDir) | Out-Null
$mutex = [Threading.Mutex]::new($false, 'Local\Sonjari-Jarvis-Keeper')
$held = $false
try {
    try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
    if ($held) { Invoke-KeeperCycle }
} catch {
    Write-KeeperLog "지킴이 오류 $($_.Exception.Message)"
    exit 1
} finally {
    if ($held) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}

