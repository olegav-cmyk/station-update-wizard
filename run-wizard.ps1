[CmdletBinding()]
param([switch]$LibraryOnly)
$ErrorActionPreference='Stop'
$script:WizardDirectory=$PSScriptRoot
$script:StateDirectory=Join-Path $env:LOCALAPPDATA 'StationUpdateWizard'

function Test-WizardPython {
 param([string]$Executable,[string[]]$Prefix=@())
 if (!$Executable -or !(Test-Path -LiteralPath $Executable -PathType Leaf) -or $Executable -match '\\Microsoft\\WindowsApps\\') {return $false}
 $probe=[Diagnostics.ProcessStartInfo]::new()
 $probe.FileName=$Executable
 $probe.Arguments=(@($Prefix)+@('-I','-c','"import sys,venv,json;print(json.dumps(list(sys.version_info[:3])))"')) -join ' '
 $probe.UseShellExecute=$false;$probe.CreateNoWindow=$true;$probe.RedirectStandardOutput=$true;$probe.RedirectStandardError=$true
 try {
  $process=[Diagnostics.Process]::Start($probe)
  if (!$process.WaitForExit(10000)) {$process.Kill();$process.Dispose();return $false}
  $output=$process.StandardOutput.ReadToEnd();$code=$process.ExitCode;$process.Dispose()
  $version=$output | ConvertFrom-Json
  return ($code -eq 0 -and @($version).Count -eq 3 -and [int]$version[0] -eq 3 -and [int]$version[1] -ge 11)
 } catch {return $false}
}

