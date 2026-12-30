param([Parameter(Mandatory=$true)][string]$Python,[Parameter(Mandatory=$true)][string]$Session,[switch]$Elevated,[switch]$StopICS,[switch]$RestoreICS,[switch]$Frozen)
$ErrorActionPreference='Stop'
if ($Frozen) { $env:PYINSTALLER_RESET_ENVIRONMENT='1' }
if (-not $Elevated) {
    try {
        $rootArgs=@('-NoProfile','-ExecutionPolicy','Bypass','-File',('"'+$PSCommandPath+'"'),'-Python',('"'+$Python+'"'),'-Session',('"'+$Session+'"'),'-Elevated')
        if ($StopICS) { $rootArgs+='-StopICS' }
        if ($RestoreICS) { $rootArgs+='-RestoreICS' }
        if ($Frozen) { $rootArgs+='-Frozen' }
        Start-Process -FilePath 'powershell.exe' -Verb RunAs -WindowStyle Hidden -ArgumentList $rootArgs | Out-Null
        exit 0
    } catch { exit 1 }
}
$rootFolder=Split-Path -Parent $Session
Set-Location -LiteralPath $PSScriptRoot
. (Join-Path $PSScriptRoot 'root-ics.ps1')
$script:icsLeasePath=Join-Path $rootFolder 'ics-lease.json'
$exitCode=1
try {
    if ($RestoreICS) {
        if (Test-Path -LiteralPath $script:icsLeasePath) {
            $lease=Get-Content -LiteralPath $script:icsLeasePath -Raw | ConvertFrom-Json
            if ($lease.phase -ne 'restored' -and (Get-Process -Id $lease.owner_pid -ErrorAction SilentlyContinue)) { throw 'ICS owner is still alive' }
        }
        Restore-IcsLease; exit 0
    }
    Stop-StaleRootServers $rootFolder | Out-Null
    if ($StopICS) { Suspend-IcsLease }
    $script:icsStage='root-launch'
    $ErrorActionPreference='Continue'
    if ($Frozen) {
        & $Python -u '--_root-server' '--session' $Session *> (Join-Path $rootFolder 'server.PRIVATE.log')
    } else {
        & $Python -u (Join-Path $PSScriptRoot 'root_server.py') --session $Session *> (Join-Path $rootFolder 'server.PRIVATE.log')
    }
    $exitCode=$LASTEXITCODE
    $ErrorActionPreference='Stop'
} catch {
    $_ | Out-File -LiteralPath (Join-Path $rootFolder 'launcher.PRIVATE.log') -Append -Encoding UTF8
    @{error_type='LauncherError';stage=$script:icsStage;error_code=(Get-IcsErrorCode $_)} | ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $rootFolder 'launcher-error.json') -Encoding UTF8
} finally {
    if ($script:icsOwnsLease) {
        try { Restore-IcsLease } catch { $_ | Out-File -LiteralPath (Join-Path $rootFolder 'launcher.PRIVATE.log') -Append -Encoding UTF8 }
    }
}
exit $exitCode
