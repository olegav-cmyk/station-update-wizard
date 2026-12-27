"""Restart only an authenticated, idle local wizard; never terminate by process name."""
import base64,json,os,socket,subprocess,time,urllib.parse,urllib.request
from pathlib import Path

class RestartError(ValueError):pass

def idle(state):
    if not isinstance(state,dict) or state.get('busy') is not False or state.get('operation'):raise RestartError('Сервер занят или его состояние неизвестно. Перезапуск отложен.')
    if any(s.get('phase') in ['preparing','starting','running','stopping','recovery_required'] for s in state.get('phone',{}).get('sessions',{}).values()):raise RestartError('Сначала остановите USB-точку доступа или выполните возврат сети телефона в карточке станции.')
    if any(s.get('ics',{}).get('restore_required') for s in state.get('root_sessions',{}).values()):raise RestartError('Дождитесь восстановления ICS или нажмите «Восстановить ICS» в карточке станции.')
    if any(j.get('bridge_parking',{}).get('state') in ['parking','parked','restoring','returned'] for j in state.get('jobs',[])):raise RestartError('Bridge временно на ПК. Сначала верните его или завершите восстановление задания OTA.')
    completed={}
    for job in state.get('jobs',[]):
        key=job.get('device_id') or job.get('host') or job.get('id','');created=job.get('created',0)
        if job.get('phase')=='complete':completed[key]=max(completed.get(key,-1),created)
    if any(j.get('phase') in ['installing','waiting','recovering','interrupted','verify_failed'] and j.get('created',0)>=completed.get(j.get('device_id') or j.get('host') or j.get('id',''),-1) for j in state.get('jobs',[])):raise RestartError('Есть незавершённое обновление. Сначала завершите восстановление текущего задания.')
    if any(s.get('status') in ['applying','configured','restore_required'] for s in state.get('router_dns',{}).values()):raise RestartError('Сначала верните DNS колонки с ПК на роутер в карточке Root.')
    if any(s.get('phase') not in ['prepared','stopped'] for s in state.get('root_sessions',{}).values()):raise RestartError('Работает Root-стенд. Сначала завершите или остановите его.')
    if any(s.get('status') in ['waiting_login','exchanging','authorized'] for s in state.get('provider_sessions',{}).values()):raise RestartError('Не завершён вход в аккаунт. Перезапуск отложен.')
    if state.get('wifi_account',{}).get('status') in ['starting','waiting_login']:raise RestartError('Не завершён вход в Яндекс для настройки Wi-Fi.')
    if any(s.get('status') in ['sending','waiting','verifying_account'] for s in state.get('wifi_sessions',{}).values()):raise RestartError('Выполняется настройка Wi-Fi. Перезапуск отложен.')

def shutdown_status(state):
    try:idle(state)
    except RestartError as error:return {'allowed':False,'reason':str(error).replace('Перезапуск отложен.','Закрытие отложено.')}
    return {'allowed':True,'reason':''}

def endpoint(instance):
    url=urllib.parse.urlsplit(instance.get('url',''))
    tokens=urllib.parse.parse_qs(url.query).get('token',[])
    token=instance.get('token') or (tokens[0] if len(tokens)==1 else '')
    if url.scheme!='http' or url.hostname!='127.0.0.1' or url.username or not isinstance(token,str) or not token or len(tokens)>1 or not 1024<=int(url.port or 0)<=65535:raise RestartError('Неверный адрес работающего мастера.')
    return url,token

def restart_existing(instance,package):
    url,token=endpoint(instance)
    request=urllib.request.Request('http://'+url.netloc+'/api/state',headers={'X-Wizard-Token':token})
    with urllib.request.urlopen(request,timeout=4) as response:state=json.load(response)
    idle(state)
    if state.get('graceful_shutdown'):
        request=urllib.request.Request('http://'+url.netloc+'/api/action',json.dumps({'action':'restart-server'}).encode(),{'X-Wizard-Token':token,'Content-Type':'application/json'})
        with urllib.request.urlopen(request,timeout=4) as response:
            if response.status!=202:raise RestartError('Сервер не подтвердил остановку.')
    else:
        if os.name!='nt':raise RestartError('Для этой старой версии завершите сервер вручную и повторите запуск.')
        pid=instance.get('pid');server=str((Path(package)/'server.py').resolve()).replace("'","''")
        if not isinstance(pid,int) or pid<=1 or pid==os.getpid():raise RestartError('Не подтверждён PID прежнего сервера.')
        script=f'''$ErrorActionPreference='Stop'
$p=Get-CimInstance Win32_Process -Filter 'ProcessId={pid}'
if (!$p -or $p.Name -notmatch '^pythonw?\\.exe$') {{throw 'Not a Python server'}}
$cmd=$p.CommandLine
if ($cmd -notmatch '(?i)(?:^|[\\s"\\/])server\\.py(?:[\\s"]|$)') {{throw 'Not a wizard server'}}
if ($cmd -notmatch '(?i)(?:^|[\\s"])server\\.py(?:[\\s"]|$)' -and $cmd.Replace('/','\\') -notlike '*{server}*') {{throw 'Another project server'}}
$listeners=@(Get-NetTCPConnection -LocalPort {url.port} -State Listen)
if ($listeners.Count -ne 1 -or $listeners[0].OwningProcess -ne {pid} -or $listeners[0].LocalAddress -ne '127.0.0.1') {{throw 'Port owner changed'}}
Stop-Process -Id {pid} -ErrorAction Stop
'''
        encoded=base64.b64encode(script.encode('utf-16le')).decode()
        result=subprocess.run(['powershell','-NoProfile','-NonInteractive','-EncodedCommand',encoded],capture_output=True,timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode:raise RestartError('Не удалось подтвердить и остановить старый фоновый сервер. Новый экземпляр не запускался.')
    for _ in range(60):
        try:
            with socket.create_connection(('127.0.0.1',url.port),timeout=.15):pass
        except OSError:return
        time.sleep(.15)
    raise RestartError('Старый сервер ещё освобождает порт. Повторите запуск через несколько секунд.')