function Find-WizardPython {
 $candidates=[Collections.Generic.List[object]]::new()
 $candidates.Add([pscustomobject]@{Executable=(Join-Path $script:StateDirectory 'python\python.exe');Prefix=@()})
 foreach ($name in @('py.exe','python.exe','python3.exe')) {
  foreach ($command in @(Get-Command $name -CommandType Application -ErrorAction SilentlyContinue)) {
   if ($command) {$prefix=@();if ($name -eq 'py.exe') {$prefix=@('-3')};$candidates.Add([pscustomobject]@{Executable=$command.Source;Prefix=$prefix})}
  }
 }
 foreach ($key in @('HKCU:\Software\Python\PythonCore','HKLM:\Software\Python\PythonCore','HKLM:\Software\WOW6432Node\Python\PythonCore')) {
  if (!(Test-Path $key)) {continue}
  foreach ($item in @(Get-ChildItem $key -ErrorAction SilentlyContinue)) {
   $location=Join-Path $item.PSPath 'InstallPath'
   if (Test-Path $location) {
    $record=Get-Item $location;$exe=$record.GetValue('ExecutablePath')
    if (!$exe -and $record.GetValue('')) {$exe=Join-Path $record.GetValue('') 'python.exe'}
    if ($exe) {$candidates.Add([pscustomobject]@{Executable=$exe;Prefix=@()})}
   }
  }
 }
 # Optional existing runtime; installation does not depend on Codex being present.
 $candidates.Add([pscustomobject]@{Executable=(Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe');Prefix=@()})
 foreach ($candidate in $candidates) {if (Test-WizardPython $candidate.Executable $candidate.Prefix) {return $candidate}}
 return $null
}

function Get-WizardPythonPlan {
 param([string]$Architecture)
 if (!$Architecture) {$Architecture=$env:PROCESSOR_ARCHITEW6432;if (!$Architecture) {$Architecture=$env:PROCESSOR_ARCHITECTURE}}
 $version='3.13.17'
 switch ($Architecture.ToUpperInvariant()) {
  'AMD64' {$filename="python-$version-amd64.exe"}
  'ARM64' {$filename="python-$version-arm64.exe"}
  'X86' {$filename="python-$version.exe"}
  default {throw "Неизвестная архитектура Windows: $Architecture"}
 }
 return [pscustomobject]@{Version=$version;Url="https://www.python.org/ftp/python/$version/$filename";Installer=(Join-Path $script:StateDirectory "bootstrap\$filename");Target=(Join-Path $script:StateDirectory 'python')}
}

function Assert-WizardPythonSignature {
 param($Signature)
 if ($Signature.Status -ne 'Valid' -or !$Signature.SignerCertificate -or $Signature.SignerCertificate.Subject -notmatch '(?:^|,\s*)(?:CN|O)=Python Software Foundation(?:,|$)') {
  throw 'Не подтверждена подпись Python Software Foundation. Установщик не будет запущен.'
 }
}

function Save-WizardPythonInstaller {
 param($Plan)
 New-Item -ItemType Directory -Path (Split-Path $Plan.Installer -Parent) -Force | Out-Null
 if (Test-Path -LiteralPath $Plan.Installer) {
  try {Assert-WizardPythonSignature (Get-AuthenticodeSignature -LiteralPath $Plan.Installer);return} catch {Remove-Item -LiteralPath $Plan.Installer -Force}
 }
 Write-Host "Python 3.11+ не найден. Скачиваю Python $($Plan.Version) с python.org…"
 [Net.ServicePointManager]::SecurityProtocol=[Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
 $partial=$Plan.Installer+'.partial.exe'
 try {
  Invoke-WebRequest -Uri $Plan.Url -OutFile $partial -UseBasicParsing -MaximumRedirection 0 -TimeoutSec 120
  if ((Get-Item -LiteralPath $partial).Length -gt 100MB) {throw 'Неожиданный размер установщика Python.'}
  Assert-WizardPythonSignature (Get-AuthenticodeSignature -LiteralPath $partial)
  Move-Item -LiteralPath $partial -Destination $Plan.Installer -Force
 } finally {if (Test-Path -LiteralPath $partial) {Remove-Item -LiteralPath $partial -Force}}
}

function Install-WizardPython {
 param($Plan)
 Assert-WizardPythonSignature (Get-AuthenticodeSignature -LiteralPath $Plan.Installer)
 Write-Host 'Подпись проверена. Устанавливаю Python для текущего пользователя…'
 $log=Join-Path $script:StateDirectory 'bootstrap\python-install.log'
 $arguments='/quiet InstallAllUsers=0 Include_launcher=0 PrependPath=0 Include_test=0 Include_pip=1 TargetDir="'+$Plan.Target+'" /log "'+$log+'"'
 $result=Start-Process -FilePath $Plan.Installer -ArgumentList $arguments -Wait -PassThru -WindowStyle Hidden
 if ($result.ExitCode -notin @(0,3010)) {throw "Установка Python не завершена. Код $($result.ExitCode). Журнал: $log"}
}

function Get-OrInstallWizardPython {
 $python=Find-WizardPython
 if ($python) {return $python}
 $plan=Get-WizardPythonPlan
 Save-WizardPythonInstaller $plan
 Install-WizardPython $plan
 $exe=Join-Path $plan.Target 'python.exe'
 if (!(Test-WizardPython $exe)) {throw 'Python установлен, но проверка версии и venv не пройдена.'}
 return [pscustomobject]@{Executable=$exe;Prefix=@()}
}

if (!$LibraryOnly) {
 try {
  $python=Get-OrInstallWizardPython
  Write-Host "Использую Python: $($python.Executable)"
  $env:PYTHONIOENCODING='utf-8';$env:PYTHONUTF8='1'
  Push-Location $script:WizardDirectory
  try {$launchArguments=@($python.Prefix)+@(Join-Path $script:WizardDirectory 'bootstrap.py');& $python.Executable @launchArguments;$exitCode=$LASTEXITCODE} finally {Pop-Location}
  exit $exitCode
 } catch {Write-Host ('Ошибка запуска: '+$_.Exception.Message) -ForegroundColor Red;exit 1}
}
