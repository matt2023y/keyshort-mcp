# Run with an isolated HOME. All firewall functions below are in-memory doubles.
$ErrorActionPreference='Stop'
$dir=Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
[void][IO.Directory]::CreateDirectory($dir)
try {
    Copy-Item "$PSScriptRoot/../scripts/windows/*" $dir
    Copy-Item "$PSScriptRoot/../bridge/keyshot_bridge.py" $dir
    $pair=@{bridgeHost='10.1.2.3';allowedClient='10.1.2.4';bridgePort=47831;token=('a'*64);idleSeconds=0}
    $pair | ConvertTo-Json | Set-Content (Join-Path $dir 'pair.json')
    $script=Join-Path $dir 'keyshot.ps1'
    # Scope the Windows profile to the fixture, including on Windows CI.
    $text=[IO.File]::ReadAllText($script).Replace('$HOME','$PSScriptRoot')
    [IO.File]::WriteAllText($script,$text)
    & $script install
    $file=Join-Path $dir '.config/keyshot-mcp/lan.json'
    $first=Get-Content $file -Raw
    & $script install
    if ($first -cne (Get-Content $file -Raw)) {throw 'Changed config'}
    & $script stop
    if (!(Test-Path (Join-Path $dir '.config/keyshot-mcp/lan.stop'))) {throw 'No stop file'}
    Remove-Item (Join-Path $dir '.config/keyshot-mcp/lan.stop')
    $menuChoices = [System.Collections.Generic.Queue[string]]::new()
    foreach ($choice in 'invalid','1','5','0') {$menuChoices.Enqueue($choice)}
    function Read-Host { return $menuChoices.Dequeue() }
    & $script
    if ($menuChoices.Count -ne 0 -or !(Test-Path (Join-Path $dir '.config/keyshot-mcp/lan.stop'))) {throw 'Menu did not execute install and stop'}
    Remove-Item Function:Read-Host
    $global:ksRules=@{}
    $global:ksProgram='D:\Program Files\KeyShot\keyshot.exe'
    $global:ksRules['native']=[pscustomobject]@{Name='native';DisplayName='KeyShot';Action='Block';Profile='Public';Protocol='TCP';LocalPort='Any';LocalAddress='Any';RemoteAddress='Any';RemotePort='Any';Program=$global:ksProgram;Direction='Inbound';PolicyStoreSourceType='Local'}
    function Get-NetIPAddress { [pscustomobject]@{InterfaceIndex=1} }
    function Get-NetConnectionProfile { [pscustomobject]@{NetworkCategory='Public'} }
    function Get-NetTCPConnection { [pscustomobject]@{OwningProcess=10} }
    function Get-Process {
        [CmdletBinding()]param($Id)
        if ($Id -eq 123456) {return [pscustomobject]@{ProcessName='unrelated'; StartTime=(Get-Date)}}
        [pscustomobject]@{ProcessName='keyshot';Path=$global:ksProgram;StartTime=(Get-Date).AddHours(-1)}
    }
    function Get-WinEvent {
        [CmdletBinding()]param($FilterHashtable,$MaxEvents)
        if ($FilterHashtable.LogName -eq 'Application') {
            [pscustomobject]@{Id=1000;ProviderName='Application Error';TimeCreated=Get-Date;RecordId=101;Message='Faulting application: keyshot.exe, module nvoglv64.dll'}
            [pscustomobject]@{Id=1000;ProviderName='Application Error';TimeCreated=Get-Date;RecordId=102;Message='Faulting application: another.exe'}
        } else {
            [pscustomobject]@{Id=4101;ProviderName='Display';TimeCreated=Get-Date;RecordId=103;Message='Display driver stopped responding'}
        }
    }
    $originalLocalAppData = $env:LOCALAPPDATA
    $originalAllUsers = $env:ALLUSERSPROFILE
    $originalProgramData = $env:ProgramData
    try {
        $env:LOCALAPPDATA=$dir; $env:ALLUSERSPROFILE=$dir; $env:ProgramData=$dir
        $logDir=Join-Path $dir 'Luxion/KeyShot'
        [void][IO.Directory]::CreateDirectory($logDir)
        [IO.File]::WriteAllText((Join-Path $logDir 'KeyShot.log'),("CUDA_ERROR_OUT_OF_MEMORY " + ('a'*64)))
        $now=[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        $jobRecord=@{pid=123456;sessionStartedAt=($now-60);job=@{id='test';operation='render_image';status='running';context=@{renderEngine=@{mode='gpu'}}}}
        $jobRecord | ConvertTo-Json -Depth 8 | Set-Content (Join-Path $dir '.config/keyshot-mcp/lan.job.json')
        & $script crash | Out-Null
        & $script crash | Out-Null
        $report=Get-Content (Join-Path $dir '.config/keyshot-mcp/last-crash-report.json') -Raw | ConvertFrom-Json
        if ($report.sessions[0].assessment -ne 'unconfirmedJobAfterProcessExit') {throw 'Interrupted job evidence missing'}
        if ($report.applicationEvents.events.Count -ne 1 -or $report.applicationEvents.events[0].id -ne 1000) {throw 'KeyShot crash event filter failed'}
        if ($report.displayDriverEvents.events[0].id -ne 4101) {throw 'Display driver event missing'}
        foreach ($category in 'gpuMemory','gpuDriverReset','gpuDriverModule') {if ($category -notin $report.nativeFindings.category) {throw "Missing GPU finding: $category"}}
        if ($report.nativeLogTails.tailLines -notmatch 'CUDA_ERROR_OUT_OF_MEMORY.*\[redacted\]') {throw 'Native log evidence or redaction missing'}
        if ((Get-Content (Join-Path $dir '.config/keyshot-mcp/last-crash-report.json') -Raw).Contains(('a'*64))) {throw 'Diagnostic report leaked secret'}
    } finally {
        $env:LOCALAPPDATA=$originalLocalAppData; $env:ALLUSERSPROFILE=$originalAllUsers; $env:ProgramData=$originalProgramData
    }
    function Get-NetFirewallProfile { [pscustomobject]@{Enabled='True';DefaultInboundAction='Block'} }
    function Get-NetFirewallRule {
        [CmdletBinding()]param([Parameter(ParameterSetName='id')]$Name,[Parameter(ParameterSetName='filter')]$Action,
            [Parameter(ParameterSetName='filter')]$Direction,[Parameter(ParameterSetName='filter')]$Enabled,$PolicyStore)
        if ($Name) {return $global:ksRules[$Name]}
        return $global:ksRules['native']
    }
    function Get-NetFirewallPortFilter { process {$_} }
    function Get-NetFirewallAddressFilter { process {$_} }
    function Get-NetFirewallApplicationFilter { process {$_} }
    function New-NetFirewallRule {
        param($Name,$DisplayName,$Program,$Profile,$Protocol,$LocalPort,$LocalAddress,$RemoteAddress,$Direction,$Action)
        $global:ksRules[$Name]=[pscustomobject]@{Name=$Name;Program=$Program;Profile=$Profile;Protocol=$Protocol;LocalPort=$LocalPort;LocalAddress=$LocalAddress;RemoteAddress=$RemoteAddress;Direction=$Direction;Action=$Action;Enabled='True'}
    }
    function Set-NetFirewallRule {
        param($Name,$Protocol,$LocalPort)
        $global:ksRules[$Name].LocalPort=$LocalPort
        if ($global:ksFail -and $LocalPort.Count -gt 1) { throw 'simulated write failure' }
    }
    function Remove-NetFirewallRule {param($Name) $global:ksRules.Remove($Name)}
    foreach ($action in 'diagnose','allow','allow','repair','repair','undo') {
        & $script $action
        if ($LASTEXITCODE) {throw "Failed $action"}
        if ($action -eq 'repair' -and ($global:ksRules.native.LocalPort -join ',') -ne '1-47830,47832-65535') {throw 'Bad port exclusion'}
    }
    if ($global:ksRules.Count -ne 1 -or $global:ksRules.native.LocalPort -ne 'Any') {throw 'Undo failed'}
    & $script allow
    $global:ksFail=$true
    & $script repair
    if ($LASTEXITCODE -ne 1 -or $global:ksRules.native.LocalPort -ne 'Any') {throw 'Expected non-zero status and rollback'}
    Write-Host 'PASS isolated install, stop, crash report, scoped firewall, idempotence, undo and expected simulated failure'
} finally {
    Remove-Item -LiteralPath $dir -Recurse -Force
}
