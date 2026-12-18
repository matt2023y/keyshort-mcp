param([ValidateSet('menu','install','diagnose','allow','repair','undo','stop')][string]$Mode='menu')
$ErrorActionPreference = 'Stop'
$base = Join-Path $HOME '.config/keyshot-mcp'
$configFile = Join-Path $base 'lan.json'
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Read-Pair($Path) {
    $cfg = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($ip in @($cfg.bridgeHost,$cfg.allowedClient)) {
        if ($ip -notmatch '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)' -or ([ipaddress]$ip).ToString() -ne $ip) {
            throw 'Expected private IPv4 addresses.'
        }
    }
    if ($cfg.bridgeHost -eq $cfg.allowedClient -or [int]$cfg.bridgePort -notin (1..65535) -or $cfg.token.Length -lt 32) {
        throw 'Invalid pairing data.'
    }
    return $cfg
}

function Install-Pair {
    $pair = Read-Pair (Join-Path $PSScriptRoot 'pair.json')
    [void][IO.Directory]::CreateDirectory($base)
    if (Test-Path -LiteralPath $configFile) {
        $cfg = Read-Pair $configFile
        foreach ($name in 'token','bridgeHost','bridgePort','allowedClient') {
            if ($cfg.$name -cne $pair.$name) {throw "Existing lan.json differs ($name). Back it up and rename it before re-pairing."}
        }
        Write-Host 'Preserved lan.json including idleSeconds and allowedRoots.'
    } else {
        $dir = Join-Path $HOME 'KeyShot-MCP'
        [void][IO.Directory]::CreateDirectory($dir)
        $pair | Add-Member -NotePropertyName allowedRoots -NotePropertyValue @($dir)
        $temp = Join-Path $base ([guid]::NewGuid().ToString())
        try {
            [IO.File]::WriteAllText($temp, ($pair | ConvertTo-Json), $utf8)
            [IO.File]::Move($temp,$configFile)
        } finally {
            [IO.File]::Delete($temp)
        }
    }
    foreach ($file in 'keyshot_bridge.py') {
        $dest = Join-Path $base $file
        $src = Join-Path $PSScriptRoot $file
        if (Test-Path -LiteralPath $dest) {
            if ((Get-FileHash $src).Hash -eq (Get-FileHash $dest).Hash) {continue}
            Copy-Item -LiteralPath $dest -Destination "$dest.$([guid]::NewGuid()).bak"
        }
        Copy-Item -LiteralPath $src -Destination $dest -Force
    }
    Write-Host "Installed. In KeyShot Scripting Console run $base\keyshot_bridge.py"
}

function Test-OneIP($value,$expected) {
    return (($value -join ',') -in @($expected,"$expected/32","$expected-$expected","$expected/255.255.255.255"))
}

function Assert-Allow($rule) {
    if (!$rule -or $rule.Enabled -ne 'True' -or $rule.Direction -ne 'Inbound' -or $rule.Action -ne 'Allow' -or $rule.Profile -ne $profileName) {
        throw 'No matching enabled allow rule. Run keyshot.ps1 allow first.'
    }
    $address = $rule | Get-NetFirewallAddressFilter
    $ports = $rule | Get-NetFirewallPortFilter
    if (!(Test-OneIP $address.RemoteAddress $client) -or !(Test-OneIP $address.LocalAddress $localIP) -or
        $ports.Protocol -ne 'TCP' -or ($ports.LocalPort -join ',') -ne "$port" -or
        ($rule | Get-NetFirewallApplicationFilter).Program -ne $app) {throw 'Allow scope mismatch.'}
}

