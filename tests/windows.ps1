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
    function Get-Process { [pscustomobject]@{ProcessName='keyshot';Path=$global:ksProgram} }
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
    Write-Host 'PASS isolated install, stop, scoped firewall, idempotence, undo and expected simulated failure'
} finally {
    Remove-Item -LiteralPath $dir -Recurse -Force
}
