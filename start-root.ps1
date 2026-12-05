param([Parameter(Mandatory=$true)][string]$Python,[Parameter(Mandatory=$true)][string]$Session,[switch]$Elevated)
$ErrorActionPreference='Stop'
if (-not $Elevated) {
    try {
        $rootArgs=@('-NoProfile','-ExecutionPolicy','Bypass','-File',('"'+$PSCommandPath+'"'),'-Python',('"'+$Python+'"'),'-Session',('"'+$Session+'"'),'-Elevated')
        Start-Process -FilePath 'powershell.exe' -Verb RunAs -WindowStyle Hidden -ArgumentList $rootArgs | Out-Null
        exit 0
    } catch { exit 1 }
}
$rootFolder=Split-Path -Parent $Session
Set-Location -LiteralPath $PSScriptRoot
& $Python -u (Join-Path $PSScriptRoot 'root_server.py') --session $Session *> (Join-Path $rootFolder 'server.PRIVATE.log')
exit $LASTEXITCODE
