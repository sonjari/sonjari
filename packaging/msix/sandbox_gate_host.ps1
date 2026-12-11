param(
    [ValidateSet('clients','error','close')][string]$Action,
    [int]$ClientId
)
$ErrorActionPreference = 'Stop'
$clients = @(Get-Process -Name WindowsSandboxRemoteSession,WindowsSandboxClient -ErrorAction SilentlyContinue |
    Where-Object SessionId -eq (Get-Process -Id $PID).SessionId)
if ($Action -eq 'clients') {
    ConvertTo-Json -InputObject @($clients | ForEach-Object { $_.Id }) -Compress
    return
}
$client = $clients | Where-Object Id -eq $ClientId | Select-Object -First 1
if (-not $client -or -not $client.MainWindowHandle) { return }
if ($Action -eq 'close') {
    $null = $client.CloseMainWindow()
    return
}
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$root = [Windows.Automation.AutomationElement]::FromHandle($client.MainWindowHandle)
$condition = New-Object Windows.Automation.PropertyCondition(
    [Windows.Automation.AutomationElement]::ControlTypeProperty, [Windows.Automation.ControlType]::Text)
foreach ($control in $root.FindAll([Windows.Automation.TreeScope]::Descendants, $condition)) {
    if ($control.Current.Name -match '(0x[0-9A-Fa-f]{8})') {
        $Matches[1]
        break
    }
}