function Invoke-Firewall([string]$Mode) {
    $cfg = Read-Pair $configFile
    $localIP = $cfg.bridgeHost
    $client = $cfg.allowedClient
    $port = [int]$cfg.bridgePort
    $prefix = "KeyShot-MCP-LAN-$localIP-$port-$client"
    $backup = Join-Path $base "$prefix.json"
    if ($Mode -eq 'undo') {
        if (Test-Path -LiteralPath $backup) {
            $saved = Get-Content $backup -Raw | ConvertFrom-Json
            $rule = Get-NetFirewallRule -Name $saved.name
            if ($rule.Count -gt 1 -or $rule.Action -ne 'Block' -or $rule.Direction -ne 'Inbound' -or
                ($rule | Get-NetFirewallApplicationFilter).Program -ne $saved.program -or
                ($rule | Get-NetFirewallPortFilter).Protocol -ne 'TCP' -or
                (($rule | Get-NetFirewallPortFilter).LocalPort -join ',') -notin @('Any',($saved.changed -join ','))) {
                throw 'Block rule changed externally. Review manually.'
            }
            Set-NetFirewallRule -Name $rule.Name -Protocol TCP -LocalPort Any -ErrorAction Stop
            if (((Get-NetFirewallRule -Name $rule.Name | Get-NetFirewallPortFilter).LocalPort -join ',') -ne 'Any') {throw 'Restore failed.'}
            Remove-Item -LiteralPath $backup
        }
        foreach ($category in 'Private','Public','Domain') {
            $id = "$prefix-$category"
            if (Get-NetFirewallRule -Name $id -ErrorAction SilentlyContinue) {
                Remove-NetFirewallRule -Name $id -ErrorAction Stop
            }
        }
        Write-Host 'Undo complete.'
        return
    }
    $iface = Get-NetIPAddress -IPAddress $localIP -AddressFamily IPv4
    $profileName = [string](Get-NetConnectionProfile -InterfaceIndex $iface.InterfaceIndex).NetworkCategory
    if ($profileName -eq 'DomainAuthenticated') {$profileName = 'Domain'}
    if ($profileName -notin 'Public','Private','Domain') {throw 'Cannot identify the active network profile.'}
    $listener = @(Get-NetTCPConnection -State Listen -LocalAddress $localIP -LocalPort $port -ErrorAction SilentlyContinue)
    Write-Host "Profile $profileName, TCP ${localIP}:$port, allowed client $client"
    if ($listener.Count -ne 1) {throw 'No unique listener. Run keyshot_bridge.py inside KeyShot. Check idle timeout.'}
    $proc = Get-Process -Id $listener[0].OwningProcess
    $app = $proc.Path
    if (!$app -or $proc.ProcessName -notlike 'keyshot*') {throw 'Listener is not KeyShot or access denied.'}
    $id = "$prefix-$profileName"
    Write-Host "Listener $app"
    $blocks = @(Get-NetFirewallRule -PolicyStore ActiveStore -Direction Inbound -Action Block -Enabled True | Where-Object {
        ($_.Profile -eq 'Any' -or ($_.Profile -split ', ') -contains $profileName) -and
        ($_ | Get-NetFirewallApplicationFilter).Program -eq $app -and
        ($_ | Get-NetFirewallPortFilter).Protocol -in 'TCP','Any'
    })
    foreach ($b in $blocks) {
        Write-Host 'Review block:' $b.DisplayName 'ports:' (($b | Get-NetFirewallPortFilter).LocalPort -join ',')
    }
    $allow = Get-NetFirewallRule -Name $id -ErrorAction SilentlyContinue
    if ($Mode -eq 'allow' -and !$allow) {
        try {
            New-NetFirewallRule -Name $id -DisplayName $id -Program $app -Direction Inbound -Action Allow -Profile $profileName -Protocol TCP -LocalPort $port -LocalAddress $localIP -RemoteAddress $client -ErrorAction Stop | Out-Null
            $allow = Get-NetFirewallRule -Name $id
            Assert-Allow $allow
        } catch {
            if ($allow) {Remove-NetFirewallRule -Name $id}
            throw
        }
    }
    if ($Mode -eq 'diagnose' -and !$allow) {
        Write-Host 'No v0.2 scoped rule found. Check existing rules before selecting allow.'
        return
    }
    Assert-Allow $allow
    Write-Host 'Scoped allow verified. This does not prove connectivity.'
    if ($Mode -ne 'repair') {return}
    $policy = Get-NetFirewallProfile -Name $profileName -PolicyStore ActiveStore
    if ($policy.Enabled -ne 'True' -or $policy.DefaultInboundAction -ne 'Block') {throw 'Require active default inbound block.'}
    if ($blocks.Count -ne 1) {throw 'Expected one KeyShot block. Review manually.'}
    $b = $blocks[0]
    $pf = $b | Get-NetFirewallPortFilter
    $af = $b | Get-NetFirewallAddressFilter
    if ($b.PolicyStoreSourceType -ne 'Local' -or $b.Profile -ne $profileName -or $pf.Protocol -ne 'TCP' -or
        $pf.RemotePort -ne 'Any' -or $af.LocalAddress -ne 'Any' -or $af.RemoteAddress -ne 'Any') {throw 'Not a supported local TCP block.'}
    $ranges = @()
    if ($port -gt 1) {$ranges += "1-$($port-1)"}
    if ($port -lt 65535) {$ranges += "$($port+1)-65535"}
    if (($pf.LocalPort -join ',') -eq ($ranges -join ',')) {Write-Host 'Block already excludes the port.'; return}
    if (($pf.LocalPort -join ',') -ne 'Any' -or (Test-Path $backup)) {throw 'Review existing port ranges or backup first.'}
    $record = @{name=$b.Name; program=$app; changed=$ranges} | ConvertTo-Json
    [IO.File]::WriteAllText($backup,$record,$utf8)
    try {
        Set-NetFirewallRule -Name $b.Name -Protocol TCP -LocalPort $ranges -ErrorAction Stop
        $after = Get-NetFirewallRule -Name $b.Name -PolicyStore ActiveStore | Get-NetFirewallPortFilter
        if (($after.LocalPort -join ',') -ne ($ranges -join ',')) {throw 'Port read-back mismatch.'}
    } catch {
        Set-NetFirewallRule -Name $b.Name -Protocol TCP -LocalPort Any -ErrorAction Stop
        throw
    }
    Write-Host 'Block exception verified. Run the client connection check.'
}

