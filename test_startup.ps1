$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'run-wizard.ps1') -LibraryOnly
function Assert-Test($Condition,$Message) {if (!$Condition) {throw $Message}}
$plan=Get-WizardPythonPlan -Architecture AMD64
Assert-Test ($plan.Url -eq 'https://www.python.org/ftp/python/3.13.17/python-3.13.17-amd64.exe') 'Untrusted installer URL'
Assert-Test ((Get-WizardPythonPlan -Architecture ARM64).Url.EndsWith('-arm64.exe')) 'Wrong ARM64 installer'
$rejected=$false
try {Get-WizardPythonPlan -Architecture invalid | Out-Null} catch {$rejected=$true}
Assert-Test $rejected 'Unknown architecture accepted'
Assert-WizardPythonSignature ([pscustomobject]@{Status='Valid';SignerCertificate=[pscustomobject]@{Subject='CN=Python Software Foundation, O=Python Software Foundation'}})
foreach ($signature in @([pscustomobject]@{Status='NotSigned';SignerCertificate=$null},[pscustomobject]@{Status='Valid';SignerCertificate=[pscustomobject]@{Subject='CN=Another Publisher'}})) {
 $rejected=$false;try {Assert-WizardPythonSignature $signature} catch {$rejected=$true};Assert-Test $rejected 'Untrusted installer accepted'
}
$script:calls=[Collections.Generic.List[string]]::new()
function Find-WizardPython {return [pscustomobject]@{Executable='fixture-python.exe';Prefix=@()}}
function Save-WizardPythonInstaller($Plan) {$script:calls.Add('download')}
function Install-WizardPython($Plan) {$script:calls.Add('install')}
$python=Get-OrInstallWizardPython
Assert-Test ($script:calls.Count -eq 0 -and $python.Executable -eq 'fixture-python.exe') 'Existing Python replaced'
function Find-WizardPython {return $null}
function Test-WizardPython {return $true}
$python=Get-OrInstallWizardPython
Assert-Test (($script:calls -join ',') -eq 'download,install') 'Missing Python was not installed in order'
Assert-Test ($python.Executable.EndsWith('\python\python.exe')) 'Installed Python not selected'
$script:calls.Clear()
function Install-WizardPython($Plan) {throw 'fixture installation failed'}
$rejected=$false;try {Get-OrInstallWizardPython | Out-Null} catch {$rejected=$true}
Assert-Test $rejected 'Installation failure accepted'
Write-Output 'Python bootstrap safety checks passed'
