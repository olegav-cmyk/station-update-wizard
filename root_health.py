"""Live process and socket checks; an old observed.json is never readiness proof."""
import os,socket,time

HELPER_REVISION=7

def process_alive(pid,observed_mtime=None):
    if not isinstance(pid,int) or pid<=0:return False
    if os.name!='nt':
        try:os.kill(pid,0);return True
        except ProcessLookupError:return False
        except PermissionError:return None
    import ctypes
    from ctypes import wintypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
    kernel.GetProcessTimes.argtypes=[wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)]
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    handle=kernel.OpenProcess(0x1000,False,pid)
    if not handle:return False if ctypes.get_last_error() in [87,1168] else None
    try:
        code=wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle,ctypes.byref(code)):return None
        if code.value!=259:return False
        if observed_mtime is not None:
            times=[wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(handle,*[ctypes.byref(t) for t in times]):return None
            created=((times[0].dwHighDateTime<<32)+times[0].dwLowDateTime)/10000000-11644473600
            if created>observed_mtime+1:return False
        return True
    finally:kernel.CloseHandle(handle)

def reachable(host,port):
    try:
        with socket.create_connection((host,port),timeout=.2):return True
    except OSError:return False

def dns_reachable(host):
    identifier=os.urandom(2)
    query=identifier+b'\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x06quasar\x06yandex\x03net\x00\x00\x01\x00\x01'
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as client:
            client.settimeout(.3);client.connect((host,53));client.send(query);reply=client.recv(2048)
        return len(reply)>12 and reply[:2]==identifier and reply[3]&15==0 and socket.inet_aton(host) in reply[12:]
    except OSError:return False

def service_checks(lan_ip):
    tcp={str(p):reachable(lan_ip,p) for p in [80,443]};dns=dns_reachable(lan_ip)
    missing=[('TCP '+p) for p,ready in tcp.items() if not ready]+([] if dns else ['DNS UDP 53'])
    if missing:return {'listening':False,'tcp_ready':tcp,'dns_ready':dns,'message':'На адресе ПК '+lan_ip+' не отвечает '+', '.join(missing)+'. Проверьте сетевой интерфейс, брандмауэр и журнал запуска.'}
    return {'listening':True,'tcp_ready':tcp,'dns_ready':True}

def assess(observed,lan_ip,mtime,now=None):
    if not observed.get('listening'):return {'listening':False}
    alive=process_alive(observed.get('pid'),mtime)
    if alive is False:return {'listening':False,'process_dead':True,'message':'Процесс Root-стенда завершился. DNS всё ещё может указывать на ПК. Перезапустите наблюдение или верните прежний DNS.'}
    if alive is None:return {'listening':False,'message':'Не удалось проверить процесс Root-стенда. Готовность не подтверждена.'}
    if observed.get('heartbeat') and (time.time() if now is None else now)-observed['heartbeat']>20:return {'listening':False,'message':'Root-стенд перестал обновлять состояние. Перезапустите наблюдение.'}
    return service_checks(lan_ip)

def readiness_message(live,dhcp=False):
    missing=[]
    if live.get('helper_current') is False:missing.append('версия локального сервера устарела — остановите подготовку и запустите её из нового комплекта')
    elif not live.get('helper_current'):missing.append('версия локального сервера ещё не подтверждена')
    if dhcp and not live.get('dhcp_ready'):
        missing.append('DHCP UDP 67 не запущен'+(' (сервер запущен без конфигурации DHCP)' if live.get('dhcp_requested') is False else ''))
    if not live.get('listening'):missing.append(live.get('message') or 'DNS/HTTP сервера ещё не готовы')
    return 'Локальный сервер не подтвердил готовность: '+'; '.join(missing or ['проверьте состояние сервера'])+'. Роутер не изменён.'
