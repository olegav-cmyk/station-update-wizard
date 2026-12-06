"""Process-local, owner-registered loopback routes to one verified phone peer."""
import threading,socket,time
from core import require,validate_host

_routes={};_lock=threading.RLock()

def register(host,device_id,ports,valid,owner):
    validate_host(host)
    require(set(ports)=={'adb','ssh'} and all(isinstance(n,int) and 1024<=n<=65535 for n in ports.values()),'Неверные локальные порты USB.')
    with _lock:
        require(host not in _routes or _routes[host]['owner']==owner,'Эта станция уже использует другой USB-сеанс.')
        _routes[host]={'device_id':device_id,'ports':dict(ports),'valid':valid,'owner':owner}

def unregister(host,owner):
    with _lock:
        if host in _routes and _routes[host]['owner']==owner:del _routes[host]

def endpoint(host,kind,device_id=None):
    with _lock:route=_routes.get(host)
    if route is None:return None
    require(not device_id or route['device_id']==device_id,'USB-сеанс относится к другой колонке.')
    require(route['valid'](),'USB-соединение или единственная выбранная колонка не подтверждены. Проверьте раздел смартфона.')
    return ('127.0.0.1',route['ports'][kind])

def registered(host):
    with _lock:return host in _routes

def reachable(host,port):
    kind='adb' if port==5555 else 'ssh' if port==2222 else ''
    if not kind:return False
    try:
        target=endpoint(host,kind)
        if target is None:return False
        with socket.create_connection(target,timeout=2) as s:
            s.settimeout(2)
            # ADB needs its own handshake; a listening local proxy proves nothing.
            return bool(s.recv(128)) if kind=='ssh' else False
    except Exception:return False
