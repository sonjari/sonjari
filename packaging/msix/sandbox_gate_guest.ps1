param([switch]$StandardChild, [string]$LocalRoot)
$ErrorActionPreference = 'Stop'
$Identity = 'RoboMetaFit.OntelicMsixTest'
$Account = 'Gate' + [char]0xD55C + [char]0xAE00
if ($StandardChild) {
    if ($env:USERNAME -cne $Account -or $LocalRoot -ne 'C:\Users\Public\SonjariGate') { exit 90 }
    $Inputs = $LocalRoot
    $Outputs = Join-Path $LocalRoot 'out'
} else {
    if ($env:USERNAME -ne 'WDAGUtilityAccount') { exit 90 }
    $Inputs = 'C:\SonjariGateIn'
    $Outputs = 'C:\SonjariGateOut'
}

$assignment = Get-Content -LiteralPath (Join-Path $Inputs 'scenario.json') -Raw | ConvertFrom-Json
$Scenario = $assignment.scenario
$clock = [Diagnostics.Stopwatch]::StartNew()
$facts = [ordered]@{}
$phase = 'bootstrap'
$token = $null
$dataDir = $null
$package = $null
$port = 8094
$verdict = 'unmeasurable'
$reason = 'probe_not_started'
$proxyJob = $null
$mockVersion = '0.99.921'

