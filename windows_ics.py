"""Read-only port ownership diagnostics and status of an explicitly granted ICS lease."""
import json,os,subprocess
from pathlib import Path

def port_conflicts():
    if os.name!='nt':return []
    # Fixed commands only. No service or process is modified by this query.
    script="""[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
$ErrorActionPreference='Stop'
$ics=Get-CimInstance Win32_Service -Filter "Name='SharedAccess'"
$rows=@(foreach($spec in @(@('UDP',53),@('UDP',67),@('TCP',80),@('TCP',443))) {
 $items=if($spec[0] -eq 'UDP') {@(Get-NetUDPEndpoint -LocalPort $spec[1] -ErrorAction SilentlyContinue)} else {@(Get-NetTCPConnection -LocalPort $spec[1] -State Listen -ErrorAction SilentlyContinue)}
 foreach($item in $items) {
  $owner=Get-Process -Id $item.OwningProcess -ErrorAction SilentlyContinue
  [pscustomobject]@{protocol=$spec[0];port=[int]$spec[1];pid=[int]$item.OwningProcess;process=$owner.ProcessName;ics=($ics.State -eq 'Running' -and $ics.ProcessId -eq $item.OwningProcess)}
 }
})
ConvertTo-Json -InputObject $rows -Compress
"""
    try:
        r=subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command',script],capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        rows=json.loads(r.stdout) if r.returncode==0 else []
        return [{k:x.get(k) for k in ['protocol','port','pid','process','ics']} for x in rows if isinstance(x,dict)] if isinstance(rows,list) else []
    except (OSError,ValueError,subprocess.TimeoutExpired):return []

def lease_status(folder):
    try:
        data=json.loads((Path(folder)/'ics-lease.json').read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return {}
    phase=data.get('phase')
    if phase not in ['pending','stopped','restored','restore_failed']:return {}
    return {'phase':phase,'owner_pid':data.get('owner_pid'),'restore_required':phase!='restored',
        'message':{'pending':'Подготовлена временная остановка ICS.',
        'stopped':'ICS временно остановлена мастером. После завершения локального сервера она будет включена снова.',
        'restored':'Служба ICS восстановлена.',
        'restore_failed':'Не удалось восстановить ICS. Повторите восстановление с подтверждением UAC.'}[phase]}

def launcher_failure(folder):
    try:data=json.loads((Path(folder)/'launcher-error.json').read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return ''
    message={'ics-stop':'Windows не разрешила остановить SharedAccess (ICS). Подготовка остановлена; проверьте права администратора и состояние службы.',
        'ics-restore':'Windows не разрешила восстановить SharedAccess (ICS). Повторите восстановление с UAC.',
        'root-launch':'Повышенный процесс не запустил локальный Root-сервер.'}.get(data.get('stage'),'Ошибка повышенного процесса Root.')
    code=data.get('error_code')
    return message+(f' Код Windows: {code}.' if isinstance(code,int) else '')+' Подробности: launcher.PRIVATE.log.'
