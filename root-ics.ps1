# Fixed SharedAccess operations. Dot-sourced only by the elevated launcher.
function Get-IcsErrorCode($Record) {
    $cause=$Record.Exception
    while ($cause) {
        if ($cause -is [System.ComponentModel.Win32Exception]) { return [int]$cause.NativeErrorCode }
        $cause=$cause.InnerException
    }
    return $null
}
function Save-IcsLease([string]$Phase) {
    $script:icsLease.phase=$Phase
    $tmp=$script:icsLeasePath+'.tmp'
    $script:icsLease | ConvertTo-Json -Compress | Set-Content -LiteralPath $tmp -Encoding UTF8
    Move-Item -LiteralPath $tmp -Destination $script:icsLeasePath -Force
}
function Restore-IcsLease {
    $script:icsStage='ics-restore'
    if (!(Test-Path -LiteralPath $script:icsLeasePath)) { return }
    $script:icsLease=Get-Content -LiteralPath $script:icsLeasePath -Raw | ConvertFrom-Json
    if ($script:icsLease.phase -eq 'restored') { return }
    if ($script:icsLease.originally_running -ne $true) { throw 'Invalid ICS lease' }
    try {
        $svc=Get-Service -Name SharedAccess -ErrorAction Stop
        if ($svc.Status -ne 'Running') { Start-Service -Name SharedAccess -ErrorAction Stop }
        (Get-Service -Name SharedAccess).WaitForStatus('Running',[TimeSpan]::FromSeconds(20))
        Save-IcsLease 'restored'
    } catch { Save-IcsLease 'restore_failed'; throw }
}
function Stop-StaleRootServers([string]$Folder) {
    # An earlier master run may have left its elevated Root server holding ports 53/80/443.
    $base=Split-Path -Parent $Folder
    if (!$base -or (Split-Path -Leaf $base) -ne 'root') { return 0 }
    $marker=$base+[IO.Path]::DirectorySeparatorChar
    $count=0
    foreach ($process in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
        $line=[string]$process.CommandLine
        if (!$line -or $process.ProcessId -eq $PID) { continue }
        if ($line.IndexOf($marker,[System.StringComparison]::OrdinalIgnoreCase) -lt 0) { continue }
        if ($line -notmatch '(?i)(?:root_server\.py|--_root-server)') { continue }
        try { Stop-Process -Id $process.ProcessId -Force -ErrorAction Stop; $count++ } catch { }
    }
    return $count
}
function Suspend-IcsLease {
    $script:icsStage='ics-stop'
    if (Test-Path -LiteralPath $script:icsLeasePath) {
        $old=Get-Content -LiteralPath $script:icsLeasePath -Raw | ConvertFrom-Json
        if ($old.phase -ne 'restored') { throw 'Restore previous ICS lease first' }
    }
    $svc=Get-CimInstance Win32_Service -Filter "Name='SharedAccess'" -ErrorAction SilentlyContinue
    $endpoints=@(Get-NetUDPEndpoint -LocalPort 53,67 -ErrorAction SilentlyContinue)
    # Only stop a running SharedAccess which demonstrably owns UDP 53/67. If it is absent or inactive, there is nothing to stop.
    if (!$svc -or $svc.State -ne 'Running' -or $svc.ProcessId -le 0 -or !($endpoints | Where-Object {$_.OwningProcess -eq $svc.ProcessId})) {
        return
    }
    $script:icsLease=[ordered]@{phase='pending';originally_running=$true;owner_pid=$PID}
    Save-IcsLease 'pending'
    $script:icsOwnsLease=$true
    Stop-Service -Name SharedAccess -ErrorAction Stop
    (Get-Service -Name SharedAccess).WaitForStatus('Stopped',[TimeSpan]::FromSeconds(20))
    Save-IcsLease 'stopped'
}