function Phase([string]$value) {
    $script:phase = $value
    [IO.File]::WriteAllText((Join-Path $Outputs 'phase.txt'), $value)
}
function Assert-Product($value, [string]$code) {
    if (-not $value) { throw "PRODUCT:$code" }
}
function Assert-Environment($value, [string]$code) {
    if (-not $value) { throw "ENV:$code" }
}
function Wait-Value([double]$seconds, [scriptblock]$read, [int]$interval = 250) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        $value = & $read
        if ($value) { return $value }
        Start-Sleep -Milliseconds $interval
    } while ($timer.Elapsed.TotalSeconds -lt $seconds)
    return $null
}
function Request-Local([string]$route, [string]$method = 'GET', $body = $null, [int]$deadline = 2500) {
    $request = [Net.HttpWebRequest]::Create("http://127.0.0.1:${script:port}$route")
    $request.Proxy = $null
    $request.AllowAutoRedirect = $false
    $request.Timeout = $deadline
    $request.ReadWriteTimeout = $deadline
    $request.Method = $method
    if ($script:token) { $request.Headers.Add('X-JARVIS-TOKEN', $script:token) }
    if ($null -ne $body) {
        $data = [Text.Encoding]::UTF8.GetBytes(($body | ConvertTo-Json -Depth 8 -Compress))
        $request.ContentType = 'application/json'
        $request.ContentLength = $data.Length
        $output = $request.GetRequestStream()
        try { $output.Write($data, 0, $data.Length) } finally { $output.Dispose() }
    }
    $reply = $request.GetResponse()
    try {
        $reader = New-Object IO.StreamReader($reply.GetResponseStream())
        try { return ($reader.ReadToEnd() | ConvertFrom-Json) } finally { $reader.Dispose() }
    } finally { $reply.Dispose() }
}
function Read-Api([string]$route, [string]$method = 'GET', $body = $null) {
    try { return Request-Local $route $method $body 15000 }
    catch {
        $status = if ($_.Exception.InnerException.Response) { [int]$_.Exception.InnerException.Response.StatusCode } else { 'unavailable' }
        throw "PRODUCT:api_$($route.Replace('/', '_'))_$status"
    }
}
function Install-Package([string]$name) {
    Phase "appx_$name"
    $local = Join-Path $env:TEMP "SonjariGate-$name.msix"
    try {
        Copy-Item -LiteralPath (Join-Path $Inputs "$name.msix") -Destination $local -Force
        Add-AppxPackage -Path $local -ErrorAction Stop
        $script:package = Get-AppxPackage -Name $Identity
    } catch {
        $facts.appx_error = $_.FullyQualifiedErrorId
        $facts.appx_hresult = ('0x{0:X8}' -f $_.Exception.HResult)
        throw 'PRODUCT:appx_install_failed'
    }
    Assert-Product ($package -and $package.InstallLocation) 'package_registration_missing'
    $facts.package_version = [string]$package.Version
}
function Runtime-Roots {
    $local = [Environment]::GetFolderPath('LocalApplicationData')
    $private = Join-Path $local "Packages\$($package.PackageFamilyName)\LocalCache\Local"
    foreach ($parent in @($private, $local)) {
        foreach ($name in @('AltureJarvis', 'Ontelic', 'Sonjari')) { Join-Path $parent $name }
    }
}
function Find-Token {
    foreach ($root in @(Runtime-Roots)) {
        $path = Join-Path $root 'data\control.token'
        if (Test-Path -LiteralPath $path -PathType Leaf) { return $path }
    }
}
function Find-AppWindow {
    $ids = @((Get-Process -Name Sonjari -ErrorAction SilentlyContinue).Id)
    [GateWin]::VisibleWindows() | Where-Object { ($_.Pid -in $ids) -and $_.Title.Trim() } | Select-Object -First 1
}
function Start-App {
    Phase 'app_activation'
    $script:token = $null
    try { $facts.activation_pid = [GateWin]::Launch("$($package.PackageFamilyName)!App") }
    catch {
        $facts.activation_hresult = ('0x{0:X8}' -f $_.Exception.HResult)
        throw 'PRODUCT:app_activation_failed'
    }
    Phase 'backend_and_window'
    $live = Wait-Value 105 {
        try {
            $reply = Request-Local '/health' 'GET' $null 900
            if ($reply.ok) { return $reply }
        } catch {}
        foreach ($root in @(Runtime-Roots)) {
            $log = Join-Path $root 'logs\backend_start.log'
            if ((Test-Path -LiteralPath $log) -and ((Get-Content -LiteralPath $log -Tail 5 -ErrorAction SilentlyContinue) -match '^sandbox_negative_fixture$')) {
                $facts.backend_start_marker = 'sandbox_negative_fixture'
                throw 'PRODUCT:backend_exited_negative_fixture'
            }
        }
    }
    $window = Find-AppWindow
    if ($window) {
        $facts.window = @{ pid = $window.Pid; title = $window.Title; class = $window.ClassName }
    }
    $facts.backend_ok = [bool]$live
    Assert-Product $live 'backend_health_timeout'
    if (-not $window) { $window = Wait-Value 18 { Find-AppWindow } }
    Assert-Product $window 'visible_window_missing'
    $facts.window = @{ pid = $window.Pid; title = $window.Title; class = $window.ClassName }
    $facts.backend_build = $live.build
    $t = Wait-Value 15 { Find-Token }
    Assert-Product $t 'control_token_path_missing'
    $script:dataDir = Split-Path -Parent $t
    $script:token = [IO.File]::ReadAllText($t).Trim()
    $setup = Read-Api '/v1/setup/state'
    $facts.setup_completed = [bool]$setup.completed
    return $window
}
function Check-StartPaths {
    Phase 'start_paths'
    $rec = Read-Api '/v1/setup/recommendation'
    $modelApi = Read-Api '/v1/settings/model-api'
    $engine = Read-Api '/v1/engine'
    $ollama = Read-Api '/v1/setup/ollama'
    $facts.recommendation = @{ mode = $rec.mode; tier_gb = $rec.tier_gb; model_key = $rec.model_key }
    $facts.free_providers = @($modelApi.free_models | ForEach-Object { $_.provider })
    $facts.ollama = @{ running = [bool]$ollama.running; can_install = [bool]$ollama.can_install; version = $ollama.version }
    $facts.engine_requirements = $engine.requirements | Select-Object physical_ram_gib, min_ram_gib, free_ram_gib, blockers
    $free = ('kilo' -in $facts.free_providers) -or ('openrouter' -in $facts.free_providers)
    Assert-Product ($free -or $ollama.running -or $ollama.can_install -or
        ($rec.mode -eq 'local' -and $rec.model_key)) 'no_onboarding_route'
    if ($Scenario -eq 'no_gpu') {
        Assert-Product ($rec.mode -eq 'no_gpu' -and -not $rec.model_key -and $free) 'no_gpu_cloud_route_missing'
    }
    if ($Scenario -eq 'low_ram') {
        $profile = Read-Api '/v1/setup/profile'
        $facts.ram_gb = $profile.ram_gb
        Assert-Environment ($profile.ram_gb -gt 0 -and $profile.ram_gb -le 4.25) 'four_gib_not_observed'
        Assert-Product ($free -and ('physical_ram' -in $engine.requirements.blockers)) 'low_ram_block_or_guidance_missing'
    }
    if ($Scenario -eq 'proxy') {
        Assert-Product ($ollama.running -and $ollama.version -eq $mockVersion) 'loopback_ollama_probe_failed'
    }
}
function Start-ProxyProbe {
    Phase 'proxy_config'
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
    Set-ItemProperty -LiteralPath $key -Name ProxyEnable -Value 1
    Set-ItemProperty -LiteralPath $key -Name ProxyServer -Value '192.0.2.1:9'
    & netsh.exe winhttp set proxy '192.0.2.1:9' | Out-Null
    Assert-Environment ($LASTEXITCODE -eq 0 -and (Get-ItemProperty -LiteralPath $key).ProxyEnable -eq 1) 'proxy_setup_failed'
    $facts.proxy = '192.0.2.1:9'
    $script:proxyJob = Start-Job -ArgumentList $mockVersion -ScriptBlock {
        param($version)
        $listener = New-Object Net.HttpListener
        $listener.Prefixes.Add('http://127.0.0.1:11434/')
        $listener.Start()
        while ($listener.IsListening) {
            $request = $listener.GetContext()
            $data = switch ($request.Request.Url.AbsolutePath) {
                '/api/version' { '{"version":"' + $version + '"}' }
                '/api/tags' { '{"models":[]}' }
                '/api/ps' { '{"models":[]}' }
                default { '{}' }
            }
            $bytes = [Text.Encoding]::UTF8.GetBytes($data)
            $request.Response.ContentType = 'application/json'
            $request.Response.ContentLength64 = $bytes.Length
            $request.Response.OutputStream.Write($bytes, 0, $bytes.Length)
            $request.Response.Close()
        }
    }
    $script:port = 11434
    $mock = Wait-Value 15 { try { Request-Local '/api/version' } catch {} }
    $script:port = 8094
    Assert-Environment ($mock.version -eq $mockVersion) 'ollama_loopback_fixture_unavailable'
}
function Find-Uia([string]$name, [string]$scope, [switch]$TrayTooltip) {
    foreach ($window in @([GateWin]::VisibleWindows() | Where-Object { $_.ClassName -match $scope })) {
        try {
            $root = [Windows.Automation.AutomationElement]::FromHandle($window.Handle)
            $condition = New-Object Windows.Automation.PropertyCondition(
                [Windows.Automation.AutomationElement]::NameProperty, $name)
            $element = $root.FindFirst([Windows.Automation.TreeScope]::Descendants, $condition)
            if ($element) { return $element }
            if ($root.Current.Name -eq $name) { return $root }
            if ($TrayTooltip) {
                $buttons = New-Object Windows.Automation.PropertyCondition(
                    [Windows.Automation.AutomationElement]::ControlTypeProperty, [Windows.Automation.ControlType]::Button)
                $separator = [string][char]0x00B7
                foreach ($button in $root.FindAll([Windows.Automation.TreeScope]::Descendants, $buttons)) {
                    if ($button.Current.Name.StartsWith("$name $separator ")) { return $button }
                }
            }
        } catch {}
    }
}
function Click-Uia($element, [bool]$right = $false) {
    if (-not $element) { return $false }
    try {
        $point = $element.GetClickablePoint()
        return [GateWin]::Click([int]$point.X, [int]$point.Y, $right)
    } catch { return $false }
}
function Find-Tray {
    $scope = 'Shell_TrayWnd|NotifyIconOverflowWindow|TopLevelWindowForOverflowXamlIsland'
    $tray = Wait-Value 3 { Find-Uia 'Sonjari' $scope -TrayTooltip }
    if ($tray) { return $tray }
    foreach ($name in @('Show hidden icons', 'Notification Chevron',
            (-join ([char[]]@(0xC228,0xACA8,0xC9C4,0x20,0xC544,0xC774,0xCF58,0x20,0xD45C,0xC2DC))))) {
        if (Click-Uia (Find-Uia $name 'Shell_TrayWnd')) { break }
    }
    return Wait-Value 4 { Find-Uia 'Sonjari' $scope -TrayTooltip }
}
function Owned-ProcessHandles([int]$pidOfApp) {
    $list = @(Get-CimInstance Win32_Process)
    $ids = @($pidOfApp)
    do {
        $more = @($list | Where-Object { $_.ParentProcessId -in $ids -and $_.ProcessId -notin $ids })
        $ids += @($more.ProcessId)
    } while ($more.Count)
    Get-Process -Id $ids -ErrorAction SilentlyContinue
}
function Check-Shutdown($firstWindow) {
    Phase 'workspace_second_launch'
    $null = Read-Api '/v1/setup/state' 'POST' @{ completed = $true; steps = @() }
    $null = [GateWin]::Hide($firstWindow.Handle)
    Assert-Environment (Wait-Value 3 { -not (Find-AppWindow) }) 'could_not_hide_initial_window'
    $facts.second_activation_pid = [GateWin]::Launch("$($package.PackageFamilyName)!App")
    $visible = Wait-Value 15 { Find-AppWindow }
    Assert-Product ($visible -and $visible.Pid -eq $firstWindow.Pid) 'second_launch_did_not_reopen_same_process'
    $facts.second_workspace_pid = $visible.Pid

    Phase 'window_close'
    $timer = [Diagnostics.Stopwatch]::StartNew()
    Assert-Environment ([GateWin]::Close($visible.Handle)) 'could_not_send_window_close'
    $closed = Wait-Value 3 { -not (Find-AppWindow) } 50
    $facts.window_close_s = [Math]::Round($timer.Elapsed.TotalSeconds, 3)
    Assert-Product ($closed -and $facts.window_close_s -le 3) 'window_close_too_slow'

    Phase 'tray_reopen'
    Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, WindowsBase
    Assert-Environment (Click-Uia (Find-Tray)) 'tray_icon_not_automatable'
    $visible = Wait-Value 12 { Find-AppWindow }
    Assert-Product ($visible -and $visible.Pid -eq $firstWindow.Pid) 'tray_did_not_reopen_same_process'
    $facts.tray_workspace_pid = $visible.Pid

    Phase 'tray_quit'
    $owned = @(Owned-ProcessHandles $firstWindow.Pid)
    $facts.quit_process_count = $owned.Count
    Assert-Environment (Click-Uia (Find-Tray) $true) 'tray_context_menu_not_automatable'
    $quit = Wait-Value 8 {
        $item = Find-Uia (-join ([char[]]@(0xC885,0xB8CC))) '^#32768$|Tao'
        if (-not $item) { $item = Find-Uia 'Quit' '^#32768$|Tao' }
        $item
    }
    Assert-Environment $quit 'tray_quit_menu_not_automatable'
    $timer.Restart()
    Assert-Environment (Click-Uia $quit) 'could_not_click_tray_quit'
    do {
        $left = @($owned | Where-Object { -not $_.HasExited })
        if (-not $left.Count) { break }
        Start-Sleep -Milliseconds 40
    } while ($timer.Elapsed.TotalSeconds -lt 5)
    $facts.quit_s = [Math]::Round($timer.Elapsed.TotalSeconds, 3)
    $facts.quit_remaining = @($left | ForEach-Object { $_.ProcessName })
    Assert-Product (-not $left.Count -and $facts.quit_s -le 5) 'quit_exceeded_five_seconds'
}
function Stop-OwnedForInstall {
    $install = $package.InstallLocation
    foreach ($p in @(Get-Process Sonjari, python -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith("$install\", [StringComparison]::OrdinalIgnoreCase) })) {
        Stop-Process -Id $p.Id -Force
    }
    Assert-Environment (Wait-Value 12 {
        try { $null = Request-Local '/health' 'GET' $null 350; $false } catch { $true }
    }) 'previous_process_did_not_stop'
}
function Check-Update {
    Install-Package 'old'
    $oldVersion = [string]$package.Version
    $null = Start-App
    $marker = 'Gate-' + ([string]$assignment.nonce).Substring(0, 10)
    $null = Read-Api '/v1/settings' 'PATCH' @{ values = @{ user_label = $marker } }
    $learned = Read-Api '/v1/memory/facts' 'POST' @{ kind = 'preference'; subject = 'sandbox'; fact = $marker }
    $before = Read-Api '/v1/memory/facts'
    Assert-Product ($learned.ok -and @($before.items | Where-Object { $_.fact -eq $marker }).Count) 'old_fixture_write_failed'
    Stop-OwnedForInstall
    Install-Package 'current'
    $null = Start-App
    $settings = Read-Api '/v1/settings'
    $after = Read-Api '/v1/memory/facts'
    $facts.old_version = $oldVersion
    $facts.settings_preserved = @($settings.settings | Where-Object { $_.key -eq 'user_label' -and $_.value -eq $marker }).Count -eq 1
    $facts.memory_preserved = (@($after.items | Where-Object { $_.fact -eq $marker }).Count -gt 0)
    Assert-Product ($facts.settings_preserved -and $facts.memory_preserved -and
        ([version]$package.Version -gt [version]$oldVersion)) 'update_lost_settings_or_memory'
}
function Check-KoreanFallback {
    Phase 'korean_path_fallback'
    if (-not $package) { Install-Package 'current' }
    $unicode = Join-Path $env:TEMP ($Account + '-data')
    New-Item -ItemType Directory -Path $unicode -Force | Out-Null
    $python = Join-Path $package.InstallLocation 'backend\python\python.exe'
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $python
    $info.Arguments = '-m alture_jarvis'
    $info.WorkingDirectory = Split-Path -Parent (Split-Path -Parent $python)
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.EnvironmentVariables['JARVIS_DATA_DIR'] = $unicode
    $info.EnvironmentVariables['JARVIS_PORT'] = '8095'
    $info.EnvironmentVariables['JARVIS_VOICE_ENABLED'] = '0'
    $info.EnvironmentVariables['JARVIS_TTS_ENABLED'] = '0'
    $child = [Diagnostics.Process]::Start($info)
    $script:port = 8095
    try {
        $reply = Wait-Value 40 {
            try { $r = Request-Local '/health'; if ($r.ok) { $r } } catch {}
        }
        $facts.hangul_data_path_backend_ok = [bool]($reply.ok -and (Test-Path -LiteralPath (Join-Path $unicode 'control.token')))
    } finally {
        if (-not $child.HasExited) { $child.Kill() }
        $script:port = 8094
    }
}
function Check-Korean {
    Phase 'standard_account'
    $root = 'C:\Users\Public\SonjariGate'
    New-Item -ItemType Directory -Path "$root\out" -Force | Out-Null
    foreach ($name in @('sandbox_gate_guest.ps1', 'sandbox_gate_win32.cs', 'scenario.json', 'current.msix')) {
        Copy-Item -LiteralPath (Join-Path $Inputs $name) -Destination (Join-Path $root $name)
    }
    $randomPassword = [Guid]::NewGuid().ToString('N') + 'Aa!4'
    $password = ConvertTo-SecureString $randomPassword -AsPlainText -Force
    try {
        $null = New-LocalUser -Name $Account -Password $password
        $null = & icacls.exe "$root\out" /grant '*S-1-5-32-545:(OI)(CI)M'
        $credential = New-Object Management.Automation.PSCredential(".\$Account", $password)
        $child = Start-Process powershell.exe -Credential $credential -LoadUserProfile -PassThru -ArgumentList @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "$root\sandbox_gate_guest.ps1", '-StandardChild', '-LocalRoot', $root)
        $childFile = "$root\out\result.json"
        $observed = Wait-Value 155 { if (Test-Path -LiteralPath $childFile) { Get-Content -LiteralPath $childFile -Raw | ConvertFrom-Json } }
    } catch { $facts.standard_error = $_.FullyQualifiedErrorId }
    if ($observed) {
        $facts.standard = $observed.evidence
        $facts.standard_reason = $observed.reason
        if ($observed.status -eq 'pass') { return }
    }
    try { Check-KoreanFallback } catch { $facts.hangul_fallback_error = $_.FullyQualifiedErrorId }
    if ($observed -and $observed.status -eq 'fail') { throw "PRODUCT:standard_user_$($observed.reason)" }
    throw 'ENV:standard_user_install_or_interactive_window_unmeasured'
}
function Save-Screen {
    try {
        if (-not (Find-AppWindow)) { return }
        Add-Type -AssemblyName System.Windows.Forms, System.Drawing
        $rect = [Windows.Forms.Screen]::PrimaryScreen.Bounds
        $bitmap = New-Object Drawing.Bitmap($rect.Width, $rect.Height)
        try {
            $draw = [Drawing.Graphics]::FromImage($bitmap)
            try { $draw.CopyFromScreen($rect.Location, [Drawing.Point]::Empty, $rect.Size) } finally { $draw.Dispose() }
            $bitmap.Save((Join-Path $Outputs 'screen.png'), [Drawing.Imaging.ImageFormat]::Png)
        } finally { $bitmap.Dispose() }
    } catch {}
}

try {
    Phase 'guest_ready'
    Add-Type -Path (Join-Path $Inputs 'sandbox_gate_win32.cs')
    if ($StandardChild) {
        $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
        $facts.standard_nonadmin = -not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        $facts.hangul_profile = [bool]($env:USERPROFILE -match '[\uAC00-\uD7A3]')
        Assert-Environment ($facts.standard_nonadmin -and $facts.hangul_profile) 'standard_hangul_profile_not_observed'
        Install-Package 'current'
        $null = Start-App
        $facts.hangul_data_path = [bool]($dataDir -match '[\uAC00-\uD7A3]')
        Assert-Product $facts.hangul_data_path 'data_was_not_created_in_hangul_profile'
    } else {
        Phase 'certificate_trust'
        $null = Import-Certificate -FilePath (Join-Path $Inputs 'current.cer') -CertStoreLocation 'Cert:\LocalMachine\TrustedPeople'
        if ($Scenario -eq 'update') {
            $null = Import-Certificate -FilePath (Join-Path $Inputs 'old.cer') -CertStoreLocation 'Cert:\LocalMachine\TrustedPeople'
            Check-Update
        } elseif ($Scenario -eq 'korean_user') { Check-Korean }
        else {
            if ($Scenario -eq 'proxy') { Start-ProxyProbe }
            Install-Package 'current'
            $window = Start-App
            switch ($Scenario) {
                'shutdown' { Save-Screen; Check-Shutdown $window }
                'reinstall' {
                    Stop-OwnedForInstall
                    Phase 'uninstall'
                    Remove-AppxPackage -Package $package.PackageFullName
                    Assert-Product (-not (Get-AppxPackage -Name $Identity)) 'uninstall_registration_remains'
                    $facts.uninstalled = $true
                    Install-Package 'current'
                    $null = Start-App
                    $facts.reinstalled = $true
                }
                default { Check-StartPaths }
            }
        }
    }
    $facts.verified = $true
    $verdict = 'pass'
    $reason = switch ($Scenario) {
        'clean' { 'visible_window_health_setup_and_route' }
        'no_gpu' { 'no_gpu_recommendation_no_local_model_free_provider' }
        'low_ram' { 'guest_four_gib_physical_ram_blocker_free_provider' }
        'korean_user' { 'standard_hangul_profile_installed_window_api_and_data' }
        'proxy' { 'proxy_set_visible_window_health_and_loopback_ollama_version' }
        'shutdown' { 'second_launch_tray_window_close_and_bounded_exit' }
        'update' { 'higher_package_version_settings_and_memory_observed' }
        'reinstall' { 'registration_removed_then_reinstalled_window_and_health' }
    }
} catch {
    $message = $_.Exception.Message
    if ($message.StartsWith('PRODUCT:')) { $verdict = 'fail'; $reason = $message.Substring(8) }
    elseif ($message.StartsWith('ENV:')) { $reason = $message.Substring(4) }
    else { $reason = 'probe_error_' + $phase; $facts.error_id = $_.FullyQualifiedErrorId; $facts.error_line = $_.InvocationInfo.ScriptLineNumber }
} finally {
    if ($proxyJob) { Remove-Job -Job $proxyJob -Force -ErrorAction SilentlyContinue }
    if (-not (Test-Path -LiteralPath (Join-Path $Outputs 'screen.png'))) { Save-Screen }
    $row = @{ scenario = $Scenario; nonce = $assignment.nonce; status = $verdict; reason = $reason;
              elapsed_s = [Math]::Round($clock.Elapsed.TotalSeconds, 2); phase = $phase; evidence = $facts }
    $tempResult = Join-Path $Outputs 'result.partial'
    [IO.File]::WriteAllText($tempResult, ($row | ConvertTo-Json -Depth 12), (New-Object Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $tempResult -Destination (Join-Path $Outputs 'result.json') -Force
}