function Invoke-Mode([string]$Mode) {
    switch ($Mode) {
        'install' {Install-Pair}
        'stop' {
            if (!(Test-Path $configFile)) {throw 'Missing LAN config.'}
            [IO.File]::WriteAllText((Join-Path $base 'lan.stop'),'', $utf8)
            Write-Host 'Stop requested. A running native operation must finish first.'
        }
        default {Invoke-Firewall $Mode}
    }
}

try {
    if ($Mode -ne 'menu') {
        Invoke-Mode $Mode
        return
    }
    $actions = @{
        '1' = 'install'
        '2' = 'diagnose'
        '3' = 'allow'
        '4' = 'repair'
        '5' = 'stop'
        '6' = 'undo'
    }
    while ($true) {
        Write-Host ''
        Write-Host 'KeyShot MCP'
        Write-Host '1. Install / update bridge'
        Write-Host '2. Diagnose connection'
        Write-Host '3. Allow firewall port (administrator)'
        Write-Host '4. Repair conflicting rule (administrator)'
        Write-Host '5. Stop bridge'
        Write-Host '6. Undo firewall changes (administrator)'
        Write-Host '0. Exit'
        $choice = Read-Host 'Choose an action'
        if ($choice -eq '0' -or $null -eq $choice) {break}
        if (!$actions.ContainsKey($choice)) {
            Write-Host 'Invalid selection.'
            continue
        }
        try {
            Invoke-Mode $actions[$choice]
        } catch {
            [Console]::Error.WriteLine($_.Exception.Message)
        }
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
