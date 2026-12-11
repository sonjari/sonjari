[CmdletBinding(SupportsShouldProcess)]
param()

$ErrorActionPreference = 'Stop'
$keeper = Join-Path $PSScriptRoot 'jarvis_keeper.ps1'
if (!(Test-Path -LiteralPath $keeper -PathType Leaf)) { throw '지킴이 스크립트가 없습니다' }
$user = [Security.Principal.WindowsIdentity]::GetCurrent()
$backend = Get-ScheduledTask -TaskName 'RoboMetaFit-Alture-Jarvis' -TaskPath '\' -ErrorAction Stop
$backendUser = $backend.Principal.UserId
try {
    $account = [Security.Principal.NTAccount]::new($backendUser)
    $sameUser = $account.Translate([Security.Principal.SecurityIdentifier]) -eq $user.User
} catch {
    $sameUser = $backendUser -eq $user.User.Value
}
if (!$sameUser) { throw '본체 예약 작업과 같은 Windows 계정에서 등록해야 합니다' }

$task = 'RoboMetaFit-Alture-Jarvis-Keeper'
if ($PSCmdlet.ShouldProcess($task, '본체 지킴이 예약 작업 등록')) {
    $arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $keeper + '"'
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments -WorkingDirectory $PSScriptRoot
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
    $principal = New-ScheduledTaskPrincipal -UserId $user.Name -LogonType Interactive -RunLevel Limited
    $options = @{
        MultipleInstances = 'IgnoreNew'
        StartWhenAvailable = $true
        ExecutionTimeLimit = New-TimeSpan -Minutes 2
        AllowStartIfOnBatteries = $true
        DontStopIfGoingOnBatteries = $true
    }
    $settings = New-ScheduledTaskSettingsSet @options
    $registration = @{ TaskName = $task; Action = $action; Trigger = $trigger; Principal = $principal; Settings = $settings }
    Register-ScheduledTask @registration -Force | Out-Null
}

