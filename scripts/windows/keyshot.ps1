param([ValidateSet('menu','install','diagnose','allow','repair','undo','stop','crash')][string]$Mode='menu',
      [ValidateRange(1,1440)][int]$LookbackMinutes=60)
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

function Read-DiagnosticRecord([string]$Path) {
    try {
        if ((Get-Item -LiteralPath $Path -ErrorAction Stop).Length -gt 262144) {return $null}
        return (Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json)
    } catch {return $null}
}

function Protect-DiagnosticText([string]$Text, $Secrets, [int]$Limit=2048) {
    foreach ($secret in $Secrets) {
        if ($secret) {$Text = $Text.Replace([string]$secret,'[redacted]')}
    }
    if ($Text.Length -gt $Limit) {$Text = $Text.Substring(0,$Limit)}
    return $Text
}

function Get-NativeLogEvidence($Secrets) {
    $roots = @($env:LOCALAPPDATA,$env:ALLUSERSPROFILE,$env:ProgramData) | Where-Object {$_} | Select-Object -Unique
    $seen = @{}
    foreach ($root in $roots) {
        foreach ($folder in 'KeyShot','KeyShot Studio') {
            foreach ($relative in 'KeyShot.log','logs/KeyShot.log') {
                $path = Join-Path (Join-Path (Join-Path $root 'Luxion') $folder) $relative
                if ($seen.ContainsKey($path) -or !(Test-Path -LiteralPath $path -PathType Leaf)) {continue}
                $seen[$path] = $true
                $stream = $null
                try {
                    $stream = [IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,([IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete))
                    $amount = [int][Math]::Min(65536,$stream.Length)
                    [void]$stream.Seek(-$amount,[IO.SeekOrigin]::End)
                    $buffer = New-Object byte[] $amount
                    $read = $stream.Read($buffer,0,$amount)
                    $text = [Text.Encoding]::UTF8.GetString($buffer,0,$read)
                    $lines = @($text -split "`r?`n" | Where-Object {$_ -match '(?i)error|fatal|failed|failure|exception|unsupported|warning|crash|wglMakeCurrent|CUDA|OptiX|DXGI_ERROR|OpenGL|NURBS|device (lost|removed|hung)|access violation|0xc0000005'} | Select-Object -Last 20 | ForEach-Object {Protect-DiagnosticText $_ $Secrets 512})
                    [pscustomobject]@{path=$path;modifiedAt=(Get-Item -LiteralPath $path).LastWriteTimeUtc.ToString('o');tailLines=$lines}
                } catch {
                    [pscustomobject]@{path=$path;readError=$_.Exception.GetType().Name}
                } finally {if ($stream) {$stream.Dispose()}}
            }
        }
    }
}

function Get-DiagnosticEvents($Since, $Secrets, [string]$LogName) {
    try {
        if ($LogName -eq 'Application') {
            $filter = @{LogName='Application';Id=@(1000,1001,1002);StartTime=$Since}
        } else {
            $filter = @{LogName='System';Level=@(1,2,3);StartTime=$Since}
        }
        $events = @(Get-WinEvent -FilterHashtable $filter -MaxEvents 200 -ErrorAction Stop)
        $results = @()
        foreach ($event in $events) {
            try {$message = [string]$event.Message} catch {$message = ''}
            if ($LogName -eq 'Application' -and $message -notmatch '(?i)keyshot(?: studio)?(?:\.exe)?') {continue}
            if ($LogName -eq 'System' -and $event.ProviderName -notmatch '(?i)^(Display|nvlddmkm|amdkmdag|amdwddmg|igfx.*|Intel.*Graphics.*|Microsoft-Windows-DxgKrnl)$' -and $message -notmatch '(?i)display driver.*(reset|recover|respond)|gpu.*(device removed|device lost|reset)') {continue}
            $results += [pscustomobject]@{id=$event.Id;provider=$event.ProviderName;time=$event.TimeCreated.ToUniversalTime().ToString('o');recordId=$event.RecordId;message=(Protect-DiagnosticText $message $Secrets)}
            if ($results.Count -ge 20) {break}
        }
        return @{events=$results;available=$true}
    } catch {
        if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*') {return @{events=@();available=$true}}
        return @{events=@();available=$false;error=$_.Exception.GetType().Name}
    }
}

function Get-CrashDumpMetadata($Since) {
    if (!$env:LOCALAPPDATA) {return}
    $luxion = Join-Path $env:LOCALAPPDATA 'Luxion'
    if (!(Test-Path -LiteralPath $luxion -PathType Container)) {return}
    foreach ($folder in @(Get-ChildItem -LiteralPath $luxion -Directory -Filter 'Crashpad*' -ErrorAction SilentlyContinue)) {
        Get-ChildItem -LiteralPath $folder.FullName -Filter '*.dmp' -File -Recurse -ErrorAction SilentlyContinue |
            Where-Object {$_.LastWriteTime -ge $Since} | Sort-Object LastWriteTime -Descending | Select-Object -First 10 |
            ForEach-Object {[pscustomobject]@{path=$_.FullName;bytes=$_.Length;modifiedAt=$_.LastWriteTimeUtc.ToString('o')}}
    }
}

function Get-NativeFindings($LogTails, $ApplicationEvents, $DriverEvents) {
    $patterns = [ordered]@{
        gpuMemory='CUDA_ERROR_OUT_OF_MEMORY|OPTIX_ERROR_MEMORY_ALLOCATION_FAILED|GL_OUT_OF_MEMORY|(?:GPU|VRAM|device).{0,60}out of memory|out of (?:GPU|device|video) memory'
        gpuDriverReset='DXGI_ERROR_DEVICE_(?:REMOVED|HUNG|RESET)|(?:GPU|device|display driver).{0,60}(?:lost|removed|hung|reset|stopped responding)|CUDA_ERROR_LAUNCH_TIMEOUT|\bTDR\b'
        graphicsContext='wglMakeCurrent|glXMakeCurrent|CGLSetCurrentContext|(?:OpenGL|graphics|GL) context.{0,60}(?:failed|invalid|lost|error|failure)'
        gpuCompute='CUDA_ERROR_|OPTIX_ERROR_|(?:CUDA|OptiX).{0,50}(?:error|failed|failure|exception|unsupported)'
        gpuDriverModule='\b(?:nvoglv64|nvlddmkm|nvcuda|nvwgf2umx|igd12um64xeh|ig9icd64|igxelpicd64|atio6axx|amdkmdag|amdxx64)\b'
        gpuUnsupportedGeometry='NURBS.{0,100}(?:not supported|unsupported|GPU render|GPU mode|no triangle)|GPU.{0,100}NURBS'
        nativeCrash='access violation|0xc0000005|segmentation fault|fatal exception|stack overflow|0xc0000409'
    }
    $evidence = @()
    foreach ($file in $LogTails) {
        foreach ($line in $file.tailLines) {$evidence += [pscustomobject]@{source='nativeLogTail';text=$line}}
    }
    foreach ($event in @($ApplicationEvents.events) + @($DriverEvents.events)) {
        $evidence += [pscustomobject]@{source='windowsEvent';text="$($event.provider): $($event.message)"}
    }
    foreach ($category in $patterns.Keys) {
        $found = $evidence | Where-Object {$_.text -match $patterns[$category]} | Select-Object -First 1
        if ($found) {[pscustomobject]@{category=$category;source=$found.source;evidence=(Protect-DiagnosticText $found.text @() 512)}}
    }
}

function Invoke-CrashReport {
    # Read these diagnostic snapshots directly, even when KeyShot is no longer running.
    $sessions = @()
    $secrets = @()
    $since = (Get-Date).AddMinutes(-$LookbackMinutes)
    $configPaths = @((Join-Path $base 'lan.json'),(Join-Path $base 'config.json'))
    if ($env:KEYSHOT_MCP_CONFIG) {
        $explicit = Resolve-Path -LiteralPath $env:KEYSHOT_MCP_CONFIG -ErrorAction SilentlyContinue
        if ($explicit) {$configPaths += $explicit.ProviderPath}
    }
    foreach ($path in ($configPaths | Select-Object -Unique)) {
        $stem = [IO.Path]::GetFileNameWithoutExtension($path)
        $cfg = Read-DiagnosticRecord $path
        if ($cfg) {$secrets += @($cfg.token,$cfg.mcpToken)}
        $heartbeat = Read-DiagnosticRecord ([IO.Path]::ChangeExtension($path,'.status.json'))
        $journal = Read-DiagnosticRecord ([IO.Path]::ChangeExtension($path,'.job.json'))
        $previous = Read-DiagnosticRecord ([IO.Path]::ChangeExtension($path,'.interrupted.json'))
        if (!$heartbeat -and !$journal -and !$previous) {continue}
        $ownerPid = if ($journal) {[int]$journal.pid} elseif ($heartbeat) {[int]$heartbeat.pid} else {0}
        $state = 'unknown'
        $processStartedAt = $null
        if ($ownerPid -gt 0) {
            try {
                $process = Get-Process -Id $ownerPid -ErrorAction Stop
                $state = if ($process.ProcessName -like 'keyshot*') {'running'} else {'differentProcess'}
                $processStartedAt = $process.StartTime.ToUniversalTime().ToString('o')
                $sessionStartedAt = if ($journal) {$journal.sessionStartedAt} else {$heartbeat.sessionStartedAt}
                if ($sessionStartedAt -and $state -eq 'running' -and $process.StartTime -gt [DateTimeOffset]::FromUnixTimeSeconds([long]$sessionStartedAt).LocalDateTime.AddSeconds(5)) {$state = 'differentProcess'}
            } catch {
                if ($_.FullyQualifiedErrorId -like 'NoProcessFoundForGivenId*') {$state = 'notFound'}
            }
        }
        $ageSeconds = if ($heartbeat -and $heartbeat.updatedAt) {[Math]::Round(([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000) - [double]$heartbeat.updatedAt,1)} else {$null}
        $assessment = if ($journal -and $journal.job.status -eq 'running' -and $state -in 'notFound','differentProcess') {'unconfirmedJobAfterProcessExit'} elseif ($heartbeat -and $heartbeat.stopping) {'bridgeStopped'} elseif ($state -eq 'running' -and $ageSeconds -gt 10) {'staleHeartbeatWhileProcessExists'} elseif ($state -eq 'running') {'processExists'} else {'processStateUncertain'}
        $sessions += [pscustomobject]@{configuration=$stem;configurationPath=$path;processId=$ownerPid;processState=$state;processStartedAt=$processStartedAt;heartbeatAgeSeconds=$ageSeconds;assessment=$assessment;heartbeat=$heartbeat;jobJournal=$journal;previousInterruptedJob=$previous}
    }
    $logTails = @(Get-NativeLogEvidence $secrets)
    $applicationEvents = Get-DiagnosticEvents $since $secrets 'Application'
    $driverEvents = Get-DiagnosticEvents $since $secrets 'System'
    $report = [ordered]@{collectedAt=[DateTimeOffset]::UtcNow.ToString('o');eventsSince=$since.ToUniversalTime().ToString('o');sessions=$sessions;
        nativeLogTails=$logTails;applicationEvents=$applicationEvents;displayDriverEvents=$driverEvents;
        nativeFindings=@(Get-NativeFindings $logTails $applicationEvents $driverEvents);
        crashDumps=@(Get-CrashDumpMetadata $since | Select-Object -First 10)}
    [void][IO.Directory]::CreateDirectory($base)
    $outputPath = Join-Path $base 'last-crash-report.json'
    $temporary = Join-Path $base ([guid]::NewGuid().ToString() + '.tmp')
    $backup = "$temporary.previous"
    try {
        [IO.File]::WriteAllText($temporary,($report | ConvertTo-Json -Depth 25),$utf8)
        if ([IO.File]::Exists($outputPath)) {[IO.File]::Replace($temporary,$outputPath,$backup)} else {[IO.File]::Move($temporary,$outputPath)}
    } finally {
        [IO.File]::Delete($temporary)
        [IO.File]::Delete($backup)
    }
    Write-Host "Crash diagnostics: $outputPath"
    $report | ConvertTo-Json -Depth 25
}

function Invoke-Mode([string]$Mode) {
    switch ($Mode) {
        'install' {Install-Pair}
        'crash' {Invoke-CrashReport}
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
        '7' = 'crash'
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
        Write-Host '7. Collect KeyShot crash / GPU diagnostics'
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
